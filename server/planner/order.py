"""코스 초안 순서 고치기(계약 1.6): move(한 곳을 정한 자리로 옮기기)·fastest(빠른 순서). 개발 A가 더한 파일이다.

planner/revise.py(개발 C)의 revise_draft가 머리의 한 줄 분기로 이 파일을 부른다. 계산은 travel/engine의 plan_best다.
- move: 남은 방문지(이미 들른 곳은 그대로 앞에 둔다)에서 place_id를 to_rank 자리(남은 방문지 기준 1부터)로 옮기고
  그 순서 그대로 계산한다(plan_best fixed_order=True).
- fastest: 남은 방문지의 순서를 엔진이 고른다(plan_best fixed_order=False: 위반이 가장 적고 귀가가 가장 이른 순서).
- remove_stop(계약 1.5에 있던 연산, 2026-12-21 주인 결정으로 켬): 남은 방문지에서 place_id를 빼고 나머지 순서 그대로 계산한다
  (plan_best fixed_order=True). 남은 방문지가 하나뿐이면 뺄 수 없다(INVALID_STATE).
숫자(도착·출발·귀가 예정)는 엔진 값 그대로다. return_delta_min만 분 아래를 버린 두 귀가 시각의 차이로 센다(_shown_delta, 화면의
두 시각과 같게). core를 부르지 않는다(규칙 13).
코스 귀가 판정의 여유 숫자(ConditionCheck.slack_min, 1.6.2)도 같은 기준으로 여기서 센다(return_slack, 모든 코스 변환에서
travel.bridge.to_itinerary가 부른다).

개발 C에게: planner/revise.py에 넣은 줄은 revise_draft 머리의 `if op in ORDER_OPS: return order.revise(...)` 하나와
함수 머리의 `to_rank` 키워드 인자다. 끄려면 그 분기를 지우면 된다(그러면 move·fastest는 아래 INVALID_STATE로 거절된다).
지우려면 이 파일과 그 분기·import 한 줄을 지운다.
"""

from typing import List, Optional

from app.errors import ApiError
from schemas import ConditionLedger, ErrorCode, Itinerary
from stubs.types import ProposalDraft
from travel.bridge import Call, to_engine_itinerary, to_itinerary
from travel.engine.schemas import PlanDiff, PlanStopInput

ORDER_OPS = ("move", "fastest")
REMOVE_OP = "remove_stop"
EDIT_OPS = ORDER_OPS + (REMOVE_OP,)  # planner/revise.py가 이 파일로 넘기는 연산
MOVE_REASON = "방문 순서 옮기기"
FASTEST_REASON = "빠른 순서로 바꾸기"
REMOVE_REASON = "방문지 빼기"


def moved(ids: List[str], place_id: Optional[str], to_rank: Optional[int]) -> List[str]:
    """ids(남은 방문지 순서)에서 place_id를 to_rank 자리(1부터)로 옮긴 순서. 없는 곳·범위 밖이면 ValueError."""
    if place_id not in ids or to_rank is None or not 1 <= to_rank <= len(ids):
        raise ValueError("옮길 곳이나 자리가 남은 방문지에 없다")
    rest = [i for i in ids if i != place_id]
    return rest[:to_rank - 1] + [place_id] + rest[to_rank - 1:]


