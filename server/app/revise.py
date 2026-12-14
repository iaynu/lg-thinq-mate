"""음성 코스 초안 고치기(서버 ⑦, edit_plan). 버튼 POST /v1/proposals/{id}/revise와 같은 core 연산을 쓴다.

- 대상은 열린 사용자 초안(trigger user): 걸린 승인 질문의 초안, 없으면 하나뿐인 초안. 여럿이면 어느 것인지 묻는다.
- 계산(core.compute_revision)은 잠금 밖에서 턴의 엔진 제한 시간 안에 한다. 반영(TurnOps.revise_proposal)은 옛 초안을
  stale(replaced_by)로 닫고 새 초안을 연다. 새 초안의 승인 질문은 이 응답이 건다(확정은 승인 게이트가 따로 한다).
- 방문지 빼기·맨 앞으로 옮기기는 말한 이름("카페 빼줘", nlu/edits.edit_name)이나 번호(방문지 순번)로 대상을 고른다.
  이름은 초안 방문지의 이름(띄어쓰기 무시, 부분 일치)이나 종류(category)와 맞춰 본다. 없으면 다시 말해 달라고 하고,
  둘 이상이면 어느 곳인지 되묻는다(아무것도 바꾸지 않는다). 들른 곳, 남은 한 곳 빼기는 계산 전에 거절한다.
"""

import importlib
import time
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple

import stubs
from app.core import TurnContext, _via_options, compute_revision, new_proposal_id
from app.errors import ApiError
from app.pipeline import (ASK_WHICH, CANNOT_NOW, CLARIFY_UNKNOWN, CONFIRM_COURSE, ENGINE_MIN_S, ENGINE_TIMEOUT, KEEP,
                          NOT_READY, Plan, _confirm_template, engine_limit)
from schemas import (MAX_STOPS, Candidate, ChangeProposal, ConditionLedger, EditPlanSlots, ErrorCode, Intent, Itinerary,
                     PendingQuestion, Stop, ViaOption)

REORDERED = "revise.reordered"
ADDED = "revise.added"
NO_DRAFT = "revise.no_draft"
ONE_STOP = "revise.one_stop"
NO_VIA = "revise.no_via"
REVISE_FAILED = "revise.failed"
REMOVED = "revise.removed"
MOVED_FIRST = "revise.moved_first"
NO_PLACE = "revise.no_place"
WHICH_PLACE = "revise.which_place"
WHICH_STOP = "revise.which_stop"
VISITED = "revise.visited"
LAST_STOP = "revise.last_stop"
ALREADY_FIRST = "revise.already_first"
TEMPLATE_IDS = (REORDERED, ADDED, NO_DRAFT, ONE_STOP, NO_VIA, REVISE_FAILED, REMOVED, MOVED_FIRST, NO_PLACE, WHICH_PLACE,
                WHICH_STOP, VISITED, LAST_STOP, ALREADY_FIRST)


def m5_revise(op: str, itinerary: Itinerary, snapshot: ConditionLedger, place_id: Optional[str]) -> Any:
    """M5 revise_draft 호출 자리(STUB_MODE를 그때 읽는다)."""
    return stubs.load("m5").revise_draft(op, itinerary, snapshot, place_id)


def m5_via(itinerary: Itinerary, snapshot: ConditionLedger) -> Any:
    return stubs.load("m5").via_options(itinerary, snapshot)


@dataclass
class Revised:
    draft: Optional[Dict[str, Any]] = None
    via: Optional[List[ViaOption]] = None
    added: Optional[ViaOption] = None
    error: Optional[str] = None  # ErrorCode 값 또는 timeout


def _target(ctx: TurnContext) -> Optional[Any]:
    """고칠 초안. 없으면 None, 여럿이라 정할 수 없으면 ASK_WHICH."""
    drafts = [p for p in ctx.open_proposals if p.trigger == "user" and p.status == "open"]
    asked = ctx.pending_question
    if asked is not None and asked.kind == "approve_proposal":
        found = [p for p in drafts if p.id == asked.proposal_id]
        if found:
            return found[0]
    if len(drafts) == 1:
        return drafts[0]
    return ASK_WHICH if drafts else None


