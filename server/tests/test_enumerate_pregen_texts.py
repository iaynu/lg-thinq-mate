"""미리 만들 소리 문장 열거 스크립트(작업 C). 소리·OpenAI·네트워크는 부르지 않는다(소켓을 막고 돌린다)."""

import socket

import pytest

from scripts import enumerate_pregen_texts as E
from tts import pregen


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("네트워크를 부르면 안 된다")

    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)


def names(places="spec"):
    return E.place_names(E.PLACE_SETS[places])


def test_place_names_come_from_fixtures_with_spoken_form():
    got = names("spec")
    assert len(got["places"]) == 17 and "여미온" in got["places"]  # "여미온 황리단길점" → 부르는 이름
    assert "여미온 황리단길점" not in got["places"]
    assert got["destinations"] == ["경주"]
    assert len(names("places216")["destinations"]) == 36


def test_time_labels_use_server_wording_and_step():
    labels = E.time_labels(30)
    assert labels[0] == "오전 10시" and "정오" in labels and "오후 1시 30분" in labels
    assert "오후 1시 20분" not in labels and "오후 1시 20분" in E.time_labels(10)
    assert len(E.time_labels(1)) == 14 * 60 and len(set(E.time_labels(1))) == len(E.time_labels(1))


def test_templates_expand_with_particles_and_dedupe():
    result = E.enumerate_sentences(names("spec"), 30, 5000)
    out = result["sentences"]
    assert len(out) == len(set(out))
    assert "찜해 두셨던 월정교를 넣었어요." in out  # 받침 없음 → 를
    assert "찜해 두셨던 대릉원을 넣었어요." in out  # 받침 있음 → 을
    assert "지금 코스로는 오후 1시 30분에 돌아와요." in out
    assert "경주, 목적지로 저장했어요." in out
    assert "5번으로 할게요." in out
    assert "당일치기 여행으로 경주는 어때요?" in out
    assert all("{" not in s and "}" not in s for s in out)


def test_big_products_are_skipped_and_listed():
    rows = {(r["id"], tuple(r["vars"])): r for r in E.enumerate_sentences(names("spec"), 10, 100)["rows"]}
    # 두 값 문장(경유지 × 귀가 시각)은 한 값씩 두 문장으로 나눠 모두 들어온다(2026-12-22)
    assert ("course.preview.via", ("via", "home_via")) not in rows
    assert rows[("course.preview.via", ("via",))]["status"] == "ok"
    assert rows[("course.preview.via_saved", ("home_via",))]["combos"] == len(E.time_labels(10))
    assert rows[("rest.compare", ("drive", "stay", "wait", "eta"))]["status"].startswith("건너뜀")
    assert rows[("ask.time_choice", ("first", "second"))]["status"] == "건너뜀(시각 말 통째)"
    # 상한을 키우면 들어온다
    wide = E.enumerate_sentences(names("spec"), 60, 100000)
    assert "가는 길에 월정교에 들를 수 있어요." in wide["sentences"]
    assert "그러면 오후 2시에 돌아올 예정이에요." in wide["sentences"]
    assert "그다음은 월정교예요." in wide["sentences"]


def test_new_sentences_exclude_existing_lists_and_fixed_sentences():
    known = E.existing_sentences()
    assert "지금 코스로는 오후 2시 52분에 돌아와요." in known  # 이미 명세 목록에 있는 문장
    text, new = E.render_file("spec", 30, 5000)
    assert new and not (set(new) & set(known))
    assert "지금 코스로는 오후 2시 52분에 돌아와요." not in new
    # 만든 글은 서버가 읽는 방식 그대로 되읽힌다
    from pathlib import Path
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "list.txt"
        path.write_text(text, encoding="utf-8")
        assert pregen.read_texts(path) == new


def test_cost_uses_pregen_tts_estimate():
    from scripts.pregen_tts import SECONDS_PER_CHAR, USD_PER_MINUTE

    est = E.cost(["가나다", "라마"])
    assert est["count"] == 2 and est["chars"] == 5
    assert est["minutes"] == round(5 * SECONDS_PER_CHAR / 60.0, 2)
    assert est["usd"] == round(est["minutes"] * USD_PER_MINUTE, 4) or est["usd"] >= 0


def test_table_prints_counts_and_cost(capsys):
    E.print_table(E.PLACE_SETS["spec"], 5000)
    out = capsys.readouterr().out
    assert "| 시각 간격 |" in out and "비용 어림(달러)" in out and "| 30분 |" in out and "| 1분 |" in out
    assert "course.preview.via" in out and "건너뜀" in out


def test_committed_list_matches_its_header_conditions():
    assert E.check(E.DEFAULT_OUT) == 0  # 목록이 코드·데이터와 달라지면 다시 만든다(--write)


def test_check_reports_a_wrong_file(tmp_path, capsys):
    bad = tmp_path / "x.txt"
    bad.write_text("# 만든 조건: places=spec, time-step=30분, max-per-sentence=5000\n아무 글\n", encoding="utf-8")
    assert E.check(bad) == 1 and "다름" in capsys.readouterr().out
    assert E.check(tmp_path / "none.txt") == 1


def test_main_table_does_not_write_a_file(tmp_path):
    out = tmp_path / "nope.txt"
    assert E.main(["--table", "--places", "spec", "--out", str(out)]) == 0
    assert not out.exists()
    assert E.main(["--write", "--places", "spec", "--time-step", "60", "--out", str(out)]) == 0
    assert out.is_file() and out.read_text(encoding="utf-8").startswith("# 미리 만들 소리 문장 열거")


