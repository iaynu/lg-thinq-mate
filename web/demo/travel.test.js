// 실행: node --test web/demo/travel.test.js
// 새 화면(travel.html)의 규칙(flow.js), talk.js의 1.5.2 연결(speech_url·stt_id·say), 노트북 브리지(laptop-bridge.js).
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const F = require("./flow.js");
const { createTalk } = require("./talk.js");
const B = require("./laptop-bridge.js");

const tick = () => new Promise((resolve) => setImmediate(resolve));

// --- 질문 보기 ------------------------------------------------------------

const prep = (key, choices) => ({
  question_id: "prep:t1:" + key, kind: "condition_value", condition_key: key,
  choices: choices.map(([value, label]) => ({ value, label })),
});
const COMPANIONS = prep("companions", [["solo", "혼자"], ["friends", "친구·연인과"], ["family", "가족과"], ["skip", "건너뛰기"]]);
const MOOD = prep("mood", [["relaxed", "휴식"], ["food", "맛집"], ["culture", "문화·전시"], ["view", "경치"], ["skip", "건너뛰기"]]);
const RETURN = prep("return_by", [["18:00", "오후 6시"], ["21:00", "밤 9시"], ["00:00", "자정"], ["unlimited", "내일 아무 때나"]]);

test("준비 질문: 연인과는 friends, 휴식은 relaxed, 자연은 view, 즉흥은 skip으로 보낸다", () => {
  const who = F.questionView(COMPANIONS);
  assert.strictEqual(who.questionId, "prep:t1:companions");
  assert.deepStrictEqual(who.options.map((o) => [o.label, o.value]),
    [["혼자", "solo"], ["연인과", "friends"], ["친구와", "friends"], ["가족과", "family"], ["건너뛰기", "skip"]]);
  const mood = F.questionView(MOOD);
  assert.deepStrictEqual(mood.options.map((o) => [o.id, o.value]),
    [["rest", "relaxed"], ["food", "food"], ["culture", "culture"], ["nature", "view"], ["any", "skip"]]);
  assert.deepStrictEqual(F.questionView(RETURN).options.map((o) => o.value), ["18:00", "21:00", "00:00", "unlimited"]);
});

test("준비 질문: 서버 보기에 없는 값의 버튼은 그리지 않는다(서버가 받지 않는 choice를 보내지 않는다)", () => {
  const narrow = prep("mood", [["relaxed", "휴식"], ["food", "맛집"]]);
  assert.deepStrictEqual(F.questionView(narrow).options.map((o) => o.value), ["relaxed", "food"]);
  const noSkip = prep("companions", [["solo", "혼자"]]);
  assert.deepStrictEqual(F.questionView(noSkip).options.map((o) => o.value), ["solo"]);
});

test("준비 질문이 아닌 질문은 서버 라벨 그대로, 질문이 없으면 null", () => {
  const q = { question_id: "mode_switch:t1", kind: "mode_switch", choices: [{ value: "keep", label: "유지" }] };
  assert.deepStrictEqual(F.questionView(q).options.map((o) => [o.label, o.value]), [["유지", "keep"]]);
  assert.strictEqual(F.questionView(null), null);
});

// --- 조건 한 화면(PATCH) ----------------------------------------------------

test("조건 수정: 연인과=friends, 분위기 여러 개는 목록, 하나는 문자열, 귀가 아무 때나는 제한 없음", () => {
  const many = F.planPatch([], { party: "couple", moods: ["rest", "nature"], back: "any" });
  assert.deepStrictEqual(many.set.map((s) => [s.key, s.value]),
    [["companions", "friends"], ["mood", ["relaxed", "view"]], ["return_by", null]]);
  assert.strictEqual(many.set[2].stated_unlimited, true);
  const one = F.planPatch([], { party: "", moods: ["food"], back: "21" });
  assert.deepStrictEqual(one.set.map((s) => [s.key, s.value]), [["mood", "food"], ["return_by", "21:00"]]);
  assert.deepStrictEqual(one.remove, []);
});

test("조건 수정: 즉흥만 고르면 분위기를 원장에 넣지 않고, 있던 분위기는 지운다", () => {
  const had = [{ key: "mood", value: "food" }];
  assert.deepStrictEqual(F.planPatch(had, { party: "", moods: ["any"], back: "" }), { set: [], remove: ["mood"] });
  assert.deepStrictEqual(F.planPatch([], { party: "", moods: ["any"], back: "" }), { set: [], remove: [] });
});

test("조건 수정: 귀가 시각의 여유(margin)는 그대로 둔다", () => {
  const had = [{ key: "return_by", value: "18:00", margin_min: 20 }];
  assert.strictEqual(F.planPatch(had, { party: "", moods: [], back: "21" }).set[0].margin_min, 20);
});

