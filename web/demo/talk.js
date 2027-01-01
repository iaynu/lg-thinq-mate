/*
 * 대화 턴 관리. contracts/BRIDGE.md의 네 상태(currentTurnId, pendingTurnId, playing, bargeIn)와
 * supersedes, 끼어들기 순서를 그대로 따른다. DOM을 쓰지 않는다(node --test가 같이 쓴다).
 */
(function (root) {
  "use strict";

  var REPLY_TIMEOUT_MS = 10000; // 서버 턴 제한(6초)보다 길게
  var FILLER_MS = 600;          // 턴을 보낸 뒤 응답이 이때까지 없으면 즉시 맞장구를 먼저 튼다(options.filler가 있을 때만)
  var BARGE_CARRY_MS = 15000;   // 끊은 녹음이 턴 없이 끝났을 때, 다음 녹음을 끼어들기로 치는 시간(끊은 때부터)
  var BARGE_CARRY_ERRORS = ["STT_EMPTY", "STT_FAILED"]; // 턴이 가지 않은 끝남. 그 밖의 오류(UNKNOWN 포함)는 넘기지 않는다

  /**
   * options:
   *   bridge            window.mateBridge
   *   uuid()            새 ID
   *   sessionId
   *   observed()        지금 화면에 보인 것(TurnCreate.observed)
   *   canSend()         WS가 열려 있는가(닫혀 있으면 응답을 받을 수 없다)
   *   canSpeak()        (선택) 지금 소리를 내도 되는가. 안 되면 글만 보인다
   *   canSendWords()    쓰거나 말한 글을 서버로 보내도 되는가(동의). 보기 버튼(글 없음)은 묻지 않는다
   *   postTurn(body)    Promise. 실패하면 {code}로 reject
   *   postCancel(id, body) Promise
   *   onSent(text, inputMode), onReply(reply), onNotice(text), onChange()
   *   speechUrl(id)     (선택, 1.5.2) 서버 소리 주소. reply.speech_id가 있으면 speak의 options.speech_url로 넘긴다
   *   pendingTurnId     새로 고침 전에 남은 값
   *   filler()          (선택) 즉시 맞장구 {text, url}. url(미리 만든 소리)이 없으면 틀지 않는다(기기 목소리로 넘기지 않는다)
   *   canFill()         (선택) 지금 맞장구를 틀어도 되는가(승인 질문·종료 확인이 걸려 있으면 false)
   *   fillerMs          (선택) 맞장구를 트는 기다림(기본 600ms)
   */
  function createTalk(options) {
    var bridge = options.bridge;
    var state = {
      currentTurnId: null,
      pendingTurnId: options.pendingTurnId || null,
      playing: false,
      bargeIn: false,
    };
    var announceId = null;
    var timer = null;
    var timeoutMs = options.timeoutMs || REPLY_TIMEOUT_MS;
    var now = options.now || Date.now;
    // 끼어들기를 다음 녹음으로 넘기는 기록({at}). 끊은 녹음이 턴 없이 끝났을 때만 남고, 다음 말 턴 하나에만 쓴다.
    var carry = null;
    // 즉시 맞장구: 진짜 턴 ID를 쓰지 않는다(그 tts_done이 currentTurnId를 지우지 않게). 진짜 답이 먼저 오면 맞장구가 끝난 뒤 이어서 튼다.
    var fillerTimer = null;
    var fillerId = null;
    var queued = null; // 맞장구가 끝나기를 기다리는 진짜 답 {reply, id}

    function cancelFiller() {
      clearTimeout(fillerTimer);
      fillerTimer = null;
    }

    function dropFiller() {
      cancelFiller();
      fillerId = null;
      queued = null;
    }

    function changed() { options.onChange(state); }
    function canSpeak() { return !options.canSpeak || options.canSpeak(); }

    function clearTimer() {
      clearTimeout(timer);
      timer = null;
      cancelFiller();
    }

    function silence() {
      dropFiller();
      if (!state.playing) return;
      state.playing = false;
      bridge.cancelSpeech();
    }

    /** 서버가 만든 소리(speech_id)가 있으면 그 주소를 넘긴다. 받지 못하면 셸이 기기 음성으로 text를 읽는다(1.5.2). */
    function read(reply, id) {
      var text = reply.text;
      carry = null; // 다른 소리가 나오기 시작했다: 옛 끼어들기는 지운다
      state.playing = true;
      try {
        if (reply.speech_url) bridge.speak(text, id, { speech_url: reply.speech_url }); // 화면 문장의 미리 만든 소리(voice/)
        else if (reply.speech_id && options.speechUrl) bridge.speak(text, id, { speech_url: options.speechUrl(reply.speech_id) });
        else if (reply.screen_text) bridge.speak(text, id, { caption_only: true }); // 화면이 만든 문장: 소리가 없으면 기기 음성 대신 자막만
        else bridge.speak(text, id);
      } catch (error) {
        state.playing = false;
        options.onNotice("읽어 주기를 쓸 수 없어요. 화면의 글을 확인해 주세요.");
      }
    }

    /** 응답이 늦을 때만(fillerMs 뒤에도 그 턴이 기다리는 중이고 아무 소리도 안 날 때) 미리 만든 짧은 말을 먼저 튼다. 글·말 턴만(버튼은 아님). */
    function scheduleFiller(turnId, inputMode) {
      cancelFiller();
      if (!options.filler || inputMode === "touch") return;
      fillerTimer = setTimeout(function () {
        fillerTimer = null;
        if (state.currentTurnId !== turnId || state.playing || !canSpeak()) return;
        if (options.canFill && !options.canFill()) return;
        var line = options.filler();
        if (!line || !line.text || !line.url) return; // 미리 만든 소리가 없으면 틀지 않는다
        fillerId = "filler-" + options.uuid();
        read({ text: line.text, speech_url: line.url }, fillerId);
        changed();
      }, options.fillerMs || FILLER_MS);
    }

    /** 맞장구가 끝났다(tts_done·오류): 기다리던 진짜 답이 있으면 이어서 읽는다. */
    function fillerDone() {
      fillerId = null;
      state.playing = false;
      var next = queued;
      queued = null;
      if (next && state.currentTurnId === next.id && canSpeak()) read(next.reply, next.id);
    }

    function send(fields, shown) {
      // 글이 서버로 나가는 곳은 여기뿐이다. 동의 전·거부면 아무것도 보내지 않는다.
      if (fields.text !== null && !options.canSendWords()) {
        state.bargeIn = false;
        return null;
      }
      // 화면이 먼저 알아보는 말(코스 카드 고르기 등): 화면이 처리했으면 서버로 새 요청을 보내지 않는다(글·음성만, 버튼은 아님).
      if (typeof fields.text === "string" && fields.choice === undefined && options.canSend() && options.intercept && options.intercept(fields.text, fields.input_mode)) {
        state.bargeIn = false;
        options.onSent(shown, fields.input_mode);
        changed();
        return null;
      }
      if (!options.canSend()) {
        options.onNotice("서버와 연결이 끊겨 말을 보낼 수 없어요. 다시 연결한 뒤 해 주세요.");
        state.bargeIn = false;
        return null;
      }
      carry = null; // 턴이 간다(결과를 몰라도 간 것이다): 끼어들기는 이 턴에서 끝난다
      var turnId = options.uuid();
      var previous = state.pendingTurnId;
      var body = {
        id: turnId,
        session_id: options.sessionId,
        request_id: options.uuid(),
        supersedes: previous,
        barge_in: fields.input_mode === "voice" ? state.bargeIn : false,
        input_mode: fields.input_mode,
        text: fields.text,
        observed: options.observed(),
      };
      if (fields.stt_id && fields.input_mode === "voice") body.stt_id = fields.stt_id; // voice 턴에만(1.5.2)
      if (fields.choice !== undefined) {
        body.choice = fields.choice;
        body.observed.question_id = fields.question_id;
      }
      // 응답(WS)이 202보다 먼저 올 수 있어 보내기 전에 적는다.
      state.currentTurnId = state.pendingTurnId = turnId;
      state.bargeIn = false;
      options.onSent(shown, fields.input_mode);
      clearTimer();
      timer = setTimeout(function () {
        if (state.currentTurnId !== turnId || state.pendingTurnId !== turnId) return;
        state.currentTurnId = null; // pendingTurnId는 남긴다: 다음 턴의 supersedes에 넣는다
        options.onNotice("답을 받지 못했어요. 다시 말하거나 화면의 버튼을 눌러 주세요.");
        changed();
      }, timeoutMs);
      scheduleFiller(turnId, fields.input_mode);
      changed();
      return options.postTurn(body).then(function () { return body; }, function (error) {
        if (state.currentTurnId === turnId) state.currentTurnId = null;
        // 서버가 거절한 턴은 없던 것이다. 연결 실패는 서버가 받았을 수 있어 남긴다.
        if (state.pendingTurnId === turnId && error.code !== "NETWORK" && error.code !== "TIMEOUT") {
          state.pendingTurnId = previous;
        }
        clearTimer();
        options.onNotice(root.MateLogic ? root.MateLogic.errorText(error) : error.code);
        changed();
        return body;
      });
    }

    function bridgeEvent(event) {
      if (event.name === "speech_start") {
        var wasPlaying = state.playing;
        if (wasPlaying) carry = { at: now() };
        else if (carry && now() - carry.at > BARGE_CARRY_MS) carry = null;
        state.bargeIn = wasPlaying || !!carry; // tts_stopped가 먼저 와도 playing은 그대로다. 넘겨받은 끼어들기도 같다
        state.playing = false;
        announceId = null;
        dropFiller(); // 맞장구 중 말하면 기존 끼어들기 규칙 그대로(맞장구와 기다리던 답을 버린다)
        if (state.currentTurnId) {
          // 소리는 이미 단말이 멈췄다. 서버 턴만 취소한다.
          options.postCancel(state.currentTurnId, {
            reason: state.bargeIn ? "barge_in" : "new_request",
            t_speech_start: event.t_speech_start,
          }).catch(function () {}); // 실패해도 새 턴의 supersedes·barge_in이 남는다
          state.currentTurnId = null; // pendingTurnId는 남긴다
          clearTimer();
        }
      } else if (event.name === "tts_done") {
        if (fillerId && event.turn_id === fillerId) {
          fillerDone();
        } else if (event.turn_id === state.currentTurnId) {
          state.playing = false;
          state.currentTurnId = null; // 다 읽은 턴은 취소하지 않는다
        } else if (event.turn_id === announceId) {
          state.playing = false;
          announceId = null;
        }
      } else if (event.name === "stt_final") {
        return send({ input_mode: "voice", text: event.text, stt_id: event.stt_id }, event.text);
      } else if (event.name === "error") {
        // 끊은 녹음이 턴 없이 끝났을 때만 끼어들기를 다음 녹음으로 넘긴다(STT_EMPTY·STT_FAILED). 그 밖의 오류는 넘기지 않는다.
        if (/^(STT_|MIC_)/.test(String(event.error_code))) state.bargeIn = false;
        if (BARGE_CARRY_ERRORS.indexOf(event.error_code) < 0) carry = null;
        if (fillerId && event.turn_id === fillerId) fillerDone();
        else if (event.turn_id && (event.turn_id === state.currentTurnId || event.turn_id === announceId)) {
          state.playing = false;
          state.currentTurnId = announceId = null;
        }
        // 서버 STT 결과의 안내 문장(say)이 있으면 그것을 쓴다(1.5.2).
        options.onNotice(event.say ? event.say : event.error_code === "MIC_DENIED"
          ? "마이크 권한이 없어요. 글이나 버튼으로 해 주세요."
          : "음성 기능에 문제가 있어요(" + event.error_code + "). 글이나 버튼으로 해 주세요.");
      }
      changed(); // tts_stopped는 끼어들기 신호로 쓰지 않는다(BRIDGE.md)
      return null;
    }

    function turnState(data) {
      var turnId = data.turn_id;
      if (data.state !== "processing" && turnId === state.pendingTurnId) state.pendingTurnId = null;
      if (turnId !== state.currentTurnId) return false; // 취소했거나 지난 턴의 늦은 결과는 버린다
      if (data.state === "speaking" && data.reply) {
        clearTimer();
        options.onReply(data.reply, { turnId: turnId }); // 어느 턴의 응답인가(자동 듣기가 그 소리의 tts_done인지 알아보는 데 쓴다)
        if (data.reply.speak !== false && canSpeak()) {
          if (fillerId) queued = { reply: data.reply, id: turnId }; // 맞장구가 나오는 중: 끊지 않고 끝난 뒤 이어서
          else read(data.reply, turnId);
        } else state.currentTurnId = null;
      } else if (data.state !== "processing") {
        clearTimer();
        state.currentTurnId = null;
        if (data.state === "failed") {
          options.onNotice(root.MateLogic ? root.MateLogic.errorText(data.error) : "failed");
        }
      }
      changed();
      return true;
    }

    return {
      state: state,
      bridgeEvent: bridgeEvent,
      turnState: turnState,
      /** 글 입력. 읽는 소리만 멈춘다(서버 턴을 취소하면 직전 질문이 사라져 "응"을 받을 수 없다). */
      sendText: function (text) {
        carry = null;
        silence();
        state.bargeIn = false;
        return send({ input_mode: "text", text: text }, text);
      },
      /** 화면이 먼저 처리한 말을 그 뒤 서버로 다시 보낸다(코스 비교 화면의 빼기·추가: 초안을 만든 뒤). 화면 가로채기를 거치지 않는다. */
      resend: function (text, inputMode) {
        carry = null;
        state.bargeIn = false;
        var intercept = options.intercept;
        options.intercept = null;
        try { return send({ input_mode: inputMode || "text", text: text }, text); } finally { options.intercept = intercept; }
      },
      sendChoice: function (value, label, questionId) {
        carry = null;
        silence();
        state.bargeIn = false;
        return send({ input_mode: "touch", text: null, choice: value, question_id: questionId }, label);
      },
      /** 사용자 턴 없이 읽어 주는 한 줄. 대화가 진행 중이면 읽지 않는다. */
      announce: function (reply, id) {
        options.onReply(reply, { announceId: id });
        if (reply.speak === false || state.currentTurnId || state.playing || !canSpeak()) return;
        carry = null;
        announceId = id;
        read(reply, id);
        changed();
      },
      stopSpeech: function () {
        if (!state.playing) return;
        silence();
        if (!state.pendingTurnId) state.currentTurnId = null;
        announceId = null;
        changed();
      },
      dispose: clearTimer,
    };
  }

  var api = { createTalk: createTalk, BARGE_CARRY_MS: BARGE_CARRY_MS };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.MateTalk = api;
})(this);
