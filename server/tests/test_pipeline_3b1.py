"""대화 파이프라인 단위 3-B1: 조건 반영 틀(apply_patch, Projection).

조건 변경은 잠금 밖에서 basis.project()로 다음 원장(Projection)을 만들고, 계산은 그 원장으로 하고,
반영은 한 commit_turn 안에서 ops.patch_conditions(projection) → ops.set_candidates(후보, projection 버전)로 한다.
"""

import asyncio
import itertools
from datetime import datetime, timezone

import pytest

import schemas as s
import stubs
from app.core import Projection, apply_patch
from app.errors import ApiError
from app.main import fixed_recommend
from app.pipeline import NOT_READY, Chained, Pipeline, Plan, chain_apply, chain_compute, conditions_only_apply
from gate_helpers import condition, fresh_core, plan

_ids = itertools.count(1)
REPLY = s.TurnReply(template_id="t", text="네")
T0 = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)


# --- 도구 ----------------------------------------------------------------------


class FixedM2:
    """정한 의도를 돌려주고 문장은 stub M2로 만든다. render 때 hook을 부른다(반영 직전에 끼어들기)."""

    def __init__(self, hook=None):
        self.hook = hook

    async def understand(self, text, ctx):
        return s.Intent(type=s.IntentType.SET_CONDITION, confidence=1.0, source="rule")

    async def render(self, template_id, values):
        if self.hook:
            self.hook(template_id)
        return stubs.load("m2").render(template_id, values)


def new_turn(core, turn_id=None):
    turn_id = turn_id or "t-%d" % next(_ids)
    core.create_turn(s.TurnCreate(id=turn_id, session_id="s", request_id="req-" + turn_id, input_mode="voice",
                                  text="전시 위주로", barge_in=False))
    return turn_id


def run(core, route, m2=None, turn_id=None):
    turn_id = turn_id or new_turn(core)
    asyncio.run(Pipeline(core, m2=lambda: m2 or FixedM2(), route=route).run(turn_id))
    return turn_id


def chain_route(sets, removes=(), recommend=fixed_recommend, seen=None):
    """조건 변경 → 계산 1단계(recommend) → 한 번에 반영하는 경로. seen에 만든 projection을 모은다."""

    def route(intent, ctx):
        projection = ctx.basis.project(sets, removes, now=ctx.now)
        if seen is not None:
            seen.append(projection)
        return Plan(NOT_READY, compute=chain_compute(projection, recommend), apply=chain_apply(projection))

    return route


def state(core, trip):
    record = core.store.get_trip(trip.id)
    return record.ledger.version, record.trip.list_version, record.candidates


def types(core, request_id=None):
    return [e.type for e in core.bus.history("s")
            if e.type != "turn.state" and (request_id is None or e.request_id == request_id)]


def push_condition(core, trip, key):
    """다른 요청(REST)이 조건 원장을 올린다."""
    version = core.get_ledger(trip.id).version
    return core.patch_conditions(trip.id, s.ConditionPatch(request_id="other-" + key, base_version=version,
                                                           set=[condition(key)]))


# --- ① apply_patch는 순수 함수이고 기존 조건 패치와 같다 ------------------------------


def ledger_v3():
    core, trip = fresh_core()
    push_condition(core, trip, "a")
    push_condition(core, trip, "b")
    return core, trip, core.get_ledger(trip.id)


def test_apply_patch_does_not_change_inputs_and_is_deterministic():
    _, _, ledger = ledger_v3()
    before = ledger.model_dump()
    sets = [condition("a", "새 값"), condition("c")]
    sets_before = [c.model_dump() for c in sets]

    first = apply_patch(ledger, sets, ["b"], T0)
    second = apply_patch(ledger, sets, ["b"], T0)

    assert ledger.model_dump() == before
    assert [c.model_dump() for c in sets] == sets_before
    assert first == second
    assert first.version == ledger.version + 1
    # 결과가 입력의 조건 객체를 공유하지 않는다(나중에 결과를 바꿔도 입력이 바뀌지 않는다)
    assert not any(a is b for a in first.conditions for b in ledger.conditions)


