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

test("준비 질문이 열려 있어도 직접 누른 홈·조건 화면은 그 질문 때문에 질문 화면으로 되돌리지 않는다", () => {
  // 버그: 질문이 열린 동안 [홈]·[되돌아가기]가 go("home") 직후 render의 질문 따라가기로 질문 화면으로 튕겼다.
  const left = COMPANIONS.question_id;
  assert.strictEqual(F.viewForQuestion("home", COMPANIONS, left), "home");
  assert.strictEqual(F.viewForQuestion("plan", COMPANIONS, left), "plan");
  // 두고 온 질문이 없으면(말로 시작해 첫 질문이 왔을 때 등) 지금처럼 질문 화면으로 따라간다(대본 01).
  assert.strictEqual(F.viewForQuestion("home", COMPANIONS, null), "plan");
  assert.strictEqual(F.viewForQuestion("plan", MOOD, null), "plan");
  // 홈에 있는 동안 다른 새 질문이 오면 다시 따라간다.
  assert.strictEqual(F.viewForQuestion("home", MOOD, left), "plan");
  assert.strictEqual(F.viewForQuestion("setup", COMPANIONS, left), "setup");
  // 화면 표에 없는 보기(오전·오후 되묻기 등)는 [조건 고르기]에 칸이 없어 질문 화면이 맡는다.
  const unknown = { question_id: "prep:t1:return_by:2", kind: "condition_value", condition_key: "return_by", choices: [{ value: "12:00", label: "정오" }, { value: "00:00", label: "자정" }] };
  assert.strictEqual(F.viewForQuestion("home", unknown, null), "setup");
});

test("질문 따라가기: 준비 질문이 아니거나 홈·조건·질문 화면이 아니면 화면을 바꾸지 않는다", () => {
  assert.strictEqual(F.viewForQuestion("home", null, null), "home");
  const approve = { question_id: "q-approve", kind: "approve_proposal", proposal_id: "p1" };
  assert.strictEqual(F.viewForQuestion("home", approve, null), "home");
  const other = { question_id: "q-x", kind: "condition_value", condition_key: "budget" };
  assert.strictEqual(F.viewForQuestion("plan", other, null), "plan");
  for (const view of ["places", "review", "course", "finish"]) assert.strictEqual(F.viewForQuestion(view, COMPANIONS, null), view);
});

