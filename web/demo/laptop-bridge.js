/*
 * 노트북 브라우저용 브리지(contracts/BRIDGE.md와 같은 모양의 window.mateBridge). 진짜 브리지(Android)가 있으면 설치하지 않는다.
 * - 듣기: startListening({stt_url})이면 마이크를 녹음해(WAV PCM 16bit, 16kHz, 모노) 서버 STT로 올린다(계약 1.5.2).
 *   stt_url이 없으면 브라우저 음성 인식(SpeechRecognition, ko-KR)으로 듣는다. 한 번에 한 마디: 말이 끝나면 스스로 멈춘다.
 * - 읽기: speak(text, turn_id, {speech_url})면 그 소리를 재생하고, 없거나 받지 못하면 기기 음성(speechSynthesis)으로 읽는다.
 * - 이벤트는 window의 mate:bridge 하나(BridgeEvent 모양). 듣기 상태는 계약 밖이라 mate:laptop {listening}으로 따로 알린다.
 */
(function (root) {
  "use strict";

  var RATE = 16000;
  var MAX_MS = 15000;        // 서버 상한(512KB ≈ 15초)
  var SILENCE_MS = 1100;     // 말한 뒤 이만큼 조용하면 끝
  var NO_SPEECH_MS = 7000;   // 말을 시작하지 않으면 끝
  var VOICE_RMS = 0.02;      // 이보다 크면 말소리로 본다
  var UPLOAD_TIMEOUT_MS = 8000;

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
      var t = now();
      emit({ name: "tts_stopped", t_device: t, turn_id: stopped.turn_id, t_stopped: t });
    }

    function deviceVoice(current, text) {
      var synth = root.speechSynthesis;
      if (!synth || !root.SpeechSynthesisUtterance) {
        // 읽을 엔진이 없으면 글자 수만큼 기다린 것으로 친다(가짜 브리지와 같다).
        var t = setTimeout(function () { done(current); }, Array.from(String(text)).length * 120);
        current.stop = function () { clearTimeout(t); };
        return;
      }
      var line = new root.SpeechSynthesisUtterance(text);
      line.lang = "ko-KR";
      line.rate = 1.05;
      var guard = setTimeout(function () { done(current); }, Array.from(String(text)).length * 260 + 2500);
      line.onend = line.onerror = function () { clearTimeout(guard); done(current); };
      current.stop = function () { clearTimeout(guard); line.onend = line.onerror = null; try { synth.cancel(); } catch (e) { /* 없음 */ } };
      try { synth.cancel(); synth.speak(line); } catch (error) { clearTimeout(guard); done(current); }
    }

    function done(current) {
      if (speaking !== current) return;
      speaking = null;
      emit({ name: "tts_done", turn_id: current.turn_id });
    }

    function speak(text, turnId, options) {
      cancelSpeech();
      var current = { turn_id: turnId, stop: function () {} };
      speaking = current;
      var url = options && options.speech_url;
      if (!url || !root.Audio) { deviceVoice(current, text); return; }
      var audio = new root.Audio(url);
      var fellBack = false;
      function fallback() {
        if (fellBack || speaking !== current) return;
        fellBack = true;
        audio.onended = audio.onerror = null;
        deviceVoice(current, text); // 404·받지 못함 → 기기 음성으로 text를 읽는다(1.5.2)
      }
      current.stop = function () { audio.onended = audio.onerror = null; audio.pause(); };
      audio.onended = function () { done(current); };
      audio.onerror = fallback;
      var played = audio.play();
      if (played && played.catch) played.catch(fallback);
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

    function serverRecording(sttUrl) {
      var media = root.navigator && root.navigator.mediaDevices;
      if (!media || !media.getUserMedia) { emit({ name: "error", error_code: "MIC_DENIED" }); return; }
      var session = { kind: "server", stopped: false, stop: function () { session.stopped = true; } };
      listening = session;
      listenState(true);
      media.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } }).then(function (stream) {
        if (session.stopped) { stream.getTracks().forEach(function (t) { t.stop(); }); finishListening(session); return; }
        var Context = root.AudioContext || root.webkitAudioContext;
        var context = new Context();
        var source = context.createMediaStreamSource(stream);
        var node = context.createScriptProcessor(4096, 1, 1);
        var chunks = [], startedAt = now(), ends = endpointer();
        node.onaudioprocess = function (event) {
          if (session.closed) return;
          var block = event.inputBuffer.getChannelData(0);
          chunks.push(Float32Array.from(block));
          if (session.stopped || ends.feed(rms(block), now() - startedAt) === "stop") close();
        };
        source.connect(node);
        node.connect(context.destination);
        function close() {
          session.closed = true;
          var tEnd = now();
          node.disconnect();
          source.disconnect();
          stream.getTracks().forEach(function (t) { t.stop(); });
          var rate = context.sampleRate;
          context.close();
          finishListening(session);
          if (!ends.heard()) { emit({ name: "error", error_code: "STT_EMPTY", say: "다시 말씀해 주세요." }); return; }
          var total = chunks.reduce(function (n, c) { return n + c.length; }, 0);
          var all = new Float32Array(total), at = 0;
          chunks.forEach(function (c) { all.set(c, at); at += c.length; });
          upload(sttUrl, encodeWav(downsample(all, rate, RATE), RATE), tEnd);
        }
        session.stop = function () { session.stopped = true; };
      }, function () {
        finishListening(session);
        emit({ name: "error", error_code: "MIC_DENIED" });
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

  var api = { createLaptopBridge: createLaptopBridge, downsample: downsample, encodeWav: encodeWav, endpointer: endpointer, rms: rms };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  } else if (!root.mateBridge) {
    root.LaptopBridgeKit = api; // 콘솔 점검용(WAV 만들기 등)
    var made = createLaptopBridge({});
    root.mateBridge = made.bridge;
    root.laptopBridge = made.controls;
  }
})(this);
