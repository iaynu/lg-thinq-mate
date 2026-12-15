"""콘텐츠 DB, 장소 구간 탐색, 분석 방식 분기. 모두 모의 응답이며 실제 API를 부르지 않습니다."""
import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import generate_clips  # noqa: E402
from app.config import Settings  # noqa: E402
from app.content_builder import LocalizationCache, merge_index, to_scenes  # noqa: E402
from app.content_csv import CsvError, inspect, map_columns, normalize, read_csv  # noqa: E402
from app.content_repository import (ContentIndex, ContentPlace, ContentRepository, ContentScene, ContentVideo, Dataset,  # noqa: E402
                                    SceneReview, representative_window, scene_problems, write_json)
from app.main import create_app  # noqa: E402
from app.providers import budget  # noqa: E402
from app.scene_localizer import LocalizeError, localize, near  # noqa: E402
from app.travel.extract import retry_wait  # noqa: E402
from app.video_analysis import play_range, short_region  # noqa: E402
from benchmark_gemini import score  # noqa: E402

VIDEO = "AbCdEfGhIj1"
OTHER = "ZzCdEfGhIj9"
MOCK = Dataset(kind="mock", source="test")


@pytest.fixture(autouse=True)
def fresh_budget():
    budget.reset()


def settings_for(tmp_path, **changes) -> Settings:
    return Settings(_env_file=None, content_db_dir=tmp_path / "content_db", experiment_log_dir=tmp_path / "results",
                    **{"providers_mode": "live", **changes})


def sample_index() -> ContentIndex:
    def scene(identifier, place, start, end, **extra):
        return ContentScene(scene_id=identifier, video_id=VIDEO, place_id=place, start_sec=start, end_sec=end,
                            thumbnail_sec=None if start is None else start + 2, visual_evidence="간판이 보임", localized_by="test", **extra)

    return ContentIndex(
        dataset=MOCK, videos=[ContentVideo(content_id="content_1", video_id=VIDEO, video_url=f"https://www.youtube.com/watch?v={VIDEO}",
                                           video_title="양평 여행", duration_sec=300)],
        places=[ContentPlace(place_id="place_a", place_name="세미원", region="양평", category="관광지", kakao_place_id="11"),
                ContentPlace(place_id="place_b", place_name="두물머리", region="양평", address="경기 양평군 두물머리길 1", latitude=37.5, longitude=127.3),
                ContentPlace(place_id="place_c", place_name="없는곳")],
        scenes=[scene("s1", "place_a", 60, 75), scene("s2", "place_a", 120, 129), scene("s3", "place_b", 20, 35),
                scene("s4", "place_c", None, None, status="not_found")])


def prepare(tmp_path, verified=("s1", "s2", "s3"), **changes) -> Settings:
    settings = settings_for(tmp_path, **{"video_analysis_mode": "precomputed", **changes})
    repository = ContentRepository(settings)
    write_json(repository.index_path, sample_index().model_dump())
    for identifier in verified:
        repository.review(identifier, SceneReview(status="verified"))
    return settings


def kakao_row(identifier, name, address="경기 양평군 양서면 양수로 93"):
    return {"id": identifier, "place_name": name, "category_group_name": "관광명소", "road_address_name": address, "x": "127.32", "y": "37.54"}


def gemini(payload, tokens=1000):
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(payload, ensure_ascii=False)}]}}],
                                     "usageMetadata": {"promptTokenCount": tokens, "candidatesTokenCount": 100}})


class Room:
    """회차 하나를 열고 가족 역할로 부르는 도우미."""

    def __init__(self, settings, upstream):
        self.calls = []

        def handle(request):
            self.calls.append(request)
            return upstream(request)

        self.client = TestClient(create_app(settings, transport=httpx.MockTransport(handle)), client=("127.0.0.1", 50505))

    def __enter__(self):
        self.client.__enter__()
        room = self.client.post("/api/gilmok/sessions").json()
        self.path = f'/api/gilmok/sessions/{room["id"]}'
        self.headers = {"Authorization": f'Bearer {room["roles"]["family"]}'}
        self.round_id = self.state()["round_id"]
        return self

    def __exit__(self, *error):
        self.client.__exit__(*error)

    def state(self):
        return self.client.get(self.path, headers=self.headers).json()

    def analyze(self, video=VIDEO, **body):
        return self.client.post(self.path + "/video-analysis", headers=self.headers,
                                json={"round_id": self.round_id, "url": f"https://youtu.be/{video}", **body})

    def save(self, analysis, index=0):
        return self.client.post(self.path + "/actions", headers=self.headers, json={
            "round_id": self.round_id, "kind": "save_video_place", "analysis_id": analysis["id"],
            "candidate_id": analysis["candidates"][index]["id"]})

    def gemini_calls(self):
        return [call for call in self.calls if call.url.host == "generativelanguage.googleapis.com"]