test("60초 지운 질문: 직행 확인·회고는 60초가 지나도 화면에 남기고(서버도 받는다) 승인·mode_switch·준비 질문은 지운다", () => {
  const at = 1000000;
  const late = at + F.QUESTION_TTL_MS + 1000; // 받은 지 61초 뒤
  const direct = { question_id: "direct:t1", kind: "other", choices: [{ value: "direct", label: "직행 경로 확정" }, { value: "cancel", label: "취소" }] };
  const rating = { question_id: "rating:t1", kind: "rating", choices: [{ value: "skip", label: "나중에 할게요" }] };
  assert.strictEqual(F.questionExpired(direct, at, late), false);
  assert.strictEqual(F.questionExpired(rating, at, late), false);
  assert.strictEqual(F.questionExpired(rating, at, at + 3 * 3600 * 1000), false); // 시간을 늘린 것이 아니라 보지 않는다
  const expired = [
    { question_id: "q-approve", kind: "approve_proposal", proposal_id: "p1" },
    { question_id: "advisory:p1", kind: "approve_proposal", proposal_id: "p1" },
    { question_id: "mode_switch:t1", kind: "mode_switch", target_id: "t1" },
    { question_id: "end_confirm:t1", kind: "mode_switch", target_id: "t1" },
    COMPANIONS,
    { question_id: "direct:t1", kind: "approve_proposal" }, // 접두사만 같고 종류가 다르면 남기지 않는다
  ];
  for (const q of expired) {
    assert.strictEqual(F.questionExpired(q, at, late), true, q.question_id);
    assert.strictEqual(F.questionExpired(q, at, at + F.QUESTION_TTL_MS - 1), false, q.question_id); // 60초 안은 그대로
  }
  assert.strictEqual(F.questionExpired(null, at, late), false);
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

test("준비 질문이라도 서버 보기가 하나라도 화면 표에 없으면 서버 라벨 그대로(오전·오후 되묻기)", () => {
  const noonMidnight = prep("return_by", [["12:00", "정오"], ["00:00", "자정"]]);
  assert.deepStrictEqual(F.questionView(noonMidnight).options.map((o) => [o.label, o.value]), [["정오", "12:00"], ["자정", "00:00"]]);
  assert.strictEqual(F.questionView(noonMidnight).ask, null);
  const amPm = prep("return_by", [["07:00", "오전 7시"], ["19:00", "오후 7시"]]);
  assert.deepStrictEqual(F.questionView(amPm).options.map((o) => [o.label, o.value]), [["오전 7시", "07:00"], ["오후 7시", "19:00"]]);
  assert.strictEqual(F.questionView(amPm).questionId, "prep:t1:return_by");
  // 모두 표에 있으면 새 UI 버튼(라벨은 화면 말)
  assert.deepStrictEqual(F.questionView(prep("return_by", [["21:00", "밤 9시"], ["skip", "건너뛰기"]])).options.map((o) => o.label),
    ["밤 9시까지", "건너뛰기"]);
  // 보기가 없으면 버튼 없음(서버 라벨 길)
  assert.deepStrictEqual(F.questionView(prep("mood", [])).options, []);
});

test("준비 화면: 질문은 받은 지 60초까지만, 그 뒤·사라진 질문은 '질문이 지나갔어요', 세 답이 모이면 추천 준비", () => {
  const base = { question: COMPANIONS, questionAt: 1000, now: 1000, expired: false, turnPending: false, prepDone: false, replyAt: 0 };
  assert.strictEqual(F.setupState(base), "ask");
  assert.strictEqual(F.setupState(Object.assign({}, base, { now: 60999 })), "ask");
  assert.strictEqual(F.setupState(Object.assign({}, base, { now: 61000 })), "expired");
  assert.strictEqual(F.setupState(Object.assign({}, base, { question: null, expired: true })), "expired");
  assert.strictEqual(F.setupState(Object.assign({}, base, { question: null, turnPending: true })), "checking");
  // 답을 보낸 직후·마지막 답 뒤 추천을 기다리는 동안은 지나갔다고 하지 않는다
  assert.strictEqual(F.setupState(Object.assign({}, base, { question: null, replyAt: 900, now: 1000 })), "preparing");
  assert.strictEqual(F.setupState(Object.assign({}, base, { question: null, prepDone: true, replyAt: 0, now: 99999 })), "preparing");
  // 세 답이 모이지 않았는데 질문 없이 2초가 지나면(서버가 질문을 버렸다) 다시 받기
  assert.strictEqual(F.setupState(Object.assign({}, base, { question: null, replyAt: 900, now: 2900 })), "expired");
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

test("[ux] 귀가: 서버가 저장한 \"21:00\"은 '밤 9시까지' 버튼을 켜고, 요약에 귀가 시각이 들어간다", () => {
  assert.deepStrictEqual(F.planFromLedger([{ key: "return_by", value: "21:00", scope: "trip" }]), { party: "", moods: [], back: "21" });
  assert.strictEqual(F.planSummary({ party: "", moods: [], back: "21" }), "밤 9시까지");
  assert.strictEqual(F.planSummary({ party: "solo", moods: ["rest"], back: "21" }), "혼자, 느긋한 휴식, 밤 9시까지");
  assert.strictEqual(F.planSummary({ party: "", moods: [], back: "any" }), "내일 아무 때나");
  assert.strictEqual(F.planSummary({ party: "", moods: [], back: "" }), "동행과 분위기를 골라 주세요.");
});

test("[ux] 귀가: 손으로 고른 칸이 있어도 말로 새로 정한 칸만 장부 값으로 바뀐다", () => {
  const prev = { party: "", moods: [], back: "" };       // 이전 장부
  const next = { party: "", moods: [], back: "21" };     // 말로 "밤 9시까지"
  const local = { party: "solo", moods: ["rest"], back: "" }; // 화면에서 손으로 고른 것
  assert.deepStrictEqual(F.mergePlan(local, prev, next), { party: "solo", moods: ["rest"], back: "21" });
  // 장부가 안 바뀐 칸은 손으로 고른 값을 그대로 둔다
  assert.deepStrictEqual(F.mergePlan({ party: "solo", moods: [], back: "18" }, prev, prev), { party: "solo", moods: [], back: "18" });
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

test("시연 16곳 둘러보기(rain·rest·day·sea 4·4·4·3, 찜 2곳): 쪽·탭·번호가 서버 그대로", () => {
  const T = { rain: "비가 오는 오늘, 실내 나들이는 어때요?", rest: "쉼이 필요한 오늘, 대숲 산책은 어때요?",
    day: "당일치기 여행으로 경주는 어때요?", sea: "바다가 보고 싶은 오늘, 동해안은 어때요?" };
  const plan = [["rain", 4], ["rest", 4], ["day", 4], ["sea", 3]];
  const candidates = [];
  plan.forEach(([key, n]) => { for (let i = 0; i < n; i += 1) candidates.push(cand("c" + (candidates.length + 1), candidates.length + 1, T[key])); });
  candidates[0].origin = "saved_exact";   // 여미온(rain 맨 앞)
  candidates[8].origin = "saved_exact";   // 첨성대(day 맨 앞)
  const list = { themes: plan.map(([key]) => T[key]), candidates, shortage: true };
  const pages = F.themePages(list);
  assert.strictEqual(pages.length, 4);
  assert.deepStrictEqual(pages.map((p) => p.candidates.map((c) => c.rank)),
    [[1, 2, 3, 4], [5, 6, 7, 8], [9, 10, 11, 12], [13, 14, 15]]);
  // 주제 쪽에는 다른 주제의 찜(1·9)도 이 주제의 찜 다음, 나머지 앞에 보인다(번호는 서버 값)
  assert.deepStrictEqual(F.tabCandidates(list, "pick", 3).map((c) => c.rank), [1, 9, 13, 14, 15]);
  assert.deepStrictEqual(F.tabCandidates(list, "pick", 2).map((c) => c.rank), [9, 1, 10, 11, 12]);
  assert.deepStrictEqual(F.tabCandidates(list, "pick", 4).map((c) => c.rank), [1, 9, 2, 3, 4]); // 넘기면 처음으로
  assert.deepStrictEqual(F.tabCandidates(list, "saved", 0).map((c) => c.rank), [1, 9]);
  assert.deepStrictEqual(F.tabCandidates(list, "all", 0).map((c) => c.rank), Array.from({ length: 15 }, (_, i) => i + 1));
  // 주제가 없거나 themes에 없는 주제의 후보: 전체 탭에만 나오고 주제 쪽은 그대로(쪽 수·번호 바뀌지 않음)
  const odd = Object.assign({}, list, { candidates: candidates.concat(cand("c16", 16, null), cand("c17", 17, "모르는 주제")) });
  assert.deepStrictEqual(F.themePages(odd).map((p) => p.candidates.length), [4, 4, 4, 3]);
  assert.strictEqual(F.tabCandidates(odd, "all", 0).length, 17);
  // 후보가 하나도 없는 주제가 themes에 남아 있어도 빈 쪽으로 돌 뿐 깨지지 않는다
  const empty = { themes: [T.rain, T.sea], candidates: [cand("c1", 1, T.rain)] };
  assert.deepStrictEqual(F.tabCandidates(empty, "pick", 1), []);
});

test("대본 03·05: 문화와 산책은 culture 한 값, 경주 쪽(day)에 rain에 든 찜 여미온도 보인다", () => {
  // 03: 보기 버튼과 조건 수정 모두 culture 한 값(목록이 아니다)
  const mood = F.questionView(MOOD).options.filter((o) => o.label === "문화와 산책");
  assert.deepStrictEqual(mood.map((o) => o.value), ["culture"]);
  assert.deepStrictEqual(F.planPatch([], { moods: ["culture"] }).set, [{ key: "mood", value: "culture", scope: "trip", source: "touch" }]);
  // 04 목록(culture, 찜 월정교·여미온·대왕암공원): day → rain → rest → sea, 찜은 서버가 묶음 맨 앞에 둔다
  const T = { day: "당일치기 여행으로 경주는 어때요?", rain: "비가 오는 오늘, 실내 나들이는 어때요?",
    rest: "쉼이 필요한 오늘, 대숲 산책은 어때요?", sea: "바다가 보고 싶은 오늘, 동해안은 어때요?" };
  const rows = [["월정교", "day", true], ["불국사", "day"], ["동궁과 월지", "day"], ["첨성대", "day"],
    ["여미온 황리단길점", "rain", true], ["국립경주박물관", "rain"], ["울산박물관", "rain"], ["울산시립미술관", "rain"],
    ["통도사", "rest"], ["태화강 국가정원", "rest"], ["보문호", "rest"], ["양산 황산공원", "rest"],
    ["대왕암공원", "sea", true], ["간절곶", "sea"], ["양남 주상절리", "sea"]];
  const candidates = rows.map(([name, theme, saved], i) => cand("c" + (i + 1), i + 1, T[theme],
    { place: { name }, origin: saved ? "saved_exact" : "rule" }));
  const list = { themes: [T.day, T.rain, T.rest, T.sea], candidates };
  const names = (page) => F.tabCandidates(list, "pick", page).map((c) => c.place.name);
  assert.deepStrictEqual(names(0), ["월정교", "여미온 황리단길점", "대왕암공원", "불국사", "동궁과 월지", "첨성대"]);
  assert.deepStrictEqual(F.tabCandidates(list, "pick", 0).map((c) => c.rank), [1, 5, 13, 2, 3, 4]);
  assert.deepStrictEqual(names(1), ["여미온 황리단길점", "월정교", "대왕암공원", "국립경주박물관", "울산박물관", "울산시립미술관"]);
  // 묶음(쪽 수·제목·서버 묶음)은 그대로, 전체·찜 탭도 그대로
  assert.deepStrictEqual(F.themePages(list).map((p) => p.candidates.length), [4, 4, 4, 3]);
  assert.strictEqual(F.tabCandidates(list, "all", 0).length, 15);
  assert.deepStrictEqual(F.tabCandidates(list, "saved", 0).map((c) => c.rank), [1, 5, 13]);
  // 주제가 없는 목록·찜이 없는 목록은 예전 그대로
  const plain = { themes: [T.day], candidates: [cand("a", 1, T.day), cand("b", 2, T.day)] };
  assert.deepStrictEqual(F.tabCandidates(plain, "pick", 0).map((c) => c.id), ["a", "b"]);
});

test("코스 초안 방문지 줄: 번호·사진·글·[x 빼기] 네 칸, 끌기 손잡이는 없다", () => {
  assert.strictEqual(F.CAN_REMOVE_STOP, true);
  assert.deepStrictEqual(F.stopCells(false), ["node", "photo", "text"]);
  assert.deepStrictEqual(F.stopCells(true), ["node", "photo", "text", "remove"]);
  // 화면 칸 수와 CSS 열 수가 같아야 줄이 깨지지 않는다(.gm-stop 4열, .gm-stop--plain 3열)
  const css = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.css"), "utf8");
  const cols = (selector) => {
    const m = css.match(new RegExp(selector.replace(/[.-]/g, "\\$&") + "\\{[^}]*grid-template-columns:([^;}]+)"));
    assert.ok(m, selector);
    return m[1].trim().split(/\s+(?![^(]*\))/).length;
  };
  assert.strictEqual(cols("#lg-mate-gyeongju .gm-stop"), F.stopCells(true).length);
  assert.strictEqual(cols("#lg-mate-gyeongju .gm-stop--plain"), F.stopCells(false).length);
  // 화면: 빼기를 못 하면 remove_stop을 보내는 함수를 넘기지 않고, 경유지 추가·승인·다시 고르기는 그대로 있다
  const view = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.match(view, /stopRows\(it, F\.CAN_REMOVE_STOP && F\.canEditStops\(p\) \? function/);
  assert.deepStrictEqual(["user", "delay", "rain", "hours", "nearby", "rest"].map((t) => F.canEditStops({ trigger: t })), [true, true, true, true, true, false]);
  assert.match(view, /"gm-stop" \+ \(onRemove \? "" : " gm-stop--plain"\)/);
  for (const kept of ["revise(p, \"add_stop\", null)", "decide(p, \"approve\")", "decide(p, \"reject\")"]) assert.ok(view.includes(kept), kept);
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
  assert.strictEqual(F.photoFor("tour-1", "없는 곳", undefined), null);
});

test("사진: place_id.jpg(tour-<contentid>.jpg)를 먼저, 없으면 예전 이름, 그것도 없으면 기본 그림", () => {
  const files = F.photoFiles('<a href="tour-126166.jpg">a</a><a href="126166_%EB%B6%88%EA%B5%AD%EC%82%AC.jpg">b</a>'
    + '<a href="3367497_미추왕릉.jpg">c</a><a href="tour-126207.jpg">d</a><a href="credits.json">e</a>');
  assert.deepStrictEqual(files, ["tour-126166.jpg", "126166_불국사.jpg", "3367497_미추왕릉.jpg", "tour-126207.jpg"]);
  assert.strictEqual(F.photoFor("tour-126166", "불국사", files), "tour-126166.jpg");
  assert.strictEqual(F.photoFor("tour-3367497", "미추왕릉", files), "3367497_미추왕릉.jpg");
  assert.strictEqual(F.photoFor("kakao:9", "미추왕릉", files), "3367497_미추왕릉.jpg");
  // 이름 맞추기는 place_id 이름 파일을 보지 않는다(이름 "tour"가 tour-126207.jpg에 붙지 않는다).
  assert.strictEqual(F.photoFor("kakao:1", "tour", ["tour-126207.jpg"]), null);
  assert.strictEqual(F.photoFor("tour-999", "없는 곳", files), null);
  // 서버 16곳 이름 그대로의 사진 폴더(사진 16장 + README·credits)
  const sixteen = F.photoFiles(JSON.stringify(["README.md", "credits.json", "tour-126134.jpg", "tour-126166.jpg"]));
  assert.deepStrictEqual(sixteen, ["tour-126134.jpg", "tour-126166.jpg"]);
  assert.strictEqual(F.photoFor("tour-126134", "아무 이름", sixteen), "tour-126134.jpg");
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

// --- 지도(map.js) -----------------------------------------------------------

const MAP = require("./map.js");
const DEMO16 = ["tour-129778", "tour-130649", "tour-2904241", "tour-126134", "tour-128202", "tour-126186", "tour-127515",
  "tour-2603509", "tour-1492402", "tour-128526", "tour-2614515", "tour-126166", "tour-3043602", "tour-128022",
  "tour-126207", "tour-3032505"];

test("지도: 16곳 좌표가 모두 있고, 간절곶만 지도 자료 범위(위도 35.42) 밖이다", () => {
  const outside = DEMO16.filter((id) => {
    const xy = MAP.placeXY(id, null);
    assert.ok(xy, id + " 좌표 없음");
    return !MAP.inBounds(xy);
  });
  assert.deepStrictEqual(outside, ["tour-128022"]);
  assert.ok(MAP.inBounds(MAP.START.xy));
  assert.deepStrictEqual(MAP.START.xy, [129.35327, 35.53867]); // 울산 태화강역
});

test("지도: 서버가 place.location을 주면 표보다 먼저 쓰고, 둘 다 없으면 null", () => {
  assert.deepStrictEqual(MAP.placeXY("tour-129778", { location: { lat: 35.1, lng: 129.1 } }), [129.1, 35.1]);
  assert.strictEqual(MAP.placeXY("tour-없음", { name: "x" }), null);
});

test("지도: 투영은 점들을 칸 안에 넣고, 동쪽은 오른쪽·북쪽은 위로, invert는 되돌린다", () => {
  const pts = [MAP.START.xy].concat(DEMO16.map((id) => MAP.placeXY(id)));
  const box = [70, 80, 530, 620];
  const p = MAP.fit(pts, box);
  pts.forEach((xy) => {
    const [x, y] = p(xy);
    assert.ok(x >= box[0] - 1e-6 && x <= box[2] + 1e-6 && y >= box[1] - 1e-6 && y <= box[3] + 1e-6, JSON.stringify(xy));
  });
  const gyeongju = p(MAP.placeXY("tour-126207")), ulsan = p(MAP.START.xy), daewangam = p(MAP.placeXY("tour-127515"));
  assert.ok(gyeongju[1] < ulsan[1], "경주가 울산보다 위");
  assert.ok(daewangam[0] > ulsan[0], "대왕암이 태화강역보다 오른쪽");
  const back = p.invert(p([129.2, 35.8]));
  assert.ok(Math.abs(back[0] - 129.2) < 1e-9 && Math.abs(back[1] - 35.8) < 1e-9);
});

test("지도: 점이 한 곳이거나 몰려 있어도 최소 폭까지만 확대한다", () => {
  const one = MAP.fit([[129.21, 35.83]], [0, 0, 600, 600], 0.06);
  const left = one([129.18, 35.83]), right = one([129.24, 35.83]);
  assert.ok(Math.abs(right[0] - left[0] - 600) < 1, "0.06도가 칸 폭");
});

test("지도: 가까운 번호는 벌리고, 고정한 점(출발지)은 움직이지 않는다", () => {
  const out = MAP.spread([[100, 100], [101, 100], [102, 101]], 30, [0]);
  assert.deepStrictEqual(out[0], [100, 100]);
  for (let i = 0; i < out.length; i++) for (let j = i + 1; j < out.length; j++) {
    assert.ok(Math.hypot(out[i][0] - out[j][0], out[i][1] - out[j][1]) >= 29.9);
  }
});

test("지도 모델: 후보 화면은 출발지 + 보이는 후보(번호=rank), 담은 곳은 탭 밖이어도 이름과 함께", () => {
  const c = (id, place_id, rank, name) => ({ id, place_id, rank, place: { name } });
  const all = [c("c1", "tour-129778", 1, "국립경주박물관"), c("c2", "tour-126134", 2, "보문호"), c("c3", "tour-없음", 3, "모름")];
  const m = MAP.model({ view: "places", candidates: [all[0], all[2]], all, picked: ["c2"] });
  assert.deepStrictEqual(m.pins.map((p) => [p.kind, p.number || null, p.name]),
    [["start", null, "울산 태화강역"], ["cand", 1, ""], ["picked", 2, "보문호"]]);
  assert.strictEqual(m.missing, 1);
  assert.strictEqual(m.route, null);
  assert.strictEqual(m.region.length, 3);
});

test("지도 모델: 코스 화면은 출발 → 정류지 순서 → 귀가로 선을 잇고, 초안(review)은 draft", () => {
  const stops = [{ place_id: "tour-126207", place: { name: "첨성대" } }, { place_id: "tour-126134" }];
  const m = MAP.model({ view: "review", stops, names: { "tour-126134": "보문호" } });
  assert.strictEqual(m.draft, true);
  assert.deepStrictEqual(m.route, [MAP.START.xy, MAP.placeXY("tour-126207"), MAP.placeXY("tour-126134"), MAP.START.xy]);
  assert.deepStrictEqual(m.pins.slice(1).map((p) => [p.number, p.name]), [[1, "첨성대"], [2, "보문호"]]);
  assert.strictEqual(MAP.model({ view: "course", stops }).draft, false);
  assert.strictEqual(MAP.model({ view: "course", stops: [{ place_id: "tour-없음" }] }).route, null);
});

// --- 블루투스 스피커 깨우기(laptop-bridge.js) ----------------------------------

function fakeAudioWorld() {
  const log = [];
  let clock = 0;
  const timers = [];
  const ctx = {
    state: "suspended", sampleRate: 1000, destination: {},
    resume() { log.push("resume"); this.state = "running"; return Promise.resolve(); },
    suspend() { log.push("suspend"); this.state = "suspended"; return Promise.resolve(); },
    createBuffer(ch, frames) { const data = new Float32Array(frames); return { frames, getChannelData: () => data }; },
    createBufferSource() {
      const src = { connect() {}, start() { log.push("feed:" + (src.loop ? "loop" : "once") + ":" + src.buffer.frames + ":" + (src.buffer.getChannelData(0).some((v) => v !== 0) ? "noise" : "zero")); } };
      return src;
    },
  };
  const env = {
    makeContext: () => { log.push("context"); return ctx; }, now: () => clock,
    setTimer: (fn, ms) => { timers.push({ fn, at: clock + ms, live: true }); return timers.length - 1; },
    clearTimer: (id) => { if (timers[id]) timers[id].live = false; },
  };
  const advance = (ms) => {
    clock += ms;
    for (const t of timers) if (t.live && t.at <= clock) { t.live = false; t.fn(); }
  };
  return { ctx, env, log, advance };
}

test("블루투스 lead(기본): 쉬던 장치는 깨우고 0.3초 무음 뒤 읽고, 깨어 있으면 바로, 5초 조용하면 쉬게 한다", () => {
  const w = fakeAudioWorld();
  const waker = B.createWaker(Object.assign({ mode: "lead" }, w.env));
  let went = 0;
  waker.before(() => went++);
  assert.strictEqual(went, 0);
  assert.deepStrictEqual(w.log, ["context", "resume", "feed:once:400:zero"]);
  w.advance(299);
  assert.strictEqual(went, 0);
  w.advance(1);
  assert.strictEqual(went, 1);
  waker.after();
  w.advance(1000);
  waker.before(() => went++); // 이미 깨어 있다: 기다리지 않는다
  assert.strictEqual(went, 2);
  waker.after();
  w.advance(5000);
  assert.strictEqual(w.ctx.state, "suspended");
  waker.before(() => went++); // 쉬었으면 다시 0.3초
  assert.strictEqual(went, 2);
  w.advance(300);
  assert.strictEqual(went, 3);
});

test("블루투스 lead: 깨우는 동안 취소하면 읽지 않는다, 소리 길이 없거나 off면 바로 읽는다", () => {
  const w = fakeAudioWorld();
  const waker = B.createWaker(Object.assign({ mode: "lead" }, w.env));
  let went = 0;
  const cancel = waker.before(() => went++);
  cancel();
  w.advance(1000);
  assert.strictEqual(went, 0);
  B.createWaker({ mode: "lead" }).before(() => went++); // AudioContext 없음
  B.createWaker(Object.assign({ mode: "off" }, w.env)).before(() => went++);
  B.createWaker(Object.assign({ mode: "lead", leadMs: 0 }, w.env)).before(() => went++);
  assert.strictEqual(went, 3);
});

test("블루투스 keep: 처음 누를 때 아주 작은 잡음을 반복해 흘리고 쉬게 하지 않는다", () => {
  const w = fakeAudioWorld();
  const waker = B.createWaker(Object.assign({ mode: "keep" }, w.env));
  waker.prime();
  assert.deepStrictEqual(w.log, ["context", "resume", "feed:loop:1000:noise"]);
  w.advance(500);
  let went = 0;
  waker.before(() => went++);
  assert.strictEqual(went, 1);
  waker.after();
  w.advance(60000);
  assert.ok(!w.log.includes("suspend"));
  assert.strictEqual(w.log.filter((x) => x.startsWith("feed")).length, 1);
});

test("읽기: speech_url이 없으면(쉼 중 speech_id null) 소리를 받지 않고 기기 음성, 받기 실패(404)도 기기 음성", async () => {
  const opened = [];
  const said = [];
  function FakeAudio(url) {
    opened.push(url);
    this.pause = () => {};
    this.play = () => { setImmediate(() => this.onerror && this.onerror()); return Promise.resolve(); }; // 404 = 미디어 오류
  }
  function Utterance(text) { this.text = text; }
  const synth = { cancel() {}, speak(line) { said.push(line.text); setImmediate(() => line.onend && line.onend()); } };
  const target = new EventTarget();
  const events = [];
  target.addEventListener("mate:bridge", (e) => events.push(e.detail));
  const made = B.createLaptopBridge({ target, now: () => 1, Audio: FakeAudio, speechSynthesis: synth, SpeechSynthesisUtterance: Utterance });
  made.bridge.speak("쉬는 중이에요", "t1");
  await tick();
  await tick();
  assert.deepStrictEqual(opened, []);
  assert.deepStrictEqual(said, ["쉬는 중이에요"]);
  made.bridge.speak("소리가 없어요", "t2", { speech_url: "http://api/v1/speech/gone" });
  for (let i = 0; i < 4; i += 1) await tick();
  assert.deepStrictEqual(opened, ["http://api/v1/speech/gone"]);
  assert.deepStrictEqual(said, ["쉬는 중이에요", "소리가 없어요"]);
  assert.deepStrictEqual(events.map((e) => [e.name, e.turn_id]), [["tts_done", "t1"], ["tts_done", "t2"]]);
});

test("읽기: 깨우는 동안 cancelSpeech면 서버 소리를 열지 않고 tts_stopped, 끝나면 tts_done", async () => {
  const w = fakeAudioWorld();
  const waker = B.createWaker(Object.assign({ mode: "lead" }, w.env));
  const opened = [];
  function FakeAudio(url) {
    opened.push(url);
    this.pause = () => opened.push("pause");
    this.play = () => { setImmediate(() => this.onended && this.onended()); return Promise.resolve(); };
  }
  const target = new EventTarget();
  const events = [];
  target.addEventListener("mate:bridge", (e) => events.push(e.detail));
  const made = B.createLaptopBridge({ target, now: () => 1, waker, Audio: FakeAudio });
  made.bridge.speak("안녕", "t1", { speech_url: "http://api/v1/speech/a" });
  made.bridge.cancelSpeech();
  w.advance(1000);
  assert.deepStrictEqual(opened, []);
  made.bridge.speak("또", "t2", { speech_url: "http://api/v1/speech/b" });
  assert.deepStrictEqual(opened, ["http://api/v1/speech/b"]); // 앞 speak가 1초 전에 깨웠다: 기다리지 않는다
  await tick();
  await tick();
  assert.deepStrictEqual(events.map((e) => [e.name, e.turn_id]), [["tts_stopped", "t1"], ["tts_done", "t2"]]);
});

// --- 서버 소리 제한 시간(laptop-bridge.js) ---------------------------------------
// 소리가 시작하지 않거나 중간에 멈추면 tts_done이 오지 않아 화면이 "말하는 중"에 머물고 자동 듣기가 켜지지 않는다.

function speechWorld() {
  let clock = 0;
  const timers = [];
  const audios = [];
  const said = [];
  function FakeAudio(url) {
    this.url = url;
    this.currentTime = 0;
    this.duration = NaN;
    this.paused = true;
    this.pause = () => { this.paused = true; };
    this.play = () => { this.paused = false; return new Promise(() => {}); }; // 받는 중: 끝나지 않는다
    audios.push(this);
  }
  function Utterance(text) { this.text = text; }
  const synth = { cancel() {}, speak(line) { said.push(line.text); setImmediate(() => line.onend && line.onend()); } };
  const target = new EventTarget();
  const events = [];
  target.addEventListener("mate:bridge", (e) => events.push([e.detail.name, e.detail.turn_id]));
  const made = B.createLaptopBridge({
    target, now: () => clock, Audio: FakeAudio, speechSynthesis: synth, SpeechSynthesisUtterance: Utterance,
    setTimer: (fn, ms) => { timers.push({ fn, at: clock + ms, live: true }); return timers.length - 1; },
    clearTimer: (id) => { if (timers[id]) timers[id].live = false; },
  });
  const advance = (ms) => {
    const end = clock + ms;
    for (;;) {
      const next = timers.filter((t) => t.live && t.at <= end).sort((a, b) => a.at - b.at)[0];
      if (!next) break;
      clock = next.at;
      next.live = false;
      next.fn();
    }
    clock = end;
  };
  /** ms만큼 흘리며 0.25초마다 재생 위치를 0.25초 나아가게 한다(timeupdate). */
  const playFor = (audio, ms) => {
    for (let t = 0; t < ms; t += 250) { advance(250); audio.currentTime += 0.25; audio.ontimeupdate && audio.ontimeupdate(); }
  };
  const settle = async () => { for (let i = 0; i < 4; i += 1) await tick(); };
  return { made, audios, said, events, advance, playFor, settle, live: () => timers.filter((t) => t.live).length };
}

test("서버 소리 제한 시간: 시작 제한은 서버 받기 대기(3.5초)보다 길고 4초 이상, 멈춤 제한도 있다", () => {
  assert.ok(B.SPEECH_START_MS >= 4000, "서버는 GET /v1/speech에서 3.5초까지 기다린다");
  assert.ok(B.SPEECH_STALL_MS > 0);
});

test("서버 소리: 재생이 시작되지 않으면 시작 제한 시간 뒤 기기 음성으로 읽고 tts_done(그 전에는 기다린다)", async () => {
  const w = speechWorld();
  w.made.bridge.speak("월정교부터 가요", "t1", { speech_url: "http://api/v1/speech/a" });
  w.advance(3900); // 서버가 아직 만드는 중(3.5초 대기 + 전송)
  await w.settle();
  assert.deepStrictEqual(w.said, []);
  assert.deepStrictEqual(w.events, []);
  w.advance(B.SPEECH_START_MS - 3900);
  await w.settle();
  assert.strictEqual(w.audios[0].paused, true); // 늦게 온 소리가 기기 음성과 겹치지 않는다
  assert.deepStrictEqual(w.said, ["월정교부터 가요"]);
  assert.deepStrictEqual(w.events, [["tts_done", "t1"]]);
  // 늦게 시작·끝 이벤트가 와도 다시 끝내지 않는다
  w.audios[0].onplaying && w.audios[0].onplaying();
  w.audios[0].onended && w.audios[0].onended();
  w.advance(60000);
  await w.settle();
  assert.deepStrictEqual(w.events, [["tts_done", "t1"]]);
});

test("서버 소리: 시작한 뒤 중간에 멈추면 멈춤 제한 시간 뒤 tts_done(기기 음성으로 다시 읽지 않는다)", async () => {
  const w = speechWorld();
  w.made.bridge.speak("지금 코스로는 오후 3시에 돌아와요", "t1", { speech_url: "http://api/v1/speech/b" });
  const a = w.audios[0];
  a.duration = 4;
  w.advance(2000);
  a.onplaying();
  w.playFor(a, 1500); // 1.5초 재생하고
  await w.settle();
  assert.deepStrictEqual(w.events, []);
  w.advance(B.SPEECH_STALL_MS - 1); // 위치가 그대로(버퍼가 끊김)
  await w.settle();
  assert.deepStrictEqual(w.events, []);
  w.advance(1);
  await w.settle();
  assert.strictEqual(a.paused, true);
  assert.deepStrictEqual(w.said, []);
  assert.deepStrictEqual(w.events, [["tts_done", "t1"]]);
  assert.strictEqual(w.live(), 0); // 남은 타이머 없음
});

test("서버 소리: 위치가 계속 나아가도 길이의 1.5배 + 2초를 넘으면 tts_done", async () => {
  const w = speechWorld();
  w.made.bridge.speak("안녕", "t1", { speech_url: "http://api/v1/speech/c" });
  const a = w.audios[0];
  a.duration = 2; // 2초짜리 → 5초에서 끊는다
  a.onplaying();
  w.playFor(a, 4750);
  await w.settle();
  assert.deepStrictEqual(w.events, []);
  w.playFor(a, 500);
  await w.settle();
  assert.deepStrictEqual(w.events, [["tts_done", "t1"]]);
});

test("서버 소리: 정상 재생은 onended에 tts_done 한 번, 시작 뒤 미디어 오류도 tts_done, 시작 전 오류는 기기 음성", async () => {
  const w = speechWorld();
  w.made.bridge.speak("하나", "t1", { speech_url: "http://api/v1/speech/1" });
  const a = w.audios[0];
  a.duration = 3;
  a.onplaying();
  w.playFor(a, 3000);
  a.onended();
  w.advance(60000);
  await w.settle();
  assert.deepStrictEqual(w.events, [["tts_done", "t1"]]);
  assert.strictEqual(w.live(), 0);

  w.made.bridge.speak("둘", "t2", { speech_url: "http://api/v1/speech/2" });
  const b = w.audios[1];
  b.onplaying();
  w.playFor(b, 500);
  b.onerror(); // 받던 중 끊김: 앞부분은 들렸다
  await w.settle();
  assert.deepStrictEqual(w.said, []);
  assert.deepStrictEqual(w.events.slice(1), [["tts_done", "t2"]]);

  w.made.bridge.speak("셋", "t3", { speech_url: "http://api/v1/speech/3" });
  w.audios[2].onerror(); // 404
  await w.settle();
  assert.deepStrictEqual(w.said, ["셋"]);
  assert.deepStrictEqual(w.events.slice(2), [["tts_done", "t3"]]);
});

test("서버 소리: 기다리는 중 cancelSpeech(끼어들기)면 tts_stopped만, 제한 시간이 지나도 기기 음성·tts_done 없음", async () => {
  const w = speechWorld();
  w.made.bridge.speak("길게 말해요", "t1", { speech_url: "http://api/v1/speech/d" });
  w.advance(1000);
  w.made.bridge.cancelSpeech();
  w.advance(60000);
  await w.settle();
  assert.deepStrictEqual(w.said, []);
  assert.deepStrictEqual(w.events, [["tts_stopped", "t1"]]);
  // 재생 중 끊김 + 새 speak: 앞 소리의 멈춤 타이머가 새 소리를 끝내지 않는다
  w.made.bridge.speak("첫째", "t2", { speech_url: "http://api/v1/speech/e" });
  w.audios[1].onplaying();
  w.playFor(w.audios[1], 500);
  w.made.bridge.speak("둘째", "t3", { speech_url: "http://api/v1/speech/f" });
  const c = w.audios[2];
  c.duration = 10;
  c.onplaying();
  w.playFor(c, 6000);
  await w.settle();
  assert.deepStrictEqual(w.events, [["tts_stopped", "t1"], ["tts_stopped", "t2"]]);
  c.onended();
  await w.settle();
  assert.deepStrictEqual(w.events.slice(2), [["tts_done", "t3"]]);
});

// --- 주행·도착·마무리(대본 08) ----------------------------------------------

const S = (id, name, arrive, depart) => ({ place_id: id, arrive, depart, dwell: { min: 30, max: 60, source: "estimate" }, place: { name } });
const COURSE = {
  id: "it1", version: 1, status: "confirmed", condition_version: 3, return_eta: "2026-12-18T14:45:00+09:00", checks: [],
  stops: [
    S("tour-wol", "월정교", "2026-12-18T11:16:00+09:00", "2026-12-18T12:16:00+09:00"),
    S("tour-yeo", "여미온 황리단길점", "2026-12-18T12:25:00+09:00", "2026-12-18T13:10:00+09:00"),
    S("tour-dae", "대왕암공원", "2026-12-18T13:50:00+09:00", "2026-12-18T14:20:00+09:00"),
  ],
};

test("주행 구간: 출발 전(progress 없음)은 첫 정류지, stop_index로 다음 목적지, 끝은 귀가 구간(visited는 보지 않는다)", () => {
  const first = F.driveLeg(COURSE, null, null);
  assert.strictEqual(first.stop.place_id, "tour-wol");
  assert.strictEqual(F.legLabel(first), "목적지 · 1/3 구간");
  assert.strictEqual(first.arrived, false);
  // visited 표시가 달라도 progress만 따른다
  const marked = Object.assign({}, COURSE, { stops: COURSE.stops.map((s, i) => Object.assign({}, s, { visited: i === 0 })) });
  assert.strictEqual(F.driveLeg(marked, null, null).stop.place_id, "tour-wol");
  const second = F.driveLeg(COURSE, { stop_index: 1, at_stop: false }, null);
  assert.strictEqual(second.stop.place_id, "tour-yeo");
  assert.strictEqual(F.legLabel(second), "목적지 · 2/3 구간");
  assert.strictEqual(second.last, false);
  assert.strictEqual(F.driveLeg(COURSE, { stop_index: 2, at_stop: false }, null).last, true);
  const home = F.driveLeg(COURSE, { stop_index: 3, at_stop: false }, null);
  assert.deepStrictEqual([home.home, home.stop, F.legLabel(home)], [true, null, "귀가 구간"]);
  // 범위 밖 값은 자른다
  assert.strictEqual(F.driveLeg(COURSE, { stop_index: 9 }, null).home, true);
  assert.strictEqual(F.driveLeg(COURSE, { stop_index: -1 }, null).index, 0);
  assert.strictEqual(F.driveLeg(null, null, null).home, true);
});

test("도착 카드: 도착을 누른 구간에서만, 머묾 분과 [다음 장소로 출발], 마지막은 [울산으로 출발], 귀가는 [여행 마무리]", () => {
  assert.strictEqual(F.arrivalCard(F.driveLeg(COURSE, null, null), "울산 태화강역"), null);
  const at1 = F.arrivalCard(F.driveLeg(COURSE, null, 0), "울산 태화강역");
  assert.deepStrictEqual(at1, { kind: "depart", label: "도착 · 1/3", placeId: "tour-wol", stay: 60, action: "다음 장소로 출발" });
  const at3 = F.arrivalCard(F.driveLeg(COURSE, { stop_index: 2 }, 2), "울산 태화강역");
  assert.strictEqual(at3.action, "울산으로 출발");
  assert.strictEqual(at3.stay, 30);
  const home = F.arrivalCard(F.driveLeg(COURSE, { stop_index: 3 }, 3), "울산 태화강역");
  assert.deepStrictEqual([home.kind, home.action], ["end", "여행 마무리"]);
  // 출발해 구간이 바뀌면 앞 구간의 도착 표시는 저절로 풀린다
  assert.strictEqual(F.driveLeg(COURSE, { stop_index: 1 }, 0).arrived, false);
});

test("출발지 이름으로 '○○으로/로 출발': 받침·ㄹ받침·한글 아님", () => {
  assert.strictEqual(F.homeTown("울산 태화강역"), "울산");
  assert.strictEqual(F.toward("울산"), "울산으로");
  assert.strictEqual(F.toward("서울"), "서울로");
  assert.strictEqual(F.toward("대구"), "대구로");
  assert.strictEqual(F.toward("부산"), "부산으로");
  assert.strictEqual(F.toward("KTX"), "KTX로");
  assert.strictEqual(F.homeTown(""), "집");
});

test("depart 응답: 늦게 온 앞선 진행 상태·다른 여행·progress 없는 응답은 버리고, 같은 응답 재전송은 그대로", () => {
  const t = (stop_index, id) => ({ id: id || "t1", status: "active", progress: { stop_index, at_stop: false } });
  let p = F.newerProgress(null, t(1), "t1");
  assert.deepStrictEqual(p, { stop_index: 1, at_stop: false });
  p = F.newerProgress(p, t(2), "t1");
  assert.strictEqual(p.stop_index, 2);
  // 순서가 뒤집혀 첫 출발의 응답이 늦게 오면 버린다
  assert.strictEqual(F.newerProgress(p, t(1), "t1").stop_index, 2);
  // 같은 request_id를 다시 보내 받은 같은 응답(멱등 재생)
  assert.strictEqual(F.newerProgress(p, t(2), "t1").stop_index, 2);
  // 다른 여행(처음부터 뒤 늦게 온 옛 여행의 응답)·progress 없는 응답
  assert.strictEqual(F.newerProgress(p, t(3, "old"), "t1").stop_index, 2);
  assert.strictEqual(F.newerProgress(p, { id: "t1", status: "active" }, "t1").stop_index, 2);
  assert.strictEqual(F.newerProgress(undefined, null, "t1"), null);
});

// 말로 한 출발: 서버는 버튼과 같이 stop_index를 한 칸 올린다(core._op_depart). 화면도 한 칸 따라간다.
const spoken = (turn_id, template_id, state) => ({
  type: "turn.state", data: { turn_id, state: state || "speaking", reply: template_id ? { template_id, text: "다음 목적지로 출발할게요." } : null },
});

test("말 출발: speaking + ack.depart면 한 칸 올리고, 같은 turn_id는 한 번만, 다른 상태·문장·이벤트는 세지 않는다", () => {
  const n = COURSE.stops.length;
  assert.deepStrictEqual(F.voiceDepart(null, spoken("v1", "ack.depart"), [], n), { stop_index: 1, at_stop: false });
  assert.strictEqual(F.voiceDepart({ stop_index: 1, at_stop: false }, spoken("v2", "ack.depart"), ["v1"], n).stop_index, 2);
  // 같은 턴이 다시 와도(재전송) 세지 않는다
  assert.strictEqual(F.voiceDepart({ stop_index: 2 }, spoken("v2", "ack.depart"), ["v1", "v2"], n), null);
  // processing·cancelled·failed, 다른 문장(실패 안내), 다른 이벤트, turn_id 없음은 세지 않는다
  assert.strictEqual(F.voiceDepart(null, spoken("v3", null, "processing"), [], n), null);
  assert.strictEqual(F.voiceDepart(null, spoken("v3", null, "cancelled"), [], n), null);
  assert.strictEqual(F.voiceDepart(null, spoken("v3", "error.invalid_state"), [], n), null);
  assert.strictEqual(F.voiceDepart(null, { type: "candidates.ready", data: { reply: { template_id: "ack.depart" } } }, [], n), null);
  assert.strictEqual(F.voiceDepart(null, spoken(undefined, "ack.depart"), [], n), null);
  assert.strictEqual(F.voiceDepart(null, null, [], n), null);
  // 귀가 구간(stop_index == 방문지 수)을 넘지 않는다
  assert.strictEqual(F.voiceDepart({ stop_index: 3 }, spoken("v4", "ack.depart"), [], n).stop_index, 3);
});

test("말 출발: 마지막 방문지에서 말로 출발하면 귀가 구간이 되고, 도착 카드는 [울산으로 출발]이 아니라 [여행 마무리]", () => {
  // 셋째(마지막) 방문지에 도착한 화면
  let progress = { stop_index: 2, at_stop: false };
  let arrivedAt = 2;
  assert.strictEqual(F.arrivalCard(F.driveLeg(COURSE, progress, arrivedAt), "울산 태화강역").action, "울산으로 출발");
  // "울산으로 가자"(서버: stop_index 2 → 3). 예전 화면은 여기서 [울산으로 출발]이 남아 누르면 INVALID_STATE였다.
  progress = F.voiceDepart(progress, spoken("v9", "ack.depart"), [], COURSE.stops.length);
  arrivedAt = null; // travel.js followVoiceDepart가 도착 표시를 지운다
  const leg = F.driveLeg(COURSE, progress, arrivedAt);
  assert.deepStrictEqual([leg.home, F.legLabel(leg), F.arrivalCard(leg, "울산 태화강역")], [true, "귀가 구간", null]);
  // 귀가 도착을 누르면 [여행 마무리]만 남는다(depart를 부르지 않는다)
  const home = F.arrivalCard(F.driveLeg(COURSE, progress, leg.index), "울산 태화강역");
  assert.deepStrictEqual([home.kind, home.action], ["end", "여행 마무리"]);
});

test("말 출발: 첫 구간에서 말로 출발한 뒤 버튼으로 출발해도 둘째 방문지를 건너뛰지 않는다", () => {
  // 서버를 흉내 낸다: 말·버튼 모두 stop_index를 한 칸 올린다
  let server = 0;
  const serverDepart = () => ({ id: "t1", status: "active", progress: { stop_index: ++server, at_stop: false } });
  const seen = [];
  let progress = null;
  const shown = [F.driveLeg(COURSE, progress, null).stop.place_id];
  // 첫 방문지 도착 뒤 말로 출발
  server += 1;
  const event = spoken("v1", "ack.depart");
  progress = F.voiceDepart(progress, event, seen, COURSE.stops.length);
  seen.push(event.data.turn_id);
  shown.push(F.driveLeg(COURSE, progress, null).stop.place_id);
  // 같은 speaking이 한 번 더 와도 그대로
  assert.strictEqual(F.voiceDepart(progress, event, seen, COURSE.stops.length), null);
  // 둘째 방문지 도착 뒤 버튼으로 출발
  progress = F.newerProgress(progress, serverDepart(), "t1");
  shown.push(F.driveLeg(COURSE, progress, null).stop.place_id);
  assert.deepStrictEqual(shown, ["tour-wol", "tour-yeo", "tour-dae"]);
  assert.strictEqual(progress.stop_index, server);
});

test("마무리 방문 목록: 확정 코스의 방문지를 코스 순서대로(서버 요약은 쓰지 않는다)", () => {
  assert.deepStrictEqual(F.courseVisits(COURSE).map((v) => v.place.name), ["월정교", "여미온 황리단길점", "대왕암공원"]);
  assert.deepStrictEqual(F.courseVisits(null), []);
});

// --- 명세 앞·뒤 화면: S1 메이트 4종 홈, S2 Travel 인사, S15 엔딩, 하단 자막 바 ---------------------------

test("S1 카드: 명세 순서(Content·Care·ThinQ·Travel)와 이름·설명, 서버 모드 값", () => {
  assert.deepStrictEqual(F.MATES.map((m) => [m[0], m[1], m[2], m[3]]), [
    ["Content", "Content Mate", "음악을 듣고 싶을 때", "content"],
    ["Care", "Care Mate", "잠깐 쉬고 싶을 때", "care"],
    ["ThinQ", "ThinQ Mate", "집 안 가전이 궁금할 때", "thinq"],
    ["Travel", "Travel Mate", "가볍게 떠나고 싶을 때", "travel"],
  ]);
});

test("S1 카드 고르기: Travel은 여행이 없으면 모드를 바꾸지 않고 S2로(대본 01 보호), 진행 중 여행이면 travel로 바꾸고 이어가기 홈", () => {
  assert.deepStrictEqual(F.mateChoice("Travel", false), { mode: null, view: "hello" });
  // 진행 중 여행이 있으면 PUT mode travel = "하던 여행을 이어서 할게요."(새 여행을 만들지 않는다). Care 등에서 돌아올 때 필요.
  assert.deepStrictEqual(F.mateChoice("Travel", true), { mode: "travel", view: "home" });
});

test("S1 카드 고르기: Content·Care는 서버 모드만 바꾸고 S1에 머물고, ThinQ는 모드를 바꾸고 ThinQ 모의 화면(U9), 모르는 키는 아무것도 안 한다", () => {
  assert.deepStrictEqual(F.mateChoice("Care", false, true), { mode: "care", view: "mates" });
  assert.deepStrictEqual(F.mateChoice("ThinQ", true), { mode: "thinq", view: "thinq" });
  assert.deepStrictEqual(F.mateChoice("ThinQ", false), { mode: "thinq", view: "thinq" });
  assert.deepStrictEqual(F.mateChoice("Content", false, true), { mode: "content", view: "mates" });
  assert.deepStrictEqual(F.mateChoice("Daily", false), { mode: null, view: "mates" });
});

test("S1 표정: 평소 동작은 UI.html 장면 1, hover·포커스면 Care는 눈 감고 Travel은 기뻐한다", () => {
  assert.deepStrictEqual(F.mateFace("Care", false), { move: "M01", sleep: false });
  assert.deepStrictEqual(F.mateFace("Care", true), { move: "M01", sleep: true });
  assert.deepStrictEqual(F.mateFace("Travel", false), { move: "M02", sleep: false });
  assert.deepStrictEqual(F.mateFace("Travel", true), { move: "M08", sleep: false });
  assert.notDeepStrictEqual(F.mateFace("ThinQ", true), F.mateFace("ThinQ", false));
  assert.notDeepStrictEqual(F.mateFace("Content", true), F.mateFace("Content", false));
  assert.deepStrictEqual(F.mateFace("없음", true), { move: "M01", sleep: false });
});

test("서버 모드 → 메이트: daily(홈)와 모르는 값은 Travel", () => {
  assert.strictEqual(F.mateForMode("care"), "Care");
  assert.strictEqual(F.mateForMode("thinq"), "ThinQ");
  assert.strictEqual(F.mateForMode("content"), "Content");
  assert.strictEqual(F.mateForMode("travel"), "Travel");
  assert.strictEqual(F.mateForMode("daily"), "Travel");
  assert.strictEqual(F.mateForMode(undefined), "Travel");
});

test("사용자 이름: 기본 성민, 설정값은 공백·태그 문자를 지우고 10자까지", () => {
  assert.strictEqual(F.USER_NAME, "성민");
  assert.strictEqual(F.userName(null), "성민");
  assert.strictEqual(F.userName("   "), "성민");
  assert.strictEqual(F.userName(" 지수 "), "지수");
  assert.strictEqual(F.userName("<b>민지</b>"), "b민지/b");
  assert.strictEqual(F.userName("가나다라마바사아자차카"), "가나다라마바사아자차");
});

test("S2 인사: 명세 문장 그대로, 이름은 설정값", () => {
  assert.strictEqual(F.greeting(), "성민 님, 반가워요. 오늘 여행은 제가 도울게요!");
  assert.strictEqual(F.greeting("지수"), "지수 님, 반가워요. 오늘 여행은 제가 도울게요!");
});

test("S15 엔딩 문구는 명세 그대로", () => {
  assert.deepStrictEqual(F.ENDING, { title: "LG AI Mate", line: "내 상황에 맞춰 켜는 친구" });
});

test("화면 지키기: S1·S2·U3·엔딩·홈·마무리는 여행 없이 보이고, 나머지는 여행이 없으면 여행 홈으로", () => {
  ["mates", "hello", "tv", "ending", "home", "finish"].forEach((v) => assert.strictEqual(F.guardView(v, false), v));
  ["setup", "plan", "places", "review", "course"].forEach((v) => {
    assert.strictEqual(F.guardView(v, false), "home");
    assert.strictEqual(F.guardView(v, true), v);
  });
});

test("되돌아가기: S2·여행 홈은 S1로, S1과 엔딩에는 없다, 기존 화면은 그대로", () => {
  assert.strictEqual(F.backTarget("mates"), null);
  assert.strictEqual(F.backTarget("ending"), null);
  assert.strictEqual(F.backTarget("hello"), "mates");
  assert.strictEqual(F.backTarget("home"), "mates");
  assert.strictEqual(F.backTarget("tv"), "hello");
  assert.deepStrictEqual(["setup", "plan", "places", "review", "course", "finish"].map(F.backTarget),
    ["home", "home", "plan", "places", "places", "home"]);
});

test("S1·S2에서도 서버 준비 질문이 오면 질문 화면으로 간다(대본 01을 어디서 말해도 이어진다), 엔딩·U3는 그대로", () => {
  assert.strictEqual(F.viewForQuestion("hello", COMPANIONS, null), "plan"); // [조건 고르기] 한 화면(PR6)
  assert.strictEqual(F.viewForQuestion("mates", COMPANIONS, null), "plan");
  assert.strictEqual(F.viewForQuestion("ending", COMPANIONS, null), "ending");
  assert.strictEqual(F.viewForQuestion("tv", COMPANIONS, null), "tv");
  // S1에서 직접 두고 온 같은 질문이면 따라가지 않는다(홈 버튼으로 S1에 온 경우).
  assert.strictEqual(F.viewForQuestion("mates", COMPANIONS, COMPANIONS.question_id), "mates");
});

test("하단 자막: 듣는 중 부분 인식은 '성민', 말하는 중은 메이트 이름, 아무 말도 없으면 null(플레이어)", () => {
  assert.strictEqual(F.caption({}), null);
  assert.deepStrictEqual(F.caption({ listening: true, partial: "여행 모드", speaking: true, mateText: "이전 말" }),
    { who: "user", name: "성민", text: "여행 모드" });
  assert.deepStrictEqual(F.caption({ speaking: true, mateText: "누구와 함께 가세요?" }),
    { who: "mate", name: "Travel Mate", text: "누구와 함께 가세요?" });
  assert.deepStrictEqual(F.caption({ speaking: true, mateText: "네", mateName: "Care Mate", userName: "지수" }),
    { who: "mate", name: "Care Mate", text: "네" });
  assert.strictEqual(F.caption({ listening: true, partial: "" }), null);
  assert.strictEqual(F.caption({ speaking: false, mateText: "다 읽은 말" }), null);
});

test("하단 자막: 사용자가 말을 마친 뒤 잠깐(CAPTION_USER_MS) 남기고 그 뒤에는 플레이어", () => {
  const said = { userText: "여행 모드 시작해", userAt: 1000, userName: "성민" };
  assert.deepStrictEqual(F.caption(Object.assign({ now: 1000 + F.CAPTION_USER_MS - 1 }, said)),
    { who: "user", name: "성민", text: "여행 모드 시작해" });
  assert.strictEqual(F.caption(Object.assign({ now: 1000 + F.CAPTION_USER_MS }, said)), null);
  assert.strictEqual(F.caption(Object.assign({ now: 999 }, said)), null);
  assert.strictEqual(F.caption({ userText: "말", userAt: 0, now: 10 }).who, "user");
  assert.strictEqual(F.caption({ userText: "말", now: 10 }), null);
});

test("하단 자막: 보기 버튼 터치는 사용자 발화로 띄우지 않는다(말·글은 그대로)", () => {
  const touched = { userText: "혼자", userAt: 1000, userTouch: true, now: 1500 };
  assert.strictEqual(F.caption(touched), null);
  assert.strictEqual(F.caption(Object.assign({}, touched, { userTouch: false })).who, "user");
  // 터치 뒤에도 듣는 중 부분 인식과 말하는 메이트는 그대로 보인다.
  assert.strictEqual(F.caption(Object.assign({ speaking: true, mateText: "어떤 여행이 끌리세요?" }, touched)).who, "mate");
});

test("하단 자막: 소리를 꺼도 메이트 말을 받은 뒤 CAPTION_MATE_MS 동안 보인다(소리를 켰으면 말하는 중에만)", () => {
  const reply = { mateText: "누구와 함께 가세요?", mateAt: 2000, sound: false };
  assert.deepStrictEqual(F.caption(Object.assign({ now: 2000 }, reply)), { who: "mate", name: "Travel Mate", text: "누구와 함께 가세요?" });
  assert.strictEqual(F.caption(Object.assign({ now: 2000 + F.CAPTION_MATE_MS - 1 }, reply)).who, "mate");
  assert.strictEqual(F.caption(Object.assign({ now: 2000 + F.CAPTION_MATE_MS }, reply)), null);
  assert.strictEqual(F.caption(Object.assign({ now: 2500 }, reply, { sound: true })), null);
  // 사용자 말(1.5초 전)보다 메이트 답이 나중이면 메이트, 사용자가 그 뒤에 또 말했으면 사용자.
  assert.strictEqual(F.caption(Object.assign({ now: 2500, userText: "혼자", userAt: 1500 }, reply)).who, "mate");
  assert.strictEqual(F.caption(Object.assign({ now: 2500, userText: "가족과", userAt: 2400 }, reply)).who, "user");
  // 듣는 중 부분 인식이 가장 앞이다.
  assert.strictEqual(F.caption(Object.assign({ now: 2100, listening: true, partial: "가족" }, reply)).who, "user");
});

test("말풍선: 말하는 중에만, 듣는 중이나 질문 화면(setup)에서는 숨긴다(같은 문장 세 번 방지)", () => {
  assert.strictEqual(F.bubbleShown("places", true, "다음 추천이에요", false), true);
  assert.strictEqual(F.bubbleShown("setup", true, "누구와 함께 가세요?", false), false);
  assert.strictEqual(F.bubbleShown("hello", true, "누구와 함께 가세요?", false), true);
  assert.strictEqual(F.bubbleShown("places", false, "다 읽은 말", false), false);
  assert.strictEqual(F.bubbleShown("places", true, "", false), false);
  assert.strictEqual(F.bubbleShown("places", true, "말", true), false);
});

// --- U3 TV 시청 목록(S3) --------------------------------------------------------

test("U3: 명세 문구·영상 3개(시연 예시), 모두 누를 수 있고(처음 선택은 첫 영상) 처음에는 칩·장소 카드가 없다", () => {
  const m = F.tvView(0, null);
  assert.strictEqual(m.title, "어제 이 영상을 보셨어요");
  assert.strictEqual(m.source, "거실 TV · webOS 시청 목록");
  assert.strictEqual(m.note, "시청 기록 연동에 동의한 계정이에요. 목록은 시연 예시예요.");
  assert.ok(/시연 예시/.test(m.note));
  assert.deepStrictEqual(m.videos.map((v) => [v.title, v.watched]), [
    ["경주 하루 걷기 여행", "어제 저녁 · 42분 시청"],
    ["동해 바다 드라이브", "어제 저녁 · 18분 시청"],
    ["밤에 더 예쁜 여행지", "어제 저녁 · 11분 시청"],
  ]);
  assert.deepStrictEqual(m.videos.map((v) => v.enabled), [true, true, true]); // 카드 3개 모두 고를 수 있다
  assert.deepStrictEqual(m.videos.map((v) => v.pressed), [true, false, false]);
  assert.strictEqual(m.playing, "경주 하루 걷기 여행");
  assert.strictEqual(m.chip, null);
  assert.strictEqual(m.offer, null);
});

test("U3: 장소 찾기 뒤 장면 칩과 월정교 카드. 이름은 서버 목록 값이 있으면 그것, 거리·시간은 만들지 않는다", () => {
  const m = F.tvView(1, null);
  assert.strictEqual(m.chip, "월정교가 나온 장면");
  assert.deepStrictEqual(m.offer, { place_id: "tour-2603509", name: "월정교", plain: "남천을 가로지르는 복원 목조 다리", distance: null });
  assert.strictEqual(m.videos[0].pressed, true); // 영상 선택은 화면 상태일 뿐 서버를 부르지 않는다
  const list = { candidates: [{ id: "c1", place_id: "tour-2603509", place: { name: "월정교(서버)" } }] };
  assert.strictEqual(F.tvView(1, list).offer.name, "월정교(서버)");
  assert.ok(!/\d+분|km/.test(JSON.stringify(F.tvView(1, list).offer)));
});

test("U3 [여행 후보에 넣기]: 찜 호출 없이, 여행 목록에 월정교가 있으면 장소 화면 영상 찜 탭, 여행만 있으면 이어가기, 없으면 기존 시작", () => {
  const list = { candidates: [{ id: "c1", place_id: "tour-2603509", place: { name: "월정교" } }] };
  assert.deepStrictEqual(F.tvAdd(true, list, true), { go: "places", tab: "saved" });
  assert.deepStrictEqual(F.tvAdd(true, list, false), { go: "resume" }); // 조건이 바뀐 옛 목록
  assert.deepStrictEqual(F.tvAdd(true, { candidates: [] }, true), { go: "resume" });
  assert.deepStrictEqual(F.tvAdd(true, null, false), { go: "resume" });
  assert.deepStrictEqual(F.tvAdd(false, list, true), { go: "start" });
});

// --- U6 출발 전 확인(S8) -----------------------------------------------------------

test("U6: advisories가 없으면 모달 없이 승인(null)", () => {
  assert.strictEqual(F.departCheck(null), null);
  assert.strictEqual(F.departCheck({ id: "p1" }), null);
  assert.strictEqual(F.departCheck({ id: "p1", advisories: null }), null);
  assert.strictEqual(F.departCheck({ id: "p1", advisories: [] }), null);
});

test("U6: rain 안내면 모달. 문장·단서는 서버 text·note 그대로(화면에 단서 문장을 두지 않는다)", () => {
  const proposal = {
    id: "p1", status: "open",
    advisories: [{ kind: "rain", place_ids: ["tour-2603509"], until: "2026-12-19T15:00:00+09:00",
      text: "월정교에 도착할 때 비 예보가 있어요.", simulated: true, note: "날씨는 시연 예시이고, 실시간 교통은 반영하지 않았어요." }],
  };
  assert.deepStrictEqual(F.departCheck(proposal), {
    title: "출발 전에 확인해 주세요",
    items: [{ glyph: "cloud-rain", text: "월정교에 도착할 때 비 예보가 있어요." }],
    note: "날씨는 시연 예시이고, 실시간 교통은 반영하지 않았어요.",
    edit: "닫고 코스 보기", confirm: "그래도 확정",
  });
  // note가 없으면(simulated여도) 단서 줄 없음. 서버가 다른 문장을 주면 그 문장 그대로.
  assert.strictEqual(F.departCheck({ advisories: [{ kind: "rain", text: "비 예보가 있어요.", simulated: true }] }).note, null);
  assert.strictEqual(F.departCheck({ advisories: [{ kind: "rain", text: "비", note: "  " }] }).note, null);
  assert.strictEqual(F.departCheck({ advisories: [{ kind: "rain", text: "비", note: "서버 단서" }] }).note, "서버 단서");
  assert.strictEqual(F.ADVISORY_NOTE, undefined);
});

test("U6: 모르는 kind와 빈 문장은 무시하고, 남는 것이 없으면 모달 없이 승인", () => {
  assert.strictEqual(F.departCheck({ advisories: [{ kind: "traffic", text: "막혀요" }, { kind: "rain", text: "  " }] }), null);
  const mixed = F.departCheck({ advisories: [{ kind: "snow", text: "눈" }, { kind: "rain", text: "비가 와요." }] });
  assert.deepStrictEqual(mixed.items, [{ glyph: "cloud-rain", text: "비가 와요." }]);
});

test("talk.onSent: 보낸 말과 함께 입력 방식(voice·text·touch)을 넘긴다(자막이 터치를 사용자 발화로 띄우지 않게)", () => {
  const sent = [];
  const { talk } = talkSetup({ onSent: (text, mode) => sent.push([text, mode]) });
  talk.bridgeEvent({ name: "stt_final", text: "혼자 가요" });
  talk.sendText("글로 보냄");
  talk.sendChoice("solo", "혼자", "prep:t1:companions");
  assert.deepStrictEqual(sent, [["혼자 가요", "voice"], ["글로 보냄", "text"], ["혼자", "touch"]]);
  talk.dispose();
});

// --- 대본 01 직후 한 프레임(followQuestion) ----------------------------------------

test("질문 따라가기: 진행 중 여행이 없으면(tripActive=false) 준비 질문이 와도 지금 화면 그대로, 있으면 질문 화면", () => {
  assert.strictEqual(F.viewForQuestion("mates", COMPANIONS, null, false), "mates");
  assert.strictEqual(F.viewForQuestion("hello", COMPANIONS, null, false), "hello");
  assert.strictEqual(F.viewForQuestion("mates", COMPANIONS, null, true), "plan");
  // 여행이 없을 때 질문 화면으로 가면 guardView가 여행 홈으로 돌렸다(한 프레임 보인 화면).
  assert.strictEqual(F.guardView(F.viewForQuestion("mates", COMPANIONS, null, false), false), "mates");
});

// --- 왼쪽 메뉴(PUT travel) ---------------------------------------------------------

test("왼쪽 메뉴: 진행 중 여행이면 [여행 모드]·[지도]도 Travel 카드처럼 PUT mode=travel을 먼저, 여행이 없으면 부르지 않는다", () => {
  assert.deepStrictEqual(F.railChoice("plan", true, false), { mode: "travel", then: "resume" });
  assert.deepStrictEqual(F.railChoice("map", true, true), { mode: "travel", then: "course" });
  assert.deepStrictEqual(F.railChoice("plan", false, false), { mode: null, then: "plan" });
  assert.strictEqual(F.railChoice("map", true, false), null); // 확정 코스가 없으면 지도는 아무것도 안 한다
  assert.strictEqual(F.railChoice("map", false, true), null);
  assert.deepStrictEqual(F.railChoice("home", true, true), { mode: null, then: "mates" });
  assert.strictEqual(F.railChoice("settings", true, true), null); // 모양만 있는 메뉴
  // Travel 카드(진행 중 여행)와 같은 모드 값을 보낸다.
  assert.strictEqual(F.railChoice("plan", true, false).mode, F.mateChoice("Travel", true).mode);
});

// --- 작은 것: E 키, 자막 타이머, 모달 자리 ----------------------------------------------

test("E 키: key e·E와 한글 입력 중(code KeyE)도 받고, 마무리·S14 화면에서만, 글 입력 중·조합 키는 받지 않는다", () => {
  assert.strictEqual(F.endingKey({ key: "e", code: "KeyE" }, "finish"), true);
  assert.strictEqual(F.endingKey({ key: "E", code: "KeyE" }, "finish"), true);
  assert.strictEqual(F.endingKey({ key: "ㄷ", code: "KeyE" }, "finish"), true);
  assert.strictEqual(F.endingKey({ key: "ㄷ", code: "KeyE" }, "thinq"), true);
  assert.strictEqual(F.endingKey({ key: "e", code: "KeyE" }, "places"), false);
  assert.strictEqual(F.endingKey({ key: "e", code: "KeyE", ctrlKey: true }, "finish"), false);
  assert.strictEqual(F.endingKey({ key: "e", code: "KeyE", target: { tagName: "INPUT" } }, "finish"), false);
  assert.strictEqual(F.endingKey({ key: "r", code: "KeyR" }, "finish"), false);
});

test("자막 타이머: 소리를 켠 채 답을 받고 6초 안에 끄면 남은 시간 뒤 플레이어로 되돌린다", () => {
  const reply = { mateText: "누구와 함께 가세요?", mateAt: 1000 };
  // 소리를 켠 채(말하는 중이 끝난 뒤)에는 자막이 없고 타이머도 없다.
  assert.strictEqual(F.captionExpiresIn(Object.assign({ sound: true, now: 3000 }, reply)), null);
  // 3초 뒤 소리를 끄면 남은 3초 뒤에 되돌린다.
  assert.strictEqual(F.captionExpiresIn(Object.assign({ sound: false, now: 4000 }, reply)), F.CAPTION_MATE_MS - 3000);
  assert.strictEqual(F.captionExpiresIn(Object.assign({ sound: false, now: 1000 + F.CAPTION_MATE_MS }, reply)), null);
  // 남긴 사용자 말, 듣는 중·말하는 중(다음 이벤트가 바꾼다), 아무 말 없음.
  assert.strictEqual(F.captionExpiresIn({ userText: "혼자", userAt: 1000, now: 1500 }), F.CAPTION_USER_MS - 500);
  assert.strictEqual(F.captionExpiresIn({ listening: true, partial: "혼", now: 1 }), null);
  assert.strictEqual(F.captionExpiresIn({ speaking: true, mateText: "말", now: 1 }), null);
  assert.strictEqual(F.captionExpiresIn({ now: 1 }), null);
});

test("자막 타이머: 따로 걸던 setTimeout(CAPTION_*_MS) 없이 그릴 때 한 타이머로 건다", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(!/setTimeout\(renderChrome, F\.CAPTION_(USER|MATE)_MS/.test(src));
  assert.ok(/clearTimeout\(captionTimer\)/.test(src));
});

test("모달 자리: 같은 모달은 틀을 두고 안만 바꾼다(등장 애니메이션을 다시 재생하지 않는다)", () => {
  assert.strictEqual(F.modalStep(null, null), "none");
  assert.strictEqual(F.modalStep(undefined, "rating:q1"), "add");
  assert.strictEqual(F.modalStep("rating:q1", "rating:q1"), "update");
  assert.strictEqual(F.modalStep("advisory:p1", "rating:q1"), "replace");
  assert.strictEqual(F.modalStep("rating:q1", null), "remove");
});

// --- U8 여행 회고(S13) -------------------------------------------------------------

const RATING_Q = {
  question_id: "rating:t1", kind: "rating", target_id: "t1",
  choices: [{ value: "again:tour-c", label: "월정교 · 또 가고 싶어요" }, { value: "good:tour-c", label: "월정교 · 좋았어요" },
    { value: "good:tour-b", label: "대릉원 · 좋았어요" }, { value: "skip", label: "나중에 할게요" }],
};
const RATING_ASK = "여행을 마칠게요. 오늘 들른 곳 중에 어디가 제일 좋았어요?";
const VISITED = { stops: [{ place_id: "tour-a", place: { name: "여미온 황리단길점" } }, { place_id: "tour-b" }, { place_id: "tour-c", place: { name: "월정교" } }] };
const VISITS = [{ place_id: "tour-c", arrive: "2026-12-19T13:00:00+09:00", depart: "2026-12-19T13:40:00+09:00", memory_id: "visit-t1-1" },
  { place_id: "tour-b", arrive: "2026-12-19T14:00:00+09:00", depart: "2026-12-19T14:40:00+09:00", memory_id: "visit-t1-2" }];

test("U8: rating 질문만 회고 모달. kind만 보고 question_id 모양은 보지 않는다", () => {
  assert.strictEqual(F.isRating(RATING_Q), true);
  assert.strictEqual(F.isRating({ question_id: "rating:t9", kind: "other" }), false);
  assert.strictEqual(F.isRating({ question_id: "q-7", kind: "rating" }), true);
  assert.strictEqual(F.isRating(COMPANIONS), false);
  assert.strictEqual(F.isRating(null), false);
  assert.strictEqual(F.ratingView(COMPANIONS, "누구와 가세요?", VISITS), null);
});

test("U8: 제목은 서버 문장, 보기는 서버 choices 그대로(skip은 보조 버튼), 들른 곳은 서버 visits(코스 전체가 아님)", () => {
  const m = F.ratingView(RATING_Q, RATING_ASK, VISITS, { "tour-b": "대릉원" }, VISITED);
  assert.strictEqual(m.key, "rating:rating:t1");
  assert.strictEqual(m.questionId, "rating:t1");
  assert.strictEqual(m.title, RATING_ASK);
  assert.deepStrictEqual(m.options.map((o) => o.value), ["again:tour-c", "good:tour-c", "good:tour-b"]);
  assert.deepStrictEqual(m.later, { value: "skip", label: "나중에 할게요" });
  // 서버 순서(월정교 → 대릉원), 확정 코스에만 있는 여미온 황리단길점은 빠진다
  assert.deepStrictEqual(m.places, ["월정교", "대릉원"]);
  assert.ok(!/\d/.test(JSON.stringify([m.title, m.places, m.hint])));
});

test("U8: 고정 제목이 없다 — 질문 문장이 없으면 빈 제목, visits가 없으면 들른 곳 없음(코스로 대신하지 않는다)", () => {
  assert.strictEqual(F.RATING.title, undefined);
  assert.strictEqual(F.RATING.saved, undefined);
  const bare = F.ratingView({ question_id: "rating:t1", kind: "rating" }, "", null, null, VISITED);
  assert.strictEqual(bare.title, "");
  assert.deepStrictEqual([bare.options, bare.later, bare.places], [[], null, []]);
  // 이름을 모르는 곳은 빼고 보인다
  assert.deepStrictEqual(F.ratingView(RATING_Q, "", [{ place_id: "tour-x" }, VISITS[0]], {}, VISITED).places, ["월정교"]);
});

test("U8: 답한 뒤 — answer.rating일 때만 저장(서버 문장), 건너뛰기·지나간 질문은 그 서버 문장 그대로", () => {
  assert.deepStrictEqual(F.ratingOutcome("rating:t1", { template_id: "answer.rating", text: "기억해 둘게요.", pending_question: null }),
    { kind: "saved", text: "기억해 둘게요." });
  assert.deepStrictEqual(F.ratingOutcome("rating:t1", { template_id: "answer.rating.skip", text: "알겠어요. 다음에 들려주세요." }),
    { kind: "said", text: "알겠어요. 다음에 들려주세요." });
  const late = F.ratingOutcome("rating:t1", { template_id: "answer.expired", text: "그 질문은 이미 지나갔어요." });
  assert.deepStrictEqual(late, { kind: "said", text: "그 질문은 이미 지나갔어요." });
  assert.notStrictEqual(late.text, "기억해 둘게요.");
});

test("U8: 답한 뒤 — 같은 질문이 다시 걸리면 open, 다른 질문·빈 문장이면 닫는다", () => {
  assert.strictEqual(F.ratingOutcome("rating:t1", { template_id: "clarify.rating", text: "다시 말씀해 주세요.", pending_question: RATING_Q }).kind, "open");
  assert.strictEqual(F.ratingOutcome("rating:t1", { template_id: "ask.companions", text: "누구와 가세요?", pending_question: COMPANIONS }).kind, "closed");
  assert.strictEqual(F.ratingOutcome("rating:t1", { template_id: "answer.rating", text: " " }).kind, "closed");
  assert.strictEqual(F.ratingOutcome("rating:t1", null).kind, "closed");
});

test("U8: 버튼 종료 — TripSummary.reply의 문장·질문을 띄우고 읽을 reply로 넘긴다", () => {
  const reply = { text: RATING_ASK, template_id: "ack.end_trip.rating", pending_question: RATING_Q };
  const next = F.afterEnd(null, "", { trip: { id: "t1" }, visits: VISITS, reply });
  assert.deepStrictEqual(next, { question: RATING_Q, ask: RATING_ASK, reply });
  assert.strictEqual(next.reply.speech_id, undefined); // speech_id 없음: 화면이 셸 TTS로 text를 읽는다
});

test("U8: 말 종료 뒤 화면이 보낸 종료(reply 없음, replayed)는 걸린 회고 질문을 지우지 않는다", () => {
  const next = F.afterEnd(RATING_Q, RATING_ASK, { trip: { id: "t1" }, visits: VISITS, reply: null, replayed: true });
  assert.deepStrictEqual(next, { question: RATING_Q, ask: RATING_ASK, reply: null });
  // 회고가 아닌 질문은 끝난 여행의 질문이라 지운다. 질문을 걸지 않은 종료(스위치 꺼짐)도 질문 없음.
  assert.deepStrictEqual(F.afterEnd(COMPANIONS, "누구와 가세요?", { trip: { id: "t1" }, reply: null }), { question: null, ask: "", reply: null });
  assert.deepStrictEqual(F.afterEnd(null, "", { trip: { id: "t1" } }), { question: null, ask: "", reply: null });
});

test("U8: 세션에서 질문만 받으면 제목은 종료 응답이 같은 질문을 물은 문장(다른 질문이면 빈 제목)", () => {
  const summary = { reply: { text: RATING_ASK, pending_question: RATING_Q } };
  assert.strictEqual(F.ratingAsk(RATING_Q, summary), RATING_ASK);
  assert.strictEqual(F.ratingAsk({ question_id: "rating:t2", kind: "rating" }, summary), "");
  assert.strictEqual(F.ratingAsk(RATING_Q, { reply: null }), "");
  assert.strictEqual(F.ratingAsk(RATING_Q, null), "");
});

test("U8: 건너뛰기 보기는 터치 턴 skip으로 가고, 응답 문장(answer.rating.skip)으로 모달이 닫힐 준비를 한다", () => {
  const { talk, turns } = talkSetup({ observed: () => ({ question_id: "rating:t1" }) });
  const m = F.ratingView(RATING_Q, RATING_ASK, VISITS);
  talk.sendChoice(m.later.value, m.later.label, m.questionId);
  assert.strictEqual(turns[0].choice, "skip");
  assert.strictEqual(F.ratingOutcome(m.questionId, { template_id: "answer.rating.skip", text: "알겠어요. 다음에 들려주세요." }).kind, "said");
  talk.dispose();
});

test("U8: 버튼 종료 reply는 talk.announce로 셸 TTS가 text를 직접 읽는다(speech_url 없음)", () => {
  const spoken = [];
  const bridge = { speak: (text, id, opts) => spoken.push([text, id, opts]), cancelSpeech: () => {} };
  const talk = createTalk({ bridge, uuid: () => "u", sessionId: "s", observed: () => ({}), canSend: () => true,
    canSendWords: () => true, postTurn: () => Promise.resolve(), postCancel: () => Promise.resolve(),
    onSent() {}, onReply() {}, onNotice() {}, onChange() {}, speechUrl: (id) => "/v1/speech/" + id });
  const next = F.afterEnd(null, "", { trip: { id: "t1" }, reply: { text: RATING_ASK, pending_question: RATING_Q } });
  talk.announce(next.reply, "end-t1");
  assert.deepStrictEqual(spoken, [[RATING_ASK, "end-t1", undefined]]);
  talk.dispose();
});

test("U8: 말 종료 뒤 회고 질문 소리는 끊기지 않는다(speak 다음 cancelSpeech 없음, 정지는 버튼 종료 경로에서만)", () => {
  const calls = [];
  const bridge = { speak: () => calls.push("speak"), cancelSpeech: () => calls.push("cancelSpeech") };
  const talk = createTalk({ bridge, uuid: () => "u", sessionId: "s", observed: () => ({}), canSend: () => true,
    canSendWords: () => true, postTurn: () => Promise.resolve(), postCancel: () => Promise.resolve(),
    onSent() {}, onReply() {}, onNotice() {}, onChange() {}, speechUrl: (id) => "/v1/speech/" + id });
  talk.announce({ text: RATING_ASK, speech_id: null }, "end-t1"); // 세션 따라가기(showSummary)는 stopSpeech를 부르지 않는다
  assert.deepStrictEqual(calls, ["speak"]);
  talk.dispose();
});

test("U8: 엔딩(S15) 화면에서는 회고 모달을 그리지 않는다", () => {
  assert.strictEqual(F.ratingAllowed("ending"), false);
  assert.strictEqual(F.ratingAllowed("finish"), true);
});

test("U8: 보기 버튼은 터치 턴(choice + observed.question_id)으로 서버 값을 그대로 보낸다(말과 같은 질문)", () => {
  const { talk, turns } = talkSetup({ observed: () => ({ question_id: "rating:t1" }) });
  const m = F.ratingView(RATING_Q, "", VISITS);
  talk.sendChoice(m.options[0].value, m.options[0].label, m.questionId);
  assert.strictEqual(turns[0].choice, "again:tour-c");
  assert.strictEqual(turns[0].input_mode, "touch");
  assert.strictEqual(turns[0].observed.question_id, "rating:t1");
  talk.dispose();
});

// --- U9 ThinQ 모의(S14) --------------------------------------------------------------

test("U9: 명세 문구 그대로, 가전 4종(시연 값), 안내 '시연용 상태예요…'", () => {
  assert.strictEqual(F.THINQ.offer, "집에 도착하기 전에 ThinQ Mate를 불러 볼까요?");
  assert.deepStrictEqual([F.THINQ.call, F.THINQ.skip], ["ThinQ Mate 부르기", "괜찮아요"]);
  const m = F.thinqView(false);
  assert.strictEqual(m.title, "집은 이렇게 지내고 있어요.");
  assert.strictEqual(m.note, "시연용 고정 값이에요(출처 확인 불가). 실제 가전과 연결되어 있지 않아요.");
  assert.deepStrictEqual(m.appliances.map((a) => [a.name, a.detail, a.now]), [
    ["냉장고", "냉장 3° · 냉동 -18°", "정상"], ["세탁기", "표준 코스 12분 남음", "작동 중"],
    ["에어컨", "꺼짐", "대기"], ["공기청정기", "실내 공기 보통", "대기"],
  ]);
  assert.deepStrictEqual(m.idea, { tag: "귀가 연동 구성", text: "거실 공기청정기를 켤까요?", confirm: "응, 부탁해" });
});

test("U9: [응, 부탁해]는 화면 표시만 바꾼다(공기청정기 작동 중, 버튼 없음)", () => {
  const m = F.thinqView(true);
  assert.strictEqual(m.appliances[3].now, "작동 중");
  assert.deepStrictEqual(m.idea, { tag: "귀가 연동 구성", text: "거실 공기청정기를 켰어요", confirm: null });
});

const LEAVE_Q = {
  question_id: "mode_switch:t1", kind: "mode_switch", target_id: "t1",
  choices: [{ value: "keep", label: "유지" }, { value: "end", label: "종료" }],
};

test("U9: 서버 질문이 걸려 있으면 공기청정기 제안 대신 그 질문(서버 문장·보기 그대로)", () => {
  const m = F.thinqView(false, LEAVE_Q, "진행 중인 여행은 그대로 둘까요?");
  assert.strictEqual(m.idea, null); // "응, 부탁해"·"거실 공기청정기를 켤까요?"를 보이지 않는다
  assert.deepStrictEqual(m.asked, {
    questionId: "mode_switch:t1", tag: "메이트 질문", text: "진행 중인 여행은 그대로 둘까요?",
    choices: [{ value: "keep", label: "유지" }, { value: "end", label: "종료" }],
  });
  // 공기청정기를 켠 뒤에 질문이 걸려도 제안·마치기 대신 질문
  assert.strictEqual(F.thinqView(true, LEAVE_Q, "").idea, null);
  // 서버 문장이 없으면 종류별 문장, 모르는 종류는 일반 문장
  assert.strictEqual(F.thinqView(false, LEAVE_Q).asked.text, "진행 중인 여행은 그대로 둘까요?");
  assert.strictEqual(F.thinqView(false, { question_id: "q1", kind: "other", choices: [] }).asked.text, "메이트가 물어본 게 있어요.");
  // 질문이 없으면 그대로 제안
  assert.strictEqual(F.thinqView(false, null).asked, null);
  assert.strictEqual(F.thinqView(false, null).idea.confirm, "응, 부탁해");
});

test("U9: ThinQ 화면 보기 버튼은 서버 값으로 보내고, PUT 응답의 질문도 받는다", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(src.includes("F.thinqView(ui.airOn, ui.question, ui.questionAsk)"));
  assert.ok(src.includes("talk.sendChoice(c.value, c.label, m.asked.questionId)"));
  assert.ok(/L\.knownQuestion\(result && result\.question\)/.test(src));
});

test("U9: ThinQ 화면에 새로 들어올 때마다 공기청정기 표시를 처음으로(머무는 동안은 그대로)", () => {
  assert.strictEqual(F.entersThinq("mates", "thinq"), true);
  assert.strictEqual(F.entersThinq("ending", "thinq"), true);
  assert.strictEqual(F.entersThinq("thinq", "thinq"), false);
  assert.strictEqual(F.entersThinq("thinq", "mates"), false);
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.strictEqual((src.match(/F\.entersThinq\([^)]*\)\) ui\.airOn = false/g) || []).length, 2); // go()와 말로 바뀐 모드
});

test("U9: 말로 부른 ThinQ Mate(모드 thinq)도 버튼처럼 ThinQ 화면, 다른 모드가 되면 S1, 여행 화면은 그대로", () => {
  assert.strictEqual(F.viewForMode("finish", "thinq"), "thinq");
  assert.strictEqual(F.viewForMode("thinqOffer", "thinq"), "thinq");
  assert.strictEqual(F.viewForMode("mates", "thinq"), "thinq");
  assert.strictEqual(F.viewForMode("places", "thinq"), "places");
  assert.strictEqual(F.viewForMode("thinq", "thinq"), "thinq");
  assert.strictEqual(F.viewForMode("thinq", "travel"), "mates");
  assert.strictEqual(F.viewForMode("finish", "travel"), "finish");
});

test("U9: S14 화면은 여행 없이 보이고, 되돌아가기는 제안 → 마무리, ThinQ → S1", () => {
  assert.strictEqual(F.guardView("thinqOffer", false), "thinqOffer");
  assert.strictEqual(F.guardView("thinq", false), "thinq");
  assert.strictEqual(F.backTarget("thinqOffer"), "finish");
  assert.strictEqual(F.backTarget("thinq"), "mates");
});

// --- 시연 시계(itinerary.updated 뒤 다시 읽기) ----------------------------------------------

test("시연 시계: 멈춘 sim은 서버 시각 그대로, 흐르는 sim은 받은 뒤 지난 만큼, real·없음·잘못된 값은 기기 시각", () => {
  const at = Date.parse("2026-12-19T16:00:00+09:00");
  const frozen = { now: "2026-12-19T16:00:00+09:00", basis_clock: "sim", frozen: true, readAt: 1000 };
  assert.deepStrictEqual(F.clockShown(frozen, 99999), { date: new Date(at), sim: true });
  assert.strictEqual(F.clockShown(Object.assign({}, frozen, { frozen: false }), 61000).date.getTime(), at + 60000);
  assert.deepStrictEqual(F.clockShown({ now: frozen.now, basis_clock: "real", frozen: false }, 5), { date: new Date(5), sim: false });
  assert.deepStrictEqual(F.clockShown(null, 7), { date: new Date(7), sim: false });
  assert.deepStrictEqual(F.clockShown({ now: "?", basis_clock: "sim", frozen: true }, 7), { date: new Date(7), sim: false });
});

test("시연 시계: itinerary.updated(같은 버전, 다시 매긴 시각)를 받으면 코스를 바꾸고 시계를 다시 읽는다", () => {
  const L = require("./logic.js");
  const state = L.emptyState();
  state.trip = { id: "t1", status: "active" };
  const course = (eta) => ({ id: "i1", version: 1, status: "confirmed", stops: [], return_eta: eta });
  L.applyItinerary(state, course("2026-12-19T14:20:00+09:00"));
  const event = { type: "itinerary.updated", data: { trip_id: "t1", itinerary: course("2026-12-19T17:20:00+09:00") } };
  assert.strictEqual(L.applyEvent(state, event), true);
  assert.strictEqual(L.clockText(state.itinerary.return_eta), "17:20");
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(/event\.type === "itinerary\.updated"[^\n]*readClock\(\)/.test(src));
  assert.ok(/\/v1\/demo\/clock\?session_id=/.test(src));
});

// --- U4·U5 장소·조건 문구(S4·S6) ------------------------------------------------------

test("U4: 장소 카드 운전 분은 서버 travel_min만(area 영문 값은 안 보임, 없으면 null), 담기 줄은 명세 문구와 서버 상한", () => {
  // Candidate.area는 on_route·near_destination 같은 영문 구분 값이라 보이지 않는다(운전 분만)
  assert.strictEqual(F.placeMeta({ area: "on_route", place: { area: "경주" }, travel_min: 46 }), "46분");
  assert.strictEqual(F.placeMeta({ area: "near_destination", travel_min: null }), null);
  assert.strictEqual(F.placeMeta({ place: {}, travel_min: 46 }), "46분");
  assert.strictEqual(F.placeMeta({ place: {} }), null);
  assert.strictEqual(F.placeMeta(null), null);
  assert.deepStrictEqual(F.pickSummary(0, 4), { count: "0/4곳 담음", hint: "한 곳만 담아도 코스를 만들 수 있어요." });
  assert.strictEqual(F.pickSummary(2, 3).count, "2/3곳 담음");
});

test("U4: 지도 영상 찜 점(찜·영상에서 온 곳)은 hint, 담으면 picked", () => {
  const c = (id, place_id, rank, extra) => Object.assign({ id, place_id, rank, place: { name: id } }, extra);
  const all = [c("c1", "tour-129778", 1, { origin: "saved_exact" }), c("c2", "tour-126134", 2, { place: { name: "c2", data_source: "video" } }),
    c("c3", "tour-2603509", 3, { origin: "recommended" })];
  const kinds = (picked) => MAP.model({ view: "places", candidates: all, all, picked }).pins.map((p) => p.kind);
  assert.deepStrictEqual(kinds([]), ["start", "hint", "hint", "cand"]);
  assert.deepStrictEqual(kinds(["c1"]), ["start", "picked", "hint", "cand"]);
});

test("U4·U5: 화면 문구가 명세와 같다(영상 찜 탭·범례, 조건 화면 제목·버튼)", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  ["\"영상 찜\"", "\"어떤 여행을 떠날까요?\"", "\"맞춤 코스 만들기\"", "\"장소 직접 고르기\"", "\"찜한 장소 먼저 추천\"", "\"추천 장소\""].forEach((text) =>
    assert.ok(src.includes(text), text));
  assert.ok(!src.includes("\"영상 힌트\""));
  assert.ok(!src.includes("저장하고 추천 받기"));
  // 즉흥 여행은 서버 말 규칙(prep_answers "즉흥")과 같아야 해 명세 "축제 여행"으로 바꾸지 않았다(버튼·말 동등성).
  assert.strictEqual(F.MOODS[4][1], "즉흥 여행");
  assert.strictEqual(F.MOODS[4][4], "skip");
});

// --- S7 빠른 순서 비교(계약 1.6 revise fastest) ------------------------------------------------

const stopOf = (id, name, arrive) => ({ place_id: id, arrive, depart: arrive, place: { name } });
const S7_MOVED = {
  id: "p-move", trigger: "user", base_version: 0,
  proposed: { stops: [stopOf("y", "여미온 황리단길점"), stopOf("w", "월정교"), stopOf("d", "대릉원")], return_eta: "2026-12-19T14:53:58+09:00" },
  diff: { removed_place_ids: [], added_place_ids: [], kept_place_ids: ["y", "d", "w"], order_changed: true,
    return_eta_before: "2026-12-19T14:52:57+09:00", return_eta_after: "2026-12-19T14:53:58+09:00", return_delta_min: 2 },
};
const S7_FAST = {
  id: "p-fast", trigger: "user", base_version: 0,
  proposed: { stops: [stopOf("y", "여미온 황리단길점"), stopOf("d", "대릉원"), stopOf("w", "월정교")], return_eta: "2026-12-19T14:52:57+09:00" },
  diff: { removed_place_ids: [], added_place_ids: [], kept_place_ids: ["y", "w", "d"], order_changed: true,
    return_eta_before: "2026-12-19T14:53:58+09:00", return_eta_after: "2026-12-19T14:52:57+09:00", return_delta_min: -2 },
};

test("S7: 순서를 바꾼 초안이면 [빠른 순서 적용하기]와 직접 바꾼 순서만 채운 비교 표(빠른 순서 칸은 비운다)", () => {
  const cmp = F.orderCompare(S7_MOVED, null, {});
  assert.strictEqual(cmp.canFastest, true);
  assert.deepStrictEqual(cmp.mine, { label: "직접 바꾼 순서", names: ["여미온 황리단길점", "월정교", "대릉원"], eta: "2026-12-19T14:53:58+09:00" });
  assert.deepStrictEqual(cmp.fast, { label: "빠른 순서", names: null, eta: null, delta: null }); // 화면이 계산하지 않는다
  assert.strictEqual(F.ORDER.apply, "빠른 순서 적용하기");
});

test("S7: [빠른 순서 적용하기]로 연 초안은 누르기 전 순서 vs 서버 빠른 순서(diff 전후 귀가·분 차이 그대로)", () => {
  const cmp = F.orderCompare(S7_FAST, { to: "p-fast", names: ["여미온 황리단길점", "월정교", "대릉원"] }, {});
  assert.strictEqual(cmp.canFastest, false);
  assert.strictEqual(cmp.applied, true);
  assert.deepStrictEqual(cmp.mine.names, ["여미온 황리단길점", "월정교", "대릉원"]);
  assert.strictEqual(cmp.mine.eta, S7_FAST.diff.return_eta_before);
  assert.deepStrictEqual(cmp.fast, { label: "빠른 순서", names: ["여미온 황리단길점", "대릉원", "월정교"], eta: S7_FAST.diff.return_eta_after, delta: -2 });
  assert.strictEqual(F.deltaText(-2), "2분 빨라요");
  assert.strictEqual(F.deltaText(2), "2분 늦어요");
  assert.strictEqual(F.deltaText(null), null);
});

test("S7: 빠른 순서가 이미 그 순서면(order_changed false) '이미 그 순서예요', 첫 초안·경유 추가 초안·다른 종류에는 표가 없다", () => {
  const same = Object.assign({}, S7_FAST, { diff: Object.assign({}, S7_FAST.diff, { order_changed: false, return_delta_min: 0 }) });
  assert.strictEqual(F.orderCompare(same, { to: "p-fast", names: [] }, {}).same, true);
  assert.strictEqual(F.orderCompare(same, null, {}), null); // 화면이 연 것이 아니면 순서 그대로인 초안에 표를 두지 않는다
  assert.strictEqual(F.orderCompare(Object.assign({}, S7_MOVED, { diff: {} }), null, {}), null);
  const added = Object.assign({}, S7_MOVED, { diff: Object.assign({}, S7_MOVED.diff, { added_place_ids: ["x"] }) });
  assert.strictEqual(F.orderCompare(added, null, {}), null);
  assert.strictEqual(F.orderCompare(Object.assign({}, S7_MOVED, { trigger: "rest" }), null, {}), null);
});

test("S7: [빠른 순서 적용하기]는 서버 revise op fastest(인자 없음)로 보내고 누르기 전 순서를 기억한다", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(src.includes('revise(p, "fastest")'));
  assert.ok(src.includes('if (op !== "fastest") body.place_id = placeId || null;'));
  assert.ok(src.includes("ui.fastFrom = before ? { to: result.proposal.id, names: before } : null;"));
});

// --- S10~S12 귀가 길 카페 -------------------------------------------------------------------

const CAFE_ID = "spec-bomun-lakeside";
const restProposal = (id, wait, eta, late) => ({
  id, trigger: "rest", base_version: 1,
  proposed: { stops: [], return_eta: eta },
  diff: { added_place_ids: [CAFE_ID], removed_place_ids: [], kept_place_ids: [], order_changed: false,
    return_eta_before: "2026-12-19T17:20:00+09:00", return_eta_after: eta },
  detour: { place_id: CAFE_ID, name: "보문호반길", extra_drive_min: 10, return_eta: eta, stay_min: 20, wait_min: wait },
  violations: late ? [{ key: "return_by", state: "violated" }] : [],
});
const P1 = restProposal("p1", 5, "2026-12-19T17:55:00+09:00", false);
const P2 = restProposal("p2", 25, "2026-12-19T18:15:00+09:00", true);
const HOME_IT = {
  version: 1, return_eta: "2026-12-19T17:20:00+09:00", checks: [{ key: "return_by", state: "met" }],
  stops: [stopOf("y", "여미온 황리단길점"), stopOf("d", "대릉원"), stopOf("w", "월정교")],
};
const hm = (iso) => iso.slice(11, 16);
const restModel = (record, proposal, question) => F.restView({ record, proposal, itinerary: HOME_IT, version: 1, here: "월정교", hope: "오후 6시", question, clock: hm });

test("S10: 새 카페 안이면 제안 단계, 칩(확정 경로 v1·월정교에 정차 중·승인 대기)과 [다음에 갈게요]·[얼마나 걸리나?]", () => {
  assert.strictEqual(F.isRest(P1), true);
  assert.strictEqual(F.isRest(S7_MOVED), false);
  const r = F.restTrack(null, P1);
  assert.deepStrictEqual(r, { proposalId: "p1", placeId: CAFE_ID, name: "보문호반길", wait: 5, waitFrom: null, waitTo: null, stage: "offer", pick: null });
  assert.strictEqual(F.restTrack(r, P1), r); // 같은 안은 그대로
  const m = restModel(r, P1);
  assert.strictEqual(m.stage, "offer");
  assert.deepStrictEqual(m.chips, { confirmed: "확정 코스", here: "월정교에 정차 중", pending: true });
  assert.deepStrictEqual(m.cafe, { placeId: CAFE_ID, name: "보문호반길", blurb: "호수가 보이는 카페 거리", kept: false });
  assert.deepStrictEqual(m.actions.map((a) => [a.op, a.label]), [["later", "다음에 갈게요"], ["compare", "얼마나 걸리나?"]]);
});

test("S10: 정차한 곳은 서버 progress(머무는 중이면 그곳, 떠났으면 마지막 방문지), 없으면 null", () => {
  assert.strictEqual(F.restHere(HOME_IT, { stop_index: 3, at_stop: false }), "월정교");
  assert.strictEqual(F.restHere(HOME_IT, { stop_index: 1, at_stop: true }), "대릉원");
  assert.strictEqual(F.restHere(HOME_IT, { stop_index: 0, at_stop: false }), null);
  assert.strictEqual(F.restHere(HOME_IT, null), null);
});

test("S11: 비교 카드는 서버 값 그대로(바로 귀가 = diff 전 17:20, 카페 = 17:55·이동 10·체류 20·대기 5), 버튼 [바로 귀가]·[카페 들르기]", () => {
  const r = Object.assign(F.restTrack(null, P1), { stage: "compare" });
  const m = restModel(r, P1);
  assert.strictEqual(m.direct.eta, "2026-12-19T17:20:00+09:00");
  assert.deepStrictEqual(m.via, { eta: "2026-12-19T17:55:00+09:00", drive: 10, stay: 20, wait: 5, waitUp: false, state: null });
  assert.strictEqual(m.hope, "오후 6시");
  assert.strictEqual(m.banner, null);
  assert.deepStrictEqual(m.actions.map((a) => [a.op, a.label, !!a.primary]), [["later", "바로 귀가", false], ["visit", "카페 들르기", true]]);
});

test("S11: 서버 값이 없으면 비운다(머무는 분 없음 → null, 여유 분·차이 분은 화면이 계산하지 않는다)", () => {
  const p = Object.assign({}, P1, { detour: Object.assign({}, P1.detour, { stay_min: null, wait_min: undefined }) });
  const m = restModel(Object.assign(F.restTrack(null, p), { stage: "compare" }), p);
  assert.strictEqual(m.via.stay, null);
  assert.strictEqual(m.via.wait, null);
  assert.ok(!("slack" in m.via) && !("gap" in m.direct));
});

test("S11: 대기 변동(새 안 25분)은 배너 '카페 대기가 5분에서 25분으로 늘었어요'(시연용 값), 대기 칸 강조, 늦음은 서버 violations, 버튼 교체", () => {
  const r = F.restTrack(F.restTrack(null, P1), P2);
  assert.deepStrictEqual([r.proposalId, r.wait, r.waitFrom, r.waitTo, r.stage], ["p2", 25, 5, 25, "compare"]);
  const m = restModel(r, P2);
  assert.deepStrictEqual(m.banner, { kind: "warn", text: "카페 대기가 5분에서 25분으로 늘었어요", tag: "시연용 값" });
  assert.strictEqual(m.via.eta, "2026-12-19T18:15:00+09:00");
  assert.strictEqual(m.via.waitUp, true);
  assert.strictEqual(m.via.state, "late");
  assert.deepStrictEqual(m.actions.map((a) => [a.op, a.label, !!a.primary]), [["visit", "그래도 들르기", false], ["later", "다음에 갈게요", true]]);
  // 다른 카페의 안은 새 기록
  const other = Object.assign({}, P2, { id: "p3", detour: Object.assign({}, P2.detour, { place_id: "x" }) });
  assert.strictEqual(F.restTrack(r, other).stage, "offer");
});

test("S11·S12: 응답 template_id로 단계를 정한다(비교·카페 강조·남겨 둠·직행), 다른 안의 재확인·모르는 문장은 그대로", () => {
  const r = F.restTrack(null, P1);
  assert.strictEqual(F.restAfterReply(r, { template_id: "rest.compare" }).stage, "compare");
  assert.strictEqual(F.restAfterReply(r, { template_id: "clarify.visit_rest", pending_question: { proposal_id: "p1" } }).pick, "cafe");
  assert.strictEqual(F.restAfterReply(r, { template_id: "ask.confirm_course.return", pending_question: { proposal_id: "p9" } }), r);
  assert.deepStrictEqual([F.restAfterReply(r, { template_id: "rest.later" }).stage, F.restAfterReply(r, { template_id: "rest.later.noq" }).stage], ["later", "later"]);
  assert.strictEqual(F.restAfterReply(r, { template_id: "answer.direct" }).stage, "direct");
  assert.strictEqual(F.restAfterReply(r, { template_id: "ack.approved" }), r);
  assert.strictEqual(F.restAfterReply(null, { template_id: "rest.compare" }), null);
});

const DIRECT_Q = { question_id: "direct:t1", kind: "other", choices: [{ value: "direct", label: "직행 경로 확정" }, { value: "cancel", label: "취소" }] };

test("S12: 남겨 둠 + 직행 확인 질문이면 서버 보기 그대로(값·라벨·순서), 카페 카드는 비활성 '다음에 갈 곳으로 남겨 뒀어요'", () => {
  const r = Object.assign(F.restTrack(null, P2), { stage: "later" });
  const m = restModel(r, null, DIRECT_Q);
  assert.strictEqual(m.via, null);
  assert.strictEqual(m.cafe.kept, true);
  assert.strictEqual(F.REST.kept, "다음에 갈 곳으로 남겨 뒀어요");
  assert.deepStrictEqual(m.question, { questionId: "direct:t1" });
  assert.deepStrictEqual(m.actions.map((a) => [a.op, a.value, a.label]), [["choice", "direct", "직행 경로 확정"], ["choice", "cancel", "취소"]]);
  assert.strictEqual(F.restStays(r), true);
});

test("S12: 직행 확정 뒤 초록 배너는 확정 코스 귀가 예정(서버 17:20), 버튼은 [여행 마치기]", () => {
  const m = restModel(Object.assign(F.restTrack(null, P2), { stage: "direct" }), null, null);
  assert.deepStrictEqual(m.banner, { kind: "ok", text: "바로 귀가로 확정했어요. 17:20에 도착해요.", tag: null });
  assert.strictEqual(m.direct.state, "ok");
  assert.deepStrictEqual(m.actions.map((a) => [a.op, a.label]), [["finish", "여행 마치기"]]);
  assert.strictEqual(F.restStays({ stage: "offer" }), false);
});

test("S12: 직행 확인 보기는 터치 턴(choice + observed.question_id)으로 서버 값을 보낸다", () => {
  const { talk, turns } = talkSetup({ observed: () => ({ question_id: "direct:t1" }) });
  talk.sendChoice("direct", "직행 경로 확정", "direct:t1");
  assert.deepStrictEqual([turns[0].input_mode, turns[0].choice, turns[0].observed.question_id], ["touch", "direct", "direct:t1"]);
  talk.dispose();
});

test("버튼·말 동등: [얼마나 걸리나?]는 서버 말 규칙이 읽는 문장을 텍스트 턴으로 보낸다", () => {
  const fs = require("node:fs"), path = require("node:path");
  const server = (f) => fs.readFileSync(path.join(__dirname, "..", "..", "server", "nlu", f), "utf8");
  // 비교 읽기: 서버는 조각을 조합해 문장을 만든다(spec_phrases.COMPARE = _each(...)). 버튼 문장 = 조각을 이은 것, 각 조각이 서버에 있어야 한다.
  const comparePieces = ["들렀을 때랑 ", "바로 갈 때 ", "얼마나 차이 나"];
  assert.strictEqual(comparePieces.join(""), F.REST.sayCompare.replace(/,/g, "").replace(/\?/g, ""));
  for (const piece of comparePieces) assert.ok(server("spec_phrases.py").includes('"' + piece + '"'), piece);
  const { talk, turns } = talkSetup();
  talk.sendText(F.REST.sayCompare);
  assert.deepStrictEqual([turns[0].input_mode, turns[0].text], ["text", "들렀을 때랑 바로 갈 때, 얼마나 차이 나?"]);
  talk.dispose();
  const src = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.ok(src.includes('if (a.op === "visit") return decide(p, "approve");')); // 들르기 = 승인 게이트
});

// --- S12 [다음에 갈게요] = 거절 + DecisionResult.reply(계약 1.6.1) ------------------------------------

const LATER_REPLY = {
  template_id: "rest.later", values: { place: "보문호반길" }, speak: true, speech_id: "sp-later",
  text: "보문호반길은 다음에 갈 곳으로 남겨 둘게요. 바로 돌아갈까요?", pending_question: DIRECT_Q,
};

/** travel.js decide의 거절 뒤처럼: F.laterReply가 준 reply를 talk.announce로 읽고, onReply가 카페 기록·질문을 정한다. */
function laterScreen(result, record) {
  const screen = { rest: record, question: null, captions: [] };
  const { talk, spoken } = talkSetup({
    onReply: (reply) => {
      screen.rest = F.restAfterReply(screen.rest, reply);
      screen.question = reply.pending_question || null;
      screen.captions.push(reply.text);
    },
  });
  const later = F.laterReply(result);
  if (later) talk.announce(later, "later-p2");
  else screen.rest = null; // 일반 거절: 카페 기록을 지우고 확정 코스로
  talk.dispose();
  return Object.assign(screen, { later, spoken });
}

test("S12: 버튼 [다음에 갈게요]는 글 턴이 아니라 거절(decide reject)이고, 말 문장 F.REST.sayLater는 더 없다", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  const body = src.slice(src.indexOf("function restLater(p) {"), src.indexOf("function restCompare()"));
  assert.ok(body.includes('decide(p, "reject");') && !body.includes("sendText"));
  assert.ok(src.includes("var later = F.isRest(proposal) ? F.laterReply(result) : null;"));
  assert.ok(src.includes('if (later) { talk.stopSpeech(); talk.announce(later, "later-" + proposal.id); }'));
  assert.strictEqual(F.REST.sayLater, undefined);
});

test("S12: 거절 응답에 reply가 있으면 말과 같은 문장을 자막·서버 소리로 읽고, 남겨 둠 단계에 직행 확인 보기를 그린다", () => {
  const record = F.restTrack(null, P2);
  const screen = laterScreen({ proposal: Object.assign({}, P2, { status: "rejected" }), reply: LATER_REPLY }, record);
  assert.strictEqual(screen.later, LATER_REPLY);
  assert.deepStrictEqual(screen.captions, [LATER_REPLY.text]);
  assert.deepStrictEqual(screen.spoken, [{ text: LATER_REPLY.text, id: "later-p2", options: { speech_url: "http://api/v1/speech/sp-later" } }]);
  assert.strictEqual(screen.rest.stage, "later");
  assert.strictEqual(F.restStays(screen.rest), true); // 카페 안이 닫혀도 카페 화면에 머문다
  const m = restModel(screen.rest, null, screen.question);
  assert.strictEqual(m.cafe.kept, true);
  assert.deepStrictEqual(m.question, { questionId: "direct:t1" });
  assert.deepStrictEqual(m.actions.map((a) => [a.op, a.value, a.label]), [["choice", "direct", "직행 경로 확정"], ["choice", "cancel", "취소"]]);
});

test("S12: 거절 응답의 reply는 읽던 소리를 먼저 멈추고(stopSpeech) 읽는다: 멈추지 않으면 announce가 읽지 않고 건너뛴다", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  const at = src.indexOf("var later = F.isRest(proposal) ? F.laterReply(result) : null;");
  const branch = src.slice(at, src.indexOf("else if (F.isRest(proposal))", at));
  assert.ok(at > 0 && branch.indexOf("talk.stopSpeech();") > 0);
  assert.ok(branch.indexOf("talk.stopSpeech();") < branch.indexOf("talk.announce(later"), "stopSpeech가 announce보다 먼저");
  // 카페 안내(proposal.open announce)를 읽는 중에 버튼을 누른 경우
  const OFFER = { text: "귀가 길에 카페가 있어요. 들를까요?", speech_id: null };
  const skipped = talkSetup();
  skipped.talk.announce(OFFER, "announce-p2");
  skipped.talk.announce(LATER_REPLY, "later-p2"); // 멈추지 않으면: 읽는 중이라 건너뛴다
  assert.deepStrictEqual(skipped.spoken.map((x) => x.id), ["announce-p2"]);
  skipped.talk.dispose();
  const { talk, spoken } = talkSetup();
  talk.announce(OFFER, "announce-p2");
  talk.stopSpeech();
  talk.announce(LATER_REPLY, "later-p2");
  assert.deepStrictEqual(spoken.map((x) => x.id), ["announce-p2", "later-p2"]);
  talk.dispose();
});

test("S12: reply.speech_id가 없으면 글만 넘겨 단말 음성으로 읽고, 질문 없는 문장(rest.later.noq)은 보기 없이 남겨 둠", () => {
  const noq = Object.assign({}, LATER_REPLY, { template_id: "rest.later.noq", speech_id: null,
    text: "보문호반길은 다음에 갈 곳으로 남겨 둘게요.", pending_question: null });
  const screen = laterScreen({ proposal: P2, reply: noq }, F.restTrack(null, P2));
  assert.deepStrictEqual(screen.spoken, [{ text: noq.text, id: "later-p2", options: undefined }]);
  assert.strictEqual(screen.rest.stage, "later");
  assert.strictEqual(screen.question, null);
  assert.ok(restModel(screen.rest, null, null).actions.every((a) => a.op !== "choice"));
});

test("S12: 거절 응답에 reply가 없으면(null·글 없음) 일반 거절: 읽지 않고 카페 기록을 지운다", () => {
  for (const result of [{ proposal: P2, reply: null }, { proposal: P2 }, { proposal: P2, reply: { text: "" } }, null]) {
    const screen = laterScreen(result, F.restTrack(null, P2));
    assert.deepStrictEqual([screen.later, screen.rest, screen.spoken, screen.captions], [null, null, [], []]);
  }
});

test("S12: 카페 안의 거절 이벤트는 장소 화면으로 보내지 않고, 승인되면 카페 기록을 지운다", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(src.includes("var restClosed = !!ui.rest && ui.rest.proposalId === event.data.proposal_id;"));
  assert.ok(src.includes('!state.proposals.length && !restClosed) ui.view = state.itinerary ? "course" : "places";'));
});

test("S10: 지도는 확정 코스 실선 + 열린 카페 안이면 마지막 방문지 → 카페 → 출발지 점선, 남겨 둔 카페는 흐린 핀", () => {
  const M = require("./map.js");
  const open = M.model({ view: "rest", stops: HOME_IT.stops.map((s, i) => Object.assign({}, s, { place_id: ["tour-2904241", "tour-1492402", "tour-2603509"][i] })),
    detour: { place_id: CAFE_ID, name: "보문호반길" }, detourOpen: true });
  assert.ok(open.route && !open.draft);
  assert.deepStrictEqual(open.detour, [M.PLACES["tour-2603509"], M.PLACES[CAFE_ID], M.START.xy]);
  assert.strictEqual(open.pins[open.pins.length - 1].kind, "detour");
  const kept = M.model({ view: "rest", stops: [{ place_id: "tour-2603509", place: { name: "월정교" } }], detour: { place_id: CAFE_ID, name: "보문호반길" }, detourOpen: false });
  assert.strictEqual(kept.detour, null);
  assert.strictEqual(kept.pins[kept.pins.length - 1].kind, "kept");
});

test("S10: 지도 카페 핀 이름(보문호반길)은 위·아래가 다른 핀으로 막혀도 옆에 붙여 늘 보인다(방문지 이름은 막히면 뺀다)", () => {
  const M = require("./map.js");
  const open = M.model({ view: "rest", stops: [{ place_id: "tour-2603509", place: { name: "월정교" } }], detour: { place_id: CAFE_ID, name: "보문호반길" }, detourOpen: true });
  assert.strictEqual(open.pins[open.pins.length - 1].name, "보문호반길"); // 이름은 서버 detour.name 그대로
  // 카페(200,200) 바로 위·아래에 방문지 핀이 있어 위·아래 자리가 막힌다
  const placed = M.placeNames([["첨성대", 200, 172, false], ["대릉원", 200, 229, false], ["보문호반길", 200, 200, true]]);
  assert.deepStrictEqual(placed[0], ["보문호반길", 274, 200]); // 카페가 먼저, 오른쪽에
  assert.ok(placed.every((n) => n[0] !== "보문호반길" || n === placed[0]));
  // 막히지 않으면 지금처럼 위에, 이름 없는 핀은 뺀다
  assert.deepStrictEqual(M.placeNames([["보문호반길", 100, 100, true], ["", 300, 300, false], ["월정교", 400, 400, false]]),
    [["보문호반길", 100, 72], ["월정교", 400, 372]]);
  // 사방이 막혀도 카페 이름은 위에 쓴다
  const crowd = [[0, -28], [0, 29], [74, 0], [-74, 0]].map((d, i) => ["s" + i, 200 + d[0], 200 + d[1], false]);
  assert.deepStrictEqual(M.placeNames(crowd.concat([["보문호반길", 200, 200, true]]))[0], ["보문호반길", 200, 172]);
});

test("S11: 대기 변동 화면에서 카드가 눌리지 않아 [승인 대기]가 아래 테두리에 붙지 않는다(카드 min-height:0 없음, 안의 칸은 줄지 않음)", () => {
  const css = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.css"), "utf8");
  const rule = css.match(/\.dm-option\{[^}]*\}/)[0];
  assert.ok(!/min-height:0/.test(rule), rule);
  assert.ok(css.includes("#lg-mate-gyeongju .dm-option>*{flex-shrink:0}"));
  assert.ok(css.includes("#lg-mate-gyeongju .dm-pair{display:grid;grid-template-columns:1fr 1fr;grid-auto-rows:auto;align-content:start;gap:14px;min-height:0;overflow:auto}")); // 넘치면 스크롤
});

