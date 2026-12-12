"""모든 모듈의 stub과 STUB_MODE 전환.

다른 코드는 모듈을 직접 import하지 않고 load("m2")처럼 가져온다. stub은 진짜 구현이 생겨도 지우지 않는다.

STUB_MODE 환경변수(호출할 때마다 읽는다)
  없음(비움)       : 기본. 진짜 구현이 있는 모듈(DEFAULT_REAL, 지금은 m2=server/nlu)만 진짜, 나머지는 stub
  1 / true         : 전부 stub
  0 / false        : 전부 진짜 구현
  m4,m5            : 적은 모듈만 stub, 나머지는 진짜 구현
"""

import importlib
import os
from types import ModuleType
from typing import Set

# 진짜 구현의 import 경로. M2(nlu)와 M7(providers)는 dev-a-rules의 이름이고,
# M3·M4·M5의 이름은 임시다(TBD: 개발 B·C가 확정).
REAL_MODULES = {
    "m2": "nlu",
    "m3": "video",
    "m4": "recommend",
    "m5": "planner",
    "m7": "providers",
}


# 기본 설정(STUB_MODE 비움)에서 진짜로 돌리는 모듈. 진짜 구현이 생기면 여기에 더한다.
DEFAULT_REAL = {"m2"}


def stubbed() -> Set[str]:
    """지금 stub으로 돌리는 모듈 이름."""
    value = os.environ.get("STUB_MODE", "").strip().lower()
    if value == "":
        return set(REAL_MODULES) - DEFAULT_REAL
    if value in ("1", "true"):
        return set(REAL_MODULES)
    if value in ("0", "false"):
        return set()
    names = {name.strip() for name in value.split(",") if name.strip()}
    unknown = names - set(REAL_MODULES)
    if unknown:
        raise ValueError("STUB_MODE 값을 알 수 없습니다: " + ", ".join(sorted(unknown)))
    return names


def load(name: str) -> ModuleType:
    """모듈 하나를 가져온다. 진짜 구현이 없으면 stub으로 대신하지 않고 ImportError를 낸다."""
    if name not in REAL_MODULES:
        raise KeyError(name)
    return importlib.import_module("stubs." + name if name in stubbed() else REAL_MODULES[name])
