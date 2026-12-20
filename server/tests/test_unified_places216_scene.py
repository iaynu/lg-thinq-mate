"""통합 시연(서버 하나): 216곳 공식 장면 시험(tests/test_places216_scene.py)을 고치지 않고 통합 서버의 기본 경로(앞부분 없음)로 다시 돈다.

바꾸는 것은 고정물 두 개뿐이다: 서버를 unified 프로필로 켜고(clean), 읽어 준 글은 시나리오 이름과 상관없이 듣는다
(목록 검사는 원래 시험과 같은 tts/pregen_texts_places216.txt로 한다).
"""

import os

import pytest

import test_places216_scene as scene
from app import main, scenario
from test_places216_scene import *  # noqa: F401,F403

KEYS = scene.KEYS


@pytest.fixture(autouse=True)
def clean(monkeypatch):  # noqa: F811
    keys = (scenario.ENV, *KEYS)
    saved = {key: os.environ.get(key) for key in keys}
    for key in keys:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv(scenario.ENV, scenario.UNIFIED)
    main.state.clear()
    yield
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


@pytest.fixture(autouse=True)
def every_spoken_sentence_is_listed(clean):  # noqa: F811
    from scripts import make_places216_pregen_texts as listed

    with listed.listening() as heard:
        yield heard
    missing = [x for x in listed.dynamic_sentences(heard) if x not in set(listed.read_list())]
    assert not missing, "216곳 소리 목록에 없는 문장: %s" % missing