def revise(op: str, itinerary: Itinerary, snapshot: ConditionLedger, place_id: Optional[str] = None,
           to_rank: Optional[int] = None) -> ProposalDraft:
    """itinerary는 고칠 초안(ChangeProposal.proposed). 만들 수 없으면 ApiError다."""
    if op not in EDIT_OPS:
        raise ApiError(ErrorCode.INVALID_STATE, "순서 고치기가 아닙니다")
    call = Call(snapshot)
    # 남은 방문지는 core._order_target과 같은 기준(초안의 visited)이다. 초안을 만든 뒤 출발해 다녀온 곳이 생겼으면 순번이
    # 어긋나므로 고치지 않는다(초안을 다시 만들어야 한다).
    gone = [x.place_id for x in itinerary.stops if not x.visited and x.place_id in call.ctx.visited_ids]
    if gone:
        raise ApiError(ErrorCode.INVALID_STATE, "초안을 만든 뒤 다녀온 곳이 있습니다. 코스를 다시 만들어 주세요")
    course = to_engine_itinerary(itinerary)
    visited = [x for x in course.stops if x.visited]
    left = [x for x in course.stops if not x.visited]
    if len(left) < 2:
        raise ApiError(ErrorCode.INVALID_STATE, "순서를 바꿀 방문지가 둘 이상 있어야 합니다" if op != REMOVE_OP
                       else "남은 방문지가 하나뿐이라 뺄 수 없습니다")
    if op == REMOVE_OP:
        if place_id not in [x.place_id for x in left]:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "남은 방문지에 없는 곳입니다")
        left = [x for x in left if x.place_id != place_id]
    if op == "move":
        try:
            order = moved([x.place_id for x in left], place_id, to_rank)
        except ValueError as exc:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "옮길 곳이나 자리가 남은 방문지에 없습니다") from exc
        by_id = {x.place_id: x for x in left}
        left = [by_id[i] for i in order]
    places = call.find([x.place_id for x in left])
    stops = [PlanStopInput(place=p, dwell=x.dwell, required=x.required) for p, x in zip(places, left)]
    with call.errors():
        found = call.engine.plan_best(stops, call.position, call.ctx.home, call.snapshot, course.id,
                                      course.version + 1, fixed_order=(op != "fastest"))
    after = found.itinerary.model_copy(update={"stops": visited + found.itinerary.stops})
    before_ids = [x.place_id for x in course.stops if not x.visited]
    after_ids = [x.place_id for x in found.itinerary.stops]
    kept = [i for i in before_ids if i in after_ids]
    diff = PlanDiff(kept_place_ids=kept, removed_place_ids=[i for i in before_ids if i not in after_ids],
                    order_changed=after_ids != kept,
                    return_eta_before=course.return_eta, return_eta_after=after.return_eta,
                    return_delta_min=_shown_delta(course.return_eta, after.return_eta))
    return {"proposed": to_itinerary(after, snapshot, call.places),
            "reason": {"move": MOVE_REASON, "fastest": FASTEST_REASON}.get(op, REMOVE_REASON),
            "diff": diff.model_dump(mode="json"), "violations": []}  # 위반은 M6가 proposed.checks에서 뽑는다


def _shown_delta(before, after) -> Optional[int]:
    """move·fastest의 귀가 차이(양수는 늦어짐): 분 아래를 버린 두 귀가 시각의 차이다.

    화면은 두 순서의 귀가 시각을 분까지(초를 버리고) 나란히 보여 주므로, 차이도 같은 시각으로 세야 두 숫자가 맞는다.
    초 차이를 올림하면(_delta) 14:52:50 → 14:53:51처럼 61초 늦어진 것이 "2분"이 되어 화면의 14:52 / 14:53과 어긋난다.
    """
    if before is None or after is None:
        return None
    return int((_minute(after) - _minute(before)).total_seconds() // 60)


def return_slack(slack: Optional[int], eta) -> Optional[int]:
    """코스 귀가 판정의 ConditionCheck.slack_min(계약 1.6.2): 귀가 조건 시각 − 분 아래를 버린 예상 귀가(분).
    양수는 여유, 음수는 늦음. travel.bridge.to_itinerary가 return_by 판정에만 부른다.

    _shown_delta와 같은 이유로 화면의 시각으로 센다: 화면은 예상 귀가를 분까지 보여 주므로 "17:55 · 5분 여유"가 맞아야 한다.
    엔진 판정(conditions._return_by)의 slack은 초까지 센 차이의 내림이라, 예상 귀가에 초가 있으면 화면보다 1분 작다
    (18:00 − 17:55:30 → 4). 귀가 조건 시각은 늘 분 단위("HH:MM" → app.times.due_at)이므로 조건 값을 다시 읽지 않고
    그 1분만 되돌린다. 엔진이 여유를 내지 않았으면(조건 값·예상 귀가를 몰라 unknown) None이다.
    """
    if slack is None or eta is None:
        return None
    return slack + (1 if eta != _minute(eta) else 0)


def _minute(at):
    return at.replace(second=0, microsecond=0)


def _delta(before, after) -> Optional[int]:
    from planner.revise import _delta as delta  # 같은 올림 규칙(개발 C 파일의 함수를 그대로 쓴다). planner/demo_rest.py가 쓴다
    return delta(before, after)
