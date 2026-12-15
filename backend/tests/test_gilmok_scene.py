"""현재 장면 분석 테스트. Gemini와 카카오 응답은 모두 MockTransport로 대신합니다(실제 모델 호출 없음)."""
import asyncio
import json
from contextlib import contextmanager

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.gilmok import DemoRoom
from app.gilmok_assistant import GilmokAssistant
from app.main import create_app
from app.scene_service import SceneService
from app.video_scene import Reading, SceneError, build_candidate, grade

VIDEO = "O-pHcoyYUcM"
SIGN = {"scene_summary": "빵집 앞 거리", "clues": [
    {"kind": "sign", "timestamp_sec": 120, "text": "성심당 본점", "description": "건물 정면 간판"},
    {"kind": "caption", "timestamp_sec": 122, "text": "대전 빵지순례", "description": "화면 하단 자막"},
], "places": [{"name": "성심당", "region": "대전 중구", "category": "베이커리", "presence": "shown",
               "clue_indexes": [0, 1], "reasoning": "간판에 상호가 보입니다."}]}
SCENERY = {"scene_summary": "바닷가 도로를 달리는 장면", "clues": [
    {"kind": "terrain", "timestamp_sec": None, "text": "", "description": "해안선과 방파제"},
], "places": []}
BAKERY_ROW = {"id": "17733090", "place_name": "성심당 본점", "address_name": "대전 중구 은행동 145",
              "road_address_name": "대전 중구 대종로480번길 15", "x": "127.427409", "y": "36.327684",
              "place_url": "https://place.map.kakao.com/17733090"}


def gemini(reading: dict, tokens=(1000, 100)) -> httpx.Response:
    return httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": json.dumps(reading, ensure_ascii=False)}]}}],
        "usageMetadata": {"promptTokenCount": tokens[0], "candidatesTokenCount": tokens[1], "totalTokenCount": sum(tokens)},
    })


def segment(request: httpx.Request) -> tuple[str, str, float]:
    """요청 본문에 실제로 실린 구간과 FPS입니다. 프롬프트 문장이 아닙니다."""
    part = json.loads(request.content)["contents"][0]["parts"][0]
    assert part["fileData"]["fileUri"] == f"https://www.youtube.com/watch?v={VIDEO}"
    meta = part["videoMetadata"]
    return meta["startOffset"], meta["endOffset"], meta["fps"]


class Upstream:
    def __init__(self, read, places=None):
        self.read = read
        self.places = places
        self.segments = []
        self.kakao_queries = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "generativelanguage.googleapis.com":
            assert request.url.path.endswith(":generateContent") and request.headers["x-goog-api-key"] == "gemini-test"
            assert "key" not in request.url.params
            self.segments.append(segment(request))
            return self.read(request)
        if request.url.host == "dapi.kakao.com":
            self.kakao_queries.append(request.url.params["query"])
            return httpx.Response(200, json={"documents": self.places(request.url.params["query"])})
        raise AssertionError(request.url)


@contextmanager
def demo(upstream, *, gemini_key="gemini-test", kakao_key="kakao-test", **overrides):
    # 영상 타임라인 자동 생성은 별도 테스트(test_gilmok_timeline.py)에서 켭니다.
    overrides.setdefault("gilmok_timeline_auto", False)
    # 풍경으로 위치를 추론하는 추가 호출은 전용 테스트(test_geolocate.py)에서 켭니다.
    overrides.setdefault("gilmok_geo_enabled", False)
    settings = Settings(_env_file=None, openai_api_key="test-key", gemini_api_key=gemini_key,
                        kakao_rest_api_key=kakao_key, **overrides)
    app = create_app(settings, transport=httpx.MockTransport(upstream))
    with TestClient(app, client=("127.0.0.1", 50505)) as client:
        room = client.post("/api/gilmok/sessions").json()
        yield Session(client, room)


