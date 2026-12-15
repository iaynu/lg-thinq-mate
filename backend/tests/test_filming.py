"""드라마 촬영지 찾기. OpenAI·카카오 응답과 장소·주소는 모두 지어낸 예시이고, 실제 호출은 하지 않습니다."""
import asyncio
import json
from datetime import datetime, timezone

import httpx

from app.config import Settings
from app.filming import (POLICY, RawLocations, Scene, checked_locations, find_filming, merge_locations, on_map,
                         search_locations)
from app.providers import PlaceHit

PAGE = "https://news.example.com/article/1"
NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)


def settings() -> Settings:
    return Settings(_env_file=None, openai_api_key="sk-test", gilmok_analysis_model="test-model")


def place(name, role, setting, private=False, quote="여기서 촬영됐다", source_url=PAGE) -> dict:
    return {"name": name, "region": "예시도 예시시", "role": role, "setting": setting, "private": private,
            "source_url": source_url, "quote": quote}


def scene(index, setting, looks="모습") -> Scene:
    return Scene(index=index, start_sec=index * 60, end_sec=index * 60 + 30, setting=setting, looks=looks, visible_text="")


def reply(payload: dict, sources=()) -> dict:
    output = [{"type": "web_search_call", "action": {"sources": [{"url": url, "title": "예시 기사"} for url in sources]}}]
    output.append({"type": "message", "content": [{"type": "output_text", "text": json.dumps(payload, ensure_ascii=False)}]})
    return {"output": output if sources else output[1:], "usage": {"input_tokens": 10, "output_tokens": 5}}


