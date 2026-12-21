"""저장소 루트 `.env`의 키를 시작 때 한 번 읽는 작은 로더와 키 상태 요약. 개발 A(주인 지시 2026-12-21: 키는 `.env` 한 곳에).

- 읽는 곳: `scripts/serve.py`(서버 시작), `demo_runtime/run.py`(주행 시연 실행기, 파일 경로로 이 모듈을 읽는다),
  `scripts/demo/start-demo.ps1`(`python -m app.envfile --has`로 키가 있는지만 묻는다).
- 키 이름(KEYS)만 넣는다. 다른 설정(LLM_ENABLED 등)은 시연 스크립트 프로필이나 `docker --env-file`이 정한다.
  `.env`에 다른 이름이 있어도 이 로더는 건드리지 않는다(시연 프로필이 비운 값을 `.env`가 되살리지 않게).
- 이미 설정된 환경 변수는 덮어쓰지 않는다(빈 문자열은 설정되지 않은 것으로 본다). 빈 값은 넣지 않는다.
- 줄 규칙: 빈 줄·`#` 주석은 건너뛴다. `export ` 접두를 뗀다. `이름=값`의 값은 앞뒤 공백을 떼고, 작은따옴표·큰따옴표로
  감싸면 따옴표를 뗀다(따옴표 안은 그대로). 따옴표 없는 값은 ` #` 뒤를 주석으로 본다. 이름이 잘못됐거나 `=`가 없거나
  따옴표가 닫히지 않은 줄은 건너뛰고 줄 번호만 알린다.
- 값은 어디에도 내지 않는다(로그·오류·반환값 모두 이름과 "설정됨/없음"뿐). 외부 패키지(python-dotenv)는 쓰지 않는다.
이 파일은 app의 다른 모듈을 가져오지 않는다(run.py가 파일 경로로 읽는다).
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Dict, List, MutableMapping, Optional, Sequence, Tuple

# (이름, 쓰는 곳, 없을 때). 값은 여기에도 쓰지 않는다
KEYS: Tuple[Tuple[str, str, str], ...] = (
    ("OPENAI_API_KEY", "서버 소리(TTS_ENGINE=openai)·음성 인식(STT_ENGINE=openai)",
     "서버 소리·음성 인식이 실패로 돌아가고 화면은 브라우저 목소리·브라우저 음성 인식을 쓴다"),
    ("ANTHROPIC_API_KEY", "LLM 말 이해(LLM_ENABLED=true일 때)", "LLM 꺼짐, 규칙만으로 말을 이해한다"),
    ("KAKAO_REST_API_KEY", "주행 시연 콘솔(demo_runtime): 카카오 로컬 검색·길찾기, 도로 녹화",
     "콘솔은 지역 파일·녹화 구간으로 동작하고 [현재 도로 조회]가 실패한다"),
    ("KAKAO_JS_KEY", "주행 시연 콘솔(demo_runtime): 카카오 지도 화면", "지도 iframe 없이 기본 지도(캔버스)로 그린다"),
    ("KMA_SERVICE_KEY", "주행 시연 콘솔(demo_runtime): 기상청 단기예보, 공공데이터 표준데이터(보조)",
     "[목적지 기상청 예보]가 '확인 불가'"),
    ("TOURAPI_SERVICE_KEY", "주행 시연 콘솔(demo_runtime): 관광공사 TourAPI, 공공데이터 표준데이터",
     "관광공사 검색·표준데이터 조회를 하지 않는다"),
)
KEY_NAMES: Tuple[str, ...] = tuple(name for name, _, _ in KEYS)
SERVER_KEYS: Tuple[str, ...] = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY")   # 서버(server/)가 읽는 키
REPO_ENV = Path(__file__).resolve().parents[2] / ".env"                  # 저장소 루트 .env

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COMMENT = re.compile(r"\s+#")


def parse(text: str) -> Tuple[Dict[str, str], List[int]]:
    """(이름 → 값, 건너뛴 줄 번호). 같은 이름이 여러 번이면 마지막 값."""
    values: Dict[str, str] = {}
    bad: List[int] = []
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep or not _NAME.match(name):
            bad.append(number)
            continue
        value = value.strip()
        if value[:1] in ("'", '"'):
            end = value.find(value[0], 1)
            rest = value[end + 1:].strip() if end > 0 else ""
            if end < 0 or (rest and not rest.startswith("#")):
                bad.append(number)
                continue
            value = value[1:end]
        else:
            value = _COMMENT.split(value, 1)[0].strip()
        values[name] = value
    return values, bad


def is_set(name: str, environ: Optional[MutableMapping[str, str]] = None) -> bool:
    environ = os.environ if environ is None else environ
    return bool(environ.get(name))


def load(path: Path = REPO_ENV, environ: Optional[MutableMapping[str, str]] = None,
         names: Sequence[str] = KEY_NAMES) -> Dict[str, object]:
    """path의 names만 environ에 넣는다(이미 있으면 그대로). 반환: found(파일이 있나), loaded(넣은 이름),
    kept(이미 있어 두고 온 이름), bad_lines(건너뛴 줄 번호). 값은 돌려주지 않는다."""
    environ = os.environ if environ is None else environ
    report: Dict[str, object] = {"found": False, "loaded": [], "kept": [], "bad_lines": []}
    path = Path(path)
    if not path.is_file():
        return report
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:  # 내용은 오류에 싣지 않는다
        report["error"] = type(exc).__name__
        return report
    values, bad = parse(text)
    report.update(found=True, bad_lines=bad)
    for name in names:
        value = values.get(name)
        if value is None:
            continue
        if is_set(name, environ):
            report["kept"].append(name)
        elif value:
            environ[name] = value
            report["loaded"].append(name)
    return report


def has(path: Path = REPO_ENV, names: Sequence[str] = KEY_NAMES) -> List[str]:
    """path에 값이 들어 있는 이름(names 중). 환경 변수는 바꾸지 않는다."""
    path = Path(path)
    if not path.is_file():
        return []
    try:
        values, _ = parse(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError):
        return []
    return [name for name in names if values.get(name)]


def status(names: Sequence[str] = SERVER_KEYS, environ: Optional[MutableMapping[str, str]] = None) -> str:
    """'키 상태: OPENAI_API_KEY 설정됨, ANTHROPIC_API_KEY 없음' (값은 싣지 않는다)."""
    return "키 상태: " + ", ".join("{} {}".format(n, "설정됨" if is_set(n, environ) else "없음") for n in names)


def report_lines(report: Dict[str, object], path: Path = REPO_ENV) -> List[str]:
    """load 결과를 사람이 읽는 줄로(이름·줄 번호만)."""
    if report.get("error"):
        return [".env를 읽지 못했어요({}). 키는 환경 변수에 있는 것만 써요".format(report["error"])]
    if not report["found"]:
        return [".env 없음({}). 키는 환경 변수에 있는 것만 써요".format(path)]
    lines = []
    if report["loaded"]:
        lines.append(".env에서 읽은 키: " + ", ".join(report["loaded"]))
    if report["kept"]:
        lines.append("이미 환경 변수에 있어 .env 값을 쓰지 않은 키: " + ", ".join(report["kept"]))
    if report["bad_lines"]:
        lines.append(".env에서 건너뛴 줄 번호(형식이 이상함): " + ", ".join(map(str, report["bad_lines"])))
    return lines


def main(argv: Sequence[str]) -> int:
    """`python -m app.envfile --has NAME ...`: .env에 값이 있는 이름만 한 줄에 하나씩(값은 내지 않는다)."""
    if len(argv) >= 1 and argv[0] == "--has":
        for name in has(REPO_ENV, list(argv[1:]) or KEY_NAMES):
            print(name)
        return 0
    print("사용법: python -m app.envfile --has [이름 ...]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
