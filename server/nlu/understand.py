"""understand(text, ctx) -> Intent. 고정 문구 규칙(여러 곳 고르기 포함: 이름·번호, nlu/place_names.py) → 짧은 답 조합(nlu/replies.py) → 일상 모드로(nlu/modes.py)
→ 처음 코스로 되돌리기(nlu/reverts.py) → 비 피하기 조건(nlu/weather.py) → 짧은 추천 요청(nlu/recommends.py)
→ 시각 규칙(nlu/times.py) → LLM 해석(nlu/llm.py).

규칙은 정규화한 발화 전체가 목록의 문구와 같을 때만 맞는다. 남는 말이 있으면 규칙이 아니다.
규칙이 맞으면 confidence=1.0, source="rule". 숫자는 만들지 않는다. 시각은 말한 그대로(H:MM + meridiem) 읽는다. 시각
질문이 걸려 있을 때 발화 전체가 시각이면 고정 규칙이, "여섯 시까지 돌아와야 해"처럼 무엇의 시각인지 말한 문장은 시각
규칙(nlu/times.py)이 읽는다. 오전·오후를 정하는 일은 core(app/times.py)가 한다.
"""

import re
from typing import Any, Dict, Optional

from nlu import drive, place_names, prep_answers, rules, screen_actions, spec_phrases
from nlu.wake import strip_wake
from nlu.destinations import destination_answer
from nlu.edits import edit_slots, named_add_stop, named_remove_stop
from nlu.llm import understand_llm
from nlu.modes import asks_daily_mode
from nlu.normalize import flex_variants, normalize, variants
from nlu.recommends import asks_other_candidates, asks_recommendation
from nlu.replies import is_question, reply_kind
from nlu.reverts import reverts_to_first
from nlu.timeparse import parse_time, parse_time_answer
from nlu.times import spoken_times, understand_time
from nlu.weather import rain_condition
from schemas import Intent, IntentType, PendingQuestion, UnderstandContext


MAX_RULE_TEXT_LEN = 100  # 닫힌 문구의 가장 긴 것보다 훨씬 길다


LIKELY_PREFIX = "likely:"  # LLM likely 추측의 확인 질문 ID 접두사(app/likely.py). 응 → yes, 아니 → no


def _rule(type_: IntentType, slots: Optional[Dict[str, Any]] = None, **extra: Any) -> Intent:
    return Intent(type=type_, slots=slots or {}, confidence=1.0, source="rule", **extra)


def _clarify(question_id: str) -> Intent:
    """규칙은 맞지만 지금 맥락에서는 뜻을 정할 수 없다. 되묻는다."""
    return _rule(IntentType.UNKNOWN, needs_clarification=True, clarify_question_id=question_id)


def _fixed_reply(text: str, norms) -> Optional[str]:
    """고정 문구의 긍정·부정·보류. "그걸로 해?"처럼 물음표가 있는 긍정 문구는 답이 아니라 질문이다."""
    for kind, phrases in (("yes", rules.YES), ("no", rules.NO), ("hold", rules.HOLD)):
        if any(n in phrases for n in norms):
            return None if kind == "yes" and is_question(text) else kind
    return None


