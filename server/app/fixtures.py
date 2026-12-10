"""fixtures/api/stub_data.json의 고정 데이터를 스키마 모델로 읽는다."""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Type, TypeVar

from pydantic import BaseModel

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"
Model = TypeVar("Model", bound=BaseModel)


@lru_cache(maxsize=None)
def _data() -> Dict[str, Any]:
    return json.loads((FIXTURES_DIR / "api" / "stub_data.json").read_text(encoding="utf-8"))


def load(name: str, model: Type[Model], **overrides: Any) -> Model:
    """고정 데이터에 요청에서 온 값(ID, 버전 등)을 덮어써서 모델로 만든다. 매번 새 객체를 돌려준다."""
    return model.model_validate({**_data()[name], **overrides})
