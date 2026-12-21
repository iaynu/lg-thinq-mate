"""schemas.py → contracts/openapi.json, types.ts, events.ts. 실행: server/ 에서 `python -m scripts.export_contracts`

openapi.json은 FastAPI 앱에서, types.ts는 openapi.json의 모델에서, events.ts는 TypeAdapter(WsEvent)에서 만든다.
bridge.d.ts는 손으로 관리하므로 만들거나 덮지 않는다.
"""

import json
import re
from pathlib import Path
from typing import Any, Dict

from pydantic import TypeAdapter

from app.main import app
from schemas import CONTRACT_VERSION, WsEvent

CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"

HEADER = (
    "// 자동 생성: server/ 에서 `python -m scripts.export_contracts`. 손으로 고치지 않는다.\n"
    "// contract_version: {}\n\n"
).format(CONTRACT_VERSION)

# 아래 키만 있으면 아무 값이나 되는 스키마다.
ANNOTATIONS = {"title", "description", "default", "examples"}
SCALARS = {"string": "string", "integer": "number", "number": "number", "boolean": "boolean", "null": "null"}


def _name(name: str) -> str:
    return re.sub(r"[^0-9A-Za-z_]", "_", name)


def _key(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z_]\w*", name) else json.dumps(name)


def _literal(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _comment(schema: Dict[str, Any], indent: str) -> str:
    text = schema.get("description")
    if not text:
        return ""
    lines = [line.strip().replace("*/", "* /") for line in text.strip().splitlines()]
    return indent + "/** " + ("\n" + indent + " * ").join(lines) + " */\n"


def ts_type(schema: Any, indent: str = "") -> str:
    """JSON Schema 하나를 TS 타입으로. 모르는 모양은 조용히 넘기지 않고 실패한다."""
    if schema is True or schema == {}:
        return "unknown"
    if "$ref" in schema:
        return _name(schema["$ref"].rsplit("/", 1)[-1])
    if "const" in schema:
        return _literal(schema["const"])
    if "enum" in schema:
        return " | ".join(_literal(v) for v in schema["enum"])
    for union in ("anyOf", "oneOf"):
        if union in schema:
            parts = [ts_type(part, indent) for part in schema[union]]
            return "unknown" if "unknown" in parts else " | ".join(dict.fromkeys(parts))
    if "allOf" in schema and len(schema["allOf"]) == 1:
        return ts_type(schema["allOf"][0], indent)
    kind = schema.get("type")
    if kind == "string" and (schema.get("format") == "binary" or "contentMediaType" in schema):
        return "Blob"
    if kind in SCALARS:
        return SCALARS[kind]
    if kind == "array":
        item = ts_type(schema.get("items", {}), indent)
        return ("({})[]" if " | " in item else "{}[]").format(item)
    if kind == "object":
        if "properties" in schema:
            return _object(schema, indent)
        extra = schema.get("additionalProperties", True)
        return "Record<string, {}>".format(ts_type(extra, indent))
    if set(schema) <= ANNOTATIONS:
        return "unknown"
    raise ValueError("TS로 바꿀 수 없는 스키마: " + json.dumps(schema, ensure_ascii=False))


def _object(schema: Dict[str, Any], indent: str) -> str:
    inner = indent + "  "
    required = set(schema.get("required", []))
    fields = "".join(
        "{}{}{}{}: {};\n".format(
            _comment(prop, inner), inner, _key(name), "" if name in required else "?", ts_type(prop, inner)
        )
        for name, prop in schema["properties"].items()
    )
    return "{\n" + fields + indent + "}"


def declare(name: str, schema: Dict[str, Any]) -> str:
    comment = _comment(schema, "")
    if schema.get("type") == "object" and "properties" in schema:
        return "{}export interface {} {}\n".format(comment, _name(name), _object(schema, ""))
    return "{}export type {} = {};\n".format(comment, _name(name), ts_type(schema))


def types_ts(openapi: Dict[str, Any]) -> str:
    models = openapi["components"]["schemas"]
    return HEADER + "\n".join(declare(name, models[name]) for name in sorted(models))


def events_ts() -> str:
    schema = TypeAdapter(WsEvent).json_schema(ref_template="#/$defs/{model}")
    models = schema.pop("$defs")
    body = "\n".join(declare(name, models[name]) for name in sorted(models))
    return HEADER + body + "\n/** /v1/ws가 보내는 이벤트. type으로 구분한다. */\n" + (
        "export type WsEvent = {};\n".format(ts_type(schema))
    )


def build() -> Dict[str, str]:
    """파일 이름 → 내용."""
    # Python 3.14의 HTTP 422 문구 변경이 배포 명세에 영향을 주지 않도록 한다.
    # 앱이 캐시한 원본은 변경하지 않고 422의 기본 설명만 통일한다.
    from copy import deepcopy
    openapi = deepcopy(app.openapi())
    for path in openapi["paths"].values():
        for operation in path.values():
            if isinstance(operation, dict):
                response = operation.get("responses", {}).get("422", {})
                if response.get("description") == "Unprocessable Content":
                    response["description"] = "Unprocessable Entity"
    return {
        "openapi.json": json.dumps(openapi, ensure_ascii=False, indent=2) + "\n",
        "types.ts": types_ts(openapi),
        "events.ts": events_ts(),
    }


def main(out_dir: Path = CONTRACTS_DIR) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, content in build().items():
        with open(out_dir / name, "w", encoding="utf-8", newline="\n") as file:  # 3.9 write_text에는 newline이 없다
            file.write(content)
        print(out_dir / name)


if __name__ == "__main__":
    main()