test("S10: 시계 주입 등으로 앞 카페 안이 stale로 닫힌 뒤 같은 카페의 새 안이 열리면 앞 기록을 지우고 제안 카드부터", () => {
  const compared = Object.assign(F.restTrack(null, P1), { stage: "compare", pick: "cafe" });
  const again = restProposal("p5", 5, "2026-12-19T18:05:00+09:00", false);
  // 새 안의 proposal.open(알림 없음 또는 rest.offer.announce) → 기록을 지운다 → 그리면 제안 단계
  assert.strictEqual(F.restOpened(compared, again, null), null);
  assert.strictEqual(F.restOpened(compared, again, { template_id: "rest.offer.announce" }), null);
  const fresh = F.restTrack(F.restOpened(compared, again, null), again);
  assert.deepStrictEqual([fresh.proposalId, fresh.stage, fresh.pick, fresh.waitFrom], ["p5", "offer", null, null]);
  assert.strictEqual(restModel(fresh, again).stage, "offer");
  // 이벤트보다 먼저 그려 앞 기록을 이어 받았어도(carried) 이벤트가 오면 지운다
  const carried = F.restTrack(compared, again);
  assert.strictEqual(carried.carried, true);
  assert.strictEqual(F.restOpened(carried, again, null), null);
  // 그 안을 처음부터 그린 기록(이어 받지 않음)은 그대로
  const own = F.restTrack(null, again);
  assert.strictEqual(F.restOpened(own, again, null), own);
  // 카페 안이 아니거나 기록이 없으면 그대로
  assert.strictEqual(F.restOpened(compared, S7_MOVED, null), compared);
  assert.strictEqual(F.restOpened(null, again, null), null);
});