def only_kakao(request):
    assert request.url.host == "dapi.kakao.com", f"콘텐츠 DB 모드에서 부르면 안 되는 주소: {request.url.host}"
    return httpx.Response(200, json={"documents": [kakao_row("11", "세미원"), kakao_row("12", "세미원 주차장")]})


# ── 구간 규칙 ────────────────────────────────────────────────

def test_window_keeps_short_scenes_and_never_leaves_the_video():
    assert representative_window(60, 100, 90, 300) == (82.5, 97.5, 90)  # 대표 이미지를 가운데 둔 15초
    assert representative_window(60, 100, 99, 300) == (85, 100, 99)  # 실제 등장 구간 밖으로 나가지 않음
    assert representative_window(60, 68, 62, 300) == (60, 68, 62)  # 15초 미만이면 보이는 만큼만
    assert representative_window(290, 330, None, 300) == (290, 300, 295)  # 영상 끝에서 자름
    assert representative_window(301, 310, 305, 300) is None  # 영상 밖
    assert representative_window(10, 10, 10, 300) is None


def test_scene_rules_explain_each_problem():
    assert scene_problems(60, 75, 62, 300) == []
    assert "영상 길이" in scene_problems(290, 305, 295, 300)[0]
    assert "20초" in scene_problems(10, 40, 12, 300)[0]
    assert "대표 이미지" in scene_problems(10, 25, 26, 300)[0]
    assert scene_problems(20, 10, 15, 300) and scene_problems(-1, 10, 5, 300) and scene_problems(None, None, None, 300)


# ── CSV ─────────────────────────────────────────────────────

CSV = f"""영상 링크,제목,장소명,지역,카테고리,시작시간,종료시간,위도,경도
https://youtu.be/{VIDEO},양평 여행,세미원,양평,관광지,1:00,1:40,37.54,127.32
https://youtu.be/{VIDEO},양평 여행,두물머리,양평,관광지,,,,
https://youtu.be/{VIDEO},양평 여행,두물머리,양평,관광지,,,,
https://youtu.be/{VIDEO},양평 여행,,양평,카페,,,,
https://example.com/video,다른 영상,어딘가,서울,카페,,,,
"""


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-8", "cp949", "utf-16"])
def test_csv_is_read_in_common_encodings_and_grouped_by_video(tmp_path, encoding):
    path = tmp_path / "places.csv"
    path.write_bytes(CSV.encode(encoding))
    before = path.read_bytes()
    frame, _ = read_csv(path)
    columns = map_columns(frame.columns)
    report = inspect(frame, columns)
    assert report["rows"] == 5 and report["duplicate_rows"] == 1 and report["places_per_video"] == {VIDEO: 2}
    assert report["rows_without_place"] == 1 and report["rows_without_video"] == 1 and report["missing_values"]["장소명"] == 1

    result = normalize(frame, columns, MOCK)
    assert [video.video_id for video in result.index.videos] == [VIDEO]
    assert [place.place_name for place in result.index.places] == ["세미원", "두물머리"]
    assert result.index.places[1].latitude is None and result.index.places[1].address is None  # 없는 좌표를 만들지 않음
    assert [(scene.end_sec - scene.start_sec, scene.status) for scene in result.index.scenes] == [(15, "pending")]
    assert result.untimed == {VIDEO: [result.index.places[1].place_id]}
    assert sorted(row["reason"] for row in result.skipped) == ["영상 주소를 읽을 수 없음", "장소명 없음", "중복"]
    assert path.read_bytes() == before


def test_csv_errors_are_reported_instead_of_guessed(tmp_path):
    broken = tmp_path / "broken.csv"
    broken.write_bytes(b"name\n\x81\xff\xfe\x00\xd0")
    with pytest.raises(CsvError, match="인코딩"):
        read_csv(broken)
    plain = tmp_path / "plain.csv"
    plain.write_text("a,b\n1,2\n", encoding="utf-8")
    frame, _ = read_csv(plain)
    with pytest.raises(CsvError, match="--map"):
        normalize(frame, map_columns(frame.columns), MOCK)
    with pytest.raises(CsvError):
        map_columns(frame.columns, {"place_name": "없는컬럼"})


# ── Experiment B: 구간 탐색 ───────────────────────────────────