class Session:
    def __init__(self, client, room):
        self.client = client
        self.path = f'/api/gilmok/sessions/{room["id"]}'
        self.roles = room["roles"]
        self.roles["guest"] = client.post(self.path + "/join", json={"invite": room["invite"]}).json()["token"]
        self.round_id = self.state("presenter")["round_id"]

    def auth(self, role):
        return {"Authorization": f"Bearer {self.roles[role]}"}

    def state(self, role):
        return self.client.get(self.path, headers=self.auth(role)).json()

    def play(self, seconds, role="family", **fields):
        body = {"round_id": self.round_id, "video_id": VIDEO, "current_time_sec": seconds, "duration_sec": 900,
                "player_state": "playing", "playback_rate": 1, "device_id": "tv-1", "title": "대전 여행", **fields}
        return self.client.post(self.path + "/playback", headers=self.auth(role), json=body)

    def ask(self, role="family", **fields):
        return self.client.post(self.path + "/scene-analysis", headers=self.auth(role),
                                json={"round_id": self.round_id, "question": "여기 어디야?", **fields})

    def act(self, role, **action):
        return self.client.post(self.path + "/actions", headers=self.auth(role), json={"round_id": self.round_id, **action})


def test_current_scene_is_clipped_verified_and_saved_once():
    upstream = Upstream(lambda request: gemini(SIGN), lambda query: [BAKERY_ROW])
    with demo(upstream) as room:
        assert room.ask().status_code == 409  # 재생 중인 영상이 없으면 분석하지 않습니다.
        assert room.play(125, role="guest").status_code == 403
        assert room.play(125, role="driver").status_code == 403
        assert room.play(125, video_id="not a video").status_code == 422
        assert room.play(125, video_id="DemoBakery1").status_code == 422
        assert room.play(125).json()["playback"]["video_url"].endswith(VIDEO)
        assert room.ask(role="guest").status_code == 403
        assert room.ask(role="driver").status_code == 403
        assert not upstream.segments

        result = room.ask().json()
        assert upstream.segments == [("110s", "125s", 2.0)]
        assert result["status"] == "ready" and result["verification_status"] == "verified"
        assert result["analysis_mode"] == "current_scene" and result["target_timestamp_sec"] == 125
        assert result["analyzed_segments"] == [{"level": 1, "start_sec": 110, "end_sec": 125, "fps": 2.0}]
        place = result["candidates"][0]
        assert place["name"] == "성심당 본점" and place["address"] == "대전 중구 대종로480번길 15"
        assert (place["latitude"], place["longitude"]) == (36.327684, 127.427409)
        assert place["presence"] == "shown" and place["evidence_level"] == "strong" and place["map_match"] == "matched"
        assert place["evidence_url"].endswith("&t=120s")
        assert [item["type"] for item in place["evidence_items"]] == ["sign", "caption"]
        assert place["verification_sources"][0]["type"] == "kakao_local"
        metrics = result["metrics"]
        assert (metrics["api_calls"], metrics["retry_count"], metrics["cache_hit"]) == (1, 0, False)
        assert (metrics["input_tokens"], metrics["output_tokens"]) == (1000, 100)
        assert metrics["estimated_cost_usd"] == 0.00055
        assert upstream.kakao_queries == ["대전 중구 성심당"]

        assert room.state("driver")["scene_analysis"]["id"] == result["id"]
        guest = room.state("guest")
        assert "scene_analysis" not in guest and "playback" not in guest

        save = {"kind": "save_video_place", "analysis_id": result["id"], "candidate_id": place["id"]}
        assert room.act("driver", **save).status_code == 403
        assert room.act("family", **save | {"candidate_id": "missing"}).status_code == 404
        saved = room.act("family", **save).json()["state"]["items"][-1]
        assert saved["title"] == "성심당 본점" and saved["video_place"]["verification_status"] == "verified"
        assert room.act("family", **save).json()["duplicate"]

        # 같은 장면을 다시 분석해 ID가 바뀌어도 같은 장소는 한 번만 저장됩니다.
        again = room.ask().json()
        assert again["metrics"]["cache_hit"] and again["id"] != result["id"] and len(upstream.segments) == 1
        assert room.act("family", **save).status_code == 409  # 지난 분석 ID로는 저장할 수 없습니다.
        save = {**save, "analysis_id": again["id"], "candidate_id": again["candidates"][0]["id"]}
        assert room.act("family", **save).json()["duplicate"]
        assert sum(item["title"] == "성심당 본점" for item in room.state("family")["items"]) == 1


