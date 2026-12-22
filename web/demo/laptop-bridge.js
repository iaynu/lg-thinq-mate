/*
 * 노트북 브라우저용 브리지(contracts/BRIDGE.md와 같은 모양의 window.mateBridge). 진짜 브리지(Android)가 있으면 설치하지 않는다.
 * - 듣기: startListening({stt_url})이면 마이크를 녹음해(WAV PCM 16bit, 16kHz, 모노) 서버 STT로 올린다(계약 1.5.2).
 *   stt_url이 없으면 브라우저 음성 인식(SpeechRecognition, ko-KR)으로 듣는다. 한 번에 한 마디: 말이 끝나면 스스로 멈춘다.
 * - 읽기: speak(text, turn_id, {speech_url})면 그 소리를 재생하고, 없거나 받지 못하면 기기 음성(speechSynthesis)으로 읽는다.
 * - 이벤트는 window의 mate:bridge 하나(BridgeEvent 모양). 듣기 상태는 계약 밖이라 mate:laptop {listening}으로 따로 알린다.
 * - 블루투스 스피커: 소리가 시작될 때 스피커가 깨어나는 동안 앞 0.2~0.5초가 잘린다. 읽기 직전에 오디오 장치를 먼저
 *   깨운다(createWaker). 주소 ?bt=lead(기본): 장치가 쉬고 있으면 0.3초 무음(값 0)을 먼저 흘리고 읽는다.
 *   ?bt=keep: 화면을 처음 누른 뒤부터 들리지 않는 아주 작은 잡음(약 -64dBFS)을 계속 흘려 장치를 깨워 둔다(녹음에 잡음이
 *   섞일 수 있어 기본이 아니다). ?bt=off: 끈다. ?btlead=500처럼 무음 길이(ms)를 바꾼다.
 * - 서버 소리 제한 시간: 재생이 멈추면 tts_done이 오지 않아 화면이 "말하는 중"에 머물고 자동 듣기가 켜지지 않는다.
 *   그래서 ① 소리를 열고 SPEECH_START_MS(5초) 안에 재생이 시작되지 않으면 기기 음성으로 text를 읽는다
 *   (서버는 GET /v1/speech에서 만들기를 3.5초까지 기다린다. 그보다 길게 잡는다). ② 시작한 뒤 SPEECH_STALL_MS(4초)
 *   동안 재생 위치가 나아가지 않거나, 길이를 알면 길이의 1.5배 + 2초를 넘으면 멈추고 tts_done을 보낸다(앞부분은 이미
 *   들렸으므로 기기 음성으로 처음부터 다시 읽지 않는다). 시작한 뒤의 미디어 오류도 tts_done이다.
 */