def _answer(kind: Optional[str], pending: Optional[PendingQuestion], open_proposals=()) -> Optional[Intent]:
    """긍정·부정·보류(yes·no·hold). 직전 질문 종류로 뜻을 정한다. 짧은 답이 아니면(None) None."""
    if kind is None:
        return None
    if pending is None:
        if open_proposals:
            # 질문은 없지만 열린 변경안이 있다: 대상 없는 결정으로 낸다. 승인으로 볼지는 M6가 정한다.
            type_ = {"yes": IntentType.APPROVE, "no": IntentType.REJECT, "hold": IntentType.HOLD}[kind]
            return _rule(type_, {})
        return _clarify("clarify.no_question")
    if pending.kind == "mode_switch":
        if kind == "yes":
            return _rule(IntentType.ANSWER, {"value": "keep"})
        return _clarify("clarify.unsupported_answer")  # "아니"는 understand_rules가 먼저 end로 본다
    if pending.kind == "approve_proposal":
        slots = {"proposal_id": pending.proposal_id} if pending.proposal_id else {}
        type_ = {"yes": IntentType.APPROVE, "no": IntentType.REJECT, "hold": IntentType.HOLD}[kind]
        return _rule(type_, slots)
    if pending.kind == "more_candidates" and kind == "yes":
        return _rule(IntentType.MORE_DETAILS, {"what": "rest"})
    if pending.kind == "other" and pending.question_id.startswith(spec_phrases.DIRECT_PREFIX) and kind != "hold":
        # 직행 확인 "바로 돌아갈까요?"(명세 S12): 응 → direct, 아니 → cancel. 둘 다 아무것도 바꾸지 않는다
        return _rule(IntentType.ANSWER, {"value": "direct" if kind == "yes" else "cancel"})
    if pending.kind == "other" and pending.question_id.startswith(LIKELY_PREFIX) and kind != "hold":
        # likely 추측의 확인 질문 "~할까요?"(말 이해 ④): 응 → yes(추측한 의도 실행), 아니 → no(아무것도 안 함)
        return _rule(IntentType.ANSWER, {"value": kind})
    if pending.kind == "rating" and kind == "hold" and "skip" in [c.value for c in pending.choices]:
        return _rule(IntentType.ANSWER, {"value": "skip"})  # 회고 "나중에 할게요"(명세 S13 보기 [나중에 할게요])
    return _clarify("clarify.unsupported_answer")  # 그 질문에 대한 이 답은 규칙표에 없다


def _select(norms, ctx: UnderstandContext) -> Optional[Intent]:
    for n in norms:
        rank = rules.match_rank(n)
        if rank is None:
            continue
        if not ctx.candidate_ids:
            return _clarify("clarify.no_candidates")
        if rank > len(ctx.candidate_ids):
            return _clarify("clarify.rank_out_of_range")
        return _rule(IntentType.SELECT_CANDIDATE, {"ranks": [rank]})
    if any(n in rules.COURSE_PICK for n in norms):
        return _course_pick(ctx)
    return None


def _course_pick(ctx: UnderstandContext) -> Intent:
    """"코스 만들어 줘" → 서버가 골라 둔 후보(ctx.course_pick, 계약 1.5.3)의 번호로 select_candidate. 말로 "1번 2번
    3번으로 코스 짜줘"와 같은 연산이다. 고를 후보가 없으면 되묻고 코스를 만들지 않는다."""
    if not ctx.candidate_ids:
        return _clarify("clarify.no_candidates")
    ranks = [ctx.candidate_ids.index(i) + 1 for i in ctx.course_pick if i in ctx.candidate_ids]
    if not ranks:
        return _clarify("clarify.no_course_pick")
    return _rule(IntentType.SELECT_CANDIDATE, {"ranks": ranks})


def _pick(norms, ctx: UnderstandContext) -> Optional[Intent]:
    """여러 곳 고르기(rules.match_pick): 번호만이면 ranks, 장소 이름이 섞이면 names(번호는 "1번" 그대로).
    목록이 없거나 목적지를 묻고 있으면 이름 문장은 규칙이 아니다(목적지 말 등은 다음 단계로 간다)."""
    for n in norms:
        items = rules.match_pick(n)
        if items is None:
            continue
        ranks = [place_names.spoken_rank(item) for item in items]
        if all(r is not None for r in ranks):
            if not ctx.candidate_ids:
                return _clarify("clarify.no_candidates")
            if max(ranks) > len(ctx.candidate_ids):
                return _clarify("clarify.rank_out_of_range")
            return _rule(IntentType.SELECT_CANDIDATE, {"ranks": ranks})
        asked_where = ctx.pending_question is not None and ctx.pending_question.kind == "destination"
        if not ctx.candidate_ids or asked_where:  # "어디로 가세요?"의 답은 목적지다(nlu/destinations.py)
            return None
        return _rule(IntentType.SELECT_CANDIDATE, {"names": items})
    return None


