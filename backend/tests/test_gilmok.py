from uuid import uuid4

from fastapi.testclient import TestClient

from app.gilmok_engine import classify_approval, understand_request, video_id
from app.main import create_app


def make_demo(client):
    session = client.post("/api/gilmok/sessions").json()
    path = f'/api/gilmok/sessions/{session["id"]}'
    roles = session["roles"]

    def read(role="presenter"):
        return client.get(path, headers={"Authorization": f"Bearer {roles[role]}"}).json()

    def act(role, kind, **payload):
        payload.setdefault("round_id", read()["round_id"])
        return client.post(path + "/actions", json={"kind": kind, **payload},
                           headers={"Authorization": f"Bearer {roles[role]}"})

    return session, path, roles, read, act


def to_return(act):
    assert act("presenter", "scene", scene="outbound").status_code == 200
    assert act("presenter", "scene", scene="return").status_code == 200


def test_candidate_etas_variants_and_versioned_driver_gate():
    with TestClient(create_app(), client=("127.0.0.1", 50505)) as client:
        _, _, _, read, act = make_demo(client)
        to_return(act)
        request_id = str(uuid4())
        assert act("family", "request", text="저녁에 찌개 할 거야, 두부랑 대파 좀 사 와", request_id=request_id).status_code == 200
        assert act("family", "request", text="두부랑 대파 좀 사 와", request_id=request_id).json()["duplicate"]
        state = read()
        assert next(item for item in state["items"] if item["id"] == request_id)["deadline"] is None
        rows = {row["item_id"]: row for row in state["comparison"]}
        assert (rows[request_id]["eta"], rows[request_id]["verdict"]) == ([1038, 1045], "chosen")
        assert (rows["cafe"]["eta"], rows["cafe"]["verdict"], rows["cafe"]["max_dwell_for_margin"]) == ([1040, 1047], "margin_short", 10)
        offer = {"offer_id": state["proposal"]["id"], "version": state["proposal"]["version"], "decision": "accept"}
        assert act("passenger", "decision", **offer).status_code == 403
        assert act("passenger", "select", item_id=request_id).json()["state"]["proposal"]["selected"]
        assert act("driver", "decision", **offer).status_code == 409
        assert act("presenter", "vehicle", stopped=False).status_code == 200
        assert act("driver", "decision", **offer).status_code == 409
        assert act("presenter", "vehicle", stopped=True).status_code == 200
        assert act("presenter", "traffic", delay_min=5).status_code == 200
        state = read()
        assert state["proposal"] is None
        assert [row["eta"] for row in state["comparison"]] == [[1045, 1052], [1043, 1050]]
        assert act("presenter", "traffic", delay_min=0).status_code == 200
        assert act("family", "cancel", item_id=request_id).status_code == 200
        assert act("passenger", "dwell_choice", item_id="cafe", minutes=5).status_code == 200
        assert read()["proposal"]["candidate"]["eta"] == [1040, 1040]


def test_dwell_preview_single_application_and_boundary_replies():
    with TestClient(create_app(), client=("127.0.0.1", 50505)) as client:
        _, _, _, read, act = make_demo(client)
        to_return(act)
        assert act("family", "request", text="두부와 대파", request_id=str(uuid4()), share="status_only").status_code == 200
        offer = read()["proposal"]
        assert act("driver", "decision", offer_id=offer["id"], version=offer["version"], decision="accept").status_code == 200
        initial = read("family")["notices"]
        assert len(initial) == 1 and "마트" not in initial[0]["message"]
        assert act("presenter", "scene", scene="visit").status_code == 200
        visit = read()["visit"]
        assert (visit["planned_departure"], visit["eta"]) == (1012, 1042)
        assert act("presenter", "scene", scene="extend").status_code == 200
        change = {"visit_id": visit["id"], "version": visit["version"], "op": "extend", "minutes": 10}
        preview = act("passenger", "dwell", preview=True, **change).json()["preview"]
        assert (preview["planned_departure"], preview["eta"]) == (1022, 1052)
        assert read()["visit"] == visit
        assert read("family")["notices"] == initial
        assert act("passenger", "dwell", preview=False, **change).status_code == 403
        confirmed = act("driver", "dwell", preview=False, **change)
        assert confirmed.json()["state"]["visit"]["eta"] == 1052
        assert act("driver", "dwell", preview=False, **change).status_code == 409
        messages = [notice["message"] for notice in read("family")["notices"]]
        assert len(messages) == 2 and "17:32" in messages[-1] and "2분 늦어요" in messages[-1]
        assert read()["promise"]["minute"] == 1050
        assert act("driver", "dwell", visit_id=visit["id"], version=visit["version"] + 1,
                   op="depart_in", minutes=10, preview=False).status_code == 200
        assert len(read("family")["notices"]) == 3
        assert "17:28" in read("family")["notices"][-1]["message"]


def test_guest_scope_video_dedup_and_websocket_round_reset():
    with TestClient(create_app(), client=("127.0.0.1", 50505)) as client:
        session, path, roles, read, act = make_demo(client)
        assert act("family", "video", url="https://youtu.be/DemoBakery1").status_code == 200
        assert act("family", "video", url="https://www.youtube.com/watch?v=DemoBakery1&t=9").json()["duplicate"]
        to_return(act)
        roles["guest"] = client.post(path + "/join", json={"invite": session["invite"]}).json()["token"]
        assert act("guest", "request", text="약국에서 감기약", request_id=str(uuid4())).status_code == 200
        assert act("guest", "request", text="치킨 주문해 줘", request_id=str(uuid4())).status_code == 200
        guest = read("guest")
        assert len(guest["items"]) == 2 and "visit" not in guest
        assert {item["hold_reason"] for item in guest["items"]} == {"이번 경로에서는 약국 후보를 찾지 못했어요", "주문·배달은 지원하지 않아요"}
        assert act("guest", "cancel", item_id="bakery").status_code == 404
        headers = {"Origin": "http://127.0.0.1:5173"}
        with client.websocket_connect(path + "/stream", headers=headers) as stream:
            stream.send_json({"token": roles["guest"], "round_id": guest["round_id"], "seq": guest["seq"] - 1})
            assert stream.receive_json()["type"] == "state.changed"
            assert stream.receive_json()["state"] == guest
            assert act("presenter", "reset").status_code == 200
            new = stream.receive_json()["state"]
            assert new["round_id"] != guest["round_id"] and not new["items"]
        assert act("guest", "request", round_id=guest["round_id"], text="두부", request_id=str(uuid4())).status_code == 409


def test_deadlines_require_evidence_and_approval_requires_a_single_unambiguous_response():
    assert understand_request("두부 오후 5시 30분까지 사 와")["deadline"] == {"minute": 1050, "evidence": "오후 5시 30분까지"}
    assert understand_request("저녁에 먹을 두부")["deadline"] is None
    assert understand_request("두부 5시까지")["deadline"] is None
    assert video_id("https://youtube.com.example/watch?v=DemoBakery1") is None
    assert classify_approval("응, 들러") == "accept"
    assert classify_approval("아니, 그냥 가") == "decline"
    assert classify_approval("응 아니 그냥 가") is None
