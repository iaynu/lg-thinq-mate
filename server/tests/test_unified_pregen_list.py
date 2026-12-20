"""통합 서버의 소리 목록(tts/pregen_texts_unified.txt)이 명세·216곳 목록을 이은 것과 같고, 두 목록이 펼친 글을 모두 담는다."""

from scripts import make_unified_pregen_texts as unified
from tts import pregen


def test_the_unified_list_is_the_two_lists_joined():
    assert unified.TARGET.read_text(encoding="utf-8") == unified.render()


def test_the_unified_list_reads_every_sentence_of_both():
    both = set(pregen.read_texts(unified.TARGET))
    for path in unified.SOURCES:
        assert set(pregen.read_texts(path)) <= both, path.name
