"""턴 취소, 버전 검사·멱등, 승인 게이트(절대 규칙 7·8, 승인 규칙).

모든 공개 메서드는 store.transaction() 안에서 읽기·검사·쓰기를 끝낸다. 안에서 await하지 않으므로
요청이 겹쳐도 검사와 쓰기 사이에 다른 요청의 쓰기가 끼어들지 않는다.

멱등 판정은 버전 검사보다 먼저 한다(schemas.py의 판정 순서 주석). 성공한 결과만 기록한다.
"""

import json
import uuid
from typing import Any, Callable, List, Optional, Tuple

from app import clock
from app.errors import ApiError
from app.events import EventBus
from app.fixtures import load
from app.metrics import MetricStore
from app.store import Idempotent, Store, TripRecord, TurnRecord
from schemas import (
    ChangeProposal,
    ConditionLedger,
    ConditionPatch,
    DecisionResult,
    ErrorCode,
    Itinerary,
    ItineraryCreate,
    MetricEvent,
    ProposalResult,
    RecommendRequest,
    RecommendResponse,
    RevertRequest,
    Trip,
    TripCondition,
    TripCreate,
    Turn,
    TurnCancel,
    TurnCreate,
    TurnReply,
)

LIVE_TURN_STATES = ("processing", "speaking")
DECISION_STATUS = {"approve": "approved", "reject": "rejected"}


def fingerprint(kind: str, body: Any, **path: Any) -> str:
    payload = body.model_dump(mode="json") if hasattr(body, "model_dump") else body
    return json.dumps({"kind": kind, "path": path, "body": payload}, sort_keys=True, ensure_ascii=False)


