// 앱이 페이지 시작 때 넣는 코드. window.mateBridge 를 contracts/bridge.d.ts 모양으로 만든다.
// 이미 있으면 아무것도 하지 않는다.
(function () {
  "use strict";
  var native = window.MateNative;
  if (window.mateBridge || !native) return;

  var pending = {};
  var seq = 0;

  // 네이티브가 pickVideo 결과를 돌려주는 곳. json 은 PickedVideo 문자열 또는 null.
  window.__mateResolvePick = function (id, json) {
    var resolve = pending[id];
    if (!resolve) return;
    delete pending[id];
    resolve(json == null ? null : JSON.parse(json));
  };

  window.mateBridge = {
    // options.stt_url(계약 1.5.2)이 있으면 서버 STT로 녹음해 올린다. 없으면 단말 STT.
    startListening: function (options) {
      var url = options && options.stt_url;
      if (url) native.startListeningWith(String(url));
      else native.startListening();
    },
    stopListening: function () { native.stopListening(); },
    // options.speech_url(계약 1.5.2)이 있으면 그 소리를 재생하고, 받지 못하면 text를 내장 TTS로 읽는다.
    speak: function (text, turn_id, options) {
      var url = options && options.speech_url;
      if (url) native.speakWith(String(text), String(turn_id), String(url));
      else native.speak(String(text), String(turn_id));
    },
    cancelSpeech: function () { native.cancelSpeech(); },
    pickVideo: function () {
      return new Promise(function (resolve) {
        var id = String(++seq);
        pending[id] = resolve;
        native.pickVideo(id);
      });
    },
  };
})();
