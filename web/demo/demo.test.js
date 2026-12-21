// 실행: node --test web/demo/demo.test.js
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const L = require("./logic.js");
const X = require("./explain.js");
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

test("[ux][voice] 화면이 먼저 알아본 말(intercept)은 서버로 턴을 보내지 않고, 못 알아본 말·버튼은 그대로 보낸다", () => {
  const seen = [];
  const { talk, turns } = setup({ intercept: (text) => { seen.push(text); return text === "C 코스로 할게요"; }, onSent: (t) => seen.push("sent:" + t) });
  talk.sendText("C 코스로 할게요");
  assert.strictEqual(turns.length, 0);
  assert.deepStrictEqual(seen, ["C 코스로 할게요", "sent:C 코스로 할게요"]);
  talk.sendText("혼자 가요");
  assert.strictEqual(turns.length, 1);
  talk.sendChoice("solo", "혼자", "q1"); // 버튼은 가로채지 않는다
  assert.strictEqual(turns.length, 2);
});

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
  assert.match(L.situationResult(result, [detected, event("proposal.open")]), /변경안이 왔어요/);
  assert.match(L.situationResult(result, [detected]), /더 나은 안을 찾지 못했어요. 지금 코스가 조건을 지키는지는 다시 확인하지 않았어요/);
  assert.match(L.situationResult(result, [detected, event("proposal.open", "other")]), /더 나은 안을 찾지 못했어요/);
  assert.match(L.situationResult(result, [event("proposal.resolved"), detected]), /^앞의 변경안은 닫혔어요/);
  assert.match(L.situationResult(result, []), /알림을 받지 못했어요/);
  assert.match(L.situationResult(Object.assign({}, result, { replayed: true }), []), /이미 접수한/);
});

const CONDITIONS = [{ key: "return_by", value: "18:00" }, { key: "parking", value: true }];
const check = (key, state, reason_code, more) => Object.assign({ key, state, reason_code }, more);

test("추천 이유: 있는 값으로만 말하고, 없는 값은 뺀다", () => {
  const full = {
    origin: "saved_exact", travel_min: 20, taste: { reasons: ["category:빵집", "tag:walking_light"] },
    checks: [check("return_by", "met", "return_ok"), check("parking", "unknown", "parking_unknown")],
  };
  assert.deepStrictEqual(X.reason(full, CONDITIONS), {
    good: "저장해 둔 곳이고 좋아하시는 빵집 특징이 있고 지금 위치에서 20분 거리이고 " +
      "이곳만 들렀다 오면 18:00 전에 돌아올 수 있어요.", bad: "",
  });
  // 귀가 판정이 없으면 귀가를 말하지 않는다. 거리·취향이 없으면 뺀다.
  const bare = { origin: "saved_exact", taste: { reasons: [] }, checks: [] };
  assert.deepStrictEqual(X.reason(bare, CONDITIONS), { good: "저장해 둔 곳이에요.", bad: "" });
  assert.doesNotMatch(X.reason(Object.assign({}, bare, { checks: [check("return_by", "unknown", "eta_unknown")] }),
    CONDITIONS).good, /돌아/);
  assert.deepStrictEqual(X.reason({ origin: "brand_new", checks: [] }, []), { good: "", bad: "" });
  assert.match(X.reason({ origin: "destination_area", area: "on_route", checks: [] }, []).good, /가는 길/);
});

test("추천 이유: 위반이 있으면 함께 말한다", () => {
  const why = X.reason({ origin: "saved_exact", checks: [check("return_by", "violated", "return_late"),
    check("parking", "violated", "no_parking")] }, CONDITIONS);
  assert.strictEqual(why.bad, "다만 이곳만 들렀다 와도 18:00보다 늦게 돌아와요. 주차할 수 없어요.");
});

const at = (hhmm) => "2026-12-19T" + hhmm + ":00+09:00";
const course = (ids, eta) => ({ stops: ids.map((place_id) => ({ place_id })), return_eta: at(eta) });
const NAMES = { a: "가상 전시관", b: "가상 강변 산책로" };

