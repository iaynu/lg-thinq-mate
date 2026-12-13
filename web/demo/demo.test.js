// 실행: node --test web/demo/demo.test.js
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const L = require("./logic.js");
const { createTalk } = require("./talk.js");
const { createFakeBridge } = require("../../contracts/fake-bridge.js");

const tick = () => new Promise((resolve) => setImmediate(resolve));

function setup(extra) {
  const target = new EventTarget();
  const fake = createFakeBridge({ target, msPerChar: 1000 });
  const turns = [];
  const cancels = [];
  const notices = [];
  let n = 0;
  const talk = createTalk(Object.assign({
    bridge: fake.bridge,
    sessionId: "s1",
    uuid: () => "id-" + ++n,
    observed: () => ({ proposal_id: "p1", list_version: 2 }),
    canSend: () => true,
    canSendWords: () => true,
    postTurn: (body) => { turns.push(body); return Promise.resolve({}); },
    postCancel: (id, body) => { cancels.push({ id, body }); return Promise.resolve({}); },
    onSent: () => {},
    onReply: () => {},
    onNotice: (text) => notices.push(text),
    onChange: () => {},
  }, extra));
  const events = [];
  target.addEventListener("mate:bridge", (e) => { events.push(e.detail.name); talk.bridgeEvent(e.detail); });
  fake.bridge.startListening();
  return { talk, fake, turns, cancels, notices, events };
}

const speaking = (turnId, text) => ({ turn_id: turnId, state: "speaking", reply: { text, speak: true } });

test("끼어들기: 읽는 중 말하면 취소를 보내고 새 턴은 barge_in=true", async () => {
  const { talk, fake, turns, cancels } = setup();
  talk.sendText("추천");
  const first = turns[0];
  talk.turnState(speaking(first.id, "긴 안내 문장입니다"));
  assert.strictEqual(talk.state.playing, true);
  fake.controls.say("아니");
  await tick();
  assert.deepStrictEqual(cancels.map((c) => [c.id, c.body.reason]), [[first.id, "barge_in"]]);
  assert.strictEqual(turns[1].barge_in, true);
  assert.strictEqual(turns[1].input_mode, "voice");
  assert.strictEqual(turns[1].supersedes, null); // 앞 턴은 이미 speaking을 받았다
  assert.strictEqual(turns[1].observed.proposal_id, "p1");
  talk.dispose();
  fake.bridge.cancelSpeech();
});

test("speaking을 못 받은 턴은 supersedes에 넣고, 늦은 결과는 버린다", async () => {
  const { talk, fake, turns, cancels } = setup();
  talk.sendText("하나");
  fake.controls.say("둘");
  await tick();
  assert.deepStrictEqual(cancels.map((c) => c.body.reason), ["new_request"]);
  assert.strictEqual(turns[1].supersedes, turns[0].id);
  assert.strictEqual(turns[1].barge_in, false);
  assert.strictEqual(talk.turnState(speaking(turns[0].id, "늦은 답")), false);
  assert.strictEqual(talk.state.playing, false);
  talk.dispose();
});

test("글 입력은 읽는 소리만 멈추고 서버 턴은 취소하지 않는다", () => {
  const { talk, turns, cancels } = setup();
  talk.sendText("추천");
  talk.turnState(speaking(turns[0].id, "이 코스로 확정할까요?"));
  talk.sendText("응");
  assert.strictEqual(cancels.length, 0);
  assert.strictEqual(turns[1].barge_in, false);
  talk.dispose();
});

test("서버가 거절한 턴은 supersedes에 남기지 않고, 연결 실패는 남긴다", async () => {
  for (const [code, expected] of [["VALIDATION_ERROR", null], ["NETWORK", "id-1"]]) {
    const { talk, notices } = setup({ postTurn: () => Promise.reject({ code }) });
    talk.sendText("추천");
    await tick();
    assert.strictEqual(talk.state.pendingTurnId, expected, code);
    assert.strictEqual(talk.state.currentTurnId, null);
    assert.strictEqual(notices.length, 1);
    talk.dispose();
  }
});

function activeState() {
  const state = L.emptyState();
  state.trip = { id: "t1", status: "active" };
  state.ledger = { trip_id: "t1", version: 3, conditions: [] };
  return state;
}

const proposal = (id, over) => Object.assign(
  { id, trip_id: "t1", status: "open", condition_version: 3, base_version: 0 }, over);

test("낮은 버전·다른 여행·모르는 이벤트는 버린다", () => {
  const state = activeState();
  const ledger = (version, trip_id = "t1") => ({ type: "condition.updated", data: { ledger: { trip_id, version, conditions: [] } } });
  assert.strictEqual(L.applyEvent(state, ledger(2)), false);
  assert.strictEqual(L.applyEvent(state, ledger(9, "t2")), false);
  assert.strictEqual(L.applyEvent(state, { type: "brand.new", data: {} }), false);
  assert.strictEqual(state.ledger.version, 3);
  state.itineraryVersion = 2;
  assert.strictEqual(L.applyItinerary(state, { status: "confirmed", version: 1, stops: [] }), false);
});

test("조건이 바뀌면 열린 변경안을 닫고, 늦게 온 같은 안은 다시 열지 않는다", () => {
  const state = activeState();
  assert.strictEqual(L.applyProposal(state, proposal("p1")), true);
  L.applyLedger(state, { trip_id: "t1", version: 4, conditions: [] });
  assert.deepStrictEqual(state.proposals, []);
  assert.strictEqual(L.applyProposal(state, proposal("p1", { condition_version: 4 })), false);
});

