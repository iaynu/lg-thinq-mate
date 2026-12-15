import json

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.gilmok_assistant import GILMOK_INSTRUCTIONS
from app.main import create_app


def test_video_results_feed_family_inbox_and_same_round_voice_agent(monkeypatch):
    def upstream(request):
        if request.url.host == "gajagoapp.com":
            return httpx.Response(404)
        if request.url.path == "/oembed":
            return httpx.Response(200, json={"title": "양평 세미원 연꽃 여행", "author_name": "양평 여행"})
        if request.url.path == "/v1/responses":
            places = [{"name": "세미원", "area": "양평군", "category": "정원", "evidence": "양평 세미원 연꽃 여행",
                       "source": "title", "address": "확인되지 않은 주소", "address_url": "https://example.com/fake",
                       "timestamp_sec": None},
                      {"name": "두물머리 카페", "area": "양평군", "category": "카페", "evidence": "두물머리 카페",
                       "source": "description", "address": "", "address_url": "", "timestamp_sec": None}]
            return httpx.Response(200, json={"output": [{"type": "message", "content": [
                {"type": "output_text", "text": json.dumps({"places": places}), "annotations": []},
            ]}]})
        if request.url.path == "/v1/realtime/calls":
            return httpx.Response(200, text="v=0\n", headers={"Location": "/v1/realtime/calls/rtc_test"})
        raise AssertionError(request.url.path)

    settings = Settings(_env_file=None, openai_api_key="test-key", video_analysis_mode="public_info")
    app = create_app(settings, transport=httpx.MockTransport(upstream))
    with TestClient(app, client=("127.0.0.1", 50505)) as client:
        room = client.post("/api/gilmok/sessions").json()
        path = f'/api/gilmok/sessions/{room["id"]}'
        roles = room["roles"]

        def auth(role):
            return {"Authorization": f"Bearer {roles[role]}"}

        def change(role, **action):
            return client.post(path + "/actions", headers=auth(role), json={"round_id": round_id, **action})

        round_id = client.get(path, headers=auth("presenter")).json()["round_id"]
        analyze = {"round_id": round_id, "url": "https://youtu.be/O-pHcoyYUcM"}
        roles["guest"] = client.post(path + "/join", json={"invite": room["invite"]}).json()["token"]
        assert client.post(path + "/video-analysis", headers=auth("guest"), json=analyze).status_code == 403
        assert change("family", kind="video", url=analyze["url"]).status_code == 422
        result = client.post(path + "/video-analysis", headers=auth("family"), json=analyze).json()
        assert result["status"] == "ready" and len(result["candidates"]) == 1
        candidate = result["candidates"][0]
        assert candidate["name"] == "세미원" and not candidate["address"]
        assert client.post(path + "/video-analysis", headers=auth("family"), json=analyze).json()["id"] == result["id"]
        assert "video_analysis" not in client.get(path, headers=auth("guest")).json()

        save = {"kind": "save_video_place", "analysis_id": result["id"], "candidate_id": candidate["id"]}
        assert change("driver", **save).status_code == 403
        saved = change("family", **save).json()["state"]["items"][-1]
        assert saved["title"] == "세미원" and saved["source"].endswith("O-pHcoyYUcM")
        assert change("family", **save).json()["duplicate"]

        attached = []

        async def attach(call_id, *, gilmok):
            assert call_id == "rtc_test"
            assert "길목" in GILMOK_INSTRUCTIONS
            attached.append(gilmok)
            return "test-sideband"

        monkeypatch.setattr(app.state.agents, "attach", attach)
        endpoint = path + "/assistant"
        data = {"params": {"round_id": round_id}, "content": "v=0\nm=audio 9 UDP/TLS/RTP/SAVPF 111\n"}
        assert client.post(endpoint, headers={**auth("guest"), "Content-Type": "application/sdp"}, **data).status_code == 403
        response = client.post(endpoint, headers={**auth("driver"), "Content-Type": "application/sdp"}, **data)
        assert response.status_code == 201 and response.headers["X-Jarvis-Agent-Session"] == "test-sideband"
        assistant = attached[0]
        assert assistant.execute("get_gilmok_context", '{"topic":"video"}').data["video"]["candidates"][0]["name"] == "세미원"
        assert assistant.execute("get_gilmok_context", '{"topic":"saved"}').data["saved"][-1]["name"] == "세미원"
        assert not assistant.execute("add_waypoint", '{}').ok

        assert change("presenter", kind="scene", scene="outbound").is_success
        assert change("presenter", kind="scene", scene="return").is_success
        comparison = client.get(path, headers=auth("driver")).json()["comparison"]
        row = next(row for row in comparison if row["name"] == "세미원")
        assert row["verdict"] == "unavailable" and "eta" not in row
        assert change("presenter", kind="reset").is_success
        assert assistant.execute("get_gilmok_context", '{"topic":"video"}').error_code == "stale_round"


