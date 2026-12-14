"""LLM 첫 호출 400 진단(주인 PC에서 주인 키로 한 번 돌린다). 실행: server/ 에서 `python -m scripts.llm_probe`.

요청을 단계별로 쪼개 같은 모델에 한 번씩 보내고, 단계마다 HTTP 상태·stop_reason·사용량·오류 글(최대 600자)만 표로
보인다. 요청·응답 본문, 키, 헤더는 출력하지 않는다(오류 글 안의 키 모양도 가린다).

  A 최소 요청(system 없음, user "안녕", 추가 설정 없음)
  B A + system(짧은 글)
  C B + thinking {"type": "disabled"}(끌 수 있는 모델일 때만)
  D C + output_config.effort low
  E D + output_config.format json_schema(아주 단순한 스키마)
  F E와 같되 스키마만 우리 실제 LLM 스키마(nlu.llm_schema.llm_schema)
  G F에서 thinking 뺌
  H F에서 effort 뺌
  I 우리 실제 요청 그대로(예열과 같은 system + cache_control + user JSON, max_tokens·thinking·effort도 같게)
F가 400이면 스키마 갈래 수를 절반씩 줄여(예: 24 → 12 → 6 → 3 → 1) "N갈래까지는 통과"를 찾는다.

스키마 모양 후보(계약 1.5의 24갈래 기준. 서버의 llm_schema는 바꾸지 않고 이 스크립트 안에서 사본으로 만든다):
  S1 뒤 11갈래만(통과하면 한도는 개수보다 전체 크기)
  S2 24갈래에서 조건 객체(conditions)를 문자열 하나로 바꾼 것(조건 객체가 원인인지)
  S3 ① 슬롯 모양이 같은 갈래 합치기(24 → 17, 출력 그대로)
  S4 ① + $defs(조건 객체를 $defs 하나로 두고 $ref로 가리킨다)
  S5 ② ① + 조건 계열 4개(start_travel·recommend·set_condition·set_destination)를 한 갈래로(15)
  S6 ③ 3갈래(슬롯 없음 / 조건 계열 / 나머지)
  S7 여유 시험: 통과한 후보에 모양이 다른 가짜 갈래 6개를 더한다. 가벼운 순서(①, ①+$defs, ②, ③)로 통과하는
     첫 후보에서 멈춘다(최대 4번)
  S8 S7을 통과한 모양으로 실제 발화 1개를 두 번 보낸다(첫 번째는 캐시 쓰기, 두 번째는 캐시 읽기). 지연·출력
     토큰·캐시 읽기 토큰을 본다(응답 글은 출력하지 않는다)
채택 규칙: 가짜 6갈래를 더해도 통과하는 가장 가벼운 단계. --shapes-only는 A~I와 갈래 줄이기를 건너뛰고 S1~S8만
보낸다(약 10~12번).

추가 측정(한도의 정체와 ③″의 여유. --extra-only는 이것만, 호출 6~7번):
  T1 ③ + 자유 문자열 칸 4개(자유 문자열 17). 실패하면 한도는 자유 문자열 수
  T2 ③ + 참거짓 칸 30개(칸 67, 끝 칸 62). 실패하면 한도는 칸 수
  T3 ③ + 긴 값 90개짜리 enum 칸 하나(글자 약 5,600). 실패하면 한도는 글자 수
  P1 ③″ 5갈래(슬롯 없음 / 조건 계열 / 고르기만 / answer / 글이 있는 나머지: 공용 칸 place·text·names·numbers)
  P2 ③″ + 의도 12개(슬롯 없는 4개는 type 값만, 고르기 4개와 글이 있는 4개는 새 enum 칸 하나씩)
  P3 ③″로 실제 발화 1개를 두 번(P3a는 문법 컴파일이 섞여 버리고, P3b의 지연·출력 토큰·캐시 읽기 토큰을 본다)
표에는 설명을 뺀 JSON의 수치(글자, 칸, 자유 문자열, 끝 칸 합계)를 함께 적는다.
  칸 = properties 안의 칸 수, 자유 문자열 = enum·const 없는 string, 끝 칸 = string·integer·number·boolean 노드
  (배열 items 포함)

키·모델: 환경 변수 ANTHROPIC_API_KEY, LLM_MODEL(없으면 claude-haiku-5-5). --env-file로 .env를 주면 그 파일에서
ANTHROPIC_API_KEY·LLM_MODEL만 읽는다(이미 환경에 있으면 그대로). 호출은 A~I 9번 + 갈래 줄이기 최대 5번 + 후보
S1~S8 최대 12번 + 추가 측정 최대 7번이고, 비용은 몇 센트 이하다.
--fake는 네트워크 없이 가짜 응답으로 표 모양만 보인다(테스트용).
"""

