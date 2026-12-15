"""AI가 찾은 장면을 사용자가 고치고, 빼고, 되돌리는 기능. 모두 모의 응답입니다."""
from pathlib import Path

import pytest

from test_content_db import Room, gemini, live_upstream, prepare, settings_for
from test_wishlist import Session, wishes


@pytest.fixture
def settings(tmp_path):
    return settings_for(tmp_path, gemini_api_key="key", kakao_rest_api_key="key")


def edit(room, analysis, op, **body):
    return room.client.post(room.path + "/scene-edits", headers=room.headers, json={
        "round_id": room.round_id, "analysis_id": analysis["id"], "candidate_id": "live-0", "op": op, **body})


def times(analysis):
    return [(scene["start_sec"], scene["end_sec"], bool(scene.get("edited"))) for scene in analysis["candidates"][0]["scenes"]]


def test_fixed_scene_survives_restart_and_updates_the_saved_wish(settings):
    with Session(settings, live_upstream) as room:
        result = room.analyze(duration_sec=200).json()
        original = result["candidates"]
        scene = original[0]["scenes"][0]
        room.save(result)
        calls = len(room.calls)
        changed = edit(room, result, "fix", scene_id=scene["scene_id"], start_sec=130, end_sec=142).json()
        assert times(changed["analysis"]) == [(130, 142, True)] and changed["wish_updated"] and changed["persisted"]
        place = changed["analysis"]["candidates"][0]
        assert place["evidence_url"].endswith("&t=130s") and place["evidence"] == "사용자가 직접 정한 장면"
        assert wishes(room)[0]["video_place"]["scenes"][0]["start_sec"] == 130
        assert len(room.calls) == calls  # 영상도 지도도 다시 부르지 않음
        assert room.analyze().json()["candidates"] == changed["analysis"]["candidates"]
    stored = Path(settings.gilmok_scene_edits_path).read_text(encoding="utf-8")
    assert "양수로" not in stored and "127.32" not in stored  # 지도 값은 장소 ID만

    with Session(settings, live_upstream) as room:
        assert wishes(room)[0]["video_place"]["scenes"][0]["start_sec"] == 130
        again = room.analyze().json()
        assert times(again) == [(130, 142, True)] and not room.gemini_calls()
        # 고친 장면을 한 번 더 고치면 새 장면이 늘지 않고 바뀝니다.
        twice = edit(room, again, "fix", scene_id=again["candidates"][0]["scenes"][0]["scene_id"], start_sec=131, end_sec=146).json()
        assert times(twice["analysis"]) == [(131, 146, True)]
        back = edit(room, again, "restore").json()
        assert back["analysis"]["candidates"] == original and wishes(room)[0]["video_place"]["scenes"][0]["start_sec"] == scene["start_sec"]


def test_removed_scene_stays_removed_when_the_ai_finds_it_again(settings):
    moved = {"start": "01:41"}

    def upstream(request):
        located = gemini({"scenes": [{"place_index": 0, "found": True, "start": moved["start"], "end": "02:10", "thumbnail_at": "01:51", "confidence_level": "high"}]})
        return live_upstream(request, located)

    with Room(settings, upstream) as room:
        result = room.analyze(duration_sec=200).json()
        removed = edit(room, result, "remove", scene_id=result["candidates"][0]["scenes"][0]["scene_id"]).json()["analysis"]
        place, = removed["candidates"]
        assert place["scenes"] == [] and place["edited"] and "&t=" not in place["evidence_url"]
        moved["start"] = "01:43"  # 다시 분석하면 시각이 조금 달라집니다.
        again = room.analyze(duration_sec=200, refresh=True).json()
        assert again["metrics"]["api_calls"] == 2 and again["candidates"][0]["scenes"] == []
        added = edit(room, again, "fix", start_sec=20, end_sec=35).json()["analysis"]  # 맞는 장면을 직접 넣기
        assert times(added) == [(20, 35, True)]


def test_hidden_place_can_be_brought_back(settings):
    with Session(settings, live_upstream) as room:
        result = room.analyze(duration_sec=200).json()
        room.save(result)
        hidden = edit(room, result, "hide").json()
        assert hidden["analysis"]["candidates"] == [] and hidden["analysis"]["hidden_places"] == [{"id": "live-0", "name": "세미원"}]
        assert hidden["analysis"]["status"] == "ready" and len(wishes(room)) == 1  # 이미 찜한 곳은 그대로
        assert room.save(result).status_code == 404
        back = edit(room, result, "restore").json()["analysis"]
        assert back["candidates"] == result["candidates"] and back["hidden_places"] == []


def test_bad_edits_are_rejected_without_changing_anything(settings):
    with Session(settings, live_upstream) as room:
        result = room.analyze(duration_sec=200).json()
        scene = result["candidates"][0]["scenes"][0]["scene_id"]
        for body in ({"start_sec": 50, "end_sec": 40}, {"start_sec": 10, "end_sec": 12}, {"start_sec": 10, "end_sec": 40},
                     {"start_sec": 190, "end_sec": 205}, {"start_sec": 10}):
            assert edit(room, result, "fix", scene_id=scene, **body).status_code == 422
        assert edit(room, result, "remove", scene_id="none").status_code == 422 and edit(room, result, "remove").status_code == 422
        assert edit(room, result, "hide", candidate_id="live-9").status_code == 404
        assert edit(room, {"id": "old"}, "hide").status_code == 409
        driver = {"Authorization": f'Bearer {room.tokens["driver"]}'}
        assert room.client.post(room.path + "/scene-edits", headers=driver, json={
            "round_id": room.round_id, "analysis_id": result["id"], "candidate_id": "live-0", "op": "hide"}).status_code == 403
        assert not Path(settings.gilmok_scene_edits_path).exists() and room.state()["video_analysis"]["candidates"] == result["candidates"]


def test_broken_file_is_kept_and_the_ai_result_still_shows(settings):
    path = Path(settings.gilmok_scene_edits_path)
    path.write_text("깨진 파일", encoding="utf-8")
    with Room(settings, live_upstream) as room:
        result = room.analyze(duration_sec=200).json()
        assert len(result["candidates"]) == 1 and edit(room, result, "hide").status_code == 500
    assert path.read_text(encoding="utf-8") == "깨진 파일"


def test_reviewed_content_db_is_not_edited_here(tmp_path):
    with Room(prepare(tmp_path), live_upstream) as room:
        result = room.analyze().json()
        assert edit(room, result, "hide", candidate_id=result["candidates"][0]["id"]).status_code == 409