test("조건이 바뀐 뒤의 후보 목록으로는 코스를 짜지 않는다", () => {
  const state = activeState();
  L.applyCandidates(state, { list_version: 1, condition_version: 3, candidates: [] });
  assert.strictEqual(L.listIsCurrent(state), true);
  L.applyLedger(state, { trip_id: "t1", version: 4, conditions: [] });
  assert.strictEqual(L.listIsCurrent(state), false);
});

test("없는 값은 지어내지 않는다", () => {
  assert.strictEqual(L.minutesText(null), "확인 불가");
  assert.strictEqual(L.minutesText(undefined), "확인 불가");
  assert.strictEqual(L.minutesText(0), "0분");
  assert.strictEqual(L.clockText(null), "확인 불가");
  assert.strictEqual(L.clockText("2026-12-12T02:00:00Z"), "11:00");
});

test("동의: 고르기 전·거부에는 쓴 글도 말도 보내지 않고, 다시 바꾸면 따른다", async () => {
  let consent = null;
  const sent = [];
  const { talk, fake, turns } = setup({
    canSendWords: () => L.canSendWords(consent),
    onSent: (text) => sent.push(text),
  });
  const attempt = async (label) => {
    const before = turns.length;
    talk.sendText("글 " + label);
    fake.controls.say("말 " + label);
    await tick();
    return turns.slice(before).map((t) => t.text);
  };
  for (const [value, expected] of [
    [null, []],
    ["declined", []],
    ["agreed", ["글 agreed", "말 agreed"]],
    ["declined", []],
    [null, []],
    ["agreed", ["글 agreed", "말 agreed"]],
  ]) {
    consent = value;
    assert.deepStrictEqual(await attempt(value), expected, String(value));
  }
  assert.strictEqual(sent.length, 4); // 막은 글은 대화 칸에도 남기지 않는다
  talk.dispose();
});

test("동의: 거부해도 보기 버튼(글 없는 터치 턴)은 보낸다", () => {
  const { talk, turns } = setup({ canSendWords: () => false });
  talk.sendChoice("yes", "네", "q1");
  assert.deepStrictEqual(turns.map((t) => [t.input_mode, t.text, t.choice]), [["touch", null, "yes"]]);
  talk.dispose();
});

test("새 참가자: 이전 조건·대화·세션은 넘기지 않고 끝낼 여행 ID만 넘긴다", () => {
  const state = activeState();
  state.ledger.conditions = [{ key: "return_by", value: "18:00" }];
  const record = { sessionId: "s-old", state, log: [{ who: "me", text: "앞사람 말" }], requestIds: { k: "v" }, question: {} };
  assert.strictEqual(L.hasRecord(record), true);
  const fresh = L.freshRecord(record);
  assert.deepStrictEqual(fresh, { unended: ["t1"] });
  assert.strictEqual(L.hasRecord({ state: L.emptyState(), log: [] }), false);
  state.trip.status = "ended";
  assert.deepStrictEqual(L.freshRecord(record), { unended: [] });
});

test("새 참가자: 종료에 실패한 여행은 남기고, 서버에 없는 여행은 끝난 것으로 본다", async () => {
  const outcomes = { ok: Promise.resolve({}), down: { code: "NETWORK" }, gone: { code: "NOT_FOUND" }, bad: { code: "INTERNAL" } };
  const left = await L.endTrips(Object.keys(outcomes),
    (id) => (id === "ok" ? outcomes.ok : Promise.reject(outcomes[id])));
  assert.deepStrictEqual(left, ["down", "bad"]);
  assert.strictEqual(L.hasRecord({ state: L.emptyState(), log: [], unended: left }), true); // 다시 누를 수 있다
});

test("상황: 계약의 params를 만들고, 버튼에는 보내는 값을 적는다", () => {
  const course = { stops: [{ arrive: "2026-12-19T10:55:00+09:00" }], return_eta: "2026-12-19T13:20:00+09:00" };
  assert.deepStrictEqual(L.situationDefaults(course), { start: "10:00", end: "14:00", minutes: "30" });
  assert.deepStrictEqual(L.situationDefaults(null, "18:00"), { start: "10:00", end: "16:00", minutes: "30" });
  const values = L.situationDefaults(course, "18:00"); // 13:20 귀가 → 18:00까지 280분 + 30분
  assert.deepStrictEqual(L.situationParams("rain", values), { start: "10:00", end: "14:00", prob: 90 });
  assert.deepStrictEqual(L.situationParams("delay", values), { minutes: 310 });
  assert.deepStrictEqual(L.situationParams("rest", values), {});
  for (const minutes of ["", "0", "-5", "1.5", "1441", "abc"]) {
    assert.strictEqual(L.situationParams("delay", { minutes }), null, minutes);
  }
  assert.strictEqual(L.situationParams("rain", { start: "14:00", end: "10:00" }), null);
  assert.strictEqual(L.situationParams("rain", { start: "", end: "10:00" }), null);
  assert.strictEqual(L.situationButton("delay", { minutes: 30 }), "지연 30분");
  assert.strictEqual(L.situationButton("rain", L.situationParams("rain", values)), "비 10:00~14:00 · 90%");
});

test("상황: 이 요청의 이벤트로만 결과를 말한다", () => {
  const result = { request_id: "r1", kind: "delay", replayed: false };
  const event = (type, request_id = "r1") => ({ type, request_id });
  const detected = event("situation.detected");
  assert.match(L.situationResult(result, [detected, event("proposal.open")], false), /변경안이 왔어요/);
  assert.match(L.situationResult(result, [detected], false), /바꿀 안이 없어요/);
  assert.match(L.situationResult(result, [detected, event("proposal.open", "other")], true), /이미 열린 변경안/);
  assert.match(L.situationResult(result, [], false), /알림을 받지 못했어요/);
  assert.match(L.situationResult(Object.assign({}, result, { replayed: true }), [], false), /이미 접수한/);
});