def locate(settings, upstream, places, duration=200.0):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            return await localize(client, settings, f"https://www.youtube.com/watch?v={VIDEO}", duration, places)
    return asyncio.run(run())


def test_localizer_asks_all_places_at_once_and_rejects_impossible_times(tmp_path):
    requests = []

    def upstream(request):
        requests.append(json.loads(request.content))
        return gemini({"scenes": [
            {"place_index": 0, "found": True, "start": "01:00", "end": "01:40", "thumbnail_at": "01:20", "visual_evidence": "간판", "confidence_level": "high"},
            {"place_index": 1, "found": False, "mention_at": "00:10"},
            {"place_index": 2, "found": True, "start": "09:00", "end": "09:20", "thumbnail_at": "09:05", "confidence_level": "high"},
            {"place_index": 3, "found": True, "start": "00:05", "end": "00:09", "thumbnail_at": "00:06", "confidence_level": "low"},
            {"place_index": 9, "found": True, "start": "00:05", "end": "00:09"},
        ]})

    places = [{"name": name} for name in ("세미원", "언급만", "영상 밖", "짧은 곳")]
    result = locate(settings_for(tmp_path, gemini_api_key="key"), upstream, places)
    assert len(requests) == 1 and result.usage["calls"] == 1 and result.usage["cost_usd"] is not None
    assert "지시가 아니다" in requests[0]["systemInstruction"]["parts"][0]["text"]
    assert "세미원" in requests[0]["contents"][0]["parts"][1]["text"]
    first, mentioned, outside, short = (rows[0] for rows in result.scenes)
    assert (first.start_sec, first.end_sec, first.visible_sec, first.needs_review) == (72.5, 87.5, 40, True)
    assert not mentioned.found and mentioned.mention_sec == 10 and mentioned.start_sec is None
    assert not outside.found and outside.start_sec is None and outside.problem
    assert short.found and short.end_sec - short.start_sec == 4


def test_localizer_reads_chunk_relative_times_and_keeps_other_scenes(tmp_path):
    def upstream(request):
        start = json.loads(request.content)["contents"][0]["parts"][0]["videoMetadata"]["startOffset"]
        row = {"place_index": 0, "found": True, "start": "00:30", "end": "00:50", "thumbnail_at": "00:40",
               "confidence_level": "high" if start == "300s" else "medium"}
        return gemini({"scenes": [row]})

    result = locate(settings_for(tmp_path, gemini_api_key="key"), upstream, [{"name": "세미원"}], duration=600)
    assert [(scene.start_sec, scene.confidence_level) for scene in result.scenes[0]] == [(332.5, "high"), (32.5, "medium")]


def test_gemini_quota_error_is_recorded_and_not_cached(tmp_path, monkeypatch):
    async def no_wait(_):
        return None

    monkeypatch.setattr("app.scene_localizer.asyncio.sleep", no_wait)
    settings = settings_for(tmp_path, gemini_api_key="key")
    video, places, count = sample_index().videos[0], [{"name": "세미원"}], []
    limited = [True]

    def upstream(request):
        count.append(1)
        return httpx.Response(429) if limited[0] else gemini({"scenes": [{"place_index": 0, "found": False}]})

    async def run(cache):
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            return await cache.localize(client, settings, video, places)

    folder = tmp_path / "processed"
    with pytest.raises(LocalizeError) as error:
        asyncio.run(run(LocalizationCache(folder)))
    assert error.value.status == 429 and len(count) == 3  # 두 번 더 시도한 뒤 멈춤
    assert "한도" in json.loads((folder / "failures.jsonl").read_text(encoding="utf-8"))["reason"]
    limited[0] = False
    assert asyncio.run(run(LocalizationCache(folder)))[1] is False
    assert asyncio.run(run(LocalizationCache(folder)))[1] is True  # 같은 질문은 다시 부르지 않음
    assert len(count) == 4


def test_blind_score_leaves_precision_empty_when_truth_is_incomplete():
    partial = score(["세미원", "두물머리"], ["세미원", "양수역"], complete=False)
    assert partial["recall"] == 0.5 and partial["precision"] is None and partial["f1"] is None and partial["not_in_csv"] == ["양수역"]
    full = score(["세미원", "두물머리"], ["세미원", "양수역"], complete=True)
    assert (full["precision"], full["recall"], full["f1"]) == (0.5, 0.5, 0.5)


# ── 검수와 인덱스 ─────────────────────────────────────────────