test("변경 영향: 이유, 빠짐·추가, 귀가가 늦어짐·빨라짐·같음", () => {
  const change = (eta, diff) => ({ base_version: 1, trigger: "rain", reason: "비 예보에 맞춘 변경", violations: [],
    proposed: course(["b"], eta), diff: Object.assign({ removed_place_ids: ["a"], added_place_ids: ["b"] }, diff) });
  assert.strictEqual(X.impact(change("17:45", { return_eta_before: at("17:20"), return_eta_after: at("17:45"),
    return_delta_min: 25 }), null, NAMES),
  "비 예보에 맞춰 가상 전시관 대신 가상 강변 산책로로 바꾸면 귀가가 25분 늦어져요(17:20 → 17:45).");
  // diff에 시각이 없으면 두 일정의 return_eta로 계산한다
  assert.match(X.impact(change("17:00", {}), course(["a"], "17:20"), NAMES), /20분 빨라져요\(17:20 → 17:00\)/);
  assert.match(X.impact(change("17:20", {}), course(["a"], "17:20"), NAMES), /귀가 시각은 같아요\(17:20\)/);
  assert.match(X.impact(change("17:20", {}), null, NAMES), /귀가는 17:20 예정이에요/);
  assert.match(X.impact(change("17:20", {}), null, {}), /이름 확인이 필요한 곳 대신/);
});

test("변경 영향: 첫 초안, 되돌리기, 바로 귀가", () => {
  const first = { base_version: 0, trigger: "user", violations: [], diff: null, proposed: course(["a"], "13:00") };
  assert.strictEqual(X.impact(first, null, NAMES), "가상 전시관에 들르는 코스예요. 귀가는 13:00 예정이에요.");
  const back = { base_version: 2, trigger: "revert", violations: [], diff: { removed_place_ids: ["b"], added_place_ids: [] },
    proposed: course(["a"], "13:00") };
  assert.strictEqual(X.impact(back, course(["a", "b"], "14:00"), NAMES),
    "이전 코스로 되돌려 가상 강변 산책로를 빼면 귀가가 60분 빨라져요(14:00 → 13:00).");
  const home = { base_version: 1, trigger: "delay", reason: "지연으로 바로 귀가", violations: [{}], diff: {},
    proposed: course([], "11:00") };
  assert.strictEqual(X.impact(home, course(["a"], "13:00"), NAMES),
    "지연으로 방문지 없이 바로 귀가하면 귀가가 120분 빨라져요(13:00 → 11:00). 다만 지키지 못하는 조건이 있어요.");
  assert.match(X.impact(Object.assign({}, first, { proposed: course([], "11:00") }), null, NAMES), /바로 귀가하는 안/);
});

test("직접 확인할 것: unknown만 조건별로 모으고, 충족처럼 말하지 않는다", () => {
  const items = [
    { name: "가상 전시관", check: check("parking", "unknown", "parking_unknown") },
    { name: "가상 박물관", check: check("parking", "unknown", "parking_unknown") },
    { name: "가상 전시관", check: check("return_by", "met", "return_ok") },
  ];
  assert.deepStrictEqual(X.toConfirm(items, CONDITIONS),
    ["가상 전시관, 가상 박물관: 주차 정보가 없어요. 출발 전에 확인해 주세요."]);
  assert.deepStrictEqual(X.toConfirm([], CONDITIONS), []);
  const fromCourse = X.courseItems([check("parking", "unknown", "parking_unknown", { evidence: "가상 전시관" }),
    check("return_by", "unknown", "eta_unknown", { evidence: null })], NAMES);
  assert.deepStrictEqual(fromCourse.map((i) => i.name), ["가상 전시관", null]);
});

test("조건 버튼: 켜고, 다시 누르면 끄고, 다른 동행을 누르면 바꾼다", () => {
  assert.deepStrictEqual(X.conditionToggle([], "weather", X.AVOID_RAIN),
    { set: [{ key: "weather", value: { avoid: "rain" }, scope: "trip", source: "touch" }], remove: [] });
  for (const value of ["avoid_rain", { avoid: "rain" }]) {
    assert.deepStrictEqual(X.conditionToggle([{ key: "weather", value }], "weather", X.AVOID_RAIN),
      { set: [], remove: ["weather"] });
  }
  const solo = [{ key: "companions", value: "solo" }];
  assert.deepStrictEqual(X.conditionToggle(solo, "companions", "solo"), { set: [], remove: ["companions"] });
  assert.strictEqual(X.conditionToggle(solo, "companions", "pet").set[0].value, "pet");
  assert.deepStrictEqual(X.COMPANIONS.map((c) => c[0]), ["solo", "pet"]);
});