def edit_plan(intent: Intent, ctx: TurnContext) -> Plan:
    """route()가 부른다(확신도·여행 모드·여행 있음 검사는 route가 끝냈다). 순수 함수: 상태는 Plan.apply가 바꾼다."""
    try:
        slots = EditPlanSlots.model_validate(intent.slots)
    except ValueError:
        return Plan(intent.clarify_question_id or CLARIFY_UNKNOWN, pending_question=KEEP, outcome="clarified")
    target = _target(ctx)
    if target == ASK_WHICH:
        return Plan(ASK_WHICH, pending_question=KEEP, outcome="clarified")
    if target is None:
        return Plan(NO_DRAFT, pending_question=KEEP, outcome="refused", spoken_error=ErrorCode.INVALID_STATE.value)
    if slots.op == "add_stop" and len(target.proposed.stops) >= MAX_STOPS:
        return Plan(CANNOT_NOW, pending_question=None, outcome="refused", spoken_error=ErrorCode.INVALID_STATE.value)
    if slots.op == "reorder" and sum(not s.visited for s in target.proposed.stops) < 2:
        return Plan(ONE_STOP, pending_question=KEEP, outcome="refused", spoken_error=ErrorCode.INVALID_STATE.value)
    stop: Optional[Stop] = None
    names = place_names(target, ctx.candidates)
    if slots.op != "add_stop":
        picked = _stop_plan(slots, target, names)
        if isinstance(picked, Plan):
            return picked
        stop = picked
    place_id = stop.place_id if stop is not None else None
    rank = slots.rank if slots.op == "add_stop" else None
    name = slots.place if slots.op == "add_stop" else None

    async def compute(_ctx: TurnContext) -> Revised:
        limit = engine_limit(None)
        if limit < ENGINE_MIN_S:
            return Revised(error=ENGINE_TIMEOUT)
        try:
            draft, via, added = await compute_revision(
                m5_revise, m5_via, slots.op, target, ctx.basis.ledger, limit, ctx.turn.request_id,
                place_id=place_id, rank=rank, name=name)
        except ApiError as error:
            return Revised(error=error.code.value)
        return Revised(draft=draft, via=via, added=added)

    said = _stop_name(stop, names) if stop is not None else None
    return Plan(NOT_READY, compute=compute, respond=lambda revised: _reply(revised, target, slots.op, said))


def _key(text: str) -> str:
    return "".join(text.split()).lower()


Names = Dict[str, Tuple[str, Optional[str]]]  # place_id → (이름, 종류)


def place_names(target: ChangeProposal, candidates: Sequence[Candidate]) -> Names:
    """초안 방문지의 이름·종류. Stop.place(1.5.1, 선택)가 비어 있으면 지금 후보 목록, 초안의 경유 후보 이름으로 채운다."""
    names: Names = {}
    for option in target.via_options or []:
        if option.name:
            names[option.place_id] = (option.name, None)
    for candidate in candidates:
        if candidate.place is not None:
            names[candidate.place_id] = (candidate.place.name, candidate.place.category)
    for stop in target.proposed.stops:
        if stop.place is not None:
            names[stop.place_id] = (stop.place.name, stop.place.category)
    return names


def named_stops(stops: Sequence[Stop], said: str, names: Names) -> List[Stop]:
    """말한 이름에 맞는 방문지. 이름이 똑같은 곳이 있으면 그곳만, 아니면 이름에 말이 들었거나 종류가 같은 곳."""
    key = _key(said)
    known = [(x, names[x.place_id]) for x in stops if x.place_id in names]
    if not key:
        return []
    exact = [x for x, (name, _) in known if _key(name) == key]
    if exact:
        return exact
    return [x for x, (name, category) in known
            if key in _key(name) or (category is not None and _key(category) == key)]


def _stop_name(stop: Stop, names: Names) -> str:
    return names[stop.place_id][0] if stop.place_id in names else stop.place_id


