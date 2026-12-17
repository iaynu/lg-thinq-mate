"""명세 시연 귀가 길 카페·직행 확인·회고·날씨 재확인의 음성 처리기(명세 S8·S10~S13, docs/iaynu/spec-align.md 2차).

TRAVEL_DEMO_FLOW=spec(시나리오 프로필 spec이 채운다)일 때만 파이프라인 route가 여기로 온다. 스위치가 꺼져 있으면
예전과 같다(request_rest·more_details는 NOT_READY, 거절은 ack.rejected, 종료는 ack.end_trip). 날씨 재확인은
변경안에 advisories가 있을 때만이고, advisories는 비 자료가 있는 지역 파일(demo16-spec.json)에서만 생긴다.

- 확정 일정을 바꾸는 길은 승인 게이트(ops.decide) 하나다. 여기의 처리기는 변경안을 열거나(ops.open_rest), 거절과 함께
  "다음에 갈 곳"을 저장하거나(ops.save_later), 답을 기록할(ops.answer) 뿐이다.
- 숫자(도착 시각·분)는 M5가 낸 변경안 값(proposed.return_eta, detour, diff.return_eta_before)만 쓴다.
- 들리는 문장과 실린 질문은 같다: 질문으로 끝나는 문장은 그 질문을 싣고, 실을 수 없으면 질문 없는 문장을 쓴다.
"""

import importlib
from datetime import datetime
from typing import Any, Optional

import stubs
from app import scenario
from app.course_speech import clock_label
from schemas import ChangeProposal, ErrorCode, Intent, PendingQuestion

REST_OFFER = "rest.offer"                  # "돌아가는 길에 {place} 쪽은 어떠세요? 들르면 {eta}에 도착해요."
REST_COMPARE = "rest.compare"              # 바로 갈 때와 들를 때(S11)
REST_VISIT = "clarify.visit_rest"          # "그럼 카페에 들르자": 승인 재확인(닫힌 승인 문구가 아니다)
REST_NONE = "rest.none"                    # 들를 카페를 찾지 못했다(아무것도 열지 않음)
REST_LATER = "rest.later"                  # 거절 + 다음에 갈 곳 저장 + "바로 돌아갈까요?"
REST_LATER_NOQ = "rest.later.noq"          # 위 문장에서 질문을 실을 수 없을 때
DIRECT_GO = "answer.direct"                # "바로 돌아갈게요. {eta}에 도착해요."
DIRECT_CANCEL = "answer.direct.cancel"     # "알겠어요."
RATING_SAVED = "answer.rating"             # "기억해 둘게요."
RATING_SKIPPED = "answer.rating.skip"
END_RATING = "ack.end_trip.rating"         # "여행을 마칠게요. 오늘 들른 곳 중에 어디가 제일 좋았어요?"
ADVISORY_CONFIRM = "ask.confirm_advisory"  # "야외에 도착할 때 비 예보가 있어요. 그대로 갈까요?"
ADVISORY_PREFIX = "advisory:"
REST_TEMPLATE_IDS = (REST_OFFER, REST_COMPARE, REST_VISIT, REST_NONE, REST_LATER, REST_LATER_NOQ, DIRECT_GO,
                     DIRECT_CANCEL, RATING_SAVED, RATING_SKIPPED, END_RATING, ADVISORY_CONFIRM)


def _pipeline() -> Any:
    return importlib.import_module("app.pipeline")  # 순환 가져오기를 피한다(pipeline이 이 파일을 가져온다)


def on() -> bool:
    return scenario.spec_flow()


def detour_proposal(ctx: Any, proposal_id: Optional[str] = None) -> Optional[ChangeProposal]:
    """지금 열린 카페 변경안(detour가 있는 rest). proposal_id를 주면 그 안만."""
    return next((p for p in ctx.open_proposals if p.trigger == "rest" and p.detour is not None
                 and proposal_id in (None, p.id)), None)


def _times(proposal: ChangeProposal) -> dict:
    detour = proposal.detour
    diff = proposal.diff if isinstance(proposal.diff, dict) else {}
    direct = _when(diff.get("return_eta_before"))  # M5가 낸 바로 귀가 시각(diff는 계약상 Any, JSON 값)
    return {"place": detour.name or "카페", "eta": clock_label(proposal.proposed.return_eta),
            "direct": clock_label(direct), "drive": str(detour.extra_drive_min),
            "stay": str(detour.stay_min or 0), "wait": str(detour.wait_min or 0)}