@pytest.mark.parametrize("sets,removes", [
    ([condition("place_type", "전시")], []),            # 새 키
    ([condition("a", "덮어쓰기")], []),                  # 기존 키 덮어쓰기
    ([], ["a"]),                                         # 지우기
    ([condition("c"), condition("b", 3)], ["a"]),        # 섞기
])
def test_apply_patch_matches_existing_patch(sets, removes):
    core, trip, before = ledger_v3()
    after = core.patch_conditions(trip.id, s.ConditionPatch(request_id="p", base_version=before.version,
                                                            set=sets, remove=removes))
    now = next((c.updated_at for c in after.conditions if c.version == after.version), T0)
    assert apply_patch(before, sets, removes, now) == after


def test_projection_is_basis_plus_one_and_is_not_stored():
    core, trip = fresh_core()
    basis = core.snapshot(trip.id)
    projection = basis.project([condition("place_type", "전시")], ["없음"], now=T0)
    assert isinstance(projection, Projection)
    assert projection.ledger.version == basis.condition_version + 1 == projection.base_version + 1
    assert projection.changed_keys == ["place_type", "없음"]
    assert projection.sets == (condition("place_type", "전시"),) and projection.removes == ("없음",)
    assert basis.ledger.version == 1 and core.get_ledger(trip.id).version == 1  # 저장하지 않는다
    assert "condition.updated" not in types(core)


# --- ② 조건 변경 + 후보 저장은 한 번에. 취소되면 둘 다 남지 않는다 ----------------------


def test_condition_change_and_candidates_commit_together():
    core, trip = fresh_core()
    turn_id = run(core, chain_route([condition("place_type", "전시")]))

    version, list_version, candidates = state(core, trip)
    assert (version, list_version) == (2, 2)
    assert candidates and all(c.list_version == 2 for c in candidates)
    request_id = core.turn(turn_id).request_id
    assert types(core, request_id) == ["condition.updated", "candidates.ready"]
    ready = [e for e in core.bus.history("s") if e.type == "candidates.ready"][-1]
    assert ready.data.condition_version == 2
    history = [e.type for e in core.bus.history("s") if e.request_id == request_id]
    assert history[-1] == "turn.state" and core.turn(turn_id).state == "speaking"


def test_cancel_during_compute_leaves_neither():
    core, trip = fresh_core()
    turn_id = new_turn(core)

    def recommend(ledger):
        core.cancel_turn(turn_id, s.TurnCancel(reason="user"))
        return fixed_recommend(ledger)

    run(core, chain_route([condition("place_type", "전시")], recommend=recommend), turn_id=turn_id)
    assert state(core, trip)[:2] == (1, 1)
    assert types(core, core.turn(turn_id).request_id) == []
    assert core.turn(turn_id).state == "cancelled"


def test_cancel_right_before_commit_leaves_neither():
    core, trip = fresh_core()
    turn_id = new_turn(core)
    m2 = FixedM2(hook=lambda _template: core.cancel_turn(turn_id, s.TurnCancel(reason="user")))

    run(core, chain_route([condition("place_type", "전시")]), m2=m2, turn_id=turn_id)
    assert state(core, trip)[:2] == (1, 1)
    assert types(core, core.turn(turn_id).request_id) == []
    assert core.turn(turn_id).state == "cancelled"


def test_failure_after_patch_inside_apply_leaves_neither():
    core, trip = fresh_core()
    turn_id = new_turn(core)
    basis = core.snapshot(trip.id)
    projection = basis.project([condition("place_type", "전시")], (), now=T0)

    def apply(ops):
        ops.patch_conditions(projection)
        ops.set_candidates(fixed_recommend(projection.ledger), basis.condition_version)  # 옛 버전 → STALE

    with pytest.raises(ApiError) as failed:
        core.commit_turn(turn_id, basis, REPLY, apply=apply, seen=None)
    assert failed.value.code == s.ErrorCode.STALE_VERSION
    assert state(core, trip)[:2] == (1, 1)
    assert "condition.updated" not in types(core)


def test_compute_failure_applies_conditions_only():
    core, trip = fresh_core()

    def broken(_ledger):  # 3-B2: 엔진 실패는 ApiError로 온다(그 밖의 예외는 코드 잘못이라 턴이 failed)
        raise ApiError(s.ErrorCode.PROVIDER_UNAVAILABLE, "engine down")

    run(core, chain_route([condition("place_type", "전시")], recommend=broken))
    version, list_version, _ = state(core, trip)
    assert (version, list_version) == (2, 1)
    assert "condition.updated" in types(core) and "candidates.ready" not in types(core)