test("S11: 서버가 대기 변동 알림(rest.wait_changed)을 실은 새 안만 앞 기록을 이어 가 배너를 보인다", () => {
  const r = F.restTrack(null, P1);
  const kept = F.restOpened(r, P2, { template_id: "rest.wait_changed" });
  assert.strictEqual(kept, r);
  const next = F.restTrack(kept, P2);
  assert.deepStrictEqual([next.waitFrom, next.waitTo, next.stage], [5, 25, "compare"]);
  assert.strictEqual(F.restOpened(next, P2, { template_id: "rest.wait_changed" }), next); // 이어 받은 기록도 그대로
  assert.strictEqual(restModel(next, P2).banner.text, "카페 대기가 5분에서 25분으로 늘었어요");
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(src.includes("ui.rest = F.restOpened(ui.rest, event.data.proposal, event.data.announce);"));
  const server = require("node:fs").readFileSync(require("node:path").join(__dirname, "..", "..", "server", "app", "core.py"), "utf8");
  assert.ok(server.includes('REST_WAIT_CHANGED = "rest.wait_changed"'));
});

// --- 마무리 화면·저장 ---------------------------------------------------------------------

test("마무리: 명세 시연에서 서버 visits가 모두 확정 코스 안이면 서버 목록, 이름만(도착 시각 없음)", () => {
  const visits = [{ place_id: "y", arrive: "a" }, { place_id: "w", arrive: "b" }];
  const shown = F.finishVisits({ visits }, HOME_IT, true);
  assert.strictEqual(shown.times, false);
  assert.deepStrictEqual(shown.visits.map((v) => [v.place_id, v.place.name]), [["y", "여미온 황리단길점"], ["w", "월정교"]]);
});

test("마무리: 코스 밖 곳이 있거나 visits가 비면 확정 코스 목록, 확정 대본(spec 아님)은 지금처럼 도착 시각까지", () => {
  const outside = F.finishVisits({ visits: [{ place_id: "y" }, { place_id: "zzz" }] }, HOME_IT, true);
  assert.deepStrictEqual(outside.visits.map((v) => v.place_id), ["y", "d", "w"]);
  assert.strictEqual(outside.times, false);
  assert.deepStrictEqual(F.finishVisits({ visits: [] }, HOME_IT, true).visits.map((v) => v.place_id), ["y", "d", "w"]);
  const script = F.finishVisits({ visits: [{ place_id: "y" }] }, HOME_IT, false);
  assert.deepStrictEqual([script.times, script.visits.length], [true, 3]);
});

test("새로 고침: 질문 문장(questionAsk)·카페 기록·빠른 순서 기록을 저장하고 처음 값으로 읽는다", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(src.includes("questionAsk: ui.questionAsk, rest: ui.rest, fastFrom: ui.fastFrom"));
  assert.ok(src.includes('questionAsk: saved.questionAsk || ""'));
  assert.ok(src.includes("rest: saved.rest || null"));
  assert.ok(src.includes("fastFrom: saved.fastFrom || null"));
});

test("귀가 여유(slack_min): met·양수 'N분 여유', met·0은 글 없음, violated·0은 '늦어요'만, 음수는 'N분 늦어요', null은 그리지 않음", () => {
  const chk = (state, slack_min) => [{ key: "return_by", state, slack_min }];
  assert.strictEqual(F.slackText(chk("met", 5)), "5분 여유");
  assert.strictEqual(F.slackText(chk("met", 40)), "40분 여유");
  assert.strictEqual(F.slackText(chk("met", 0)), null);
  assert.strictEqual(F.slackText(chk("violated", 0)), "늦어요");
  assert.strictEqual(F.slackText(chk("violated", -15)), "15분 늦어요");
  assert.strictEqual(F.slackText(chk("violated", null)), null);
  assert.strictEqual(F.slackText(chk("met", null)), null);
  assert.strictEqual(F.slackText([{ key: "return_by", state: "met" }]), null);
  assert.strictEqual(F.slackText([{ key: "arrive_by", state: "violated", slack_min: -3 }]), null);
  assert.strictEqual(F.slackText(undefined), null);
});

test("S10: 안이 열린 비교 화면에 직행 40분 여유·카페 5분 여유·대기 25분 -15 '15분 늦어요'가 모두 실린다(proposed.checks 실제 모양)", () => {
  const it = Object.assign({}, HOME_IT, { checks: [{ key: "return_by", state: "met", slack_min: 40 }] });
  const withChecks = (p, checks, viol) => Object.assign({}, p, { proposed: Object.assign({}, p.proposed, { checks }), violations: viol || [] });
  const view = (p, itin) => F.restView({ record: Object.assign(F.restTrack(null, p), { stage: "compare" }), proposal: p, itinerary: itin || it, version: 1, here: "월정교", hope: "오후 6시", question: null, clock: hm });
  // 카페 5분 여유: 어긴 것이 없어 violations는 비어 있고, 판정은 proposed.checks에만 있다
  const cafe = view(withChecks(P1, [{ key: "return_by", state: "met", slack_min: 5 }]));
  assert.strictEqual(cafe.via.note, "5분 여유");
  assert.strictEqual(cafe.via.state, "ok");
  assert.strictEqual(cafe.direct.note, "40분 여유");
  assert.strictEqual(cafe.direct.state, "ok");
  // 대기 25분: 15분 늦음
  const late = view(withChecks(P2, [{ key: "return_by", state: "violated", slack_min: -15 }], [{ key: "return_by", state: "violated", slack_min: -15 }]));
  assert.strictEqual(late.via.note, "15분 늦어요");
  assert.strictEqual(late.via.state, "late");
  assert.strictEqual(late.direct.note, "40분 여유");
  // 안이 없는 화면(직행 확정 등)은 그대로 확정 코스 판정
  const direct = F.restView({ record: F.restTrack(null, P2), proposal: null, itinerary: it, version: 1, here: "월정교", hope: "오후 6시", question: null, clock: hm });
  assert.strictEqual(direct.direct.note, "40분 여유");
});

test("S10: proposed.checks가 없으면 카페 판정은 violations 그대로, 어긴 것도 없으면 비운다", () => {
  const it = Object.assign({}, HOME_IT, { checks: [{ key: "return_by", state: "met", slack_min: 40 }] });
  const view = (p) => F.restView({ record: Object.assign(F.restTrack(null, p), { stage: "compare" }), proposal: p, itinerary: it, version: 1, here: "월정교", hope: "오후 6시", question: null, clock: hm });
  const late = view(Object.assign({}, P2, { violations: [{ key: "return_by", state: "violated", slack_min: -15 }] }));
  assert.strictEqual(late.via.note, "15분 늦어요");
  assert.strictEqual(late.via.state, "late");
  const none = view(P1);
  assert.strictEqual(none.via.note, undefined);
  assert.strictEqual(none.via.state, null);
});

test("S10: 바로 귀가 판정은 안이 비교하는 바로 그 확정 코스일 때만 읽는다(버전·귀가 시각이 다르면 비운다)", () => {
  const it = Object.assign({}, HOME_IT, { checks: [{ key: "return_by", state: "met", slack_min: 40 }] });
  const view = (p, itin, version) => F.restView({ record: Object.assign(F.restTrack(null, p), { stage: "compare" }), proposal: p, itinerary: itin, version, here: "월정교", hope: "오후 6시", question: null, clock: hm });
  const same = view(P1, it, 1);
  assert.deepStrictEqual([same.direct.state, same.direct.note], ["ok", "40분 여유"]);
  const otherVersion = view(P1, it, 2); // 화면의 확정 버전과 안의 base_version이 다름
  assert.deepStrictEqual([otherVersion.direct.state, otherVersion.direct.note], [null, undefined]);
  const otherEta = view(P1, Object.assign({}, it, { return_eta: "2026-12-19T17:30:00+09:00" }), 1); // 확정 귀가 시각이 diff 전 값과 다름
  assert.deepStrictEqual([otherEta.direct.state, otherEta.direct.note], [null, undefined]);
});

// --- 기분 카드 사진·안내 다시 켜기 아이콘 ----------------------------------

test("기분 카드 5장은 사진 경로를 갖고 파일이 실제로 있다", () => {
  const fs = require("node:fs"), path = require("node:path");
  assert.strictEqual(F.MOODS.length, 5);
  for (const r of F.MOODS) {
    assert.strictEqual(F.moodPhoto(r[0]), "assets/moods/" + r[0] + ".jpg");
    const f = path.join(__dirname, F.moodPhoto(r[0]));
    assert.ok(fs.existsSync(f), f);
    assert.ok(fs.statSync(f).size <= 150 * 1024, r[0] + " 150KB 이하");
  }
  assert.strictEqual(F.moodPhoto("nope"), null);
});

test("기분 카드는 사진을 못 읽으면 사진을 떼고 그라데이션 그림만 남긴다", () => {
  const fs = require("node:fs"), path = require("node:path");
  const view = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.match(view, /class: "tm-mood-photo", src: F\.moodPhoto\(r\[0\]\)[^\n]*onerror: function \(\) \{ this\.remove\(\); \}/);
  assert.match(view, /class: "tm-mood-art"/);
  const css = fs.readFileSync(path.join(__dirname, "travel.css"), "utf8");
  assert.match(css, /\.tm-mood-art\{[^}]*linear-gradient/);
  assert.match(css, /\.gm-mood::after\{[^}]*linear-gradient\(transparent,rgba\(12,8,22,\.9\)\)/);
});