import argparse
import copy
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from nlu.llm import DEFAULT_MODEL, EFFORT, MAX_TOKENS, WARMUP_TEXT, error_detail, mask_secrets, thinking_param  # noqa: E402
from nlu.llm_prompt import build_prompt  # noqa: E402
from nlu.llm_schema import llm_schema  # noqa: E402
from schemas import UnderstandContext  # noqa: E402

SHORT_TOKENS = 64
SIMPLE_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
                 "additionalProperties": False}
SHORT_SYSTEM = "너는 짧게 답하는 도우미다."
ENV_NAMES = ("ANTHROPIC_API_KEY", "LLM_MODEL")
DETAIL_MAX = 600
PROBE_UTTERANCE = "저녁 일곱 시까지는 집에 돌아오고 싶어"  # S8에 보내는 실제 발화(조건 계열)
CONDITION_INTENTS = ("start_travel", "recommend", "set_condition", "set_destination")
ADOPT_ORDER = ("S3", "S4", "S5", "S6")  # 가벼운 순서: ①, ①+$defs, ②, ③
SHAPE_NAMES = {"S3": "①", "S4": "①+$defs", "S5": "②", "S6": "③"}
LEAF_TYPES = ("string", "integer", "number", "boolean")
CHOOSE_INTENTS = ("revert", "more_details", "set_mode", "ask_status")
TEXT_INTENTS = ("set_margin", "select_candidate", "remember", "forget", "find_similar", "request_rest", "ui_action",
                "edit_plan")
SHARED_FIELDS = {"content": "text", "reason": "text", "duration": "text", "text": "text",
                 "names": "names", "keep_attrs": "names", "ranks": "numbers", "amount": "numbers", "rank": "numbers"}
LIMIT_BY_TEST = {"T1": "자유 문자열 수", "T2": "칸 수", "T3": "글자 수"}


def read_env_file(path: Path) -> None:
    """.env에서 ANTHROPIC_API_KEY·LLM_MODEL만 환경에 넣는다(이미 있으면 두고, 값은 출력하지 않는다)."""
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if name.startswith("export "):
            name = name[len("export "):].strip()
        value = value.strip().strip('"').strip("'")
        if name in ENV_NAMES and value and not os.environ.get(name):
            os.environ[name] = value


def schema_with_branches(schema: Dict[str, Any], count: int) -> Dict[str, Any]:
    """intent anyOf 갈래를 앞에서 count개만 남긴 사본."""
    out = copy.deepcopy(schema)
    out["properties"]["intent"]["anyOf"] = out["properties"]["intent"]["anyOf"][:count]
    return out


def branch_count(schema: Dict[str, Any]) -> int:
    return len(schema["properties"]["intent"]["anyOf"])


# --- 스키마 모양 후보(스크립트 안에서만 만든다) ----------------------------------------------


def branches_of(schema: Dict[str, Any]) -> List[Dict[str, Any]]:
    return schema["properties"]["intent"]["anyOf"]


def with_branches(schema: Dict[str, Any], branches: List[Dict[str, Any]]) -> Dict[str, Any]:
    out = copy.deepcopy(schema)
    out["properties"]["intent"]["anyOf"] = copy.deepcopy(branches)
    return out


def intent_names(branch: Dict[str, Any]) -> List[str]:
    """갈래가 받는 의도 이름(const 하나 또는 합친 갈래의 enum)."""
    node = branch["properties"]["type"]
    return list(node["enum"]) if "enum" in node else [node["const"]]


def strip_descriptions(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: strip_descriptions(v) for k, v in node.items() if k != "description"}
    if isinstance(node, list):
        return [strip_descriptions(v) for v in node]
    return node


def schema_chars(schema: Dict[str, Any]) -> int:
    """설명(description)을 뺀 JSON 글자 수. 설명은 문법에 들어가지 않는다(문서)."""
    return len(json.dumps(strip_descriptions(schema), ensure_ascii=False, separators=(",", ":")))


def _nodes(node: Any, out: List[Tuple[Dict[str, Any], bool]], is_field: bool = False) -> None:
    """스키마 노드를 (노드, properties의 칸인가)로 모은다($defs도 한 번씩)."""
    if not isinstance(node, dict):
        return
    out.append((node, is_field))
    for child in (node.get("properties") or {}).values():
        _nodes(child, out, True)
    if isinstance(node.get("items"), dict):
        _nodes(node["items"], out)
    for child in node.get("anyOf") or []:
        _nodes(child, out)
    for child in (node.get("$defs") or {}).values():
        _nodes(child, out)