def test_catalog_fallback_accepts_same_episode_only_and_keeps_source():
    identifier = "JejuAbc123_"
    wrong_identifier = "JejuAbc999_"
    title = "제주 혼자여행"
    requested_catalogs = []
    search_count = 0

    def upstream(request):
        nonlocal search_count
        if request.url.path == "/oembed":
            return httpx.Response(200, json={"title": title, "author_name": "제주 채널"})
        if request.url.path == "/v1/responses":
            search_count += 1
            place = {"name": "해안국수", "area": "제주시", "category": "한식", "evidence": "해안국수 소개",
                     "source": "indexed_video", "address": "", "address_url": "", "timestamp_sec": None}
            return httpx.Response(200, json={"output": [
                {"type": "message", "content": [{"type": "output_text", "text": json.dumps({"places": [place]}),
                                                  "annotations": []}]},
            ]})
        assert request.url.host == "gajagoapp.com"
        requested_catalogs.append(request.url.path)
        if request.url.path == f"/video/{identifier}":
            return httpx.Response(301, headers={"Location": f"/video/{identifier}/jeju-food"})
        if request.url.path == f"/video/{wrong_identifier}":
            return httpx.Response(301, headers={"Location": f"/video/{identifier}/jeju-food"})
        assert request.url.path == f"/video/{identifier}/jeju-food"
        graph = {"@graph": [
            {"@type": "VideoObject", "name": title, "embedUrl": f"https://www.youtube.com/embed/{identifier}"},
            {"@type": "ItemList", "name": "다른 제주 회차", "itemListElement": [
                {"item": {"@type": "Restaurant", "name": "다른 영상 식당"}},
            ]},
            {"@type": "ItemList", "name": f"{title}에 나온 식당", "itemListElement": [
                {"item": {"@type": "Restaurant", "name": "해안국수", "servesCuisine": "한식",
                          "address": {"addressLocality": "제주시", "streetAddress": "제주시 바닷길 101"}}},
                {"item": {"@type": "Restaurant", "name": "바닷가카페"}},
            ]},
        ]}
        return httpx.Response(200, headers={"Content-Type": "text/html; charset=utf-8"},
                              text=f'<script type="application/ld+json">{json.dumps(graph)}</script>')

    settings = Settings(_env_file=None, openai_api_key="test-key", video_analysis_mode="public_info")
    app = create_app(settings, transport=httpx.MockTransport(upstream))
    with TestClient(app, client=("127.0.0.1", 50505)) as client:
        room = client.post("/api/gilmok/sessions").json()
        path = f'/api/gilmok/sessions/{room["id"]}'
        headers = {"Authorization": f'Bearer {room["roles"]["family"]}'}
        round_id = client.get(path, headers=headers).json()["round_id"]

        def analyze(video_id):
            return client.post(path + "/video-analysis", headers=headers,
                               json={"round_id": round_id, "url": f"https://youtu.be/{video_id}"}).json()

        result = analyze(identifier)
        assert result["status"] == "ready"
        assert [place["name"] for place in result["candidates"]] == ["해안국수", "바닷가카페"]
        place = result["candidates"][0]
        assert place["address"] == "제주시 바닷길 101"
        assert place["source"] == "episode_index"
        assert place["evidence_url"] == f"https://gajagoapp.com/video/{identifier}/jeju-food"
        assert place["address_source"] == place["evidence_url"]
        assert search_count == 0

        missing = analyze(wrong_identifier)
        assert missing["status"] == "no_place" and not missing["candidates"]
        assert "Gemini" in missing["message"]
        assert search_count == 1
        assert requested_catalogs == [f"/video/{identifier}", f"/video/{identifier}/jeju-food", f"/video/{wrong_identifier}"]