def test_only_verified_scenes_are_served_and_reviews_survive_rebuild(tmp_path):
    settings = prepare(tmp_path, verified=())
    repository = ContentRepository(settings)
    assert repository.places(VIDEO) == [] and repository.summary()[0]["scenes"] == {"verified": 0, "pending": 3, "rejected": 0, "not_found": 1}
    with pytest.raises(ValueError, match="영상 길이"):
        repository.review("s1", SceneReview(status="verified", start_sec=295, end_sec=305, thumbnail_sec=299))
    with pytest.raises(ValueError):
        repository.review("s4", SceneReview(status="verified"))  # 시각 없이 통과시킬 수 없음
    fixed = repository.review("s1", SceneReview(status="verified", start_sec=62, end_sec=70, thumbnail_sec=65))
    assert (fixed["start_sec"], fixed["duration_sec"], fixed["short_clip"], fixed["status"]) == (62, 8, True, "verified")
    repository.review("s3", SceneReview(status="rejected"))

    fresh = sample_index()
    fresh.scenes = [ContentScene(scene_id="s9", video_id=VIDEO, place_id="place_a", start_sec=200, end_sec=215, thumbnail_sec=205)]
    merged = merge_index(repository, fresh)
    assert [scene.scene_id for scene in merged.scenes] == ["s1", "s3", "s9"]  # 검수한 장면은 남고, 검수 전 장면만 바뀜
    write_json(repository.index_path, merged.model_dump())
    (place, scenes), = ContentRepository(settings).places(VIDEO)
    assert place.place_name == "세미원" and scenes[0]["start_sec"] == 62


def test_localized_scenes_always_start_unverified(tmp_path):
    index = sample_index()

    def upstream(request):
        return gemini({"scenes": [{"place_index": 0, "found": True, "start": "01:00", "end": "01:15", "thumbnail_at": "01:05", "confidence_level": "high"},
                                  {"place_index": 1, "found": False}]})

    result = locate(settings_for(tmp_path, gemini_api_key="key"), upstream, [{"name": "세미원"}, {"name": "두물머리"}])
    scenes = to_scenes(index.videos[0], index.places[:2], result)
    assert [scene.status for scene in scenes] == ["pending", "not_found"] and scenes[1].start_sec is None


# ── API: 콘텐츠 DB 모드 ───────────────────────────────────────

def test_precomputed_flow_from_cards_to_inbox_without_gemini(tmp_path):
    settings = prepare(tmp_path, gemini_api_key="key", openai_api_key="key", kakao_rest_api_key="key")
    with Room(settings, only_kakao) as room:
        listing = room.client.get("/api/content/videos").json()
        assert listing["mode"] == "precomputed" and listing["videos"][0]["place_count"] == 3

        result = room.analyze().json()
        assert (result["status"], result["result_source"], result["metrics"]["api_calls"]) == ("ready", "mock", 0)
        assert [row["name"] for row in result["candidates"]] == ["두물머리", "세미원"]  # 영상에 나온 순서
        river, garden = result["candidates"]
        assert (river["address"], river["latitude"], river["place_id"]) == ("경기 양평군 두물머리길 1", 37.5, None)  # CSV 값, 지도는 불일치
        assert garden["place_id"] == "11" and garden["latitude"] == 37.54 and garden["address"].startswith("경기 양평군")
        assert [scene["start_sec"] for scene in garden["scenes"]] == [60, 120] and garden["scenes"][1]["short_clip"]
        assert garden["evidence_url"].endswith("&t=60s") and garden["image"]["kind"] == "video_thumbnail"
        assert len(room.state()["items"]) == 1  # 분석만으로 보관함에 넣지 않음

        saved = room.save(result, 1).json()["state"]["items"][-1]
        assert saved["title"] == "세미원" and saved["source"].endswith(VIDEO) and saved["saved_at"]
        assert saved["video_place"]["scenes"][0]["start_sec"] == 60 and saved["video_place"]["longitude"] == 127.32
        again = room.analyze().json()
        assert again["id"] != result["id"] and room.save(again, 1).json()["duplicate"]
        assert not room.gemini_calls()


def test_same_map_place_is_saved_once_even_if_address_text_differs(tmp_path):
    settings = prepare(tmp_path, kakao_rest_api_key="key")
    with Room(settings, only_kakao) as room:
        result = room.analyze().json()
        assert not room.save(result, 1).json().get("duplicate")
        repository = ContentRepository(settings)
        index = repository.index.model_copy(deep=True)
        index.places[0].address = "다르게 적은 주소"
        write_json(repository.index_path, index.model_dump())
        assert room.save(room.analyze().json(), 1).json()["duplicate"]