def test_conditions_only_apply_path():
    core, trip = fresh_core()

    def route(intent, ctx):
        return Plan(NOT_READY, apply=conditions_only_apply(ctx.basis.project([condition("place_type", "전시")], (), now=T0)))

    run(core, route)
    assert state(core, trip)[:2] == (2, 1)


def test_chain_apply_without_candidates_patches_only():
    core, trip = fresh_core()
    basis = core.snapshot(trip.id)
    projection = basis.project([condition("x")], (), now=T0)
    turn_id = new_turn(core)
    core.commit_turn(turn_id, basis, REPLY, apply=lambda ops: chain_apply(projection)(ops, Chained(error="boom")), seen=None)
    assert state(core, trip)[:2] == (2, 1)


def test_chain_compute_has_no_side_effects():
    core, trip = fresh_core()
    basis = core.snapshot(trip.id)
    projection = basis.project([condition("x")], (), now=T0)
    before = projection.ledger.model_dump()

    def meddling(ledger):
        ledger.conditions.clear()  # 계산이 받은 원장을 바꿔도
        return fixed_recommend(ledger)

    result = asyncio.run(chain_compute(projection, meddling)(None))
    assert result.candidates and result.error is None
    assert projection.ledger.model_dump() == before  # projection은 그대로
    assert state(core, trip)[:2] == (1, 1)          # 저장소도 그대로


def test_condition_change_stales_open_proposals():
    core, trip = fresh_core()
    proposal = plan(core, trip, "plan-1")
    run(core, chain_route([condition("place_type", "전시")]))
    assert core.store.get_proposal(proposal.id).status == "stale"


# --- ③ 옛 원장으로 계산한 후보는 STALE_VERSION -----------------------------------


def test_candidates_from_old_ledger_are_stale():
    core, trip = fresh_core()
    basis = core.snapshot(trip.id)
    candidates = fixed_recommend(basis.ledger)  # v1로 계산
    push_condition(core, trip, "other")         # 그사이 v2
    turn_id = new_turn(core)
    with pytest.raises(ApiError) as failed:
        core.commit_turn(turn_id, core.snapshot(trip.id), REPLY,
                         apply=lambda ops: ops.set_candidates(candidates, basis.condition_version), seen=None)
    assert failed.value.code == s.ErrorCode.STALE_VERSION
    assert state(core, trip)[:2] == (2, 1)


def test_candidates_with_current_version_are_saved():
    core, trip = fresh_core()
    basis = core.snapshot(trip.id)
    turn_id = new_turn(core)
    response = core.commit_turn(turn_id, basis, REPLY,
                                apply=lambda ops: ops.set_candidates(fixed_recommend(basis.ledger), 1), seen=None)
    assert response.condition_version == 1 and response.list_version == 2


# --- ④ 저장한 원장의 updated_at은 계산에 쓴 값과 같다 -----------------------------


def test_stored_ledger_is_the_projection_ledger():
    core, trip = fresh_core()
    seen, computed_with = [], []

    def recommend(ledger):
        computed_with.append(ledger)
        return fixed_recommend(ledger)

    run(core, chain_route([condition("place_type", "전시")], recommend=recommend, seen=seen))
    stored = core.get_ledger(trip.id)
    assert stored == seen[0].ledger == computed_with[0]
    assert [c.updated_at for c in stored.conditions] == [c.updated_at for c in computed_with[0].conditions]


def test_patch_does_not_rebuild_updated_at():
    core, trip = fresh_core()
    basis = core.snapshot(trip.id)
    projection = basis.project([condition("place_type", "전시")], (), now=T0)  # 지금과 다른 시각
    turn_id = new_turn(core)
    core.commit_turn(turn_id, basis, REPLY, apply=lambda ops: ops.patch_conditions(projection), seen=None)
    stored = core.get_ledger(trip.id)
    assert [c.updated_at for c in stored.conditions if c.key == "place_type"] == [T0]
    assert stored == projection.ledger


# --- ⑤ 동시 요청이 원장을 먼저 올리면 projection 반영은 STALE_VERSION, 아무것도 안 남김 ---