test("동의: 목적지 글은 거부해도 보내고, 고르기 전에는 막는다", () => {
  assert.deepStrictEqual([null, "declined", "agreed"].map(L.canSendDestination), [false, true, true]);
  assert.deepStrictEqual([null, "declined", "agreed"].map(L.canSendWords), [false, false, true]);
  const refusal = L.CONSENT_TEXT.details.filter((d) => d[0] === "거부")[0][1];
  for (const text of [L.CONSENT_TEXT.declined, refusal]) assert.match(text, /목적지 입력과 버튼은 쓸 수 있/);
});

test("분위기: 하나만 고르고 다시 누르면 지운다", () => {
  assert.deepStrictEqual(X.MOODS.map((m) => m[0]), ["relaxed", "food", "view", "culture"]);
  assert.deepStrictEqual(X.conditionToggle([], "mood", "relaxed"),
    { set: [{ key: "mood", value: "relaxed", scope: "trip", source: "touch" }], remove: [] });
  const on = [{ key: "mood", value: "relaxed" }];
  assert.deepStrictEqual(X.conditionToggle(on, "mood", "relaxed"), { set: [], remove: ["mood"] });
  assert.strictEqual(X.conditionToggle(on, "mood", "food").set[0].value, "food");
  assert.strictEqual(X.valueText(on[0]), "느긋한 휴식");
  assert.strictEqual(L.conditionLabel("mood"), "분위기");
});

test("추천 이유: 접두어 없는 한글 문구는 명사구로 잇고, 접두어 꼴도 그대로 읽는다", () => {
  const candidate = (reasons) => ({ origin: "saved_exact", checks: [], taste: { reasons } });
  assert.strictEqual(X.reason(candidate(["느긋한 휴식에 어울리는 카페"]), []).good,
    "저장해 둔 곳이고 느긋한 휴식에 어울리는 카페예요.");
  assert.strictEqual(X.reason(Object.assign(candidate(["풍경이 좋은 산책길"]), { travel_min: 5 }), []).good,
    "저장해 둔 곳이고 풍경이 좋은 산책길이고 지금 위치에서 5분 거리예요.");
  assert.strictEqual(X.reason(candidate(["category:빵집", "tag:pet_ok", "brand:새것", "walking_light"]), []).good,
    "저장해 둔 곳이고 좋아하시는 빵집 특징이 있어요.");
});

test("안내 첫 문장은 대화로 보낸 글을 말하고, 목적지 글은 들지 않는다고 적는다", () => {
  assert.match(L.CONSENT_TEXT.notice, /^대화로 보낸 글과 여행 조건은/);
  assert.match(L.CONSENT_TEXT.details[0][1], /목적지 칸에 쓴 글은 들지 않음/);
});

test("상황을 넣은 뒤 코스가 그대로면 판정은 옛 것이고, 새 코스가 확정되면 안내가 없어진다", () => {
  const state = L.emptyState();
  state.trip = { id: "t1", status: "active" };
  L.applyItinerary(state, { id: "i1", version: 1, status: "confirmed", stops: [], checks: [] });
  assert.strictEqual(L.checksBeforeSituation(state), false);
  L.applyEvent(state, { type: "situation.detected", data: { trip_id: "other", itinerary_version: 1 } });
  assert.strictEqual(L.checksBeforeSituation(state), false);
  L.applyEvent(state, { type: "situation.detected", data: { trip_id: "t1", itinerary_version: 1 } });
  assert.strictEqual(L.checksBeforeSituation(state), true);
  L.applyItinerary(state, { id: "i2", version: 2, status: "confirmed", stops: [], checks: [] });
  assert.strictEqual(L.checksBeforeSituation(state), false);
});

test("변경 영향: 상황 이유는 서버 reason에서만 말하고, 모르는 모양이면 뺀다", () => {
  const say = (trigger, reason) => X.impact({ base_version: 1, trigger, reason, violations: [], diff: {},
    proposed: course(["b"], "12:00") }, course(["a"], "13:00"), NAMES);
  assert.match(say("rain", "귀가 시각에 맞춘 변경"), /^귀가 시각에 맞춰 /);
  assert.doesNotMatch(say("rain", "귀가 시각에 맞춘 변경"), /비 예보/);
  assert.match(say("rain", "비 예보·귀가 시각에 맞춘 변경"), /^비 예보·귀가 시각에 맞춰 /);
  for (const reason of ["상황 변경", "기분에 맞춘 변경", "", undefined]) {
    assert.match(say("rain", reason), /^가상 전시관 대신 /);
  }
  assert.match(say("rest", "쉬었다 가는 변경"), /^쉬어 가려고 /);
  assert.match(say("revert", "되돌리기"), /^이전 코스로 되돌려 /);
});