class Core:
    def __init__(self, store: Store, bus: EventBus, metrics: MetricStore) -> None:
        self.store = store
        self.bus = bus
        self.metrics = metrics

    # --- 공통 -----------------------------------------------------------------

    def _idempotent(self, request_id: str, fp: str, run: Callable[[], Any]) -> Tuple[Any, bool]:
        """같은 request_id·같은 지문이면 처음 결과, 다른 지문이면 REQUEST_ID_REUSED.
        처음이면 run()을 실행하고 성공한 결과만 기록한다. (결과, replayed)를 돌려준다."""
        key = "request:" + request_id
        seen = self.store.get_idempotent(key)
        if seen is not None:
            if seen.fingerprint != fp:
                raise ApiError(ErrorCode.REQUEST_ID_REUSED, "같은 request_id에 다른 요청", request_id)
            return seen.result, True
        result = run()
        self.store.put_idempotent(key, Idempotent(fp, result))
        return result, False

    def _trip(self, trip_id: str, request_id: Optional[str] = None, active: bool = True) -> TripRecord:
        record = self.store.get_trip(trip_id)
        if record is None:
            raise ApiError(ErrorCode.NOT_FOUND, "여행이 없습니다", request_id)
        if active and record.trip.status != "active":
            raise ApiError(ErrorCode.INVALID_STATE, "끝난 여행입니다", request_id)
        return record

    def _stale(self, request_id: str, current: int, what: str):
        return ApiError(
            ErrorCode.STALE_VERSION, what + " 버전이 바뀌었습니다", request_id, current_version=current
        )

    def _resolve(self, proposal: ChangeProposal, status: str, request_id: Optional[str],
                 itinerary_version: Optional[int] = None, input_mode: Optional[str] = None) -> ChangeProposal:
        proposal = proposal.model_copy(update={"status": status})
        self.store.put_proposal(proposal)
        record = self.store.get_trip(proposal.trip_id)
        if record is not None:
            self.bus.publish(
                record.trip.session_id,
                "proposal.resolved",
                {
                    "trip_id": proposal.trip_id,
                    "proposal_id": proposal.id,
                    "status": status,
                    "itinerary_version": itinerary_version,
                    "input_mode": input_mode,
                },
                request_id,
            )
        return proposal

    def _stale_open_proposals(self, trip_id: str, request_id: str, keep: Optional[str] = None) -> None:
        for proposal in self.store.proposals_for_trip(trip_id):
            if proposal.status == "open" and proposal.id != keep:
                self._resolve(proposal, "stale", request_id)

    def _open_proposal(self, record: TripRecord, request_id: str, trigger: str, reason: str,
                       proposed: Itinerary, created_by: Optional[str] = None) -> ChangeProposal:
        trip = record.trip
        proposal = ChangeProposal(
            id="proposal-" + uuid.uuid4().hex,
            trip_id=trip.id,
            itinerary_id=trip.itinerary_id,
            created_by_request_id=created_by or request_id,
            base_version=trip.itinerary_version,
            condition_version=record.ledger.version,
            trigger=trigger,
            reason=reason,
            diff={},
            violations=[],
            proposed=proposed,
            status="open",
        )
        self.store.put_proposal(proposal)
        self.bus.publish(trip.session_id, "proposal.open", {"trip_id": trip.id, "proposal": proposal}, request_id)
        return proposal

    def _set_trip(self, record: TripRecord, **update: Any) -> None:
        record.trip = record.trip.model_copy(update=update)
        self.store.put_trip(record)

    # --- 여행·조건·후보 ---------------------------------------------------------

    def create_trip(self, body: TripCreate) -> Trip:
        def run():
            trip_id = "trip-" + uuid.uuid4().hex
            trip = Trip(
                id=trip_id,
                session_id=body.session_id,
                status="active",
                condition_version=1,
                itinerary_id="itinerary-" + trip_id[5:],
                itinerary_version=0,
                started_at=clock.now(),
            )
            ledger = ConditionLedger(trip_id=trip_id, version=1, conditions=[])
            self.store.put_trip(TripRecord(trip=trip, ledger=ledger))
            return trip

        with self.store.transaction():
            trip, _ = self._idempotent(body.request_id, fingerprint("trip.create", body), run)
            return trip

    def get_ledger(self, trip_id: str) -> ConditionLedger:
        with self.store.transaction():
            return self._trip(trip_id, active=False).ledger

    def patch_conditions(self, trip_id: str, body: ConditionPatch) -> ConditionLedger:
        def run():
            record = self._trip(trip_id, body.request_id)
            ledger = record.ledger
            if body.base_version != ledger.version:
                raise self._stale(body.request_id, ledger.version, "조건 원장")
            version = ledger.version + 1
            now = clock.now()
            changed = {c.key for c in body.set} | set(body.remove)
            kept = [c for c in ledger.conditions if c.key not in changed]
            added = [
                TripCondition(**c.model_dump(), updated_at=now, version=version) for c in body.set
            ]
            record.ledger = ConditionLedger(trip_id=trip_id, version=version, conditions=kept + added)
            self._set_trip(record, condition_version=version)
            # 조건이 바뀌면 열린 변경안은 모두 stale(승인 규칙).
            self._stale_open_proposals(trip_id, body.request_id)
            self.bus.publish(
                record.trip.session_id,
                "condition.updated",
                {"ledger": record.ledger, "changed_keys": sorted(changed)},
                body.request_id,
            )
            return record.ledger

        with self.store.transaction():
            ledger, _ = self._idempotent(body.request_id, fingerprint("conditions.patch", body, trip_id=trip_id), run)
            return ledger

    def recommend(self, trip_id: str, body: RecommendRequest, compute: Callable[[TripRecord], RecommendResponse]) -> RecommendResponse:
        """compute는 M4(지금은 고정 데이터)다. 숫자·판정은 거기서 오고, 여기서는 버전만 붙인다."""

        def run():
            record = self._trip(trip_id, body.request_id)
            if body.base_version != record.ledger.version:
                raise self._stale(body.request_id, record.ledger.version, "조건 원장")
            list_version = (record.trip.list_version or 0) + 1
            raw = compute(record)
            candidates = [c.model_copy(update={"list_version": list_version}) for c in raw.candidates]
            response = raw.model_copy(update={
                "list_version": list_version,
                "condition_version": record.ledger.version,
                "candidates": candidates,
            })
            record.candidate_ids = [c.id for c in candidates]
            self._set_trip(record, list_version=list_version)
            return response

        with self.store.transaction():
            response, _ = self._idempotent(body.request_id, fingerprint("recommend", body, trip_id=trip_id), run)
            return response

    # --- 변경안 만들기 ----------------------------------------------------------

    def create_itinerary(self, body: ItineraryCreate, plan: Callable[[TripRecord], Itinerary],
                         created_by: Optional[str] = None) -> ProposalResult:
        """코스 초안. plan은 M5(지금은 고정 데이터)다. 승인 전에는 확정 일정을 바꾸지 않는다.
        created_by: 턴 파이프라인이 부를 때 그 턴의 request_id. 턴이 취소되면 이 변경안도 취소된다."""

        def run():
            record = self._trip(body.trip_id, body.request_id)
            current = record.trip.list_version
            if current is None or body.list_version != current:
                raise self._stale(body.request_id, current or 0, "후보 목록")
            unknown = [c for c in body.candidate_ids if c not in record.candidate_ids]
            if unknown or not body.candidate_ids:
                raise ApiError(ErrorCode.VALIDATION_ERROR, "현재 후보 목록에 없는 후보: " + ", ".join(unknown),
                               body.request_id)
            proposed = self._draft(record, plan(record))
            return ProposalResult(proposal=self._open_proposal(
                record, body.request_id, "user", "코스 초안", proposed, created_by))

        with self.store.transaction():
            result, replayed = self._idempotent(body.request_id, fingerprint("itinerary.create", body), run)
            return result.model_copy(update={"replayed": replayed})

    def revert(self, trip_id: str, body: RevertRequest, created_by: Optional[str] = None) -> ProposalResult:
        def run():
            record = self._trip(trip_id, body.request_id)
            current = record.trip.itinerary_version
            if body.base_version != current:
                raise self._stale(body.request_id, current, "일정")
            target = body.target_version if body.target_version is not None else current - 1
            if current == 0 or target not in record.itineraries or target == current:
                raise ApiError(ErrorCode.INVALID_STATE, "되돌릴 확정 일정이 없습니다", body.request_id)
            proposed = self._draft(record, record.itineraries[target])
            reason = "{}번 확정 일정으로 되돌리기".format(target)
            return ProposalResult(proposal=self._open_proposal(
                record, body.request_id, "revert", reason, proposed, created_by))

        with self.store.transaction():
            result, replayed = self._idempotent(body.request_id, fingerprint("revert", body, trip_id=trip_id), run)
            return result.model_copy(update={"replayed": replayed})

    def _draft(self, record: TripRecord, itinerary: Itinerary) -> Itinerary:
        return itinerary.model_copy(update={
            "id": record.trip.itinerary_id,
            "version": record.trip.itinerary_version + 1,
            "status": "draft",
            "condition_version": record.ledger.version,
        })

    # --- 승인 게이트 -------------------------------------------------------------

    def decide(self, proposal_id: str, request_id: str, base_version: int, decision: str,
               input_mode: str, fp: str, itinerary_id: Optional[str] = None) -> DecisionResult:
        """음성·터치가 같이 쓰는 승인 게이트. moving은 보지 않는다."""
        with self.store.transaction():
            proposal = self.store.get_proposal(proposal_id)
            if proposal is None or (itinerary_id is not None and proposal.itinerary_id != itinerary_id):
                raise ApiError(ErrorCode.NOT_FOUND, "변경안이 없습니다", request_id)

            # 1) 같은 request_id
            seen = self.store.get_idempotent("request:" + request_id)
            if seen is not None:
                if seen.fingerprint != fp:
                    raise ApiError(ErrorCode.REQUEST_ID_REUSED, "같은 request_id에 다른 요청", request_id)
                return seen.result.model_copy(update={"replayed": True})

            # 2) 다른 request_id, 이미 결정된 변경안
            if proposal.status in ("approved", "rejected"):
                done = self.store.get_idempotent("decision:" + proposal_id)
                if done is not None and DECISION_STATUS.get(decision) == proposal.status:
                    return done.result.model_copy(update={"replayed": True})
                raise ApiError(ErrorCode.PROPOSAL_NOT_OPEN, "이미 처리된 변경안입니다", request_id)

            # 3) stale·cancelled
            if proposal.status != "open":
                raise ApiError(ErrorCode.PROPOSAL_NOT_OPEN, "열려 있지 않은 변경안입니다", request_id)

            record = self._trip(proposal.trip_id, request_id)

            # 4) 버전. 승인 직전에 다른 요청으로 확정 버전이 바뀌었으면 거부한다(R-15).
            current = record.trip.itinerary_version
            if base_version != current or proposal.base_version != current:
                if proposal.base_version != current:
                    self._resolve(proposal, "stale", request_id)
                raise self._stale(request_id, current, "일정")
            if proposal.condition_version != record.ledger.version:
                self._resolve(proposal, "stale", request_id)
                raise ApiError(ErrorCode.PROPOSAL_NOT_OPEN, "조건이 바뀌어 변경안이 무효가 됐습니다", request_id)

            # 5) 음성 승인은 열린 변경안이 정확히 1개일 때만(승인 규칙)
            if decision == "approve" and input_mode == "voice":
                open_count = sum(1 for p in self.store.proposals_for_trip(record.trip.id) if p.status == "open")
                if open_count != 1:
                    raise ApiError(ErrorCode.AMBIGUOUS_TARGET, "어느 변경안인지 다시 물어야 합니다", request_id)

            result = self._apply_decision(record, proposal, decision, input_mode, request_id)
            self.store.put_idempotent("request:" + request_id, Idempotent(fp, result))
            if decision in DECISION_STATUS:
                self.store.put_idempotent("decision:" + proposal_id, Idempotent(fp, result))
            return result

    def _apply_decision(self, record: TripRecord, proposal: ChangeProposal, decision: str,
                        input_mode: str, request_id: str) -> DecisionResult:
        if decision == "hold":
            return DecisionResult(proposal=proposal)
        if decision == "reject":
            return DecisionResult(proposal=self._resolve(proposal, "rejected", request_id, input_mode=input_mode))

        itinerary = proposal.proposed.model_copy(update={"status": "confirmed"})
        record.itineraries[itinerary.version] = itinerary
        self._set_trip(record, itinerary_version=itinerary.version)
        # 같은 확정 버전을 기반으로 한 다른 변경안은 더 이상 유효하지 않다.
        self._stale_open_proposals(record.trip.id, request_id, keep=proposal.id)
        self.bus.publish(
            record.trip.session_id,
            "itinerary.updated",
            {"trip_id": record.trip.id, "itinerary": itinerary},
            request_id,
        )
        approved = self._resolve(proposal, "approved", request_id, itinerary.version, input_mode)
        return DecisionResult(proposal=approved, itinerary=itinerary)

    def end_trip(self, trip_id: str) -> Trip:
        """여행 상태만 ended로 바꾼다. 종료 요청의 버전 검사는 정하지 않았다(Fable 검토 중)."""
        with self.store.transaction():
            record = self._trip(trip_id, active=False)
            if record.trip.status == "active":
                self._set_trip(record, status="ended", ended_at=clock.now())
                for proposal in self.store.proposals_for_trip(trip_id):
                    if proposal.status == "open":
                        self._resolve(proposal, "cancelled", None)
            return record.trip

    # --- 턴 -------------------------------------------------------------------

    def create_turn(self, body: TurnCreate) -> Turn:
        with self.store.transaction():
            fp = fingerprint("turn.create", body)
            seen = self.store.get_idempotent("request:" + body.request_id)
            if seen is not None:
                if seen.fingerprint != fp:
                    raise ApiError(ErrorCode.REQUEST_ID_REUSED, "같은 request_id에 다른 요청", body.request_id)
                return self.store.get_turn(body.id).turn  # 지금 상태(취소됐으면 cancelled)
            if self.store.turn_tombstone(body.id) is not None:
                raise ApiError(ErrorCode.TURN_CANCELLED, "이미 취소된 턴입니다", body.request_id)
            if self.store.get_turn(body.id) is not None:
                raise ApiError(ErrorCode.INVALID_STATE, "이미 있는 턴 ID입니다", body.request_id)

            turn = Turn(
                id=body.id,
                session_id=body.session_id,
                request_id=body.request_id,
                supersedes=body.supersedes,
                state="processing",
                input_mode=body.input_mode,
                text=body.text,
                created_at=clock.now(),
            )
            self.store.put_turn(TurnRecord(turn=turn))
            self.store.put_idempotent("request:" + body.request_id, Idempotent(fp, turn))
            if body.supersedes:
                reason = "barge_in" if body.barge_in else "new_request"
                self._cancel(body.supersedes, reason, body.request_id)
            self._publish_turn(turn, body.request_id)
            return turn

    def cancel_turn(self, turn_id: str, body: TurnCancel) -> Optional[Turn]:
        """모르는 ID면 기록만 하고 None을 돌려준다(뒤늦은 생성 요청은 TURN_CANCELLED)."""
        with self.store.transaction():
            return self._cancel(turn_id, body.reason, None)

    def _cancel(self, turn_id: str, reason: str, request_id: Optional[str]) -> Optional[Turn]:
        record = self.store.get_turn(turn_id)
        if record is None:
            self.store.tombstone_turn(turn_id, reason)
            return None
        if record.turn.state not in LIVE_TURN_STATES:
            return record.turn  # 이미 cancelled·failed면 그대로(멱등)
        record.turn = record.turn.model_copy(update={"state": "cancelled"})
        record.cancel_reason = reason
        self.store.put_turn(record)
        # 그 턴이 만든 열린 변경안도 함께 취소한다.
        for proposal in self.store.proposals_created_by(record.turn.request_id):
            if proposal.status == "open":
                self._resolve(proposal, "cancelled", request_id)
        self._publish_turn(record.turn, request_id or record.turn.request_id)
        return record.turn

    def _publish_turn(self, turn: Turn, request_id: Optional[str], **data: Any) -> None:
        self.bus.publish(turn.session_id, "turn.state", {"turn_id": turn.id, "state": turn.state, **data}, request_id)

    # --- 턴 결과(파이프라인이 부른다) -------------------------------------------

    def commit_turn(self, turn_id: str, apply: Optional[Callable[[], Any]] = None,
                    reply: Optional[TurnReply] = None) -> Any:
        """턴 처리 결과를 반영한다. 턴이 취소됐으면 apply를 실행하지 않고 TURN_CANCELLED.

        apply는 상태를 바꾸는 작업(조건 변경, 변경안 열기 등)이다. 턴 상태 확인과 같은 트랜잭션 안에서
        실행하므로 확인한 뒤 취소가 끼어들어 늦은 결과가 반영되는 일이 없다.
        """
        with self.store.transaction():
            record = self.store.get_turn(turn_id)
            if record is None:
                raise ApiError(ErrorCode.NOT_FOUND, "턴이 없습니다")
            if record.turn.state == "cancelled":
                self._discard_late(record)
                raise ApiError(ErrorCode.TURN_CANCELLED, "취소된 턴의 늦은 결과를 버렸습니다", record.turn.request_id)
            if record.turn.state != "processing":
                raise ApiError(ErrorCode.INVALID_STATE, "이미 결과가 반영된 턴입니다", record.turn.request_id)
            result = apply() if apply is not None else None
            record.turn = record.turn.model_copy(update={"state": "speaking"})
            self.store.put_turn(record)
            self._publish_turn(record.turn, record.turn.request_id, reply=reply)
            return result

    def fail_turn(self, turn_id: str, error: ApiError) -> None:
        with self.store.transaction():
            record = self.store.get_turn(turn_id)
            if record is None or record.turn.state != "processing":
                if record is not None and record.turn.state == "cancelled":
                    self._discard_late(record)
                return
            record.turn = record.turn.model_copy(update={"state": "failed"})
            self.store.put_turn(record)
            response = {"code": error.code, "message": error.message, "request_id": record.turn.request_id}
            self._publish_turn(record.turn, record.turn.request_id, error=response)

    def _discard_late(self, record: TurnRecord) -> None:
        turn = record.turn
        self.metrics.add(MetricEvent(
            session_id=turn.session_id,
            request_id=turn.request_id,
            type="late_result_discarded",
            input_mode=turn.input_mode,
            simulated=False,
            result="fail",
            t_result=clock.now(),
            payload={"turn_id": turn.id, "turn_state": turn.state, "error_code": ErrorCode.TURN_CANCELLED.value},
        ))

    # --- 조회(테스트·디버그) ----------------------------------------------------

    def turn(self, turn_id: str) -> Optional[Turn]:
        record = self.store.get_turn(turn_id)
        return record.turn if record else None

    def proposals(self, trip_id: str) -> List[ChangeProposal]:
        return self.store.proposals_for_trip(trip_id)