def test_different_timestamps_are_read_separately_and_same_scene_is_cached():
    cafe = {"scene_summary": "카페 내부", "clues": [
        {"kind": "speech", "timestamp_sec": 4, "text": "여기는 테라로사 강릉 본점이에요", "description": "내레이션"}],
        "places": [{"name": "테라로사", "region": "강릉", "category": "카페", "presence": "shown", "clue_indexes": [0]}]}

    def read(request):
        return gemini(SIGN if segment(request)[1] == "62s" else cafe)

    upstream = Upstream(read)
    with demo(upstream, kakao_key="") as room:
        room.play(62)
        first = room.ask().json()
        room.play(300)
        second = room.ask().json()
        assert upstream.segments == [("47s", "62s", 2.0), ("285s", "300s", 2.0)]
        assert first["candidates"][0]["name"] == "성심당" and second["candidates"][0]["name"] == "테라로사"
        assert (first["target_timestamp_sec"], second["target_timestamp_sec"]) == (62, 300)
        # 잘라 보낸 구간 기준으로 돌아온 4초는 원본 기준 289초로 되돌립니다.
        assert second["candidates"][0]["evidence_items"][0]["timestamp_sec"] == 289

        # 지도 검증 수단이 없으면 간판이 보여도 '확인됨'이 아닙니다. 좌표도 만들지 않습니다.
        place = first["candidates"][0]
        assert first["verification_status"] == "candidate" and place["map_match"] == "unavailable"
        assert place["latitude"] is None and place["longitude"] is None and place["address"] == ""

        room.play(63.4)
        cached = room.ask().json()
        assert cached["metrics"]["cache_hit"] and cached["candidates"][0]["name"] == "성심당"
        assert len(upstream.segments) == 2


def test_question_moment_is_kept_when_the_scene_changes_afterwards():
    upstream = Upstream(lambda request: gemini(SCENERY))
    with demo(upstream, gilmok_scene_windows_sec="10") as room:
        snapshot = room.play(62, snapshot="speech_started").json()["snapshot"]
        assert snapshot["reason"] == "speech_started" and snapshot["current_time_sec"] == 62
        assert snapshot["round_id"] == room.round_id and snapshot["device_id"] == "tv-1"
        room.play(300)  # 답을 기다리는 사이 영상은 다른 장면으로 넘어갑니다.
        result = room.ask(snapshot_id=snapshot["id"]).json()
        assert upstream.segments == [("52s", "62s", 2.0)]
        assert result["target_timestamp_sec"] == 62 and result["snapshot_reason"] == "speech_started"
        assert room.ask(snapshot_id="expired").status_code == 409

        assert room.play(300, player_state="closed").json()["playback"] is None
        assert room.state("family")["playback"] is None
        assert room.ask().status_code == 409


def test_scenery_without_evidence_widens_within_the_cap_then_says_unknown():
    readings = [SCENERY, {**SCENERY, "places": [{"name": "속초 해변", "region": "속초", "presence": "shown", "clue_indexes": []}]}]
    upstream = Upstream(lambda request: gemini(readings[len(upstream.segments) - 1]))
    with demo(upstream) as room:
        room.play(200)
        result = room.ask().json()
        # 질문 직전 15초는 2fps로, 넓힌 45초는 맥락용으로 1fps로 봅니다.
        assert upstream.segments == [("185s", "200s", 2.0), ("155s", "200s", 1.0)]
        # 근거 단서를 대지 못한 지명은 후보로 올리지 않습니다.
        assert result["status"] == "no_place" and result["verification_status"] == "unknown" and not result["candidates"]
        assert result["observations"][0]["type"] == "terrain" and "확인하지 못했어요" in result["message"]
        assert (result["metrics"]["api_calls"], result["metrics"]["retry_count"]) == (2, 1)
        assert not upstream.kakao_queries