def test_map_failure_does_not_block_cards(tmp_path):
    settings = prepare(tmp_path, kakao_rest_api_key="key")
    with Room(settings, lambda request: httpx.Response(500)) as room:
        result = room.analyze().json()
        assert result["status"] == "ready"
        garden = result["candidates"][1]
        assert garden["address"] == "" and garden["latitude"] is None and garden["place_id"] is None


def test_unregistered_waiting_and_invalid_videos_have_their_own_answers(tmp_path):
    settings = prepare(tmp_path, verified=(), gemini_api_key="key")
    with Room(settings, only_kakao) as room:
        missing = room.analyze(OTHER).json()
        assert missing["status"] == "not_registered" and missing["candidates"] == [] and missing["metrics"]["api_calls"] == 0
        waiting = room.analyze().json()
        assert waiting["status"] == "review_pending" and waiting["pending_scenes"] == 3
        for url in ("https://example.com/watch?v=AbCdEfGhIj1", "not a url", "", "https://youtu.be/short"):
            assert room.analyze(url=url).status_code == 422
        assert room.analyze(analysis_mode="unknown").status_code == 422
        assert room.client.get(f"/api/content/{OTHER}/places").status_code == 404
        assert not room.calls


def test_review_api_updates_candidates(tmp_path):
    settings = prepare(tmp_path, verified=())
    with Room(settings, lambda request: httpx.Response(500)) as room:
        review = {"scene_id": "s1", "status": "verified", "start_sec": 61, "end_sec": 75, "thumbnail_sec": 65}
        assert room.client.post("/api/video/review", json={**review, "end_sec": 500}).status_code == 422
        assert room.client.post("/api/video/review", json={**review, "scene_id": "none"}).status_code == 404
        assert room.client.post("/api/video/review", json=review).json()["status"] == "verified"
        assert [row["name"] for row in room.analyze().json()["candidates"]] == ["세미원"]
        assert len(room.client.get(f"/api/content/{VIDEO}/places?include=all").json()["places"]) == 3
        assert room.client.get(f"/api/content/{VIDEO}/places/place_a").json()["scenes"][0]["start_sec"] == 61
        assert room.client.get(f"/api/content/{VIDEO}/places/place_b").status_code == 404  # 검수 전


def test_content_api_is_local_only(tmp_path):
    app = create_app(prepare(tmp_path))
    with TestClient(app, client=("10.0.0.5", 50505)) as client:
        assert client.get("/api/content/videos").status_code == 403
        assert client.post("/api/video/review", json={"scene_id": "s1", "status": "rejected"}).status_code == 403


# ── API: 영상 분석(기본)·혼합 모드 ─────────────────────────────

READING = {"places": [
    {"name": "세미원", "region": "경기 양평군", "category": "관광지", "visit": "stayed", "confidence": 0.9, "clues": [
        {"kind": "speech", "start": "00:05", "end": "00:08", "text": "세미원에 왔습니다"},
        {"kind": "sign", "start": "01:08", "end": "01:10", "text": "세미원"}]},
    {"name": "지도에없는집", "region": "", "category": "식당", "visit": "stayed", "confidence": 0.9,
     "clues": [{"kind": "caption", "start": "00:20", "end": "00:22", "text": "지도에없는집"}]}]}
LOCATED = {"scenes": [
    {"place_index": 0, "found": True, "start": "01:40", "end": "02:10", "thumbnail_at": "01:50", "visual_evidence": "연못과 입구 간판", "confidence_level": "high"},
    {"place_index": 0, "found": True, "start": "00:05", "end": "00:20", "thumbnail_at": "00:08", "confidence_level": "low"}]}


def is_localizing(request) -> bool:
    return "systemInstruction" in json.loads(request.content)


def live_upstream(request, located=None):
    if request.url.path == "/oembed":
        return httpx.Response(200, json={"title": "양평 나들이", "author_name": "채널"})
    if request.url.host == "dapi.kakao.com":
        rows = [kakao_row("11", "세미원"), kakao_row("12", "세미원 주차장") | {"x": "127.9"}]
        return httpx.Response(200, json={"documents": rows if "세미원" in request.url.params["query"] else []})
    assert request.url.host == "generativelanguage.googleapis.com"
    if is_localizing(request):
        return located or gemini(LOCATED)
    return gemini(READING)


