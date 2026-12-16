"""가려 듣기 화면(listen.html)과 정답표(answer_key.json) 만들기.

listen.html은 소리를 안에 넣은(base64) 한 장짜리 파일이라 인터넷 없이 열린다. 화면에는 엔진·음성 이름이 없다.
대사마다 후보들의 순서를 섞어 "샘플 가·나·다…"로만 보여 주고, 정답표는 따로 저장한다.
"""
import base64
import html
import json
import random
from pathlib import Path
from typing import Dict, List

import common

LABELS = "가나다라마바사아자차카타파하"

# 기기 내장 음성(브라우저 speechSynthesis). 소리 파일이 없어서 listen.html이 열린 기기가 직접 읽는다.
DEVICE_ENGINE = "device"
DEVICE_VOICE = "내장(기기 기본)"
# 폰으로 녹음해 가져온 파일(--import-audio)
RECORDED_ENGINE = "device_rec"
RECORDED_VOICE = "폰 녹음"


def build(clips: List[Dict], out_dir: Path, seed: int = 0) -> Dict:
    """clips: [{line_id, text, engine, voice, file}]. file은 out_dir 아래 소리 파일.
    engine이 "device"인 조각은 파일이 없고(file 빈 값), 읽을 글은 speak(없으면 text)이다: 화면이 열린 기기가 직접 읽는다.

    돌려주는 값: 정답표(sample_id → 엔진·음성·대사). 같은 값을 answer_key.json에 쓴다.
    """
    rng = random.Random(seed)
    by_line: Dict[str, List[Dict]] = {}
    order: List[str] = []
    for clip in clips:
        if clip["line_id"] not in by_line:
            order.append(clip["line_id"])
        by_line.setdefault(clip["line_id"], []).append(clip)
    key: Dict[str, Dict] = {}
    sections = []
    for number, line_id in enumerate(order, 1):
        group = list(by_line[line_id])
        rng.shuffle(group)
        cards = []
        for index, clip in enumerate(group):
            sample = "S%02d%s" % (number, LABELS[index % len(LABELS)])
            device = clip["engine"] == DEVICE_ENGINE
            key[sample] = {"line_id": line_id, "engine": clip["engine"], "voice": clip["voice"],
                           "file": "" if device else clip["file"]}
            if clip.get("variant"):  # 변형을 쓴 조각만 기록(안 쓴 조각의 정답표 모양은 그대로)
                key[sample]["variant"] = clip["variant"]
            label = LABELS[index % len(LABELS)]
            if device:
                player = '<button type="button" class="speak">▶ 듣기</button>'
                attrs = ' data-device="1" data-text="%s"' % html.escape(str(clip.get("speak") or clip["text"]), quote=True)
            else:
                data = (out_dir / clip["file"]).read_bytes()
                _ext, mime = common.sniff_audio(data, clip["file"])
                player = '<audio controls preload="none" src="data:%s;base64,%s"></audio>' % (
                    mime, base64.b64encode(data).decode("ascii"))
                attrs = ""
            cards.append(
                '<div class="card" data-sample="%s"%s><b>샘플 %s</b>%s'
                '<span class="stars" role="radiogroup" aria-label="자연스러움 점수">%s</span>'
                '<input class="memo" placeholder="메모(선택: 발음이 이상한 낱말 등)" data-memo="%s"></div>' % (
                    sample, attrs, label, player,
                    "".join('<label><input type="radio" name="%s" value="%d">%d</label>' % (sample, n, n) for n in range(1, 6)),
                    sample))
        sections.append('<section><h2>대사 %d</h2><p class="text">%s</p>%s</section>' % (
            number, html.escape(by_line[line_id][0]["text"]), "".join(cards)))
    page = PAGE.replace("{{SECTIONS}}", "\n".join(sections)).replace("{{COUNT}}", str(len(key)))
    (out_dir / "listen.html").write_text(page, encoding="utf-8")
    (out_dir / "answer_key.json").write_text(json.dumps(key, ensure_ascii=False, indent=2), encoding="utf-8")
    return key


