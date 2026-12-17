"""계약 1.5.3: 후보 개수 상수(주제당 4곳·최대 16곳, 주제 없으면 최대 5곳), Candidate.rank 설명, 준비 질문 순서
(동행 → 분위기 → 귀가 시각), POST /v1/itineraries의 담기 상한(MAX_STOPS, 목적지가 있으면 하나 적게) 검사.
칸·키·값 목록은 바뀌지 않았다(설명·상수·검사만). 옛 화면은 5곳 이상을 한 번에 담지 않는 한 그대로 동작한다."""

import json
from pathlib import Path
from typing import get_args

import schemas as s
from app import prep
from nlu.understand import understand_rules

ROOT = Path(__file__).resolve().parents[2]


def test_version():
    assert s.CONTRACT_VERSION >= "1.5.3-draft"  # 1.6부터는 test_contract_16


def test_candidate_count_constants():
    assert (s.MAX_CANDIDATES, s.MAX_CANDIDATES_PER_THEME, s.MAX_THEMED_CANDIDATES) == (5, 4, 16)
    assert s.MAX_THEMED_CANDIDATES == 4 * s.MAX_CANDIDATES_PER_THEME and s.MAX_STOPS == 4


def test_keys_and_values_did_not_change():
    assert get_args(s.PrepQuestionKey) == ("destination", "arrive_by", "return_by", "companions", "mood")
    assert set(s.ItineraryCreate.model_fields) == {"request_id", "trip_id", "candidate_ids", "list_version"}
    assert set(s.RecommendResponse.model_fields) == {"list_version", "condition_version", "candidates", "shortage", "themes",
                                                       "course_pick"}


def test_prep_order_is_one_list_in_the_server():
    assert prep.ORDER == ("companions", "mood", "return_by")
    assert all(key in get_args(s.PrepQuestionKey) for key in prep.ORDER)
    source = Path(s.__file__).read_text(encoding="utf-8").replace("\r\n", "\n")
    assert "companions(동행) → mood(분위기) →\nreturn_by(귀가 시각)" in source  # PrepQuestionKey 설명의 순서


def test_next_key_rules():
    assert prep.first_key(set()) == "companions"
    assert prep.next_key("companions", set(), False) == "mood"
    assert prep.next_key("companions", {"mood"}, False) == "return_by"  # 아는 답은 건너뛴다
    assert prep.next_key("companions", {"mood", "return_by"}, False) == prep.END  # 바로 추천
    assert prep.next_key("companions", {"mood", "return_by"}, True) == "mood"  # 처음부터 다시: 다시 묻는다
    assert prep.next_key("return_by", set(), False) == prep.END
    assert prep.next_key("destination", set(), False) == "arrive_by"  # 목적지 우선 흐름
    assert prep.next_key("arrive_by", {"arrive_by"}, False) == "companions"
    assert prep.next_key("mood", {"arrive_by"}, False) == prep.END  # 도착 시각을 받았으면 귀가 시각은 묻지 않는다


def test_generated_contracts_carry_the_new_descriptions():
    types = (ROOT / "contracts" / "types.ts").read_text(encoding="utf-8")
    assert s.CONTRACT_VERSION in types  # 1.6부터 1.6.0-draft
    assert "MAX_CANDIDATES_PER_THEME(4)" in types and "MAX_THEMED_CANDIDATES(16)" in types and "MAX_CANDIDATES(5)" in types
    assert "목록 전체에서 1부터 이어지는 번호" in types  # Candidate.rank
    assert "목적지와 합쳐 MAX_STOPS(4)곳 이하" in types  # ItineraryCreate
    assert "첫 질문(companions)부터" in types  # AskRequest
    openapi = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
    assert openapi["info"]["version"] == s.CONTRACT_VERSION
    for field in ("page", "has_more", "offset"):  # 서버 풀 없음: 다음 추천은 화면이 받은 목록 안에서 넘긴다
        assert field not in openapi["components"]["schemas"]["RecommendResponse"]["properties"]


def test_bridge_doc_mentions_153():
    bridge = (ROOT / "contracts" / "BRIDGE.md").read_text(encoding="utf-8")
    assert "## 계약 1.5.3" in bridge and "VALIDATION_ERROR" in bridge and "companions" in bridge


# --- 화면 동작 규칙 문구(UI 1216: [전체] 탭, 주제 화살표) --------------------------------------------------


def rule(text):
    return understand_rules(text, s.UnderstandContext(session_id="s", mode="travel"))


def test_other_places_phrases_are_the_all_tab_not_a_departure():
    for text in ("그 외 장소들로 가자", "그 외 장소 보여줘", "전체 장소 보여줘"):
        intent = rule(text)
        assert (intent.type, intent.slots) == (s.IntentType.UI_ACTION, {"action": "show_all_places"}), text


def test_next_recommendation_phrases():
    for text in ("다음 추천", "다른 추천 보여줘"):
        intent = rule(text)
        assert (intent.type, intent.slots) == (s.IntentType.UI_ACTION, {"action": "next_recommendation"}), text
