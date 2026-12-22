"""미리 만들 소리 목록 tts/pregen_texts_places216.txt가 216곳 장면 시험(tests/test_places216_scene.py)에서 뽑은 결과와
줄 단위로 같은지 본다. scripts/make_places216_pregen_texts.py --check를 따로 띄운 프로세스에서 돌린다(그 스크립트가 장면
시험을 pytest로 돌리므로). 고치는 법: server/에서 python scripts/make_places216_pregen_texts.py. 소리는 만들지 않는다.
"""

import os
import subprocess
import sys
from pathlib import Path

from app import scenario
from scripts import make_places216_pregen_texts as listed
from scripts import make_spec_pregen_texts as spec_listed

SERVER = Path(__file__).resolve().parents[1]
DROP = (scenario.ENV, listed.COLLECTING_ENV, spec_listed.COLLECTING_ENV, "TRAVEL_FIXTURE", "TRAVEL_SIM_START",
        "TRAVEL_SIM_FREEZE", "TRAVEL_DEMO_VIA", "TRAVEL_DEMO_FLOW", "TTS_PREGEN_DIR", "TTS_PREGEN_TEXTS",
        "OPENAI_API_KEY", "STUB_MODE")


def test_the_216_list_is_exactly_what_the_scene_tests_speak():
    env = {k: v for k, v in os.environ.items() if k not in DROP}
    done = subprocess.run([sys.executable, "scripts/make_places216_pregen_texts.py", "--check"], cwd=SERVER, env=env,
                          capture_output=True, timeout=540)
    out = done.stdout.decode("utf-8", "replace")
    tail = "\n".join(out.splitlines()[-30:]) + done.stderr.decode("utf-8", "replace")[-2000:]
    assert done.returncode == 0 and out.strip().endswith("같음"), tail


def test_the_list_has_both_scenes_and_stays_apart_from_the_spec_list():
    lines = listed.read_list()
    assert {"지금 코스로는 밤 12시 3분에 돌아와요."} <= set(lines)
    assert not [l for l in lines if l.startswith("찜해 두셨던 ")]  # 코스에 이미 든 찜은 "넣었어요"로 말하지 않는다
    assert len(lines) == len(set(lines)) and not set(lines) & set(spec_listed.fixed())
    assert listed.TARGET.name == "pregen_texts_places216.txt" and listed.SCENARIO == "places216"