test("변경 영향: 분은 화면에 보이는 두 시각의 차이이고, 시각이 하나면 서버 값이다", () => {
  const proposal = (diff) => ({ base_version: 1, trigger: "user", violations: [], diff, proposed: course(["a"], "12:00") });
  const shown = proposal({ return_eta_before: "2026-12-19T13:06:10+09:00",
    return_eta_after: "2026-12-19T12:00:00+09:00", return_delta_min: -67 });
  assert.match(X.impact(shown, null, NAMES), /66분 빨라져요\(13:06 → 12:00\)/);
  const only = proposal({ return_delta_min: -67 });
  assert.match(X.impact(only, null, NAMES), /67분 빨라져요\./);
});

const onSituation = () => ({ tab: "situation", injectNote: "비 상황에 맞춘 변경안이 왔어요." });
const resolved = (status, trip_id = "t1") => ({ type: "proposal.resolved",
  data: { trip_id, proposal_id: "p1", status, itinerary_version: status === "approved" ? 2 : null } });
const onTrip = () => Object.assign(L.emptyState(), { trip: { id: "t1", status: "active" } });

test("말 승인: WS로 승인이 오면 안내를 지우고 코스 탭에서 새 확정 코스를 보인다", () => {
  const state = onTrip(), ui = onSituation();
  for (const event of [resolved("approved"), { type: "itinerary.updated",
    data: { trip_id: "t1", itinerary: { id: "i2", version: 2, status: "confirmed", stops: [], checks: [] } } }]) {
    assert.strictEqual(L.applyEvent(state, event), true);
    L.applyDecisionScreen(state, ui, event);
  }
  assert.deepStrictEqual(ui, { tab: "course", injectNote: "" });
  assert.strictEqual(state.itinerary.version, 2);
});

test("말 거절: 안내가 남지 않고 버튼 거절처럼 코스 탭으로 간다", () => {
  const ui = onSituation();
  assert.strictEqual(L.applyDecisionScreen(onTrip(), ui, resolved("rejected")), true);
  assert.deepStrictEqual(ui, { tab: "course", injectNote: "" });
});

test("승인도 거절도 아닌 이벤트는 탭과 안내를 바꾸지 않는다", () => {
  const ui = onSituation();
  for (const event of [
    { type: "proposal.open", data: { proposal: { id: "p2", trip_id: "t1" } } },
    resolved("stale"), resolved("held"), resolved("approved", "other"), resolved("rejected", "other"),
    { type: "itinerary.updated", data: { trip_id: "t1" } },
    { type: "situation.detected", data: { trip_id: "t1", itinerary_version: 1 } },
  ]) {
    assert.strictEqual(L.applyDecisionScreen(onTrip(), ui, event), false);
  }
  assert.deepStrictEqual(ui, onSituation());
});

test("말로 바꾼 모드·여행: 모드 변경과 여행 종료 응답 뒤에 서버 세션을 다시 읽는다", () => {
  const speakingEvent = (template_id) => ({ type: "turn.state", data: { state: "speaking", reply: { template_id } } });
  for (const event of [{ type: "mode.changed", data: {} }, speakingEvent("ack.end_trip")]) {
    assert.strictEqual(L.needsSessionSync(event), true);
  }
  for (const event of [speakingEvent("ack.approved"), { type: "turn.state", data: { state: "processing" } },
    resolved("approved"), undefined]) {
    assert.strictEqual(L.needsSessionSync(event), false);
  }
});

test("서버 세션과 비교: 끝난 여행은 끝내고, 없던 여행만 열고, 같은 여행은 다시 시작하지 않는다", () => {
  const session = (active_trip_id, mode = "travel") => ({ mode, active_trip_id });
  const ended = Object.assign(L.emptyState(), { trip: { id: "t1", status: "ended" } });
  assert.strictEqual(L.tripChange(onTrip(), session(null, "daily")), "ended");
  assert.strictEqual(L.tripChange(L.emptyState(), session("t1")), "started");
  assert.strictEqual(L.tripChange(ended, session("t2")), "started");
  assert.strictEqual(L.tripChange(onTrip(), session("t1")), null);
  assert.strictEqual(L.tripChange(onTrip(), session("t1", "daily")), null); // 모드만 바뀌었다
  assert.strictEqual(L.tripChange(ended, session(null, "daily")), null);
  assert.strictEqual(L.tripChange(L.emptyState(), session(null, "daily")), null);
});