(function (root) {
  "use strict";

  var RATE = 16000;
  var MAX_MS = 15000;        // 서버 상한(512KB ≈ 15초)
  var SILENCE_MS = 1100;     // 말한 뒤 이만큼 조용하면 끝
  var NO_SPEECH_MS = 7000;   // 말을 시작하지 않으면 끝
  var VOICE_RMS = 0.02;      // 이보다 크면 말소리로 본다
  var UPLOAD_TIMEOUT_MS = 8000;
  var LEAD_MS = 300;         // 블루투스 스피커가 깨어나는 동안 읽기 앞에 흘리는 무음
  var IDLE_SUSPEND_MS = 5000; // lead: 다 읽고 이만큼 조용하면 오디오를 쉬게 한다(장치를 계속 붙잡지 않는다)
  var KEEP_LEVEL = 0.0006;   // keep: 잡음 크기(약 -64dBFS, 보통 음량에서 들리지 않는다)
  var SPEECH_START_MS = 5000; // 서버 소리: 이만큼 시작하지 않으면 기기 음성(서버 받기 대기 3.5초보다 길게)
  var SPEECH_STALL_MS = 4000; // 서버 소리: 시작한 뒤 이만큼 위치가 그대로면 끝난 것으로(tts_done)
  var SPEECH_OVERRUN = 1.5;   // 서버 소리: 길이 × 1.5 + SPEECH_OVERRUN_MS를 넘으면 끝난 것으로
  var SPEECH_OVERRUN_MS = 2000;

  /**
   * 오디오 장치 깨우기. 브라우저의 소리 길(AudioContext)을 열어 두면 운영체제가 블루투스 연결로 소리를 흘리기 시작하고,
   * 스피커는 그동안 깨어난다. 그 뒤에 읽기를 시작하면 앞소리가 잘리지 않는다.
   * opts: {mode: "lead"|"keep"|"off", leadMs, makeContext(), now(), setTimer(fn, ms), clearTimer(id)}.
   * before(go): 장치가 이미 leadMs 넘게 깨어 있으면 바로 go, 아니면 깨우고 leadMs 뒤 go. 돌려준 함수로 취소한다.
   * after(): 읽기가 끝났다(lead면 IDLE_SUSPEND_MS 뒤 쉬게 한다). prime(): 사용자가 화면을 눌렀다(keep이면 시작).
   */
  function createWaker(opts) {
    var o = opts || {};
    var mode = o.mode === "keep" || o.mode === "off" ? o.mode : "lead";
    var leadMs = typeof o.leadMs === "number" && o.leadMs >= 0 ? o.leadMs : LEAD_MS;
    var now = o.now || Date.now;
    var setTimer = o.setTimer || function (fn, ms) { return setTimeout(fn, ms); };
    var clearTimer = o.clearTimer || function (id) { clearTimeout(id); };
    var ctx = null, failed = false, awakeSince = null, idleTimer = null, keepSource = null;

    function context() {
      if (ctx || failed || !o.makeContext) return ctx;
      try { ctx = o.makeContext(); } catch (error) { ctx = null; }
      if (!ctx) failed = true;
      return ctx;
    }
    function buffer(seconds, level) {
      var frames = Math.max(1, Math.round(ctx.sampleRate * seconds));
      var b = ctx.createBuffer(1, frames, ctx.sampleRate);
      if (level) {
        var data = b.getChannelData(0);
        for (var i = 0; i < frames; i++) data[i] = (Math.random() * 2 - 1) * level;
      }
      return b;
    }
    function feed(seconds, level, loop) {
      var source = ctx.createBufferSource();
      source.buffer = buffer(seconds, level);
      source.loop = !!loop;
      source.connect(ctx.destination);
      source.start();
      return source;
    }
    function wake() {
      if (!context()) return false;
      clearTimer(idleTimer);
      idleTimer = null;
      if (ctx.state !== "running") {
        awakeSince = null;
        if (ctx.resume) ctx.resume().catch(function () { /* 사용자 조작 전이면 열리지 않는다: 그래도 읽는다 */ });
      }
      try {
        if (mode === "keep" && !keepSource) keepSource = feed(1, KEEP_LEVEL, true);
        else if (mode === "lead") feed(leadMs / 1000 + 0.1, 0, false); // 무음(값 0)을 흘려 소리 길을 연다
      } catch (error) { /* 소리 길을 못 열면 그냥 읽는다 */ }
      if (awakeSince === null) awakeSince = now();
      return true;
    }
    return {
      mode: mode,
      leadMs: leadMs,
      before: function (go) {
        if (mode === "off" || leadMs <= 0 || !wake()) { go(); return function () {}; }
        var wait = leadMs - (now() - awakeSince);
        if (wait <= 0) { go(); return function () {}; }
        var id = setTimer(go, wait);
        return function () { clearTimer(id); };
      },
      after: function () {
        if (mode !== "lead" || !ctx || !ctx.suspend) return;
        clearTimer(idleTimer);
        idleTimer = setTimer(function () {
          idleTimer = null;
          awakeSince = null;
          ctx.suspend().catch(function () { /* 무시 */ });
        }, IDLE_SUSPEND_MS);
      },
      prime: function () { if (mode === "keep") wake(); },
    };
  }

  /** 입력 표본(Float32, sourceRate)을 16kHz로 줄인다(구간 평균). */
  function downsample(samples, sourceRate, targetRate) {
    if (sourceRate === targetRate) return Float32Array.from(samples);
    var ratio = sourceRate / targetRate;
    var out = new Float32Array(Math.floor(samples.length / ratio));
    for (var i = 0; i < out.length; i++) {
      var start = Math.floor(i * ratio), end = Math.min(samples.length, Math.floor((i + 1) * ratio));
      var sum = 0;
      for (var j = start; j < end; j++) sum += samples[j];
      out[i] = end > start ? sum / (end - start) : 0;
    }
    return out;
  }

  /** WAV(PCM 16bit, 모노) 바이트. */
  function encodeWav(samples, rate) {
    var buffer = new ArrayBuffer(44 + samples.length * 2);
    var view = new DataView(buffer);
    function text(offset, value) { for (var i = 0; i < value.length; i++) view.setUint8(offset + i, value.charCodeAt(i)); }
    text(0, "RIFF");
    view.setUint32(4, 36 + samples.length * 2, true);
    text(8, "WAVE");
    text(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);   // PCM
    view.setUint16(22, 1, true);   // 모노
    view.setUint32(24, rate, true);
    view.setUint32(28, rate * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    text(36, "data");
    view.setUint32(40, samples.length * 2, true);
    for (var i = 0; i < samples.length; i++) {
      var s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return buffer;
  }

  function rms(block) {
    var sum = 0;
    for (var i = 0; i < block.length; i++) sum += block[i] * block[i];
    return Math.sqrt(sum / (block.length || 1));
  }

  /** 말 끝 찾기. feed(소리 크기, 지난 ms) → "go" | "stop". */
  function endpointer(options) {
    var o = options || {};
    var voiceAt = null, quietSince = null;
    return {
      feed: function (level, elapsedMs) {
        if (elapsedMs >= (o.maxMs || MAX_MS)) return "stop";
        if (level >= (o.voiceRms || VOICE_RMS)) { voiceAt = elapsedMs; quietSince = null; return "go"; }
        if (voiceAt === null) return elapsedMs >= (o.noSpeechMs || NO_SPEECH_MS) ? "stop" : "go";
        if (quietSince === null) quietSince = elapsedMs;
        return elapsedMs - quietSince >= (o.silenceMs || SILENCE_MS) ? "stop" : "go";
      },
      heard: function () { return voiceAt !== null; },
    };
  }

  function createLaptopBridge(env) {
    var target = env.target || root;
    var now = env.now || Date.now;
    var fetchImpl = env.fetch || (root.fetch && root.fetch.bind(root));
    var listening = null;   // { stop(), kind }
    var speaking = null;    // { turn_id, stop() }
    var AudioImpl = env.Audio || root.Audio;
    var synth = env.speechSynthesis || root.speechSynthesis;
    var Utterance = env.SpeechSynthesisUtterance || root.SpeechSynthesisUtterance;
    var waker = env.waker || createWaker({ mode: "off" });
    var setTimer = env.setTimer || function (fn, ms) { return setTimeout(fn, ms); };
    var clearTimer = env.clearTimer || function (id) { clearTimeout(id); };

    function emit(detail) {
      detail.t_device = detail.t_device || now();
      queueMicrotask(function () { target.dispatchEvent(new CustomEvent("mate:bridge", { detail: detail })); });
    }
    function listenState(on) {
      queueMicrotask(function () { target.dispatchEvent(new CustomEvent("mate:laptop", { detail: { listening: on } })); });
    }

    // --- 읽기 -------------------------------------------------------------
    function cancelSpeech() {
      if (!speaking) return;
      var stopped = speaking;
      speaking = null;
      stopped.stop();
      waker.after();
      var t = now();
      emit({ name: "tts_stopped", t_device: t, turn_id: stopped.turn_id, t_stopped: t });
    }

    function deviceVoice(current, text) {
      if (!synth || !Utterance) {
        // 읽을 엔진이 없으면 글자 수만큼 기다린 것으로 친다(가짜 브리지와 같다).
        var t = setTimeout(function () { done(current); }, Array.from(String(text)).length * 120);
        current.stop = function () { clearTimeout(t); };
        return;
      }
      var line = new Utterance(text);
      line.lang = "ko-KR";
      line.rate = 1.05;
      var guard = setTimeout(function () { done(current); }, Array.from(String(text)).length * 260 + 2500);
      line.onend = line.onerror = function () { clearTimeout(guard); done(current); };
      current.stop = function () { clearTimeout(guard); line.onend = line.onerror = null; try { synth.cancel(); } catch (e) { /* 없음 */ } };
      try { synth.cancel(); synth.speak(line); } catch (error) { clearTimeout(guard); done(current); }
    }

    /** 소리 없이 자막만: 화면이 만든 문장(미리 만든 소리·speech_url 없음)은 기기 음성으로 읽지 않고 바로 끝낸다(tts_done). */
    function captionOnly(current) {
      var t = setTimer(function () { done(current); }, 0);
      current.stop = function () { clearTimer(t); };
    }

    function done(current) {
      if (speaking !== current) return;
      speaking = null;
      waker.after();
      emit({ name: "tts_done", turn_id: current.turn_id });
    }

    /** 읽기: 먼저 오디오 장치를 깨우고(블루투스 앞소리 잘림 대책) 서버 소리 또는 기기 음성으로 읽는다. */
    function speak(text, turnId, options) {
      cancelSpeech();
      var current = { turn_id: turnId, stop: function () {} };
      speaking = current;
      var started = false;
      var cancelLead = waker.before(function () {
        started = true;
        if (speaking === current) play(current, text, options);
      });
      if (!started) current.stop = cancelLead; // 깨우는 동안 멈추면 읽지 않는다
    }

    /**
     * 서버 소리 재생. 끝맺음은 한 번만: 끝까지 재생(onended) · 시작 전 실패(받지 못함·시작 제한 시간 → 기기 음성) ·
     * 시작 뒤 멈춤(위치 그대로·길이 초과·미디어 오류 → tts_done) · cancelSpeech(tts_stopped) 중 먼저 온 것.
     */
    function play(current, text, options) {
      var url = options && options.speech_url;
      if (!url || !AudioImpl) {
        if (options && options.caption_only && !url) { captionOnly(current); return; } // 화면이 만든 문장인데 미리 만든 소리가 없다: 기기 음성 없이 자막만
        deviceVoice(current, text);
        return;
      }
      var audio = new AudioImpl(url);
      var settled = false, startedAt = null, lastPos = -1, watch = null, cap = null;
      function detach() {
        audio.onended = audio.onerror = audio.onplaying = audio.ontimeupdate = null;
        clearTimer(watch);
        clearTimer(cap);
        watch = cap = null;
      }
      function settle() {
        if (settled) return false;
        settled = true;
        detach();
        try { audio.pause(); } catch (error) { /* 이미 멈춤 */ }
        return speaking === current;
      }
      function fallback() { // 404·받지 못함·시작하지 않음 → 기기 음성으로 text를 읽는다(1.5.2)
        if (settle()) deviceVoice(current, text);
      }
      function finish() { // 끝까지 재생, 또는 시작한 뒤 멈춤 → tts_done
        if (settle()) done(current);
      }
      function progress() {
        if (settled) return;
        if (startedAt === null) startedAt = now();
        var pos = Number(audio.currentTime) || 0;
        if (pos > lastPos) {
          lastPos = pos;
          clearTimer(watch);
          watch = setTimer(finish, SPEECH_STALL_MS);
        }
        var length = Number(audio.duration);
        if (cap === null && isFinite(length) && length > 0) {
          cap = setTimer(finish, Math.max(0, length * 1000 * SPEECH_OVERRUN + SPEECH_OVERRUN_MS - (now() - startedAt)));
        }
      }
      current.stop = function () { settled = true; detach(); audio.pause(); };
      audio.onended = finish;
      audio.onerror = function () { if (startedAt === null) fallback(); else finish(); };
      audio.onplaying = audio.ontimeupdate = progress;
      watch = setTimer(function () { if (startedAt === null) fallback(); }, SPEECH_START_MS);
      var played = audio.play();
      if (played && played.catch) played.catch(function () { if (startedAt === null) fallback(); });
    }

    // --- 듣기 -------------------------------------------------------------
    function stopListening() {
      if (listening) listening.stop();
    }

    function finishListening(session) {
      if (listening === session) { listening = null; listenState(false); }
    }

    function browserRecognition() {
      var Recognition = root.SpeechRecognition || root.webkitSpeechRecognition;
      if (!Recognition) { emit({ name: "error", error_code: "STT_UNAVAILABLE" }); return; }
      var r = new Recognition();
      var session = { kind: "browser", stop: function () { try { r.stop(); } catch (e) { /* 이미 멈춤 */ } } };
      var finalText = "";
      r.lang = "ko-KR";
      r.interimResults = true;
      r.continuous = false;
      r.maxAlternatives = 1;
      r.onresult = function (event) {
        var partial = "";
        for (var i = event.resultIndex; i < event.results.length; i++) {
          var text = event.results[i][0].transcript;
          if (event.results[i].isFinal) finalText += text; else partial += text;
        }
        if (partial) emit({ name: "stt_partial", text: (finalText + partial).trim() });
      };
      r.onerror = function (event) {
        var code = /not-allowed|service-not-allowed|audio-capture/.test(event.error) ? "MIC_DENIED"
          : event.error === "no-speech" ? "STT_EMPTY" : "STT_ERROR_" + event.error;
        if (code === "STT_EMPTY") emit({ name: "error", error_code: code, say: "다시 말씀해 주세요." });
        else if (event.error !== "aborted") emit({ name: "error", error_code: code });
        finalText = "";
      };
      r.onend = function () {
        var text = finalText.trim();
        finalText = "";
        if (text) emit({ name: "stt_final", text: text, t_speech_end: now() });
        finishListening(session);
      };
      listening = session;
      listenState(true);
      try { r.start(); } catch (error) { finishListening(session); emit({ name: "error", error_code: "STT_UNAVAILABLE" }); }
    }

    function micDevices() { return env.mediaDevices || (root.navigator && root.navigator.mediaDevices); }

    /** 마이크를 열어 마이크 소리를 받는 장치(스크립트 처리기)까지 만든다. onBlock이 정해지면 그때부터 받은 소리를 넘긴다. */
    function openMic() {
      var media = micDevices();
      if (!media || !media.getUserMedia) return Promise.reject(new Error("no mic"));
      return media.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } }).then(function (stream) {
        var Context = env.AudioContext || root.AudioContext || root.webkitAudioContext;
        var context = new Context();
        var source = context.createMediaStreamSource(stream);
        var node = context.createScriptProcessor(4096, 1, 1);
        var mic = { stream: stream, context: context, source: source, node: node, onBlock: null };
        node.onaudioprocess = function (event) { if (mic.onBlock) mic.onBlock(event.inputBuffer.getChannelData(0)); };
        source.connect(node);
        node.connect(context.destination);
        return mic;
      });
    }
    function closeMic(mic) {
      try { mic.node.disconnect(); mic.source.disconnect(); } catch (e) { /* 이미 닫힘 */ }
      mic.stream.getTracks().forEach(function (t) { t.stop(); });
      try { mic.context.close(); } catch (e) { /* 이미 닫힘 */ }
    }

    // 녹음 미리 열기: 질문을 읽는 동안 마이크 장치만 열어 두고(소리는 모으지 않는다), startListening 때 바로 담기 시작한다.
    // 읽기 시작부터 듣기 끝까지만 열어 두고, 끝나거나 취소되면 releaseListening으로 바로 놓는다.
    var prepared = null;
    function prepareListening(options) {
      if (listening || prepared || !options || !options.stt_url) return;
      var p = { reported: false };
      p.opening = openMic();
      p.opening.catch(function () {
        if (prepared === p) prepared = null;
        p.reported = true;
        emit({ name: "error", error_code: "MIC_DENIED" });
      });
      prepared = p;
    }
    function releaseListening() {
      if (!prepared) return;
      var p = prepared;
      prepared = null;
      p.opening.then(closeMic, function () { /* 열지 못했다 */ });
    }

    function serverRecording(sttUrl) {
      var media = micDevices();
      if (!media || !media.getUserMedia) { emit({ name: "error", error_code: "MIC_DENIED" }); return; }
      var session = { kind: "server", stopped: false, stop: function () { session.stopped = true; } };
      listening = session;
      var pre = prepared;
      prepared = null;
      (pre ? pre.opening : openMic()).then(function (mic) {
        if (session.stopped) { closeMic(mic); finishListening(session); return; }
        listenState(true); // 듣는 중 표시는 담기가 실제로 시작된 때
        var chunks = [], startedAt = now(), ends = endpointer();
        mic.onBlock = function (block) {
          if (session.closed) return;
          chunks.push(Float32Array.from(block));
          if (session.stopped || ends.feed(rms(block), now() - startedAt) === "stop") close();
        };
        function close() {
          session.closed = true;
          var tEnd = now();
          var rate = mic.context.sampleRate;
          closeMic(mic);
          finishListening(session);
          if (!ends.heard()) { emit({ name: "error", error_code: "STT_EMPTY", say: "다시 말씀해 주세요." }); return; }
          var total = chunks.reduce(function (n, c) { return n + c.length; }, 0);
          var all = new Float32Array(total), at = 0;
          chunks.forEach(function (c) { all.set(c, at); at += c.length; });
          upload(sttUrl, encodeWav(downsample(all, rate, RATE), RATE), tEnd);
        }
      }, function () {
        finishListening(session);
        if (!(pre && pre.reported)) emit({ name: "error", error_code: "MIC_DENIED" });
      });
    }

    /** 녹음을 올리고 SttResult를 브리지 이벤트로 바꾼다. 셸 쪽 실패는 say 없는 STT_FAILED(1.5.2). */
    function upload(url, wav, tEnd) {
      var controller = new AbortController();
      var timer = setTimeout(function () { controller.abort(); }, UPLOAD_TIMEOUT_MS);
      return fetchImpl(url, { method: "POST", headers: { "Content-Type": "audio/wav" }, body: wav, signal: controller.signal })
        .then(function (response) {
          if (!response.ok) throw new Error("status " + response.status);
          return response.json();
        }).then(function (result) {
          if (result && result.status === "ok" && result.text) {
            emit({ name: "stt_final", text: result.text, stt_id: result.stt_id, t_speech_end: tEnd });
          } else {
            var event = { name: "error", error_code: (result && result.error_code) || "STT_FAILED" };
            if (result && result.say) event.say = result.say;
            emit(event);
          }
        }).catch(function () {
          emit({ name: "error", error_code: "STT_FAILED" });
        }).finally(function () { clearTimeout(timer); });
    }

    function startListening(options) {
      if (listening) return;
      // 노트북에는 반향 제거가 없어 듣기 전에 읽기를 멈춘다(K-03: 단말에서 먼저 멈춘다).
      cancelSpeech();
      var t = now();
      emit({ name: "speech_start", t_speech_start: t });
      if (options && options.stt_url) serverRecording(options.stt_url);
      else browserRecognition();
    }

    return {
      bridge: {
        startListening: startListening,
        prepareListening: prepareListening,
        releaseListening: releaseListening,
        stopListening: stopListening,
        speak: speak,
        cancelSpeech: cancelSpeech,
        pickVideo: function () { return Promise.resolve(null); },
      },
      controls: {
        /** 글로 말한 것처럼 보낸다(마이크가 없을 때). */
        say: function (text) {
          var value = String(text || "").trim();
          if (!value) return false;
          cancelSpeech();
          var t = now();
          emit({ name: "speech_start", t_speech_start: t });
          emit({ name: "stt_final", text: value, t_speech_end: now() });
          return true;
        },
        isListening: function () { return !!listening; },
        upload: upload,
      },
    };
  }

  var api = {
    createLaptopBridge: createLaptopBridge, createWaker: createWaker,
    SPEECH_START_MS: SPEECH_START_MS, SPEECH_STALL_MS: SPEECH_STALL_MS,
    downsample: downsample, encodeWav: encodeWav, endpointer: endpointer, rms: rms,
  };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  } else if (!root.mateBridge) {
    root.LaptopBridgeKit = api; // 콘솔 점검용(WAV 만들기 등)
    var query = new URLSearchParams(root.location.search);
    var Context = root.AudioContext || root.webkitAudioContext;
    var waker = createWaker({
      mode: query.get("bt") || "lead",
      leadMs: query.get("btlead") !== null && query.get("btlead") !== "" ? Number(query.get("btlead")) : undefined,
      makeContext: Context ? function () { return new Context(); } : null,
    });
    // keep: 브라우저는 사용자가 누르기 전에는 소리를 열지 않는다. 처음 누를 때 시작한다.
    root.addEventListener("pointerdown", function () { waker.prime(); }, true);
    var made = createLaptopBridge({ waker: waker });
    made.controls.audioWake = waker.mode + (waker.mode === "off" ? "" : " " + waker.leadMs + "ms");
    root.mateBridge = made.bridge;
    root.laptopBridge = made.controls;
  }
})(this);
