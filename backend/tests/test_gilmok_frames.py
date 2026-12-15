"""화면 프레임 분석 테스트. Gemini·OpenAI·카카오 응답은 모두 MockTransport로 대신합니다(실제 모델 호출 없음)."""
import asyncio
import base64
import json
import time

import httpx

from app.config import Settings
from app.gilmok import DemoRoom
from app.scene_service import SceneService
from test_gilmok_scene import BAKERY_ROW, SIGN, VIDEO, demo, gemini

JPEG = base64.b64encode(b"\xff\xd8\xff\xe0" + bytes(300)).decode()


def frames(*times):
    return [{"time_sec": value, "data": JPEG} for value in times]


def openai_text(payload: dict, *, search=False) -> httpx.Response:
    output = [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(payload, ensure_ascii=False)}]}]
    if search:
        output.insert(0, {"type": "web_search_call", "action": {"sources": [
            {"url": "https://www.sungsimdang.co.kr/shop", "title": "성심당 매장 안내"}, {"url": "http://insecure.example"}]}})
    return httpx.Response(200, json={"output": output, "usage": {"input_tokens": 900, "output_tokens": 80}})


class Upstream:
    def __init__(self, read=None, places=None, check=None, openai_read=None):
        self.read = read or (lambda body: gemini(SIGN))
        self.places = places
        self.check = check
        self.openai_read = openai_read
        self.gemini_bodies = []
        self.checks = []
        self.openai_reads = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "generativelanguage.googleapis.com":
            body = json.loads(request.content)
            self.gemini_bodies.append(body)
            return self.read(body)
        if request.url.host == "dapi.kakao.com":
            return httpx.Response(200, json={"documents": self.places(request.url.params["query"])})
        if request.url.host == "api.openai.com":
            body = json.loads(request.content)
            if body.get("tools"):
                self.checks.append(body)
                return self.check(body)
            self.openai_reads += 1
            return self.openai_read(body)
        raise AssertionError(request.url)


def settle(room, until, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        state = room.state("family")["scene_analysis"]
        if until(state):
            return state
        time.sleep(0.02)
    raise AssertionError(state)


def test_frames_answer_first_then_confirm_with_the_map():
    upstream = Upstream(places=lambda query: [BAKERY_ROW])
    with demo(upstream) as room:
        snapshot = room.play(125, snapshot="speech_started").json()["snapshot"]
        room.play(140)  # 답을 기다리는 사이 영상은 넘어갑니다.
        first = room.ask(analysis_mode="current_frame", snapshot_id=snapshot["id"], frames=frames(125, 123)).json()
        assert first["analysis_mode"] == "current_frame" and first["target_timestamp_sec"] == 125
        assert first["analyzed_frames"] == [{"time_sec": 123}, {"time_sec": 125}]  # 시간순으로 정렬해 보냅니다.
        assert first["verification"] == {"state": "pending", "method": "kakao"}
        assert first["candidates"][0]["map_match"] == "pending" and first["candidates"][0]["latitude"] is None

        parts = upstream.gemini_bodies[0]["contents"][0]["parts"]
        assert not any("fileData" in part for part in parts)  # 영상을 다시 받지 않고 보낸 화면만 읽습니다.
        assert [part["text"] for part in parts if "text" in part][:2] == ["이미지 1 · 영상 2:03 (123초)", "이미지 2 · 영상 2:05 (125초)"]
        assert sum("inlineData" in part for part in parts) == 2
        assert "플레이어 UI 글자는 단서가 아니니 무시" in parts[-1]["text"] and "영상 제목: 대전 여행" in parts[-1]["text"]

        done = settle(room, lambda state: state["verification"]["state"] == "done")
        place = done["candidates"][0]
        assert done["id"] == first["id"] and place["id"] == first["candidates"][0]["id"]
        assert done["verification_status"] == "verified" and place["address"] == "대전 중구 대종로480번길 15"
        assert place["latitude"] == 36.327684

        # 다음 질문에는 앞서 찾은 곳을 지역 단서로 함께 보냅니다.
        room.play(400)
        room.ask(analysis_mode="current_frame", frames=frames(400))
        assert "이 영상에서 앞서 찾은 곳: 성심당 본점(대전 중구 대종로480번길 15, 2:05)" in \
            upstream.gemini_bodies[1]["contents"][0]["parts"][-1]["text"]

        # 같은 시각이라도 화면이 다르면 앞의 결과를 재사용하지 않고, 같은 화면이면 재사용합니다.
        room.play(125)
        other = [{"time_sec": 125, "data": base64.b64encode(bytes([0xFF, 0xD8, 0xFF, 0xE0]) + bytes([7]) * 300).decode()}]
        assert room.ask(analysis_mode="current_frame", frames=other).json()["metrics"]["cache_hit"] is False
        assert len(upstream.gemini_bodies) == 3
        settle(room, lambda state: state["verification"]["state"] == "done")
        assert room.ask(analysis_mode="current_frame", frames=other).json()["metrics"]["cache_hit"] is True
        assert len(upstream.gemini_bodies) == 3


def test_frame_requests_are_validated_and_role_checked():
    upstream = Upstream(places=lambda query: [])
    with demo(upstream) as room:
        room.play(125)
        assert room.ask(analysis_mode="current_frame").status_code == 422
        assert room.ask(analysis_mode="current_frame", frames=frames(1, 2, 3, 4)).status_code == 422
        png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + bytes(300)).decode()
        assert room.ask(analysis_mode="current_frame", frames=[{"time_sec": 1, "data": png}]).status_code == 422
        assert room.ask(analysis_mode="current_frame", frames=[{"time_sec": 1, "data": "%" * 200}]).status_code == 422
        huge = base64.b64encode(b"\xff\xd8\xff" + bytes(460_000)).decode()
        assert room.ask(analysis_mode="current_frame", frames=[{"time_sec": 1, "data": huge}]).status_code == 422
        assert room.ask(role="guest", analysis_mode="current_frame", frames=frames(1)).status_code == 403
        assert room.ask(role="driver", analysis_mode="current_frame", frames=frames(1)).status_code == 403
        assert not upstream.gemini_bodies
        # 프레임은 응답과 회차 상태 어디에도 남지 않습니다.
        result = room.ask(analysis_mode="current_frame", frames=frames(125)).json()
        assert JPEG not in json.dumps(result) and JPEG not in json.dumps(room.state("family"))


