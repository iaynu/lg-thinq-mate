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
    startListening: function () { native.startListening(); },
    stopListening: function () { native.stopListening(); },
    speak: function (text, turn_id) { native.speak(String(text), String(turn_id)); },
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
