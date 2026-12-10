"""export_contracts 결과: 이벤트 9종 필드가 비지 않음, bridge.d.ts를 건드리지 않음, contracts/가 최신."""

import re

import pytest

import schemas as s
from scripts import export_contracts as export

EVENTS = [
    (c.__name__, c.model_fields["type"].annotation.__args__[0], c.model_fields["data"].annotation)
    for c in s.WsEvent.__origin__.__args__
]


def interface(source, name):
    match = re.search(r"export interface %s \{\n(.*?)\n\}\n" % name, source, re.S)
    assert match, name + " 선언이 없다"
    return match.group(1)


def fields(source, name):
    return re.findall(r"^  (\w+)\??:", interface(source, name), re.M)


@pytest.fixture(scope="module")
def built():
    return export.build()


def test_there_are_nine_events(built):
    assert len(EVENTS) == 9
    union = re.search(r"^export type WsEvent = (.*);$", built["events.ts"], re.M).group(1)
    assert union.split(" | ") == [name for name, _, _ in EVENTS]


@pytest.mark.parametrize("name,kind,data", EVENTS, ids=[e[1] for e in EVENTS])
def test_event_fields(built, name, kind, data):
    source = built["events.ts"]
    assert set(fields(source, name)) == {"session_id", "seq", "request_id", "contract_version", "type", "data"}
    assert '  type: "%s";' % kind in interface(source, name)
    assert "  data: %s;" % data.__name__ in interface(source, name)
    assert set(fields(source, data.__name__)) == set(data.model_fields)


def test_types_ts_has_every_openapi_model(built):
    import json

    for name in json.loads(built["openapi.json"])["components"]["schemas"]:
        assert re.search(r"^export (interface|type) %s\b" % export._name(name), built["types.ts"], re.M), name


def test_unknown_schema_fails_instead_of_emptying():
    with pytest.raises(ValueError):
        export.ts_type({"not": {"type": "string"}})


def test_main_leaves_hand_written_files(tmp_path):
    bridge = tmp_path / "bridge.d.ts"
    bridge.write_text("hand written", encoding="utf-8")
    export.main(tmp_path)
    assert bridge.read_text(encoding="utf-8") == "hand written"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bridge.d.ts", "events.ts", "openapi.json", "types.ts"]


@pytest.mark.parametrize("name", ["openapi.json", "types.ts", "events.ts"])
def test_committed_contracts_are_current(built, name):
    path = export.CONTRACTS_DIR / name
    assert path.read_text(encoding="utf-8") == built[name], "python -m scripts.export_contracts 를 다시 실행하세요"


def test_upload_is_multipart(built):
    import json

    body = json.loads(built["openapi.json"])["paths"]["/v1/contents"]["post"]["requestBody"]
    assert list(body["content"]) == ["multipart/form-data"]
