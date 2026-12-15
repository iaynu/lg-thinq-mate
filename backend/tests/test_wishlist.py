"""영상에서 찜한 장소의 저장과 복원. 모두 모의 응답이며, 서버 재시작은 앱을 새로 만들어 흉내 냅니다."""
import json
from pathlib import Path

import httpx
import pytest

from app.config import Settings
from app.gilmok import MAX_WISHES
from test_content_db import Room, gemini, is_localizing, kakao_row, live_upstream, settings_for

ADDRESS = "경기 양평군 양서면 양수로 93"


@pytest.fixture
def settings(tmp_path) -> Settings:
    return settings_for(tmp_path, gemini_api_key="key", kakao_rest_api_key="key")


def wishes(room) -> list[dict]:
    return [item for item in room.state()["items"] if item.get("video_place") and item["status"] == "pending"]


def act(room, role="family", **body):
    token = room.tokens[role]
    return room.client.post(room.path + "/actions", headers={"Authorization": f"Bearer {token}"}, json={"round_id": room.round_id, **body})


class Session(Room):
    """역할 토큰을 모두 가진 회차. 들어갈 때마다 새 서버입니다."""

    def __enter__(self):
        self.client.__enter__()
        room = self.client.post("/api/gilmok/sessions").json()
        self.tokens, self.path = room["roles"], f'/api/gilmok/sessions/{room["id"]}'
        self.headers = {"Authorization": f'Bearer {self.tokens["family"]}'}
        self.round_id = self.state()["round_id"]
        return self


def test_saved_place_survives_a_server_restart_without_storing_map_data(settings):
    with Session(settings, live_upstream) as room:
        saved = room.save(room.analyze(duration_sec=200).json()).json()
        assert saved["persisted"] is True
        before, = wishes(room)
    stored = Path(settings.gilmok_wishlist_path).read_text(encoding="utf-8")
    assert "양수로" not in stored and "127.32" not in stored and '"place_id": "11"' in stored  # 지도 값은 장소 ID만

    with Session(settings, live_upstream) as room:
        after, = wishes(room)
        assert after["id"] == before["id"] and after["title"] == "세미원" and after["saved_at"] == before["saved_at"]
        place = after["video_place"]
        assert (place["address"], place["latitude"], place["place_id"]) == (ADDRESS, 37.54, "11")  # 지도에서 다시 조회
        assert place["scenes"] == before["video_place"]["scenes"] and place["map_url"] == before["video_place"]["map_url"]
        assert not room.gemini_calls()
        assert room.save(room.analyze().json()).json()["duplicate"]  # 다시 켜도 중복으로 저장하지 않음
        assert len(wishes(room)) == 1
        guest = room.client.post(room.path + "/join", json={"invite": "x" * 32})
        assert guest.status_code in {403, 422}


def test_cancelled_place_does_not_come_back_but_a_new_round_keeps_the_rest(settings):
    with Session(settings, live_upstream) as room:
        room.save(room.analyze(duration_sec=200).json())
        act(room, kind="video", url="https://youtu.be/DemoBakery1")
        assert act(room, "presenter", kind="reset").status_code == 200
        room.round_id = room.state()["round_id"]
        # 회차를 새로 시작하면 시연용 찜은 처음으로 돌아가고 영상에서 찜한 곳은 남습니다.
        assert [item["title"] for item in room.state()["items"]][1:] == ["세미원"]
        assert act(room, kind="cancel", item_id=wishes(room)[0]["id"]).json()["persisted"]
        assert act(room, "presenter", kind="reset").status_code == 200
        assert not wishes(room)
    with Session(settings, live_upstream) as room:
        assert not wishes(room)


def test_chosen_branch_is_restored_as_that_branch(settings):
    branches = [kakao_row("31", "성심당 본점", "대전 중구 대종로480번길 15"), kakao_row("32", "성심당 대전역점", "대전 동구 중앙로 215") | {"y": "36.33"}]
    reading = {"places": [{"name": "성심당", "region": "대전광역시", "category": "베이커리", "visit": "stayed", "confidence": 0.9,
                           "clues": [{"kind": "sign", "start": "00:30", "end": "00:33", "text": "성심당"}]}]}

    def upstream(request):
        if request.url.host == "dapi.kakao.com":
            return httpx.Response(200, json={"documents": branches})
        if request.url.path == "/oembed":
            return httpx.Response(404)
        return gemini({"scenes": []} if is_localizing(request) else reading)

    with Session(settings, upstream) as room:
        result = room.analyze(duration_sec=200).json()
        act(room, kind="save_video_place", analysis_id=result["id"], candidate_id=result["candidates"][0]["id"], place_id="32")
    assert "중앙로" not in Path(settings.gilmok_wishlist_path).read_text(encoding="utf-8")
    with Session(settings, upstream) as room:
        item, = wishes(room)
        assert (item["title"], item["video_place"]["address"], item["video_place"]["latitude"]) == ("성심당 대전역점", "대전 동구 중앙로 215", 36.33)


def test_place_is_shown_even_when_the_map_is_down(settings):
    with Session(settings, live_upstream) as room:
        room.save(room.analyze(duration_sec=200).json())
    with Session(settings, lambda request: httpx.Response(500)) as room:
        item, = wishes(room)
        assert item["title"] == "세미원" and item["video_place"]["address"] == "" and item["video_place"]["latitude"] is None
        assert item["video_place"]["map_url"] == "https://place.map.kakao.com/11" and item["video_place"]["scenes"]


def test_broken_file_is_left_alone_and_reported(settings):
    path = Path(settings.gilmok_wishlist_path)
    path.write_text("{ 깨진 파일", encoding="utf-8")
    with Session(settings, live_upstream) as room:
        assert not wishes(room)
        saved = room.save(room.analyze(duration_sec=200).json()).json()
        assert saved["persisted"] is False and len(wishes(room)) == 1  # 화면에는 넣고, 남기지 못했다고 알림
    assert path.read_text(encoding="utf-8") == "{ 깨진 파일"


def test_wishes_are_limited_so_requests_still_fit(settings):
    with Session(settings, live_upstream) as room:
        room.save(room.analyze(duration_sec=200).json())
    path = Path(settings.gilmok_wishlist_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    row = data["places"][0]
    data["places"] = [{**row, "id": f"w{index}", "key": f"kakao:{index}", "place": {**row["place"], "place_id": str(1000 + index)}} for index in range(MAX_WISHES)]
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with Session(settings, live_upstream) as room:
        assert len(wishes(room)) == MAX_WISHES
        full = room.save(room.analyze().json())
        assert full.status_code == 429 and "취소" in full.json()["detail"]