class Fake:
    """OpenAI 응답을 차례로 돌려주고, 받은 요청을 남깁니다. Gemini가 불리면 실패합니다."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.openai.com":
            self.sent.append(json.loads(request.content))
            return httpx.Response(200, json=self.answers.pop(0))
        if request.url.path == "/oembed":
            return httpx.Response(200, json={"title": "예시 드라마 리뷰", "author_name": "예시 채널"})
        raise AssertionError(f"부르면 안 되는 주소: {request.url.host}")


class Map:
    def __init__(self, *names):
        self.names = names

    async def search_places(self, query):
        return [PlaceHit(place_id=str(index), name=name, address="예시 주소", lat=37.0, lng=127.0, provider="kakao", fetched_at=NOW)
                for index, name in enumerate(self.names)]


def run(fake: Fake, call):
    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
            return await call(client)
    return asyncio.run(go())


def test_only_places_with_a_seen_source_and_a_quote_are_kept():
    found = RawLocations(title="예시", locations=[
        place("예시대교", "극 중 다리", "bridge"),
        place("지어낸다리", "극 중 다리", "bridge", source_url="https://never.seen.example/page"),
        place("인용없는학교", "극 중 학교", "school", quote=" "),
        place("예시대교", "같은 곳 두 번", "bridge"),
        place("예시집", "주인공 집", "home", private=True),
    ])
    kept, dropped = checked_locations(found, {PAGE + "/": "예시 기사"})
    assert [row["name"] for row in kept] == ["예시대교", ""]
    assert kept[0]["source_url"] == PAGE + "/" and kept[0]["found_on"]
    assert kept[1]["quote"] == "" and kept[1]["region"] == ""  # 개인 공간은 이름·지역·인용을 내지 않습니다.
    assert [row["name"] for row in dropped] == ["지어낸다리", "인용없는학교"]


def test_places_found_before_are_kept_and_counted_once():
    earlier = {**place("예시대교", "극 중 다리", "bridge"), "source_title": "기사", "map": {"place_id": "1"}, "scenes": []}
    fresh = [{**place("예시대교", "다른 설명", "bridge"), "source_title": "기사", "found_on": "2026-12-15"},
             {**place("예시고", "극 중 학교", "school"), "source_title": "기사", "found_on": "2026-12-15"}]
    merged, added = merge_locations([earlier], fresh)
    assert [row["name"] for row in merged] == ["예시대교", "예시고"]
    assert merged[0]["role"] == "극 중 다리" and merged[0]["found_on"] == ""  # 전의 것을 두고, 없던 날짜 칸은 비웁니다.
    assert "map" not in merged[0] and added == 1


def test_scenes_link_a_whole_role_group_and_never_a_different_kind():
    listing = reply({"title": "예시 드라마", "locations": [
        place("예시대교", "극 중 한강 다리", "bridge"),
        place("예시중학교", "극 중 자감고", "school"),
        place("예시고등학교", "극 중 자감고", "school"),
        place("예시집", "주인공 집", "home", private=True),
    ]}, sources=[PAGE])
    matches = reply({"matches": [
        {"scene_index": 0, "location_index": 0, "reason": "밤의 철제 다리"},
        {"scene_index": 1, "location_index": 1, "reason": "학교 알림판"},
        {"scene_index": 2, "location_index": 0, "reason": "거리인데 다리로 고름"},
        {"scene_index": 1, "location_index": 0, "reason": "한 장면에 두 번째"},
        {"scene_index": 3, "location_index": 3, "reason": "개인 공간"},
    ]})
    fake = Fake(listing, matches)
    scenes = [scene(0, "bridge"), scene(1, "school"), scene(2, "street"), scene(3, "home")]
    title, locations, dropped, usage = run(fake, lambda client: search_locations(client, settings(), "예시 리뷰", scenes))

    linked = {row["name"] or "(개인)": [hit["scene_index"] for hit in row["scenes"]] for row in locations}
    assert linked == {"예시대교": [0], "예시중학교": [1], "예시고등학교": [1], "(개인)": []}
    assert dropped == [] and usage["found"] == 4 and usage["added"] == 4 and usage["input_tokens"] == 20

    listing_request, match_request = fake.sent
    assert listing_request["tools"][0]["type"] == "web_search"
    assert json.loads(listing_request["input"])["scene_kinds"] == ["bridge", "school", "street"]
    assert "tools" not in match_request  # 장면 연결은 웹 검색 없이 합니다.
    sent = json.loads(match_request["input"])
    assert [row["names"] for row in sent["locations"]] == [["예시대교"], ["예시중학교", "예시고등학교"]]
    assert [row["scene_index"] for row in sent["scenes"]] == [0, 1, 2]  # 집 장면은 보내지 않습니다.


def test_saved_scenes_and_places_are_reused_without_reading_the_video_again():
    known = {**place("예시대교", "극 중 다리", "bridge"), "source_title": "기사", "found_on": "2026-12-14",
             "map": {"place_id": "1"}, "scenes": []}
    saved = {"policy": POLICY, "video_id": "abcdefghijk", "scenes": [scene(0, "bridge").model_dump()],
             "reading": {"calls": 5, "cost_usd": 0.04}, "locations": [known]}
    fake = Fake(reply({"title": "예시 드라마", "locations": [place("예시공원", "극 중 산책로", "park")]}, sources=[PAGE]),
                reply({"matches": [{"scene_index": 0, "location_index": 0, "reason": "다리"}]}))
    result = run(fake, lambda client: find_filming(client, settings(), Map("예시대교"), "abcdefghijk", 600, saved=saved))

    assert result["reading"]["cached"] is True  # Gemini를 부르면 Fake가 실패합니다.
    assert [row["name"] for row in result["locations"]] == ["예시대교", "예시공원"]
    assert result["search"]["added"] == 1 and result["locations"][0]["found_on"] == "2026-12-14"
    assert result["results"][0]["status"] == "matched"
    assert result["results"][0]["places"][0]["map"]["place_id"] == "0"


def test_map_value_only_when_one_place_matches():
    assert asyncio.run(on_map(Map("예시대교", "예시대교"), "예시대교", "예시시")) is None
    assert asyncio.run(on_map(Map("다른곳"), "예시대교", "예시시")) is None
    spot = asyncio.run(on_map(Map("예시대교", "예시대교 주차장"), "예시대교", "예시시"))
    assert spot["place_id"] == "0" and spot["map_url"].endswith("/0")
