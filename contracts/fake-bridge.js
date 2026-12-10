/*
 * 브라우저용 가짜 브리지. 계약은 contracts/bridge.d.ts.
 * <script src="fake-bridge.js"></script> 로 넣으면, 진짜 브리지(window.mateBridge)가 없을 때만
 * window.mateBridge(함수 5개)와 window.fakeBridge(입력 흉내용)를 만든다.
 */
(function () {
  "use strict";

  function createFakeBridge(options) {
    var opts = options || {};
    var target = opts.target || window;
    var msPerChar = opts.msPerChar || 150;
    var now = opts.now || Date.now;

    var listening = false;
    var speaking = null; // { turn_id, timer }

    // 진짜 브리지처럼 비동기로 보낸다. 마이크로태스크 큐라서 순서는 유지된다.
    function emit(detail) {
      queueMicrotask(function () {
        target.dispatchEvent(new CustomEvent("mate:bridge", { detail: detail }));
      });
    }

    function cancelSpeech() {
      if (!speaking) return;
      var stopped = speaking;
      speaking = null;
      clearTimeout(stopped.timer);
      var t = now();
      emit({ name: "tts_stopped", t_device: t, turn_id: stopped.turn_id, t_stopped: t });
    }

    function speak(text, turn_id) {
      cancelSpeech();
      var current = { turn_id: turn_id };
      speaking = current;
      current.timer = setTimeout(function () {
        speaking = null;
        emit({ name: "tts_done", t_device: now(), turn_id: turn_id });
      }, Array.from(String(text)).length * msPerChar);
    }

    var bridge = {
      startListening: function () { listening = true; },
      stopListening: function () { listening = false; },
      speak: speak,
      cancelSpeech: cancelSpeech,
      pickVideo: function () {
        if (typeof document === "undefined") return Promise.resolve(null);
        return new Promise(function (resolve) {
          var input = document.createElement("input");
          input.type = "file";
          input.accept = "video/*";
          input.onchange = function () {
            var file = input.files && input.files[0];
            resolve(file ? { file_ref: "fake://" + file.name, title: file.name } : null);
          };
          input.oncancel = function () { resolve(null); };
          input.click();
        });
      },
    };

    var controls = {
      /** 사용자가 말한 것으로 친다. 듣는 중도 재생 중도 아니면 무시하고 false. */
      say: function (text) {
        var value = String(text).trim();
        if (!value || (!listening && !speaking)) return false;
        var t_start = now();
        cancelSpeech(); // K-03: 단말에서 먼저 멈춘다
        emit({ name: "speech_start", t_device: t_start, t_speech_start: t_start });
        emit({ name: "stt_partial", t_device: now(), text: value });
        var t_end = now();
        emit({ name: "stt_final", t_device: t_end, text: value, t_speech_end: t_end });
        return true;
      },
      wake: function () {
        emit({ name: "mate:wake", t_device: now() });
      },
      fail: function (error_code) {
        var detail = { name: "error", t_device: now(), error_code: error_code || "FAKE_ERROR" };
        if (speaking) detail.turn_id = speaking.turn_id;
        emit(detail);
      },
    };

    return { bridge: bridge, controls: controls };
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { createFakeBridge: createFakeBridge };
  } else if (!window.mateBridge) {
    var fake = createFakeBridge();
    window.mateBridge = fake.bridge;
    window.fakeBridge = fake.controls;
  }
})();