test("원장 → 조건 화면의 처음 값, 원장 값 → 화면 말", () => {
  const ledger = [{ key: "companions", value: "family" }, { key: "mood", value: ["relaxed", "view"] },
    { key: "return_by", value: null, stated_unlimited: true }];
  assert.deepStrictEqual(F.planFromLedger(ledger), { party: "family", moods: ["rest", "nature"], back: "any" });
  assert.strictEqual(F.conditionText({ key: "companions", value: "friends" }), "친구·연인과");
  assert.strictEqual(F.conditionText({ key: "mood", value: ["relaxed", "view"] }), "느긋한 휴식, 바다와 자연");
  assert.strictEqual(F.conditionText({ key: "return_by", value: "18:00" }), "오후 6시까지");
  assert.strictEqual(F.conditionText(ledger[2]), "내일 아무 때나");
});

// --- 담기 상한·주제·코스 ---------------------------------------------------

test("담기 상한: 4곳, 목적지가 있으면 3곳. 상한에서는 담지 않고 빼기는 된다", () => {
  assert.strictEqual(F.pickLimit([]), 4);
  assert.strictEqual(F.pickLimit([{ key: "destination", value: { place_id: "x", name: "경주" } }]), 3);
  let r = { selected: [] };
  for (const id of ["a", "b", "c"]) r = F.togglePick(r.selected, id, 3);
  assert.deepStrictEqual(r.selected, ["a", "b", "c"]);
  r = F.togglePick(r.selected, "d", 3);
  assert.deepStrictEqual(r, { selected: ["a", "b", "c"], refused: true });
  r = F.togglePick(r.selected, "b", 3);
  assert.deepStrictEqual(r, { selected: ["a", "c"], refused: false });
});

const cand = (id, rank, theme, extra) => Object.assign({ id, rank, theme, place_id: "tour-" + rank, origin: "discover", checks: [] }, extra);

test("주제: 서버 themes 순서와 후보 순서 그대로, 다시 정렬하지 않는다", () => {
  const list = { themes: ["바다", "역사"], candidates: [cand("c1", 1, "역사"), cand("c2", 2, "바다"), cand("c3", 3, "역사")] };
  const pages = F.themePages(list);
  assert.deepStrictEqual(pages.map((p) => [p.title, p.candidates.map((c) => c.rank)]), [["바다", [2]], ["역사", [1, 3]]]);
  assert.deepStrictEqual(F.tabCandidates(list, "all", 0).map((c) => c.rank), [1, 2, 3]);
  assert.deepStrictEqual(F.tabCandidates(list, "pick", 1).map((c) => c.rank), [1, 3]);
});

test("주제가 없으면(지금 서버의 5곳 목록) 한 쪽에 모두", () => {
  const list = { candidates: [cand("c1", 1), cand("c2", 2)] };
  assert.deepStrictEqual(F.themePages(list).map((p) => p.candidates.length), [2]);
  assert.deepStrictEqual(F.tabCandidates(list, "pick", 5).map((c) => c.id), ["c1", "c2"]);
});

test("다음·이전 추천은 받은 주제 안에서 돈다", () => {
  assert.strictEqual(F.turnPage(0, 4, 1), 1);
  assert.strictEqual(F.turnPage(3, 4, 1), 0);
  assert.strictEqual(F.turnPage(0, 4, -1), 3);
  assert.strictEqual(F.turnPage(2, 0, 1), 0);
});

test("영상 찜 탭: 찜한 곳이나 영상에서 온 곳만", () => {
  const list = { candidates: [cand("c1", 1, null, { origin: "saved_exact" }), cand("c2", 2),
    cand("c3", 3, null, { place: { name: "x", data_source: "video" } })] };
  assert.deepStrictEqual(F.tabCandidates(list, "saved", 0).map((c) => c.id), ["c1", "c3"]);
});

test("서버가 골라 둔 코스: 목록에 있는 ID만 그 순서로", () => {
  const list = { candidates: [cand("c1", 1), cand("c2", 2)], course_pick: ["c2", "zz", "c1"] };
  assert.deepStrictEqual(F.coursePick(list), ["c2", "c1"]);
  assert.deepStrictEqual(F.coursePick({ candidates: [], course_pick: [] }), []);
  assert.deepStrictEqual(F.coursePick(null), []);
});

// --- 사진 ----------------------------------------------------------------