def test_search_stops_widening_at_the_start_of_the_video_and_at_the_token_cap():
    upstream = Upstream(lambda request: gemini(SCENERY, tokens=(900, 200)))
    with demo(upstream) as room:
        room.play(2)
        assert room.ask().json()["metrics"]["api_calls"] == 1
        assert upstream.segments == [("0s", "3s", 2.0)]
    upstream = Upstream(lambda request: gemini(SCENERY, tokens=(900, 200)))
    with demo(upstream, gilmok_scene_max_tokens=1000) as room:
        room.play(200)
        result = room.ask().json()
        assert result["metrics"]["api_calls"] == 1 and "한도" in result["message"]


def test_map_ambiguity_and_missing_map_results_are_not_verified():
    rows = {"대전 중구 성심당": [BAKERY_ROW, {**BAKERY_ROW, "id": "2", "place_name": "성심당 케익부띠끄",
                                             "road_address_name": "대전 중구 대종로 480"}],
            "서울 성심당": [{**BAKERY_ROW, "address_name": "부산 해운대구 우동 1", "road_address_name": ""},
                          {**BAKERY_ROW, "id": "3", "address_name": "대구 중구 동성로 2", "road_address_name": ""}]}
    region = {"value": "서울"}
    upstream = Upstream(lambda request: gemini({**SIGN, "places": [{**SIGN["places"][0], "region": region["value"]}]}),
                        lambda query: rows.get(query, []))
    with demo(upstream) as room:
        room.play(125)
        result = room.ask().json()
        place = result["candidates"][0]
        assert result["verification_status"] == "ambiguous" and place["map_match"] == "multiple"
        assert place["latitude"] is None and place["address"] == ""
        save = {"kind": "save_video_place", "analysis_id": result["id"], "candidate_id": place["id"]}
        assert room.act("family", **save).status_code == 409
        assert not any(item["title"].startswith("성심당") for item in room.state("family")["items"])

        region["value"] = "제주"  # 지도에 일치하는 장소가 없는 경우
        room.play(400)
        missing = room.ask().json()["candidates"][0]
        assert missing["verification_status"] == "candidate" and missing["map_match"] == "none"
        assert missing["latitude"] is None and missing["confidence_level"] == "medium"


def test_two_places_on_screen_with_equal_evidence_are_reported_as_ambiguous():
    both = {"scene_summary": "나란히 선 두 가게", "clues": [
        {"kind": "sign", "timestamp_sec": 30, "text": "해안국수", "description": "왼쪽 간판"},
        {"kind": "sign", "timestamp_sec": 31, "text": "바닷가카페", "description": "오른쪽 간판"}],
        "places": [{"name": "해안국수", "region": "제주", "presence": "shown", "clue_indexes": [0]},
                   {"name": "바닷가카페", "region": "제주", "presence": "shown", "clue_indexes": [1]}]}
    upstream = Upstream(lambda request: gemini(both),
                        lambda query: [{**BAKERY_ROW, "id": query, "place_name": query.split()[-1]}])
    with demo(upstream) as room:
        room.play(32)
        result = room.ask().json()
        assert [row["verification_status"] for row in result["candidates"]] == ["verified", "verified"]
        assert result["verification_status"] == "ambiguous"  # 어느 쪽인지 사용자가 고르기 전에는 확정하지 않습니다.