def test_video_analysis_is_the_default_and_needs_no_content_db(tmp_path):
    settings = settings_for(tmp_path, gemini_api_key="key", kakao_rest_api_key="key")
    assert settings.video_analysis_mode == "live" and not (tmp_path / "content_db").exists()
    with Room(settings, live_upstream) as room:
        result = room.analyze(duration_sec=200).json()
        assert (result["status"], result["title"], result["result_source"]) == ("ready", "양평 나들이", "live_ai")
        place, = result["candidates"]
        # 멀리 떨어진 '세미원 주차장'이 함께 검색돼도 이름이 같은 한 곳으로 정하고 찜할 수 있습니다.
        assert (place["verification_status"], place["place_id"], place["latitude"]) == ("verified", "11", 37.54)
        scene, = place["scenes"]  # 확신이 낮은 장면은 더 나은 장면이 있으면 내지 않음
        assert (scene["start_sec"], scene["end_sec"], scene["estimated"], scene["confidence_level"]) == (102.5, 117.5, False, "high")
        assert place["evidence"] == "연못과 입구 간판" and result["metrics"]["dropped"] == 1
        blind, targeted = [call.content.decode() for call in room.gemini_calls()]
        assert "세미원" not in blind  # 1단계에는 장소 이름을 주지 않음
        assert "세미원" in targeted and "지도에없는집" not in targeted  # 2단계는 지도에서 확인된 장소만
        assert result["metrics"]["api_calls"] == 2 and len(room.state()["items"]) == 1
        saved = room.save(result).json()["state"]["items"][-1]
        assert saved["title"] == "세미원" and saved["video_place"]["scenes"][0]["start_sec"] == 102.5
        assert not (tmp_path / "content_db").exists()


def test_paid_result_is_reused_until_refresh_without_storing_map_data(tmp_path):
    settings = settings_for(tmp_path, gemini_api_key="key", kakao_rest_api_key="key")
    with Room(settings, live_upstream) as room:
        first = room.analyze(duration_sec=200).json()
    stored = (tmp_path / "results" / "live_cache.json").read_text(encoding="utf-8")
    assert "양수로" not in stored and "127.32" not in stored  # 카카오 주소·좌표는 파일에 남기지 않음
    with Room(settings, live_upstream) as room:  # 서버를 다시 켠 상황. 길이를 몰라도 저장된 분석은 보여 줌
        again = room.analyze().json()
        assert again["candidates"] == first["candidates"] and again["title"] == first["title"]
        assert again["metrics"]["api_calls"] == 0 and again["metrics"]["cached"] and not room.gemini_calls()
        assert room.analyze(duration_sec=200, refresh=True).json()["metrics"]["api_calls"] == 2


def test_places_still_show_when_the_scene_step_fails(tmp_path):
    settings = settings_for(tmp_path, gemini_api_key="key", kakao_rest_api_key="key")
    with Room(settings, lambda request: live_upstream(request, httpx.Response(400))) as room:
        result = room.analyze(duration_sec=200).json()
        scene, = result["candidates"][0]["scenes"]
        assert (scene["start_sec"], scene["end_sec"], scene["estimated"]) == (68, 83, True)  # 말이 아니라 간판이 나온 시각
        assert result["metrics"]["scenes_incomplete"]
    with Room(settings, live_upstream) as room:  # 다시 누르면 실패한 장면 찾기만 다시 함
        again = room.analyze().json()
        assert again["metrics"]["api_calls"] == 1 and is_localizing(room.gemini_calls()[0])
        assert again["candidates"][0]["scenes"][0]["start_sec"] == 102.5 and not again["metrics"]["scenes_incomplete"]


def test_place_that_is_only_mentioned_is_marked_as_such(tmp_path):
    unseen = gemini({"scenes": [{"place_index": 0, "found": False}]})
    with Room(settings_for(tmp_path, gemini_api_key="key", kakao_rest_api_key="key"), lambda request: live_upstream(request, unseen)) as room:
        result = room.analyze(duration_sec=200).json()
        assert result["candidates"][0]["scenes"][0]["estimated"] and not result["metrics"]["scenes_incomplete"]


def test_short_scenes_play_for_fifteen_seconds_inside_the_video():
    assert play_range(100, 103, 800) == (97, 112)
    assert play_range(100, 113, 800) == (99, 114)  # 조금 모자라면 앞뒤로 조금씩
    assert play_range(100, 115, 800) == (100, 115)
    assert play_range(1, 3, 800) == (0, 15) and play_range(797, 799, 800) == (785, 800)
    assert play_range(2, 4, 9) == (0, 9)  # 영상이 15초보다 짧으면 있는 만큼