test("사진: 폴더 목록·index.json에서 파일명을 읽고, DB번호 먼저 이름 다음으로 맞춘다", () => {
  const html = '<li><a href="3367497_%EB%AF%B8%EC%B6%94%EC%99%95%EB%A6%89.jpg">x</a></li><li><a href="126207_불국사.jpg">y</a></li><a href="../">up</a>';
  const files = F.photoFiles(html);
  assert.deepStrictEqual(files, ["3367497_미추왕릉.jpg", "126207_불국사.jpg"]);
  assert.deepStrictEqual(F.photoFiles('["1_a.jpg","notes.txt"]'), ["1_a.jpg"]);
  assert.strictEqual(F.photoFor("tour-3367497", "다른 이름", files), "3367497_미추왕릉.jpg");
  assert.strictEqual(F.photoFor("kakao:9", "불국사", files), "126207_불국사.jpg");
  assert.strictEqual(F.photoFor("tour-1", "없는 곳", files), null);
  assert.strictEqual(F.photoFor("tour-1", "없는 곳", []), null);
});

test("화면 동작: 후보 화면에서만 주제 넘기기·전체 보기를 알린다", () => {
  assert.deepStrictEqual(F.uiActions("places").sort(),
    ["next_recommendation", "prev_recommendation", "show_all_places", "show_recommended"]);
  assert.deepStrictEqual(F.uiActions("setup"), []);
});

test("승인 질문(pending_question.proposal_id)이 오면 코스 화면으로, 아니면 지금 화면 그대로", () => {
  const approve = { question_id: "approve:p1", kind: "approve_proposal", proposal_id: "p1", choices: [] };
  assert.strictEqual(F.viewForReply("places", approve), "review");
  assert.strictEqual(F.viewForReply("setup", approve), "review");
  assert.strictEqual(F.viewForReply("finish", approve), "finish");
  assert.strictEqual(F.viewForReply("places", COMPANIONS), "places");
  assert.strictEqual(F.viewForReply("places", null), "places");
});

// --- talk.js: 1.5.2 ---------------------------------------------------------

function talkSetup(extra) {
  const spoken = [];
  const turns = [];
  const notices = [];
  let n = 0;
  const bridge = {
    speak: (text, id, options) => spoken.push({ text, id, options }),
    cancelSpeech: () => {}, startListening: () => {}, stopListening: () => {},
  };
  const talk = createTalk(Object.assign({
    bridge, sessionId: "s1", uuid: () => "id-" + ++n,
    observed: () => ({ question_id: null }), canSend: () => true, canSendWords: () => true,
    postTurn: (body) => { turns.push(body); return Promise.resolve({}); },
    postCancel: () => Promise.resolve({}),
    onSent: () => {}, onReply: () => {}, onNotice: (t) => notices.push(t), onChange: () => {},
    speechUrl: (id) => "http://api/v1/speech/" + id,
  }, extra));
  return { talk, spoken, turns, notices };
}

test("서버 소리: speech_id가 있으면 speech_url을 넘기고, 없으면 글만 넘겨 기기 음성으로 읽는다", () => {
  const { talk, spoken, turns } = talkSetup();
  talk.sendText("혼자");
  talk.turnState({ turn_id: turns[0].id, state: "speaking", reply: { text: "어떤 여행이 끌리세요?", speech_id: "sp1" } });
  assert.deepStrictEqual(spoken[0].options, { speech_url: "http://api/v1/speech/sp1" });
  talk.announce({ text: "누구와 함께 가세요?", speech_id: null }, "ask-1");
  assert.strictEqual(spoken.length, 1); // 읽는 중이면 알림은 읽지 않는다
  talk.stopSpeech();
  talk.announce({ text: "누구와 함께 가세요?", speech_id: null }, "ask-2");
  assert.strictEqual(spoken[1].options, undefined);
  talk.dispose();
});

test("서버 STT: stt_final의 stt_id는 voice 턴에만 싣는다", async () => {
  const { talk, turns } = talkSetup();
  talk.bridgeEvent({ name: "stt_final", text: "혼자 가요", stt_id: "stt-9" });
  talk.sendText("글로 보냄");
  talk.sendChoice("solo", "혼자", "prep:t1:companions");
  assert.strictEqual(turns[0].input_mode, "voice");
  assert.strictEqual(turns[0].stt_id, "stt-9");
  assert.strictEqual("stt_id" in turns[1], false);
  assert.strictEqual("stt_id" in turns[2], false);
  assert.strictEqual(turns[2].observed.question_id, "prep:t1:companions");
  assert.strictEqual(turns[2].choice, "solo");
  talk.dispose();
});

test("서버 STT 실패: say가 있으면 그 문장, 없으면 화면 기본 문장", () => {
  const { talk, notices } = talkSetup();
  talk.bridgeEvent({ name: "error", error_code: "STT_EMPTY", say: "다시 말씀해 주세요" });
  talk.bridgeEvent({ name: "error", error_code: "STT_FAILED" });
  assert.strictEqual(notices[0], "다시 말씀해 주세요");
  assert.match(notices[1], /STT_FAILED/);
  talk.dispose();
});

// --- 노트북 브리지 ---------------------------------------------------------------

