"""장소 별칭 표(travel/fixtures/aliases/place_aliases.json)가 시연 지역 파일(demo16.json)과 어긋나지 않는지.

- 표의 키는 demo16의 16곳과 이전 이름 보문호반길뿐이다. demo16의 16곳은 모두 키로 있다.
- 한 말(정규화한 글자)은 demo16의 한 곳에만 맞는다: 별칭이 다른 곳의 이름·별칭과 겹치지 않는다.
- 별칭은 비어 있지 않고, 번호 말("1번", "세 번째")이 아니며, 같은 곳 안에서 겹치지 않는다.
- 줄인 이름(경주박물관·안압지·천년숲정원·고래박물관·태화강·황리단길)과 새 4곳의 별칭이 demo16 목록에서 맞는 곳의 번호로 바뀌고,
  규칙(match_pick)도 그 말을 장소 이름으로 알아본다.
"""

import json
from pathlib import Path

import pytest

import schemas as s
import stubs
from app.pipeline import ranks_from_names
from nlu import place_names
from nlu.normalize import normalize
from nlu.understand import understand_rules
from test_pipeline_approve import I

DEMO16 = Path(__file__).resolve().parents[1] / "travel" / "fixtures" / "demo16.json"
DEMO_NAMES = [p["name"] for p in json.loads(DEMO16.read_text(encoding="utf-8"))["places"]]
LEGACY_KEYS = {"보문호반길"}  # 이전 목록의 이름. demo16에서는 "보문호"가 서버 이름이다.


def demo_candidates():
    base = stubs.load("m4").recommend(None, [], [])[0]
    return [base.model_copy(update={"id": "cand-%d" % i, "place_id": "place-%d" % i, "rank": i,
                                    "place": s.PlaceSummary(name=name, data_source="team")})
            for i, name in enumerate(DEMO_NAMES, 1)]


def rank_of(name):
    return DEMO_NAMES.index(name) + 1


def test_keys_are_the_demo16_places_plus_the_legacy_name():
    assert len(DEMO_NAMES) == 16 and len(set(DEMO_NAMES)) == 16
    assert set(place_names.ALIASES) == set(DEMO_NAMES) | LEGACY_KEYS


def test_each_spoken_key_belongs_to_one_demo16_place():
    owner = {}
    for name in DEMO_NAMES:
        for key in place_names.match_keys(name):
            assert owner.setdefault(key, name) == name, "%r는 %s와 %s 둘 다에 맞는다" % (key, owner[key], name)


@pytest.mark.parametrize("name", sorted(place_names.ALIASES))
def test_aliases_are_clean(name):
    aliases = place_names.ALIASES[name]
    norms = [normalize(a) for a in aliases]
    assert all(norms), "빈 별칭"
    assert len(set(norms)) == len(norms), "같은 곳 안에서 겹치는 별칭"
    assert normalize(name) not in norms, "서버 이름과 같은 별칭"
    assert not any(place_names.spoken_rank(a) for a in aliases), "번호 말은 별칭이 될 수 없다"


SHORT = {
    "경주박물관": "국립경주박물관", "안압지": "동궁과 월지", "천년숲정원": "경북천년숲정원",
    "고래박물관": "장생포 고래박물관", "태화강": "태화강 국가정원", "황리단길": "여미온 황리단길점",
    "울산 미술관": "울산시립미술관", "시립미술관": "울산시립미술관", "간절곶 등대": "간절곶", "간절곳": "간절곶",
    "경주 첨성대": "첨성대", "천년숲": "경북천년숲정원", "경상북도 천년숲정원": "경북천년숲정원",
}


@pytest.mark.parametrize("spoken,place", sorted(SHORT.items()))
def test_alias_picks_its_place_in_the_demo16_list(spoken, place):
    assert spoken in place_names.ALIASES[place]
    assert ranks_from_names([spoken], demo_candidates()) == ([rank_of(place)], None)


@pytest.mark.parametrize("spoken", sorted(SHORT))
def test_pick_rule_knows_the_alias(spoken):
    context = s.UnderstandContext(session_id="s", candidate_ids=["cand-%d" % i for i in range(1, 17)])
    found = understand_rules("%s랑 3번 골라줘" % spoken, context)
    assert (found.type, found.slots) == (I.SELECT_CANDIDATE, {"names": [normalize(spoken), "3번"]})


def test_every_demo16_place_is_picked_by_its_own_name():
    cands = demo_candidates()
    for i, name in enumerate(DEMO_NAMES, 1):
        assert ranks_from_names([name], cands) == ([i], None)