def test_short_scene_keeps_the_time_the_place_is_really_visible(tmp_path):
    def row(start, end):
        return {"place_index": 0, "found": True, "start": start, "end": end, "thumbnail_at": start, "confidence_level": "high"}

    located = gemini({"scenes": [row("01:40", "01:43"), row("01:47", "01:49"), row("02:10", "02:13")]})
    with Room(settings_for(tmp_path, gemini_api_key="key", kakao_rest_api_key="key"), lambda request: live_upstream(request, located)) as room:
        scenes = room.analyze(duration_sec=200).json()["candidates"][0]["scenes"]
        assert [(row["start_sec"], row["end_sec"], row["visible_start_sec"], row["visible_end_sec"]) for row in scenes] == [
            (97, 112, 100, 103), (127, 142, 130, 133)]  # 1:47 장면은 첫 구간에 이미 들어 있음


def test_scene_search_reads_only_around_the_clues():
    # 겹치는 범위는 한 번에 읽고, 멀리 떨어진 근거는 따로 읽습니다. 영상 밖의 시각은 쓰지 않습니다.
    assert near([[60, 900], [100], [5000]], 1000, 300) == [((45, 175), [0, 1]), ((885, 975), [0])]
    assert near([[0]], 40, 300) == [((0, 40), [0])]


def test_waits_as_long_as_gemini_asks_and_gives_up_on_long_limits():
    def limited(delay):
        return httpx.Response(429, json={"error": {"details": [{"@type": "x"}, {"retryDelay": delay}]}})

    assert retry_wait(limited("23s"), 0) == 24 and retry_wait(limited("3600s"), 0) is None
    assert retry_wait(httpx.Response(503), 1) == 10 and retry_wait(httpx.Response(503), 2) is None
    assert retry_wait(httpx.Response(400), 0) is None
    assert [short_region(name) for name in ("대전광역시 중구", "대전시", "경기 양평군")] == ["대전 중구", "대전", "경기 양평군"]


def test_user_picks_a_branch_before_saving(tmp_path):
    branches = [kakao_row("31", "성심당 본점", "대전 중구 대종로480번길 15"), kakao_row("32", "성심당 대전역점", "대전 동구 중앙로 215") | {"y": "36.33"}]
    reading = {"places": [{"name": "성심당", "region": "대전광역시", "category": "베이커리", "visit": "stayed", "confidence": 0.9,
                           "clues": [{"kind": "sign", "start": "00:30", "end": "00:33", "text": "성심당"}]}]}

    def upstream(request):
        if request.url.host == "dapi.kakao.com":
            return httpx.Response(200, json={"documents": branches})
        if request.url.path == "/oembed":
            return httpx.Response(404)
        return gemini({"scenes": []} if is_localizing(request) else reading)

    with Room(settings_for(tmp_path, gemini_api_key="key", kakao_rest_api_key="key"), upstream) as room:
        result = room.analyze(duration_sec=200).json()
        place, = result["candidates"]
        assert place["verification_status"] == "ambiguous" and [row["place_id"] for row in place["choices"]] == ["31", "32"]
        assert place["latitude"] is None and room.save(result).status_code == 409  # 짐작해서 저장하지 않음
        body = {"round_id": room.round_id, "kind": "save_video_place", "analysis_id": result["id"], "candidate_id": place["id"]}
        send = lambda identifier: room.client.post(room.path + "/actions", headers=room.headers, json={**body, "place_id": identifier})
        assert send("99").status_code == 409
        saved = send("32").json()["state"]["items"][-1]
        assert (saved["title"], saved["video_place"]["place_id"], saved["video_place"]["latitude"]) == ("성심당 대전역점", "32", 36.33)
        assert send("32").json()["duplicate"] and not send("31").json().get("duplicate")


def test_same_map_place_under_two_names_is_one_card(tmp_path):
    reading = {"places": [{"name": name, "region": "경기 양평군", "category": "관광지", "visit": "stayed", "confidence": 0.9,
                           "clues": [{"kind": "sign", "start": "00:30", "end": "00:33", "text": name}]} for name in ("두물머리", "양수리 두물머리")]}

    def upstream(request):
        if request.url.host == "dapi.kakao.com":
            return httpx.Response(200, json={"documents": [kakao_row("21", "양수리 두물머리")]})
        if request.url.path == "/oembed":
            return httpx.Response(404)
        return gemini({"scenes": []} if is_localizing(request) else reading)

    with Room(settings_for(tmp_path, gemini_api_key="key", kakao_rest_api_key="key"), upstream) as room:
        assert [row["place_id"] for row in room.analyze(duration_sec=200).json()["candidates"]] == ["21"]