test("WAV: 16kHz 모노 16bit 머리말과 길이", () => {
  const wav = new DataView(B.encodeWav(new Float32Array([0, 1, -1, 0.5]), 16000));
  const text = (o, n) => String.fromCharCode(...Array.from({ length: n }, (_, i) => wav.getUint8(o + i)));
  assert.strictEqual(text(0, 4), "RIFF");
  assert.strictEqual(text(8, 4), "WAVE");
  assert.strictEqual(wav.getUint16(22, true), 1);
  assert.strictEqual(wav.getUint32(24, true), 16000);
  assert.strictEqual(wav.getUint16(34, true), 16);
  assert.strictEqual(wav.getUint32(40, true), 8);
  assert.strictEqual(wav.getInt16(46, true), 32767);
  assert.strictEqual(wav.getInt16(48, true), -32768);
});

test("줄이기: 48kHz → 16kHz는 세 표본 평균", () => {
  const out = B.downsample(new Float32Array([0.3, 0.3, 0.3, 0.6, 0.6, 0.6]), 48000, 16000);
  assert.strictEqual(out.length, 2);
  assert.ok(Math.abs(out[0] - 0.3) < 1e-6 && Math.abs(out[1] - 0.6) < 1e-6);
});

test("말 끝 찾기: 말한 뒤 조용하면 멈추고, 말을 안 하면 기다렸다 멈추고, 15초면 멈춘다", () => {
  const e = B.endpointer({ silenceMs: 1000, noSpeechMs: 5000, maxMs: 15000 });
  assert.strictEqual(e.feed(0.001, 0), "go");
  assert.strictEqual(e.feed(0.1, 500), "go");
  assert.strictEqual(e.feed(0.001, 900), "go");
  assert.strictEqual(e.feed(0.001, 1800), "go");
  assert.strictEqual(e.feed(0.001, 1950), "stop");
  assert.ok(e.heard());
  const quiet = B.endpointer({ noSpeechMs: 5000 });
  assert.strictEqual(quiet.feed(0, 4000), "go");
  assert.strictEqual(quiet.feed(0, 5000), "stop");
  assert.strictEqual(quiet.heard(), false);
  assert.strictEqual(B.endpointer().feed(0.5, 15000), "stop");
});

function laptop(fetchImpl) {
  const target = new EventTarget();
  const events = [];
  target.addEventListener("mate:bridge", (e) => events.push(e.detail));
  const made = B.createLaptopBridge({ target, fetch: fetchImpl, now: () => 1000 });
  return { made, events };
}
const reply = (status, body) => Promise.resolve({ ok: status === 200, status, json: () => Promise.resolve(body) });

test("서버 STT 올리기: ok면 stt_final(text, stt_id), 아니면 error(error_code, say)", async () => {
  const sent = [];
  const { made, events } = laptop((url, init) => {
    sent.push({ url, type: init.headers["Content-Type"] });
    return reply(200, sent.length === 1 ? { status: "ok", text: "혼자", stt_id: "s-1" }
      : { status: "empty", error_code: "STT_EMPTY", say: "다시 말씀해 주세요" });
  });
  await made.controls.upload("http://api/v1/sessions/x/stt", new ArrayBuffer(4), 900);
  await made.controls.upload("http://api/v1/sessions/x/stt", new ArrayBuffer(4), 900);
  await tick();
  assert.deepStrictEqual(sent[0], { url: "http://api/v1/sessions/x/stt", type: "audio/wav" });
  assert.deepStrictEqual(events.map((e) => [e.name, e.text || e.error_code, e.stt_id || e.say]),
    [["stt_final", "혼자", "s-1"], ["error", "STT_EMPTY", "다시 말씀해 주세요"]]);
  assert.strictEqual(events[0].t_speech_end, 900);
});

test("서버 STT 올리기 실패(422·네트워크)는 say 없는 STT_FAILED", async () => {
  let n = 0;
  const { made, events } = laptop(() => (++n === 1 ? reply(422, {}) : Promise.reject(new Error("down"))));
  await made.controls.upload("u", new ArrayBuffer(4), 1);
  await made.controls.upload("u", new ArrayBuffer(4), 1);
  await tick();
  assert.deepStrictEqual(events.map((e) => [e.name, e.error_code, "say" in e]), [["error", "STT_FAILED", false], ["error", "STT_FAILED", false]]);
});

test("글로 말하기: 읽는 중이면 먼저 멈추고 speech_start → stt_final 순서", async () => {
  const { made, events } = laptop(() => reply(200, {}));
  made.bridge.speak("긴 안내", "turn-1");
  made.controls.say("2번");
  await tick();
  assert.deepStrictEqual(events.map((e) => e.name), ["tts_stopped", "speech_start", "stt_final"]);
  assert.strictEqual(events[0].turn_id, "turn-1");
  made.bridge.cancelSpeech();
});
