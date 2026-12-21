// 도착 안내 문장 목록 만들기: 화면(travel.js announceArrival)과 같은 규칙(F.arrivalSay(L.stripPlaceTag(이름)))을 장소 데이터에서 자동으로 적용한다.
// 외부 호출 없음. 소리(mp3)는 만들지 않는다(주인이 pregen_tts --run → screen_voice --copy).
//   node scripts/arrival_texts.js            # 문장 목록을 출력
//   node scripts/arrival_texts.js --check    # server/tts/pregen_texts_screen.txt에 빠진 문장이 있으면 알리고 종료 코드 1
//   node scripts/arrival_texts.js --write    # 빠진 문장을 그 파일의 도착 문장 칸 끝에 더한다(있는 줄은 그대로)
"use strict";
const fs = require("node:fs");
const path = require("node:path");

const ROOT = path.resolve(__dirname, "..");
const F = require(path.join(ROOT, "web/demo/flow.js"));
const L = require(path.join(ROOT, "web/demo/logic.js"));
const M = require(path.join(ROOT, "web/demo/map.js"));
const FIXTURES = path.join(ROOT, "server/travel/fixtures");
const LIST = path.join(ROOT, "server/tts/pregen_texts_screen.txt");
// 시연에서 장소로 쓰이는 데이터(unified=places216, 64곳 시연, 16곳 시연·명세 장면). 귀가 도착은 화면의 출발지 이름(map.js START, 화면 주소 ?from= 으로 바꾼 이름은 목록 밖이라 기기 목소리).
const SOURCES = ["places216.json", "places64.json", "demo16.json", "demo16-spec.json"];
const HEADER = "# 도착 카드가 뜰 때 읽는 문장";

/** 장소 이름 → 도착 문장. 화면의 stopName과 같다(꼬리표를 떼고 F.arrivalSay). */
function arrivalSentence(name) { return F.arrivalSay(L.stripPlaceTag(name)); }

function arrivalTexts(dir) {
  const out = [];
  const seen = new Set();
  const add = (name) => {
    const s = typeof name === "string" && name.trim() ? arrivalSentence(name) : null;
    if (s && !seen.has(s)) { seen.add(s); out.push(s); }
  };
  add(M.START.name);
  for (const file of SOURCES) {
    const d = JSON.parse(fs.readFileSync(path.join(dir || FIXTURES, file), "utf8"));
    for (const p of d.places || []) add(p.name);
  }
  return out;
}

function listLines() { return fs.readFileSync(LIST, "utf8").split(/\r?\n/); }

function missing(dir) {
  const have = new Set(listLines().map((l) => l.trim()).filter((l) => l && !l.startsWith("#")));
  return arrivalTexts(dir).filter((s) => !have.has(s));
}

/** 도착 문장 칸(HEADER 줄 다음 ~ 다음 '#' 줄 앞) 끝에 빠진 문장을 더한 새 파일 글. */
function withMissing(dir) {
  const raw = fs.readFileSync(LIST, "utf8");
  const nl = raw.includes("\r\n") ? "\r\n" : "\n";
  const lines = raw.split(/\r?\n/);
  const head = lines.findIndex((l) => l.startsWith(HEADER));
  if (head < 0) throw new Error("도착 문장 칸(" + HEADER + ")을 목록에서 찾지 못했다");
  let end = head + 1;
  while (end < lines.length && lines[end].trim() && !lines[end].startsWith("#")) end++;
  const add = missing(dir);
  return { text: lines.slice(0, end).concat(add, lines.slice(end)).join(nl), added: add };
}

if (require.main === module) {
  const arg = process.argv[2];
  if (arg === "--check") {
    const m = missing();
    if (m.length) { console.log("목록에 없는 도착 문장 %d개 (node scripts/arrival_texts.js --write)", m.length); process.exit(1); }
    console.log("같음(도착 문장 %d개 모두 목록에 있음)", arrivalTexts().length);
  } else if (arg === "--write") {
    const r = withMissing();
    fs.writeFileSync(LIST, r.text);
    console.log("더한 문장 %d개", r.added.length);
  } else {
    console.log(arrivalTexts().join("\n"));
  }
}

module.exports = { arrivalSentence, arrivalTexts, missing, withMissing, SOURCES };