test("안내 다시 켜기 단추는 중지와 다른 아이콘(play)이다", () => {
  const view = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(view.includes('replaceChildren(icon(ui.sound ? "volume-x" : "play"))'));
  assert.ok(view.includes('ui.sound ? "안내 멈춤" : "안내 다시 켜기"'));
  assert.match(require("node:fs").readFileSync(require("node:path").join(__dirname, "icons.js"), "utf8"), /"play":\[/);
});


// --- 화면 QA 반영: 오류 배너 닫기·자동 해제, 재연결 간격, 눌러도 반응 없던 곳의 안내 ------------------------------------

const L = require("./logic.js");
const fs = require("node:fs");
const path = require("node:path");

/** 가짜 타이머: now를 직접 흘려 보낸다. */
function fakeTimers() {
  let now = 0, next = 1;
  const jobs = new Map();
  return {
    set(fn, ms) { const id = next++; jobs.set(id, { at: now + ms, fn }); return id; },
    clear(id) { jobs.delete(id); },
    advance(ms) {
      now += ms;
      [...jobs.entries()].filter(([, j]) => j.at <= now).sort((a, b) => a[1].at - b[1].at)
        .forEach(([id, j]) => { jobs.delete(id); j.fn(); });
    },
    pending: () => jobs.size,
  };
}

test("오류 배너: 8초 뒤 저절로 사라진다", () => {
  const timers = fakeTimers(), seen = [];
  const notice = L.createNotice((text) => seen.push(text), timers);
  notice.show("서버에 연결할 수 없어요.");
  assert.deepStrictEqual(seen, ["서버에 연결할 수 없어요."]);
  timers.advance(L.NOTICE_MS - 1);
  assert.strictEqual(notice.text(), "서버에 연결할 수 없어요.");
  timers.advance(1);
  assert.strictEqual(notice.text(), "");
  assert.deepStrictEqual(seen, ["서버에 연결할 수 없어요.", ""]);
  assert.strictEqual(L.NOTICE_MS, 8000);
});

test("오류 배너: 닫기 버튼(hide)은 바로 지우고 타이머도 치운다", () => {
  const timers = fakeTimers(), seen = [];
  const notice = L.createNotice((text) => seen.push(text), timers);
  notice.show("서버에 연결할 수 없어요.");
  notice.hide();
  assert.strictEqual(notice.text(), "");
  assert.strictEqual(timers.pending(), 0);
  timers.advance(60000);
  assert.deepStrictEqual(seen, ["서버에 연결할 수 없어요.", ""]);
});

test("오류 배너: 닫은 뒤 같은 오류가 이어지면 다시 뜨고, 뜬 동안 같은 오류가 또 오면 시간을 새로 센다", () => {
  const timers = fakeTimers(), seen = [];
  const notice = L.createNotice((text) => seen.push(text), timers);
  notice.show("서버에 연결할 수 없어요.");
  notice.hide();
  notice.show("서버에 연결할 수 없어요.");
  assert.strictEqual(notice.text(), "서버에 연결할 수 없어요.");
  timers.advance(5000);
  notice.show("서버에 연결할 수 없어요."); // 같은 오류가 이어짐
  timers.advance(5000);
  assert.strictEqual(notice.text(), "서버에 연결할 수 없어요."); // 처음부터 8초를 다시 센다
  timers.advance(3000);
  assert.strictEqual(notice.text(), "");
  assert.strictEqual(timers.pending(), 0);
});

test("오류 배너: 빈 글을 보내면(성공한 뒤 지우기) 배너와 타이머가 사라진다", () => {
  const timers = fakeTimers();
  const notice = L.createNotice(() => {}, timers);
  notice.show("조건에 맞는 곳이 없어요.");
  notice.show("");
  assert.strictEqual(notice.text(), "");
  assert.strictEqual(timers.pending(), 0);
});

test("재연결 간격: 1→2→4→5초(상한)로 늘고, 연결되면(실패 0회) 처음부터", () => {
  assert.deepStrictEqual([0, 1, 2, 3, 4, 5, 6, 50].map(L.reconnectDelay),
    [1000, 2000, 4000, 5000, 5000, 5000, 5000, 5000]);
  assert.strictEqual(L.reconnectDelay(0), L.RECONNECT_FIRST_MS);
  assert.strictEqual(L.reconnectDelay(99), L.RECONNECT_MAX_MS);
  assert.strictEqual(L.RECONNECT_MAX_MS, 5000); // 서버를 다시 띄운 뒤 최대 5초만 기다린다(예전 상한과 같다)
  assert.strictEqual(L.reconnectDelay(-3), 1000);
  assert.strictEqual(L.reconnectDelay(undefined), 1000);
});

test("재연결 간격: 서버를 다시 띄운 직후 기다리는 시간은 상한 5초 안이다", () => {
  for (let failures = 0; failures < 40; failures += 1) assert.ok(L.reconnectDelay(failures) <= 5000);
});

test("서버가 있어야 하는 버튼: 연결이 안 됐으면 이유를 알리고, 연결됐으면 그대로 진행한다", () => {
  assert.strictEqual(L.serverNeededNotice("closed"), "서버에 연결되면 쓸 수 있어요.");
  assert.strictEqual(L.serverNeededNotice("connecting"), "서버에 연결되면 쓸 수 있어요.");
  assert.strictEqual(L.serverNeededNotice("open"), null);
});

test("아직 화면이 없는 메뉴: 준비 중이라고 알린다", () => {
  assert.strictEqual(L.notReadyNotice(), "아직 준비 중이에요.");
  for (const rail of ["care", "media", "settings"]) assert.strictEqual(F.railChoice(rail, true, true), null);
  assert.deepStrictEqual(F.railChoice("saved", true, false), { mode: "travel", then: "saved" }); // 저장 장소 = 영상 찜 장소
  assert.strictEqual(F.railChoice("saved", false, false), null);
  assert.strictEqual(F.railChoice("map", true, false), null);
  assert.notStrictEqual(F.railChoice("home", false, false), null); // 동작하던 메뉴는 그대로
  assert.notStrictEqual(F.railChoice("plan", false, false), null);
  assert.notStrictEqual(F.railChoice("map", true, true), null);
});

test("왼쪽 [지도] 메뉴: 확정 코스가 없으면 코스를 확정하라고 알리고, 그 밖의 빈 메뉴는 준비 중이다", () => {
  assert.strictEqual(F.railChoice("map", true, false), null);
  assert.strictEqual(L.railNotice("map", true), "코스를 확정하면 볼 수 있어요.");
  assert.strictEqual(L.railNotice("map", false), "여행을 시작하고 코스를 확정하면 볼 수 있어요.");
  for (const rail of ["care", "media", "settings"]) assert.strictEqual(L.railNotice(rail, true), "아직 준비 중이에요.");
  assert.strictEqual(L.railNotice("saved", false), "여행을 시작하면 저장 장소를 볼 수 있어요.");
  assert.notStrictEqual(L.railNotice("map", true), L.serverNeededNotice("closed")); // 서버 필요 안내와 겹치지 않는다
  assert.notStrictEqual(F.railChoice("map", true, true), null); // 확정 코스가 있으면 그대로 지도로 간다
});

test("글 입력칸: 말·글을 보낼 수 없으면 '버튼으로만 사용 중', 동의하면 예전 문구", () => {
  assert.strictEqual(L.wordsPlaceholder("agreed"), "글로 말하기 (예: 혼자 가요)");
  assert.strictEqual(L.wordsPlaceholder("declined"), "버튼으로만 사용 중");
  assert.strictEqual(L.wordsPlaceholder(null), "버튼으로만 사용 중");
});

test("화면 연결: 닫기 버튼·재연결 간격·준비 중 안내가 travel.html/travel.js에 이어져 있다", () => {
  const html = fs.readFileSync(path.join(__dirname, "travel.html"), "utf8");
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.match(html, /id="bannerClose"/);
  assert.match(html, /id="bannerText"/);
  assert.ok(html.indexOf('id="bannerClose"') > html.indexOf('id="banner"'));
  assert.match(code, /L\.reconnectDelay\(failures\)/);
  assert.match(code, /L\.createNotice\(/);
  assert.match(code, /\$\("bannerClose"\)\.onclick/);
  assert.match(code, /L\.wordsPlaceholder\(consent\)/);
  assert.match(code, /if \(!choice\) \{ banner\(L\.railNotice\(rail, active\(\)\)\); return; \}/);
  assert.match(code, /function startTravel\(byVoice\) \{\s+if \(needsServer\(\)\) return;/);
  assert.match(code, /function openPlan\(\) \{\s+if \(needsServer\(\)\) return;/);
  assert.doesNotMatch(code, /retryMs/); // 옛 고정 5초 상한이 남지 않았다
});

test("화면 QA 2차: 장소 검색 칸은 준비 중 안내를 띄우고, 코스 화면 말풍선은 캐릭터 위에 놓인다", () => {
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  const css = fs.readFileSync(path.join(__dirname, "travel.css"), "utf8");
  assert.match(code, /h\("span", \{\}, "목적지나 경유지 검색"\)\], "목적지나 경유지 검색", function \(\) \{ banner\(F\.SEARCH_NOT_READY\); \}\)/);
  assert.match(css, /\[data-view=course\] \.gm-bubble\{right:0;left:auto;bottom:calc\(100% \+ 8px\)/);
});

test("[ui][ux] 꺼진 것 표시·확인 창·이름·후보 안내", () => {
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  const css = fs.readFileSync(path.join(__dirname, "travel.css"), "utf8");
  const html = fs.readFileSync(path.join(__dirname, "travel.html"), "utf8");
  // 1. 버튼 모드의 꺼진 마이크: 흐리게(data-off) + 눌러도 이유 안내
  assert.strictEqual(F.BUTTON_ONLY_NOTICE, "지금은 버튼으로만 쓰고 있어요.");
  assert.match(code, /if \(!canSendWords\(\)\) \{ banner\(F\.BUTTON_ONLY_NOTICE\); return; \}/);
  assert.ok(!/\$\("mic"\)\.disabled = \$\("driveMic"\)\.disabled/.test(code));
  assert.match(css, /\.gm-mic,\.gm-drive__btn\)\[data-off="1"\]\{opacity:\.45/);
  // 2. 경유지 추가·검색 꺼짐 이유
  assert.strictEqual(F.addStopOffReason(false, true, 4), "경유지는 최대 4곳까지 넣을 수 있어요.");
  assert.strictEqual(F.addStopOffReason(false, false, 1), "지금 넣을 수 있는 경유 후보가 없어요.");
  assert.strictEqual(F.addStopOffReason(false, false, 3), "지금 조건으로는 더 넣을 곳이 없어요. 한 곳을 빼면 다시 찾아볼게요.");
  assert.strictEqual(F.addStopOffReason(true, false, 1), "");
  assert.strictEqual(F.addStopOffReason(false, true, 1), "");
  assert.match(F.SEARCH_NOT_READY, /준비 중/);
  assert.match(css, /\.gm-searchfield::after\{content:"준비 중"/);
  // 3. 잠긴 스위치: 자물쇠·흐림·설명
  assert.match(code, /gm-switch gm-switch--locked/);
  assert.match(code, /icon\("lock"\)/);
  assert.match(css, /\.gm-switch--locked\{opacity:\.7;cursor:not-allowed\}/);
  assert.strictEqual(F.ALWAYS_ON_NOTE, "항상 켜져 있어요. 끌 수 없어요.");
  // 4. 브라우저 confirm 창을 쓰지 않는다(차량 화면 안 확인 창)
  assert.ok(!/window\.confirm/.test(code));
  assert.match(code, /askConfirm\(\{ key: "end"/);
  assert.match(code, /askConfirm\(\{ key: "restart"/);
  // 5. 이름: 화면 문구에 "씽큐 메이트"가 없다(주석과 말로 부르는 예시 제외)
  const strip = (s) => s.replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
  [code, fs.readFileSync(path.join(__dirname, "flow.js"), "utf8"), html].forEach((src) => assert.ok(!/씽큐 메이트/.test(strip(src))));
  assert.strictEqual(F.THINQ.call, "ThinQ Mate 부르기");
  // 6. TV에서 후보에 넣으면 안내 한 줄
  assert.strictEqual(F.TV_ADDED_NOTICE, "후보에 넣었어요.");
  assert.match(code, /banner\(F\.TV_ADDED_NOTICE\);\s+if \(next\.go === "start"\)/);
});

test("장소 검색: 받아 둔 후보를 이름·분류·주제·위치로 걸러 낸다", () => {
  const list = { candidates: [
    { id: "c1", rank: 1, theme: "역사", area: "on_route", place: { name: "월정교", category: "문화유적" } },
    { id: "c2", rank: 2, theme: "먹거리", area: "near_destination", place: { name: "황리단길 카페", category: "카페" } },
    { id: "c3", rank: 3, theme: "역사", area: "near_destination", place: { name: "불국사", category: "사찰" }, origin: "video", saved: true },
    { id: "c4", rank: 4, place: null },
  ] };
  const ranks = (q) => F.searchCandidates(list, q).map((c) => c.rank);
  assert.deepStrictEqual(ranks(""), [1, 2, 3, 4]);
  assert.deepStrictEqual(ranks("   "), [1, 2, 3, 4]);
  assert.deepStrictEqual(ranks("월정"), [1]);
  assert.deepStrictEqual(ranks("카페"), [2]);
  assert.deepStrictEqual(ranks("역사"), [1, 3]);
  assert.deepStrictEqual(ranks("목적지 근처"), [2, 3]);
  assert.deepStrictEqual(ranks("목적지 역사"), [3]); // 낱말은 모두 맞아야 한다
  assert.deepStrictEqual(ranks("가는 길"), [1]);
  assert.deepStrictEqual(ranks("없는곳"), []);
  assert.deepStrictEqual(F.searchCandidates(null, "x"), []);
});

test("장소 검색: 칸은 입력 때 목록만 다시 채우고 탭을 누르면 검색어를 지운다", () => {
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.match(code, /function searchField\(onChange\)/);
  assert.match(code, /oninput: function \(\) \{ ui\.query = input\.value; onChange\(\); scheduleSearch\(onChange\); \}/);
  assert.match(code, /ui\.tab = t\[0\]; ui\.query = ""; ui\.search = null; render\(\);/);
  assert.match(code, /F\.searchCandidates\(list, q\)/);
});

// --- 서버 장소 검색 연결(순수 함수) ---------------------------------------------------------
const HIT = (id, extra) => Object.assign({ place_id: id, place: { name: "장소" + id, data_source: "team", category: "카페" }, photo: null, saved: false, addable: true }, extra || {});
const LIST = { candidates: [{ id: "candidate-P1", place_id: "P1" }, { id: "candidate-P2", place_id: "P2" }] };

test("서버 검색: 검색어는 앞뒤 공백을 떼고 40자까지, 비면 부르지 않는다", () => {
  assert.strictEqual(F.searchQuery("  경주 "), "경주");
  assert.strictEqual(F.searchQuery("   "), null);
  assert.strictEqual(F.searchQuery(null), null);
  assert.strictEqual(F.searchQuery("가".repeat(50)).length, 40);
  assert.strictEqual(F.SEARCH_DELAY_MS, 300);
});

test("서버 검색: 지역 이름은 region, 없으면 주소의 시·군에서 뽑고 못 뽑으면 null", () => {
  assert.strictEqual(F.regionOf({ region: "양평" }), "양평");
  assert.strictEqual(F.regionOf({ address: "경상북도 경주시 포석로 1" }), "경주");
  assert.strictEqual(F.regionOf({ address: "강원특별자치도 양양군 현남면" }), "양양");
  assert.strictEqual(F.regionOf({ address: "서울 어딘가" }), null);
  assert.strictEqual(F.regionOf({ address: "서울특별시 종로구 세종로 1" }), null);
  assert.strictEqual(F.regionOf({ address: "부산광역시 해운대구 1" }), null);
  assert.strictEqual(F.regionOf({}), null);
  assert.strictEqual(F.regionOf(null), null);
});

test("서버 검색: 결과 카드 모델(사진·분류·지역·영상 찜·담음·막는 이유)", () => {
  const hit = HIT("P1", { photo: "P1.jpg", saved: true, place: { name: "월정교", category: "문화유적", address: "경상북도 경주시 교동" } });
  const card = F.searchCard(hit, LIST, [], 4, []);
  assert.deepStrictEqual([card.name, card.category, card.region, card.photo, card.saved, card.picked, card.blocked], ["월정교", "문화유적", "경주", "P1.jpg", true, false, null]);
  assert.strictEqual(card.candidateId, "candidate-P1");
  assert.strictEqual(F.searchCard(hit, LIST, ["candidate-P1"], 4, []).picked, true);
  assert.strictEqual(F.searchCard(hit, LIST, ["candidate-P1"], 1, []).blocked, null); // 담은 곳은 한도와 상관없이 취소할 수 있다
  assert.match(F.searchCard(HIT("P9", { addable: false }), LIST, [], 4, []).blocked, /위치 정보가 없어/);
  assert.match(F.searchCard(HIT("P9"), LIST, ["a", "b"], 2, []).blocked, /2곳까지/);
  assert.match(F.searchCard(HIT("P9"), LIST, [], 4, ["a", "b", "c", "d"]).blocked, /4곳까지/);
  assert.strictEqual(F.searchCard(HIT("P9"), LIST, [], 4, ["P9", "b", "c", "d"]).blocked, null); // 이미 보낸 곳은 다시 담을 수 있다
  assert.strictEqual(F.searchCard(HIT("P9"), LIST, [], 4, []).candidateId, null);
});

test("서버 검색: 무엇을 보일지(local/loading/hits)", () => {
  assert.strictEqual(F.searchMode("", null), "local");
  assert.strictEqual(F.searchMode("  ", { q: "x", status: "ok" }), "local");
  assert.strictEqual(F.searchMode("경주", null), "loading");
  assert.strictEqual(F.searchMode("경주", { q: "경", status: "ok" }), "loading"); // 옛 검색어의 결과는 쓰지 않는다
  assert.strictEqual(F.searchMode("경주", { q: "경주", status: "ok" }), "hits");
  assert.strictEqual(F.searchMode(" 경주 ", { q: "경주", status: "ok" }), "hits");
  assert.strictEqual(F.searchMode("경주", { q: "경주", status: "failed" }), "local");
});

test("서버 검색: 담기 단계 계산(여행 없음/지역 같음/지역 없음)", () => {
  assert.deepStrictEqual(F.searchSteps({ hasTrip: true, region: "경주", lastRegion: null }), ["destination", "recommend"]);
  assert.deepStrictEqual(F.searchSteps({ hasTrip: true, region: "경주", lastRegion: "경주" }), ["recommend"]);
  assert.deepStrictEqual(F.searchSteps({ hasTrip: true, region: null, lastRegion: null }), ["recommend"]);
  assert.deepStrictEqual(F.searchSteps({ hasTrip: false, region: "양평", lastRegion: null }), ["trip", "destination", "recommend"]);
});

test("서버 검색: 여행 시작 본문은 start를 새 여행·지역 있음·spec 아님일 때만 보낸다", () => {
  assert.deepStrictEqual(F.tripBody("s1", "양평", false), { session_id: "s1", start: "양평" });
  assert.deepStrictEqual(F.tripBody("s1", "양평", true), { session_id: "s1" });
  assert.deepStrictEqual(F.tripBody("s1", null, false), { session_id: "s1" });
  assert.deepStrictEqual(F.tripBody("s1", undefined, false), { session_id: "s1" });
});

test("서버 검색: 새 추천 목록에서 담을 후보(남은 선택 + 검색으로 고른 곳, 한도·중복·없는 곳)", () => {
  const r = F.selectAfterSearch(["candidate-P1", "candidate-GONE"], LIST, ["P2", "P1", "P7"], 4);
  assert.deepStrictEqual(r.selected, ["candidate-P1", "candidate-P2"]);
  assert.deepStrictEqual(r.missing, ["P7"]);
  assert.deepStrictEqual(F.selectAfterSearch([], LIST, ["P1", "P2"], 1).selected, ["candidate-P1"]);
  assert.deepStrictEqual(F.selectAfterSearch([], null, ["P1"], 4), { selected: [], missing: ["P1"] });
});

test("서버 검색: Candidate.notice 줄과 화면 연결(입력이 있을 때만 서버를 부른다)", () => {
  assert.strictEqual(F.noticeOf({ notice: "이동이 길어 귀가가 늦어질 수 있어요." }), "이동이 길어 귀가가 늦어질 수 있어요.");
  assert.strictEqual(F.noticeOf({}), "");
  assert.strictEqual(F.noticeOf(null), "");
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.match(code, /http\("GET", "\/v1\/places\/search\?q=" \+ encodeURIComponent\(q\) \+ "&limit=20"\)/);
  assert.match(code, /if \(!q\) \{ ui\.search = null; searchSeq\+\+; return; \}/);
  assert.match(code, /include_place_ids: ids/);
  assert.match(code, /tripPath\("\/destination"\)/);
  assert.match(code, /F\.tripBody\(sessionId, start, SPEC\)/);
  assert.match(code, /oninput: function \(\) \{ ui\.query = input\.value; onChange\(\); scheduleSearch\(onChange\); \}/);
  // 기본 추천(recommend)은 include_place_ids를 보내지 않는다: 정상 경로 불변
  assert.match(code, /mutate\("POST", tripPath\("\/recommend"\), \{ base_version: state\.ledger\.version \}, function/);
});

test("화면 다듬기 4: 대기 문구는 마이크 버튼 안내, 호출어 문구는 없다", () => {
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  const html = fs.readFileSync(path.join(__dirname, "travel.html"), "utf8");
  assert.match(code, /idle: "마이크 버튼을 누르고 말씀하세요"/);
  assert.match(html, />마이크 버튼을 누르고 말씀하세요</);
  assert.doesNotMatch(code + html, /호출어 대기|하이 메이트/);
});

test("화면 다듬기 2: 같은 화면 다시 그리기는 등장 애니메이션을 끄고 질문 화면은 바뀐 칸만 갈아 끼운다", () => {
  assert.strictEqual(F.replayEntry("home", "setup"), true);
  assert.strictEqual(F.replayEntry("setup", "setup"), false);
  assert.strictEqual(F.patchableView("setup", "setup"), true);
  assert.strictEqual(F.patchableView("home", "setup"), false);
  assert.strictEqual(F.patchableView("places", "places"), false);
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  const css = fs.readFileSync(path.join(__dirname, "travel.css"), "utf8");
  assert.match(code, /content\.dataset\.replay = F\.replayEntry\(render\.view, ui\.view\) \? "on" : "off"/);
  assert.match(code, /if \(!patchSetup\(content, next, F\.patchableView\(render\.view, ui\.view\)\)\) content\.replaceChildren\(next\)/);
  assert.match(css, /#content\[data-replay=off\] \.gm-ask[^{]*\{animation:none\}/);
});

test("화면 다듬기 3: TV 영상 3개 모두 선택·변경할 수 있고 선택한 영상의 장면 칩·장소 카드·찜 대상이 따라 바뀐다", () => {
  const b = F.tvView(1, null, 1);
  assert.deepStrictEqual(b.videos.map((v) => v.pressed), [false, true, false]);
  assert.strictEqual(b.playing, "동해 바다 드라이브");
  assert.strictEqual(b.chip, "양남 주상절리가 나온 장면");
  assert.strictEqual(b.offer.place_id, "tour-2614515");
  assert.strictEqual(b.offer.name, "양남 주상절리");
  const c = F.tvView(1, null, 2);
  assert.deepStrictEqual(c.videos.map((v) => v.pressed), [false, false, true]);
  assert.strictEqual(c.offer.name, "동궁과 월지");
  assert.ok(!/\d+분|km/.test(JSON.stringify(c.offer)));
  assert.strictEqual(F.tvView(1, null, 9).pick, 0); // 범위 밖이면 첫 영상
  assert.strictEqual(F.tvView(0, null, 2).chip, null);
  const list = { candidates: [{ id: "c9", place_id: "tour-2614515", place: { name: "양남 주상절리(서버)" } }] };
  assert.strictEqual(F.tvView(1, list, 1).offer.name, "양남 주상절리(서버)");
  assert.deepStrictEqual(F.tvAdd(true, list, true, "tour-2614515"), { go: "places", tab: "saved" });
  assert.deepStrictEqual(F.tvAdd(true, list, true, "tour-128526"), { go: "resume" });
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.match(code, /onclick: v\.enabled \? function \(\) \{ ui\.tvPick = i; ui\.tvStep = 1; render\(\); \} : null/);
});

test("화면 다듬기 1: 차는 구간 진행 비율만큼 경로선 위를 가고, 동작 줄이기면 멈춘다", () => {
  const route = [[0, 0], [10, 0], [10, 10]];
  assert.deepStrictEqual(MAP.carAt(route, 0, 0).xy, [0, 0]);
  assert.deepStrictEqual(MAP.carAt(route, 0, 0.5).xy, [5, 0]);
  assert.deepStrictEqual(MAP.carAt(route, 1, 1).xy, [10, 10]);
  assert.strictEqual(MAP.carAt(route, 0, 0.5).heading, 0);
  assert.ok(Math.abs(MAP.carAt(route, 1, 0.2).heading - Math.PI / 2) < 1e-9);
  assert.deepStrictEqual(MAP.carAt(route, 0, 5).xy, [10, 0]); // 비율은 0~1로 막는다
  assert.deepStrictEqual(MAP.carAt(route, 0, -1).xy, [0, 0]);
  assert.strictEqual(MAP.carAt(route, 2, 0.5), null); // 마지막 점 뒤에는 구간이 없다
  assert.strictEqual(MAP.carAt(null, 0, 0.5), null);
  assert.strictEqual(F.driveRatio(0, 9000, false), 0);
  assert.strictEqual(F.driveRatio(4500, 9000, false), 0.5);
  assert.strictEqual(F.driveRatio(99999, 9000, false), 1);
  assert.strictEqual(F.driveRatio(4500, 9000, true), 0); // reduced-motion: 정지
  assert.strictEqual(F.driveRatio(-5, 9000, false), 0);
  assert.ok(F.DRIVE_LEG_MS >= 3000 && F.DRIVE_LEG_MS <= 20000); // 구간당 수 초
});

test("화면 다듬기 1: 남은 거리 문구, 구간 열쇠, 차 이동 조건", () => {
  const km = MAP.legKm([[129.35, 35.53], [129.35, 35.62]], 0); // 위도 0.09도 ≈ 10km
  assert.ok(km > 9.5 && km < 10.5);
  assert.strictEqual(MAP.legKm([[0, 0]], 0), 0);
  assert.strictEqual(F.driveLabel("다음 목적지", 10, 0), "다음 목적지 · 남은 약 10km");
  assert.strictEqual(F.driveLabel("다음 목적지", 3.2, 0.5), "다음 목적지 · 남은 약 1.6km");
  assert.strictEqual(F.driveLabel("귀가", 3.2, 1), "귀가 · 남은 약 0.0km");
  assert.strictEqual(F.driveLabel("다음 목적지", 0, 0.3), "다음 목적지"); // 거리를 모르면 숫자를 만들지 않는다
  const it = { stops: [{}, {}] };
  assert.strictEqual(F.driveActive(it, { index: 0, arrived: false }), true);
  assert.strictEqual(F.driveActive(it, { index: 0, arrived: true }), false);
  assert.strictEqual(F.driveActive(null, { index: 0, arrived: false }), false);
  assert.notStrictEqual(F.driveKey("t1", { index: 0 }), F.driveKey("t1", { index: 1 })); // 다음 구간은 처음부터
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  // 팀원 주행 시연 통합(#204): 차 진행률은 ride.js(Ride.progress)가 정한다. reduced-motion이면 멈춘 채 시작한다
  assert.match(code, /var ratio = Ride\.progress\(key, reducedMotion\);/);
  assert.match(code, /return ratio < 1 && Ride\.running\(\);/);
  assert.match(code, /mapToDraw\.model\.car = \{ leg: l\.index, t: ratio \}/);
  assert.match(code, /    syncDrive\(\);\n/.test(code) ? /syncDrive/ : /syncDrive\(\)/);
});

// --- 화면 다듬기 5: 녹음 미리 열기(laptop-bridge) -------------------------------------------
function fakeMic() {
  const log = { opened: 0, stopped: 0, closedCtx: 0, nodes: [] };
  const track = { stop() { log.stopped++; } };
  const mediaDevices = { getUserMedia() { log.opened++; return Promise.resolve({ getTracks: () => [track] }); } };
  class AudioContext {
    constructor() { this.sampleRate = 16000; this.destination = {}; }
    createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
    createScriptProcessor() { const node = { connect() {}, disconnect() {}, onaudioprocess: null }; log.nodes.push(node); return node; }
    close() { log.closedCtx++; }
  }
  return { log, mediaDevices, AudioContext };
}
const micTick = () => new Promise((r) => setTimeout(r, 5));

test("화면 다듬기 5: prepareListening은 마이크 장치만 열고(듣는 중 표시·녹음 없음), startListening이 그 장치로 바로 담기를 시작한다", async () => {
  const B = require("./laptop-bridge.js");
  const target = new EventTarget();
  const seen = [];
  target.addEventListener("mate:laptop", (e) => seen.push(e.detail.listening));
  const mic = fakeMic();
  const made = B.createLaptopBridge({ target, now: () => 1000, mediaDevices: mic.mediaDevices, AudioContext: mic.AudioContext, fetch: () => Promise.reject(new Error("x")) });
  made.bridge.prepareListening({ stt_url: "http://x/stt" });
  await micTick();
  assert.strictEqual(mic.log.opened, 1);
  assert.deepStrictEqual(seen, []); // 아직 듣는 중이 아니다
  assert.strictEqual(made.controls.isListening(), false);
  made.bridge.prepareListening({ stt_url: "http://x/stt" }); // 두 번 열지 않는다
  assert.strictEqual(mic.log.opened, 1);
  made.bridge.startListening({ stt_url: "http://x/stt" });
  await micTick();
  assert.strictEqual(mic.log.opened, 1); // 미리 연 장치를 그대로 쓴다
  assert.deepStrictEqual(seen, [true]); // 듣는 중은 담기가 실제로 시작된 때
  assert.strictEqual(made.controls.isListening(), true);
  made.bridge.stopListening();
  mic.log.nodes[0].onaudioprocess({ inputBuffer: { getChannelData: () => new Float32Array(4096) } });
  await micTick();
  assert.strictEqual(mic.log.stopped, 1); // 끝나면 바로 놓는다
  assert.strictEqual(made.controls.isListening(), false);
});

test("화면 다듬기 5: releaseListening은 미리 연 마이크를 바로 놓고, 미리 열지 않아도 startListening은 예전처럼 된다", async () => {
  const B = require("./laptop-bridge.js");
  const target = new EventTarget();
  const mic = fakeMic();
  const made = B.createLaptopBridge({ target, now: () => 1000, mediaDevices: mic.mediaDevices, AudioContext: mic.AudioContext });
  made.bridge.prepareListening({ stt_url: "http://x/stt" });
  made.bridge.releaseListening();
  await micTick();
  assert.strictEqual(mic.log.stopped, 1);
  assert.strictEqual(mic.log.closedCtx, 1);
  made.bridge.releaseListening(); // 두 번 놓아도 안전
  made.bridge.prepareListening({}); // stt_url이 없으면 열지 않는다(브라우저 인식은 미리 못 연다)
  assert.strictEqual(mic.log.opened, 1);
  made.bridge.startListening({ stt_url: "http://x/stt" });
  await micTick();
  assert.strictEqual(mic.log.opened, 2);
  made.bridge.stopListening();
  mic.log.nodes[1].onaudioprocess({ inputBuffer: { getChannelData: () => new Float32Array(4096) } });
  await micTick();
  assert.strictEqual(mic.log.stopped, 2);
});

test("화면 다듬기 5: 마이크가 막히면 MIC_DENIED를 한 번만 알린다", async () => {
  const B = require("./laptop-bridge.js");
  const target = new EventTarget();
  const errors = [];
  target.addEventListener("mate:bridge", (e) => { if (e.detail.name === "error") errors.push(e.detail.error_code); });
  const made = B.createLaptopBridge({ target, now: () => 1, mediaDevices: { getUserMedia: () => Promise.reject(new Error("denied")) }, AudioContext: fakeMic().AudioContext });
  made.bridge.prepareListening({ stt_url: "http://x/stt" });
  await micTick();
  made.bridge.startListening({ stt_url: "http://x/stt" });
  await micTick();
  assert.deepStrictEqual(errors, ["MIC_DENIED", "MIC_DENIED"]); // 미리 열기 실패 1번 + 다시 열려다 실패 1번(미리 연 장치가 없으므로)
});

// --- 화면 다듬기 5·7: 질문 뒤 자동 듣기 ------------------------------------------------------
function fakeClock() {
  let now = 0, next = 1;
  const timers = new Map();
  return {
    setTimer(fn, ms) { const id = next++; timers.set(id, { at: now + ms, fn }); return id; },
    clearTimer(id) { timers.delete(id); },
    advance(ms) {
      const end = now + ms;
      for (;;) {
        const due = [...timers.entries()].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
        if (!due) break;
        timers.delete(due[0]);
        now = due[1].at;
        due[1].fn();
      }
      now = end;
    },
    pending: () => timers.size,
  };
}
function autoRig(valid) {
  const clock = fakeClock();
  const calls = [];
  const auto = F.createAutoListen({
    setTimer: clock.setTimer, clearTimer: clock.clearTimer,
    prepare: () => calls.push("prepare"), release: () => calls.push("release"),
    start: () => calls.push("start"), stop: () => calls.push("stop"),
    valid: valid || (() => true),
  });
  return { clock, calls, auto };
}

test("자동 듣기: 읽는 동안 마이크를 미리 열고, tts_done 300ms 뒤에야 담기를 시작한다", () => {
  const r = autoRig();
  assert.strictEqual(r.auto.arm("q1", { prepare: true }), true);
  assert.deepStrictEqual(r.calls, ["prepare"]);
  r.clock.advance(5000); // 읽는 중에는 시작하지 않는다
  assert.deepStrictEqual(r.calls, ["prepare"]);
  assert.strictEqual(r.auto.ttsDone(), true);
  r.clock.advance(299);
  assert.deepStrictEqual(r.calls, ["prepare"]);
  r.clock.advance(1);
  assert.deepStrictEqual(r.calls, ["prepare", "start"]);
  assert.strictEqual(F.AUTO_LISTEN_DELAY_MS, 300);
});

test("자동 듣기: 늦은 tts_done도 질문이 아직 화면에 있으면 시작하고, 질문이 바뀌었으면 시작하지 않고 마이크를 놓는다", () => {
  let shown = "q1";
  const r = autoRig((key) => key === shown);
  r.auto.arm("q1", { prepare: true });
  r.clock.advance(20000); // 20초 늦게 끝난 읽기(30초 안)
  r.auto.ttsDone();
  r.clock.advance(300);
  assert.deepStrictEqual(r.calls, ["prepare", "start"]);
  const late = autoRig((key) => key === "q2");
  late.auto.arm("q1", { prepare: true });
  late.auto.ttsDone();
  late.clock.advance(300);
  assert.deepStrictEqual(late.calls, ["prepare", "release"]); // 이미 다른 질문: 시작하지 않고 놓는다
  const gone = autoRig();
  gone.auto.arm("q1", { prepare: true });
  gone.clock.advance(30001); // 읽기가 끝났다는 소식이 끝내 안 오면 마이크를 놓는다
  assert.deepStrictEqual(gone.calls, ["prepare", "release"]);
  assert.strictEqual(gone.auto.ttsDone(), false); // 그 뒤의 tts_done는 받지 않는다
  gone.clock.advance(1000);
  assert.deepStrictEqual(gone.calls, ["prepare", "release"]);
});

test("자동 듣기: 질문 하나에는 한 번만(다시 읽어도·다시 그려도 두 번 켜지 않는다)", () => {
  const r = autoRig();
  assert.strictEqual(r.auto.arm("q1", {}), true);
  assert.strictEqual(r.auto.arm("q1", {}), false); // 같은 질문을 또 받아도
  r.auto.ttsDone();
  r.clock.advance(300);
  assert.strictEqual(r.auto.ttsDone(), false); // tts_done가 또 와도
  r.auto.ended();
  assert.strictEqual(r.auto.arm("q1", {}), false); // 끝난 뒤 같은 질문이 다시 와도
  assert.strictEqual(r.auto.arm("q2", {}), true); // 다른 질문은 새로
  assert.strictEqual(r.calls.filter((c) => c === "start").length, 1);
  assert.strictEqual(r.auto.arm("", {}), false);
});

test("자동 듣기: 7초 제한 뒤 조용히 닫고, 마이크 버튼(cancel)·끝남(ended)이면 제한 시간을 지운다", () => {
  const r = autoRig();
  r.auto.arm("q1", { limitMs: F.AUTO_LISTEN_LIMIT_MS });
  r.auto.ttsDone();
  r.clock.advance(300);
  r.clock.advance(6999);
  assert.deepStrictEqual(r.calls, ["start"]);
  r.clock.advance(1);
  assert.deepStrictEqual(r.calls, ["start", "stop"]);
  assert.strictEqual(F.AUTO_LISTEN_LIMIT_MS, 7000);
  const pressed = autoRig();
  pressed.auto.arm("q1", { limitMs: 7000 });
  pressed.auto.ttsDone();
  pressed.clock.advance(300);
  pressed.auto.cancel(); // 듣는 중 마이크 버튼: 화면이 직접 멈추고 제한 시간은 지운다
  pressed.clock.advance(20000);
  assert.deepStrictEqual(pressed.calls, ["start"]);
  const spoke = autoRig();
  spoke.auto.arm("q1", { limitMs: 7000 });
  spoke.auto.ttsDone();
  spoke.clock.advance(300);
  spoke.auto.ended(); // 말을 끝냈다
  spoke.clock.advance(20000);
  assert.deepStrictEqual(spoke.calls, ["start"]);
  assert.strictEqual(spoke.clock.pending(), 0);
});

test("자동 듣기: 시작 전에 마이크 버튼·글·버튼이 먼저면 시작하지 않고 미리 연 마이크를 놓는다", () => {
  const r = autoRig();
  r.auto.arm("q1", { prepare: true });
  r.auto.ttsDone();
  r.auto.cancel(); // 300ms 안에 사용자가 끼어듦
  r.clock.advance(5000);
  assert.deepStrictEqual(r.calls, ["prepare", "release"]);
  assert.strictEqual(r.clock.pending(), 0);
});

test("자동 듣기(7): 주행 화면의 승인 질문·되묻기·회고만, 종료 재확인·질문 없는 안내·다른 화면은 아니다", () => {
  const q = (kind) => ({ question_id: "x", kind });
  ["approve_proposal", "destination_choice", "place_confirm", "condition_value", "rating"].forEach((kind) => {
    assert.strictEqual(F.autoListenWanted(q(kind), "course"), true, kind);
  });
  assert.strictEqual(F.autoListenWanted(q("approve_proposal"), "review"), true);
  assert.strictEqual(F.autoListenWanted(q("rating"), "finish"), true);
  assert.strictEqual(F.autoListenWanted(q("mode_switch"), "course"), false); // 여행 종료 재확인
  assert.strictEqual(F.autoListenWanted(q("other"), "course"), false);
  assert.strictEqual(F.autoListenWanted(q("memory_scope"), "course"), false);
  assert.strictEqual(F.autoListenWanted(null, "course"), false); // 질문 없는 안내
  assert.strictEqual(F.autoListenWanted(q("approve_proposal"), "home"), false);
  assert.strictEqual(F.autoListenWanted(q("approve_proposal"), "places"), false);
  assert.strictEqual(F.autoListenAllowed({ enabled: true, lastInput: "voice", canSendWords: true }), true);
  assert.strictEqual(F.autoListenAllowed({ enabled: false, lastInput: "voice", canSendWords: true }), false); // 스위치 기본 끔
  assert.strictEqual(F.autoListenAllowed({ enabled: true, lastInput: "touch", canSendWords: true }), false); // 직전 입력이 말이 아님
  assert.strictEqual(F.autoListenAllowed({ enabled: true, lastInput: "text", canSendWords: true }), false);
  assert.strictEqual(F.autoListenAllowed({ enabled: true, lastInput: "voice", canSendWords: false }), false);
});

test("자동 듣기: 화면 연결(스위치 기본 끔·tts_done·한 번만·조용히 닫기·승인 게이트 불변)", () => {
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.match(code, /var AUTOLISTEN = params\.get\("autolisten"\) === "on";/);
  assert.match(code, /if \(event\.name === "tts_done"\) autoListen\.ttsDone\(event\.turn_id\);/);
  assert.match(code, /autoListen\.arm\(key, \{ limitMs: F\.AUTO_LISTEN_LIMIT_MS, ttsId: ttsId \}\)/);
  assert.match(code, /autoListen\.arm\(key, \{ prepare: true, ttsId: ttsId \}\)/);
  assert.match(code, /ui\.lastInput = inputMode;/);
  assert.match(code, /ui\.quietClose = true/);
  assert.match(code, /autoListen\.cancel\(\); \/\/ 직접 누르면/);
  // 자동 듣기는 승인·결정 API를 직접 부르지 않는다: 듣기 시작·멈춤만 한다
  const block = code.slice(code.indexOf("var autoListen = F.createAutoListen"), code.indexOf("function sendText"));
  assert.doesNotMatch(block, /decision|approve\(|"\/v1\/proposals|\/v1\/itineraries|http\(|mutate\(/);
});

test("자동 듣기: 설정(동의 안내) 문구에 '질문 뒤 잠깐 자동으로 듣는다' 한 줄이 있다", () => {
  const row = L.CONSENT_TEXT.details.filter((d) => d[0] === "질문 뒤 자동 듣기")[0];
  assert.ok(row);
  assert.match(row[1], /질문 뒤 잠깐 자동으로 듣는다/);
  assert.match(row[1], /기본 꺼짐/);
});

// --- 화면 다듬기 6: 끊은 녹음이 턴 없이 끝난 뒤 다시 말하기(barge_in 넘기기) -----------------------
function bargeSetup(extra) {
  let clock = 1000;
  const rig = talkSetup(Object.assign({ now: () => clock }, extra));
  return Object.assign(rig, { at: (t) => { clock = t; } });
}
/** 읽는 중에 끼어든다: 질문 하나를 읽게 하고 발화 시작을 보낸다. */
function interrupt(rig, id) {
  rig.talk.announce({ text: "질문이에요", speech_id: null }, id || "ask-1");
  assert.strictEqual(rig.talk.state.playing, true);
  rig.talk.bridgeEvent({ name: "speech_start", t_speech_start: 1 });
}

test("끼어들기 넘기기(1): 끊은 녹음이 STT_EMPTY로 턴 없이 끝나면 다음 녹음 하나가 barge_in 턴이다", async () => {
  const rig = bargeSetup();
  interrupt(rig);
  rig.talk.bridgeEvent({ name: "error", error_code: "STT_EMPTY", say: "다시 말씀해 주세요." });
  rig.at(4000);
  rig.talk.bridgeEvent({ name: "speech_start", t_speech_start: 2 }); // 읽는 중이 아니다
  await rig.talk.bridgeEvent({ name: "stt_final", text: "혼자 가요", stt_id: "s1" });
  assert.strictEqual(rig.turns.length, 1);
  assert.strictEqual(rig.turns[0].barge_in, true);
  // (2) 다음 말 턴 하나에만: 그 다음 녹음은 평범한 턴
  rig.talk.bridgeEvent({ name: "speech_start", t_speech_start: 3 });
  await rig.talk.bridgeEvent({ name: "stt_final", text: "네", stt_id: "s2" });
  assert.strictEqual(rig.turns[1].barge_in, false);
});

test("끼어들기 넘기기(1): STT_FAILED도 넘기고, 그 밖의 오류·UNKNOWN은 넘기지 않는다", async () => {
  const failed = bargeSetup();
  interrupt(failed);
  failed.talk.bridgeEvent({ name: "error", error_code: "STT_FAILED" });
  failed.talk.bridgeEvent({ name: "speech_start", t_speech_start: 2 });
  await failed.talk.bridgeEvent({ name: "stt_final", text: "응", stt_id: "s1" });
  assert.strictEqual(failed.turns[0].barge_in, true);
  for (const code of ["UNKNOWN", "STT_ERROR_network", "MIC_DENIED", "STT_UNAVAILABLE"]) {
    const rig = bargeSetup();
    interrupt(rig);
    rig.talk.bridgeEvent({ name: "error", error_code: code });
    rig.talk.bridgeEvent({ name: "speech_start", t_speech_start: 2 });
    await rig.talk.bridgeEvent({ name: "stt_final", text: "응", stt_id: "s1" });
    assert.strictEqual(rig.turns[0].barge_in, false, code);
 }
});

test("끼어들기 넘기기(1): 턴이 한 번이라도 갔으면(결과를 몰라도) 다음 녹음으로 넘기지 않는다", async () => {
  const sent = bargeSetup();
  interrupt(sent);
  await sent.talk.bridgeEvent({ name: "stt_final", text: "혼자", stt_id: "s1" });
  assert.strictEqual(sent.turns[0].barge_in, true); // 끊은 녹음 자신의 턴
  sent.talk.bridgeEvent({ name: "speech_start", t_speech_start: 2 });
  await sent.talk.bridgeEvent({ name: "stt_final", text: "또", stt_id: "s2" });
  assert.strictEqual(sent.turns[1].barge_in, false);
  const unknown = bargeSetup({ postTurn: (body) => Promise.reject({ code: "TIMEOUT" }) }); // 서버가 받았는지 모른다
  interrupt(unknown);
  await unknown.talk.bridgeEvent({ name: "stt_final", text: "혼자", stt_id: "s1" });
  unknown.talk.bridgeEvent({ name: "speech_start", t_speech_start: 2 });
  await unknown.talk.bridgeEvent({ name: "stt_final", text: "또", stt_id: "s2" });
  assert.strictEqual(unknown.talk.state.bargeIn, false);
});

test("끼어들기 넘기기(3): 끊은 때부터 15초까지만", async () => {
  const within = bargeSetup();
  interrupt(within); // t = 1000
  within.talk.bridgeEvent({ name: "error", error_code: "STT_EMPTY" });
  within.at(1000 + 15000);
  within.talk.bridgeEvent({ name: "speech_start", t_speech_start: 2 });
  await within.talk.bridgeEvent({ name: "stt_final", text: "응", stt_id: "s1" });
  assert.strictEqual(within.turns[0].barge_in, true);
  const late = bargeSetup();
  interrupt(late);
  late.talk.bridgeEvent({ name: "error", error_code: "STT_EMPTY" });
  late.at(1000 + 15001);
  late.talk.bridgeEvent({ name: "speech_start", t_speech_start: 2 });
  await late.talk.bridgeEvent({ name: "stt_final", text: "응", stt_id: "s1" });
  assert.strictEqual(late.turns[0].barge_in, false);
  assert.strictEqual(require("./talk.js").BARGE_CARRY_MS, 15000);
});

test("끼어들기 넘기기(2): 글·버튼 입력과 다른 소리 재생 시작은 넘긴 끼어들기를 지운다", async () => {
  const typed = bargeSetup();
  interrupt(typed);
  typed.talk.bridgeEvent({ name: "error", error_code: "STT_EMPTY" });
  typed.talk.sendText("혼자 가요");
  typed.talk.bridgeEvent({ name: "speech_start", t_speech_start: 2 });
  await typed.talk.bridgeEvent({ name: "stt_final", text: "응", stt_id: "s1" });
  assert.strictEqual(typed.turns[1].barge_in, false);
  const touched = bargeSetup();
  interrupt(touched);
  touched.talk.bridgeEvent({ name: "error", error_code: "STT_EMPTY" });
  touched.talk.sendChoice("solo", "혼자", "q1");
  touched.talk.bridgeEvent({ name: "speech_start", t_speech_start: 2 });
  await touched.talk.bridgeEvent({ name: "stt_final", text: "응", stt_id: "s1" });
  assert.strictEqual(touched.turns[1].barge_in, false);
  assert.strictEqual(touched.turns[0].barge_in, false); // 터치 턴은 늘 false
  const played = bargeSetup();
  interrupt(played);
  played.talk.bridgeEvent({ name: "error", error_code: "STT_EMPTY" });
  played.talk.announce({ text: "다른 안내", speech_id: null }, "ask-2"); // 다른 소리가 나오기 시작
  played.talk.bridgeEvent({ name: "tts_done", turn_id: "ask-2" });
  played.talk.bridgeEvent({ name: "speech_start", t_speech_start: 2 });
  await played.talk.bridgeEvent({ name: "stt_final", text: "응", stt_id: "s1" });
  assert.strictEqual(played.turns[0].barge_in, false);
});

test("끼어들기 넘기기: 처음부터 읽는 중이 아니었던 녹음은 예전처럼 barge_in false, talk.js는 승인·결정을 부르지 않는다", async () => {
  const rig = bargeSetup();
  rig.talk.bridgeEvent({ name: "speech_start", t_speech_start: 1 });
  rig.talk.bridgeEvent({ name: "error", error_code: "STT_EMPTY" });
  rig.talk.bridgeEvent({ name: "speech_start", t_speech_start: 2 });
  await rig.talk.bridgeEvent({ name: "stt_final", text: "응", stt_id: "s1" });
  assert.strictEqual(rig.turns[0].barge_in, false);
  const src = fs.readFileSync(path.join(__dirname, "talk.js"), "utf8");
  assert.doesNotMatch(src, /decision|approve|itineraries|proposals/); // 승인 게이트는 이 파일 밖(서버)에만 있다
  const bridgeMd = fs.readFileSync(path.join(__dirname, "..", "..", "contracts", "BRIDGE.md"), "utf8");
  assert.match(bridgeMd, /STT_EMPTY[^\n]*STT_FAILED[^\n]*15초/);
});

// --- PR #155 검토 반영: 자동 듣기 a(질문 열쇠)·b(버튼이면 풀림, 턴 없는 안내 제외)·c(그 질문을 읽은 소리의 tts_done) ---
test("자동 듣기(a): 질문 열쇠는 question_id + 변경안 ID(없으면 대상 ID)라 승인 질문마다 따로 켜진다", () => {
  const approve = (pid) => ({ question_id: "ask.confirm_course", kind: "approve_proposal", proposal_id: pid });
  assert.notStrictEqual(F.questionKey(approve("p1")), F.questionKey(approve("p2"))); // question_id가 같아도 변경안이 다르면 다른 질문
  assert.strictEqual(F.questionKey(approve("p1")), F.questionKey(approve("p1")));
  assert.notStrictEqual(F.questionKey({ question_id: "mode", kind: "rating", target_id: "t1" }), F.questionKey({ question_id: "mode", kind: "rating", target_id: "t2" }));
  assert.strictEqual(F.questionKey({ question_id: "q" }), "q|");
  assert.strictEqual(F.questionKey(null), null);
  assert.strictEqual(F.questionKey({}), null);
  const r = autoRig();
  assert.strictEqual(r.auto.arm(F.questionKey(approve("p1")), {}), true);
  r.auto.ttsDone();
  r.clock.advance(300);
  r.auto.ended();
  assert.strictEqual(r.auto.arm(F.questionKey(approve("p1")), {}), false); // 같은 변경안 질문은 한 번만
  assert.strictEqual(r.auto.arm(F.questionKey(approve("p2")), {}), true);  // 다음 변경안의 승인 질문은 다시 켜진다
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.match(code, /F\.questionKey\(ui\.question\) === key/); // 질문이 아직 화면에 있는지도 같은 열쇠로
  assert.doesNotMatch(code, /ui\.question\.question_id === key/);
});

test("자동 듣기(b): 카드·화면 버튼을 누르면 직전 입력이 버튼으로 바뀌어 자동 듣기가 풀리고, 턴 없는 안내에는 걸지 않는다", () => {
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.match(code, /function act\(work\) \{\s+if \(ui\.busy\) return;\s+ui\.lastInput = "touch";/);
  assert.match(code, /if \(!\(source && source\.turnId\)\) return;/); // 말로 보낸 턴의 응답(turnState)에 실린 질문에만
  assert.match(code, /onReply: function \(reply, source\)/);
  assert.match(code, /armAutoListen\(q, source\);/);
  assert.strictEqual(F.autoListenAllowed({ enabled: true, lastInput: "touch", canSendWords: true }), false); // 버튼 뒤에는 꺼진다
  // 보기 버튼(턴)은 onSent의 inputMode(touch)로 같은 값을 쓴다
  assert.match(code, /ui\.lastInput = inputMode;/);
});

test("자동 듣기(b·c): talk가 응답 출처를 알려 준다(턴 응답은 turnId, 턴 없는 안내는 announceId)", () => {
  const replies = [];
  const { talk, turns } = talkSetup({ onReply: (reply, source) => replies.push(source) });
  talk.sendText("혼자");
  talk.turnState({ turn_id: turns[0].id, state: "speaking", reply: { text: "질문", speech_id: null } });
  assert.deepStrictEqual(replies[0], { turnId: turns[0].id });
  talk.stopSpeech();
  talk.announce({ text: "안내", speech_id: null }, "ask-9");
  assert.deepStrictEqual(replies[1], { announceId: "ask-9" });
});

test("자동 듣기(c): tts_done가 그 질문을 읽은 소리의 것일 때만 켠다(다른 소리의 tts_done는 무시)", () => {
  const r = autoRig();
  r.auto.arm("q1|p1", { limitMs: 7000, ttsId: "turn-7" });
  assert.strictEqual(r.auto.ttsDone("turn-3"), false); // 다른 소리가 끝났다
  assert.strictEqual(r.auto.ttsDone(undefined), false);
  r.clock.advance(1000);
  assert.deepStrictEqual(r.calls, []);
  assert.strictEqual(r.auto.ttsDone("turn-7"), true); // 그 질문을 읽은 소리
  r.clock.advance(300);
  assert.deepStrictEqual(r.calls, ["start"]);
  const free = autoRig(); // ttsId를 모르면 예전처럼 아무 tts_done
  free.auto.arm("q2", {});
  assert.strictEqual(free.auto.ttsDone("anything"), true);
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.match(code, /var ttsId = source && \(source\.turnId \|\| source\.announceId\) \|\| null;/);
});

test("장소 검색: 주소·지역 이름(PlaceSummary.address/region)으로도 찾는다", () => {
  const list = { candidates: [
    { id: "c1", rank: 1, place: { name: "월정교", category: "문화유적", address: "경상북도 경주시 교동 274", region: "경주" } },
    { id: "c2", rank: 2, place: { name: "두물머리", category: "공원", address: "경기도 양평군 양서면 1", region: "양평" } },
    { id: "c3", rank: 3, place: { name: "주소 없는 곳", category: "카페" } },
  ] };
  const ranks = (q) => F.searchCandidates(list, q).map((c) => c.rank);
  assert.deepStrictEqual(ranks("경주"), [1]);
  assert.deepStrictEqual(ranks("양평"), [2]);
  assert.deepStrictEqual(ranks("경상북도"), [1]);
  assert.deepStrictEqual(ranks("경기도 양서면"), [2]);
  assert.deepStrictEqual(ranks("제주"), []); // 없는 지역은 빈 목록(화면이 안내 문장을 보인다)
  assert.deepStrictEqual(ranks("카페"), [3]);
});

// --- QA 재검사 반영(12/21) ---------------------------------------------------

test("QA 재검사 1: 동의 선택은 이번 탭 동안만 기억한다(sessionStorage), 저장·읽기 실패는 매번 묻는 예전 동작", () => {
  const Lg = require("./logic.js");
  const mem = () => { const m = {}; return { getItem: (k) => (k in m ? m[k] : null), setItem: (k, v) => { m[k] = String(v); } }; };
  const s = mem();
  assert.strictEqual(Lg.readConsent(s), null, "처음에는 묻는다");
  assert.strictEqual(Lg.writeConsent(s, "agreed"), true);
  assert.strictEqual(Lg.readConsent(s), "agreed");
  assert.strictEqual(Lg.writeConsent(s, "declined"), true);
  assert.strictEqual(Lg.readConsent(s), "declined");
  // 모르는 값은 저장하지 않고, 이미 저장된 엉뚱한 값은 없는 것으로 읽는다(동의로 읽히지 않는다)
  assert.strictEqual(Lg.writeConsent(s, "yes"), false);
  assert.strictEqual(Lg.writeConsent(s, null), false);
  s.setItem(Lg.CONSENT_KEY, "true");
  assert.strictEqual(Lg.readConsent(s), null);
  // 새 탭(빈 저장소)이면 다시 묻는다
  assert.strictEqual(Lg.readConsent(mem()), null);
  // 저장소가 없거나 던지면 조용히 예전처럼
  const broken = { getItem() { throw new Error("denied"); }, setItem() { throw new Error("denied"); } };
  assert.strictEqual(Lg.readConsent(broken), null);
  assert.strictEqual(Lg.writeConsent(broken, "agreed"), false);
  assert.strictEqual(Lg.readConsent(null), null);
  // 동의 규칙은 그대로: 동의한 경우만 말·글을 보내고, 거부는 목적지·버튼만
  assert.strictEqual(Lg.canSendWords("agreed"), true);
  assert.strictEqual(Lg.canSendWords("declined"), false);
  assert.strictEqual(Lg.canSendWords(null), false);
  assert.strictEqual(Lg.canSendDestination(null), false);
});

test("QA 재검사 1(2): 화면이 선택을 저장소에서 읽고 두 버튼에서 저장한다. 동의 문구는 그대로", () => {
  const fs = require("node:fs");
  const code = fs.readFileSync(require("path").join(__dirname, "travel.js"), "utf8");
  assert.match(code, /var consent = L\.readConsent\(consentStorage\(\)\)/);
  assert.match(code, /consent = "agreed"; L\.writeConsent\(consentStorage\(\), consent\)/);
  assert.match(code, /consent = "declined";\s+L\.writeConsent\(consentStorage\(\), consent\)/);
  assert.match(code, /function canSendWords\(\) \{ return L\.canSendWords\(consent\); \}/);
  const Lg = require("./logic.js");
  assert.strictEqual(Lg.CONSENT_TEXT.agree, "동의하고 시작");
  assert.strictEqual(Lg.CONSENT_TEXT.decline, "동의하지 않고 버튼으로만 쓰기");
});

test("QA 재검사 2: 코스를 바꿔 귀가 시각이 달라지면 말풍선의 '돌아와요' 문구는 지우고, 다른 문장은 둔다", () => {
  const before = F.returnSig({ return_eta: "2026-12-21T13:12:00+09:00" });
  const after = F.returnSig({ return_eta: "2026-12-21T14:32:00+09:00" });
  assert.notStrictEqual(before, after);
  assert.strictEqual(F.returnSig(null), "");
  const said = { who: "mate", text: "지금 코스로는 오후 1시 12분에 돌아와요.", sig: before };
  assert.strictEqual(F.bubbleText(said, before), said.text, "코스가 그대로면 보인다");
  assert.strictEqual(F.bubbleText(said, after), "", "경유지를 더한 뒤에는 낡은 시각을 지운다");
  assert.strictEqual(F.bubbleText({ who: "mate", text: "경유지를 추가했어요.", sig: before }, after), "경유지를 추가했어요.");
  assert.strictEqual(F.bubbleText({ who: "mate", text: "지금 코스로는 오후 1시 12분에 돌아와요." }, after), "지금 코스로는 오후 1시 12분에 돌아와요.", "처음 그리기 전(sig 없음)에는 지우지 않는다");
  assert.strictEqual(F.bubbleText(null, after), "");
});

test("QA 재검사 2(2): 코스 확인·장소 단계의 말풍선은 캐릭터 위에 두어 아래 통계 카드를 가리지 않는다", () => {
  const fs = require("node:fs");
  const css = fs.readFileSync(require("path").join(__dirname, "travel.css"), "utf8");
  assert.match(css, /data-view=review\],\[data-view=places\]\) \.gm-bubble\{right:0;left:auto;bottom:calc\(100% \+ 8px\)/);
  const code = fs.readFileSync(require("path").join(__dirname, "travel.js"), "utf8");
  assert.match(code, /F\.bubbleText\(entry, sig\)/);
  assert.match(code, /currentPlan\(\)/);
});

test("QA 재검사 3: 마무리 화면의 시각은 확정 코스의 예정 시각이라 '도착 예정'으로 적는다(도착 버튼을 누르지 않은 곳이 도착한 것처럼 보이지 않게)", () => {
  const fs = require("node:fs");
  const code = fs.readFileSync(require("path").join(__dirname, "travel.js"), "utf8");
  assert.match(code, /"도착 예정 " \+ L\.clockText\(v\.arrive\)/);
  assert.doesNotMatch(code, /L\.clockText\(v\.arrive\) \+ " 도착"/);
  // 시각 값은 확정 코스의 방문지 값 그대로(화면이 계산하지 않는다)
  const it = { stops: [{ place_id: "a", arrive: "2026-12-21T11:16:00+09:00" }, { place_id: "b", arrive: "2026-12-21T12:37:00+09:00" }] };
  assert.deepStrictEqual(F.courseVisits(it).map((v) => v.arrive), ["2026-12-21T11:16:00+09:00", "2026-12-21T12:37:00+09:00"]);
});

test("QA 재검사 4: 사진 목록은 폴더 목록을 먼저 읽고, 못 읽을 때만 index.json을 부른다(404 안 남김)", () => {
  const fs = require("node:fs");
  const code = fs.readFileSync(require("path").join(__dirname, "travel.js"), "utf8");
  const folder = code.indexOf('list("assets/places/").then');
  const index = code.indexOf('list("assets/places/index.json")');
  assert.ok(folder > 0 && index > folder, "폴더 목록이 먼저");
  assert.match(code, /return files\.length \? files : list\("assets\/places\/index\.json"\)/);
});

test("QA 재검사 5: 입력창 아래 대화 기록 칩은 가장 최근 6개만, 한 줄로 줄인다", () => {
  const log = Array.from({ length: 20 }, (_, i) => ({ who: "mate", text: "문장 " + i }));
  assert.strictEqual(F.LOG_SHOWN, 6);
  assert.deepStrictEqual(F.logTail(log).map((m) => m.text), ["문장 14", "문장 15", "문장 16", "문장 17", "문장 18", "문장 19"]);
  assert.strictEqual(F.logTail(log.slice(0, 3)).length, 3);
  assert.deepStrictEqual(F.logTail(null), []);
  const fs = require("node:fs");
  const css = fs.readFileSync(require("path").join(__dirname, "travel.css"), "utf8");
  assert.match(css, /\.tm-log li\{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap/);
  assert.match(fs.readFileSync(require("path").join(__dirname, "travel.js"), "utf8"), /F\.logTail\(log\)\.map/);
});

test("QA 재검사 6: TV 영상 카드 3개 모두 선택 가능하고, 고를 수 있다는 설명이 있다", () => {
  const m = F.tvView(0, null, 1);
  assert.deepStrictEqual(m.videos.map((v) => v.enabled), [true, true, true]);
  assert.deepStrictEqual(m.videos.map((v) => v.pressed), [false, true, false]);
  assert.match(m.hint, /세 영상 모두 고를 수 있어요/);
  const fs = require("node:fs");
  const css = fs.readFileSync(require("path").join(__dirname, "travel.css"), "utf8");
  assert.match(css, /\.dm-video:not\(:disabled\)\{cursor:pointer\}/);
  assert.match(fs.readFileSync(require("path").join(__dirname, "travel.js"), "utf8"), /"aria-label": m\.hint/);
});

// --- 지도: 216곳 핀(PLACES216) -----------------------------------------------------

test("지도 216곳: 216곳 모두 placeXY가 좌표를 찾고, 서버 JSON 좌표와 같다", () => {
  const fixture = require("../../server/travel/fixtures/places216.json").places;
  assert.strictEqual(fixture.length, 216);
  fixture.forEach((p) => {
    const xy = MAP.placeXY(p.place_id, null);
    assert.ok(xy, p.place_id + " 좌표 없음");
    assert.ok(Math.abs(xy[0] - p.location.lng) < 1e-6 && Math.abs(xy[1] - p.location.lat) < 1e-6, p.place_id);
  });
  assert.strictEqual(Object.keys(MAP.PLACES216).length, 216);
});

test("지도 216곳: 기존 tour-… 좌표는 그대로이고 216곳 ID와 겹치지 않는다", () => {
  assert.deepStrictEqual(MAP.PLACES["tour-129778"], [129.228682, 35.82943]);
  assert.deepStrictEqual(MAP.placeXY("tour-2603509", null), [129.2181, 35.8294]);
  assert.strictEqual(Object.keys(MAP.PLACES).length, 95);
  Object.keys(MAP.PLACES216).forEach((id) => assert.ok(!(id in MAP.PLACES), id + " 겹침"));
  assert.ok(Object.keys(MAP.PLACES216).every((id) => /^P\d+$/.test(id)));
});

test("지도 216곳: 후보 216곳을 모두 지도에 올리면 위치 없는 곳이 0이다", () => {
  const fixture = require("../../server/travel/fixtures/places216.json").places;
  const candidates = fixture.map((p, i) => ({ id: "c" + i, place_id: p.place_id, rank: i + 1, place: { name: p.name } }));
  const m = MAP.model({ view: "places", candidates: candidates, picked: [] });
  assert.strictEqual(m.missing, 0);
  assert.strictEqual(m.pins.length, 217); // 출발지 + 216곳
});

test("지도 216곳: 먼 지역 핀도 칸 안에 맞고, 담은 곳이 한 지역이면 그 지역(+출발지)에 맞춘다", () => {
  const fixture = require("../../server/travel/fixtures/places216.json").places;
  const box = [60, 70, 940, 520];
  const inside = (project, xy) => {
    const [x, y] = project(xy);
    return x >= box[0] - 1e-6 && x <= box[2] + 1e-6 && y >= box[1] - 1e-6 && y <= box[3] + 1e-6;
  };
  const all = [MAP.START.xy].concat(fixture.map((p) => MAP.placeXY(p.place_id, null)));
  const wide = MAP.fit(all, box, 0.06);
  all.forEach((xy) => assert.ok(inside(wide, xy), JSON.stringify(xy)));
  // 한 지역(경기 동부 위도 37 이북이 아닌 한 곳)만 담으면: 그 곳 + 출발지만으로 맞춰 전체보다 확대된다(현재 동작 유지)
  const far = fixture.filter((p) => p.location.lat > 37)[0];
  const near = fixture.filter((p) => Math.abs(p.location.lat - 35.54) < 0.3 && Math.abs(p.location.lng - 129.3) < 0.3)[0];
  const farOnly = MAP.fit([MAP.START.xy, MAP.placeXY(far.place_id, null)], box, 0.06);
  assert.ok(farOnly.scale > wide.scale, "한 곳만 담으면 전체 216곳보다 확대");
  if (near) {
    const nearOnly = MAP.fit([MAP.START.xy, MAP.placeXY(near.place_id, null)], box, 0.06);
    assert.ok(nearOnly.scale > farOnly.scale, "가까운 곳은 더 확대");
  }
  // 모델의 region은 출발지 + 보이는 핀뿐이라(다른 지역 핀을 따로 더하지 않는다) 담은 곳이 한 지역이면 그 지역으로 맞는다
  const cand = [{ id: "a", place_id: far.place_id, rank: 1, place: { name: far.name } }];
  const m = MAP.model({ view: "places", candidates: cand, picked: ["a"] });
  assert.strictEqual(m.region.length, 2);
});

// --- PR3: 흐름·표시(A1~A9) ---------------------------------------------------

test("A9: 되돌아가기에 목적지 이름이 붙고, 맨 앞 화면은 없다. [처음부터] 경고는 여행이 있을 때만", () => {
  assert.strictEqual(F.backLabel("places"), "되돌아가기 · 조건 고르기");
  assert.strictEqual(F.backLabel("review"), "되돌아가기 · 장소 고르기");
  assert.strictEqual(F.backLabel("mates"), null);
  assert.strictEqual(F.restartWarning(false, false), null);
  assert.match(F.restartWarning(true, true), /코스가 지워져요/);
  assert.match(F.restartWarning(true, false), /조건과 장소가 지워져요/);
});

test("A3: '눌러서 메이트 바꾸기' 안내는 처음 3번까지만", () => {
  assert.strictEqual(F.mateHintShown(0), true);
  assert.strictEqual(F.mateHintShown(2), true);
  assert.strictEqual(F.mateHintShown(3), false);
  assert.strictEqual(F.mateHintShown("x"), true);
});

test("A6: 질문에 답하지 않고 건너뛴 조건 단계만 '자동으로 골랐어요'", () => {
  assert.strictEqual(F.stepNote(0, 1, false), "자동으로 골랐어요");
  assert.strictEqual(F.stepNote(0, 1, true), null);
  assert.strictEqual(F.stepNote(0, 0, false), null);
  assert.strictEqual(F.stepNote(1, 2, false), null);
});

test("A7: 지역에 담은 곳 수와 '그대로 있어요' 안내", () => {
  const list = { candidates: [
    { id: "a", place: { name: "A", region: "경주" } }, { id: "b", place: { name: "B", address: "경북 경주시 x" } },
    { id: "c", place: { name: "C", region: "울산" } } ] };
  assert.strictEqual(F.regionPicked(list, ["a", "b", "c"], "경주"), 2);
  assert.strictEqual(F.regionPicked(list, [], "경주"), 0);
  assert.strictEqual(F.regionPicked(null, ["a"], "경주"), 0);
  assert.strictEqual(F.regionKeepNote("경주", 3), "경주에 담은 3곳은 그대로 있어요.");
  assert.strictEqual(F.regionKeepNote("경주", 0), null);
  assert.strictEqual(F.regionKeepNote(null, 3), null);
});

test("A8: 출처(내가 찜함·TV 시청 기록)와 상태(후보에 담음)를 따로 부른다", () => {
  assert.strictEqual(F.sourceLabel({ origin: "saved_exact", place: {} }), "영상 찜");
  assert.strictEqual(F.sourceLabel({ origin: "preference", place: { data_source: "video" } }), "TV 시청 기록");
  assert.strictEqual(F.sourceLabel({ origin: "preference", place: {} }), null);
  assert.strictEqual(F.PICKED_LABEL, "후보에 담음");
});

test("A1·A2: 홈의 작은 중복 버튼을 빼고, 음성 시작은 모두 [메이트 부르기]로 마이크 창을 연다", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(!src.includes('"저장한 장소"') && !src.includes('"잠깐 쉬어가기"'), "홈 작은 버튼 두 개 제거");
  assert.ok(!src.includes('"음성으로 시작하기"') && !src.includes('"말로 답하기"'), "옛 이름이 화면 글에 없다");
  // PR6: 홈 버튼은 큰 [TV에서 본 곳 보기]와 보조 [조건 고르기] 둘뿐
  assert.ok(src.includes('"TV에서 본 곳 보기", "어제 본 영상 속 장소를 찾아요"') && src.includes('"조건 고르기", "동행·분위기·귀가 시각을 골라요"'));
  assert.ok(!src.includes('"여행 조건 고르기"') && !src.includes('"한 화면에서 조건 고르기"') && !src.includes('"터치로 시작하기"'));
});

test("PR6: 질문 칸 강조는 열린 준비 질문(화면 표에 있는 보기)이고 지나면 사라진다, 칸 보기는 서버 보기 값으로 답한다", () => {
  const now = 1000000;
  assert.strictEqual(F.askingKey(COMPANIONS, now, now + 1000), "companions");
  assert.strictEqual(F.askingKey(MOOD, now, now), "mood");
  assert.strictEqual(F.askingKey(null, now, now), null);
  assert.strictEqual(F.askingKey(COMPANIONS, now, now + F.QUESTION_TTL_MS), null); // 지난 질문
  assert.strictEqual(F.askingKey({ question_id: "q", kind: "approve_proposal" }, now, now), null);
  const unknown = { question_id: "q2", kind: "condition_value", condition_key: "return_by", choices: [{ value: "12:00", label: "정오" }] };
  assert.strictEqual(F.askingKey(unknown, now, now), null); // 모르는 보기는 질문 화면이 맡는다
  const qv = F.questionView(COMPANIONS);
  assert.strictEqual(F.planChoice(qv, "solo").value, "solo");
  assert.strictEqual(F.planChoice(qv, "couple").value, "friends"); // 화면 카드 → 서버 보기 값
  assert.strictEqual(F.planChoice(qv, "nobody"), null); // 보기에 없으면 화면에서만 고른다
  assert.strictEqual(F.planChoice(null, "solo"), null);
});

// --- PR4: 통일·접근성 ---------------------------------------------------------

test("A11: 회고 보기를 장소마다 [좋았어요]·[또 갈래요] 두 개로 묶고, 값·라벨은 서버 것 그대로", () => {
  const m = F.ratingView(RATING_Q, RATING_ASK, VISITS, { "tour-b": "대릉원" }, VISITED);
  const g = F.ratingGroups(m.options);
  assert.deepStrictEqual(g.map((x) => x.name), ["월정교", "대릉원"]);
  assert.strictEqual(g[0].again.value, "again:tour-c");
  assert.strictEqual(g[0].good.label, "월정교 · 좋았어요");
  assert.strictEqual(g[1].again, null);
  assert.deepStrictEqual(F.RATING_SHORT, { good: "좋았어요", again: "또 갈래요" });
  assert.strictEqual(F.ratingGroups([{ value: "x", label: "?" }]), null);
});

test("A12: 지도 화면에서만 말풍선을 5초 뒤 접는다", () => {
  assert.strictEqual(F.isMapView("places"), true);
  assert.strictEqual(F.isMapView("home"), false);
  assert.strictEqual(F.bubbleCollapsed("course", 1000, 1000 + F.BUBBLE_MAP_MS - 1), false);
  assert.strictEqual(F.bubbleCollapsed("course", 1000, 1000 + F.BUBBLE_MAP_MS), true);
  assert.strictEqual(F.bubbleCollapsed("home", 1000, 99999), false);
});

test("[ux] 코스 카드: 추천 이유 한 줄과 첫 곳까지 이동 시간(서버 travel_min 그대로, 없으면 비움)", () => {
  const items = [{ travel_min: 24.4, origin: "preference", place: { name: "월정교" } }, { travel_min: 40, place: { name: "대릉원" } }];
  assert.deepStrictEqual(F.courseNote("여유롭게", items), { reason: "가까운 곳부터 가볍게 둘러봐요", travel: "첫 곳 월정교까지 약 24분" });
  assert.strictEqual(F.courseNote("취향 맞춤", [{ origin: "saved_exact", place: { name: "월정교" }, travel_min: 10 }]).reason, "고른 곳 위주로 짰어요 · 영상 찜한 곳 포함");
  assert.deepStrictEqual(F.courseNote("다채롭게", [{ place: { name: "A" } }]), { reason: "서로 다른 종류를 섞었어요", travel: "" }); // 칸이 없으면 지어내지 않는다
  assert.deepStrictEqual(F.courseNote("모르는 이름", []), { reason: "", travel: "" });
  const ride = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  assert.match(ride, /window\.MateFlow\?\.courseNote\?\.\(name,items\)/);
  // 기본 지도(8765 지도가 없을 때)도 카드를 고르면 고른 코스 선으로 다시 그린다
  assert.match(ride, /fm\.route=fm\.options\[i\];current\.fallback\(\)/);
  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.match(js, /mdl\.route = opts\.options\[Ride\.selectedIndex\(\)\]/);
});

test("[course] 자동 코스 카드: 서버가 뺀 먼 곳·귀가를 넘기는 곳은 카드와 [코스 확인]에서도 빠진다", () => {
  // 기준은 서버 한 곳(server/app/course_fit.py). 화면은 preview가 돌려준 order(묶음의 부분)를 그대로 쓴다(새 규칙 없음)
  const ride = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  assert.match(ride, /ordered\.length<g\.items\.length\)\{\s*g\.items=ordered;placeIds\[i\]=result\.order;/);
  assert.match(ride, /choose\(orderedItems\(group,result\)\.map\(c=>c\.id\)\)/);   // [코스 확인]은 다듬은 묶음으로 초안을 만든다
  assert.match(ride, /favorite=anchor\?oneArea\(/);   // 카드 하나는 한 지역: 목록·course_pick은 서버 값 그대로
  assert.match(ride, /next=await preview\(\{groups:placeIds,/);                   // 실도로 재계산도 다듬은 묶음으로
});

test("[ui] 가림: 조건·설정 화면 말풍선도 접고, 캐릭터 아래에 두며, 시연 설정 손잡이 자리를 비운다", () => {
  assert.strictEqual(F.bubbleAutoCollapses("plan"), true);
  assert.strictEqual(F.bubbleAutoCollapses("settings"), true);
  assert.strictEqual(F.bubbleAutoCollapses("home"), false);
  // 조건·설정은 선택 버튼이 아래에 있어 3초, 지도 화면은 5초
  assert.strictEqual(F.bubbleMs("plan"), 2000);
  assert.strictEqual(F.bubbleMs("places"), F.BUBBLE_MAP_MS);
  assert.strictEqual(F.bubbleCollapsed("plan", 1000, 1000 + F.bubbleMs("plan")), true);
  assert.strictEqual(F.bubbleCollapsed("plan", 1000, 1000 + F.bubbleMs("plan") - 1), false);
  assert.strictEqual(F.bubbleCollapsed("places", 1000, 1000 + F.BUBBLE_MAP_MS - 1), false);
  assert.strictEqual(F.isMapView("plan"), false); // 메이트 크기는 그대로(지도 화면만 xs)
  const css = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.css"), "utf8");
  const bubble = css.match(/\[data-view=plan\],\[data-view=settings\]\) \.gm-bubble\{([^}]*)\}/);
  assert.ok(bubble, "조건·설정 말풍선 규칙");
  assert.ok(/top:calc\(100% \+ 8px\)/.test(bubble[1]) && /bottom:auto/.test(bubble[1]));
  const op = css.match(/\.tm-operator\{([^}]*)\}/)[1];
  const pad = op.match(/padding:12px (\d+)px (\d+)px/);
  assert.ok(pad && +pad[1] >= 140 && +pad[2] >= 48, "시연 설정 손잡이(오른쪽 아래) 자리");
});

test("[voice] 코스 비교 화면 음성=버튼(2026-12-22 화면 대화): \"코스 씨로 하자\"는 C 카드, \"그렇게 해\"는 [코스 확인]", () => {
  const names = ["취향 맞춤", "여유롭게", "다채롭게"];
  // 화면 대화 그대로: 받아쓰기가 C를 "씨"로 적고 "코스"를 앞에 둔 말이 되묻기로 끝났다
  assert.strictEqual(F.courseFromSpeech("코스 씨로 하자", names), 2);
  const cards = { "코스 비로 하자": 1, "코스 에이로 할게": 0, "씨 코스로 하자": 2, "씨로 하자": 2, "비 코스로": 1, "에이 코스": 0,
    "두 번째 코스": 1, "세 번째 코스로": 2, "코스 C로 할게요": 2, "c 코스로": 2 };
  Object.keys(cards).forEach((t) => assert.strictEqual(F.courseFromSpeech(t, names), cards[t], t));
  ["코스 비교해 줘", "코스비용", "비가 와요", "코스 씨는 어때?", "코스 에이랑 비 중에 고민"]
    .forEach((t) => assert.strictEqual(F.courseFromSpeech(t, names), -1, t));
  // 아래 버튼 3개와 같은 말(닫힌 문구). "그렇게 해"는 [코스 확인] = 코스 초안 만들기(승인이 아니다)
  const buttons = { "그렇게 해": "confirm", "그렇게 해요.": "confirm", "그렇게 해 줘": "confirm", "이걸로 확인해줘": "confirm", "이 코스로 해 주세요": "confirm",
    "그걸로 할게요": "confirm", "코스 확인": "confirm", "조건 바꿀래": "settings", "조건 수정": "settings", "조건 수정할게요": "settings",
    "직접 고를래": "manual", "내가 담을래": "manual", "직접 담기": "manual" };
  Object.keys(buttons).forEach((t) => assert.strictEqual(F.courseActionFromSpeech(t), buttons[t], t));
  // 무엇을 하라는지 없는 말·묻는 말·남는 말이 붙은 말은 버튼이 아니다(서버로 간다)
  ["응", "네", "좋아", "그래", "그렇게 해?", "그렇게 해 9시까지", "이대로 가자", "이 코스로 출발해줘", "승인", "조건 바꿔서 9시까지", "", null]
    .forEach((t) => assert.strictEqual(F.courseActionFromSpeech(t), null, String(t)));
  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  // 카드가 떠 있고 걸린 질문(승인 질문 등)도 대안 고르기 창도 없을 때만 가로챈다. 질문이 걸려 있으면 "그렇게 해"는 지금처럼 서버가 읽는다
  assert.match(js, /var act = names\.length && !ui\.question && !ui\.confirmAsk \? F\.courseActionFromSpeech\(text\) : null;/);
  assert.match(js, /if \(act\) return Ride\.courseAction\(act\);/);
  const ride = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  // 버튼을 누른 것과 같은 함수: [코스 확인]=next.onclick, [조건 수정]=settings, [직접 담기]=manual(footer onclick과 같은 것)
  assert.match(ride, /footer\.children\[0\]\.onclick=settings;footer\.children\[1\]\.onclick=manual;/);
  assert.match(ride, /act:\{confirm:\(\)=>\{next\.onclick\(\);return true;\},settings:\(\)=>\{settings\(\);return true;\},manual:\(\)=>\{manual\(\);return true;\}\}/);
  assert.match(ride, /courseAction:k=>!!shown&&shown\.root\.isConnected&&!shown\.next\.hidden&&!!shown\.act\[k\]&&shown\.act\[k\]\(\),/);
});

test("[ux][voice] 코스 카드 말로 고르기: 되는 말·안 되는 말·카드 없음·모호함", () => {
  const names = ["취향 맞춤", "가볍게", "다채롭게"];
  const ok = { "C 코스로 할게요": 2, "씨로 할게": 2, "세 번째": 2, "세 번째로 할게요": 2, "3번으로 할게요": 2, "다채롭게": 2, "다채롭게로 할게요": 2,
    "a코스 선택": 0, "A 코스로 할게요": 0, "비 코스로 갈게": 1, "첫째 코스로 가자": 0, "C안으로 할래요": 2, "두 번째 코스 확인해 줘": 1, "코스 C로 할게요": 2 };
  Object.keys(ok).forEach((t) => assert.strictEqual(F.courseFromSpeech(t, names), ok[t], t));
  ["다채롭게 보고 싶어요", "3번 출구로 가자", "비가 와요", "C 코스는 어때요?", "C 코스 알려줘", "D 코스로 할게요", "에이비씨", "9시 전에 돌아오게 바꿔줘",
    "혼자 가요", "죽녹원 빼줘", "네 확정해주세요", "", "A 코스랑 C 코스 중에 C로 할게요", "A코스랑 B코스 중 고민"]
    .forEach((t) => assert.strictEqual(F.courseFromSpeech(t, names), -1, t));
  assert.strictEqual(F.courseFromSpeech("C 코스로 할게요", []), -1);          // 카드가 없으면 통과(가로채지 않음)
  assert.strictEqual(F.courseFromSpeech("C 코스로 할게요", ["취향 맞춤", "가볍게"]), -1); // 없는 카드 C
  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.match(js, /if \(ui\.view !== "places"\) return false;/);
  assert.match(js, /if \(i >= 0\) return Ride\.pickCourse\(i\);/);
  const ride = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  assert.match(ride, /pick:i=>\{if\(!cards\[i\]\|\|next\.hidden\)return false;if\(cards\[i\]\.style\.display\)return false;selectRoute\(i\);next\.onclick\(\);return true;\}/); // [코스 확인]과 같은 길
});

test("[voice][ux] 도착 안내·경유지 문장·분위기 여러 개", () => {
  assert.strictEqual(F.arrivalSay("월정교"), "월정교에 도착했어요.");
  assert.strictEqual(F.arrivalSay(""), null);
  assert.strictEqual(F.viaAddedSay("성심당", "2026-12-19T21:30:00+09:00"), "성심당을 넣었어요. 귀가는 오후 9시 30분이에요.");
  assert.strictEqual(F.viaAddedSay("월정교", "2026-12-19T21:00:00+09:00"), "월정교를 넣었어요. 귀가는 오후 9시예요.");
  assert.strictEqual(F.viaAddedSay("카페", "2026-12-19T00:10:00+09:00"), "카페를 넣었어요. 귀가는 오전 12시 10분이에요.");
  assert.strictEqual(F.viaAddedSay("월정교", null), null);   // 귀가 값이 없으면 문장을 만들지 않는다
  assert.strictEqual(F.viaAddedSay("", "2026-12-19T21:00:00+09:00"), null);
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  // 도착 카드가 뜰 때 한 번만 소리로(미리 만든 소리 목록 방식)
  assert.match(code, /ui\.arrivalSpoken === key/);
  assert.match(code, /speech_url: F\.screenVoiceUrl\(text, window\.MateScreenVoice\)/);
  assert.match(code, /l\.arrived \? \(announceArrival\(l, it\), arrivalCard\(l, it\)\)/);
  assert.match(code, /F\.viaAddedSay\(added,/);
  // 분위기: 첫 선택만 서버 질문의 답, 이미 하나 골랐으면 화면에서 더한다
  assert.match(code, /if \(o && key === "mood" && p\.moods\.length\) o = null;/);
  // 새 문장이 소리 목록에 있다(없으면 기기 목소리)
  const list = fs.readFileSync(path.join(__dirname, "..", "..", "server", "tts", "pregen_texts_screen.txt"), "utf8");
  assert.ok(list.includes("월정교에 도착했어요.") && list.includes("지금은 버튼으로만 쓰고 있어요."));
});

test("B16: TV 시청 출처는 설정이 켜져 있고 동행이 없을 때만 보인다", () => {
  assert.strictEqual(F.showTvSource(true, undefined), true);
  assert.strictEqual(F.showTvSource(true, "solo"), true);
  assert.strictEqual(F.showTvSource(true, "friends"), false);
  assert.strictEqual(F.showTvSource(false, "solo"), false);
});

test("A4·B15·B20: 저장 장소 메뉴 이름, 시연 값 틀, 밝은 테마 노란색 대비 4.5 이상", () => {
  const fs = require("node:fs"), path = require("node:path");
  const html = fs.readFileSync(path.join(__dirname, "travel.html"), "utf8");
  assert.ok(html.includes("<span>저장 장소</span>") && !html.includes("<span>찜한 장소</span>"));
  assert.ok(html.includes("시연 값"));
  assert.strictEqual(F.DEMO_VALUE, "시연 값");
  const css = fs.readFileSync(path.join(__dirname, "travel.css"), "utf8");
  const hex = /\[data-ltm-theme="light"\][\s\S]*?--ltm-route-proposed:(#[0-9a-f]{6})/.exec(css)[1];
  const lum = (h) => { const v = [1, 3, 5].map((i) => parseInt(h.substr(i, 2), 16) / 255).map((c) => (c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4))); return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
  const ratio = (a, b) => (Math.max(lum(a), lum(b)) + 0.05) / (Math.min(lum(a), lum(b)) + 0.05);
  assert.ok(ratio(hex, "#ffffff") >= 4.5 && ratio(hex, "#f0edf8") >= 4.5, "노란 경로색 대비 " + hex);
});

// --- PR5: 떠 있는 메이트 = 분홍 Travel Mate --------------------------------------

test("PR5: 떠 있는 메이트 표정은 상태별(평소·귀 기울임·생각·말하기·졸림)이고 모자 유무로 나누지 않는다", () => {
  assert.deepStrictEqual(F.floatFace("idle"), { move: "M01", sleep: false, listen: false });
  assert.strictEqual(F.floatFace("listening").listen, true);
  assert.deepStrictEqual([F.floatFace("thinking").move, F.floatFace("thinking").listen], ["M04", true]);
  assert.strictEqual(F.floatFace("speaking").move, "M03");
  assert.strictEqual(F.floatFace("fail").sleep, true);
  assert.strictEqual(F.floatFace("pending").move, "M01");
});

test("PR5: travel.html에 보라 webp가 없고 travel.js가 mateFigure(Travel)로 그린다", () => {
  const fs = require("node:fs"), path = require("node:path");
  const html = fs.readFileSync(path.join(__dirname, "travel.html"), "utf8");
  assert.ok(!/assets\/mate\//.test(html) && !/data-pose/.test(html));
  assert.ok(!fs.existsSync(path.join(__dirname, "assets", "mate")));
  const js = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.ok(js.includes('mateFigure(key, F.floatFace("idle"))') && js.includes('F.mateKey(ui.mate)') && js.includes("setFace(floatMate, F.floatFace(now))"));
});

// --- PR7: 주행 화면 [홈으로]·[여행 끝내기] -------------------------------------

test("PR7: 주행 화면에 [여행 끝내기](하단 줄·상단 칩 같은 이름)와 [홈으로]가 있고, 확인 문구는 결과를 말한다", () => {
  const fs = require("node:fs"), path = require("node:path");
  const html = fs.readFileSync(path.join(__dirname, "travel.html"), "utf8");
  assert.ok(html.includes('id="driveEnd"') && html.includes("<span>여행 끝내기</span>"));
  const js = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.ok(js.includes('btn("여행 끝내기", confirmEndTrip') && js.includes('$("driveEnd").onclick = confirmEndTrip'));
  assert.ok(js.includes('backText = "홈으로"') && js.includes("banner(F.DRIVE_HOME_NOTICE); go(\"home\")"));
  assert.ok(js.includes('btn("홈으로", function () { go("mates"); }')); // 마무리 화면
  assert.ok(!js.includes("확정 경로 v"), "화면에 '확정 경로 v' 번호 문구가 남지 않는다");
  assert.strictEqual(F.END_TRIP_CONFIRM, "여행을 끝낼까요? 안내가 멈추고 회고로 넘어가요.");
  assert.match(F.DRIVE_HOME_NOTICE, /여행은 계속 진행돼요.*이어가기/);
});

// --- PR8: 화면이 왔다갔다 깜빡이는 문제 ----------------------------------------

test("PR8: 질문 칸 강조(data-asking)는 고정 테두리 하나다(애니메이션·transform 없음)", () => {
  const fs = require("node:fs"), path = require("node:path");
  const css = fs.readFileSync(path.join(__dirname, "travel.css"), "utf8");
  const rule = /\[data-asking\]\{([^}]*)\}/.exec(css)[1];
  assert.ok(!/ltm-breathe|ltm-pulse|ltm-ring/.test(rule), "크기가 커졌다 작아지는 애니메이션을 쓰지 않는다");
  assert.ok(/animation:none/.test(rule) && /outline:/.test(rule));
  assert.ok(!/(^|;)\s*(width|height|margin|padding|border)\s*:/.test(rule), "레이아웃(크기·여백)을 바꾸지 않는다");
});

test("PR8: 질문 따라가기는 한 번 따라가면 그 화면에서 멈춘다(홈↔조건 고르기 이동 루프 없음)", () => {
  for (const q of [COMPANIONS, MOOD, RETURN]) {
    for (const view of ["mates", "hello", "home", "plan", "setup"]) {
      for (const left of [null, q.question_id]) {
        const once = F.viewForQuestion(view, q, left, true);
        const twice = F.viewForQuestion(once, q, left, true);
        assert.strictEqual(twice, once, view + " → " + once + " → " + twice);
        assert.strictEqual(F.guardView(once, true), once);
      }
    }
  }
});

// --- PR9: [조건 고르기] 진입 시 첫 질문 열기 -------------------------------------

test("PR9: [조건 고르기]에 들어오면 첫 질문을 한 번만 연다(열린 질문·답·후보·이미 물은 여행이면 안 연다)", () => {
  const base = { tripId: "t1", question: null, hasCompanions: false, hasList: false, askedFor: null };
  assert.strictEqual(F.shouldAskOnPlan(base), true);
  assert.strictEqual(F.shouldAskOnPlan(Object.assign({}, base, { question: COMPANIONS })), false);
  assert.strictEqual(F.shouldAskOnPlan(Object.assign({}, base, { hasCompanions: true })), false);
  assert.strictEqual(F.shouldAskOnPlan(Object.assign({}, base, { hasList: true })), false);
  assert.strictEqual(F.shouldAskOnPlan(Object.assign({}, base, { askedFor: "t1" })), false); // 같은 여행에서 두 번째는 안 나간다
  assert.strictEqual(F.shouldAskOnPlan(Object.assign({}, base, { askedFor: "t0" })), true); // 새 여행이면 다시
  assert.strictEqual(F.shouldAskOnPlan(Object.assign({}, base, { tripId: null })), false);
  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(/function openPlan\(\)[\s\S]*?askFirstOnPlan\(\)/.test(js) && js.includes('mutate("POST", tripPath("/ask"), { key: "companions" })'));
});


// --- 팀원 주행 시연 통합(codex/travel-mate-demo) -------------------------------------------------
test("주행 시연(#204, 팀원 기능이 기본): travel.html에서 늘 켜지고, 여행 시작 본문·지도·API 주소를 이렇게 정한다", () => {
  const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
  const code = fs.readFileSync(path.join(__dirname, "ride.js"), "utf8");
  // 주소에 아무것도 없어도 패널을 만든다(?ride 같은 켜기 스위치 없음)
  const doc = new Proxy({}, { get(_, key) { throw new Error("document touched: " + String(key)); } });
  assert.throws(() => vm.runInNewContext(code, { window: {}, location: { search: "", pathname: "/travel.html" }, URLSearchParams, document: doc }), /document touched/);
  assert.ok(!/ride"\)!==|q\.get\("ride"\)/.test(code));
  // 새 여행 주소는 받은 api를 넘긴다(시연 스크립트 ?api=… 화면에서 새 여행을 열어도 같은 서버)
  assert.match(code, /const rideQuery=extra=>new URLSearchParams\(\{\.\.\.\(q\.get\("api"\)\?\{api:q\.get\("api"\)\}:\{\}\),\.\.\.extra\}\);/);
  assert.equal((code.match(/rideQuery\(\{/g) || []).length, 2);
  // 지도 iframe(8765)이 한 번 응답하지 않으면 다음 지도부터는 빈 칸으로 기다리지 않는다(깜빡임 방지)
  assert.match(code, /if\(mapDown\)target\.useCanvas\(\)/);
  assert.match(code, /else setTimeout\(target\.useCanvas,9000\)/);
  assert.ok(!/animation:[^;]*infinite/.test(code)); // 반복 애니메이션 없음(#200)
  const js = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.ok(!/Ride\.on\b/.test(js));
  // 여행 시작: 지역 출발(start, 1.6.5)·spec 처리는 F.tripBody, 그 위에 주행 시연의 출발지·출발 시각(departure, 1.6.9)
  assert.match(js, /Object\.assign\(F\.tripBody\(sessionId, start, SPEC\), Ride\.trip\(\)\)/);
  // API 기본 주소: 팀원 실행기(화면 5512)는 8013, 시연 스크립트(5500)·그 밖은 8000
  assert.match(js, /var fallback = location\.port === "5512" \? "http:\/\/127\.0\.0\.1:8013" : "http:\/\/127\.0\.0\.1:8000";/);
  assert.match(js, /btn\("코스 비교", function \(\) \{ ui\.tab="pick"; ui\.manualList=false; render\(\); \}/);
  assert.ok(!js.includes('btn("맞춤 코스"'));
  const html = fs.readFileSync(path.join(__dirname, "travel.html"), "utf8");
  assert.ok(html.indexOf('src="ride.js"') > 0 && html.indexOf('src="ride.js"') < html.indexOf('src="travel.js"'));
});


test("화면 문장 소리: manifest에 그 글이 있으면 voice/ 주소, 없거나 글이 바뀌면 null(기기 목소리)", () => {
  const JAM = "앞쪽 도로가 막혀 20분 정도 늦어질 것 같아요. 귀가 시간을 다시 계산할게요.";
  const manifest = { [JAM]: "0123456789abcdef.mp3" };
  assert.strictEqual(F.screenVoiceUrl(JAM, manifest), "voice/0123456789abcdef.mp3");
  assert.strictEqual(F.screenVoiceUrl(JAM, {}), null); // 소리를 아직 안 만들었다
  assert.strictEqual(F.screenVoiceUrl(JAM, undefined), null); // manifest.js를 못 읽었다
  assert.strictEqual(F.screenVoiceUrl(JAM.replace("20분", "30분"), manifest), null); // 글이 바뀌었다
  assert.strictEqual(F.screenVoiceUrl(JAM, { [JAM]: "../x.mp3" }), null); // 파일 이름 모양이 아니다
  assert.strictEqual(F.screenVoiceUrl("toString", manifest), null);
});

test("화면 문장 소리: announce에 speech_url이 있으면 그 주소로, 없으면 기기 목소리로 읽는다", () => {
  const spoken = [];
  const bridge = { speak: (text, id, opts) => spoken.push([text, id, opts]), cancelSpeech: () => {} };
  const talk = createTalk({ bridge, uuid: () => "u", sessionId: "s", observed: () => ({}), canSend: () => true,
    canSendWords: () => true, postTurn: () => Promise.resolve(), postCancel: () => Promise.resolve(),
    onSent() {}, onReply() {}, onNotice() {}, onChange() {}, speechUrl: (id) => "/v1/speech/" + id });
  talk.announce({ text: "a", rideEvent: true, speech_url: "voice/0123456789abcdef.mp3" }, "ride-1");
  talk.stopSpeech();
  talk.announce({ text: "b", rideEvent: true, speech_url: null }, "ride-2");
  talk.stopSpeech();
  talk.announce({ text: "c", speech_id: "sp-1" }, "x"); // 서버 문장은 그대로
  assert.deepStrictEqual(spoken, [["a", "ride-1", { speech_url: "voice/0123456789abcdef.mp3" }], ["b", "ride-2", undefined],
    ["c", "x", { speech_url: "/v1/speech/sp-1" }]]);
  talk.dispose();
});

test("[ui] YJ3-3: '일시정지'가 둘이던 것을 나눔: 음성은 '안내 멈춤'(스피커 끔 아이콘), 주행은 '주행 일시정지'", () => {
  const fs = require("node:fs"), path = require("node:path");
  const read = (n) => fs.readFileSync(path.join(__dirname, n), "utf8");
  assert.ok(read("travel.html").includes('data-icon="volume-x"></span><span>안내 멈춤'));
  assert.ok(!read("travel.js").includes('"안내 일시정지"'));
  assert.ok(read("ride.js").includes('"주행 일시정지"'));
  assert.ok(!/[^가-힣]"일시정지"\)/.test(read("ride.js")));
});

test("[ux] YJ3-2: 조건 화면에서 버튼으로 답하면 요약을 한 번 보여 주고 [추천 코스 보기]로 넘어간다(말로 답하면 예전처럼 바로 간다)", () => {
  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(js.includes('if (ui.view === "plan") ui.planHold = true;'));
  assert.ok(js.includes('if (ui.view === "plan" && ui.planHold) ui.planReady = true;'));
  assert.ok(js.includes('else if (["home", "setup", "plan"].indexOf(ui.view) >= 0) ui.view = "places";')); // 말·그 밖의 화면은 그대로
  assert.ok(js.includes('F.planCourseButton(ui.planReady, !!state.list) === "view"') && js.includes('primary("추천 코스 보기"'));
  assert.ok(js.includes("ui.planHold = false; ui.planReady = false;")); // 화면을 떠나면 대기를 푼다
});

test("[ui] YJ3-1: 조건·설정 말풍선은 3초 뒤 접고, 펼쳐진 동안에도 아래 버튼 클릭을 막지 않는다", () => {
  const css = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.css"), "utf8");
  assert.match(css, /\[data-view=settings\]\) \.gm-bubble\{[^}]*pointer-events:none/);
  assert.strictEqual(F.bubbleMs("settings"), 2000);
});

test("[ux] YJ3-5: '다음 추천'인데 넘길 쪽이 하나뿐이면 화면이 그대로인 이유를 알린다", () => {
  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(js.includes('if (count <= 1 && /^(next|prev)_recommendation$/.test(action.action)) { say("mate", F.ONLY_ONE_PAGE); return; }'));
  assert.match(F.ONLY_ONE_PAGE, /마지막 추천이에요\. 조건을 바꿔 볼까요\?/);
  assert.ok(js.includes('say("mate", F.nextRecOffView('));
  assert.match(F.NOT_PLACES_VIEW, /추천 목록 화면/);
  assert.strictEqual(F.turnPage(0, 3, 1), 1); // 주제가 여러 쪽이면 기존대로 넘긴다
  assert.strictEqual(F.themePages({ candidates: [{}, {}] }).length, 1);
});

test("[ui] YJ3-4: 같은 반응 문장이 반응 시간 안에 다시 오면 기록에 두 번 남기지 않는다", () => {
  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  assert.ok(js.includes("if(reaction===said&&reactionTimer)return;"));
  // 기본 시연 순서: 구간당 상황별 한 번만 말한다(다른 구간·수동 버튼은 그대로)
  assert.ok(js.includes('const once=key+"|"+legIndex+"|"+kind;'));
  assert.ok(js.includes("if(!autoSpoken.has(once)){autoSpoken.add(once);react(kind);}"));
  assert.ok(js.includes("const autoSpoken=new Set();"));
});

test("[ui] YJ4: 코스 카드·지도 줄에 개발 용어('구간표')를 내지 않고 '예상 시간 기준'으로 쉽게 쓴다", () => {
  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  assert.ok(!js.includes("구간표 기준") && !js.includes("시연 구간표 ·"));
  assert.ok(js.includes('"예상 시간 기준 · "') && js.includes("실시간 도로를 못 받아 예상 시간 기준"));
});

test("[ux] 도로 조회가 실패해도 주행이 멈추지 않고 예상 경로·예상 시간으로 계속 간다(5500 /road 실패 대비)", () => {
  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  // 실패(legs 없음)이면 방문지를 직선으로 이은 구간을 만들어 차가 움직이게 한다. 좌표가 없는 코스(missing)만 멈춘다
  assert.ok(js.includes('}else if(window.MateFlow.roadOutcome(m.route,null,m.missing).kind==="estimate"){'));
  assert.ok(js.includes("frame.lines=frame.payload.paths=window.MateFlow.roadOutcome(m.route,null,m.missing).lines;"));
  assert.ok(js.includes("frame.payload.roads=false;frame.estimated=true;"));
  assert.ok(js.includes("}else frame.failed=true;"));
  // 안내: 한 번만, 쉬운 말로
  assert.ok(js.includes('const ESTIMATE_SAY="실시간 도로 정보를 못 받아 예상 시간으로 안내할게요.";'));
  assert.ok(js.includes("if(estimateSpoken!==id){estimateSpoken=id;"));
  // 예상 경로의 길이·시간은 서버에 도로 값으로 보내지 않는다
  assert.ok(js.includes("frame?.lines&&road&&!frame.estimated?road.map("));
  assert.ok(js.includes('frame.estimated?"예상 경로 · 예상 시간 기준"'));
});

// --- #231 보강: 도로 조회 실패 분기를 순수 함수로 검증(ride.js는 이 함수를 그대로 쓴다) ---------------
const ROUTE = [[127.0, 37.5], [127.1, 37.6], [127.2, 37.7]];

test("[ux] 도로 실패(legs 없음·null): 직선 예상 경로를 만들고 멈추지 않는다(c)", () => {
  const out = F.roadOutcome(ROUTE, null, false);
  assert.strictEqual(out.kind, "estimate");
  assert.deepStrictEqual(out.lines, [[ROUTE[0], ROUTE[1]], [ROUTE[1], ROUTE[2]]]); // 구간마다 시작→끝 2점
  assert.strictEqual(F.roadOutcome(ROUTE, undefined, false).kind, "estimate");
});

test("[ux] 좌표가 없는 코스(missing)나 점이 부족한 경로는 예전처럼 멈춘다(예상 경로를 만들지 않는다)", () => {
  assert.strictEqual(F.roadOutcome(ROUTE, null, true).kind, "failed");
  assert.strictEqual(F.roadOutcome([ROUTE[0]], null, false).kind, "failed");
  assert.strictEqual(F.roadOutcome(null, null, false).kind, "failed");
  assert.strictEqual(F.roadOutcome(ROUTE, null, true).lines, null);
});

test("[ux] 정상 경로 회귀: 도로가 오면 새 분기는 쓰이지 않고 도로 선을 그대로 쓴다(2)", () => {
  const legs = [{ path: [[127.0, 37.5], [127.03, 37.52], [127.1, 37.6]], seconds: 600, meters: 9000 },
    { path: [[127.1, 37.6], [127.2, 37.7]], seconds: 500, meters: 8000 }];
  const out = F.roadOutcome(ROUTE, legs, false);
  assert.strictEqual(out.kind, "road");
  assert.deepStrictEqual(out.lines, [legs[0].path, legs[1].path]);
  // ride.js의 분기 순서: 도로(legs)가 먼저, 예상 경로는 그 다음 else-if, 그 밖은 failed
  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  assert.ok(js.indexOf("if(legs){") > 0 && js.indexOf("if(legs){") < js.indexOf('roadOutcome(m.route,null,m.missing).kind==="estimate"'));
  assert.ok(js.indexOf('roadOutcome(m.route,null,m.missing).kind==="estimate"') < js.indexOf("}else frame.failed=true;"));
});

test("[ux] 도로 실패 때 차 진행(b): 도로 시간이 없으면 예상 시간(legPlanMin) 기준으로 ratio가 오른다, 도로 시간이 있으면 그대로", () => {
  assert.strictEqual(F.legSeconds(0, 20, 1), 20);            // 도로 없음 → 예상 20분 = 20초(시연 속도 1)
  assert.strictEqual(F.legSeconds(undefined, 0, 1), 10);     // 예상 시간도 없으면 10
  assert.strictEqual(F.legSeconds(0, 500, 1), 90);           // 상한 90초
  assert.strictEqual(F.legSeconds(0, 1, 1), 8);              // 하한 8초
  assert.strictEqual(F.legSeconds(600, 20, 1), 10);          // 도로 600초 = 10분 → 10초(정상 경로는 예전과 같은 값)
  let ratio = 0;
  const legSec = F.legSeconds(0, 20, 1);
  for (let i = 0; i < 10; i++) ratio = F.advanceRatio(ratio, 1000, legSec);
  assert.ok(Math.abs(ratio - 0.5) < 1e-9);                   // 10초 뒤 절반
  for (let i = 0; i < 20; i++) ratio = F.advanceRatio(ratio, 1000, legSec);
  assert.strictEqual(ratio, 1);                              // 1을 넘지 않는다
});

test("[ux] 안내 문장은 같은 경로에서 한 번만(d), 정지 문구로 가지 않는다(a)", () => {
  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  assert.strictEqual((js.match(/speak\(ESTIMATE_SAY\)/g) || []).length, 1);
  assert.ok(js.includes("if(estimateSpoken!==id){estimateSpoken=id;"));       // 같은 경로 id면 다시 말하지 않는다
  // 예상 경로가 생기면 frame.lines가 채워져 '정차 중 · 도로 다시 조회'(frame.lines?.[car.leg] 없음 분기)로 가지 않는다
  assert.ok(js.includes("if(!frame.lines?.[car.leg]){"));
  assert.ok(js.includes("frame.lines=frame.payload.paths=window.MateFlow.roadOutcome(m.route,null,m.missing).lines;"));
});

test("[ux] YJ5-2: 두 번째 이후 재승인(변경안 화면)에서도 보고 문장을 말하고 기록한다", () => {
  assert.strictEqual(F.rideSpeakOk("course", false, false, "문장"), true);
  assert.strictEqual(F.rideSpeakOk("course", true, false, "문장"), false);     // 코스 화면에서 질문이 열려 있으면 말하지 않는다(기존)
  assert.strictEqual(F.rideSpeakOk("review", true, false, "문장"), true);      // 변경안 화면은 질문(이대로 갈까요?)이 열려 있어도 말한다
  assert.strictEqual(F.rideSpeakOk("review", false, true, "문장"), false);     // 듣는 중이면 말하지 않는다
  assert.strictEqual(F.rideSpeakOk("places", false, false, "문장"), false);
  assert.strictEqual(F.rideSpeakOk("review", false, false, ""), false);
  const fs = require("node:fs"), path = require("node:path");
  const ride = fs.readFileSync(path.join(__dirname, "ride.js"), "utf8");
  assert.ok(ride.includes('(view!=="course"&&!(text&&view==="review")))return;'));
  assert.ok(fs.readFileSync(path.join(__dirname, "travel.js"), "utf8").includes("F.rideSpeakOk(ui.view, !!ui.question, !!ui.listening, text)"));
});

test("[ux] YJ5-3: '가장 일찍 귀가'는 귀가 시간을 넘기지 않는 코스에만, 자정 넘은 귀가는 저녁보다 늦다", () => {
  // 밤 9시 조건: A 00:12(귀가 주의), B 20:40, C 20:55 → A에는 붙지 않고 B에 붙는다(문자열 정렬이면 00:12가 가장 이르다고 잘못 나옴)
  const t = F.courseTags([{ i: 0, drive: 200, eta: "00:12", warnings: ["return_by"] }, { i: 1, drive: 190, eta: "20:40", warnings: [] }, { i: 2, drive: 210, eta: "20:55", warnings: [] }]);
  assert.deepStrictEqual(t[0] || [], []);
  assert.ok(t[1].includes("가장 일찍 귀가") && t[1].includes("운전 가장 짧음"));
  assert.ok(!(t[2] || []).includes("가장 일찍 귀가"));
  // 전부 귀가 주의면 '가장 일찍 귀가'는 아무에게도 붙지 않는다(운전 가장 짧음은 그대로)
  const all = F.courseTags([{ i: 0, drive: 100, eta: "21:54", warnings: ["return_by"] }, { i: 1, drive: 120, eta: "18:39", warnings: ["return_by"] }]);
  assert.deepStrictEqual(all[0], ["운전 가장 짧음"]);
  assert.ok(!all[1]);
  assert.ok(F.etaKey("00:30") > F.etaKey("23:50") && F.etaKey("18:00") < F.etaKey("21:00"));
  assert.deepStrictEqual(F.courseTags([{ i: 0, drive: 1, eta: "18:00", warnings: [] }]), {}); // 코스가 하나면 꼬리표 없음
  assert.ok(require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8").includes("window.MateFlow.courseTags(valid)"));
});

test("[ux] YJ5-4: '다음 추천' 안내가 안 나오던 두 경로 — 코스 화면(서버가 ui_action 없이 거절)과 추천 목록(대화 기록에 안 보이던 system 줄)", () => {
  assert.strictEqual(F.nextRecMissNotice("다음 추천 보여줘", "course"), F.NOT_PLACES_VIEW);
  assert.strictEqual(F.nextRecMissNotice("다른 추천 보여 줘", "plan"), F.NOT_PLACES_VIEW);
  assert.strictEqual(F.nextRecMissNotice("다음 추천 보여줘", "places"), null);   // 추천 목록은 runUiAction이 처리
  assert.strictEqual(F.nextRecMissNotice("지도 보여줘", "course"), null);
  assert.strictEqual(F.nextRecMissNotice(null, "course"), null);
  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(js.includes("var miss = F.nextRecMissNotice(text, ui.view, state.list ? F.themePages(state.list).length : undefined);"));
  assert.ok(!js.includes('say("system", F.ONLY_ONE_PAGE)'));
});

test("YJ5-5: 장소 꼬리표 숨김·버튼 전용 안내·모서리 말풍선 시간", () => {
  const L = require("./logic.js");
  assert.strictEqual(L.stripPlaceTag("안동 하회마을 [유네스코 세계유산]"), "안동 하회마을");
  assert.strictEqual(L.stripPlaceTag("성산일출봉"), "성산일출봉");
  assert.strictEqual(L.stripPlaceTag("[전부 태그]"), "[전부 태그]");
  assert.strictEqual(L.stripPlaceTag(null), "");
  const st = { names: {} };
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "logic.js"), "utf8");
  assert.ok(src.includes("stripPlaceTag(c.place.name)") && src.includes("stripPlaceTag(stop.place.name)"));
  assert.ok(st && F.BUTTON_PICK_HINT === "버튼으로 골라 주세요");
  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(js.includes('now === "idle" && !canSendWords() ? F.BUTTON_PICK_HINT'));
  assert.strictEqual(F.bubbleMs("plan"), 2000);
});

// --- 주행 화면 지도 하얗게 빔 대응(YJ 5차): 한국 범위 검증·레벨 제한·타일 감시 -------------------------------
test("[ui] 지도: 한국 범위([경도,위도] 124~132, 33~39) 밖·순서 바뀜·NaN 좌표는 쓰지 않는다", () => {
  assert.strictEqual(F.koreaPoint([129.35, 35.54]), true);
  assert.strictEqual(F.koreaPoint([35.54, 129.35]), false);   // 위·경도 순서가 바뀐 값
  assert.strictEqual(F.koreaPoint([139.7, 35.7]), false);     // 일본 쪽
  assert.strictEqual(F.koreaPoint([135, 40]), false);         // 동해 쪽
  assert.strictEqual(F.koreaPoint([NaN, 35]), false);
  assert.strictEqual(F.koreaPoint(null), false);
  assert.strictEqual(F.koreaPoint([127]), false);
});

test("[ui] 지도: 지도 창에 보낼 값에서 한국 밖 핀·선·우회선·도로 기하를 빼고 입력은 바꾸지 않는다", () => {
  const input = { pins: [{ xy: [129.3, 35.5], kind: "start" }, { xy: [35.5, 129.3], kind: "cand" }, { xy: [139.7, 35.7] }],
    paths: [[[129.3, 35.5], [129.4, 35.6], [200, 35]], [[129.3, 35.5]]], detour: [[129.3, 35.5], [0, 0]],
    geometry: [[[129.3, 35.5], [129.4, 35.6]], null, [[0, 0], [1, 1]]], roads: true, inset: 80 };
  const snapshot = JSON.stringify(input);
  const out = F.cleanMapPayload(input);
  assert.strictEqual(JSON.stringify(input), snapshot);
  assert.deepStrictEqual(out.pins.map((p) => p.kind), ["start"]);
  assert.deepStrictEqual(out.paths, [[[129.3, 35.5], [129.4, 35.6]]]);    // 한국 밖 점을 뺀 선, 점이 1개뿐인 선은 버림
  assert.strictEqual(out.detour, null);
  assert.deepStrictEqual(out.geometry, [[[129.3, 35.5], [129.4, 35.6]], null, null]);
  assert.strictEqual(out.roads, true); assert.strictEqual(out.inset, 80); // 나머지 값은 그대로
  assert.deepStrictEqual(F.cleanMapPayload({ roads: false }), { roads: false });  // 핀·선이 없는 값(줌·위치만)도 통과
});

test("[ui] 지도: 확대 레벨은 1~14 안에서만 바꾸고, 타일이 안 뜨면 지도 안에서 최대 2번 다시 요청만 한다", () => {
  assert.strictEqual(F.clampMapLevel(7, 1), 8);
  assert.strictEqual(F.clampMapLevel(1, -1), 1);
  assert.strictEqual(F.clampMapLevel(14, 1), 14);
  assert.strictEqual(F.mapBlankAction(true, 0), "ok");
  assert.strictEqual(F.mapBlankAction(false, 0), "retry");
  assert.strictEqual(F.mapBlankAction(false, 1), "retry");
  assert.strictEqual(F.mapBlankAction(false, 2), "stay");   // 2번 다시 해도 안 뜨면 그대로 둔다(기본 지도로 바꾸지 않는다)
});

test("[ui] 지도: ride.js·console.html이 이 안전장치를 실제로 쓴다(소스 확인)", () => {
  const fs = require("node:fs"), path = require("node:path");
  const ride = fs.readFileSync(path.join(__dirname, "ride.js"), "utf8");
  const con = fs.readFileSync(path.join(__dirname, "..", "..", "demo_runtime", "travel", "console.html"), "utf8");
  assert.ok(ride.includes("postMessage(window.MateFlow.cleanMapPayload(frame.payload),qa)"));
  assert.ok(ride.includes("window.MateFlow.koreaPoint(pos)"));
  assert.ok(ride.includes('if(e.data==="map-blank"){frame.ready=false;frame.useCanvas();return;}'));
  assert.ok(con.includes("const inKorea = p =>"));
  assert.ok(!con.includes('parent.postMessage("map-blank"'));   // 자동 기본 지도 전환 없음(오탐 위험)
  assert.ok(con.includes("view.setLevel(Math.min(14, l + 1)); view.setLevel(l);") && con.includes("if (tiles || tries >= 2) return;"));
  assert.ok(con.includes("view.relayout(); view.setCenter(c); watchTiles(") && con.includes("Math.min(14, Math.max(1, view.getLevel()+zoom))"));
  assert.ok(con.includes("watchTiles(fit);") && con.includes('sdk.event.addListener(view, "tilesloaded"'));
});

test("[ui] 배포: 지도 iframe 주소는 localhost에선 전과 같고, 도메인에선 같은 출처의 /map", () => {
  assert.deepStrictEqual(F.mapEndpoint({ hostname: "localhost", port: "5500", origin: "http://localhost:5500" }),
    { origin: "http://localhost:8765", base: "http://localhost:8765" });
  assert.deepStrictEqual(F.mapEndpoint({ hostname: "127.0.0.1", port: "5512", origin: "http://127.0.0.1:5512" }),
    { origin: "http://localhost:8765", base: "http://localhost:8765" });
  assert.deepStrictEqual(F.mapEndpoint({ hostname: "localhost", port: "5513", origin: "http://localhost:5513" }),
    { origin: "http://localhost:8766", base: "http://localhost:8766" });
  assert.deepStrictEqual(F.mapEndpoint({ hostname: "", port: "", origin: "null" }),
    { origin: "http://localhost:8765", base: "http://localhost:8765" });
  assert.deepStrictEqual(F.mapEndpoint({ hostname: "mate.example.com", port: "", origin: "https://mate.example.com" }),
    { origin: "https://mate.example.com", base: "https://mate.example.com/map" });
  const rd = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  assert.ok(rd.includes("window.MateFlow.mapEndpoint(location)") && rd.includes('host.src=qaEnd.base+"/?team-map"'));
  const con = require("node:fs").readFileSync(require("node:path").join(__dirname, "../../demo_runtime/travel/console.html"), "utf8");
  assert.ok(con.includes("from === location.origin"));
});

test("[ux] 다음 추천: 추천이 한 쪽뿐이면 코스 화면에서도 '마지막 추천' 안내, 여러 쪽이면 목록 화면 안내", () => {
  assert.strictEqual(F.ONLY_ONE_PAGE, "지금 보신 게 마지막 추천이에요. 조건을 바꿔 볼까요?");
  assert.strictEqual(F.nextRecOffView(1), F.ONLY_ONE_PAGE);
  assert.strictEqual(F.nextRecOffView(0), F.ONLY_ONE_PAGE);
  assert.strictEqual(F.nextRecOffView(3), F.NOT_PLACES_VIEW);
  assert.strictEqual(F.nextRecOffView(undefined), F.NOT_PLACES_VIEW);
  assert.strictEqual(F.nextRecMissNotice("다음 추천 보여줘", "course", 1), F.ONLY_ONE_PAGE);
  assert.strictEqual(F.nextRecMissNotice("다음 추천 보여줘", "course", 2), F.NOT_PLACES_VIEW);
  assert.strictEqual(F.nextRecMissNotice("다음 추천 보여줘", "places", 1), null);
  const fs = require("node:fs"), path = require("node:path");
  const js = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.ok(js.includes("say(\"mate\", F.nextRecOffView(state.list ?"));
  const list = fs.readFileSync(path.join(__dirname, "../../server/tts/pregen_texts_screen.txt"), "utf8");
  assert.ok(list.includes(F.ONLY_ONE_PAGE));
});

test("[voice] 도착 안내 문장: 장소 데이터 전체가 소리 목록에 있고, 화면과 같은 규칙으로 만든다", () => {
  const fs = require("node:fs"), path = require("node:path");
  const A = require("../../scripts/arrival_texts.js");
  const L = require("./logic.js");
  // 규칙: 꼬리표를 떼고 "<이름>에 도착했어요."(화면 stopName → F.arrivalSay와 같은 함수)
  assert.strictEqual(A.arrivalSentence("안동 하회마을 [유네스코 세계유산]"), "안동 하회마을에 도착했어요.");
  assert.strictEqual(A.arrivalSentence("대왕암공원"), F.arrivalSay("대왕암공원"));
  const js = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.ok(js.includes("return L.stripPlaceTag((stop.place && stop.place.name)"));
  assert.ok(js.includes("F.arrivalSay(l.home ? START_NAME : stopName(l.stop))"));
  // 데이터의 모든 장소(216·64·16곳)와 출발지 이름이 목록에 있다
  const all = A.arrivalTexts();
  assert.ok(all.length >= 216);
  assert.deepStrictEqual(A.missing(), []);
  const list = fs.readFileSync(path.join(__dirname, "../../server/tts/pregen_texts_screen.txt"), "utf8");
  for (const name of ["대왕암공원", "성심당 본점", "울산 태화강역"]) assert.ok(list.includes(name + "에 도착했어요."), name);
  assert.ok(!/\[[^\]]*\]에 도착했어요\./.test(list), "꼬리표 붙은 문장은 목록에 없다");
  assert.ok(L.stripPlaceTag("A [x]") === "A");
});

test("YJ6-2: 장소 이름 표시 자리마다 끝의 [꼬리표]를 뺀다(원본 이름·사진 찾기는 그대로)", () => {
  const note = F.courseNote("a", [{ travel_min: 12, place: { name: "안동 하회마을 [유네스코 세계유산]" } }]);
  assert.equal(note.travel, "첫 곳 안동 하회마을까지 약 12분");
  assert.equal(F.courseNote("a", [{ travel_min: 5, place: { name: "월정교" } }]).travel, "첫 곳 월정교까지 약 5분");
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  for (const piece of [
    "L.stripPlaceTag((c.place && c.place.name) || L.UNKNOWN_NAME)",
    "place.name ? L.stripPlaceTag(place.name) : L.UNKNOWN_NAME",
    "L.stripPlaceTag(v.name || state.names[v.place_id] || L.UNKNOWN_NAME)",
    "m.name ? L.stripPlaceTag(m.name) : L.UNKNOWN_NAME",
    "L.stripPlaceTag(m.offer.name)",
    "L.stripPlaceTag((opt && opt.name) || state.names[placeId] || \"\")",
  ]) assert.ok(src.includes(piece), piece);
  assert.ok(!/h\("b", \{ class: "ltm-place__name" \}, place\.name \|\| /.test(src));
});

test("YJ7: 조건·설정 화면은 말풍선을 띄우지 않는다(버튼을 가림), 다른 화면은 그대로", () => {
  assert.strictEqual(F.bubbleShown("plan", true, "언제까지 돌아올까요?", false), false);
  assert.strictEqual(F.bubbleShown("settings", true, "말", false), false);
  assert.strictEqual(F.bubbleShown("places", true, "말", false), true);
});

test("YJ7: 코스 카드 '여유롭게'에도 이유 한 줄이 붙는다", () => {
  assert.ok(F.courseNote("여유롭게", [{ place: { name: "월정교" }, travel_min: 5 }]).reason);
  for (const n of ["취향 맞춤", "다채롭게"]) assert.ok(F.courseNote(n, []).reason, n);
});

test("YJ7: 코스 카드(ride.js)의 장소 이름에서 [꼬리표]를 뺀다", () => {
  assert.strictEqual(F.placeLabel("안동 하회마을 [유네스코 세계유산]"), "안동 하회마을");
  assert.strictEqual(F.placeLabel("월정교"), "월정교");
  assert.strictEqual(F.placeLabel("[태그]"), "[태그]");
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  assert.ok(src.includes("items.map(c=>window.MateFlow.placeLabel(c.place.name))"));
  assert.strictEqual((src.match(/ordered\.map\(c=>window\.MateFlow\.placeLabel\(c\.place\.name\)\)/g) || []).length, 2);
});

test("YJ7: 조건 화면 카드 스위치는 조건 카드 안에서만 줄여 쓴다(설정 화면 스위치는 그대로)", () => {
  const css = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.css"), "utf8");
  assert.ok(css.includes(".gm-plan__side .gm-switch{margin-top:10px;min-height:56px;padding:8px 18px}"));
  assert.ok(css.includes("gap:16px;width:100%;min-height:76px"));
});

test("조건 화면: 코스 버튼은 하나만(후보가 왔으면 추천 코스 보기, 아니면 맞춤 코스 만들기)", () => {
  assert.equal(F.planCourseButton(true, true), "view");
  assert.equal(F.planCourseButton(true, false), "make");
  assert.equal(F.planCourseButton(false, true), "make");
  assert.equal(F.planCourseButton(false, false), "make");
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(src.includes('F.planCourseButton(ui.planReady, !!state.list) === "view"'));
});

test("비 90% 버튼: 변경안이 열렸을 때만 '변경안은 화면에서 확인하세요', 아니면 바뀐 일정이 없다고 말한다", () => {
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  assert.ok(src.includes('opened=view!=="course"'));
  assert.ok(src.includes('opened?" 반영 · 변경안은 화면에서 확인하세요."'));
  assert.ok(src.includes("바뀐 일정은 없어요"));
});

test("홈 3건+날짜: 지도 카드 단계 문구, 날짜는 오늘, 버튼 가림·모자 잘림 CSS", () => {
  assert.strictEqual(F.driveCardTitle(3, 1), "승인 대기 · 코스 초안"); // 확정 코스가 있어도 초안이 걸려 있으면 상단 칩과 같은 단계
  assert.strictEqual(F.driveCardTitle(3, 0), "확정 코스");
  assert.strictEqual(F.driveCardTitle(0, 0), "코스를 고르는 중");
  assert.strictEqual(F.driveCardTitle(0, 2), F.PENDING_COURSE);
  const clock = { basis_clock: "sim", now: "2026-12-19T10:30:00+09:00", frozen: true };
  const now = Date.parse("2026-12-22T01:40:00Z");
  assert.strictEqual(F.dateShown(clock, now).date.getTime(), now); // 날짜 글자는 기기의 오늘
  assert.strictEqual(F.clockShown(clock, now).date.toISOString(), "2026-12-19T01:30:00.000Z"); // 시각(시연 시계)은 그대로
  const read = (f) => require("node:fs").readFileSync(require("node:path").join(__dirname, f), "utf8");
  const js = read("travel.js"), css = read("travel.css");
  assert.ok(js.includes("F.driveCardTitle(state.itineraryVersion, state.proposals.length)") && js.includes("pending: F.PENDING_COURSE"));
  assert.ok(js.includes("F.dateShown(ui.clock, Date.now()).date"));
  assert.ok(css.includes(".gm-drivecard{position:absolute;z-index:3;") && css.includes(".ltm-card--map{padding:0;overflow:hidden;isolation:isolate;"));
  assert.ok(css.includes("[data-view=home] .ltm-mate{--mate-w:330px;right:556px;top:36px;"));
});

test("메이트 캐릭터: 떠 있는 메이트와 창은 지금 모드의 캐릭터를 쓴다(Travel 모습은 그대로)", () => {
  for (const k of ["Travel", "Content", "Care", "ThinQ"]) assert.strictEqual(F.mateKey(k), k);
  assert.strictEqual(F.mateKey("daily"), "Travel");
  assert.strictEqual(F.mateKey(undefined), "Travel");
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  assert.ok(src.includes("floatMateKey !== key") && src.includes("mateFigure(key, F.floatFace(\"idle\"))"));
  assert.strictEqual((src.match(/dialogMate\(/g) || []).length, 5); // 정의 1 + 창 4곳
  assert.ok(!/gm-dialog__mate[^\n]*mateFigure\("Travel"/.test(src));
});

test("코스를 바꿔 볼 때: 코스 비교 중에는 한 코스의 도로선(paths)을 지도에 보내지 않아 이전 코스 선이 남지 않는다", () => {
  const a = [[129.3, 35.5], [129.2, 35.8]], b = [[129.3, 35.5], [129.4, 35.6]];
  const cmp = F.cleanMapPayload({ options: [a, b], selected: 1, geometry: [a, b], paths: [a], pins: [], roads: true });
  assert.deepStrictEqual(cmp.paths, []); // 처음 코스(A)의 선을 더 보내지 않는다
  assert.deepStrictEqual(cmp.geometry, [a, b]); // 선택은 geometry[selected]로만 그린다
  const single = F.cleanMapPayload({ paths: [a, b], pins: [] });
  assert.strictEqual(single.paths.length, 2); // 코스 비교가 아니면(주행) 예전 그대로
  const fs = require("node:fs"), path = require("node:path");
  const html = fs.readFileSync(path.join(__dirname, "..", "..", "demo_runtime", "travel", "console.html"), "utf8");
  assert.ok(html.includes("for (const line of comparison ? [] : paths)"));
});

// --- 화면이 만든 문장: 소리가 없으면 기기 음성 대신 자막만 -------------------------------------
function captionWorld(failAudio) {
  const said = [], opened = [], events = [];
  function FakeAudio(url) {
    opened.push(url);
    this.pause = () => {};
    this.play = () => { setImmediate(() => (failAudio ? this.onerror && this.onerror() : this.onended && this.onended())); return Promise.resolve(); };
  }
  function Utterance(text) { this.text = text; }
  const synth = { cancel() {}, speak(line) { said.push(line.text); setImmediate(() => line.onend && line.onend()); } };
  const target = new EventTarget();
  target.addEventListener("mate:bridge", (e) => events.push([e.detail.name, e.detail.turn_id]));
  const made = B.createLaptopBridge({ target, now: () => 1, Audio: FakeAudio, speechSynthesis: synth, SpeechSynthesisUtterance: Utterance });
  return { bridge: made.bridge, said, opened, events };
}

test("자막만: 화면 문장(caption_only)이고 소리 주소가 없으면 기기 음성 없이 tts_done만", async () => {
  const w = captionWorld(false);
  w.bridge.speak("값이 열린 문장", "c1", { caption_only: true });
  for (let i = 0; i < 4; i += 1) await tick();
  assert.deepStrictEqual(w.said, []);
  assert.deepStrictEqual(w.opened, []);
  assert.deepStrictEqual(w.events, [["tts_done", "c1"]]);
});

test("자막만이 아닌 경로는 그대로: 일반 문장은 기기 음성, 소리 주소가 있으면 그 소리, 받지 못하면 기기 음성", async () => {
  const plain = captionWorld(false);
  plain.bridge.speak("서버 문장", "p1");                      // 서버 소리 없는 일반 문장(예전 그대로)
  for (let i = 0; i < 4; i += 1) await tick();
  assert.deepStrictEqual(plain.said, ["서버 문장"]);
  const mp3 = captionWorld(false);
  mp3.bridge.speak("미리 만든 문장", "m1", { speech_url: "voice/0123456789abcdef.mp3", caption_only: true });
  for (let i = 0; i < 4; i += 1) await tick();
  assert.deepStrictEqual(mp3.opened, ["voice/0123456789abcdef.mp3"]);
  assert.deepStrictEqual(mp3.said, []);
  const broken = captionWorld(true);
  broken.bridge.speak("서버 소리가 실패", "b1", { speech_url: "http://api/v1/speech/x" }); // 서버 문장은 무음으로 만들지 않는다
  for (let i = 0; i < 4; i += 1) await tick();
  assert.deepStrictEqual(broken.said, ["서버 소리가 실패"]);
});

test("자막만: 읽는 중 멈추면 tts_done이 오지 않고(tts_stopped), 화면 문장만 caption_only를 붙인다", async () => {
  const w = captionWorld(false);
  w.bridge.speak("값이 열린 문장", "c2", { caption_only: true });
  w.bridge.cancelSpeech();
  for (let i = 0; i < 4; i += 1) await tick();
  assert.deepStrictEqual(w.events, [["tts_stopped", "c2"]]);
  const fs = require("node:fs"), path = require("node:path");
  const talk = fs.readFileSync(path.join(__dirname, "talk.js"), "utf8");
  assert.ok(talk.includes("else if (reply.screen_text) bridge.speak(text, id, { caption_only: true });"));
  assert.ok(talk.indexOf("reply.speech_url) bridge.speak") < talk.indexOf("reply.screen_text") && talk.indexOf("reply.speech_id && options.speechUrl") < talk.indexOf("reply.screen_text"));
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.strictEqual((code.match(/screen_text: ?true/g) || []).length, 2); // 주행 반응·화면이 직접 하는 말(speakScreen)
  assert.ok(!/talk\.announce\((result|next|later|event)[^\n]*screen_text/.test(code)); // 서버 응답(announce)에는 붙이지 않는다
});

test("카카오 지도 긴급: 코스 비교 중 기본 지도 핀은 고른 코스 방문지뿐, 두 지도 전환은 한 곳, 실패는 몇 번 다시 불러 본다", () => {
  const start = { key: "start", kind: "start", xy: [129.3, 35.5], name: "출발" };
  const a = [[129.3, 35.5], [129.2, 35.8], [129.1, 35.9], [129.3, 35.5]], b = [[129.3, 35.5], [129.4, 35.6], [129.3, 35.5]];
  const pa = F.comparePins([a, b], 0, start), pb = F.comparePins([a, b], 1, start);
  assert.deepStrictEqual(pa.map((p) => [p.kind, p.number || 0]), [["start", 0], ["stop", 1], ["stop", 2]]);
  assert.deepStrictEqual(pb.map((p) => p.kind), ["start", "stop"]);
  assert.ok(pa.every((p) => p.kind === "start" || p.kind === "stop")); // 후보 핀(cand·hint)은 섞지 않는다
  assert.strictEqual(F.comparePins(null, 0, start), null);
  assert.strictEqual(F.comparePins([a], 3, start), null);
  assert.strictEqual(F.mapSurface(true), "kakao");
  assert.strictEqual(F.mapSurface(false), "canvas");
  assert.ok(F.mapRetryDue(0) && F.mapRetryDue(2) && !F.mapRetryDue(3));
  const src = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  assert.strictEqual((src.match(/\.style\.visibility=/g) || []).filter(Boolean).length <= 4, true);
  assert.ok(src.includes("surface(frame,true)") && src.includes("surface(target,false)"));
  assert.ok(src.includes('e.data==="map-failed"){frame.useCanvas();retryMap(frame)'));
  assert.ok(src.includes("setTimeout(target.useCanvas,9000)"));
});

// --- 첫 화면(S1) 제목: 216곳은 새 제목, 명세 대본(spec)은 명세 문구 ---------------------------------
test("S1 제목: 216곳 화면은 '오늘은 어떤 메이트가 필요하세요?', spec 대본 모드는 명세 문구 그대로", () => {
  assert.strictEqual(F.mateTitle(false), "오늘은 어떤 메이트가 필요하세요?");
  assert.strictEqual(F.mateTitle(true), "오늘 차 안에서 뭘 하고 싶으세요?");
  const fs = require("node:fs"), path = require("node:path");
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.ok(code.includes('h("h1", {}, F.mateTitle(SPEC)),'));
  assert.ok(!code.includes('h("h1", {}, "오늘 차 안에서 뭘 하고 싶으세요?")'));
  assert.ok(/var SPEC = params\.get\("scenario"\) === "spec";/.test(code));
  assert.deepStrictEqual(F.MATES.map((m) => m[2]), ["음악을 듣고 싶을 때", "잠깐 쉬고 싶을 때", "집 안 가전이 궁금할 때", "가볍게 떠나고 싶을 때"]); // 카드 설명은 그대로
});

test("[voice] 코스 비교 화면(초안 전) 말 빼기·추가: 고른 카드로 [코스 확인]과 같은 길로 초안을 먼저 만들고 같은 말을 보낸다(2026-12-22 평가 화면 건)", () => {
  // 주인 보고: B 카드(첨성대)에서 말로 빼고 더했는데 그대로 확정·주행·여행 기록까지 첨성대 1곳. 초안이 없을 때 서버는 이 말을 바꾸지 못한다
  const edits = { "첨성대 빼 줘": ["remove", "첨성대"], "첨성대 빼줘": ["remove", "첨성대"], "첨성대는 빼고 가자": ["remove", "첨성대"],
    "첨성대 제외해 줘": ["remove", "첨성대"], "첨성대 빼 주세요.": ["remove", "첨성대"], "첨성대를 빼 줘": ["remove", "첨성대"],
    "대릉원 추가해 줘": ["add", "대릉원"], "대릉원도 넣어 줘": ["add", "대릉원"], "대릉원 넣어주세요": ["add", "대릉원"],
    "대릉원을 추가해줘": ["add", "대릉원"], "성심당 본점 추가해 주세요": ["add", "성심당 본점"] };
  Object.keys(edits).forEach((t) => assert.deepStrictEqual(F.courseEditFromSpeech(t), { op: edits[t][0], name: edits[t][1] }, t));
  // 이름이 없거나, 묻는 말이거나, 장소가 아닌 것(코스·조건·번호)이거나, 빼기와 더하기를 한 말에(서버 몫)는 화면이 알아보지 않는다
  ["빼 줘", "추가해 줘", "가는 길에 한 곳 들르자", "첨성대 빼 줘?", "B 코스 빼 줘", "조건 빼 줘", "비 오는 조건 빼 줘", "2번 빼 줘",
    "한 곳 더 넣어 줘", "첨성대 빼고 대릉원 넣어 줘", "첨성대 말고 대릉원 추가해 줘", "첨성대 대신 대릉원 넣어 줘", "", null]
    .forEach((t) => assert.strictEqual(F.courseEditFromSpeech(t), null, String(t)));

  // 어느 카드에: 고른 카드. 빼는 곳이 고른 카드에 없고 다른 카드에만 있으면 어느 카드인지 모호하다 → 가로채지 않는다(서버가 되묻는다)
  const cards = [["성심당 본점", "대릉원"], ["첨성대"], ["월정교", "대릉원 [영상 찜]"]];
  assert.strictEqual(F.courseEditTarget({ op: "remove", name: "첨성대" }, cards, 1), true);
  assert.strictEqual(F.courseEditTarget({ op: "remove", name: "대릉원" }, cards, 1), false);
  assert.strictEqual(F.courseEditTarget({ op: "remove", name: "대릉원" }, cards, 2), true);   // 꼬리표([영상 찜])는 보지 않는다
  assert.strictEqual(F.courseEditTarget({ op: "remove", name: "성심당" }, cards, 0), true);   // 부르는 이름
  assert.strictEqual(F.courseEditTarget({ op: "remove", name: "불국사" }, cards, 1), true);   // 어디에도 없는 곳: 서버 응답 그대로
  assert.strictEqual(F.courseEditTarget({ op: "add", name: "대릉원" }, cards, 1), true);
  assert.strictEqual(F.courseEditTarget({ op: "add", name: "대릉원" }, cards, -1), false);    // 고른 카드가 없으면 가로채지 않는다
  assert.strictEqual(F.courseEditTarget(null, cards, 1), false);

  // 초안을 만든 뒤 보낼 말: 30초 안에 열린 초안에만(늦게 열린 초안·실패한 [코스 확인]에는 보내지 않는다)
  assert.strictEqual(F.pendingEditDue({ text: "첨성대 빼 줘", at: 1000 }, 1000 + 29000), true);
  assert.strictEqual(F.pendingEditDue({ text: "첨성대 빼 줘", at: 1000 }, 1000 + 31000), false);
  assert.strictEqual(F.pendingEditDue(null, 1000), false);

  // 다시 보내기: 화면 가로채기 없이 처음과 같은 입력 방식으로 서버에 보낸다(서버가 초안을 고치고 승인 질문을 건다)
  let intercepted = 0;
  const { talk, turns } = talkSetup({ intercept: () => { intercepted++; return true; } });
  talk.resend("첨성대 빼 줘", "voice");
  assert.strictEqual(intercepted, 0);
  assert.strictEqual(turns.length, 1);
  assert.strictEqual(turns[0].text, "첨성대 빼 줘");
  assert.strictEqual(turns[0].input_mode, "voice");
  assert.strictEqual(turns[0].choice, undefined);   // 승인이 아니다: 확정은 그 뒤 승인 질문의 "응"·[승인하고 출발]
  talk.dispose();

  const js = require("node:fs").readFileSync(require("node:path").join(__dirname, "travel.js"), "utf8");
  // 가로채기: 카드가 떠 있고 질문·대안 고르기 창이 없을 때, 고른 카드가 맞을 때만. [코스 확인]과 같은 함수를 부른다
  assert.match(js, /var edit = names\.length && !ui\.question && !ui\.confirmAsk \? F\.courseEditFromSpeech\(text\) : null;/);
  assert.match(js, /if \(edit && F\.courseEditTarget\(edit, Ride\.coursePlaces\(\), Ride\.selectedIndex\(\)\) && Ride\.courseAction\("confirm"\)\) \{/);
  assert.match(js, /ui\.pendingEdit = \{ text: text, mode: mode \|\| "voice", at: Date\.now\(\) \};/);
  // 초안이 열리면 그 초안을 본 것으로 같은 말을 보낸다. 실패하면 버린다
  assert.match(js, /if \(F\.pendingEditDue\(edit, Date\.now\(\)\)\) \{ ui\.shownProposalId = result\.proposal\.id; talk\.resend\(edit\.text, edit\.mode\); \}/);
  assert.match(js, /ui\.pendingEdit = null; \/\/ \[코스 확인\]이 실패했으면 기다리던 말도 버린다/);
  const ride = require("node:fs").readFileSync(require("node:path").join(__dirname, "ride.js"), "utf8");
  assert.match(ride, /coursePlaces:\(\)=>shown&&shown\.root\.isConnected&&!shown\.next\.hidden\?shown\.places\(\):\[\],/);
});

test("별점: 말 \"별 4개\"·\"네 점\"만 별 수로 읽고 그 밖의 말은 0", () => {
  const ok = { "별 4개": 4, "4점": 4, "네 점": 4, "별점 5점": 5, "별 다섯 개요": 5, "별 한 개": 1, "별 3개예요": 3, "오 점": 5 };
  for (const [text, n] of Object.entries(ok)) assert.strictEqual(F.starsFromSpeech(text), n, text);
  for (const text of ["월정교 좋았어", "나중에 할게요", "별 6개", "별 0개", "네", "4", "별", "별 4개 주고 싶은데 잘 모르겠어"]) assert.strictEqual(F.starsFromSpeech(text), 0, text);
});

test("별점: 별 4 = 좋았어요, 별 5 = 또 갈래요, 별 1~3·값 없는 장소는 표시만", () => {
  const g = F.ratingGroups(F.ratingView(RATING_Q, RATING_ASK, VISITS, { "tour-b": "대릉원" }, VISITED).options);
  assert.strictEqual(F.starOption(g[0], 4).value, "good:tour-c");
  assert.strictEqual(F.starOption(g[0], 5).value, "again:tour-c");
  for (const n of [1, 2, 3]) assert.strictEqual(F.starOption(g[0], n), null);
  assert.strictEqual(F.starOption(g[1], 5), null); // 대릉원에는 again 보기가 없다
  assert.strictEqual(F.starText(4, g[0]), "별 4개 · 좋았어요");
  assert.strictEqual(F.starText(2, g[0]), "별 2개");
  assert.strictEqual(F.starText(0, g[0]), "");
});

test("별점: 말로는 아직 별이 없는 첫 장소에 매긴다", () => {
  const g = F.ratingGroups(F.ratingView(RATING_Q, RATING_ASK, VISITS, { "tour-b": "대릉원" }, VISITED).options);
  assert.strictEqual(F.starTarget(g, {}), g[0].placeId);
  assert.strictEqual(F.starTarget(g, { [g[0].placeId]: 2 }), g[1].placeId);
  assert.strictEqual(F.starTarget(g, { [g[0].placeId]: 2, [g[1].placeId]: 3 }), g[0].placeId);
  assert.strictEqual(F.starTarget(null, {}), null);
});

test("Care·Content 카드는 216곳 화면에서 자기 화면으로, /spec은 예전 그대로 S1에 머문다", () => {
  assert.deepStrictEqual(F.mateChoice("Care", false, false), { mode: "care", view: "care" });
  assert.deepStrictEqual(F.mateChoice("Content", true, false), { mode: "content", view: "content" });
  assert.deepStrictEqual(F.mateChoice("Care", false, true), { mode: "care", view: "mates" });
  assert.deepStrictEqual(F.mateChoice("Content", false, true), { mode: "content", view: "mates" });
  assert.deepStrictEqual(F.mateChoice("Travel", false, false), { mode: null, view: "hello" }); // Travel 카드 그대로
  assert.deepStrictEqual(F.mateChoice("ThinQ", false, false), { mode: "thinq", view: "thinq" });
  assert.strictEqual(F.backTarget("care"), "mates");
  assert.strictEqual(F.backTarget("content"), "mates");
});

test("말로 케어·콘텐츠 메이트를 불러도 버튼과 같은 화면, /spec은 그대로", () => {
  assert.strictEqual(F.viewForMode("mates", "care", false), "care");
  assert.strictEqual(F.viewForMode("mates", "content", false), "content");
  assert.strictEqual(F.viewForMode("mates", "care", true), "mates");
  assert.strictEqual(F.viewForMode("care", "travel", false), "mates"); // 다른 모드로 가면 메이트 고르기로
  assert.strictEqual(F.viewForMode("care", "care", false), "care");
  assert.strictEqual(F.viewForMode("home", "care", false), "home"); // 다른 화면은 끌어오지 않는다
  assert.ok(F.entersMateScreen("mates", "care") && !F.entersMateScreen("care", "care") && !F.entersMateScreen("mates", "home"));
});

test("Care 화면: 메뉴 4개, 고르면 제목·설명·버튼이 바뀌고 쉬는 중 표시만 한다", () => {
  const first = F.careView("rest", false);
  assert.deepStrictEqual(first.items.map((i) => i.name + i.minutes), ["잠깐 쉬기3", "숨 고르기1", "눈 쉬기2", "잠깐 자기15"]);
  assert.strictEqual(first.items.filter((i) => i.selected).length, 1);
  assert.strictEqual(first.eyebrow, "Care Mate · 잠깐 쉬기");
  assert.strictEqual(first.title, "지금은 아무것도 하지 않아도 괜찮아요.");
  assert.strictEqual(first.button, "3분 쉬기");
  assert.strictEqual(first.resting, null);
  const nap = F.careView("nap", true);
  assert.strictEqual(nap.eyebrow, "Care Mate · 잠깐 자기");
  assert.strictEqual(nap.button, "15분 자기");
  assert.ok(/쉬는 중/.test(nap.resting) && /15분/.test(nap.resting));
  assert.strictEqual(F.careView("모름", false).items[0].selected, true);
});

test("Content 화면: 곡 3개, 고른 곡만 재생 중, 데모 안내 문구", () => {
  const none = F.contentView(-1);
  assert.strictEqual(none.title, "오늘 길에 어울리는 음악이에요.");
  assert.deepStrictEqual(none.tracks.map((t) => t.title), ["파도를 따라", "비 오는 날의 창가", "노을까지 40분"]);
  assert.strictEqual(none.tracks.filter((t) => t.playing).length, 0);
  assert.deepStrictEqual(F.contentView(1).tracks.map((t) => t.playing), [false, true, false]);
  assert.strictEqual(none.note, "시연 화면이라 실제 소리는 나지 않아요.");
});

test("Content 화면 카드 클래스는 본문 틀(.gm-content, 화면 전체를 채우는 틀)과 겹치지 않는다", () => {
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  const css = fs.readFileSync(path.join(__dirname, "travel.css"), "utf8");
  assert.ok(!/class: "ltm-card gm-content"/.test(code));
  assert.ok(/#lg-mate-gyeongju \.gm-content\{position:absolute;inset:0\}/.test(css));
  assert.ok(!/\.gm-content\{[^}]*(grid-template-columns|padding)/.test(css)); // 틀 규칙에 칸·안쪽 여백을 더하지 않는다
});

// --- 즉시 맞장구(talk.js): 응답이 늦을 때만 미리 만든 짧은 말을 먼저 튼다 -------------------------------------

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const fillerLine = { text: "잠시만요.", url: "voice/0123456789abcdef.mp3" };
function fillerSetup(extra) {
  const cancels = [];
  const made = talkSetup(Object.assign({ filler: () => fillerLine, fillerMs: 15, postCancel: (id, body) => { cancels.push({ id, body }); return Promise.resolve({}); } }, extra));
  return Object.assign(made, { cancels });
}

test("맞장구: 응답이 늦을 때만 튼다(빨리 오면 안 튼다) · 진짜 턴 ID를 쓰지 않는다", async () => {
  const quick = fillerSetup();
  quick.talk.sendText("월정교 어때?");
  quick.talk.turnState({ turn_id: quick.turns[0].id, state: "speaking", reply: { text: "좋아요." } });
  await wait(40);
  assert.deepStrictEqual(quick.spoken.map((s) => s.text), ["좋아요."]);
  quick.talk.dispose();

  const late = fillerSetup();
  late.talk.sendText("월정교 어때?");
  await wait(40);
  assert.strictEqual(late.spoken.length, 1);
  assert.strictEqual(late.spoken[0].text, "잠시만요.");
  assert.deepStrictEqual(late.spoken[0].options, { speech_url: "voice/0123456789abcdef.mp3" });
  assert.ok(/^filler-/.test(late.spoken[0].id) && late.spoken[0].id !== late.turns[0].id);
  late.talk.dispose();
});

test("맞장구: 턴 상태(currentTurnId)를 지우지 않고, 진짜 답은 맞장구가 끝난 뒤 이어서 튼다(끊지 않는다)", async () => {
  const { talk, spoken, turns } = fillerSetup();
  talk.sendText("월정교 어때?");
  await wait(40);
  const turnId = turns[0].id;
  const fillerId = spoken[0].id;
  assert.strictEqual(talk.state.currentTurnId, turnId);
  talk.turnState({ turn_id: turnId, state: "speaking", reply: { text: "월정교는 좋아요.", speech_id: "sp1" } }); // 맞장구 도중 진짜 답
  assert.strictEqual(spoken.length, 1); // 아직 안 튼다
  assert.strictEqual(talk.state.currentTurnId, turnId);
  talk.bridgeEvent({ name: "tts_done", turn_id: fillerId }); // 맞장구 끝 → 진짜 답
  assert.strictEqual(spoken.length, 2);
  assert.strictEqual(spoken[1].id, turnId);
  assert.strictEqual(spoken[1].text, "월정교는 좋아요.");
  talk.bridgeEvent({ name: "tts_done", turn_id: turnId });
  assert.strictEqual(talk.state.currentTurnId, null);
  talk.dispose();
});

test("맞장구: 맞장구의 tts_done만으로는 턴 상태가 지워지지 않는다", async () => {
  const { talk, spoken, turns } = fillerSetup();
  talk.sendText("월정교 어때?");
  await wait(40);
  talk.bridgeEvent({ name: "tts_done", turn_id: spoken[0].id });
  assert.strictEqual(talk.state.currentTurnId, turns[0].id);
  assert.strictEqual(talk.state.playing, false);
  talk.turnState({ turn_id: turns[0].id, state: "speaking", reply: { text: "좋아요." } });
  assert.strictEqual(spoken[1].text, "좋아요."); // 맞장구가 이미 끝났으면 바로 읽는다
  talk.dispose();
});

test("맞장구: 승인 질문·종료 확인이 걸려 있거나 버튼 턴이거나 미리 만든 소리가 없으면 안 튼다", async () => {
  assert.strictEqual(F.fillerAllowed({ kind: "approve_proposal" }), false);
  assert.strictEqual(F.fillerAllowed({ kind: "mode_switch" }), false);
  assert.strictEqual(F.fillerAllowed({ kind: "condition_value" }), true);
  assert.strictEqual(F.fillerAllowed(null), true);
  const blocked = fillerSetup({ canFill: () => F.fillerAllowed({ kind: "approve_proposal" }) });
  blocked.talk.sendText("응");
  const touch = fillerSetup();
  touch.talk.sendChoice("solo", "혼자", "prep:t1:companions");
  const noSound = fillerSetup({ filler: () => ({ text: "잠시만요.", url: null }) });
  noSound.talk.sendText("월정교 어때?");
  await wait(40);
  assert.strictEqual(blocked.spoken.length, 0);
  assert.strictEqual(touch.spoken.length, 0);
  assert.strictEqual(noSound.spoken.length, 0);
  for (const made of [blocked, touch, noSound]) made.talk.dispose();
});

test("맞장구: 맞장구 중 사용자가 말하면 기존 끼어들기 규칙 그대로(턴 취소, 기다리던 답은 버린다)", async () => {
  const { talk, spoken, turns, cancels } = fillerSetup();
  talk.sendText("월정교 어때?");
  await wait(40);
  talk.turnState({ turn_id: turns[0].id, state: "speaking", reply: { text: "월정교는 좋아요." } });
  talk.bridgeEvent({ name: "speech_start", t_speech_start: 1 });
  assert.strictEqual(cancels.length, 1);
  assert.strictEqual(cancels[0].body.reason, "barge_in");
  assert.strictEqual(talk.state.playing, false);
  talk.bridgeEvent({ name: "tts_done", turn_id: spoken[0].id }); // 끊긴 맞장구의 늦은 tts_done
  assert.strictEqual(spoken.length, 1); // 버린 답을 뒤늦게 틀지 않는다
  talk.dispose();
});

test("맞장구 글: 네로 시작하지 않고, 서버 소리 목록·화면 소리 목록과 같다", () => {
  const fs = require("node:fs");
  const path = require("node:path");
  assert.strictEqual(F.FILLERS.length, 4);
  for (const text of F.FILLERS) assert.ok(!/^(네|예|응)/.test(text), text);
  const screen = fs.readFileSync(path.join(__dirname, "..", "..", "server", "tts", "pregen_texts_screen.txt"), "utf8").split(/\r?\n/);
  const py = fs.readFileSync(path.join(__dirname, "..", "..", "server", "scripts", "screen_voice.py"), "utf8");
  for (const text of F.FILLERS) {
    assert.ok(screen.includes(text), "화면 소리 목록에 없다: " + text);
    assert.ok(py.includes('"' + text + '"'), "screen_voice.py FILLER_TEXTS에 없다: " + text);
  }
  const code = fs.readFileSync(path.join(__dirname, "travel.js"), "utf8");
  assert.ok(code.includes("canFill: function () { return F.fillerAllowed(ui.question); }"));
});