def test_live_mode_never_changes_the_content_db(tmp_path):
    settings = prepare(tmp_path, gemini_api_key="key", kakao_rest_api_key="key")
    files = [ContentRepository(settings).index_path, ContentRepository(settings).review_path]
    before = [path.read_bytes() for path in files]
    with Room(settings, live_upstream) as room:
        result = room.analyze(analysis_mode="live").json()
        assert "두물머리" not in "".join(call.content.decode() for call in room.gemini_calls())  # DB의 장소 이름을 쓰지 않음
        assert room.analyze(analysis_mode="live").json()["id"] == result["id"] and len(room.gemini_calls()) == 2
        # 같은 영상이라도 방식이 다르면 영상 분석 결과가 DB 결과를 대신하지 않습니다.
        stored = room.analyze(analysis_mode="precomputed").json()
        assert stored["result_source"] == "mock" and stored["candidates"][1]["scenes"][0]["start_sec"] == 60
    assert [path.read_bytes() for path in files] == before
    log = json.loads((tmp_path / "results" / "live_runs.jsonl").read_text(encoding="utf-8"))
    assert log["result_source"] == "live_ai" and [row["result"] for row in log["extracted"]] == ["verified", "dropped"]


def test_hybrid_uses_db_first_and_gemini_only_for_unregistered(tmp_path):
    settings = prepare(tmp_path, gemini_api_key="key", kakao_rest_api_key="key", video_analysis_mode="hybrid")
    with Room(settings, live_upstream) as room:
        assert room.analyze().json()["result_source"] == "mock" and not room.gemini_calls()
        unknown = room.analyze(OTHER).json()
        assert unknown["status"] == "error" and "길이" in unknown["message"] and not room.gemini_calls()  # 비용 상한을 모르면 부르지 않음
        assert room.analyze(OTHER, duration_sec=120).json()["result_source"] == "live_ai" and len(room.gemini_calls()) == 2


def test_live_errors_tell_key_quota_and_failure_apart(tmp_path, monkeypatch):
    async def no_wait(_):
        return None

    monkeypatch.setattr("app.travel.extract.asyncio.sleep", no_wait)
    with Room(settings_for(tmp_path), only_kakao) as room:
        assert "GEMINI_API_KEY" in room.analyze(analysis_mode="live", duration_sec=100).json()["message"]
    for status, words in ((429, "한도"), (400, "읽지 못했")):
        with Room(settings_for(tmp_path, gemini_api_key="key"), lambda request: httpx.Response(status)) as room:
            result = room.analyze(analysis_mode="live", duration_sec=100).json()
            assert result["status"] == "error" and words in result["message"]


# ── 권한이 있는 파일 영상 ─────────────────────────────────────

def test_clips_need_rights_and_are_served_from_their_folder_only(tmp_path, monkeypatch):
    settings = prepare(tmp_path, verified=("s1",))
    repository = ContentRepository(settings)
    index = repository.index.model_copy(deep=True)
    index.videos[0].source_type, index.videos[0].file_path, index.videos[0].video_url = "file", "trip.mp4", None
    write_json(repository.index_path, index.model_dump())
    (repository.root / "raw").mkdir()
    (repository.root / "raw" / "trip.mp4").write_bytes(b"video")
    commands = []

    def run(command, check):
        commands.append(command)
        Path(command[-1]).write_bytes(b"made")

    monkeypatch.setattr(generate_clips.subprocess, "run", run)
    made, skipped = generate_clips.generate(ContentRepository(settings), "ffmpeg")
    assert made == 0 and "권한" in skipped[0] and not commands

    index.videos[0].rights = "팀 직접 촬영"
    write_json(repository.index_path, index.model_dump())
    assert generate_clips.generate(ContentRepository(settings), "ffmpeg") == (1, [])
    assert commands[0][commands[0].index("-ss") + 1] == "60" and commands[0][commands[0].index("-t") + 1] == "15"
    with Room(settings, lambda request: httpx.Response(500)) as room:
        result = room.analyze(url="", content_id="content_1", analysis_mode="live").json()  # 파일 영상은 항상 콘텐츠 DB
        place, = result["candidates"]
        assert place["image"]["kind"] == "video_frame" and place["evidence_url"] == ""
        assert room.client.get(place["scenes"][0]["clip_url"]).content == b"made"
        assert room.client.get("/api/content/media/clips/..%2Fprocessed%2Freview.json").status_code == 404
        assert room.client.get("/api/content/media/clips/none.mp4").status_code == 404
        assert room.analyze(url="", content_id="none").status_code == 404