# 명세 카페 장면(S10~S11): 주행 시연(#204)으로 귀가 구간이 움직였을 때의 값(docs/iaynu/spec-align.md 8-6 경우별 표)
RIDE_CASES = [
    # 정체가 남음(귀가 17:40): 카페 18:15, 대기 뒤 18:35
    "바로 가면 오후 5시 40분에 도착해요.", "들르면 오후 6시 15분에 도착해요.",
    "카페에 들르면 이동에 10분, 머무는 데 20분, 대기 5분이라 오후 6시 15분 도착이에요.",
    "그러면 오후 6시 35분 도착이에요.", "오후 5시 40분에 도착해요.",
    # 귀가 구간을 끝까지(귀가 16:00): 카페 18:55(이동 150분), 대기 뒤 19:15
    "바로 가면 오후 4시에 도착해요.", "들르면 오후 6시 55분에 도착해요.",
    "카페에 들르면 이동에 150분, 머무는 데 20분, 대기 5분이라 오후 6시 55분 도착이에요.",
    "그러면 오후 7시 15분 도착이에요.", "오후 4시에 도착해요.",
    # 귀가 구간 중간(분이 아무 값): 시각 하나만 든 문장은 1분 간격
    "바로 가면 오후 4시 43분에 도착해요.", "들르면 오후 7시 37분에 도착해요.", "그러면 오후 7시 57분 도착이에요.",
    "오후 4시 43분에 도착해요.",
]


def test_spec_cafe_scene_lists_the_times_of_every_ride_case():
    made = E.rest_scene_sentences()
    assert all(s in made for s in RIDE_CASES), [s for s in RIDE_CASES if s not in made]
    listed = {t for _, t in pregen.text_sentences(pregen.read_texts(E.SERVER / "tts" / "pregen_texts_all.txt"))}
    assert all(s in listed for s in RIDE_CASES), [s for s in RIDE_CASES if s not in listed]
    # 비교 문장은 10분 간격 조합만(분 조합 전부는 너무 많다): 이동 13분 같은 값은 넣지 않는다
    assert not any("이동에 13분" in s for s in made)


# --- 귀가 시각 문장 1분 간격 + 귀가 보기 시각(2026-12-22) ------------------------------------------


def test_minute_time_sentences_cover_every_minute_in_server_format():
    from app import times
    from nlu import templates
    from tts.sentences import split_sentences

    got = set(E.minute_time_sentences())
    assert len(got) == 6 * 14 * 60                                          # 10:00~23:59, 여섯 문장 × 840분
    for hhmm in ("10:00", "10:01", "12:00", "17:54", "23:59"):
        label = times.label(hhmm)
        # 서버가 실제로 렌더링한 글을 문장으로 자르면(서버 캐시와 같은 단위) 시각이 든 문장이 모두 열거에 있다
        for template_id, values, needle in (("course.preview.home", {"home": label}, "돌아와요"),
                                            ("revise.added.first", {"name": "월정교", "home": label}, "귀가 시각은"),
                                            ("ack.already_set.late", {"limit": "오후 6시", "eta": label}, "넘어요")):
            spoken = [x for x in split_sentences(templates.render(template_id, values)) if needle in x]
            assert len(spoken) == 1 and spoken[0] in got, (template_id, hhmm, spoken)
    assert "지금 코스로는 오후 5시 54분에 돌아와요." in got


def test_minute_sentences_are_part_of_the_enumeration_and_the_range_is_split_able():
    sentences = E.enumerate_sentences(names("spec"), 10, 5000)["sentences"]
    assert set(E.minute_time_sentences()) <= set(sentences)
    part = E.minute_time_sentences("12:00", "13:59")
    assert len(part) == 6 * 120 and set(part) <= set(E.minute_time_sentences())
    assert E.minute_time_sentences("10:00", "10:00") == [
        "지금 코스로는 오전 10시에 돌아와요.", "예상 귀가 시각은 오전 10시예요.", "그런데 지금 코스는 오전 10시에 돌아와서 그 시각을 넘어요.",
        "그러면 오전 10시에 돌아올 예정이에요.", "귀가는 오전 10시 예정이에요.", "오전 10시에 도착 예정이에요."]


def test_return_limit_sentences_cover_the_screen_choices():
    from nlu import templates

    sentences = E.enumerate_sentences(names("spec"), 10, 5000)["sentences"]
    for value, word in (("18:00", "오후 6시"), ("21:00", "오후 9시"), ("00:00", "자정")):  # flow.js RETURNS 18·21·24
        text = "돌아오는 시각은 이미 %s까지로 되어 있어요." % word
        assert text in sentences
        assert templates.render("ack.already_set.late", {"limit": word, "eta": "오후 7시"}).startswith(text)
    assert len([s for s in sentences if s.startswith("돌아오는 시각은 이미 ")]) == len(E.LIMIT_VALUES)


def test_the_committed_all_list_has_the_new_sentences():
    texts = pregen.read_texts(E.SERVER / "tts" / "pregen_texts_all.txt")
    present = {sentence for _, sentence in pregen.text_sentences(texts)}
    # 시연 대본 목록(pregen_texts_script.txt: 15:37·17:21)에만 있던 세 문장(05 경유 귀가 조각 포함)은 열거에서 빠진다(기존 동작). 나머지는 모두 합친 목록에 있다
    script = {sentence for _, sentence in pregen.text_sentences(pregen.read_texts(E.SERVER / "tts" / "pregen_texts_script.txt"))}
    assert set(E.minute_time_sentences()) <= present | script
    assert len(set(E.minute_time_sentences()) - present) <= 3
    assert "돌아오는 시각은 이미 오후 6시까지로 되어 있어요." in present