def test_model_failures_are_reported_and_can_be_retried():
    answers = []

    def read(request):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    upstream = Upstream(read, lambda query: [])
    with demo(upstream) as room:
        room.play(125)
        answers[:] = [httpx.Response(500, json={"error": {"message": "internal"}})]
        failed = room.ask().json()
        assert failed["status"] == "error" and failed["verification_status"] == "error" and not failed["candidates"]
        assert room.state("family")["scene_analysis"]["status"] == "error"

        answers[:] = [httpx.ReadTimeout("slow")]
        assert "시간이 초과" in room.ask().json()["message"]
        answers[:] = [httpx.Response(429, json={})]
        assert "한도" in room.ask().json()["message"]
        answers[:] = [httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "장소: 어딘가"}]}}]})]
        assert room.ask().json()["status"] == "error"

        # 좁은 구간은 읽었고 넓힌 구간만 실패하면 앞에서 읽은 내용으로 답합니다.
        answers[:] = [gemini(SCENERY), httpx.Response(503, json={})]
        partial = room.ask().json()
        assert partial["status"] == "no_place" and partial["metrics"]["api_calls"] == 1

        answers[:] = [gemini(SIGN)]
        assert room.ask().json()["status"] == "ready"  # 실패는 캐시하지 않습니다.
        assert len(upstream.segments) == 7

    with demo(upstream, gemini_key="") as room:
        room.play(125)
        assert room.ask().status_code == 503
        assert len(upstream.segments) == 7


def test_round_change_invalidates_playback_and_old_results():
    upstream = Upstream(lambda request: gemini(SIGN), lambda query: [BAKERY_ROW])
    with demo(upstream) as room:
        snapshot = room.play(125, snapshot="manual").json()["snapshot"]
        result = room.ask(snapshot_id=snapshot["id"]).json()
        old_round = room.round_id
        assert room.act("presenter", kind="reset").is_success
        assert room.ask().status_code == 409 and room.play(125).status_code == 409  # 지난 회차 ID
        room.round_id = room.state("presenter")["round_id"]
        assert room.round_id != old_round
        state = room.state("family")
        assert state["scene_analysis"] is None and state["playback"] is None
        assert room.ask(snapshot_id=snapshot["id"]).status_code == 409
        save = {"kind": "save_video_place", "analysis_id": result["id"], "candidate_id": result["candidates"][0]["id"]}
        assert room.act("family", **save).status_code == 409


def test_grading_follows_observed_clues_not_model_confidence():
    reading = Reading.model_validate({"clues": [
        {"kind": "speech", "text": "다음엔 성심당에 가 볼게요", "description": "내레이션"},
        {"kind": "terrain", "description": "해안 절벽"},
        {"kind": "landmark", "description": "등대"},
        {"kind": "caption", "text": "제주 서쪽 드라이브", "description": "자막"},
    ], "places": [
        {"name": "성심당", "region": "대전", "presence": "mentioned", "clue_indexes": [0]},
        {"name": "차귀도 포구", "region": "제주 한경면", "presence": "shown", "clue_indexes": [1, 2, 3]},
        {"name": "어느 해변", "region": "", "presence": "shown", "clue_indexes": [1]},
        {"name": "지어낸 식당", "region": "서울", "presence": "shown", "clue_indexes": [9]},
    ]})
    graded = grade(reading)
    assert [(row.guess.name, row.level) for row in graded] == [
        ("차귀도 포구", "medium"), ("성심당", "medium"), ("어느 해변", "weak")]
    # 말로만 언급된 곳은 지도에 있어도 '지금 화면의 장소'로 확인하지 않습니다.
    mentioned = build_candidate(graded[1], [BAKERY_ROW], VIDEO)
    assert mentioned["verification_status"] == "candidate" and mentioned["presence"] == "mentioned"
    assert mentioned["confidence_level"] == "medium" and mentioned["latitude"] == 36.327684
    weak = build_candidate(graded[2], [], VIDEO)
    assert weak["verification_status"] == "candidate" and weak["confidence_level"] == "low"


def blocking_client(release: asyncio.Event, started: list):
    async def read(request: httpx.Request) -> httpx.Response:
        end = segment(request)[1]
        started.append(end)
        if end == "62s":
            await release.wait()
        return gemini(SIGN if end == "62s" else {**SIGN, "scene_summary": "나중 장면"})

    return httpx.AsyncClient(transport=httpx.MockTransport(read))


