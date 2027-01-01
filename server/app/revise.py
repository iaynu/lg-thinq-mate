"""음성 코스 초안 고치기(서버 ⑦, edit_plan). 버튼 POST /v1/proposals/{id}/revise와 같은 core 연산을 쓴다.

- 대상은 열린 사용자 초안(더하기·빼기는 상황 변경안도, core.editable): 걸린 승인 질문의 초안, 없으면 하나뿐인 초안. 여럿이면 어느 것인지 묻는다.
- 계산(core.compute_revision)은 잠금 밖에서 턴의 엔진 제한 시간 안에 한다. 반영(TurnOps.revise_proposal)은 옛 초안을
  stale(replaced_by)로 닫고 새 초안을 연다. 새 초안의 승인 질문은 이 응답이 건다(확정은 승인 게이트가 따로 한다).
- 방문지 빼기(remove_stop, 2026-12-21 주인 결정): 남은 방문지에서 말한 곳(이름·번호)을 빼고 나머지 순서 그대로 새 초안을 연다.
  남은 곳이 하나뿐이면 빼지 않고, 뺄 곳을 찾지 못하면 아무것도 바꾸지 않고 다시 말해 달라고 한다.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import stubs
from app import course_speech
from app.core import TurnContext, compute_revision, editable, new_proposal_id
from app.errors import ApiError
from app.pipeline import (ASK_WHICH, CANNOT_NOW, CLARIFY_UNKNOWN, CONFIRM_COURSE, ENGINE_MIN_S, ENGINE_TIMEOUT, KEEP,
                          NOT_READY, Plan, _confirm_template, engine_limit)
from schemas import (MAX_STOPS, ChangeProposal, ConditionLedger, EditPlanSlots, ErrorCode, Intent, Itinerary,
                     PendingQuestion, ViaOption)

REORDERED = "revise.reordered"
ADDED = "revise.added"
ADDED_FIRST = "revise.added.first"  # 첫 경유 후보를 더했다(확정 시연 대본 06): 이름과 새 귀가 예정, "이 코스로 출발할까요?"
NO_DRAFT = "revise.no_draft"
NO_DRAFT_NAMED = "revise.no_draft.named"  # 초안·확정본이 없을 때 장소를 말한 빼기·추가: "먼저 코스를 확인해 주세요."
ONE_STOP = "revise.one_stop"
NO_VIA = "revise.no_via"
REVISE_FAILED = "revise.failed"
REMOVED = "revise.removed"
REMOVE_UNKNOWN = "revise.remove_unknown"
LAST_STOP = "revise.last_stop"
TEMPLATE_IDS = (REORDERED, ADDED, ADDED_FIRST, NO_DRAFT, NO_DRAFT_NAMED, ONE_STOP, NO_VIA, REVISE_FAILED, REMOVED, REMOVE_UNKNOWN,
                LAST_STOP)


def m5_revise(op: str, itinerary: Itinerary, snapshot: ConditionLedger, place_id: Optional[str], **more: Any) -> Any:
    """M5 revise_draft 호출 자리(STUB_MODE를 그때 읽는다). more는 1.6 move의 to_rank(키워드)."""
    return stubs.load("m5").revise_draft(op, itinerary, snapshot, place_id, **more)


def m5_via(itinerary: Itinerary, snapshot: ConditionLedger) -> Any:
    return stubs.load("m5").via_options(itinerary, snapshot)


@dataclass
class Revised:
    draft: Optional[Dict[str, Any]] = None
    via: Optional[List[ViaOption]] = None
    added: Optional[ViaOption] = None
    error: Optional[str] = None  # ErrorCode 값 또는 timeout
    advisories: Optional[List[Any]] = None  # 새 초안의 승인 전 안내(compute_revision이 잠금 밖에서 만든다)


def _target(ctx: TurnContext, op: str) -> Optional[Any]:
    """고칠 초안. 없으면 None, 여럿이라 정할 수 없으면 ASK_WHICH."""
    drafts = [p for p in ctx.open_proposals if editable(p.trigger, op) and p.status == "open"]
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
    target = _target(ctx, slots.op)
    if target == ASK_WHICH:
        return Plan(ASK_WHICH, pending_question=KEEP, outcome="clarified")
    if target is None:
        named = slots.op in ("add_stop", "remove_stop") and (slots.place is not None or slots.rank is not None)
        return no_draft(ctx, named)
    if slots.op == "add_stop" and len(target.proposed.stops) >= MAX_STOPS:
        return Plan(CANNOT_NOW, pending_question=None, outcome="refused", spoken_error=ErrorCode.INVALID_STATE.value)
    left = sum(not s.visited for s in target.proposed.stops)
    if slots.op in ("reorder", "move", "fastest") and left < 2:
        return Plan(ONE_STOP, pending_question=KEEP, outcome="refused", spoken_error=ErrorCode.INVALID_STATE.value)
    if slots.op == "remove_stop" and left < 2:
        return Plan(LAST_STOP, pending_question=KEEP, outcome="refused", spoken_error=ErrorCode.INVALID_STATE.value)
    if slots.op == "remove_stop" and slots.place is None and slots.rank is None:
        return Plan(REMOVE_UNKNOWN, pending_question=KEEP, outcome="clarified")

    async def compute(_ctx: TurnContext) -> Revised:
        limit = engine_limit(None)
        if limit < ENGINE_MIN_S:
            return Revised(error=ENGINE_TIMEOUT)
        try:
            draft, via, added, advice = await compute_revision(
                m5_revise, m5_via, slots.op, target, ctx.basis.ledger, limit, ctx.turn.request_id,
                rank=slots.rank, name=slots.place, to_rank=slots.to_rank)
        except ApiError as error:
            return Revised(error=error.code.value)
        return Revised(draft=draft, via=via, added=added, advisories=advice)

    return Plan(NOT_READY, compute=compute, respond=lambda revised: _reply(revised, target, slots.op))


def no_draft(ctx: TurnContext, named: bool) -> Plan:
    """고칠 초안이 없다. 확정본도 없을 때 장소를 말한 빼기·추가면 "먼저 코스를 확인해 주세요."(코스 비교 화면에서 한 말,
    2026-12-22 평가 화면 건). 아무것도 바꾸지 않고 걸린 질문도 그대로 둔다."""
    template = NO_DRAFT_NAMED if named and ctx.itinerary_version == 0 else NO_DRAFT
    return Plan(template, pending_question=KEEP, outcome="refused", spoken_error=ErrorCode.INVALID_STATE.value)


def unheard_edit(text: str, ctx: TurnContext) -> Optional[Plan]:
    """말 이해가 놓친 장소 빼기·추가("첨성대 빼 줘")를 초안도 확정본도 질문도 없을 때 안내로 받는다. 아니면 None
    (되묻기 그대로). 말 이해(nlu/understand.py)는 열린 초안이 있을 때만 이 말을 고치기로 읽는다."""
    if (ctx.trip is None or ctx.mode != "travel" or ctx.itinerary_version != 0 or ctx.open_proposals
            or ctx.pending_question is not None):
        return None
    from nlu.edits import named_add_stop, named_remove_stop

    if named_add_stop(text) is None and named_remove_stop(text) is None:
        return None
    return no_draft(ctx, True)


def _reply(revised: Revised, target: ChangeProposal, op: str) -> Plan:
    if revised.error is not None:
        if op == "add_stop" and revised.error in (ErrorCode.INVALID_STATE.value, ErrorCode.VALIDATION_ERROR.value):
            return Plan(NO_VIA, pending_question=KEEP, outcome="refused", spoken_error=revised.error)
        if op == "remove_stop" and revised.error == ErrorCode.VALIDATION_ERROR.value:  # 뺄 곳을 남은 방문지에서 못 찾았다
            return Plan(REMOVE_UNKNOWN, pending_question=KEEP, outcome="refused", spoken_error=revised.error)
        # 옛 초안은 그대로 열려 있다: 그 초안을 묻던 질문을 그대로 둔다.
        return Plan(REVISE_FAILED, pending_question=KEEP, outcome="engine_failed")
    proposed = Itinerary.model_validate(revised.draft["proposed"])
    new_id = new_proposal_id()  # 질문이 가리킬 ID를 반영 전에 정한다
    question = PendingQuestion(question_id=CONFIRM_COURSE, kind="approve_proposal", proposal_id=new_id)
    template = _confirm_template(proposed.checks)
    values: Dict[str, Any] = {}
    if template == CONFIRM_COURSE:  # 위반이 없으면 무엇을 바꿨는지 말한다
        if op in ("reorder", "move", "fastest"):  # 1.6 move·fastest(규칙 전용)도 순서를 바꾼 것이다
            template = REORDERED
        elif op == "remove_stop":
            kept = {x.place_id for x in proposed.stops}
            gone = [x for x in target.proposed.stops if x.place_id not in kept]
            if len(gone) == 1:
                template, values = REMOVED, {"name": (gone[0].place.name if gone[0].place else None) or gone[0].place_id}
        elif revised.added is not None:
            first = course_speech.added_first(target, revised.added, proposed)
            if first is not None:
                template, values = ADDED_FIRST, first
            else:
                template, values = ADDED, {"name": revised.added.name or revised.added.place_id}
    draft, via, advice = revised.draft, revised.via or [], revised.advisories
    return Plan(template, values=values, pending_question=question,
                apply=lambda ops, _computed: ops.revise_proposal(target.id, op, draft, via, new_id, advisories=advice))