test("서버 세션의 질문: 말로 시작한 여행의 목적지 질문은 보이고, 모르는 종류는 보이지 않는다", () => {
  const asked = { question_id: "prep:t1:destination", kind: "destination", choices: [{ value: "none", label: "정해진 곳 없어요" }] };
  assert.strictEqual(L.knownQuestion(asked), asked);
  for (const none of [null, undefined, { kind: "새 종류", choices: [] }]) assert.strictEqual(L.knownQuestion(none), null);
});

test("근처 제안: 제목이 있고, 추천에 없던 곳도 코스에 실린 이름으로 보인다", () => {
  const stop = (place_id, name) => ({ place_id, arrive: null, depart: null, place: name ? { name } : null });
  const state = onTrip();
  state.names = { a: "가상 전시관" };
  const near = { id: "p9", trip_id: "t1", status: "open", trigger: "nearby", base_version: 0, condition_version: 1,
    proposed: { stops: [stop("a", null), stop("b", "가상 소금빵 빵집")] } };
  assert.strictEqual(L.applyProposal(state, near), true);
  assert.deepStrictEqual(state.names, { a: "가상 전시관", b: "가상 소금빵 빵집" });
  assert.strictEqual(L.TRIGGER_LABEL.nearby, "근처 들르기 제안");
  L.applyItinerary(state, { version: 1, status: "confirmed", stops: [stop("c", "가상 강변 산책로")] });
  assert.strictEqual(state.names.c, "가상 강변 산책로");
});

test("동행: 준비 질문에 답한 값(친구·연인, 가족)도 영문 값이 아니라 이름으로 보인다", () => {
  assert.deepStrictEqual(["solo", "pet", "friends", "family"].map((value) => X.valueText({ key: "companions", value })),
    ["혼자", "반려동물", "친구·연인", "가족"]);
});

const listed = (list_version) => ({ list_version, condition_version: 1, candidates: [] });
const withList = () => {
  const state = onTrip();
  L.applyLedger(state, { trip_id: "t1", version: 1, conditions: [] });
  L.noteRequest(state, "r1");
  L.applyCandidates(state, listed(1), "r1");
  return state;
};
const situation = (trip_id = "t1") => ({ type: "situation.detected", data: { trip_id, itinerary_version: 1 } });

test("상황 뒤: 그 전에 받은 목록은 옛 것이고, 다시 받으면 정상이다", () => {
  const state = withList();
  assert.strictEqual(L.listIsCurrent(state), true);
  L.applyEvent(state, situation("other"));
  assert.strictEqual(L.listIsCurrent(state), true);
  L.applyEvent(state, situation());
  assert.strictEqual(L.listIsCurrent(state), false);
  assert.strictEqual(L.listBeforeSituation(state), true);
  L.noteRequest(state, "r2");
  L.applyCandidates(state, listed(2), "r2");
  assert.strictEqual(L.listIsCurrent(state), true);
});

test("상황 전에 보낸 추천 요청의 답은 늦게 와도, 같은 요청으로 다시 받아도 옛 것이다", () => {
  const state = withList();
  L.noteRequest(state, "rest");
  L.noteRequest(state, "voice");
  L.markSituation(state);
  L.applyCandidates(state, listed(2), "rest");
  assert.strictEqual(L.listIsCurrent(state), false);
  L.applyEvent(state, { type: "candidates.ready", request_id: "voice", data: { trip_id: "t1", ...listed(3) } });
  assert.strictEqual(L.listIsCurrent(state), false);
  L.noteRequest(state, "rest"); // 답을 못 받아 다시 보냄
  L.applyCandidates(state, listed(3), "rest");
  assert.strictEqual(L.listIsCurrent(state), false);
});

test("실패한 주입: 값을 틀린 거절 말고는 상황이 들어왔을 수 있다고 본다", () => {
  for (const code of ["VALIDATION_ERROR", "NOT_FOUND", "INVALID_STATE"]) {
    assert.strictEqual(L.situationMayHaveApplied(code), false);
  }
  for (const code of ["PROVIDER_UNAVAILABLE", "INTERNAL", "NETWORK", "TIMEOUT"]) {
    assert.strictEqual(L.situationMayHaveApplied(code), true);
  }
});