def scene_settings(**overrides) -> Settings:
    return Settings(_env_file=None, gemini_api_key="gemini-test", gilmok_scene_windows_sec="10", **overrides)


def shot(room: DemoRoom, seconds: float) -> dict:
    room.update_playback({"video_id": VIDEO, "video_url": "", "title": "대전 여행", "current_time_sec": seconds,
                          "duration_sec": 900, "player_state": "paused", "playback_rate": 1, "device_id": "tv-1",
                          "room_id": room.id, "round_id": room.round_id, "captured_at": None})
    return room.capture_playback("manual")


def test_late_result_never_overwrites_a_newer_request():
    async def scenario():
        room, release, started = DemoRoom(), asyncio.Event(), []
        service = SceneService(scene_settings(), asyncio.Semaphore(3))
        async with blocking_client(release, started) as client:
            early = asyncio.create_task(service.analyze(room, room.round_id, shot(room, 62), "", client))
            while not started:
                await asyncio.sleep(0)
            assert room.scene_analysis["status"] == "processing"
            try:  # 같은 장면을 또 물으면 모델을 한 번 더 부르지 않습니다.
                await service.analyze(room, room.round_id, shot(room, 63), "", client)
                raise AssertionError("duplicate request was accepted")
            except SceneError as error:
                assert error.status == 409

            newer = await service.analyze(room, room.round_id, shot(room, 300), "", client)
            assert newer["scene_summary"] == "나중 장면" and "superseded" not in newer
            release.set()
            stale = await early
            assert stale["superseded"] and stale["target_timestamp_sec"] == 62
            assert room.scene_analysis["id"] == newer["id"] and room.scene_analysis["target_timestamp_sec"] == 300
            assert started == ["62s", "300s"] and not service.running

            assistant = GilmokAssistant(room, room.round_id)
            video = assistant.execute("get_gilmok_context", '{"topic":"video"}').data["video"]
            assert video["playback"]["time"] == "5분 0초"
            assert video["current_scene"]["target_time"] == "5분 0초"
            assert video["current_scene"]["candidates"][0]["verification_status"] == "candidate"

    asyncio.run(scenario())


def test_round_reset_during_analysis_drops_the_result_and_room_load_is_capped():
    async def scenario():
        room, release, started = DemoRoom(), asyncio.Event(), []
        service = SceneService(scene_settings(), asyncio.Semaphore(3))

        async def read(request: httpx.Request) -> httpx.Response:
            started.append(segment(request)[1])
            await release.wait()
            return gemini(SIGN)

        async with httpx.AsyncClient(transport=httpx.MockTransport(read)) as client:
            round_id = room.round_id
            tasks = [asyncio.create_task(service.analyze(room, round_id, shot(room, at), "", client)) for at in (62, 300)]
            while len(started) < 2:
                await asyncio.sleep(0)
            try:  # 한 회차가 동시에 여러 분석을 쌓아 비용을 늘리지 못합니다.
                await service.analyze(room, round_id, shot(room, 600), "", client)
                raise AssertionError("third concurrent request was accepted")
            except SceneError as error:
                assert error.status == 429
            room.reset()
            release.set()
            assert all(result["superseded"] for result in await asyncio.gather(*tasks))
            assert room.scene_analysis is None and not service.running
            try:
                await service.analyze(room, round_id, {"video_id": VIDEO, "current_time_sec": 62}, "", client)
                raise AssertionError("stale round was accepted")
            except SceneError as error:
                assert error.status == 409

    asyncio.run(scenario())