def _meridiem_answer(norms, pending: PendingQuestion) -> Optional[Intent]:
    """보기 있는 시각 질문의 "오전"·"오후" 한마디 답: 걸린 질문의 choices에 있는 값만 고른다(없거나 모호하면 None)."""
    hours = {}
    for choice in pending.choices:
        head, _, tail = choice.value.partition(":")
        if not (head.isdigit() and tail.isdigit() and len(tail) == 2 and 0 <= int(head) <= 23):
            return None  # 24시간 HH:MM 보기가 아니다
        hours[choice.value] = int(head)
    if len(hours) < 2:
        return None
    pick = None
    if sorted(hours.values()) == [0, 12]:  # [정오, 자정]
        noon = [v for v, h in hours.items() if h == 12]
        midnight = [v for v, h in hours.items() if h == 0]
        if any(n in rules.ANSWER_NOON for n in norms):
            pick = noon
        elif any(n in rules.ANSWER_MIDNIGHT for n in norms):
            pick = midnight
    elif any(n in rules.ANSWER_AM for n in norms):
        pick = [v for v, h in hours.items() if h < 12]
    elif any(n in rules.ANSWER_PM for n in norms):
        pick = [v for v, h in hours.items() if h >= 12]
    if pick is not None and len(pick) == 1:
        return _rule(IntentType.ANSWER, {"value": pick[0]})
    return None


_CORRECTION = re.compile(r"^(?P<first>.+?)[\s,]*아니(?:야|요)?[\s,]*(?P<second>.+)$")


def _corrected(text: str) -> str:
    """"6시 아니 7시": 앞뒤가 모두 시각 한 마디일 때만 나중에 말한 시각을 쓴다(음성 점검 2차 2026-12-22). 아니면 말 그대로."""
    found = _CORRECTION.match(text.strip())
    if found and parse_time_answer(found.group("first")) is not None and parse_time_answer(found.group("second")) is not None:
        return found.group("second")
    return text


# 모드 홈(질문·여행 없음)에서 여행을 열자는 닫힌 말(음성 점검 2차 2026-12-22). 모드 홈에서만 본다: 여행 모드 안의 "가자"가 출발 등으로
# 읽히지 않게 한다. "드라이브 가자"는 모호해 넣지 않는다.
HOME_START = {normalize(p) for p in ("여행 가자", "여행 가고 싶어", "여행 갈래", "놀러 가고 싶어", "놀러 가자", "놀러 갈래")}


def _home_start(norms, ctx: UnderstandContext) -> Optional[Intent]:
    if ctx.mode == "daily" and ctx.trip_id is None and ctx.pending_question is None and not ctx.open_proposals             and any(n in HOME_START for n in norms):
        return _rule(IntentType.START_TRAVEL)
    return None


def _typed_answer(norms, text: str, pending: Optional[PendingQuestion]) -> Optional[Intent]:
    """질문 종류에 묶는 닫힌 답: 시각 질문(condition_value), 장소 확인(place_confirm), 평가(rating)."""
    if pending is None:
        return None
    if pending.kind == "condition_value" and pending.condition_key in ("arrive_by", "return_by"):
        picked = _meridiem_answer(norms, pending)  # 보기 있는 질문의 "오후"·"정오" 한마디(시각 규칙보다 먼저)
        if picked is not None:
            return picked
        found = parse_time_answer(_corrected(text))  # 시각 질문의 답 끝말("열한 시 도착이요", "여섯 시 넘으면 안 돼")까지 읽는다
        if found is None:
            if any(n in rules.TIME_FREE for n in norms):
                return _rule(IntentType.SET_CONDITION, {"conditions": [
                    {"key": pending.condition_key, "unlimited": True}]})
            return None
        return _rule(IntentType.SET_CONDITION, {"conditions": [
            {"key": pending.condition_key, "value": found.value, "meridiem": found.meridiem}]})
    if pending.kind == "condition_value" and pending.condition_key in prep_answers.KEYS:  # 준비 질문 분위기·동행
        picked = prep_answers.match(norms, pending.condition_key)
        if picked is not None:
            return _rule(IntentType.ANSWER, {"value": picked})
    if pending.kind == "place_confirm":
        if any(n in rules.PLACE_YES for n in norms):
            return _rule(IntentType.ANSWER, {"value": "yes"})
        if any(n in rules.PLACE_NO for n in norms):
            return _rule(IntentType.ANSWER, {"value": "no"})
    if pending.kind == "rating":
        for n in norms:
            if n in rules.RATING_SCORE:
                return _rule(IntentType.ANSWER, {"value": rules.RATING_SCORE[n]})
            if n in rules.RATING_SKIP:
                return _rule(IntentType.ANSWER, {"value": "skip"})
    return None