def test_race_projection_after_other_patch_is_stale():
    core, trip = fresh_core()
    basis = core.snapshot(trip.id)
    projection = basis.project([condition("place_type", "전시")], (), now=T0)
    candidates = fixed_recommend(projection.ledger)
    push_condition(core, trip, "first")  # 다른 요청이 먼저 v2
    turn_id = new_turn(core)

    def apply(ops):
        ops.patch_conditions(projection)
        ops.set_candidates(candidates, projection.ledger.version)

    with pytest.raises(ApiError) as failed:
        core.commit_turn(turn_id, basis, REPLY, apply=apply, seen=None)
    assert failed.value.code == s.ErrorCode.STALE_VERSION
    ledger = core.get_ledger(trip.id)
    assert ledger.version == 2 and [c.key for c in ledger.conditions] == ["first"]
    assert state(core, trip)[1] == 1
    assert types(core, "req-" + turn_id) == []


def test_race_two_turns_same_basis_second_is_stale():
    core, trip = fresh_core()
    basis = core.snapshot(trip.id)
    first, second = basis.project([condition("a")], (), now=T0), basis.project([condition("b")], (), now=T0)
    t1, t2 = new_turn(core), new_turn(core)
    core.commit_turn(t1, basis, REPLY, apply=lambda ops: chain_apply(first)(ops, None), seen=None)
    with pytest.raises(ApiError) as failed:
        core.commit_turn(t2, basis, REPLY, apply=lambda ops: chain_apply(second)(ops, None), seen=None)
    assert failed.value.code == s.ErrorCode.STALE_VERSION
    assert [c.key for c in core.get_ledger(trip.id).conditions] == ["a"]


def test_projection_from_older_basis_is_stale_even_with_newer_basis():
    """projection과 basis를 다른 시점에서 가져와 섞어도 옛 원장이 저장되지 않는다."""
    core, trip = fresh_core()
    old = core.snapshot(trip.id).project([condition("old")], (), now=T0)
    push_condition(core, trip, "first")
    turn_id = new_turn(core)
    with pytest.raises(ApiError) as failed:
        core.commit_turn(turn_id, core.snapshot(trip.id), REPLY, apply=lambda ops: ops.patch_conditions(old), seen=None)
    assert failed.value.code == s.ErrorCode.STALE_VERSION
    assert core.get_ledger(trip.id).version == 2


def test_second_patch_in_same_apply_is_internal_error():
    core, trip = fresh_core()
    basis = core.snapshot(trip.id)
    projection = basis.project([condition("a")], (), now=T0)
    turn_id = new_turn(core)

    def apply(ops):
        ops.patch_conditions(projection)
        ops.patch_conditions(projection)

    with pytest.raises(ApiError) as failed:
        core.commit_turn(turn_id, basis, REPLY, apply=apply, seen=None)
    assert failed.value.code == s.ErrorCode.INTERNAL  # 3-B2: 코드 잘못이라 STALE(재시도)이 아니라 내부 오류
    assert core.get_ledger(trip.id).version == 1


def test_pipeline_race_retries_with_new_projection():
    """계산 중 다른 요청이 원장을 올리면 반영이 STALE → 새 문맥으로 projection을 다시 만들어 1번 다시 한다."""
    core, trip = fresh_core()
    seen, raced = [], []

    def recommend(ledger):
        if not raced:
            raced.append(1)
            push_condition(core, trip, "first")
        return fixed_recommend(ledger)

    turn_id = run(core, chain_route([condition("place_type", "전시")], recommend=recommend, seen=seen))
    assert [p.base_version for p in seen] == [1, 2]
    ledger = core.get_ledger(trip.id)
    assert ledger.version == 3 and sorted(c.key for c in ledger.conditions) == ["first", "place_type"]
    assert ledger == seen[1].ledger
    assert state(core, trip)[1] == 2 and core.turn(turn_id).state == "speaking"


def test_pipeline_race_twice_apologizes_and_leaves_nothing():
    core, trip = fresh_core()
    count = itertools.count()

    def recommend(ledger):
        push_condition(core, trip, "k%d" % next(count))  # 매번 먼저 올린다
        return fixed_recommend(ledger)

    turn_id = run(core, chain_route([condition("place_type", "전시")], recommend=recommend))
    ledger = core.get_ledger(trip.id)
    assert "place_type" not in [c.key for c in ledger.conditions] and ledger.version == 3
    assert state(core, trip)[1] == 1
    assert types(core, core.turn(turn_id).request_id) == []
    assert core.turn_record(turn_id).reply.template_id == "sorry.retry"
