"""미리 만들 소리 목록 tts/pregen_texts_spec.txt가 명세 시나리오 시험 전체에서 뽑은 결과와 줄 단위로 같은지 본다.

scripts/make_spec_pregen_texts.py --check를 따로 띄운 프로세스에서 돌린다(그 스크립트가 FLOW_TESTS를 pytest로 돌리므로
이 시험 프로세스 안에서 부르면 pytest가 겹친다). 빠진 줄(대본 밖 코스의 안내 문장처럼 서버가 읽는데 목록에 없는 문장)과
남는 줄(흐름이 바뀌어 더는 읽지 않는 문장) 모두 실패한다. 고치는 법: server/에서 python scripts/make_spec_pregen_texts.py.
소리는 만들지 않는다(비용 없음).
"""

import os
import subprocess
import sys
from pathlib import Path

from app import scenario
from scripts import make_spec_pregen_texts as listed

SERVER = Path(__file__).resolve().parents[1]
# 셸이나 앞 시험에서 남은 시나리오·지역 파일·소리 설정이 뽑는 프로세스에 섞이지 않게 뺀다(시험 파일이 스스로 정한다)
DROP = (scenario.ENV, listed.COLLECTING_ENV, "TRAVEL_FIXTURE", "TRAVEL_SIM_START", "TRAVEL_SIM_FREEZE",
        "TRAVEL_DEMO_VIA", "TRAVEL_DEMO_FLOW", "TTS_PREGEN_DIR", "TTS_PREGEN_TEXTS", "OPENAI_API_KEY", "STUB_MODE")


def test_the_spec_list_is_exactly_what_the_spec_scenario_tests_speak():
    env = {k: v for k, v in os.environ.items() if k not in DROP}
    done = subprocess.run([sys.executable, "scripts/make_spec_pregen_texts.py", "--check"], cwd=SERVER, env=env,
                          capture_output=True, timeout=540)
    out = done.stdout.decode("utf-8", "replace")
    tail = "\n".join(out.splitlines()[-30:]) + done.stderr.decode("utf-8", "replace")[-2000:]
    assert done.returncode == 0 and out.strip().endswith("같음"), tail


def test_the_list_covers_courses_off_the_script():
    """대본 밖 코스(세 곳 + 네 번째 곳)의 버튼 코스 미리보기 문장도 목록에 있다(Fable 검토에서 빠졌던 예)."""
    lines = set(listed.read_list())
    assert {"지금 코스로는 오후 4시 24분에 돌아와요.",
            "대릉원, 첨성대, 월정교는 비가 올 때 도착하는 야외 장소예요."} <= lines
    assert set(listed.FLOW_TESTS) >= {"tests/test_spec_flow.py", "tests/test_spec_profile.py",
                                      "tests/test_demo_inject.py"}
