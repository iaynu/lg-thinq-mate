"""스크립트가 시작 때 저장소 루트 `.env`의 키를 읽는 한 곳(서버와 같은 로더 app/envfile.py를 쓴다).

- 이미 있는 환경 변수가 먼저다(덮어쓰지 않는다). 넣는 이름은 envfile.KEY_NAMES 6개뿐이다.
- 값은 출력하지 않는다. 스크립트가 쓰는 키마다 "이름: 설정됨/없음" 한 줄만 낸다.
- 경로는 부를 때 envfile.REPO_ENV를 읽는다(시험이 바꿔 끼울 수 있게).
"""

from pathlib import Path
from typing import MutableMapping, Optional, Sequence, Union

from app import envfile


def load_keys(names: Sequence[str], path: Optional[Union[str, Path]] = None,
              environ: Optional[MutableMapping[str, str]] = None) -> None:
    """path(기본 저장소 루트 .env)의 키를 environ(기본 os.environ)에 넣고 names의 상태만 한 줄씩 출력한다."""
    report = envfile.load(Path(envfile.REPO_ENV if path is None else path), environ)
    if report.get("error"):
        print(".env를 읽지 못했다(%s). 환경 변수에 있는 키만 쓴다" % report["error"])
    for name in names:
        print("%s: %s" % (name, "설정됨" if envfile.is_set(name, environ) else "없음"))