def shape_metrics(schema: Dict[str, Any]) -> Dict[str, int]:
    """설명 뺀 수치: 글자, 칸, 자유 문자열, 끝 칸 합계(자유 문자열 + enum 칸 + const + 숫자 + 참거짓, 배열 items 포함)."""
    nodes: List[Tuple[Dict[str, Any], bool]] = []
    _nodes(strip_descriptions(schema), nodes)
    return {
        "chars": schema_chars(schema),
        "fields": sum(1 for _, is_field in nodes if is_field),
        "free": sum(1 for n, _ in nodes if n.get("type") == "string" and "enum" not in n and "const" not in n),
        "leaves": sum(1 for n, _ in nodes if n.get("type") in LEAF_TYPES),
    }


def merge_branches(group: List[Dict[str, Any]]) -> Dict[str, Any]:
    """갈래 여러 개를 하나로: type은 의도 이름 enum, slots 칸은 합집합(모두 필수).
    같은 이름의 칸이 enum 문자열끼리 다르면 값을 합치고, 그 밖의 모양이 다르면 실패한다."""
    names: List[str] = []
    props: Dict[str, Any] = {}
    for branch in group:
        names.extend(intent_names(branch))
        for key, node in branch["properties"]["slots"]["properties"].items():
            if key not in props:
                props[key] = copy.deepcopy(node)
            elif strip_descriptions(props[key]) != strip_descriptions(node):
                old, new = props[key], node
                if old.get("type") == new.get("type") == "string" and "enum" in old and "enum" in new:
                    old["enum"] = old["enum"] + [v for v in new["enum"] if v not in old["enum"]]
                    old.pop("description", None)
                else:
                    raise ValueError("합칠 수 없는 칸: %s" % key)
    type_node: Dict[str, Any] = {"type": "string", "const": names[0]} if len(names) == 1 else \
        {"type": "string", "enum": names}
    slots = {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    return {"type": "object", "properties": {"type": type_node, "slots": slots},
            "required": ["type", "slots"], "additionalProperties": False}


def group_same_shape(branches: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """① 슬롯 모양(설명 제외)이 같은 갈래를 합친다. 순서는 각 모양이 처음 나온 자리."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for branch in branches:
        key = json.dumps(strip_descriptions(branch["properties"]["slots"]), sort_keys=True)
        groups.setdefault(key, []).append(branch)
    return [group[0] if len(group) == 1 else merge_branches(group) for group in groups.values()]


def shape_tail(schema: Dict[str, Any], count: int = 11) -> Dict[str, Any]:
    return with_branches(schema, branches_of(schema)[-count:])


def shape_condition_string(schema: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(schema)
    for branch in branches_of(out):
        props = branch["properties"]["slots"]["properties"]
        if "conditions" in props:
            props["conditions"] = {"type": "string", "description": "조건을 말한 그대로 한 줄로(진단용)"}
    return out


def shape_1(schema: Dict[str, Any]) -> Dict[str, Any]:
    return with_branches(schema, group_same_shape(branches_of(schema)))


def shape_1_defs(schema: Dict[str, Any]) -> Dict[str, Any]:
    out = shape_1(schema)
    item = None
    for branch in branches_of(out):
        props = branch["properties"]["slots"]["properties"]
        if "conditions" in props:
            item = item or props["conditions"]["items"]
            props["conditions"] = {**props["conditions"], "items": {"$ref": "#/$defs/condition"}}
    out["$defs"] = {"condition": item}
    return out


def _split_conditions(branches: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    family = [b for b in branches if any(n in CONDITION_INTENTS for n in intent_names(b))]
    return family, [b for b in branches if b not in family]


def shape_2(schema: Dict[str, Any]) -> Dict[str, Any]:
    branches = group_same_shape(branches_of(schema))
    family, rest = _split_conditions(branches)
    first = branches.index(family[0])
    merged = [b for b in branches[:first] if b in rest] + [merge_branches(family)] + \
        [b for b in branches[first:] if b in rest]
    return with_branches(schema, merged)


def shape_3(schema: Dict[str, Any]) -> Dict[str, Any]:
    branches = group_same_shape(branches_of(schema))
    family, rest = _split_conditions(branches)
    empty = [b for b in rest if not b["properties"]["slots"]["properties"]]
    others = [b for b in rest if b not in empty]
    return with_branches(schema, [merge_branches(empty), merge_branches(family), merge_branches(others)])


def fake_branches() -> List[Dict[str, Any]]:
    """모양이 서로 다르고 지금 갈래와도 다른 가짜 갈래 6개(다음 계약 변경을 흉내 낸다)."""
    shapes: List[Dict[str, Any]] = [
        {"level": {"type": "integer"}},
        {"flags": {"type": "array", "items": {"type": "boolean"}}},
        {"spot": {"type": "object", "properties": {"lat": {"type": "number"}, "lng": {"type": "number"}},
                  "required": ["lat", "lng"], "additionalProperties": False}},
        {"tags": {"type": "array", "items": {"type": "string", "enum": ["quiet", "view", "kids", "pet"]}}},
        {"note": {"type": "string"}, "urgent": {"type": "boolean"}, "count": {"type": "integer"}},
        {"window": {"type": "object", "properties": {"start": {"type": "string"}, "end": {"type": "string"},
                                                     "days": {"type": "array", "items": {"type": "integer"}}},
                    "required": ["start", "end", "days"], "additionalProperties": False}},
    ]
    return [{"type": "object",
             "properties": {"type": {"type": "string", "const": "probe_fake_%d" % (i + 1)},
                            "slots": {"type": "object", "properties": props, "required": list(props),
                                      "additionalProperties": False}},
             "required": ["type", "slots"], "additionalProperties": False}
            for i, props in enumerate(shapes)]


def with_fakes(schema: Dict[str, Any]) -> Dict[str, Any]:
    return with_branches(schema, branches_of(schema) + fake_branches())


def _add_slots(schema: Dict[str, Any], index: int, props: Dict[str, Any]) -> Dict[str, Any]:
    """갈래 index의 slots에 칸을 더한 사본(모두 필수)."""
    out = copy.deepcopy(schema)
    slots = branches_of(out)[index]["properties"]["slots"]
    slots["properties"].update(copy.deepcopy(props))
    slots["required"] = list(slots["properties"])
    return out


def shape_t1(schema: Dict[str, Any]) -> Dict[str, Any]:
    """③ + 자유 문자열 칸 4개(나머지 갈래에)."""
    return _add_slots(shape_3(schema), 2, {"t1_text%d" % i: {"type": "string"} for i in range(1, 5)})


def shape_t2(schema: Dict[str, Any]) -> Dict[str, Any]:
    """③ + 참거짓 칸 30개."""
    return _add_slots(shape_3(schema), 2, {"b%d" % i: {"type": "boolean"} for i in range(1, 31)})


def shape_t3(schema: Dict[str, Any]) -> Dict[str, Any]:
    """③ + 긴 값 90개짜리 enum 칸 하나."""
    values = ["probe_long_enum_value_%02d" % i for i in range(90)]
    return _add_slots(shape_3(schema), 2, {"long_choice": {"type": "string", "enum": values}})


def _by_name(schema: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {intent_names(b)[0]: b for b in branches_of(schema)}


def _shared_branch(branches: List[Dict[str, Any]]) -> Dict[str, Any]:
    """글이 있는 나머지 갈래: 공용 칸(place, text, names, numbers) + 각 의도의 enum 칸."""
    shared = {"place": {"type": "string"}, "text": {"type": "string"},
              "names": {"type": "array", "items": {"type": "string"}},
              "numbers": {"type": "array", "items": {"type": "integer"}}}
    props: Dict[str, Any] = dict(shared)
    names: List[str] = []
    for branch in branches:
        names.extend(intent_names(branch))
        for key, node in branch["properties"]["slots"]["properties"].items():
            if key in shared or key in SHARED_FIELDS:
                continue
            if "enum" not in node:
                raise ValueError("공용 칸으로 옮기지 않은 자유 칸: %s" % key)
            props[key] = strip_descriptions(node)
    slots = {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    return {"type": "object", "properties": {"type": {"type": "string", "enum": names}, "slots": slots},
            "required": ["type", "slots"], "additionalProperties": False}


def shape_3pp(schema: Dict[str, Any]) -> Dict[str, Any]:
    """③″ 5갈래: 슬롯 없음 / 조건 계열 / 고르기만 / answer / 글이 있는 나머지(공용 칸)."""
    by = _by_name(schema)
    empty = [b for b in branches_of(schema) if not b["properties"]["slots"]["properties"]]
    return with_branches(schema, [
        merge_branches(empty),
        merge_branches([by[n] for n in CONDITION_INTENTS]),
        merge_branches([by[n] for n in CHOOSE_INTENTS]),
        copy.deepcopy(by["answer"]),
        _shared_branch([by[n] for n in TEXT_INTENTS]),
    ])


def shape_3pp_more(schema: Dict[str, Any]) -> Dict[str, Any]:
    """③″ + 의도 12개(실제로 늘어날 방식): 슬롯 없는 4개는 type 값만, 고르기 4개와 글이 있는 4개는 새 enum 칸 하나씩."""
    out = shape_3pp(schema)
    branches = branches_of(out)
    for index, kind in ((0, "plain"), (2, "choose"), (4, "write")):
        branch = branches[index]
        branch["properties"]["type"]["enum"] += ["new_%s_%d" % (kind, i) for i in range(1, 5)]
        if kind == "plain":
            continue
        slots = branch["properties"]["slots"]
        for i in range(1, 5):
            slots["properties"]["new_%s_%d" % (kind, i)] = {
                "type": "string", "enum": ["option_a", "option_b", "option_c", "unspecified"]}
        slots["required"] = list(slots["properties"])
    return out


def extra_shapes(schema: Dict[str, Any]) -> List[Tuple[str, str, Dict[str, Any]]]:
    """(단계, 설명, 스키마) T1~T3, P1, P2."""
    return [
        ("T1", "③ + 자유 문자열 4칸", shape_t1(schema)),
        ("T2", "③ + 참거짓 30칸", shape_t2(schema)),
        ("T3", "③ + 긴 enum 90값", shape_t3(schema)),
        ("P1", "③″ 5갈래", shape_3pp(schema)),
        ("P2", "③″ + 의도 12개", shape_3pp_more(schema)),
    ]


def candidate_shapes(schema: Dict[str, Any]) -> List[Tuple[str, str, Dict[str, Any]]]:
    """(단계, 설명, 스키마) S1~S6."""
    return [
        ("S1", "뒤 11갈래만", shape_tail(schema)),
        ("S2", "조건 객체 → 문자열", shape_condition_string(schema)),
        ("S3", "① 같은 모양 합치기", shape_1(schema)),
        ("S4", "① + $defs", shape_1_defs(schema)),
        ("S5", "② ① + 조건 계열 한 갈래", shape_2(schema)),
        ("S6", "③ 3갈래", shape_3(schema)),
    ]


def schema_params(model: str, schema: Dict[str, Any]) -> Dict[str, Any]:
    """F와 같은 짧은 요청에 스키마만 바꾼 것."""
    params: Dict[str, Any] = {
        "model": model, "max_tokens": SHORT_TOKENS, "system": SHORT_SYSTEM,
        "messages": [{"role": "user", "content": "안녕"}],
        "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}},
    }
    thinking = thinking_param(model, "disabled")
    if thinking:
        params["thinking"] = thinking
    return params


def utterance_params(model: str, schema: Dict[str, Any]) -> Dict[str, Any]:
    """실제 턴과 같은 요청(system + cache_control, 문맥 JSON, max_tokens·thinking·effort)에 스키마만 후보로."""
    ctx = UnderstandContext(session_id="probe", trip_id="probe-trip", mode="travel")
    system, messages = build_prompt(PROBE_UTTERANCE, ctx)
    params: Dict[str, Any] = {"model": model, "max_tokens": MAX_TOKENS, "system": system, "messages": messages,
                              "output_config": {"effort": EFFORT, "format": {"type": "json_schema", "schema": schema}}}
    thinking = thinking_param(model, "disabled")
    if thinking:
        params["thinking"] = thinking
    return params


def build_steps(model: str) -> List[Tuple[str, str, Optional[Dict[str, Any]]]]:
    """(단계, 설명, 요청 인자). 요청 인자가 None이면 이 모델에서는 건너뛴다."""
    hello = [{"role": "user", "content": "안녕"}]
    thinking = thinking_param(model, "disabled")
    schema = llm_schema()
    simple = {"type": "json_schema", "schema": SIMPLE_SCHEMA}
    real = {"type": "json_schema", "schema": schema}
    base = {"model": model, "max_tokens": SHORT_TOKENS, "messages": hello}
    with_system = {**base, "system": SHORT_SYSTEM}
    with_thinking = {**with_system, **({"thinking": thinking} if thinking else {})}
    steps: List[Tuple[str, str, Optional[Dict[str, Any]]]] = [
        ("A", "최소 요청", base),
        ("B", "+ system", with_system),
        ("C", "+ thinking disabled", with_thinking if thinking else None),
        ("D", "+ effort low", {**with_thinking, "output_config": {"effort": EFFORT}}),
        ("E", "+ json_schema(단순)", {**with_thinking, "output_config": {"effort": EFFORT, "format": simple}}),
        ("F", "우리 스키마(%d갈래)" % branch_count(schema),
         {**with_thinking, "output_config": {"effort": EFFORT, "format": real}}),
        ("G", "F - thinking", {**with_system, "output_config": {"effort": EFFORT, "format": real}}),
        ("H", "F - effort", {**with_thinking, "output_config": {"format": real}}),
    ]
    system, messages = build_prompt(WARMUP_TEXT, UnderstandContext(session_id="warm-up", mode="daily"))
    actual: Dict[str, Any] = {"model": model, "max_tokens": MAX_TOKENS, "system": system, "messages": messages,
                              "output_config": {"effort": EFFORT, "format": real}}
    if thinking:
        actual["thinking"] = thinking
    steps.append(("I", "실제 요청 그대로(예열)", actual))
    return steps


def describe(result: Any = None, error: Optional[BaseException] = None) -> Dict[str, str]:
    """한 단계의 결과를 표 한 줄로(본문·키·헤더 없음)."""
    if error is not None:
        status = getattr(error, "status_code", None)
        detail = error_detail(error)[2:] or type(error).__name__
        return {"status": str(status) if isinstance(status, int) else type(error).__name__,
                "stop": "-", "usage": "-", "error": _cut(mask_secrets(detail))}
    usage = getattr(result, "usage", None)

    def n(name: str) -> int:
        value = getattr(usage, name, None)
        return value if isinstance(value, int) else 0
    tokens = "in %d / out %d / cache r%d w%d" % (n("input_tokens"), n("output_tokens"),
                                                n("cache_read_input_tokens"), n("cache_creation_input_tokens"))
    return {"status": "200", "stop": str(getattr(result, "stop_reason", "-")), "usage": tokens, "error": ""}


def _cut(text: str) -> str:
    return text if len(text) <= DETAIL_MAX else text[:DETAIL_MAX - 1] + "…"


def call(create: Callable[..., Any], step: str, label: str, params: Dict[str, Any]) -> Dict[str, str]:
    """한 번 보내고 표 한 줄(갈래·글자·지연 포함)을 만든다."""
    fmt = (params.get("output_config") or {}).get("format") or {}
    schema = fmt.get("schema")
    has_intent = isinstance(schema, dict) and "intent" in schema.get("properties", {})
    shape = {"branches": str(branch_count(schema)) if has_intent else "-",
             **({k: str(v) for k, v in shape_metrics(schema).items()} if schema else
                {"chars": "-", "fields": "-", "free": "-", "leaves": "-"})}
    started = time.perf_counter()
    try:
        row = describe(result=create(**params))
    except Exception as error:  # noqa: BLE001 - 진단: 모든 실패를 표에 적는다
        row = describe(error=error)
    ms = int((time.perf_counter() - started) * 1000)
    return {"step": step, "label": label, **shape, "ms": str(ms), **row}


def skipped(step: str, label: str, why: str) -> Dict[str, str]:
    return {"step": step, "label": label, "branches": "-", "chars": "-", "fields": "-", "free": "-", "leaves": "-",
            "ms": "-", "status": "건너뜀", "stop": "-", "usage": "-", "error": why}


def run_probe(create: Callable[..., Any], model: str, out: Callable[[str], None] = print,
              basics: bool = True, shapes: bool = True, extra: bool = True) -> List[Dict[str, str]]:
    """단계를 차례로 보내고 표를 출력한다. create(**params)는 응답을 돌려주거나 SDK 예외를 던진다.
    basics는 A~I와 갈래 줄이기, shapes는 후보 모양 S1~S8, extra는 추가 측정 T1~T3·P1~P3."""
    rows: List[Dict[str, str]] = []
    first_fail: Optional[str] = None
    schema = llm_schema()
    out("모델: %s / 우리 스키마: %d갈래, %d자(설명 제외 %d자)" % (
        model, branch_count(schema), len(json.dumps(schema, ensure_ascii=False)), schema_chars(schema)))
    if basics:
        for step, label, params in build_steps(model):
            row = skipped(step, label, "이 모델은 thinking 끔을 보내지 않는다") if params is None \
                else call(create, step, label, params)
            rows.append(row)
            if first_fail is None and row["status"] not in ("200", "건너뜀"):
                first_fail = step
        f_row = next(r for r in rows if r["step"] == "F")
        if f_row["status"] == "400":
            rows.extend(bisect(create, model, schema))
    adopted: Optional[str] = None
    if shapes:
        shape_rows, adopted = probe_shapes(create, model, schema)
        rows.extend(shape_rows)
    if extra:
        rows.extend(probe_extra(create, model, schema))
    out("")
    out("| 단계 | 내용 | 갈래 | 글자 | 칸 | 자유 문자열 | 끝 칸 | HTTP | stop_reason | 토큰 | 지연(ms) | 오류(최대 %d자) |"
        % DETAIL_MAX)
    out("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        out("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r["step"], r["label"], r["branches"], r["chars"], r["fields"], r["free"], r["leaves"], r["status"],
            r["stop"], r["usage"], r["ms"], r["error"].replace("|", "/")))
    out("")
    if basics:
        if first_fail is None:
            out("요약: 모든 단계 통과(400이 다시 나지 않음)")
        else:
            failed = next(r for r in rows if r["step"] == first_fail)
            out("요약: 여기서 처음 실패 → %s(%s), HTTP %s" % (first_fail, failed["label"], failed["status"]))
        passed = [r for r in rows if r["step"].startswith("F/") and r["status"] == "200"]
        if any(r["step"].startswith("F/") for r in rows):
            best = max((int(r["step"][2:]) for r in passed), default=0)
            out("갈래 줄이기: %s" % ("%d갈래까지는 통과" % best if best else "1갈래도 실패(갈래 수가 원인이 아님)"))
    if shapes:
        out("후보 통과: %s" % (", ".join("%s(%s)" % (r["step"], r["status"]) for r in rows
                                       if r["step"] in ("S1", "S2", "S3", "S4", "S5", "S6"))))
        out("채택 규칙: 가짜 6갈래를 더해도 통과하는 가장 가벼운 단계(①, ①+$defs, ②, ③ 순) → %s" % (
            "%s %s" % (adopted, SHAPE_NAMES[adopted]) if adopted else "없음(두 단계 호출이나 구조화 출력 끄기를 검토)"))
    if extra:
        status = {r["step"]: r["status"] for r in rows}
        out("추정 한도: %s (T1 %s, T2 %s, T3 %s)" % (
            estimate_limit(status), status.get("T1"), status.get("T2"), status.get("T3")))
        out("③″: %s / ③″ + 의도 12개: %s" % (_passed(status.get("P1")), _passed(status.get("P2"))))
    return rows


def _passed(status: Optional[str]) -> str:
    return {"200": "통과", "400": "실패"}.get(status or "", "판정 불가(%s)" % status)


def estimate_limit(status: Dict[str, str]) -> str:
    """T1~T3 중 실패한 것으로 한도를 추정한다. 400이 아닌 실패가 섞이면 판정하지 않는다."""
    tests = ("T1", "T2", "T3")
    if any(status.get(t) not in ("200", "400") for t in tests):
        return "판정 불가(400이 아닌 실패)"
    failed = [t for t in tests if status[t] == "400"]
    if not failed:
        return "혼합(T1~T3 모두 통과: 한 수치가 아니다)"
    if len(failed) == 1:
        return LIMIT_BY_TEST[failed[0]]
    return "혼합(%s 실패)" % "·".join("%s %s" % (t, LIMIT_BY_TEST[t]) for t in failed)


def probe_extra(create: Callable[..., Any], model: str, schema: Dict[str, Any]) -> List[Dict[str, str]]:
    """T1~T3, P1, P2, 그리고 P1이 통과하면 ③″ 실제 발화 두 번(P3a 버림, P3b 측정)."""
    rows: List[Dict[str, str]] = []
    built: Dict[str, Dict[str, Any]] = {}
    for step, label, shape in extra_shapes(schema):
        built[step] = shape
        rows.append(call(create, step, label, schema_params(model, shape)))
    if rows[3]["status"] != "200":
        rows.append(skipped("P3", "③″ 실제 발화", "③″가 통과하지 못했다"))
        return rows
    params = utterance_params(model, built["P1"])
    rows.append(call(create, "P3a", "③″ 실제 발화(버림: 컴파일 포함)", params))
    rows.append(call(create, "P3b", "③″ 실제 발화(측정)", params))
    return rows


def probe_shapes(create: Callable[..., Any], model: str,
                 schema: Dict[str, Any]) -> Tuple[List[Dict[str, str]], Optional[str]]:
    """S1~S8. (표 줄, 채택한 단계 또는 None)."""
    rows: List[Dict[str, str]] = []
    built = {}
    for step, label, shape in candidate_shapes(schema):
        built[step] = shape
        rows.append(call(create, step, label, schema_params(model, shape)))
    ok = {r["step"] for r in rows if r["status"] == "200"}
    adopted: Optional[str] = None
    for step in ADOPT_ORDER:
        if step not in ok:
            continue
        row = call(create, "S7/" + step, "%s + 가짜 6갈래" % SHAPE_NAMES[step],
                   schema_params(model, with_fakes(built[step])))
        rows.append(row)
        if row["status"] == "200":
            adopted = step
            break
    if not any(r["step"].startswith("S7/") for r in rows):
        rows.append(skipped("S7", "여유 시험", "통과한 후보(①·①+$defs·②·③)가 없다"))
    if adopted is None:
        rows.append(skipped("S8", "실제 발화", "채택할 모양이 없다"))
        return rows, None
    params = utterance_params(model, built[adopted])
    label = "%s 실제 발화" % SHAPE_NAMES[adopted]
    rows.append(call(create, "S8a", label + "(캐시 쓰기)", params))
    rows.append(call(create, "S8b", label + "(캐시 읽기)", params))
    return rows, adopted


def bisect(create: Callable[..., Any], model: str, schema: Dict[str, Any]) -> List[Dict[str, str]]:
    """F가 400일 때: 갈래 수를 절반씩 줄여 통과하는 데까지(최대 5번)."""
    rows: List[Dict[str, str]] = []
    count = branch_count(schema)
    while count > 1 and len(rows) < 5:
        count = max(1, count // 2)
        row = call(create, "F/%d" % count, "우리 스키마 앞 %d갈래" % count,
                   schema_params(model, schema_with_branches(schema, count)))
        rows.append(row)
        if row["status"] == "200":
            break
    return rows


# --- 가짜(테스트용) -------------------------------------------------------------------------


class FakeBadRequest(Exception):
    def __init__(self, message: str) -> None:
        super().__init__("Error code: 400 - " + message)
        self.status_code = 400
        self.type = "invalid_request_error"
        self.error_code = None
        self.api_message = message


FAKE_MAX_CHARS = 7000  # --fake: 설명 뺀 글자가 이보다 크면 400(실제 한도는 API만 안다)


def fake_create(max_branches: Optional[int] = None, max_chars: Optional[int] = None) -> Callable[..., Any]:
    """우리 스키마(intent가 있는 스키마)의 갈래가 max_branches보다 많거나 설명 뺀 글자가 max_chars보다 크면 400을
    내는 가짜. 오류 글에 키 모양을 넣어 가리기를 확인한다."""
    from types import SimpleNamespace

    def create(**params: Any) -> Any:
        fmt = (params.get("output_config") or {}).get("format")
        schema = fmt["schema"] if fmt else {}
        if "intent" in schema.get("properties", {}) and (
                (max_branches is not None and branch_count(schema) > max_branches)
                or (max_chars is not None and schema_chars(schema) > max_chars)):
            raise FakeBadRequest("output_config.format.schema: The compiled grammar is too large (fake). "
                                 "key sk-ant-api03-FAKEFAKE " + "x" * 900)
        usage = SimpleNamespace(input_tokens=12, output_tokens=5, cache_read_input_tokens=0,
                                cache_creation_input_tokens=0)
        return SimpleNamespace(stop_reason="end_turn", usage=usage, content=[])
    return create


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="LLM 400 진단(단계별 요청)")
    parser.add_argument("--env-file", type=Path, help=".env 경로(ANTHROPIC_API_KEY·LLM_MODEL만 읽는다)")
    parser.add_argument("--fake", action="store_true", help="네트워크 없이 가짜 응답으로 표 모양만 보인다")
    only = parser.add_mutually_exclusive_group()
    only.add_argument("--shapes-only", action="store_true", help="A~I·갈래 줄이기를 건너뛰고 후보 모양 S1~S8만")
    only.add_argument("--extra-only", action="store_true", help="추가 측정 T1~T3·P1~P3만")
    args = parser.parse_args(argv)
    steps = {"basics": not (args.shapes_only or args.extra_only), "shapes": not args.extra_only,
             "extra": not args.shapes_only}
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # 콘솔 인코딩에 없는 글자는 ?로
    if args.fake:
        rows = run_probe(fake_create(max_chars=FAKE_MAX_CHARS), os.environ.get("LLM_MODEL") or DEFAULT_MODEL,
                         **steps)
        return 0 if all(r["status"] in ("200", "건너뜀") for r in rows) else 1
    if args.env_file:
        read_env_file(args.env_file)
    if not (os.environ.get("ANTHROPIC_API_KEY") or "").strip():
        print("ANTHROPIC_API_KEY가 없다(.env 경로를 --env-file로 주거나 환경 변수로 넣는다)")
        return 2
    import anthropic  # 주인 PC의 run-server venv에 있다

    print("anthropic SDK %s" % anthropic.__version__)
    client = anthropic.Anthropic().with_options(max_retries=0, timeout=60.0)  # 키는 SDK가 환경에서 읽는다
    model = (os.environ.get("LLM_MODEL") or "").strip() or DEFAULT_MODEL
    rows = run_probe(lambda **params: client.messages.create(**params), model, **steps)
    return 0 if all(r["status"] in ("200", "건너뜀") for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