def goes_with_this_course(text: str) -> bool:
    """"이 코스로 출발해줘"(nlu/rules.py APPROVE_COURSE) 모양의 말인가. 물음은 아니다. 문맥은 보지 않는다."""
    return not is_question(text) and any(n in rules.APPROVE_COURSE for n in variants(text))


def goes_as_is(text: str) -> bool:
    """"이대로 출발하자"(nlu/rules.py APPROVE_AS_IS) 모양의 말인가. 물음은 아니다. 문맥은 보지 않는다."""
    return not is_question(text) and any(n in rules.APPROVE_AS_IS for n in variants(text))


# 정규화 확장(flex_variants)으로만 맞은 말이 될 수 없는 의도: 되돌리기 어렵거나 승인 기준에 닿는 것.
# 승인·종료·출발은 닫힌 문구(variants)로만 읽는다. 새 승인 문구를 정규화로 늘리지 않는다.
FLEX_BLOCKED = (IntentType.APPROVE, IntentType.END_TRIP, IntentType.DEPART)


def understand_rules(text: str, ctx: UnderstandContext) -> Optional[Intent]:
    """규칙으로 처리하면 Intent, 규칙이 아니면 None. 먼저 닫힌 문구로 보고, 못 맞으면 정규화 확장으로 한 번 더 본다."""
    text = strip_wake(text)  # 맨 앞 호출어("하이 메이트")는 떼고 읽는다(nlu/wake.py)
    if len(text) > MAX_RULE_TEXT_LEN:  # 비정상적으로 긴 발화는 규칙 계층을 모두 건너뛴다
        return None
    norms = variants(text)
    if not norms[0]:
        return None
    intent = _understand_rules(text, ctx, norms)
    if intent is None:
        extra = flex_variants(text)
        if extra:
            intent = _understand_rules(text, ctx, extra)
            if intent is not None and (intent.type in FLEX_BLOCKED or intent.slots.get("value") == "end"):
                return None
    if intent is not None and intent.type == IntentType.APPROVE and is_question(text):
        return None  # 물음표로 끝나는 말은 승인이 아니다("이대로 가요?"). 어느 규칙 길로 와도 마지막으로 한 번 더 막는다
    return intent


def _understand_rules(text: str, ctx: UnderstandContext, norms) -> Optional[Intent]:
    for n in norms:
        if n in rules.CONTROLS:
            type_, slots = rules.CONTROLS[n]
            return _rule(type_, dict(slots))
    spec = spec_phrases.match(norms, ctx, is_question(text))  # 명세 시연 16문장(nlu/spec_phrases.py, 문맥이 안 맞으면 None)
    if spec is not None:
        return spec
    screen = screen_actions.match(text, norms)  # ⑥ 화면 동작(닫힌 문구)
    if screen is not None:
        return _rule(IntentType.UI_ACTION, screen[1])
    picked = _pick(norms, ctx)  # 여러 곳 고르기(주행·목적지 말보다 먼저. "가자"는 맞지 않는다)
    if picked is not None:
        return picked
    asked = ctx.pending_question
    if asked is not None and asked.kind == "approve_proposal" and goes_as_is(text):
        # "좋아, 이대로 출발하자": 걸린 승인 질문의 승인 답. 첫 초안이 아니거나 다른 변경안이 같이 열려 있으면 파이프라인이
        # 되묻는다(app/pipeline.py _decision). 주행 규칙(GO_WHILE_ASKED)보다 먼저 본다.
        return _answer("yes", asked)
    driving = drive.match(norms, ctx)  # ⑧ 주행: 다음 목적지로 가자·들렀다 가자·다음에 갈게
    if driving is not None:
        return driving
    pending = ctx.pending_question
    if pending is not None and pending.kind == "approve_proposal" and goes_with_this_course(text):
        # "이 코스로 출발해줘": 걸린 승인 질문의 승인(대본 07). "…출발할까?"는 아니다. 확정본이 있는 여행이면
        # 파이프라인이 되묻는다(app/pipeline.py _decision).
        return _answer("yes", pending)
    if pending is not None and pending.kind == "mode_switch":
        for n in norms:
            if n in rules.MODE_SWITCH_KEEP:
                return _rule(IntentType.ANSWER, {"value": "keep"})
            if n in rules.MODE_SWITCH_END:
                return _rule(IntentType.ANSWER, {"value": "end"})
    return (_typed_answer(norms, text, pending) or _home_start(norms, ctx) or _rest(norms)
            or _answer(_fixed_reply(text, norms), pending, ctx.open_proposals) or _select(norms, ctx))