def _stop_plan(slots: EditPlanSlots, target: ChangeProposal, names: Names) -> Any:
    """빼거나 맨 앞으로 옮길 방문지(Stop), 또는 거절·되묻기 Plan. 상태는 바꾸지 않는다.
    reorder인데 이름도 번호도 없으면 None(남은 순서를 뒤집는다)."""
    stops = target.proposed.stops
    if slots.place:
        found = named_stops(stops, slots.place, names)
        if not found:
            return Plan(NO_PLACE, pending_question=KEEP, outcome="clarified")
        if len(found) > 1:
            said = ", ".join(dict.fromkeys(_stop_name(x, names) for x in found))
            return Plan(WHICH_PLACE, values={"name": said}, pending_question=KEEP, outcome="clarified")
        stop = found[0]
    elif slots.rank is not None:
        if slots.rank > len(stops):
            return Plan(NO_PLACE, pending_question=KEEP, outcome="clarified")
        stop = stops[slots.rank - 1]
    elif slots.op == "remove_stop":
        return Plan(WHICH_STOP, pending_question=KEEP, outcome="clarified")
    else:
        return None
    left = [x for x in stops if not x.visited]
    refused = dict(pending_question=KEEP, outcome="refused", spoken_error=ErrorCode.INVALID_STATE.value)
    if stop.visited:
        return Plan(VISITED, **refused)
    if slots.op == "remove_stop" and len(left) < 2:
        return Plan(LAST_STOP, **refused)
    if slots.op == "reorder" and left[0] is stop:
        return Plan(ALREADY_FIRST, values={"name": _stop_name(stop, names)}, **refused)
    return stop


def _reply(revised: Revised, target: ChangeProposal, op: str, said: Optional[str] = None) -> Plan:
    if revised.error is not None:
        if op == "add_stop" and revised.error in (ErrorCode.INVALID_STATE.value, ErrorCode.VALIDATION_ERROR.value):
            return Plan(NO_VIA, pending_question=KEEP, outcome="refused", spoken_error=revised.error)
        # 옛 초안은 그대로 열려 있다: 그 초안을 묻던 질문을 그대로 둔다.
        return Plan(REVISE_FAILED, pending_question=KEEP, outcome="engine_failed")
    proposed = Itinerary.model_validate(revised.draft["proposed"])
    new_id = new_proposal_id()  # 질문이 가리킬 ID를 반영 전에 정한다
    question = PendingQuestion(question_id=CONFIRM_COURSE, kind="approve_proposal", proposal_id=new_id)
    template = _confirm_template(proposed.checks)
    values: Dict[str, Any] = {}
    if template == CONFIRM_COURSE:  # 위반이 없으면 무엇을 바꿨는지 말한다
        if op == "remove_stop" and said is not None:
            template, values = REMOVED, {"name": said}
        elif op == "reorder" and said is not None:
            template, values = MOVED_FIRST, {"name": said}
        elif op == "reorder":
            template = REORDERED
        elif revised.added is not None:
            template, values = ADDED, {"name": revised.added.name or revised.added.place_id}
    draft, via = revised.draft, revised.via or []
    return Plan(template, values=values, pending_question=question,
                apply=lambda ops, _computed: ops.revise_proposal(target.id, op, draft, via, new_id))


# --- 번호로 만든 음성 초안의 경유 후보 -------------------------------------------------------------
# 버튼 POST /v1/itineraries와 같이 음성 번호 선택("1번이랑 2번")으로 연 초안에도 via_options를 싣는다.
# 코스 계산(pipeline.course_compute)과 같은 턴 제한 시간 안에서 남은 시간만 쓰고, 실패·시간 초과면 빈 목록이다.


def course_compute(stops: Sequence[str], ledger: ConditionLedger) -> Any:
    """Plan.compute용. pipeline.course_compute 뒤에 경유 후보를 붙인다(Chained.via)."""
    plan = importlib.import_module("app.pipeline").course_compute(stops, ledger)

    async def compute(ctx: TurnContext) -> Any:
        deadline = time.monotonic() + engine_limit(None)
        chained = await plan(ctx)
        if chained.error is not None or chained.course is None:
            return chained
        return replace(chained, via=tuple(await _via_options(m5_via, chained.course, ledger, deadline)))

    return compute