def test_busy_gemini_retries_once_then_reads_with_openai_and_checks_on_the_web():
    busy = httpx.Response(503, json={"error": {"status": "UNAVAILABLE"}})
    found = {"status": "found", "name": "성심당 본점", "region": "대전 중구", "address": "대전 중구 대종로480번길 15",
             "note": "간판과 상호가 일치합니다."}
    upstream = Upstream(read=lambda body: busy, openai_read=lambda body: openai_text(SIGN),
                        check=lambda body: openai_text(found, search=True))
    with demo(upstream, kakao_key="") as room:
        room.play(125)
        first = room.ask(analysis_mode="current_frame", frames=frames(124, 125)).json()
        assert len(upstream.gemini_bodies) == 2 and upstream.openai_reads == 1
        assert first["metrics"]["model"] == "gpt-5-mini" and first["metrics"]["estimated_cost_usd"] is None
        assert first["verification"]["method"] == "web_search"
        done = settle(room, lambda state: state["verification"]["state"] == "done")
        place = done["candidates"][0]
        assert place["verification_status"] == "verified" and place["address_source"] == "https://www.sungsimdang.co.kr/shop"
        assert [source["url"] for source in place["verification_sources"]] == ["https://www.sungsimdang.co.kr/shop"]
        assert place["latitude"] is None  # 좌표는 지도 서비스에서만 받습니다.
        check = json.loads(upstream.checks[0]["input"])
        assert check["name"] == "성심당" and check["video_title"] == "대전 여행" and "성심당 본점" in check["observed"]


def test_web_check_keeps_ambiguous_and_unsourced_results_unconfirmed():
    answers = [{"status": "ambiguous", "name": "성심당", "region": "", "address": "", "note": "지점이 여러 곳입니다."},
               {"status": "found", "name": "성심당 본점", "region": "대전 중구", "address": "대전 중구 대종로480번길 15", "note": ""}]
    upstream = Upstream(check=lambda body: openai_text(answers.pop(0), search=False))
    with demo(upstream, kakao_key="") as room:
        room.play(125)
        room.ask(analysis_mode="current_frame", frames=frames(125))
        ambiguous = settle(room, lambda state: state["verification"]["state"] == "done")
        assert ambiguous["verification_status"] == "ambiguous" and "여러 곳" in ambiguous["message"]
        save = {"kind": "save_video_place", "analysis_id": ambiguous["id"], "candidate_id": ambiguous["candidates"][0]["id"]}
        assert room.act("family", **save).status_code == 409

        room.play(300)
        room.ask(analysis_mode="current_frame", frames=frames(300))
        unsourced = settle(room, lambda state: state["target_timestamp_sec"] == 300 and state["verification"]["state"] == "done")
        # 출처 없는 검색 답은 주소를 보여 주되 '확인됨'으로 올리지 않습니다.
        assert unsourced["candidates"][0]["verification_status"] == "candidate"
        assert unsourced["candidates"][0]["address"] == "대전 중구 대종로480번길 15"


def test_round_reset_while_confirming_keeps_the_new_round_clean():
    async def scenario():
        room, release = DemoRoom(), asyncio.Event()
        settings = Settings(_env_file=None, gemini_api_key="gemini-test", kakao_rest_api_key="kakao-test")
        service = SceneService(settings, asyncio.Semaphore(3))

        async def upstream(request: httpx.Request) -> httpx.Response:
            if request.url.host == "dapi.kakao.com":
                await release.wait()
                return httpx.Response(200, json={"documents": [BAKERY_ROW]})
            return gemini(SIGN)

        room.update_playback({"video_id": VIDEO, "video_url": "", "title": "", "current_time_sec": 125, "duration_sec": 900,
                              "player_state": "paused", "playback_rate": 1, "device_id": "tv-1", "room_id": room.id,
                              "round_id": room.round_id, "captured_at": None})
        snapshot = room.capture_playback("manual")
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            first = await service.analyze(room, room.round_id, {**snapshot, "title": "대전 여행"}, "", client,
                                          [(125.0, base64.b64decode(JPEG))])
            assert room.scene_analysis["id"] == first["id"] and service.tasks
            room.reset()
            release.set()
            await asyncio.gather(*service.tasks)
            assert room.scene_analysis is None and room.scene_trail == {}

    asyncio.run(scenario())