# --- "커피 한 잔 하고 싶은데, 여섯 시까지 갈 수 있을까?"(S10) -------------------------------------------------


def m5_rest(itinerary: Any, ledger: Any) -> Any:
    """M5 replan(kind rest) 호출 자리. 주입(POST /v1/demo/inject kind=rest)과 같은 계산이다(STUB_MODE를 그때 읽는다)."""
    event = {"kind": "rest", "params": {}, "current": itinerary}
    return stubs.load("m5").replan(event, itinerary, ledger)


def request_rest(intent: Intent, ctx: Any) -> Any:
    """확정 코스가 있고 다른 열린 변경안이 없을 때만 카페 변경안을 계산한다. 연 변경안은 승인 질문으로 묻는다.
    변경을 여는 말이라 읽기 기준(0.5)이 아니라 변경 기준(0.7)을 쓴다."""
    p = _pipeline()
    if intent.confidence < p.MIN_CONFIDENCE_CHANGE:
        return p.Plan(p.CLARIFY_REPEAT, pending_question=p.KEEP, outcome="clarified")
    if ctx.itinerary is None or ctx.open_proposals:
        # 아무것도 열지 않는다. 걸려 있던 질문(열린 카페 안의 승인 질문 등)은 그대로 둔다(다시 말해도 지우지 않는다)
        return p.Plan(p.CANNOT_NOW, pending_question=p.KEEP, outcome="refused",
                      spoken_error=ErrorCode.INVALID_STATE.value)
    compute = p._engine_compute(m5_rest, (ctx.itinerary, ctx.basis.ledger), lambda draft: draft, None)
    return p.Plan(p.NOT_READY, compute=compute, respond=_rest_reply)


def _rest_reply(draft: Any) -> Any:
    p = _pipeline()
    if not isinstance(draft, dict) or draft.get("detour") is None:  # 계산 실패·카페 없음: 아무것도 열지 않는다
        return p.Plan(REST_NONE, pending_question=None, outcome="engine_failed")
    proposal_id = p.new_proposal_id()  # 질문이 가리킬 ID를 반영 전에 정한다
    detour = draft["detour"]
    values = {"place": detour.get("name") or "카페",
              "eta": clock_label(_eta(draft["proposed"]))}
    question = PendingQuestion(question_id=p.CONFIRM_COURSE, kind="approve_proposal", proposal_id=proposal_id)
    return p.Plan(REST_OFFER, values=values, pending_question=question,
                  apply=lambda ops, _computed: ops.open_rest(draft, proposal_id))


def _eta(proposed: Any) -> Any:
    return _when(proposed.get("return_eta") if isinstance(proposed, dict) else getattr(proposed, "return_eta", None))


def _when(value: Any) -> Optional[datetime]:
    """M5 값의 시각(datetime 또는 JSON의 ISO 글자)."""
    return datetime.fromisoformat(value) if isinstance(value, str) else value


# --- "들렀을 때랑 바로 갈 때, 얼마나 차이 나?"(S11) --------------------------------------------------------


def compare(ctx: Any) -> Any:
    """열린 카페 변경안의 내역을 읽는다(읽기. 질문은 그대로: 문장도 "들를까요?"로 끝난다)."""
    p = _pipeline()
    proposal = detour_proposal(ctx)
    question = ctx.pending_question
    if question is None or question.kind != "approve_proposal" or question.proposal_id != proposal.id:
        question = PendingQuestion(question_id=p.CONFIRM_COURSE, kind="approve_proposal", proposal_id=proposal.id)
    return p.Plan(REST_COMPARE, values=_times(proposal), pending_question=question)