def _rest(norms) -> Optional[Intent]:
    """쉬기·커피 닫힌 말(nlu/rules.py REST). 걸린 질문의 답을 본 뒤에 본다."""
    for n in norms:
        if n in rules.REST:
            type_, slots = rules.REST[n]
            return _rule(type_, dict(slots))
    return None


def _combined_reply(text: str, ctx: UnderstandContext) -> Optional[str]:
    """짧은 답 조합. 변경 동사("바꿔 줘") 등은 승인 질문이 걸려 있을 때만 답으로 본다."""
    pending = ctx.pending_question
    asked = pending is not None and pending.kind == "approve_proposal"
    reverting = asked and any(p.trigger == "revert" and pending.proposal_id in (None, p.id)
                              for p in ctx.open_proposals)
    return reply_kind(text, asked, reverting)


async def understand(text: str, ctx: UnderstandContext) -> Intent:
    text = strip_wake(text)  # 맨 앞 호출어를 뗀다. 호출어만 말했으면 빈 글이라 아래 규칙·LLM이 되묻는다
    if len(text) > MAX_RULE_TEXT_LEN:  # 긴 발화는 아래 규칙도 모두 건너뛴다(understand_rules와 같다)
        return await understand_llm(text, ctx)
    edit = edit_slots(text)  # 코스 초안 고치기(서버 ⑦, nlu/edits.py). "순서 바꿔줘"가 승인 질문의 답으로 읽히지 않게 먼저 본다
    if edit is not None:
        return _rule(IntentType.EDIT_PLAN, edit)
    intent = understand_rules(text, ctx) or _answer(_combined_reply(text, ctx), ctx.pending_question,
                                                    ctx.open_proposals)
    if intent is not None:
        return intent
    asked = ctx.pending_question.kind if ctx.pending_question is not None else None
    if any(p.trigger == "user" for p in ctx.open_proposals) and asked in (None, "approve_proposal"):
        # 열린 코스 초안(trigger user)이 있을 때의 "황리단길도 넣어 줘"(규칙 놓침 3단계, 2026-12-21). 버튼으로 만든 초안은 세션
        # 질문이 없을 수 있다. 다른 질문(준비 질문 등)이 걸려 있으면 그 질문의 몫이다. 카페 휴식안(rest)·상황안만 열려 있으면
        # 보지 않는다(고칠 초안이 없다: app/revise.py _target은 사용자 초안만 고친다)
        named = named_add_stop(text) or named_remove_stop(text)  # 빼기(remove_stop)도 같은 조건(2026-12-21)
        if named is not None:
            return _rule(IntentType.EDIT_PLAN, named)
    if asks_daily_mode(text):
        return _rule(IntentType.SET_MODE, {"mode": "daily"})
    if reverts_to_first(text):
        return _rule(IntentType.REVERT, {"which": "first"})
    rain = rain_condition(text)
    if rain is not None:
        return _rule(IntentType.SET_CONDITION, {"conditions": [rain]})
    if ctx.pending_question is None and asks_recommendation(text):  # 질문이 걸려 있으면 지금 경로 그대로
        return _rule(IntentType.RECOMMEND)
    if ctx.pending_question is None and not ctx.open_proposals and asks_other_candidates(text):
        return _rule(IntentType.RECOMMEND)  # "다른 후보 보여 줘": 후보 다시 추천(nlu/recommends.py, 2026-12-21)
    answered = destination_answer(text, ctx.pending_question)  # 준비 질문 "어디로 가세요?"의 답(nlu/destinations.py)
    if answered is not None:
        return _rule(*answered)
    times = spoken_times(text)
    return understand_time(text, ctx, times) or await understand_llm(text, ctx, times)