def score(ratings: Dict, key: Dict) -> List[Dict]:
    """ratings.json({sample: {score, memo}})와 정답표를 합쳐 엔진·음성마다 평균 점수를 낸다."""
    sums: Dict[str, List[int]] = {}
    for sample, entry in ratings.items():
        if sample not in key:
            continue
        value = entry.get("score") if isinstance(entry, dict) else entry
        if isinstance(value, int) and 1 <= value <= 5:
            who = "%s/%s" % (key[sample]["engine"], key[sample]["voice"])
            if key[sample].get("variant"):
                who += " [%s]" % key[sample]["variant"]
            sums.setdefault(who, []).append(value)
    rows = [{"voice": who, "n": len(v), "mean": round(sum(v) / len(v), 2)} for who, v in sums.items()]
    return sorted(rows, key=lambda r: -r["mean"])


PAGE = """<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>TTS 가려 듣기</title>
<style>
body{font-family:system-ui,"Malgun Gothic",sans-serif;max-width:760px;margin:0 auto;padding:16px;color:#1b1f23}
h1{font-size:20px} h2{font-size:16px;margin:24px 0 4px} .text{background:#f3f5f7;padding:8px 12px;border-radius:8px;margin:4px 0 8px}
.card{display:flex;flex-wrap:wrap;gap:8px;align-items:center;border:1px solid #d5dae0;border-radius:8px;padding:8px;margin:6px 0}
.card b{min-width:64px} audio{flex:1;min-width:200px} .stars label{margin:0 6px;white-space:nowrap}
.memo{flex-basis:100%;padding:6px;border:1px solid #d5dae0;border-radius:6px}
.bar{position:sticky;top:0;background:#fff;padding:8px 0;border-bottom:1px solid #d5dae0;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.notice{background:#fff4ce;border:1px solid #e0c060;border-radius:8px;padding:8px 12px;margin:8px 0}
.card.skipped{display:none} #reveal{margin:32px 0 48px;padding-top:12px;border-top:1px solid #d5dae0}
button{padding:8px 12px;border-radius:8px;border:1px solid #888;background:#fff;cursor:pointer}
</style></head><body>
<h1>TTS 가려 듣기</h1>
<p>같은 대사를 여러 목소리가 읽습니다. 어느 목소리인지는 가려져 있습니다. 듣고 <b>자연스러움</b>을 1(어색함)~5(아주 자연스러움)로 고르세요. 점수는 이 브라우저에 자동으로 저장됩니다.</p>
<div class="bar"><span id="progress">0 / {{COUNT}}개 점수 매김</span>
<button id="save">점수 내려받기(ratings.json)</button><button id="reset">처음부터</button></div>
<div id="devnote" class="notice" hidden></div>
{{SECTIONS}}
<section id="reveal"><h2>끝까지 들은 뒤에 열어 보세요</h2>
<p>이 화면에서 기기가 직접 읽은 "내장 음성"이 어느 목소리였는지 보여 줍니다. 점수를 다 매긴 뒤에 누르세요.</p>
<button id="revealbtn" type="button">내장 음성 이름 보기</button> <span id="revealed"></span></section>
<script>
(function(){
  var KEY="tts-listen-ratings-v1", data={};
  try{data=JSON.parse(localStorage.getItem(KEY)||"{}")}catch(e){data={}}
  var cards=[].slice.call(document.querySelectorAll(".card"));
  function persist(){try{localStorage.setItem(KEY,JSON.stringify(data))}catch(e){}}
  var total={{COUNT}}, deviceVoice=null, deviceNote=document.getElementById("devnote");
  var synth=("speechSynthesis" in window)?window.speechSynthesis:null;
  function progress(){var n=0;cards.forEach(function(c){var d=data[c.getAttribute("data-sample")];if(d&&d.score&&!c.classList.contains("skipped"))n++});
    document.getElementById("progress").textContent=n+" / "+total+"개 점수 매김"}
  function koVoice(){
    if(!synth)return null;
    var list=synth.getVoices()||[];
    for(var i=0;i<list.length;i++){if(/^ko([-_]|$)/i.test(list[i].lang||""))return list[i]}
    return null;
  }
  function setupDevice(){  // 한국어 음성이 있으면 내장 음성 샘플을 살리고, 없으면 안내 후 건너뛴다
    var dev=cards.filter(function(c){return c.getAttribute("data-device")});
    if(!dev.length)return;
    deviceVoice=koVoice();
    var ok=!!deviceVoice;
    dev.forEach(function(c){c.classList.toggle("skipped",!ok)});
    total=cards.length-(ok?0:dev.length);
    deviceNote.hidden=ok;
    if(!ok){deviceNote.textContent=synth?"이 기기에 한국어(ko-KR) 음성이 없어 '내장 음성' 샘플을 건너뜁니다. (안드로이드: 설정 > 일반 > 텍스트 음성 변환(TTS)에서 한국어 음성 데이터를 설치한 뒤 이 화면을 새로 고치세요.)":"이 브라우저는 음성 읽기(speechSynthesis)를 지원하지 않아 '내장 음성' 샘플을 건너뜁니다."}
    progress();
  }
  if(synth){synth.onvoiceschanged=setupDevice}
  function stopAll(){document.querySelectorAll("audio").forEach(function(a){a.pause()});if(synth)synth.cancel();
    cards.forEach(function(c){var b=c.querySelector(".speak");if(b)b.textContent="▶ 듣기"})}
  cards.forEach(function(card){
    var id=card.getAttribute("data-sample"), entry=data[id]||{};
    if(entry.score){var r=card.querySelector('input[type=radio][value="'+entry.score+'"]');if(r)r.checked=true}
    var memo=card.querySelector(".memo"); memo.value=entry.memo||"";
    [].slice.call(card.querySelectorAll("input[type=radio]")).forEach(function(r){
      r.addEventListener("change",function(){data[id]=data[id]||{};data[id].score=parseInt(r.value,10);persist();progress()})});
    memo.addEventListener("input",function(){data[id]=data[id]||{};data[id].memo=memo.value;persist()});
    var audio=card.querySelector("audio");  // 한 번에 하나만 재생
    if(audio)audio.addEventListener("play",function(){document.querySelectorAll("audio").forEach(function(a){if(a!==audio)a.pause()});
      if(synth)synth.cancel();cards.forEach(function(c){var b=c.querySelector(".speak");if(b)b.textContent="▶ 듣기"})});
    var speak=card.querySelector(".speak");
    if(speak)speak.addEventListener("click",function(){
      if(!synth||!deviceVoice)return;
      stopAll();
      var u=new SpeechSynthesisUtterance(card.getAttribute("data-text"));
      u.lang="ko-KR"; u.voice=deviceVoice;
      u.onstart=function(){speak.textContent="■ 읽는 중"};
      u.onend=u.onerror=function(){speak.textContent="▶ 듣기"};
      synth.speak(u)});
  });
  document.getElementById("save").addEventListener("click",function(){
    var out={};for(var k in data){out[k]=data[k]}
    if(deviceVoice){out._device_voice=deviceVoice.name+" ("+deviceVoice.lang+")"}  // 점수 집계가 읽는 참고 값
    var blob=new Blob([JSON.stringify(out,null,2)],{type:"application/json"}), a=document.createElement("a");
    a.href=URL.createObjectURL(blob); a.download="ratings.json"; document.body.appendChild(a); a.click(); a.remove()});
  document.getElementById("reset").addEventListener("click",function(){
    if(confirm("점수를 모두 지우고 처음부터 할까요?")){data={};persist();location.reload()}});
  document.getElementById("revealbtn").addEventListener("click",function(){
    var t=document.getElementById("revealed");
    t.textContent=deviceVoice?("내장 음성: "+deviceVoice.name+" ("+deviceVoice.lang+")"):"이 기기에서는 내장 음성을 쓰지 않았습니다."});
  setupDevice(); progress();
})();
</script></body></html>
"""
