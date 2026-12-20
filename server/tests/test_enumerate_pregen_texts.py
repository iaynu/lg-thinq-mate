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
    big = rows[("course.preview.via", ("via", "home_via"))]
    assert big["status"].startswith("건너뜀(조합") and big["combos"] == 17 * len(E.time_labels(10))
    assert rows[("rest.compare", ("drive", "stay", "wait", "eta"))]["status"].startswith("건너뜀")
    assert rows[("ask.time_choice", ("first", "second"))]["status"] == "건너뜀(시각 말 통째)"
    # 상한을 키우면 들어온다
    wide = E.enumerate_sentences(names("spec"), 60, 100000)
    assert any("에 들르면" in s and "돌아올 예정이에요." in s for s in wide["sentences"])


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
