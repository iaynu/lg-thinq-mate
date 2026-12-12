"""fixtures/api/stub_data.json의 고정 데이터를 스키마 모델로 읽는다."""

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Type, TypeVar

from pydantic import BaseModel



def _find_fixtures_dir() -> Path:
    """TRAVEL_MATE_FIXTURES, wheel에 넣은 app/fixtures_data, 저장소의 fixtures/ 순으로 찾는다."""
    here = Path(__file__).resolve()
    env = os.environ.get("TRAVEL_MATE_FIXTURES")
    candidates = ([Path(env)] if env else []) + [here.parent / "fixtures_data", here.parents[2] / "fixtures"]
    for path in candidates:
        if (path / "api" / "stub_data.json").is_file():
            return path
    raise RuntimeError(
        "fixtures 폴더를 찾지 못했습니다(api/stub_data.json 필요). 찾은 위치: "
        + ", ".join(str(p) for p in candidates)
        + ". TRAVEL_MATE_FIXTURES에 폴더를 지정하세요."
    )


FIXTURES_DIR = _find_fixtures_dir()
Model = TypeVar("Model", bound=BaseModel)


@lru_cache(maxsize=None)
def _data() -> Dict[str, Any]:
    return json.loads((FIXTURES_DIR / "api" / "stub_data.json").read_text(encoding="utf-8"))


def load(name: str, model: Type[Model], **overrides: Any) -> Model:
    """고정 데이터에 요청에서 온 값(ID, 버전 등)을 덮어써서 모델로 만든다. 매번 새 객체를 돌려준다."""
    return model.model_validate({**_data()[name], **overrides})
