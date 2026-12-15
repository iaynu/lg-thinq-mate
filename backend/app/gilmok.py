import asyncio
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException

from .detours import CHECKING
from .gilmok_engine import (BAKERY, CAFE, MART, MARGIN_MIN, RETURN_BASE_ETA, Stop, compare_stops, default_dwell,
                            understand_request, video_id)

SCENES = {"save": (0, 21 * 60 + 30), "outbound": (1, 10 * 60 + 25), "return": (1, 16 * 60 + 33),
          "visit": (1, 16 * 60 + 40), "extend": (1, 16 * 60 + 48)}
RETURN_DRIVE_MIN = RETURN_BASE_ETA - SCENES["return"][1]  # 시연 귀갓길을 바로 갈 때 걸리는 시간
MAX_WISHES = 60  # 저장해 두는 영상 찜의 최대 수(보관함 80칸 중 부탁 자리를 남겨 둡니다)
SHARED_ROLES = {"driver", "passenger", "presenter"}


@dataclass(frozen=True)
class Actor:
    role: str
    id: str


def time_text(minute: int) -> str:
    hour, minute = divmod(minute % 1440, 60)
    return f"{hour:02d}:{minute:02d}"


class DemoRoom:
    def __init__(self):
        self.id = uuid4().hex
        self.invite = secrets.token_urlsafe(24)
        self.tokens = {}
        self.roles = {role: self.issue(Actor(role, role)) for role in (*sorted(SHARED_ROLES), "family")}
        self.touched = monotonic()
        self.changed = asyncio.Event()
        self.scene_seq = 0
        self.items = []
        self.routing = asyncio.Lock()
        self.reset()

    def issue(self, actor: Actor) -> str:
        token = secrets.token_urlsafe(24)
        self.tokens[token] = actor
        return token

    def reset(self):
        self.round_id = uuid4().hex
        self.seq = 0
        self.scene = "save"
        self.day, self.minute = SCENES[self.scene]
        self.running_since = None
        self.stopped = True
        # The family agreement is supplied by the scenario, independent of request text.
        self.promise = {"minute": 17 * 60 + 30, "kind": "family_agreed", "set_by": "driver",
                        "agreed_by": ["driver", "family"]}
        self.delay = 0
        self.items = [{"id": "cafe", "title": CAFE.name, "category": CAFE.category, "kind": "place",
                       "owner": "family", "saved_by": "서아", "status": "pending"},
                      # 영상에서 찜한 장소는 시나리오와 상관없는 가족의 기록이라 회차를 새로 시작해도 남깁니다.
                      # 지난 회차에서 들렀거나 거절한 곳도 찜 자체는 그대로라 다시 대기 중으로 돌립니다.
                      *({key: value for key, value in item.items() if key != "dwell_min"} | {"status": "pending"}
                        for item in self.items if item.get("video_place") and item["status"] != "cancelled")]
        self.detours = {}  # 찜한 곳의 실제 우회 시간이나 보류 사유(detours.py가 채웁니다)
        self.route_basis = None
        self.notices = []
        self.video_analysis = None
        self.video_found = []  # 사용자의 장면 수정을 덧씌우기 전, AI가 찾은 그대로의 후보
        # 지금 재생 중인 영상의 위치와, 질문한 순간을 고정해 둔 스냅샷입니다. 영상 자체는 보관하지 않습니다.
        self.playback = None
        self.playback_at = monotonic()
        self.playback_snapshots = {}
        self.scene_analysis = None
        self.scene_key = None
        self.scene_trail = {}  # 영상별로 앞서 찾은 장소. 다음 판단의 지역 단서로 씁니다.
        self.scene_timeline = None  # 지금 영상의 장소 타임라인(영상별 캐시에서 붙입니다)
        self.scene_seq += 1
        self.comparison = []
        self.proposal = None
        self.offer_version = 0
        self.visit = None

    def emit(self):
        self.seq += 1
        changed = self.changed
        self.changed = asyncio.Event()
        changed.set()

    def now(self) -> int:
        if self.running_since is None:
            return self.minute
        return min(1439, self.minute + int((monotonic() - self.running_since) * 0.5))

    def pause(self):
        self.minute = self.now()
        self.running_since = None

    def direct_eta(self) -> int:
        base = RETURN_BASE_ETA if self.scene in {"return", "visit", "extend"} else 10 * 60 + 52
        return base + self.delay

    def snapshot(self, actor: Actor) -> dict:
        shared = actor.role in SHARED_ROLES
        result = {"round_id": self.round_id, "seq": self.seq, "role": actor.role,
                  "items": [item for item in self.items if shared or item["owner"] == actor.id],
                  "notices": [notice for notice in self.notices if notice["recipient"] == actor.id]}
        if shared or actor.role == "family":
            result["video_analysis"] = self.video_analysis
            result["playback"] = self.playback
            result["scene_analysis"] = self.scene_analysis
            result["scene_timeline"] = self.scene_timeline
        if shared:
            result.update(scene=self.scene, clock={"day": self.day, "minute": self.now(), "running": self.running_since is not None,
                                                   "speed": 30}, stopped=self.stopped,
                          promise=self.promise if self.day == 1 else None,
                          margin_min=MARGIN_MIN, direct_eta=self.direct_eta(), delay=self.delay,
                          comparison=self.comparison, proposal=self.proposal, route_basis=self.route_basis,
                          visit=self.visit_view() if self.visit else None)
        return result

    def visible_stop(self, item: dict):
        if item.get("video_place"):
            route = self.detours.get(item["id"], {})
            if "detour_min" not in route:
                return None
            # 시연 귀갓길 시간에 실제 우회 시간을 더하고, 경유지 앞뒤는 실제 길찾기의 구간 비율로 나눕니다.
            total = RETURN_DRIVE_MIN + route["detour_min"]
            onward = min(total - 1, max(1, round(total * route["onward_share"])))
            return Stop(item["id"], item["title"], item["category"], route["detour_min"], default_dwell(item["category"]), onward, "kakao")
        if item["kind"] == "place":
            return {"bakery": BAKERY, "cafe": CAFE}.get(item["id"])
        if item.get("hold_reason"):
            return None
        return {"마트": MART, "카페": CAFE}.get(item["category"])

    def recalculate(self):
        self.proposal = None
        entries = []
        for item in self.items:
            if item["status"] != "pending":
                continue
            if self.scene == "outbound" and item["id"] == "bakery":
                entries.append((item, BAKERY))
            if self.scene == "return" and item["id"] != "bakery":
                stop = self.visible_stop(item)
                if stop is None and item["kind"] == "place":
                    item = {**item, "hold_reason": self.detours.get(item["id"], {}).get("reason", CHECKING)}
                entries.append((item, stop))
        return_promise = self.promise["minute"] if self.scene == "return" else None
        self.comparison = compare_stops(entries, direct_eta=self.direct_eta(), promise=return_promise)
        if self.stopped and not self.visit:
            row = next((row for row in self.comparison if row["verdict"] == "chosen"), None)
            if row:
                self.open_offer(row)

    def open_offer(self, row: dict, *, selected: bool = False):
        self.pause()
        self.offer_version += 1
        self.proposal = {"id": uuid4().hex, "version": self.offer_version, "item_id": row["item_id"],
                         "candidate": row, "selected": selected}

    def check_offer(self, offer_id: str, version: int):
        if not self.stopped:
            raise HTTPException(409, "정차 중에만 경유지를 승인할 수 있어요.")
        if not self.proposal or (offer_id, version) != (self.proposal["id"], self.proposal["version"]):
            raise HTTPException(409, "제안이 바뀌었어요. 새 제안을 확인해 주세요.")

    def item(self, item_id: str) -> dict:
        for item in self.items:
            if item["id"] == item_id:
                return item
        raise HTTPException(404, "보관함에서 해당 항목을 찾을 수 없어요.")

    def choose(self, offer_id: str, version: int, decision: str):
        self.check_offer(offer_id, version)
        offer = self.proposal
        item = self.item(offer["item_id"])
        item["status"] = "accepted" if decision == "accept" else "declined"
        if decision == "accept":
            row = offer["candidate"]
            self.visit = {"id": uuid4().hex, "version": 1, "item_id": item["id"], "name": row["name"], "scene": self.scene,
                          "dwell": row["dwell"], "eta_range": row["eta"], "detour_min": row["detour_min"],
                          "detour_source": row["detour_source"], "onward_min": row["onward_min"],
                          "arrived_at": None, "planned_departure": None, "departed_at": None, "last_late": False}
            eta = row["eta"]
            if self.scene == "outbound":
                message = f'{row["name"]}을 경유지에 추가했어요.'
            else:
                destination = f'{row["name"]}에 들를 예정이에요. ' if item.get("share", "eta") == "eta" else ""
                prefix = "·".join(item.get("items", []))
                if prefix:
                    prefix += " 부탁을 경로에 반영했어요. "
                expected = time_text(eta[0]) if eta[0] == eta[1] else f"{time_text(eta[0])}~{time_text(eta[1])}"
                message = f'{prefix}{destination}예상 귀가 {expected}. {self.promise_text(eta[1])}'
            self.reply(item, message)
        self.recalculate()

    def reply(self, item: dict, message: str):
        self.notices.append({"id": uuid4().hex, "item_id": item["id"], "recipient": item["owner"],
                             "message": message, "minute": self.now()})

    def promise_text(self, eta: int) -> str:
        at = self.promise["minute"]
        diff = eta - at
        if diff > 0:
            return f"약속한 {time_text(at)}보다 {diff}분 늦어요."
        if diff >= -MARGIN_MIN + 1:
            return f"귀가 약속까지 {-diff}분 남아요." if diff else "약속 시각에 도착할 예정이에요."
        return f"{time_text(at)} 귀가 약속에 {-diff}분 여유가 있어요."

    def visit_view(self, override: dict | None = None) -> dict:
        visit = override if override is not None else self.visit
        eta = None
        conditional = False
        if visit["departed_at"] is not None:
            eta = max(self.now(), visit["departed_at"] + visit["onward_min"] + self.delay)
        elif visit["arrived_at"] is not None:
            conditional = self.now() > visit["planned_departure"]
            eta = max(self.now(), visit["planned_departure"]) + visit["onward_min"] + self.delay
        elif visit["scene"] == "return":
            base = self.direct_eta() + visit["detour_min"]
            visit = {**visit, "eta_range": [base + visit["dwell"]["min"], base + visit["dwell"]["max"]]}
        return {key: value for key, value in visit.items() if key != "last_late"} | {
            "eta": eta, "departure_unconfirmed": conditional,
            "promise_diff_min": eta - self.promise["minute"] if eta is not None else None,
            "promise_note": self.promise_text(eta) if eta is not None else None,
        }

    def notify_boundary(self):
        if not self.visit or self.visit["scene"] != "return":
            return
        view = self.visit_view()
        eta = view["eta"] if view["eta"] is not None else view["eta_range"][1]
        late = eta > self.promise["minute"]
        if late == self.visit["last_late"]:
            return
        self.visit["last_late"] = late
        item = self.item(self.visit["item_id"])
        self.reply(item, f"예상 귀가 {time_text(eta)}. {self.promise_text(eta)} 귀가 약속은 그대로예요.")

    def edit_visit(self, visit_id: str, version: int, op: str, minutes: int, preview: bool) -> dict:
        if not self.stopped or not self.visit or self.visit["id"] != visit_id or self.visit["version"] != version:
            raise HTTPException(409, "정차 상태와 최신 방문 정보를 확인해 주세요.")
        changed = self.visit.copy()
        arrived, departure = changed["arrived_at"], changed["planned_departure"]
        if changed["scene"] != "return" or changed["departed_at"] is not None:
            raise HTTPException(409, "이 방문에서는 체류 시간을 변경할 수 없어요.")
        if arrived is None:
            if op == "depart_in":
                raise HTTPException(409, "도착한 뒤 출발 시각을 정할 수 있어요.")
            total = minutes if op == "set_total" else changed["dwell"]["max"] + minutes
        else:
            now = self.now()
            if op == "set_total":
                departure = arrived + minutes
                if departure < now:
                    raise HTTPException(422, "이미 머문 시간보다 짧게 정할 수 없어요.")
            elif op == "extend" and departure >= now:
                departure += minutes
            else:
                departure = now + minutes
            changed["planned_departure"] = departure
            total = departure - arrived
        if total > 180:
            raise HTTPException(422, "한 방문의 체류 시간은 180분까지 지정할 수 있어요.")
        changed["dwell"] = {"min": total, "max": total, "source": "visit_override"}
        if preview:
            return self.visit_view(changed)
        self.pause()
        changed["version"] += 1
        self.visit = changed
        self.notify_boundary()
        return self.visit_view()

    def add_request(self, text: str, request_id: str, actor: Actor, share: str) -> bool:
        if any(item["id"] == request_id for item in self.items):
            return False
        if len(self.items) >= 80:
            raise HTTPException(429, "이번 회차의 보관함이 가득 찼어요.")
        item = understand_request(text)
        if not item["source"]:
            raise HTTPException(422, "가족 부탁을 입력해 주세요.")
        if not item["hold_reason"] and self.visible_stop(item) is None:
            item["hold_reason"] = f'이번 경로에서는 {item["category"]} 후보를 찾지 못했어요'
        self.items.append({**item, "id": request_id, "owner": actor.id, "status": "pending", "share": share,
                           "requester": "할머니" if actor.role == "family" else "평가자"})
        self.recalculate()
        return True

    def add_video(self, url: str) -> bool:
        identifier = video_id(url)
        if identifier != "DemoBakery1":
            raise HTTPException(422, "실제 영상 링크는 장소 분석을 실행한 뒤 후보를 저장해 주세요.")
        if any(item["id"] == "bakery" for item in self.items):
            return False
        self.items.append({"id": "bakery", "title": BAKERY.name, "category": BAKERY.category, "kind": "place",
                           "source": f"https://www.youtube.com/watch?v={identifier}", "saved_by": "서아",
                           "owner": "family", "status": "pending"})
        self.recalculate()
        return True

    def update_playback(self, context: dict) -> bool:
        """재생 위치를 기록합니다. 화면에 알릴 만한 변화가 있으면 True입니다."""
        previous = self.playback
        self.playback = context
        self.playback_at = monotonic()
        return (previous is None or previous["video_id"] != context["video_id"]
                or previous["player_state"] != context["player_state"] or previous["title"] != context["title"]
                or abs(previous["current_time_sec"] - context["current_time_sec"]) > 30)

    def playback_now(self) -> dict | None:
        """마지막 보고 뒤 흐른 시간을 반영한 현재 재생 위치입니다."""
        context = self.playback
        if not context:
            return None
        position = context["current_time_sec"]
        if context["player_state"] == "playing":
            # 보고가 끊긴 재생 위치를 끝없이 늘리지 않습니다.
            position += min(monotonic() - self.playback_at, 15) * context["playback_rate"]
        if context["duration_sec"]:
            position = min(position, context["duration_sec"])
        return {**context, "current_time_sec": round(position, 1)}

    def capture_playback(self, reason: str) -> dict | None:
        """질문한 순간의 재생 위치를 고정합니다. 분석은 이 스냅샷의 시각만 사용합니다."""
        context = self.playback_now()
        if not context:
            return None
        snapshot = {**context, "id": uuid4().hex, "reason": reason}
        self.playback_snapshots[snapshot["id"]] = snapshot
        while len(self.playback_snapshots) > 12:
            self.playback_snapshots.pop(next(iter(self.playback_snapshots)))
        return snapshot

    def save_video_place(self, analysis_id: str, candidate_id: str, place_id: str | None = None) -> bool:
        analysis = next((row for row in (self.video_analysis, self.scene_analysis)
                         if row and row["id"] == analysis_id and row["status"] == "ready"), None)
        if not analysis:
            raise HTTPException(409, "현재 영상의 분석 결과를 확인해 주세요.")
        candidate = next((row for row in analysis["candidates"] if row["id"] == candidate_id), None)
        if candidate is None:
            raise HTTPException(404, "해당 장소 후보를 찾지 못했어요.")
        choice = next((row for row in candidate.get("choices") or [] if place_id and row["place_id"] == place_id), None)
        if choice:  # 사용자가 지도에 있는 지점 하나를 골랐습니다.
            candidate = {**candidate, **choice, "verification_status": "verified", "pending_reason": None, "choices": [],
                         "found_name": candidate["name"]}
        if candidate.get("verification_status") == "ambiguous":
            raise HTTPException(409, "지도에서 한 곳으로 특정되지 않은 후보예요. 장소를 확인한 뒤 저장해 주세요.")
        # 같은 지도 장소면 다른 영상이나 분석 방식에서 찾았어도 한 번만 저장합니다.
        place_id = candidate.get("place_id")
        if any(saved and (saved["map_url"] == candidate["map_url"] or (place_id and saved.get("place_id") == place_id))
               for saved in (item.get("video_place") for item in self.items if item["status"] != "cancelled")):
            return False
        if len(self.items) >= 80:
            raise HTTPException(429, "이번 회차의 보관함이 가득 찼어요.")
        if sum(bool(item.get("video_place")) and item["status"] == "pending" for item in self.items) >= MAX_WISHES:
            raise HTTPException(429, "영상에서 찜한 장소가 가득 찼어요. 보관함에서 몇 곳을 취소해 주세요.")
        self.items.append({"id": uuid4().hex, "title": candidate["name"], "category": candidate["category"],
                           "kind": "place", "status": "pending", "saved_by": "가족", "owner": "family",
                           "source": analysis["url"], "video_title": analysis["title"], "video_place": candidate,
                           "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        self.recalculate()
        return True

    def sync_video_place(self, candidate: dict) -> dict | None:
        """장면을 고치면 이미 찜한 같은 장소의 장면도 맞춥니다. 맞춘 보관함 항목을 돌려줍니다."""
        place_ids = {candidate.get("place_id"), *(choice["place_id"] for choice in candidate.get("choices") or [])} - {None}
        for item in self.items:
            place = item.get("video_place")
            if place and item["status"] != "cancelled" and item["source"] == self.video_analysis["url"] and (
                    place.get("place_id") in place_ids or (not place.get("place_id") and item["title"] == candidate["name"])):
                item["video_place"] = {**place, **{key: candidate[key] for key in ("scenes", "evidence", "evidence_url")}}
                return item
        return None

    def advance(self, target: str):
        scenes = list(SCENES)
        if scenes.index(target) != scenes.index(self.scene) + 1:
            raise HTTPException(409, "현재 장면의 다음 단계만 시작할 수 있어요.")
        if target == "visit" and (not self.visit or self.visit["scene"] != "return"):
            raise HTTPException(409, "운전자가 귀갓길 경유지를 승인하면 도착 장면을 시작할 수 있어요.")
        self.scene = target
        self.day, self.minute = SCENES[target]
        if target in {"visit", "extend"} and self.visit and self.visit["detour_source"] == "kakao":
            # 실제 장소는 시연 마트와 가는 시간이 달라, 도착 장면의 시각을 그만큼 옮깁니다.
            arrival = SCENES["return"][1] + RETURN_DRIVE_MIN + self.visit["detour_min"] - self.visit["onward_min"]
            self.minute += arrival - SCENES["visit"][1]
        self.running_since = None
        self.stopped = True
        if target == "return":
            self.visit = None
        if target == "visit":
            self.visit["arrived_at"] = self.minute
            dwell = self.visit["dwell"]
            total = dwell["max"] if dwell["source"] == "visit_override" else (dwell["min"] + dwell["max"] + 1) // 2
            self.visit["planned_departure"] = self.minute + total
            self.visit["dwell"] = {"min": total, "max": total, "source": "visit_override"}
            self.visit["version"] += 1
        self.recalculate()