def visit(ctx: Any) -> Any:
    """"그럼 카페에 들르자": 닫힌 승인 문구가 아니라 그 카페 안의 승인을 다시 묻는다(다음 "응"이 게이트를 지난다).
    그 안이 조건을 어기면(대기가 길어져 귀가 시각을 넘김 등) 다른 재확인과 같은 위반 문장으로 묻는다
    ("귀가 시각을 넘겨요. 그래도 이 코스로 확정할까요?"). 열린 카페 변경안이 없으면 못 알아들은 말과 같다."""
    p = _pipeline()
    proposal = detour_proposal(ctx)
    if proposal is None:
        return p.Plan(p.CLARIFY_UNKNOWN, pending_question=p.KEEP, outcome="clarified")
    question = PendingQuestion(question_id=p.CONFIRM_COURSE, kind="approve_proposal", proposal_id=proposal.id)
    warned = p._confirm_template(proposal.violations)
    return p.Plan(REST_VISIT if warned == p.CONFIRM_COURSE else warned, pending_question=question,
                  outcome="clarified")


# --- 거절("호숫가는 다음에 가자", S12) ----------------------------------------------------------------------


def later(ctx: Any, proposal: ChangeProposal) -> Any:
    """카페 변경안의 거절. 거절(게이트)과 "다음에 갈 곳" 저장을 한 반영에서 하고, 직행 확인을 묻는다."""
    p = _pipeline()
    place_id = proposal.detour.place_id

    def apply(ops: Any, _computed: Any) -> Any:
        result = ops.decide(proposal.id, "reject")
        ops.save_later(place_id)
        return result

    core = importlib.import_module("app.core")
    return p.Plan(REST_LATER, values={"place": proposal.detour.name or "카페"},
                  pending_question=core.direct_question(ctx.trip.id), template_without_question=REST_LATER_NOQ,
                  apply=apply, closes=proposal.id)


# --- 직행 확인·회고의 답 ------------------------------------------------------------------------------------


def answer_direct(ctx: Any, seen: Any, value: str) -> Any:
    """"응, 바로 돌아가자"(S12). 바뀌는 것이 없다(확정 코스가 이미 바로 귀가다). 도착 시각은 확정 일정의 M5 값."""
    p = _pipeline()
    apply = lambda ops, _computed: ops.answer(seen, value)  # noqa: E731
    eta = clock_label(ctx.itinerary.return_eta) if ctx.itinerary is not None else None
    if value == "direct" and eta is not None:
        return p.Plan(DIRECT_GO, values={"eta": eta}, pending_question=None, apply=apply)
    return p.Plan(DIRECT_CANCEL, pending_question=None, apply=apply)


def answer_rating(seen: Any, value: str) -> Any:
    """회고 답(S13): 끝난 여행에 저장만 한다(core._answer_rating)."""
    p = _pipeline()
    template_id = RATING_SKIPPED if value == "skip" else RATING_SAVED
    return p.Plan(template_id, pending_question=None, apply=lambda ops, _computed: ops.answer(seen, value))


def end_with_rating(ctx: Any, plan: Any) -> Any:
    """말로 한 여행 종료(실행되는 쪽)에 회고 질문을 싣는다. 들른 곳이 없으면 예전 그대로."""
    core = importlib.import_module("app.core")
    question = core.rating_question(ctx.trip.id, ctx.itinerary)
    if question is None or plan.apply is None:
        return plan
    return _pipeline().Plan(END_RATING, pending_question=question, template_without_question=plan.template_id,
                            apply=plan.apply)


# --- 날씨 안내가 있는 첫 초안의 말 승인(S8) -----------------------------------------------------------------


def advisory_question(target: Optional[ChangeProposal], pending: Optional[PendingQuestion]) -> Optional[PendingQuestion]:
    """승인 전 안내(advisories)가 있는 변경안의 말 승인이면, 안내를 읽고 같은 변경안을 다시 묻는 질문(question_id만
    다르다). 이미 그 질문에 답한 것이면 None(승인한다). 안내는 게이트 조건이 아니다: 버튼 확정은 그대로 지난다."""
    if target is None or not target.advisories:
        return None
    question_id = ADVISORY_PREFIX + target.id
    if pending is not None and pending.question_id == question_id:
        return None
    return PendingQuestion(question_id=question_id, kind="approve_proposal", proposal_id=target.id)


def asked_advisory(pending: Optional[PendingQuestion]) -> bool:
    return pending is not None and pending.question_id.startswith(ADVISORY_PREFIX)
