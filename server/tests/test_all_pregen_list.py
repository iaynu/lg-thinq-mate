"""합친 소리 목록(tts/pregen_texts_all.txt)이 unified 목록과 열거 목록을 이은 것과 같고, 두 목록이 펼친 글을 모두 담는다."""

from scripts import make_all_pregen_texts as merged
from tts import pregen


def test_the_all_list_is_the_two_lists_joined():
    assert merged.TARGET.read_text(encoding="utf-8") == merged.render()


def test_the_all_list_reads_every_sentence_of_both():
    both = set(pregen.read_texts(merged.TARGET))
    for path in merged.SOURCES:
        assert set(pregen.read_texts(path)) <= both, path.name


def test_the_all_list_has_no_duplicate_lines():
    body = [line for line in merged.TARGET.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]
    assert len(body) == len(set(body))