def test_places_from_far_earlier_scenes_are_not_answered_as_the_current_place():
    # 실제 영상 확인에서 나온 오답 유형: 질문 직전 장면에 장소가 없으면 넓힌 구간의 한참 앞 역 이름을 답하던 문제
    earlier = {"scene_summary": "지하철 승강장", "clues": [
        {"kind": "sign", "timestamp_sec": 160, "text": "쌍문", "description": "스크린도어 역명판"}],
        "places": [{"name": "쌍문역", "region": "서울 도봉구", "presence": "shown", "clue_indexes": [0]}]}
    upstream = Upstream(lambda request: gemini(SCENERY if segment(request)[0] == "185s" else earlier),
                        lambda query: [{**BAKERY_ROW, "place_name": "쌍문역"}])
    with demo(upstream) as room:
        room.play(200)
        result = room.ask().json()
        place = result["candidates"][0]
        assert place["name"] == "쌍문역" and place["presence"] == "earlier"
        # 역명판도 지도도 일치하지만 40초 전 장면이므로 '지금 이곳'으로 확인하지 않습니다.
        assert place["verification_status"] == "candidate" and place["evidence_level"] == "medium"
        assert result["verification_status"] == "unknown" and "앞 장면" in result["message"]
        assert result["scene_summary"] == SCENERY["scene_summary"]  # 요약은 질문 직전 장면 기준


def test_mentioned_only_place_does_not_answer_where_this_is():
    talk = {"scene_summary": "방에서 여행 계획을 말하는 장면", "clues": [
        {"kind": "caption", "timestamp_sec": 58, "text": "버스타고 대전역 가면", "description": "자막"}],
        "places": [{"name": "대전역", "region": "대전 동구", "presence": "mentioned", "clue_indexes": [0]}]}
    upstream = Upstream(lambda request: gemini(talk), lambda query: [{**BAKERY_ROW, "place_name": "대전역"}])
    with demo(upstream) as room:
        room.play(60)
        result = room.ask().json()
        assert result["verification_status"] == "unknown" and result["candidates"][0]["presence"] == "mentioned"
        assert len(upstream.segments) == 2  # 지금 화면의 장소가 아니므로 범위를 넓혀 한 번 더 봅니다.


def test_korean_sign_names_match_station_and_stop_names():
    from app.video_scene import chapter_at, context_text, names_match
    assert names_match("천안역", "천안") and names_match("소정교", "소정교 버스정류장") and names_match("성심당", "성심당 본점")
    assert not names_match("Cheonan Station", "천안") and not names_match("역", "천안역")
    description = "대전 여행\n0:00 인트로\n02:15 금정역\n03:10 천안역 환승\n1:02:03 성심당 본점\n문의: 메일"
    assert chapter_at(description, 200) == "천안역 환승" and chapter_at(description, 100) == "인트로"
    assert chapter_at(description, 4000) == "성심당 본점"
    assert chapter_at("02:15 금정역\n03:10 천안역", 200) == ""  # 0:00으로 시작하지 않으면 챕터로 보지 않습니다.
    assert "참고용 영상 정보" in context_text({"title": "대전 여행", "chapter": "천안역 환승"})
    assert context_text({}) == ""


def test_title_and_chapter_are_sent_as_reference_context_only():
    prompts = []

    def read(request):
        prompts.append(json.loads(request.content)["contents"][0]["parts"][1]["text"])
        return gemini(SIGN)

    def upstream(request):
        if request.url.host == "www.googleapis.com":
            return httpx.Response(200, json={"items": [{"snippet": {
                "title": "대전 빵지순례", "description": "0:00 출발\n1:50 성심당 본점\n4:00 귀가", "channelTitle": "여행"}}]})
        return helper(request)

    helper = Upstream(read, lambda query: [BAKERY_ROW])
    with demo(upstream, youtube_api_key="youtube-test") as room:
        room.play(125)
        result = room.ask().json()
        assert result["context"] == {"title": "대전 빵지순례", "chapter": "성심당 본점"}
        assert "영상 제목: 대전 빵지순례" in prompts[0] and "이 시점의 챕터 제목: 성심당 본점" in prompts[0]
        assert "화면 관찰이 아님" in prompts[0]
