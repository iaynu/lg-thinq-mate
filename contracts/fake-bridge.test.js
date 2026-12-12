// 실행: node --test contracts/fake-bridge.test.js
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { createFakeBridge } = require("./fake-bridge.js");

function setup(t) {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: 1000 });
  const target = new EventTarget();
  const events = [];
  target.addEventListener("mate:bridge", (e) => events.push(e.detail));
  const { bridge, controls } = createFakeBridge({ target, msPerChar: 100 });
  const flush = () => new Promise((resolve) => setImmediate(resolve));
  const names = () => events.map((e) => e.name);
  return { bridge, controls, events, names, flush };
}

test("함수는 정확히 5개", () => {
  const { bridge } = createFakeBridge({ target: new EventTarget() });
  assert.deepStrictEqual(Object.keys(bridge).sort(),
    ["cancelSpeech", "pickVideo", "speak", "startListening", "stopListening"]);
});

test("K-03: 재생 중 입력 → tts_stopped → speech_start → stt_final", async (t) => {
  const { bridge, controls, events, names, flush } = setup(t);
  bridge.speak("가".repeat(10), "turn-1");
  t.mock.timers.tick(500);
  assert.strictEqual(controls.say("아니 카페 말고 전시로"), true);
  t.mock.timers.tick(5000);
  await flush();
  assert.deepStrictEqual(names(), ["tts_stopped", "speech_start", "stt_partial", "stt_final"]);
  assert.strictEqual(events[0].turn_id, "turn-1");
  assert.strictEqual(events[0].t_stopped, 1500);
  assert.strictEqual(events[1].t_speech_start, 1500);
  assert.strictEqual(events[3].t_speech_end, 1500);
});

test("재생 시간은 글자 수에 비례하고 끝나면 tts_done", async (t) => {
  const { bridge, names, flush } = setup(t);
  bridge.speak("다섯글자다", "turn-1");
  t.mock.timers.tick(499);
  await flush();
  assert.deepStrictEqual(names(), []);
  t.mock.timers.tick(1);
  await flush();
  assert.deepStrictEqual(names(), ["tts_done"]);
});

test("speak 중 speak는 이전 것을 멈추고, 이전 타이머는 울리지 않는다", async (t) => {
  const { bridge, events, flush } = setup(t);
  bridge.speak("가나", "turn-1");
  bridge.speak("가나다라", "turn-2");
  t.mock.timers.tick(1000);
  await flush();
  assert.deepStrictEqual(events.map((e) => [e.name, e.turn_id]),
    [["tts_stopped", "turn-1"], ["tts_done", "turn-2"]]);
});

test("듣지 않을 때의 입력, 빈 입력, 재생 없는 cancel은 이벤트가 없다", async (t) => {
  const { bridge, controls, names, flush } = setup(t);
  bridge.cancelSpeech();
  assert.strictEqual(controls.say("안녕"), false);
  bridge.startListening();
  assert.strictEqual(controls.say("   "), false);
  bridge.stopListening();
  assert.strictEqual(controls.say("안녕"), false);
  await flush();
  assert.deepStrictEqual(names(), []);
});

test("이벤트 7개가 모두 나오고 모두 t_device가 정수", async (t) => {
  const { bridge, controls, events, flush } = setup(t);
  controls.wake();
  bridge.startListening();
  controls.say("안녕");
  bridge.speak("가", "a");
  t.mock.timers.tick(100);
  bridge.speak("가", "b");
  bridge.cancelSpeech();
  controls.fail();
  await flush();
  assert.deepStrictEqual([...new Set(events.map((e) => e.name))].sort(),
    ["error", "mate:wake", "speech_start", "stt_final", "stt_partial", "tts_done", "tts_stopped"]);
  assert.ok(events.every((e) => Number.isInteger(e.t_device)));
  if (process.env.DUMP) fs.writeFileSync(process.env.DUMP, JSON.stringify(events));
});

test("script 태그로 넣으면 설치하고, 진짜 브리지가 있으면 덮지 않는다", () => {
  const source = fs.readFileSync(path.join(__dirname, "fake-bridge.js"), "utf8");
  const empty = {};
  vm.runInNewContext(source, { window: empty });
  assert.ok(empty.mateBridge && empty.fakeBridge);
  const native = { mateBridge: "native" };
  vm.runInNewContext(source, { window: native });
  assert.strictEqual(native.mateBridge, "native");
  assert.strictEqual(native.fakeBridge, undefined);
});
