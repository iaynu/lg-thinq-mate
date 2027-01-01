/*
 * 새 UI(LG AI Mate 261216 시제품)의 Travel 흐름을 서버에 연결한 시연 화면.
 * 화면 규칙은 flow.js·logic.js·explain.js, 대화 턴은 talk.js, 마이크·스피커는 laptop-bridge.js(앱에서는 진짜 브리지).
 * 흐름: 여행 시작 → 3질문(서버가 거는 pending_question, 보기 버튼은 터치 턴) → 후보(서버 순서·rank 번호)
 *       → 코스(course_pick 또는 고른 곳으로 POST /v1/itineraries) → 승인(POST /v1/proposals/{id}/decision).
 */
(function () {
  "use strict";

  var L = window.MateLogic;
  var X = window.MateExplain;
  var F = window.MateFlow;
  var M = window.MateMap;
  var HTTP_TIMEOUT_MS = 8000;
  var root = document.getElementById("lg-mate-gyeongju");

  function $(id) { return document.getElementById(id); }

  function icon(name, size) { return window.MateIcons.svg(name, size); }

  /** 글은 모두 textContent로 넣는다(서버·음성에서 온 글을 HTML로 해석하지 않는다). */
  function h(tag, attrs) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (key) {
      var value = attrs[key];
      if (value === null || value === undefined || value === false) return;
      if (key.slice(0, 2) === "on") node[key] = value;
      else if (key === "value") node.value = value;
      else node.setAttribute(key, value === true ? "" : value);
    });
    for (var i = 2; i < arguments.length; i++) {
      [].concat(arguments[i]).forEach(function (child) {
        if (child === null || child === undefined || child === false) return;
        node.appendChild(typeof child === "object" ? child : document.createTextNode(String(child)));
      });
    }
    return node;
  }

  function uuid() {
    var b = crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    var x = Array.from(b, function (n) { return (n + 256).toString(16).slice(1); }).join("");
    return x.slice(0, 8) + "-" + x.slice(8, 12) + "-" + x.slice(12, 16) + "-" + x.slice(16, 20) + "-" + x.slice(20);
  }

  var params = new URLSearchParams(location.search);
  function apiBase() {
    // 팀원 주행 시연 실행기(demo_runtime/run.py, 화면 5512)는 서버를 8013에 띄운다. 시연 스크립트(화면 5500)와 배포는 8000
    var fallback = location.port === "5512" ? "http://127.0.0.1:8013" : "http://127.0.0.1:8000";
    if (location.port === "5513") fallback = "http://127.0.0.1:8014";
    var given = params.get("api");
    if (!given) return fallback;
    try {
      var url = new URL(given);
      if (url.protocol === "http:" || url.protocol === "https:") return url.href.replace(/\/+$/, "");
    } catch (error) { /* 기본값 */ }
    return fallback;
  }
  var API = apiBase();
  var USER = F.userName(params.get("user")); // 사용자 이름 설정값(기본 "성민", 명세 0절)
  var STORE_KEY = "mate-travel:" + API + location.search;
  // 노트북 음성 인식: 기본은 브라우저 인식(Chrome), ?stt=server면 녹음을 서버 STT로 올린다(계약 1.5.2).
  var nativeBridge = !window.laptopBridge && !!window.mateBridge;
  var STT_SERVER = params.get("stt") === "server";
  // 주행 화면 질문 뒤 자동 듣기(기본 끔, ?autolisten=on). 승인 질문·되묻기·직행 확인·회고에만, 질문 하나에 한 번, 7초까지.
  var AUTOLISTEN = params.get("autolisten") === "on";
  // 명세 시연(?scenario=spec, 서버 TRAVEL_DEMO_SCENARIO=spec과 같이 쓴다): 장소 카드에 서버의 운전 분(travel_min)을 보인다(결정 D9, area는 영문 구분 값이라 안 보인다).
  // 확정 대본(기본)은 시연 지시대로 숨긴다.
  var SPEC = params.get("scenario") === "spec";
  var SHOW_DRIVE = SPEC;

  function load() {
    try { return JSON.parse(sessionStorage.getItem(STORE_KEY)) || {}; } catch (error) { return {}; }
  }
  var saved = load();
  var sessionId = saved.sessionId || uuid();
  var state = Object.assign(L.emptyState(), saved.state || {});
  var log = saved.log || [];
  var requestIds = saved.requestIds || {};
  var ui = {
    view: saved.view || "mates",           // 처음 화면은 S1 메이트 4종 홈
    mate: saved.mate || "Travel",          // 지금 메이트(S1 카드 표시·자막 이름)
    userAt: 0,                             // 사용자가 마지막으로 말을 마친 때(하단 자막에 잠깐 남긴다)
    userTouch: false,                      // 마지막 사용자 턴이 보기 버튼 터치였다(자막에 사용자 말로 띄우지 않는다)
    mateAt: 0,                             // 메이트 말을 받은 때(소리를 껐을 때 자막에 잠깐 남긴다)
    tvPick: 0,                             // U3: 고른 영상(0~2, 화면 상태만)
    tvStep: 0,                             // U3: 0 = 영상 목록, 1 = 장면 칩·감지 장소 카드
    advisoryFor: null,                     // U6: 출발 전 확인 모달을 띄운 변경안 ID
    questionAsk: saved.questionAsk || "",  // U8: 지금 질문을 물은 메이트 문장(서버 reply.text, 회고 모달 제목). 새로 고쳐도 남긴다
    rest: saved.rest || null,              // S10~S12: 귀가 길 카페 장면 기록(F.restTrack). 서버 값만 담는다
    fastFrom: saved.fastFrom || null,      // S7: [빠른 순서 적용하기]로 연 초안 {to: 새 초안 ID, names: 누르기 전 순서의 이름}
    rating: null,                          // U8: {id: 띄운 회고 질문 ID, sent: 버튼으로 보낸 값, said: 답한 뒤 서버 문장 {saved, text}}
    fillerIndex: 0, // 즉시 맞장구를 돌려 쓰는 순번
    careSel: "rest", resting: false, playing: -1, // Care·Content 화면 모의 상태(서버에 보내지 않는다)
    airOn: false,                          // U9: ThinQ 모의의 공기청정기 표시(화면 상태만, 서버에 보내지 않는다)
    clock: null,                           // 시연 시계(GET /v1/demo/clock + 받은 때). 없으면 기기 시각
    question: saved.question || null,   // 서버가 기다리는 질문(PendingQuestion)
    questionAt: saved.questionAt || Date.now(), // 화면이 그 질문을 처음 받은 때
    expired: !!saved.expired,            // 질문이 60초를 넘겨 사라졌다(준비 화면에 다시 받기)
    leftQuestionId: saved.leftQuestionId || null, // 사용자가 직접 다른 화면으로 가며 두고 온 준비 질문(그 질문으로는 되돌리지 않는다)
    replyAt: 0,
    tab: saved.tab || "pick",
    query: "",                           // 장소 검색어(화면 상태만)
    search: null,                        // 서버 장소 검색 결과 {q, status: "ok"|"failed", hits}(검색어가 같을 때만 쓴다)
    searchAdded: [],                     // 검색으로 담아 추천에 함께 보낸 place_id(RecommendRequest.include_place_ids, 4곳까지)
    searchRegion: null,                  // 검색 담기로 마지막에 목적지로 정한 지역 이름
    page: saved.page || 0,
    plan: null,                          // 조건 수정 화면의 고른 값
    suggestions: [],
    partial: "",
    listening: false,
    lastInput: null,                     // 마지막으로 보낸 입력 방식(voice/text/touch): 자동 듣기는 직전 입력이 말일 때만
    quietClose: false,                   // 자동 듣기 7초 제한으로 닫는 중: 말이 없다는 안내를 띄우지 않는다
    autoListen: false,                   // 음성으로 시작했으면 질문을 읽은 뒤 듣기를 켠다
    busy: false,
    conn: "connecting",
    banner: "",
    sound: saved.sound !== false,
    theme: saved.theme || "dark",
    photos: [],
    shownProposalId: null,
    arrivedAt: typeof saved.arrivedAt === "number" ? saved.arrivedAt : null, // 대본 08: [도착]을 누른 구간(화면 상태만, 서버에 보내지 않는다)
    departTurns: Array.isArray(saved.departTurns) ? saved.departTurns : [], // 말로 한 출발(ack.depart)로 이미 센 turn_id
  };
  // null | "agreed" | "declined". 이번 탭 동안만 기억한다(sessionStorage, L.readConsent): 새로 고쳐도 다시 묻지 않고, 탭을 닫으면 다시 묻는다.
  // 저장소를 못 쓰면(사생활 보호 모드 등) 예전처럼 매번 묻는다. 동의 전에는 말·글을 서버로 보내지 않는 규칙은 canSendWords가 그대로 지킨다.
  function consentStorage() { try { return window.sessionStorage; } catch (error) { return null; } }
  var consent = L.readConsent(consentStorage());
  var talk;
  var leaving = false;

  function canSendWords() { return L.canSendWords(consent); }

  function save() {
    if (leaving) return;
    try {
      sessionStorage.setItem(STORE_KEY, JSON.stringify({
        sessionId: sessionId, state: state, log: log.slice(-30), requestIds: requestIds,
        view: ui.view, mate: ui.mate, question: ui.question, questionAt: ui.questionAt, expired: ui.expired, leftQuestionId: ui.leftQuestionId, tab: ui.tab, page: ui.page, sound: ui.sound, theme: ui.theme,
        arrivedAt: ui.arrivedAt, departTurns: ui.departTurns, questionAsk: ui.questionAsk, rest: ui.rest, fastFrom: ui.fastFrom,
        pendingTurnId: talk && talk.state.pendingTurnId,
      }));
    } catch (error) { /* 저장 못 해도 화면은 계속 쓴다 */ }
  }

  function say(who, text) {
    if (!text) return;
    log.push({ who: who, text: text });
    if (log.length > 30) log.shift();
    render();
  }

  // 오류 배너: 닫기 버튼, 8초 뒤 자동 해제(L.createNotice). 같은 오류가 이어지면 다시 뜬다.
  var notice = L.createNotice(function (text) {
    ui.banner = text;
    var node = $("banner");
    node.hidden = !text;
    $("bannerText").textContent = text;
  }, { set: function (fn, ms) { return setTimeout(fn, ms); }, clear: function (id) { clearTimeout(id); } });

  function banner(text) { notice.show(text || ""); }

  /** 서버 없이는 못 하는 버튼: 연결이 안 됐으면 이유를 알리고 true(부르는 쪽은 그만둔다). */
  function needsServer() {
    var why = L.serverNeededNotice(ui.conn);
    if (why) banner(why);
    return !!why;
  }

  /** 아직 화면이 없는 메뉴·버튼: 준비 중이라고 알린다. */
  function notReady() { banner(L.notReadyNotice()); }

  // --- REST ---------------------------------------------------------------

  function http(method, path, body) {
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, HTTP_TIMEOUT_MS);
    return fetch(API + path, {
      method: method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    }).then(function (response) {
      return response.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (error) { data = null; }
        if (!response.ok) throw Object.assign({ code: "INTERNAL", status: response.status }, data);
        return data;
      });
    }, function (error) {
      throw { code: error.name === "AbortError" ? "TIMEOUT" : "NETWORK" };
    }).finally(function () { clearTimeout(timer); });
  }

  /** 상태를 바꾸는 요청. 응답이 없었거나 계산 실패(INTERNAL)면 같은 request_id를 다시 쓴다. */
  function mutate(method, path, body, onId) {
    var key = method + " " + path + " " + JSON.stringify(body);
    var requestId = requestIds[key] || (requestIds[key] = uuid());
    if (onId) onId(requestId);
    save();
    return http(method, path, Object.assign({ request_id: requestId }, body)).then(function (data) {
      delete requestIds[key];
      return data;
    }, function (error) {
      if (error.code !== "NETWORK" && error.code !== "TIMEOUT" && error.code !== "INTERNAL") delete requestIds[key];
      throw error;
    });
  }

  /** 버튼 하나의 동작: 겹쳐 누르기를 막고, 실패는 쉬운 말로 알린다. 422의 message는 서버가 쓴 안내 문장이다. */
  function act(work) {
    if (ui.busy) return;
    ui.lastInput = "touch"; // 카드·화면 버튼을 눌렀다: 자동 듣기는 직전 입력이 말일 때만
    ui.busy = true;
    banner("");
    render();
    work().catch(function (error) {
      if (!error || !error.code) { console.error(error); error = { code: "UNEXPECTED" }; }
      banner(error.code === "VALIDATION_ERROR" && error.message ? error.message : L.errorText(error));
      if (error.code === "STALE_VERSION" || error.code === "NOT_FOUND") return refresh().catch(function () {});
      return null;
    }).finally(function () {
      ui.busy = false;
      render();
      runSync();
    });
  }

  function tripPath(suffix) { return "/v1/trips/" + encodeURIComponent(state.trip.id) + suffix; }
  function active() { return !!state.trip && state.trip.status === "active"; }

  function refresh() {
    if (!active()) return Promise.resolve();
    var tripId = state.trip.id;
    return http("GET", tripPath("/conditions")).then(function (ledger) {
      if (L.applyLedger(state, ledger)) render();
    }, function (error) {
      if (error.code === "NOT_FOUND" && state.trip && state.trip.id === tripId) {
        state = L.emptyState();
        ui.question = null;
        go("home");
        banner("서버가 다시 시작돼 여행 기록이 없어요. 여행을 새로 시작해 주세요.");
        return null;
      }
      throw error;
    });
  }

  function openTrip(tripId, ledger) {
    state = L.emptyState();
    state.trip = { id: tripId, status: "active" };
    state.ledger = ledger;
    ui.question = null;
    ui.suggestions = [];
    ui.tab = "pick";
    ui.page = 0;
    ui.arrivedAt = null;
    ui.rest = null;
    ui.fastFrom = null;
  }

  /** 여행을 열고(이미 있으면 그대로) 첫 준비 질문(동행)을 건다. 음성으로 시작하면 질문을 읽은 뒤 듣는다. */
  /** 여행이 없으면 연다(이 세션에 진행 중 여행이 있으면 서버 것을 따른다). */
  function ensureTrip(start) {
    // 출발지(start)·출발 시각(departure, 1.6.9)은 주행 시연 패널 값(Ride.trip)으로 덮는다. 지역 출발(start, 1.6.5)·spec 처리는 F.tripBody 그대로
    return active() ? Promise.resolve() : mutate("POST", "/v1/trips", Object.assign(F.tripBody(sessionId, start, SPEC), Ride.trip())).then(async function (trip) {
      try { await Ride.origin(trip.id, http); }
      catch (error) {
        say("system", "출발지를 적용하지 못했어요. 새 여행에서 다시 선택해 주세요.");
        throw error;
      }
      refreshClockForRide(); openTrip(trip.id, { trip_id: trip.id, version: trip.condition_version, conditions: [] });
      say("system", "여행을 시작했어요.");
    }, function (error) {
      if (error.code !== "INVALID_STATE") throw error;
      return adoptSession();
    });
  }

  /** 홈의 [한 화면에서 조건 고르기]: 여행을 열고 조건 한 화면으로. */
  function openPlan() {
    if (needsServer()) return;
    act(function () { return ensureTrip().then(function () { go("plan"); return askFirstOnPlan(); }); });
  }

  /** [조건 고르기]에 들어오면 서버의 첫 질문(동행)을 열어 메이트가 읽어 주게 한다(startTravel과 같은 호출). 이미 질문·답이 있으면 묻지 않는다. */
  function askFirstOnPlan() {
    var id = state.trip && state.trip.id;
    var companions = condition("companions");
    if (!F.shouldAskOnPlan({ tripId: id, question: ui.question, hasCompanions: !!companions, hasList: !!state.list, askedFor: ui.planAskedFor })) return Promise.resolve();
    ui.planAskedFor = id;
    return mutate("POST", tripPath("/ask"), { key: "companions" }).then(function (result) {
      if (result && result.reply) talk.announce(result.reply, "ask-" + uuid());
      if (!ui.sound) banner("소리가 꺼져 있어서 메이트가 읽어 주지 않아요. 위쪽 [음성 안내 켬]을 눌러 주세요.");
    });
  }

  function startTravel(byVoice) {
    if (needsServer()) return;
    ui.autoListen = !!byVoice && canSendWords();
    act(function () {
      return ensureTrip().then(function () {
        go("setup");
        return mutate("POST", tripPath("/ask"), { key: "companions" });
      }).then(function (result) {
        if (result && result.reply) talk.announce(result.reply, "ask-" + uuid());
      });
    });
  }

  function adoptSession() {
    return http("GET", "/v1/sessions/" + encodeURIComponent(sessionId)).then(function (session) {
      if (!session.active_trip_id) throw { code: "INVALID_STATE" };
      var id = session.active_trip_id;
      return http("GET", "/v1/trips/" + encodeURIComponent(id) + "/conditions").then(function (ledger) {
        if (!state.trip || state.trip.id !== id) openTrip(id, ledger);
        else L.applyLedger(state, ledger);
        setQuestion(L.knownQuestion(session.pending_question));
      });
    });
  }

  function recommend() {
    var sent;
    return mutate("POST", tripPath("/recommend"), { base_version: state.ledger.version }, function (id) {
      L.noteRequest(state, (sent = id));
    }).then(function (list) {
      L.applyCandidates(state, list, sent);
      state.selected = [];
      ui.page = 0;
      ui.tab = "pick";
      go("places");
    });
  }

  /** 조건 수정 화면: 고른 값을 PATCH로 저장한 뒤 추천을 다시 부른다(PATCH는 추천을 다시 계산하지 않는다, 1.5.3). */
  function savePlan(tab) { ui.manualList=false;
    var change = F.planPatch(state.ledger.conditions, ui.plan);
    ui.planDirty = false;
    act(function () {
      var saving = change.set.length || change.remove.length
        ? mutate("PATCH", tripPath("/conditions"), { base_version: state.ledger.version, set: change.set, remove: change.remove })
          .then(function (ledger) { L.applyLedger(state, ledger); })
        : Promise.resolve();
      return saving.then(recommend).then(function () {
        if (tab) ui.tab = tab; // [장소 직접 고르기]는 전체 탭으로(act가 끝나며 다시 그린다)
      });
    });
  }

  function makeCourse(ids, adjustment) {
    if (!ids.length) {
      banner("조건에 맞는 곳이 없어 코스를 만들지 않았어요. 장소를 직접 담아 주세요.");
      return;
    }
    act(function () {
      var request = { trip_id: state.trip.id, candidate_ids: ids, list_version: state.list.list_version };
      var endpoint = "/v1/itineraries";
      if (adjustment && adjustment.expected_return) {
        endpoint = "/v1/demo/adjusted-course";
        request.trim = adjustment.trim;
        request.expected_return = adjustment.expected_return;
      }
      return mutate("POST", endpoint, request).then(function (result) {
        L.applyProposal(state, result.proposal);
        state.frontId = result.proposal.id;
        go("review");
        // 코스 비교 화면에서 말한 빼기·추가: 방금 연 초안을 본 것으로 같은 말을 보낸다(서버가 초안을 고치고 승인 질문을 건다)
        var edit = ui.pendingEdit;
        ui.pendingEdit = null;
        if (F.pendingEditDue(edit, Date.now())) { ui.shownProposalId = result.proposal.id; talk.resend(edit.text, edit.mode); }
      }, function (error) {
        ui.pendingEdit = null; // [코스 확인]이 실패했으면 기다리던 말도 버린다
        if (error.code === "STALE_VERSION") state.listOutdated = true;
        throw error;
      });
    });
  }

  function decide(proposal, decision) {
    act(function () {
      return mutate("POST", "/v1/proposals/" + encodeURIComponent(proposal.id) + "/decision", {
        base_version: state.itineraryVersion, decision: decision, input_mode: "touch",
      }).then(function (result) {
        if (decision === "approve") {
          L.applyItinerary(state, result.itinerary);
          L.closeProposal(state, proposal.id);
          if (F.isRest(proposal)) ui.rest = null; // 카페를 들르는 코스로 확정: 주행 화면으로
          say("system", "코스를 확정했어요.");
          go("course");
        } else {
          L.closeProposal(state, proposal.id);
          var later = F.isRest(proposal) ? F.laterReply(result) : null;
          // 카페 안 거절([다음에 갈게요]): 서버가 말과 같은 문장·직행 확인 질문을 주면 말 응답처럼 읽는다(onReply가
          // 남겨 둠 단계·질문 보기·자막을 정한다). 소리는 reply.speech_id(미리 만든 소리, 없으면 단말 TTS).
          // 읽던 소리(카페 안내 등)를 먼저 멈춘다: 읽는 중이면 announce가 새 문장을 읽지 않고 건너뛴다.
          if (later) { talk.stopSpeech(); talk.announce(later, "later-" + proposal.id); }
          else if (F.isRest(proposal)) { ui.rest = null; go("course"); } // reply 없음(명세 흐름이 아님): 확정 코스 그대로
          else go(state.itinerary ? "course" : "places");
        }
      }, function (error) {
        if (error.code === "PROPOSAL_NOT_OPEN") L.closeProposal(state, proposal.id);
        if (error.code === "STALE_VERSION") L.noteItineraryVersion(state, error.current_version);
        throw error;
      });
    });
  }

  /**
   * 도착 카드의 [다음 장소로 출발]·[울산으로 출발]: POST /v1/trips/{id}/depart(request_id, base_version = 확정 일정 버전).
   * 응답 Trip.progress로 다음 목적지를 바꾼다. 늦게 온 앞선 진행 상태와 다른 여행의 응답은 버린다(F.newerProgress).
   * 응답이 없으면(시간 초과·연결) mutate가 같은 request_id를 남겨 다시 눌러도 한 번만 출발한다.
   */
  function depart() {
    var tripId = state.trip.id;
    act(function () {
      return mutate("POST", tripPath("/depart"), { base_version: state.itineraryVersion || null }).then(function (trip) {
        if (!state.trip || state.trip.id !== tripId) return;
        state.trip.progress = F.newerProgress(state.trip.progress, trip, tripId);
        ui.arrivedAt = null;
      }, function (error) {
        if (error.code === "STALE_VERSION") L.noteItineraryVersion(state, error.current_version);
        throw error;
      });
    });
  }

  /** 주행 화면의 [여행 끝내기]: 결과를 말해 주는 확인을 거쳐 기존 끝내기 흐름(POST /end → 회고)으로. */
  function confirmEndTrip() {
    askConfirm({ key: "end", title: F.END_TRIP_CONFIRM, yes: "여행 끝내기", no: "계속 안내받기", run: endTrip });
  }

  function endTrip() {
    talk.stopSpeech(); // 버튼으로 끝낼 때만 읽던 소리를 멈춘다. 말 종료·세션 따라가기는 서버 회고 질문 소리를 끊지 않는다
    act(function () {
      return mutate("POST", tripPath("/end"), {}).then(showSummary);
    });
  }

  function showSummary(summary) {
    state.summary = summary;
    state.trip.status = summary.trip.status;
    state.proposals = [];
    // 회고 질문(U8): 종료 응답의 reply(버튼 종료도 말 종료와 같은 문장·질문)를 띄우고 읽는다. reply가 없으면(재전송,
    // 말 종료 뒤 화면이 보낸 종료) 말 종료가 이미 건 회고 질문을 지우지 않는다(F.afterEnd).
    var next = F.afterEnd(ui.question, ui.questionAsk, summary);
    ui.question = next.question;
    ui.questionAsk = next.ask;
    if (next.question) { ui.questionAt = Date.now(); ui.expired = false; }
    go("finish");
    if (next.reply) talk.announce(next.reply, "end-" + summary.trip.id); // speech_id는 있으면 서버 소리를, 없으면 셸 TTS가 text를 읽는다(announce가 가른다)
    syncSession(); // 세션에 걸린 회고 질문(rating)도 읽어 U8 모달을 띄운다
  }

  /** 처음부터: 진행 중 여행을 서버에서 끝내고(실패해도) 새 세션으로 연다. */
  function restart() {
    talk.stopSpeech();
    talk.dispose();
    if (ui.listening) window.mateBridge.stopListening();
    var ending = active() ? http("POST", tripPath("/end"), { request_id: uuid() }).catch(function () {}) : Promise.resolve();
    ending.then(function () {
      leaving = true;
      sessionStorage.removeItem(STORE_KEY);
      try { sessionStorage.setItem(STORE_KEY, JSON.stringify({ sound: ui.sound, theme: ui.theme })); } catch (e) { /* 무시 */ }
      location.reload();
    });
  }

  // --- 말로 바꾼 모드·여행 따라가기(app.js와 같은 규칙) ------------------------

  var syncWanted = false;
  function syncSession() { syncWanted = true; runSync(); }
  function runSync() {
    if (!syncWanted || ui.busy || leaving) return;
    syncWanted = false;
    ui.busy = true;
    followSession().catch(function (error) { banner(L.errorText(error)); }).finally(function () {
      ui.busy = false;
      render();
    });
  }
  function followSession() {
    return http("GET", "/v1/sessions/" + encodeURIComponent(sessionId)).then(function (session) {
      if (session && session.mode) {
        ui.mate = F.mateForMode(session.mode); // 메이트 표시는 서버 모드를 따른다
        var next = F.viewForMode(ui.view, session.mode, SPEC); // 말로 부른 ThinQ·Care·Content Mate도 버튼과 같이 그 화면으로
        if (F.entersThinq(ui.view, next)) ui.airOn = false;
        if (F.entersMateScreen(ui.view, next)) resetMateScreen();
        ui.view = next;
      }
      var waiting = session && L.knownQuestion(session.pending_question);
      if (F.isRating(waiting)) setQuestion(waiting, F.ratingAsk(waiting, state.summary)); // 끝난 여행의 회고 질문(U8). 다른 질문은 아래 규칙 그대로
      var change = L.tripChange(state, session);
      if (change === "started") {
        var id = session.active_trip_id;
        return http("GET", "/v1/trips/" + encodeURIComponent(id) + "/conditions").then(function (ledger) {
          openTrip(id, ledger);
          setQuestion(L.knownQuestion(session.pending_question)); // 말로 시작하면 서버가 첫 질문을 걸어 둔다
          go(ui.question ? "setup" : "plan");
        });
      }
      if (change !== "ended") return null;
      return mutate("POST", tripPath("/end"), {}).then(showSummary, function (error) {
        if (error.code !== "NOT_FOUND") throw error;
        state = L.emptyState();
        go("home");
      });
    });
  }

  // --- 질문 ----------------------------------------------------------------

  /** 서버 질문을 받는다. 새 질문(다른 question_id)이면 받은 시각을 새로 찍는다(같은 질문은 시간을 다시 세지 않는다). */
  function setQuestion(q, ask) {
    if (q && (!ui.question || ui.question.question_id !== q.question_id)) {
      ui.questionAt = Date.now();
      ui.questionAsk = ask || "";
    }
    ui.question = q;
    if (q) ui.expired = false;
  }

  /** 받은 지 60초가 지난 질문은 서버가 버렸다: 화면에서도 지우고 '질문이 지나갔어요'를 보인다.
   *  직행 확인·회고는 서버가 60초 뒤에도 버튼을 받으므로 지우지 않는다(F.questionExpired). */
  function expireQuestion() {
    if (!F.questionExpired(ui.question, ui.questionAt, Date.now())) return false;
    ui.question = null;
    ui.expired = true;
    return true;
  }

  /** 질문 다시 받기: POST /ask(key 없음) = 첫 질문(동행)부터 차례로 다시 묻는다(계약 1.5.3 AskRequest). */
  function askAgain() {
    act(function () {
      ui.expired = false;
      go("setup");
      return mutate("POST", tripPath("/ask"), {}).then(function (result) {
        if (result && result.reply) talk.announce(result.reply, "ask-" + uuid());
      });
    });
  }

  // --- 화면 이동 ------------------------------------------------------------

  function go(view) {
    if (view === "plan") { ui.plan = F.planFromLedger(state.ledger ? state.ledger.conditions : []); ui.planBase = F.planFromLedger(state.ledger ? state.ledger.conditions : []); ui.planDirty = false; ui.planVer = state.ledger ? state.ledger.version : null; }
    // 직접 간 화면은 지금 열린 준비 질문 때문에 질문 화면으로 되돌리지 않는다(새 질문이 오면 다시 따라간다).
    ui.leftQuestionId = view !== "setup" && ui.question ? ui.question.question_id : null;
    ui.planHold = false; ui.planReady = false; // 조건 화면을 떠나면 [추천 코스 보기] 대기를 푼다
    if (F.entersThinq(ui.view, view)) ui.airOn = false; // ThinQ 화면에 들어올 때마다 공기청정기 표시를 처음으로
    if (F.entersMateScreen(ui.view, view)) resetMateScreen();
    ui.view = view;
    render();
  }

  /** 서버 질문이 준비 질문이면 질문 화면으로 간다(사용자가 두고 온 같은 질문이면 그대로). */
  function followQuestion() {
    ui.view = F.viewForQuestion(ui.view, ui.question, ui.leftQuestionId, active());
  }

  // --- 그리기 ---------------------------------------------------------------

  function btn(label, onclick, opts) {
    var o = opts || {};
    return h("button", {
      type: "button", class: (o.cls || "ltm-btn") + " cursor-interaction", onclick: onclick,
      disabled: ui.busy || o.disabled, "aria-pressed": o.pressed, "aria-label": o.aria,
    }, o.glyph ? icon(o.glyph) : null, label);
  }
  function primary(label, onclick, opts) {
    return btn(label, onclick, Object.assign({ cls: "gm-primary ltm-btn ltm-btn--primary ltm-btn--lg" }, opts || {}));
  }
  /** 시제품의 모양만 옮긴 버튼(서버 기능이 없다). 눌러도 아무 일도 하지 않는다. */
  function shell(cls, children, aria, onclick) {
    return h("button", { type: "button", class: cls + " cursor-interaction", "aria-label": aria || null, tabindex: onclick ? "0" : "-1", onclick: onclick || null }, children);
  }

  function steps(current, prepAnswered) {
    return h("ol", { class: "ltm-steps", "aria-label": "여행 준비 단계" }, ["조건", "장소", "코스", "주행"].map(function (label, i) {
      var note = F.stepNote(i, current, prepAnswered !== false);
      return h("li", { class: "ltm-steps__item", "data-done": i < current ? "" : null, "data-auto": note ? "" : null, "aria-current": i === current ? "step" : null },
        h("b", {}, i + 1), label, note ? h("small", {}, note) : null);
    }));
  }

  function photo(placeId, name, cls) {
    var file = F.photoFor(placeId, name, ui.photos);
    if (file) return h("img", { src: "assets/places/" + encodeURIComponent(file), alt: name || "", class: cls || null });
    return h("span", { class: "tm-ph " + (cls || ""), "aria-hidden": "true" }, icon("image", 30));
  }

  function condition(key) {
    return state.ledger && state.ledger.conditions.filter(function (c) { return c.key === key; })[0];
  }

  var PREP_KEYS = ["companions", "mood", "return_by"];
  var PREP_ASK = { companions: "누구와 함께 가세요?", mood: "오늘은 어떤 여행이 끌리세요?", return_by: "언제까지 집에 돌아오면 될까요?" };
  var START_NAME = params.get('from') || M.START.name;

  /** 지도 위 조건 배지(시제품 .gm-context). */
  function contextBadges() {
    var parts = PREP_KEYS.map(condition).filter(Boolean).map(function (c) {
      return h("span", { class: "ltm-badge" }, (c.key === "return_by" ? "귀가 " : "") + F.conditionText(c));
    });
    return h("div", { class: "gm-context ltm-glass" }, parts,
      btn("조건 수정", function () { go("plan"); }, { cls: "gm-secondary ltm-btn ltm-btn--ghost ltm-btn--sm" }));
  }

  /** 지도 확대·축소 버튼: 시제품 모양만(이 지도는 고정 범위로 그린다). */
  function mapControls() {
    return h("div", { class: "ltm-map-ctl gm-map-controls", "aria-hidden": "true" },
      shell("ltm-btn ltm-btn--icon", icon("plus")), shell("ltm-btn ltm-btn--icon", icon("minus")),
      shell("ltm-btn ltm-btn--icon", icon("locate-fixed")));
  }

  // 홈 -----------------------------------------------------------------------
  function startButton(main, label, detail, glyph, onclick) {
    return h("button", { type: "button", class: "gm-start__btn" + (main ? " gm-start__btn--voice" : "") + " cursor-interaction",
      onclick: onclick, disabled: ui.busy },
      h("span", { class: "gm-start__icon" }, icon(glyph)), h("span", {}, h("b", {}, label), h("small", {}, detail)));
  }

  function viewHome() {
    var going = active();
    var center = going
      ? [h("h1", { class: "gm-start__title" }, "여행이 아직", h("br"), "진행 중이에요."),
        h("p", { class: "gm-start__guide" }, "하던 곳부터 이어갈 수 있어요.")]
      : [h("h1", { class: "gm-start__title" }, "오늘은 어디로", h("br"), "떠나볼까요?"),
        h("p", { class: "gm-start__guide" }, "말로 물어봐도, 손으로 골라도 좋아요.", h("br"), "편한 쪽을 눌러 주세요.")];
    var actions = going
      ? [startButton(true, "여행 이어가기", "하던 단계로 돌아가요", "navigation", resume),
        startButton(false, "여행 끝내기", "다녀온 곳을 남기고 마쳐요", "flag", endTrip)]
      : [startButton(true, "TV에서 본 곳 보기", "어제 본 영상 속 장소를 찾아요", "tv", showTv),
        startButton(false, "조건 고르기", "동행·분위기·귀가 시각을 골라요", "sliders-horizontal", openPlan)];
    var drive = going
      ? h("div", { class: "gm-drivecard ltm-glass" }, h("span", { class: "gm-drivecard__mark" }, icon("navigation")),
        h("div", {}, h("small", {}, "진행 중인 여행"), h("b", {}, F.driveCardTitle(state.itineraryVersion, state.proposals.length)),
          h("span", {}, PREP_KEYS.map(condition).filter(Boolean).map(F.conditionText).join(" · ") || "조건을 정하는 중")),
        btn("이어가기", resume, { cls: "gm-secondary ltm-btn" }))
      : h("div", { class: "gm-drivecard ltm-glass" }, h("span", { class: "gm-drivecard__mark" }, icon("sparkles")),
        h("div", {}, h("small", {}, "오늘의 드라이브 추천"), h("b", {}, "질문 세 개로 코스 짜기"), h("span", {}, "동행 · 분위기 · 귀가 시각")),
        btn("시작하기", function () { startTravel(false); }, { cls: "gm-secondary ltm-btn" }));
    var minis = state.list && state.list.candidates.length
      ? h("section", { class: "gm-home__places", "aria-label": "추천 장소" }, h("h2", {}, "이런 곳은 어때요?"),
        h("ul", { class: "gm-minis" }, state.list.candidates.slice(0, 3).map(function (c) {
          var name = L.stripPlaceTag((c.place && c.place.name) || L.UNKNOWN_NAME);
          return h("li", {}, h("button", { type: "button", class: "gm-mini cursor-interaction", onclick: function () { go("places"); } },
            photo(c.place_id, name), h("span", { class: "gm-tags" }, placeTags(c)),
            h("span", { class: "gm-mini__text" }, h("b", {}, name), h("small", {}, (c.place && c.place.category) || "추천"))));
        })))
      : null;
    return h("section", { class: "ltm-main gm-home" },
      h("div", { class: "ltm-card ltm-card--hero gm-hero" },
        h("div", { class: "gm-hero__top" }, h("span", { class: "gm-slogan", role: "img", "aria-label": "Life’s Good." }), center),
        h("div", { class: "gm-start__actions" }, actions)),
      h("div", { class: "gm-home__side" },
        mapCard({ view: "places", candidates: [], all: [], picked: [] }, [
          h("div", { class: "gm-place-now ltm-glass" }, icon("locate"), "현재 위치 ", h("b", {}, START_NAME)), drive, mapControls()]),
        minis));
  }

  // S1 메이트 4종 홈·S2 Travel 인사·S15 엔딩 -------------------------------------
  // 마크업·클래스는 디자인 기준 UI.html(장면 1·2·15) 그대로. 캐릭터 그림은 mates.js(window.LG_MATES).

  var MATE_FX = { M03: ["i", "", 3], M04: ["i", "", 3], M05: ["b", "!", 1], M06: ["i", "", 1] };
  var MATE_FX_JOY = ["♥", "✦", "♥", "✦", "✦"]; // M08 기뻐하기

  function mateFx(move) {
    if (move === "M08") return MATE_FX_JOY.map(function (c) { return h("i", {}, c); });
    var fx = MATE_FX[move];
    if (!fx) return [];
    var out = [];
    for (var i = 0; i < fx[2]; i++) out.push(h(fx[0], {}, fx[1] || null));
    return out;
  }

  /** 표정 바꾸기(F.mateFace): 동작 번호와 눈 감기만 바꾼다(그림은 그대로). */
  function setFace(figure, face) {
    if (!figure) return;
    if (figure.dataset.move !== face.move) {
      figure.dataset.move = face.move;
      var fx = figure.querySelector(".gm-mt-fx");
      fx.replaceChildren.apply(fx, mateFx(face.move));
    }
    figure.dataset.sleep = String(!!face.sleep);
    figure.dataset.listen = String(!!face.listen);
  }

  /** 메이트 캐릭터 한 명(UI.html mateArt와 같은 구조). 그림이 없으면 빈 자리. */
  function mateFigure(key, face) {
    var m = window.LG_MATES && window.LG_MATES[key];
    if (!m) return h("span", { class: "gm-mt", "data-mate": key });
    function at(b) { return "left:" + b[0] + "%;top:" + b[1] + "%;width:" + b[2] + "%;height:" + b[3] + "%"; }
    function pic(part, cls) { return h("img", { class: cls, src: part.src, alt: "", draggable: "false", style: at(part.box) }); }
    function arm(side) { return h("img", { class: "gm-mt-arm gm-mt-arm--" + side, src: m.arm, alt: "", draggable: "false" }); }
    var legs = [pic(m.legs[0], "gm-mt-leg gm-mt-leg--l"), pic(m.legs[1], "gm-mt-leg gm-mt-leg--r")];
    var eyes = m.eyes.map(function (eye) {
      return h("i", { class: "gm-mt-eye", style: at(eye.box) }, h("i", { class: "gm-mt-pupil", style: at(eye.pupil) }), h("i", { class: "gm-mt-lid" }));
    });
    var torso = h("span", { class: "gm-mt-torso" }, arm("l"), arm("r"), pic(m.body, "gm-mt-body"), eyes);
    var front = h("span", { class: "gm-mt-front" }, m.sit ? null : legs, torso, m.sit ? legs : null);
    var figure = h("span", { class: "gm-mt", "data-mate": key, style: "--fur:" + m.fur },
      h("span", { class: "gm-mt-walk" }, front, pic(m.side, "gm-mt-side"), pic(m.back, "gm-mt-back")),
      h("span", { class: "gm-mt-fx" }));
    setFace(figure, face || { move: "M01", sleep: false });
    return figure;
  }

  /** 창(확인·점검·회고) 위에 얹는 메이트 그림: 지금 모드의 캐릭터와 색(Travel이면 예전 그대로). */
  function dialogMate(face) {
    var key = F.mateKey(ui.mate);
    return h("span", { class: "gm-dialog__mate", "aria-hidden": "true", style: "--ltm-mate-tint:" + tint(key) }, mateFigure(key, face));
  }

  function tint(key) { return (window.LG_MATES && window.LG_MATES[key] && window.LG_MATES[key].tint) || "#a56bff"; }

  /** S1 카드 고르기(F.mateChoice): Content·Care·ThinQ는 서버 모드만 바꾸고, Travel은 S2 인사(진행 중 여행이면 이어가기 홈). */
  function mateHintCount() {
    try { return Number(localStorage.getItem("tm_mate_hint")) || 0; } catch (e) { return 0; }
  }
  function mateHintBump() {
    try { localStorage.setItem("tm_mate_hint", String(mateHintCount() + 1)); } catch (e) { /* 무시 */ }
  }

  function chooseMate(key) {
    mateHintBump();
    var choice = F.mateChoice(key, active(), SPEC);
    if (!choice.mode) {
      ui.mate = key;
      go(choice.view);
      return;
    }
    act(function () {
      return mutate("PUT", "/v1/sessions/" + encodeURIComponent(sessionId) + "/mode", { mode: choice.mode }).then(function (result) {
        ui.mate = F.mateForMode(result && result.session ? result.session.mode : choice.mode);
        // 여행 모드에서 나가며 진행 중 여행을 물으면(mode_switch) 서버가 mode.changed의 announce로 읽어 준다.
        // 읽어 주기 전에도 ThinQ 화면이 그 질문을 보이도록 PUT 응답의 질문을 먼저 받는다(같은 질문이면 그대로).
        var asked = L.knownQuestion(result && result.question);
        if (asked) setQuestion(asked);
        go(choice.view);
      });
    });
  }

  /** 왼쪽 메뉴(F.railChoice): 진행 중 여행이면 [여행 모드]·[지도]도 Travel 카드와 같은 PUT mode=travel을 먼저 거친다. */
  /** 왼쪽 메뉴 [저장 장소]: 후보 가운데 영상에서 찜한 곳만 장소 화면의 저장 탭으로(서버가 준 값만 쓴다). 담기는 그 카드에서. */
  function openSaved() {
    if (!state.list) { banner("추천을 받으면 저장 장소를 볼 수 있어요."); resume(); return; }
    ui.tab = "saved"; ui.query = ""; ui.search = null;
    go("places");
  }

  function chooseRail(rail) {
    var choice = F.railChoice(rail, active(), !!state.itineraryVersion);
    if (!choice) { banner(L.railNotice(rail, active())); return; }
    if (choice.mode && needsServer()) return;
    function then() {
      if (choice.then === "mates") go("mates");
      else if (choice.then === "plan") openPlan();
      else if (choice.then === "course") go("course");
      else if (choice.then === "saved") openSaved();
      else resume();
    }
    if (!choice.mode) { then(); return; }
    act(function () {
      return mutate("PUT", "/v1/sessions/" + encodeURIComponent(sessionId) + "/mode", { mode: choice.mode }).then(function (result) {
        ui.mate = F.mateForMode(result && result.session ? result.session.mode : choice.mode);
        then();
      });
    });
  }

  // S14 ThinQ 제안·ThinQ 모의(U9) -------------------------------------------------
  // 화면 모의만: [ThinQ Mate 부르기]는 서버 모드만 thinq로 바꾸고(S1 카드와 같은 PUT), 가전 상태와 [응, 부탁해]는 화면 표시다.

  function viewThinqOffer() {
    var lines = F.THINQ.offer.replace("전에 ", "전에|").replace("메이트를 ", "메이트를|").split("|"); // UI.html처럼 세 줄로
    var title = [];
    lines.forEach(function (line, i) { if (i) title.push(h("br")); title.push(line); });
    return h("section", { class: "ltm-main ltm-main--focus" },
      h("div", { class: "ltm-card ltm-card--hero dm-hello" },
        h("span", { class: "ltm-eyebrow" }, icon("compass"), "Travel Mate"),
        h("h1", { "aria-label": F.THINQ.offer }, title),
        h("div", { class: "dm-row" },
          primary(F.THINQ.call, function () { chooseMate("ThinQ"); }, { glyph: "house-plug" }),
          btn(F.THINQ.skip, showEnding, { cls: "ltm-btn ltm-btn--lg" })),
        h("span", { class: "dm-hello__art", "aria-hidden": "true", style: "--ltm-mate-tint:" + tint("ThinQ") }, mateFigure("ThinQ", { move: "M05", sleep: false }))));
  }

  // Care·Content 메이트 화면(216곳 화면만). 화면 모의: 서버를 부르지 않고 소리·타이머도 없다. 메이트 모드 전환은 S1 카드(PUT mode)가 이미 했다.
  function resetMateScreen() { ui.careSel = "rest"; ui.resting = false; ui.playing = -1; }

  function viewCare() {
    var m = F.careView(ui.careSel, ui.resting);
    var cur = F.CARE.filter(function (c) { return c.key === ui.careSel; })[0] || F.CARE[0];
    return h("section", { class: "ltm-main ltm-main--focus" },
      h("div", { class: "ltm-card gm-restmate" },
        h("nav", { class: "gm-restmate__menu", "aria-label": "Care Mate 메뉴" }, m.items.map(function (c) {
          return h("button", { type: "button", class: "gm-restmate__item cursor-interaction", "data-care": c.key, "aria-current": c.selected ? "true" : null,
            onclick: function () { ui.careSel = c.key; ui.resting = false; render(); } },
            icon(c.glyph, 24), h("span", {}, h("b", {}, c.name), h("small", {}, c.minutes + "분")));
        })),
        h("div", { class: "gm-restmate__main" },
          h("span", { class: "ltm-eyebrow" }, icon("heart-pulse"), m.eyebrow),
          h("h1", {}, m.title), h("p", {}, m.body),
          primary(m.button, function () { ui.resting = true; render(); }, { glyph: cur.glyph }),
          h("p", { class: "gm-restmate__state", role: "status" }, m.resting ? m.resting + " · " + m.note : "")),
        h("span", { class: "gm-restmate__art", "aria-hidden": "true", style: "--ltm-mate-tint:" + tint("Care") }, mateFigure("Care", F.mateFace("Care", false)))));
  }

  function viewContent() {
    var m = F.contentView(ui.playing);
    return h("section", { class: "ltm-main ltm-main--focus" },
      h("div", { class: "ltm-card gm-musicmate" },
        h("div", { class: "gm-content__main" },
          h("span", { class: "ltm-eyebrow" }, icon("music"), m.eyebrow),
          h("h1", {}, m.title),
          h("ul", { class: "gm-mtracks" }, m.tracks.map(function (t, i) {
            return h("li", {}, h("button", { type: "button", class: "gm-mtrack cursor-interaction", "data-track": String(i), "aria-pressed": t.playing ? "true" : "false",
              onclick: function () { ui.playing = i; render(); } },
              h("span", { class: "gm-mtrack__art" }, icon(t.playing ? "pause" : "play", 24)),
              h("span", {}, h("b", {}, t.title), h("small", {}, t.playing ? "재생 중 · " + t.sub : t.sub))));
          })),
          h("p", { class: "gm-content__note" }, m.note)),
        h("span", { class: "gm-content__art", "aria-hidden": "true", style: "--ltm-mate-tint:" + tint("Content") }, mateFigure("Content", F.mateFace("Content", false)))));
  }

  function viewThinq() {
    var m = F.thinqView(ui.airOn, ui.question, ui.questionAsk);
    return h("section", { class: "ltm-main ltm-main--focus" },
      h("div", { class: "ltm-sheet gm-thinq" },
        h("span", { class: "ltm-eyebrow" }, icon("house-plug"), "ThinQ Mate"),
        h("h1", { class: "ltm-sheet__title" }, m.title),
        h("ul", { class: "gm-appliances" }, m.appliances.map(function (a) {
          return h("li", {}, icon(a.glyph), h("b", {}, a.name), h("small", {}, a.detail),
            h("span", { class: "ltm-badge" + (a.now === "작동 중" ? " ltm-badge--ok" : "") }, a.now));
        })),
        m.asked
          // 서버 질문이 걸려 있으면 공기청정기 제안 대신 그 질문(보기는 서버 값 그대로 보낸다)
          ? h("div", { class: "dm-idea", role: "status" }, icon("circle-help"),
            h("div", {}, h("span", { class: "dm-tag dm-tag--idea" }, m.asked.tag), h("b", {}, m.asked.text)),
            h("div", { class: "dm-row" }, m.asked.choices.map(function (c) {
              return btn(c.label, function () { talk.sendChoice(c.value, c.label, m.asked.questionId); }, { cls: "ltm-btn ltm-btn--lg" });
            })))
          : h("div", { class: "dm-idea", role: "status" }, icon("fan"),
            h("div", {}, h("span", { class: "dm-tag dm-tag--idea" }, m.idea.tag), h("b", {}, m.idea.text)),
            m.idea.confirm
              ? h("div", { class: "dm-row" }, primary(m.idea.confirm, function () { ui.airOn = true; render(); }))
              : btn(F.THINQ.finish, showEnding, { cls: "ltm-btn ltm-btn--lg", glyph: "sparkles" })),
        h("p", { class: "gm-foot-note" }, m.note)));
  }

  function viewMates() {
    var cards = F.MATES.map(function (row, i) {
      var key = row[0];
      var figure = mateFigure(key, F.mateFace(key, false));
      function face(hovered) { return function () { setFace(figure, F.mateFace(key, hovered)); }; }
      return h("button", {
        type: "button", class: "dm-mode cursor-interaction", "data-mode": key, disabled: ui.busy,
        "aria-current": ui.mate === key && key !== "Travel" ? "true" : null,
        style: "--tint:" + tint(key) + ";--d:" + (i * 0.35) + "s",
        onclick: function () { chooseMate(key); },
        onmouseenter: face(true), onmouseleave: face(false), onfocus: face(true), onblur: face(false),
      }, h("span", { class: "dm-mode__art" }, figure), h("b", {}, row[1]), h("small", {}, row[2]));
    });
    var now = F.MATES.filter(function (row) { return row[0] === ui.mate; })[0];
    return h("section", { class: "ltm-main ltm-main--focus" },
      h("div", { class: "ltm-card ltm-card--hero dm-modes" },
        h("span", { class: "gm-slogan", role: "img", "aria-label": "Life’s Good." }),
        h("span", { class: "dm-product" }, "LG AI Mate"),
        h("h1", {}, F.mateTitle(SPEC)),
        h("div", { class: "dm-modes__row" }, cards),
        h("p", { class: "dm-modes__now", role: "status" }, now && ui.mate !== "Travel" ? "지금 메이트 · " + now[1] : (F.mateHintShown(mateHintCount()) ? "눌러서 메이트 바꾸기" : ""))));
  }

  /** S2의 [TV에서 본 곳 보기]: U3 TV 시청 목록(S3)으로. 서버를 부르지 않는다. */
  function showTv() {
    ui.tvStep = 0;
    ui.tvPick = 0;
    go("tv");
  }

  /** U3 [여행 후보에 넣기]: 찜 호출 없이(월정교는 이미 찜) F.tvAdd가 정한 곳으로. 여행이 없으면 기존 시작 경로. */
  function addFromTv() {
    var next = F.tvAdd(active(), state.list, L.listIsCurrent(state), F.tvView(ui.tvStep, state.list, ui.tvPick).videos[ui.tvPick || 0].place_id);
    banner(F.TV_ADDED_NOTICE);
    if (next.go === "start") { startTravel(false); return; }
    if (next.go === "places") { ui.tab = next.tab; go("places"); return; }
    resume();
  }

  function viewTv() {
    var m = F.tvView(ui.tvStep, state.list, ui.tvPick);
    var videos = h("ul", { class: "dm-list", "aria-label": m.hint }, m.videos.map(function (v, i) {
      return h("li", {}, h("button", { type: "button", class: "dm-video cursor-interaction", disabled: !v.enabled,
        "aria-pressed": String(v.pressed), onclick: v.enabled ? function () { ui.tvPick = i; ui.tvStep = 1; render(); } : null },
      h("span", {}, photo(v.place_id, v.name), icon("play")), h("b", {}, v.title), h("small", {}, v.watched)));
    }));
    var offer = m.offer
      ? h("div", { class: "dm-offer ltm-glass" },
        h("span", { class: "gm-tags" }, h("span", { class: "gm-tag gm-tag--tv" }, icon("tv"), "TV에서 본 곳"), h("span", { class: "gm-tag" }, "시연 예시")),
        h("h2", {}, L.stripPlaceTag(m.offer.name)), h("p", {}, m.offer.plain),
        h("div", { class: "dm-row" },
          btn("다음에 볼게요", function () { startTravel(false); }, { cls: "ltm-btn ltm-btn--lg" }),
          primary("여행 후보에 넣기", addFromTv, { glyph: "plus" })))
      : h("div", { class: "dm-tv__title" }, h("small", {}, m.playing),
        primary("영상 속 장소 찾기", function () { ui.tvStep = 1; render(); }, { glyph: "sparkles" }));
    return h("section", { class: "ltm-main gm-main--split" },
      h("div", { class: "ltm-sheet dm-sheet" }, h("span", { class: "ltm-eyebrow" }, icon("tv"), m.source),
        h("h1", { class: "ltm-sheet__title" }, m.title), videos,
        h("p", { class: "gm-foot-note dm-consent" }, icon("shield-check"), m.note)),
      h("section", { class: "ltm-card dm-tv", "aria-label": "영상 플레이어(시연 예시)" },
        photo(m.videos[m.pick].place_id, m.videos[m.pick].name, "dm-tv__img"),
        h("div", { class: "dm-tv__bar" }, h("i"), m.chip ? h("b", {}, icon("map-pin"), m.chip) : null),
        offer));
  }

  function viewHello() {
    var lines = F.greeting(USER).replace(" 오늘 여행은 ", "|오늘 여행은|").split("|"); // UI.html처럼 세 줄로
    var title = [];
    lines.forEach(function (line, i) { if (i) title.push(h("br")); title.push(line); });
    return h("section", { class: "ltm-main ltm-main--focus" },
      h("div", { class: "ltm-card ltm-card--hero dm-hello" },
        h("span", { class: "ltm-eyebrow" }, icon("compass"), "Travel Mate"),
        h("h1", { "aria-label": F.greeting(USER) }, title),
        h("div", { class: "dm-row" },
          primary("TV에서 본 곳 보기", showTv, { glyph: "tv" }),
          btn("조건 고르기", openPlan, { cls: "ltm-btn ltm-btn--lg", glyph: "sliders-horizontal" }))
        // 음성은 하단 [메이트 부르기]가 맡는다(마이크 창만 연다).
        ,
        h("span", { class: "dm-hello__art", "aria-hidden": "true" }, mateFigure("Travel", { move: "M02", sleep: false }))));
  }

  /** S15 엔딩 화면에 들어가기(시연 마지막 장면). 읽던 소리는 멈춘다. */
  function showEnding() {
    if (talk) talk.stopSpeech();
    ui.rating = null; // 엔딩 위에 회고 모달이 남지 않게(서버 호출 없음)
    go("ending");
  }

  function viewEnding() {
    var cast = F.MATES.map(function (row, i) {
      return h("span", { style: "--d:" + (i * 0.14) + "s;--tint:" + tint(row[0]) }, mateFigure(row[0], { move: row[0] === "Travel" ? "M08" : "M02", sleep: false }));
    });
    return h("section", { class: "dm-ending", "aria-label": F.ENDING.title + " · " + F.ENDING.line },
      h("div", { class: "dm-ending__cast", "aria-hidden": "true" }, cast),
      h("h1", {}, F.ENDING.title), h("p", {}, F.ENDING.line),
      btn("홈으로", function () { go("mates"); }, { cls: "ltm-btn ltm-btn--lg", glyph: "house" }));
  }

  function resume() {
    if (state.proposals.length) go("review");
    else if (state.itineraryVersion) go("course");
    else if (state.list) go("places");
    else if (ui.question) go("setup");
    else go("plan");
  }

  // 3질문 ---------------------------------------------------------------------
  function answeredLog() {
    var rows = PREP_KEYS.map(condition).filter(function (c) {
      return c && (!ui.question || c.key !== ui.question.condition_key);
    });
    if (!rows.length) return null;
    return h("ol", { class: "gm-ask-log", "aria-label": "앞서 답한 내용" }, rows.map(function (c) {
      return h("li", {}, icon("circle-check"), h("span", {}, PREP_ASK[c.key] || L.conditionLabel(c.key)),
        h("b", { class: "ltm-badge ltm-badge--ok" }, F.conditionText(c)));
    }));
  }

  function prepDone() {
    return PREP_KEYS.every(function (key) { return !!condition(key); });
  }

  function viewSetup() {
    var mode = F.setupState({
      question: ui.question, questionAt: ui.questionAt, now: Date.now(), expired: ui.expired,
      turnPending: !!(talk && talk.state.currentTurnId), prepDone: prepDone(), replyAt: ui.replyAt,
    });
    var view = mode === "ask" ? F.questionView(ui.question) : null;
    var body;
    if (mode === "expired") {
      body = h("div", { class: "gm-ask" }, h("span", { class: "ltm-eyebrow" }, "여행 준비"),
        h("h1", { class: "ltm-sheet__title" }, "질문이 지나갔어요."),
        h("p", { class: "gm-ask-note" }, "질문을 다시 받으면 누구와 가는지부터 차례로 물어요. 조건을 한 화면에서 골라도 돼요."),
        h("div", { class: "tm-row" }, primary("질문 다시 받기", askAgain, { glyph: "rotate-ccw" }),
          btn("조건 한 화면에서 고르기", function () { go("plan"); }, { cls: "gm-secondary ltm-btn ltm-btn--outline ltm-btn--lg" })));
    } else if (!view) {
      body = h("div", { class: "gm-ask" }, h("span", { class: "ltm-eyebrow" }, "여행 준비"),
        h("h1", { class: "ltm-sheet__title" }, mode === "checking" ? "답을 확인하고 있어요." : "추천을 준비하고 있어요."),
        h("p", { class: "gm-ask-note" }, "잠시 뒤 후보가 보여요. 오래 걸리면 아래 버튼을 눌러 주세요."),
        h("div", { class: "tm-row" }, btn("추천 받기", function () { act(recommend); }, { cls: "gm-secondary ltm-btn ltm-btn--outline ltm-btn--lg" }),
          btn("조건 한 화면에서 고르기", function () { go("plan"); }, { cls: "gm-secondary ltm-btn ltm-btn--ghost ltm-btn--lg" })));
    } else {
      var n = PREP_KEYS.indexOf(view.key);
      body = h("div", { class: "gm-ask" }, h("span", { class: "ltm-eyebrow" }, n >= 0 ? "질문 " + (n + 1) + "/3" : "여행 준비"),
        h("h1", { class: "ltm-sheet__title" }, view.ask || lastMateText() || "답을 골라 주세요."),
        h("div", { class: "gm-ask-listen" },
          h("button", { type: "button", class: "gm-ask-mic ltm-btn ltm-btn--outline ltm-btn--lg cursor-interaction",
            "aria-pressed": String(ui.listening), disabled: !canSendWords(), onclick: toggleMic },
          icon("mic"), h("span", {}, ui.listening ? "듣고 있어요" : "메이트 부르기")),
          h("p", { class: "gm-ask-note" }, canSendWords() ? view.hint : "버튼으로 골라 주세요.")),
        h("div", { class: "gm-ask-options", role: "group", "aria-label": "답변 보기" }, view.options.map(function (o) {
          return h("button", { type: "button", class: "ltm-chip cursor-interaction", disabled: ui.busy, "aria-pressed": "false",
            onclick: function () { answer(view, o); } }, icon(o.glyph), h("span", {}, o.label, o.detail ? h("small", {}, o.detail) : null));
        })));
    }
    return h("section", { class: "ltm-main ltm-main--focus" },
      h("div", { class: "ltm-sheet gm-setup" }, steps(0), answeredLog(), body,
        h("div", { class: "ltm-sheet__foot" }, h("p", { class: "gm-foot-note" }, "출발 위치 · " + START_NAME))));
  }

  /** 서버 라벨로 그리는 질문의 제목: 메이트가 방금 한 말(질문 문장). */
  function lastMateEntry() { return log.filter(function (m) { return m.who === "mate"; }).slice(-1)[0] || null; }

  function lastMateText() {
    var last = lastMateEntry();
    return last ? last.text : "";
  }

  /** 지금 화면이 보이는 코스: 앞에 띄운 변경안의 안이 있으면 그것, 없으면 확정 코스. */
  function currentPlan() {
    var p = L.frontProposal(state);
    return (p && p.proposed) || state.itinerary || null;
  }

  /** 보기 버튼: 터치 턴(choice + observed.question_id). PATCH로 보내면 다음 질문·추천이 이어지지 않는다(1.5.3). */
  function answer(view, option) {
    ui.question = null;
    if (ui.view === "plan") ui.planHold = true; // 조건 화면에서 버튼으로 답한 경우: 마지막 답 뒤 바로 넘어가지 않고 요약을 한 번 보여 준다(말로 답하면 예전처럼 바로 간다)
    talk.sendChoice(option.value, option.label, view.questionId);
    render();
  }

  // 조건 한 화면(조건 수정) ---------------------------------------------------
  function viewPlan() {
    // 말·버튼으로 서버 질문에 답하면 장부(ledger)가 바뀐다: 화면에서 직접 고친 것이 없으면 장부 값으로 칸을 다시 채운다.
    var ver = state.ledger ? state.ledger.version : null;
    if (!ui.plan || ui.planVer !== ver) {
      var fresh = F.planFromLedger(state.ledger ? state.ledger.conditions : []);
      // 손으로 고친 칸이 있어도, 말로 새로 정한 칸(장부에서 바뀐 칸)은 그 값으로 켠다
      ui.plan = ui.plan && ui.planDirty && ui.planBase ? F.mergePlan(ui.plan, ui.planBase, fresh) : fresh;
      ui.planBase = fresh; ui.planVer = ver;
    }
    var p = ui.plan;
    // 지금 서버가 묻는 질문 칸을 강조하고, 그 칸의 보기를 누르면 서버 질문의 답으로 보낸다(말로 답한 것과 같은 길).
    var asking = F.askingKey(ui.question, ui.questionAt, Date.now());
    var qv = asking ? F.questionView(ui.question) : null;
    function pick(key, rowId, local) {
      return function () {
        var o = qv && asking === key ? F.planChoice(qv, rowId) : null;
        // 분위기는 여러 개 고를 수 있다: 서버 질문은 보기 하나만 받으니 첫 선택만 질문의 답으로 보내고, 이미 하나 골랐으면 화면에서 더한다(저장은 [맞춤 코스 만들기]의 PATCH)
        if (o && key === "mood" && p.moods.length) o = null;
        if (o) { if (key === "mood") p.moods = [rowId]; answer(qv, o); } else { ui.planDirty = true; local(); }
      };
    }
    function skipButton(key) {
      var s = qv && asking === key ? qv.options.filter(function (o) { return o.value === "skip"; })[0] : null;
      return s ? btn("건너뛰기", function () { answer(qv, s); }, { cls: "gm-secondary ltm-btn ltm-btn--ghost ltm-btn--sm" }) : null;
    }
    function mark(key) { return asking === key ? "" : null; }
    function chip(row, pressed, onclick) {
      return h("button", { type: "button", class: "ltm-chip gm-who cursor-interaction", "aria-pressed": String(pressed), onclick: onclick },
        icon(row[2]), row[1]);
    }
    var people = F.PARTY.map(function (r) {
      return chip(r, p.party === r[0], pick("companions", r[0], function () { p.party = p.party === r[0] ? "" : r[0]; render(); }));
    });
    var feels = F.MOODS.map(function (r) {
      var on = p.moods.indexOf(r[0]) >= 0;
      return h("button", { type: "button", class: "gm-mood cursor-interaction", "aria-pressed": String(on), onclick: pick("mood", r[0], function () {
        p.moods = on ? p.moods.filter(function (x) { return x !== r[0]; }) : r[0] === "any" ? ["any"]
          : p.moods.filter(function (x) { return x !== "any"; }).concat(r[0]);
        render();
      }) }, h("span", { class: "tm-mood-art", "aria-hidden": "true" }, icon(r[2], 40)),
      h("img", { class: "tm-mood-photo", src: F.moodPhoto(r[0]), alt: "", loading: "lazy", onerror: function () { this.remove(); } }),
      h("span", { class: "gm-mood__tick", "aria-hidden": "true" }, icon("check")),
      h("span", { class: "gm-mood__text" }, h("b", {}, r[1]), h("small", {}, r[3])));
    });
    var backs = h("div", { class: "gm-choices" }, F.RETURNS.map(function (r) {
      return h("button", { type: "button", class: "cursor-interaction", "aria-pressed": String(p.back === r[0]),
        onclick: pick("return_by", r[0], function () { p.back = p.back === r[0] ? "" : r[0]; render(); }) }, r[1]);
    }));
    var ready = !!(p.party || p.moods.length || p.back);
    return h("section", { class: "ltm-main gm-plan" },
      h("div", { class: "ltm-sheet gm-plan__main" }, h("span", { class: "ltm-eyebrow" }, icon("compass"), "여행 모드"),
        h("h1", { class: "ltm-sheet__title" }, "어떤 여행을 떠날까요?"),
        h("h2", { class: "gm-plan__q", "data-asking": mark("companions") }, h("i", {}, "1"), "누구와 떠나세요?", skipButton("companions")),
        h("div", { class: "gm-whos", role: "group", "aria-label": "동행", "data-asking": mark("companions") }, people),
        h("h2", { class: "gm-plan__q", "data-asking": mark("mood") }, h("i", {}, "2"), "어떤 분위기를 원하세요? ", h("small", {}, "여러 개 고를 수 있어요"), skipButton("mood")),
        h("div", { class: "gm-moods", role: "group", "aria-label": "분위기", "data-asking": mark("mood") }, feels)),
      h("aside", { class: "ltm-sheet gm-plan__side", "aria-label": "여행 조건" },
        h("h2", { class: "ltm-sheet__title" }, "여행 조건"),
        h("h3", { "data-asking": mark("return_by") }, "언제까지 돌아올까요?", skipButton("return_by")), h("div", { "data-asking": mark("return_by") }, backs),
        h("div", { class: "gm-plan__sum" }, h("small", {}, "고른 여행"),
          h("b", {}, F.planSummary(p))),
        // 명세 S6: [맞춤 코스 만들기] = 저장하고 맞춤 추천 탭(S5), [장소 직접 고르기] = 저장하고 전체 탭. 고른 것이 없으면 둘 다 막는다.
        // "찜한 장소 먼저 추천"은 서버가 늘 하는 일이라 켬으로 보이기만 한다(끄는 서버 값이 없다).
        h("div", { class: "gm-switch gm-switch--locked", role: "switch", "aria-checked": "true", "aria-disabled": "true", title: F.ALWAYS_ON_NOTE },
          h("span", {}, h("b", {}, icon("lock"), "찜한 장소 먼저 추천"), h("small", {}, "찜한 곳을 늘 먼저 보여 드려요. " + F.ALWAYS_ON_NOTE)), h("i")),
        h("button", { type: "button", class: "gm-switch cursor-interaction", role: "switch", "aria-checked": String(tvHistoryOn()),
          onclick: function () { try { localStorage.setItem("tm_tv_history", tvHistoryOn() ? "off" : "on"); } catch (e) { /* 무시 */ } render(); } },
        h("span", {}, h("b", {}, "TV 시청 기록 보이기"), h("small", {}, "화면에서만 켜고 꺼요. 동행이 있으면 출처는 숨겨요.")), h("i")),
        // 코스 버튼은 하나만 보인다: 버튼으로 채운 조건의 후보가 이미 왔으면 [추천 코스 보기], 아니면 [맞춤 코스 만들기]
        F.planCourseButton(ui.planReady, !!state.list) === "view"
          ? primary("추천 코스 보기", function () { go("places"); }, { glyph: "route", cls: "gm-primary ltm-btn ltm-btn--primary ltm-btn--lg ltm-btn--block" })
          : primary("맞춤 코스 만들기", function () { savePlan("pick"); }, { glyph: "sparkles", disabled: !active() || !ready, cls: "gm-primary ltm-btn ltm-btn--primary ltm-btn--lg ltm-btn--block" }),
        btn("장소 직접 고르기", function () { savePlan("all"); }, { cls: "gm-secondary ltm-btn ltm-btn--outline ltm-btn--block", glyph: "map-pin", disabled: !active() || !ready }),
        btn("질문으로 다시 답하기", askAgain, { cls: "gm-secondary ltm-btn ltm-btn--ghost ltm-btn--block", disabled: !active() })));
  }

  // 지도 -----------------------------------------------------------------------
  // 지도 자료(map-data.json, 약 1MB)는 처음 한 번 읽는다. 읽기 전·실패해도 바탕색 위에 점과 선은 그린다.
  var mapData = null;
  Ride.init(M, openPlan, (kind, params) =>
      mutate("POST", "/v1/demo/inject", {trip_id:state.trip.id,kind, params, simulated:true}).then(refreshRideClock),
      text=>{ if(F.rideSpeakOk(ui.view, !!ui.question, !!ui.listening, text)){
        talk.stopSpeech();talk.announce({text,rideEvent:true,screen_text:true,speech_url:F.screenVoiceUrl(text,window.MateScreenVoice)},"ride-"+uuid());
      } renderChrome(); });
  function refreshRideClock(result) { refreshClockForRide(); return result; }
  function refreshClockForRide() { http("GET", "/v1/demo/clock?session_id="+encodeURIComponent(sessionId)).then(c=>{
    ui.clock = Object.assign({}, c, {readAt:Date.now()}); tickClock(); }); }
  var mapToDraw = null; // 이번 render()가 만든 지도 칸과 그릴 것
  function mapCard(opts, overlays) {
    var mdl = M.model(opts); mdl.options=opts.options;
    if (opts.options && !mdl.route && opts.options[Ride.selectedIndex()]) mdl.route = opts.options[Ride.selectedIndex()]; // 기본 지도도 고른 코스를 선으로 그린다
    mdl.pad = opts.pad || null;
    var canvas = h("canvas", { class: "gm-map", role: "img", "aria-label": opts.view === "places"
      ? "출발지와 후보 장소 지도" : "출발지와 방문 순서를 이은 지도" });
    mapToDraw = { canvas: canvas, model: mdl };
    var legend = null;
    if (opts.legend) {
      legend = opts.view === "places"
        ? h("div", { class: "ltm-route-legend ltm-glass" }, h("span", {}, h("i", { class: "tm-key tm-key--start" }), "출발"),
          h("span", {}, h("i", { class: "tm-key tm-key--hint" }), "영상 찜"),
          h("span", {}, h("i", { class: "tm-key tm-key--cand" }), "추천 장소"), h("span", {}, h("i", { class: "tm-key tm-key--picked" }), "담은 곳"))
        : h("div", { class: "ltm-route-legend ltm-glass" }, h("span", {}, h("i", { class: "tm-key tm-key--start" }), "출발·귀가"),
          h("span", {}, h("i", { class: "tm-key " + (opts.view === "review" ? "tm-key--draft" : "tm-key--picked") }),
            opts.view === "review" ? "승인 대기 코스(순서)" : "확정 코스(순서)"));
    }
    return h("section", { class: "ltm-card ltm-card--map gm-map-view", "aria-label": "지도" }, canvas,
      mdl.missing ? h("p", { class: "tm-map-note ltm-glass", role: "status" }, "지도에 위치가 없는 곳 " + mdl.missing + "곳") : null,
      overlays || null, legend, h("span", { class: "gm-attribution" }, M.ATTRIBUTION));
  }
  // 주행 화면 차 이동(시연 속도): 구간이 바뀌면 처음부터, 도착하면 멈춘다. 동작 줄이기면 정지(F.driveRatio).
  var driveTimer = null;
  function driveStep() {
    var l = leg();
    var route = mapToDraw && mapToDraw.model.route;
    if (ui.view !== "course" || !F.driveActive(state.itinerary, l) || !route || !mapToDraw.canvas.isConnected) { stopDrive(); return false; }
    var key = F.driveKey(state.trip && state.trip.id, l);
    if (ui.driveKey !== key) { ui.driveKey = key; ui.driveAt = Date.now(); }
    var ratio = Ride.progress(key, reducedMotion);
    mapToDraw.model.car = { leg: l.index, t: ratio };
    drawMap();
    setGear(Ride.running());
    var small = document.querySelector(".gm-turn-road");
    if (small) small.textContent = F.driveLabel(l.home ? "귀가" : "다음 목적지", M.legKm(route, l.index), ratio);
    var bar = document.querySelector(".gm-progress");
    if (bar) { bar.setAttribute("aria-valuenow", String(Math.round(ratio * 100))); bar.firstElementChild.style.width = ratio * 100 + "%"; }
    return ratio < 1 && Ride.running();
  }
  function stopDrive() { if (driveTimer) { clearInterval(driveTimer); driveTimer = null; } }
  function setGear(driving) {
    if ($("gear").querySelector("span").textContent === (driving ? "주행" : "정차")) return;
    $("gear").querySelectorAll("b").forEach(function (b) { b.setAttribute("aria-current", String(b.textContent === (driving ? "D" : "P"))); });
    $("gear").querySelector("span").textContent = driving ? "주행" : "정차";
  }
  function syncDrive() {
    stopDrive();
    var more = driveStep();
    if (!more) { if (!mapToDraw || !mapToDraw.model.car) drawMap(); return; }
    driveTimer = setInterval(function () { if (!driveStep()) stopDrive(); }, 100);
  }

  function drawMap() {
    if (!mapToDraw || !mapToDraw.canvas.isConnected) return;
    Ride.draw(mapToDraw, () => M.draw(mapToDraw.canvas, mapData, mapToDraw.model, root));
  }
  function loadMap() {
    fetch("map-data.json").then(function (r) { return r.ok ? r.json() : null; }).then(function (data) {
      mapData = data;
      drawMap();
    }, function () { /* 지도 자료가 없으면 바탕색 위에 점과 선만 */ });
  }

  // 후보 ---------------------------------------------------------------------
  function tvSourceVisible() {
    var companions = condition("companions");
    return F.showTvSource(tvHistoryOn(), companions && companions.value);
  }
  function tvHistoryOn() {
    try { return localStorage.getItem("tm_tv_history") !== "off"; } catch (e) { return true; }
  }

  function placeTags(c) {
    var place = c.place || {};
    var tags = [h("span", { class: "gm-tag" }, place.category || L.ORIGIN_LABEL[c.origin] || "추천")];
    var source = F.sourceLabel(c) || (F.isSaved(c) ? "TV 시청 기록" : null); // 출처(내가 찜함·TV 시청 기록)와 상태(후보에 담음)는 따로 보인다
    if (source === "TV 시청 기록" && !tvSourceVisible()) source = null; // B16: 화면 설정이 꺼져 있거나 동행이 있으면 TV 시청 출처는 숨긴다
    if (source) tags.unshift(h("span", { class: "gm-tag gm-tag--saved" }, icon("circle-play"), source));
    if (state.selected.indexOf(c.id) >= 0) tags.push(h("span", { class: "gm-tag gm-tag--picked" }, icon("check"), F.PICKED_LABEL));
    return tags;
  }

  function placeCard(c, limit) {
    var place = c.place || {};
    var picked = state.selected.indexOf(c.id) >= 0;
    var current = L.listIsCurrent(state);
    // 운전 시간 줄은 숨긴다(시연 지시): 이유 문장에서도 이동·돌아가는 분을 빼고 말한다.
    var bare = Object.assign({}, c, { travel_min: null, detour_min: null });
    var why = current ? X.reason(bare, state.ledger.conditions) : { good: "", bad: "" };
    return h("li", { class: "gm-place", "data-card": c.id, "data-picked": picked ? "" : null },
      h("div", { class: "gm-place__row" },
        h("div", { class: "gm-place__main" },
          photo(c.place_id, place.name), h("b", { class: "tm-rank", "aria-label": c.rank + "번" }, c.rank),
          h("span", { class: "gm-place__text" },
            h("span", { class: "gm-tags" }, placeTags(c)),
            h("b", { class: "ltm-place__name" }, place.name ? L.stripPlaceTag(place.name) : L.UNKNOWN_NAME),
            SHOW_DRIVE && F.placeMeta(c) ? h("span", { class: "ltm-place__meta gm-place__drive" }, F.placeMeta(c)) : null,
            why.good ? h("span", { class: "ltm-place__meta" }, why.good) : null,
            why.bad ? h("span", { class: "ltm-place__desc tm-bad" }, why.bad) : null,
            F.noticeOf(c) ? h("span", { class: "ltm-place__desc tm-bad gm-notice" }, icon("triangle-alert"), F.noticeOf(c)) : null)),
        h("button", { type: "button", class: "gm-place__add ltm-btn cursor-interaction", "aria-pressed": String(picked),
          disabled: ui.busy || !current || (!picked && state.selected.length >= limit),
          "aria-label": L.stripPlaceTag(place.name || "") + (picked ? " 담기 취소" : " 코스에 담기"),
          onclick: function () {
            var next = F.togglePick(state.selected, c.id, limit);
            state.selected = next.selected;
            banner(next.refused ? "코스에는 " + limit + "곳까지 담을 수 있어요." : "");
            render();
          } }, icon(picked ? "check" : "plus"), picked ? "담음" : "담기")));
  }

  /** 장소 검색 칸: 글자를 넣으면 받아 둔 후보 가운데 이름·분류·주제·위치가 맞는 카드만 보인다(서버 호출 없음).
   *  한글을 조합하는 중에 칸이 다시 그려지면 글자가 끊기므로, 입력 때는 카드 목록만 바꾸고 칸은 그대로 둔다. */
  var searchTimer = null;
  var searchSeq = 0;

  /** 입력을 멈춘 지 약 300ms 뒤 서버 검색을 부른다(읽기만, 입력이 있을 때만). 연결이 없거나 실패하면 받아 둔 후보 걸러내기로 대신한다. */
  function scheduleSearch(done) {
    clearTimeout(searchTimer);
    var q = F.searchQuery(ui.query);
    if (!q) { ui.search = null; searchSeq++; return; }
    searchTimer = setTimeout(function () {
      var seq = ++searchSeq;
      if (ui.conn !== "open") { ui.search = { q: q, status: "failed", hits: [] }; banner("서버에 연결되지 않아 받아 둔 후보에서 찾았어요."); done(); return; }
      http("GET", "/v1/places/search?q=" + encodeURIComponent(q) + "&limit=20").then(function (result) {
        if (seq !== searchSeq) return;
        ui.search = { q: q, status: "ok", hits: (result && result.hits) || [] };
        done();
      }, function () {
        if (seq !== searchSeq) return;
        ui.search = { q: q, status: "failed", hits: [] };
        banner("서버 검색이 안 돼서 받아 둔 후보에서 찾았어요.");
        done();
      });
    }, F.SEARCH_DELAY_MS);
  }

  /** 검색 결과 카드의 [담기]: 그 장소의 지역을 목적지로 정하고(지역이 있고 방금 정한 곳과 다를 때) 고른 곳을 넣어 추천을 다시 받아 코스 후보로 담는다. */
  function addFromSearch(m) {
    if (needsServer()) return;
    act(function () {
      var steps = F.searchSteps({ hasTrip: active(), region: m.region, lastRegion: ui.searchRegion });
      var keepNote = ui.searchRegion && m.region && m.region !== ui.searchRegion ? F.regionKeepNote(ui.searchRegion, F.regionPicked(state.list, state.selected, ui.searchRegion)) : null;
      var chain = Promise.resolve();
      if (steps.indexOf("trip") >= 0) chain = chain.then(function () { return ensureTrip(m.region); });
      if (steps.indexOf("destination") >= 0) {
        chain = chain.then(function () {
          return mutate("POST", tripPath("/destination"), { base_version: state.ledger.version, query: m.region }).then(function (result) {
            L.applyLedger(state, result.ledger);
            if (result.status === "set") ui.searchRegion = m.region;
            else banner("\"" + m.region + "\"을 목적지 하나로 정하지 못해, 고른 곳만 담았어요.");
          });
        });
      }
      return chain.then(function () {
        var ids = ui.searchAdded.indexOf(m.placeId) >= 0 ? ui.searchAdded : ui.searchAdded.concat(m.placeId);
        var sent;
        return mutate("POST", tripPath("/recommend"), { base_version: state.ledger.version, include_place_ids: ids }, function (id) {
          L.noteRequest(state, (sent = id));
        }).then(function (list) {
          L.applyCandidates(state, list, sent);
          ui.searchAdded = ids;
          var picked = F.selectAfterSearch(state.selected, state.list, ids, F.pickLimit(state.ledger.conditions));
          state.selected = picked.selected;
          banner(picked.missing.length ? "고른 곳 중 일부를 코스 후보에 넣지 못했어요." : L.stripPlaceTag(m.name) + "을(를) 담았어요. [코스 확인하기]를 눌러 주세요." + (keepNote ? " " + keepNote : ""));
          go("places");
        });
      });
    });
  }

  function searchField(onChange) {
    var input = h("input", { type: "search", class: "gm-searchinput", placeholder: "장소 검색 (이름·분류·지역)", "aria-label": "장소 검색",
      value: ui.query || "", autocomplete: "off",
      oninput: function () { ui.query = input.value; onChange(); scheduleSearch(onChange); } });
    return h("label", { class: "gm-searchfield" }, icon("search"), input);
  }

  /** 서버 검색 결과 카드(사진·이름·분류·지역·영상 찜). 담기를 막는 이유는 한 줄로 보인다. */
  function searchHitCard(m, current) {
    var photoEl = m.photo
      ? h("img", { src: "assets/places/" + encodeURIComponent(m.photo), alt: m.name, onerror: function () { this.replaceWith(photo(m.placeId, m.name)); } })
      : photo(m.placeId, m.name);
    var tags = [h("span", { class: "gm-tag" }, m.category || "장소")];
    var kept = F.regionPicked(state.list, state.selected, m.region);
    if (m.region) tags.push(h("span", { class: "gm-tag" }, icon("map-pin"), m.region + (kept ? " · 담은 " + kept + "곳" : "")));
    if (m.saved) tags.unshift(h("span", { class: "gm-tag gm-tag--saved" }, icon("circle-play"), F.sourceLabel({ saved: true })));
    if (m.picked) tags.push(h("span", { class: "gm-tag gm-tag--picked" }, icon("check"), F.PICKED_LABEL));
    return h("li", { class: "gm-place", "data-search": m.placeId, "data-picked": m.picked ? "" : null },
      h("div", { class: "gm-place__row" },
        h("div", { class: "gm-place__main" }, photoEl,
          h("span", { class: "gm-place__text" }, h("span", { class: "gm-tags" }, tags), h("b", { class: "ltm-place__name" }, m.name ? L.stripPlaceTag(m.name) : L.UNKNOWN_NAME),
            m.blocked ? h("span", { class: "ltm-place__desc tm-bad" }, m.blocked) : null)),
        h("button", { type: "button", class: "gm-place__add ltm-btn cursor-interaction", "aria-pressed": String(m.picked),
          disabled: ui.busy || !!m.blocked && !m.picked, "aria-label": L.stripPlaceTag(m.name) + (m.picked ? " 담기 취소" : " 코스에 담기"),
          onclick: function () {
            if (m.picked) { state.selected = state.selected.filter(function (id) { return id !== m.candidateId; }); banner(""); render(); return; }
            addFromSearch(m);
          } }, icon(m.picked ? "check" : "plus"), m.picked ? "담음" : "담기")));
  }

  function viewPlaces() {
      if(state.list && L.listIsCurrent(state) && ui.tab==="pick" && !ui.manualList && !L.frontProposal(state)){
        return Ride.compare(state.list,F.coursePick(state.list),makeCourse,photo,mapCard,mapControls,groups=>http("POST",tripPath("/preview"),groups),
          ()=>{ui.manualList=true;ui.tab="all";render();},()=>go("plan"),askConfirm,speakScreen,banner);
      }
    var list = state.list;
    var limit = F.pickLimit(state.ledger ? state.ledger.conditions : []);
    var pages = F.themePages(list);
    var page = F.turnPage(ui.page, pages.length, 0);
    var shown = []; // fillBody가 채운다(검색어가 있으면 전체 후보에서 검색, 없으면 탭 규칙)
    function currentShown() {
      var q = (ui.query || "").trim();
      return q ? F.searchCandidates(list, q) : F.tabCandidates(list, ui.tab, page);
    }
    var current = L.listIsCurrent(state);
    var head;
    if (ui.tab === "pick") {
      var title = pages.length && pages[page].title ? pages[page].title : "오늘 조건에 맞춘 추천이에요";
      head = h("div", { class: "gm-places-head" },
        h("div", {}, h("span", { class: "ltm-eyebrow" }, icon("leaf"), "맞춤 추천 " + (pages.length ? page + 1 : 0) + "/" + pages.length),
          h("h1", { class: "ltm-sheet__title" }, title)),
        h("div", { class: "gm-pager" },
          btn("", function () { ui.page = F.turnPage(page, pages.length, -1); render(); }, { cls: "gm-secondary ltm-btn ltm-btn--icon", glyph: "chevron-left", aria: "이전 추천", disabled: pages.length < 2 }),
          btn("", function () { ui.page = F.turnPage(page, pages.length, 1); render(); }, { cls: "gm-secondary ltm-btn ltm-btn--icon", glyph: "chevron-right", aria: "다음 추천", disabled: pages.length < 2 })));
    } else {
      head = h("div", { class: "gm-places-head" }, h("div", {},
        h("span", { class: "ltm-eyebrow" }, icon(ui.tab === "saved" ? "circle-play" : "map-pin"), ui.tab === "saved" ? "영상 찜" : "장소 탐색"),
        h("h1", { class: "ltm-sheet__title" }, ui.tab === "saved" ? "영상에서 본 그곳, 가볼까요?" : "어디에 들러볼까요?")));
    }
    var tabs = h("div", { class: "gm-tabs", role: "group", "aria-label": "장소 필터" }, [["all", "전체"], ["saved", "영상 찜"], ["pick", "맞춤 추천"]].map(function (t) {
      return h("button", { type: "button", class: "cursor-interaction", "aria-pressed": String(ui.tab === t[0]),
        onclick: function () { ui.tab = t[0]; ui.query = ""; ui.search = null; render(); } }, t[0] === "saved" ? icon("circle-play") : null, t[1]);
    }));
    var outdated = list && !current ? h("p", { class: "ltm-alert ltm-alert--warn", role: "status" },
      "조건이 바뀌어 이 목록은 옛 것이에요. 추천을 다시 받아 주세요.") : null;
    var picks = F.coursePick(list);
    var sum = F.pickSummary(state.selected.length, limit); // 상한은 서버 MAX_STOPS(목적지가 있으면 하나 적다)
    // 승인 대기 중인 초안이 있으면 새 코스를 만들지 않는다: 초안을 보러 가고, 바꾸려면 거기서 [다시 고르기](거절)를 거친다.
    var draft = L.frontProposal(state);
    var foot = draft
      ? h("div", { class: "ltm-sheet__foot" },
        h("div", { class: "gm-pick-summary", role: "status" }, h("strong", {}, "승인 대기 중인 코스가 있어요"),
          h("span", {}, "코스를 바꾸려면 그 화면에서 [다시 고르기]를 눌러 주세요.")),
        primary("승인 대기 중인 코스 보기", function () { state.frontId = draft.id; go("review"); }))
      : h("div", { class: "ltm-sheet__foot" },
        h("div", { class: "gm-pick-summary", role: "status" }, h("strong", {}, sum.count), h("span", {}, sum.hint)),
        current ? null : btn("추천 다시 받기", function () { act(recommend); }, { cls: "gm-secondary ltm-btn ltm-btn--lg" }),
        btn("코스 비교", function () { ui.tab="pick"; ui.manualList=false; render(); }, { cls: "gm-secondary ltm-btn ltm-btn--lg", glyph: "sparkles", disabled: !current || !list }),
        primary("코스 확인하기", function () { makeCourse(state.selected); }, { disabled: !current || !state.selected.length }));
    var body = h("div", { class: "ltm-sheet__body gm-scroll" });
    function fillBody() {
      var q = (ui.query || "").trim();
      var mode = F.searchMode(ui.query, ui.search);
      shown = currentShown(); // 지도 핀용. 서버 결과 카드는 hits로 따로 그린다
      body.textContent = "";
      var content;
      if (mode === "loading") content = h("p", { class: "gm-empty", role: "status" }, "찾는 중이에요…");
      else if (mode === "hits") {
        var cards = ui.search.hits.map(function (hit) { return F.searchCard(hit, state.list, state.selected, limit, ui.searchAdded); });
        content = cards.length ? h("ul", { class: "gm-cards" }, cards.map(function (m) { return searchHitCard(m, current); }))
          : h("p", { class: "gm-empty" }, "\"" + q + "\"와 맞는 장소가 없어요. 다른 말로 찾아보세요.");
      } else {
        content = !list ? h("p", { class: "gm-empty" }, "아직 후보가 없어요.")
          : shown.length ? h("ul", { class: "gm-cards" }, shown.map(function (c) { return placeCard(c, limit); }))
            : h("p", { class: "gm-empty" }, q ? "\"" + q + "\"와 맞는 장소가 없어요. 다른 말로 찾아보세요." : list.candidates.length ? "여기에 맞는 장소가 아직 없어요." : "조건에 맞는 곳이 없어요. 조건을 바꿔 보세요.");
      }
      body.appendChild(content);
    }
    fillBody();
    return h("section", { class: "ltm-main gm-main--split" },
      h("div", { class: "ltm-sheet gm-places" }, steps(1, prepDone()), head,
        h("div", { class: "gm-places-tools" }, tabs, searchField(function () { fillBody(); })), outdated,
        body,
        foot),
      mapCard({ view: "places", candidates: shown, all: list ? list.candidates : [], picked: state.selected, legend: true, pad: [70, 130, 110, 120] },
        [contextBadges(), mapControls()]));
  }

  // 코스(승인 대기) -------------------------------------------------------------
  function minutesBetween(a, b) {
    var d = (new Date(b) - new Date(a)) / 60000;
    return isFinite(d) && d >= 0 ? Math.round(d) : null;
  }

  function stopName(stop) {
    return L.stripPlaceTag((stop.place && stop.place.name) || state.names[stop.place_id] || L.UNKNOWN_NAME);
  }

  /** 방문지 줄. 칸은 F.stopCells(빼기를 못 하면 번호·사진·글 세 칸, .gm-stop--plain). onRemove가 없으면 빼기 칸이 없다. */
  function stopRows(itinerary, onRemove) {
    var cells = F.stopCells(!!onRemove);
    return h("ol", { class: "gm-stops" }, itinerary.stops.map(function (stop, i) {
      var name = stopName(stop);
      var stay = minutesBetween(stop.arrive, stop.depart);
      var parts = {
        node: function () { return h("span", { class: "ltm-timeline__node ltm-timeline__node--stop" }, i + 1); },
        photo: function () { return photo(stop.place_id, name); },
        text: function () {
          return h("div", { class: "gm-stop__text" }, h("b", {}, name),
            h("small", {}, h("time", {}, L.clockText(stop.arrive)), " 도착" + (stay !== null ? " · " + stay + "분 머물기" : "")));
        },
        remove: function () {
          return h("button", { type: "button", class: "gm-stop__btn cursor-interaction", "aria-label": name + " 빼기",
            disabled: ui.busy || stop.visited || itinerary.stops.filter(function (s) { return !s.visited; }).length < 2, onclick: function () { onRemove(stop); } }, icon("x"));
        },
      };
      return h("li", { class: "gm-stop" + (onRemove ? "" : " gm-stop--plain") }, cells.map(function (cell) { return parts[cell](); }));
    }));
  }

  /** 귀가 조건 판정 한 줄(서버 checks). 귀가 조건이 없으면 귀가 예정만. */
  function returnLine(itinerary) {
    var check = (itinerary.checks || []).filter(function (c) { return c.key === "return_by"; })[0];
    var cond = condition("return_by");
    var eta = "귀가 예정 " + L.clockText(itinerary.return_eta);
    if (!check || !cond || cond.stated_unlimited) return h("p", { class: "gm-return", role: "status" }, icon("circle-check"), h("span", {}, eta));
    var late = check.state === "violated";
    return h("p", { class: "gm-return" + (late ? " gm-return--late" : ""), role: "status" }, icon(late ? "triangle-alert" : "circle-check"),
      h("span", {}, eta + " · " + F.conditionText(cond) + (late ? " 돌아오기 어려워요." : " 돌아올 수 있어요.")));
  }

  function violations(checks) {
    var bad = (checks || []).filter(function (c) { return c.state === "violated" && c.key !== "return_by"; });
    if (!bad.length) return null;
    return h("p", { class: "ltm-alert ltm-alert--warn", role: "status" }, icon("triangle-alert"),
      bad.map(function (c) { return L.conditionLabel(c.key) + " 위반"; }).join(", "));
  }

  /** 코스 초안 고치기(POST /v1/proposals/{id}/revise, 1.5): 새 초안이 열리고 옛 초안은 닫힌다. */
  function revise(p, op, placeId) {
    var body = { base_version: p.base_version, op: op };
    if (op !== "fastest") body.place_id = placeId || null; // fastest는 인자가 없다(넣으면 422, 계약 1.6)
    var before = op === "fastest" ? F.stopNames(p.proposed, state.names).map(function (n) { return n && L.stripPlaceTag(n); }) : null;
    act(function () {
      return mutate("POST", "/v1/proposals/" + encodeURIComponent(p.id) + "/revise", body).then(function (result) {
        L.closeProposal(state, p.id);
        L.applyProposal(state, result.proposal);
        state.frontId = result.proposal.id;
        ui.fastFrom = before ? { to: result.proposal.id, names: before } : null; // S7 비교 표: 누르기 전 순서(직접 바꾼 순서)
        if (op === "add_stop") { // 경유지를 넣었어요 + 귀가 시각을 소리로(값이 없으면 말하지 않는다)
          var opt = (p.via_options || []).filter(function (v) { return v.place_id === placeId; })[0];
          var added = L.stripPlaceTag((opt && opt.name) || state.names[placeId] || "");
          setTimeout(function () { speakScreen(F.viaAddedSay(added, result.proposal.proposed && result.proposal.proposed.return_eta)); }, 0);
        }
      }, function (error) {
        if (error.code === "PROPOSAL_NOT_OPEN") L.closeProposal(state, p.id);
        throw error;
      });
    });
  }

  function viaCard(p) {
    var options = p.via_options || [];
    if (!options.length) return null;
    var full = p.proposed.stops.length >= F.MAX_STOPS;
    return h("section", { class: "gm-via ltm-glass", "aria-label": "경유지 추천" }, h("h2", { class: "gm-via-title" }, "가는 길에 들러볼까요?"),
      h("ul", { class: "gm-via-list" }, options.slice(0, 3).map(function (v) {
        var name = L.stripPlaceTag(v.name || state.names[v.place_id] || L.UNKNOWN_NAME);
        return h("li", {}, photo(v.place_id, name),
          h("div", {}, h("b", {}, name), h("small", {}, "운전 +" + v.extra_drive_min + "분" + (v.return_eta ? " · 귀가 " + L.clockText(v.return_eta) : ""))),
          btn("추가", function () { revise(p, "add_stop", v.place_id); }, { cls: "ltm-btn ltm-btn--sm ltm-btn--outline", glyph: "plus", disabled: full, aria: name + " 경유지로 추가" }));
      })));
  }

  function routeInfo(itinerary) {
    return h("div", { class: "gm-route-info ltm-glass" },
      h("div", { class: "ltm-stat" }, h("div", {}, h("small", {}, "방문"), h("b", {}, itinerary.stops.length + "곳")),
        h("div", {}, h("small", {}, "첫 도착"), h("b", {}, itinerary.stops.length ? L.clockText(itinerary.stops[0].arrive) : "-")),
        h("div", {}, h("small", {}, "귀가 예정"), h("b", {}, L.clockText(itinerary.return_eta)))),
      returnLine(itinerary));
  }

  /** S7 비교 표(F.orderCompare): 직접 바꾼 순서와 빠른 순서의 방문 순서·귀가 예정. 값은 서버 초안 그대로, 없으면 빈칸. */
  function versusCard(cmp, it) {
    function row(r, fast) {
      return h("tr", { "data-fast": fast ? "" : null },
        h("th", { scope: "row" }, fast ? icon("route") : null, r.label),
        h("td", {}, r.names ? r.names.map(function (n) { return n || L.UNKNOWN_NAME; }).join(" → ") : F.ORDER.waiting),
        h("td", {}, r.eta ? L.clockText(r.eta) : "—"));
    }
    var note = cmp.same ? F.ORDER.same : cmp.applied ? F.deltaText(cmp.fast.delta) : null;
    return h("div", { class: "gm-route-info gm-versus ltm-glass", "aria-label": "순서 비교" },
      h("table", {}, h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "순서"), h("th", { scope: "col" }, "방문 순서"), h("th", { scope: "col" }, "귀가 예정"))),
        h("tbody", {}, row(cmp.mine, false), row(cmp.fast, true))),
      note ? h("p", { class: "gm-versus__note", role: "status" }, cmp.same ? note : F.ORDER.fast + "는 " + note + ".") : null,
      returnLine(it));
  }

  function viewReview() {
    var p = L.frontProposal(state);
    if (p && F.isRest(p)) return viewRest(p);             // S10·S11 귀가 길 카페 안
    if (!p && F.restStays(ui.rest)) return viewRest(null); // S12 남겨 둠·직행 확정(카페 안은 닫혔다)
    if (!p) return viewCourse();
    ui.shownProposalId = p.id;
    var it = p.proposed;
    var cmp = F.orderCompare(p, ui.fastFrom, state.names); // S7: 순서를 바꾼 초안이면 [빠른 순서 적용하기]와 비교 표
    var title = p.trigger === "user" ? "이 코스로 가볼까요?" : (L.TRIGGER_LABEL[p.trigger] || "변경안");
    var canAdd = (p.via_options || []).length > 0 && it.stops.length < F.MAX_STOPS;
    return h("section", { class: "ltm-main gm-main--split" },
      h("aside", { class: "ltm-sheet gm-review", "aria-label": "코스 확인" }, steps(2, prepDone()),
        h("div", { class: "gm-places-head" }, h("h1", { class: "ltm-sheet__title" }, title),
          h("span", { class: "ltm-badge ltm-badge--warn" }, icon("circle-help"), "승인 대기")),
        shell("gm-searchfield", [icon("search"), h("span", {}, "목적지나 경유지 검색")], "목적지나 경유지 검색", function () { banner(F.SEARCH_NOT_READY); }),
        h("div", { class: "ltm-sheet__body gm-scroll" },
          h("p", { class: "gm-endpoint" }, icon("house"), h("b", {}, START_NAME), h("span", {}, "출발")),
          // [x 빼기]: 서버가 새 초안을 계산해 돌려준다(remove_stop). 자리가 나면 경유 후보도 다시 온다.
          stopRows(it, F.CAN_REMOVE_STOP && F.canEditStops(p) ? function (stop) { revise(p, "remove_stop", stop.place_id); } : null),
          h("button", { type: "button", class: "gm-addstop cursor-interaction", disabled: ui.busy || !canAdd, "data-off": !canAdd ? "" : null,
            onclick: function () { revise(p, "add_stop", null); } }, icon("plus"), "경유지 추가 (최대 " + F.MAX_STOPS + "곳)"),
          !canAdd && F.addStopOffReason(ui.busy, (p.via_options || []).length > 0, it.stops.length)
            ? h("p", { class: "gm-off-note" }, F.addStopOffReason(ui.busy, (p.via_options || []).length > 0, it.stops.length)) : null,
          h("p", { class: "gm-endpoint" }, icon("house"), h("b", {}, START_NAME), h("span", {}, L.clockText(it.return_eta) + " 귀가")),
          violations(it.checks),
          h("p", { class: "gm-foot-note" }, state.itineraryVersion ? "승인하기 전에는 지금 코스가 그대로예요." : "승인하기 전에는 아무것도 확정되지 않아요.")),
        h("div", { class: "ltm-sheet__foot" },
          cmp ? btn(cmp.canFastest ? F.ORDER.apply : F.ORDER.applied, function () { revise(p, "fastest"); },
            { cls: "gm-secondary ltm-btn ltm-btn--lg", glyph: "route", disabled: !cmp.canFastest })
            : btn(state.itinerary ? "기존 코스 유지" : "다시 고르기", function () { decide(p, "reject"); }, { cls: "gm-secondary ltm-btn ltm-btn--lg", glyph: "rotate-ccw" }),
          primary("승인하고 출발", function () { approveWithCheck(p); }))),
      mapCard({ view: "review", stops: it.stops, names: state.names, pad: [60, 80, (p.via_options || []).length ? 440 : 110, 210] },
        [viaCard(p), cmp ? versusCard(cmp, it) : (window.Ride && Ride.change(p, state.itinerary, state.names)) || routeInfo(it), mapControls()]));
  }

  /** [승인하고 출발]: advisories가 있으면 출발 전 확인 모달(U6), 없으면 바로 승인. 모달은 안내일 뿐 게이트는 서버 그대로. */
  function approveWithCheck(p) {
    if (F.departCheck(p)) { ui.advisoryFor = p.id; render(); return; }
    decide(p, "approve");
  }

  /** 차량 화면 안의 확인 창(브라우저 confirm 대신). 바깥을 누르거나 [취소]면 닫기만 한다. */
  function askConfirm(a) { ui.confirmAsk = a; render(); }
  function askModal() {
    var a = ui.confirmAsk;
    if (!a) return null;
    function close() { ui.confirmAsk = null; render(); }
    if (a.choices) {
      return h("div", { class: "gm-modal", "data-key": "adjustments" },
        h("div", { class: "gm-dialog gm-adjustments", role: "dialog", "aria-modal": "true", "aria-labelledby": "adjust-title" },
          h("h2", { id: "adjust-title" }, a.title),
          a.choices.map(function (option, index) {
            return h("button", { type: "button", class: "ltm-btn gm-adjust-choice", onclick: function () {
              ui.confirmAsk = null;
              option.run();
            } }, h("span", {}, (index + 1) + ". " + option.title),
              h("strong", {}, option.eta + " 귀가" + (option.unknown ? " · 확인 필요" : "")));
          }),
          btn("다시 비교", close, { cls: "ltm-btn ltm-btn--lg" })));
    }
    return h("div", { class: "gm-modal", "data-key": "confirm:" + a.key, onclick: function (e) { if (e.target === e.currentTarget) close(); } },
      h("div", { class: "gm-dialog gm-dialog--warn", role: "alertdialog", "aria-modal": "true", "aria-labelledby": "gm-dialog-title" },
        dialogMate({ move: "M06", sleep: false }),
        h("h2", { id: "gm-dialog-title" }, a.title),
        h("div", { class: "gm-dialog__actions" },
          btn(a.no, close, { cls: "ltm-btn ltm-btn--lg" }),
          primary(a.yes, function () { ui.confirmAsk = null; render(); a.run(); }))));
  }

  /** U6 모달. 띄운 변경안이 지금 앞에 열린 변경안일 때만 그린다(닫혔거나 바뀌면 저절로 사라진다). */
  function departModal() {
    var p = L.frontProposal(state);
    if (!ui.advisoryFor || ui.view !== "review" || !p || p.id !== ui.advisoryFor) { ui.advisoryFor = null; return null; }
    var m = F.departCheck(p);
    if (!m) { ui.advisoryFor = null; return null; }
    function close() { ui.advisoryFor = null; render(); }
    return h("div", { class: "gm-modal", "data-key": "advisory:" + p.id, onclick: function (e) { if (e.target === e.currentTarget) close(); } },
      h("div", { class: "gm-dialog gm-dialog--warn", role: "alertdialog", "aria-modal": "true", "aria-labelledby": "gm-dialog-title" },
        dialogMate({ move: "M06", sleep: false }),
        h("h2", { id: "gm-dialog-title" }, m.title),
        h("ul", { class: "gm-issues" }, m.items.map(function (item) {
          return h("li", {}, icon(item.glyph), h("div", {}, h("b", {}, item.text)));
        })),
        h("div", { class: "gm-dialog__actions" },
          btn(m.edit, close, { cls: "ltm-btn ltm-btn--lg" }),
          primary(m.confirm, function () { ui.advisoryFor = null; decide(p, "approve"); })),
        m.note ? h("p", { class: "gm-dialog__note" }, m.note) : null));
  }

  // S10~S12 귀가 길 카페 ----------------------------------------------------------
  // 그리는 값은 F.restView(서버 변경안·확정 코스·조건 원장). 버튼은 말과 같은 서버 연산(flow.js REST 머리말).

  /** [다음에 갈게요]·[바로 귀가]: 승인 게이트의 거절. 서버가 말과 같은 결정 계획(거절 + 다음에 갈 곳 저장 + "바로 돌아갈까요?")을
   * 하고 그 문장·질문을 DecisionResult.reply로 준다(decide → F.laterReply). 말 동의·연결과 상관없이 같은 길이다. */
  function restLater(p) {
    decide(p, "reject");
  }

  /** [얼마나 걸리나?]: 비교 화면으로. 말을 보낼 수 있으면 말과 같은 읽기 턴도 보낸다(서버가 비교 문장을 읽어 준다). */
  function restCompare() {
    ui.rest = Object.assign({}, ui.rest, { stage: "compare" });
    render();
    if (canSendWords() && ui.conn === "open") sendText(F.REST.sayCompare);
  }

  function restAction(a, p, view) {
    if (a.op === "compare") return restCompare();
    if (a.op === "later") return restLater(p);
    if (a.op === "visit") return decide(p, "approve"); // 승인 게이트(말의 "응"과 같은 게이트)
    if (a.op === "finish") return endTrip();
    if (a.op === "choice" && view.question) { // 직행 확인: 서버 보기 그대로 터치 턴
      ui.question = null;
      talk.sendChoice(a.value, a.label, view.question.questionId);
      render();
    }
  }

  function restPick(kind) {
    ui.rest = Object.assign({}, ui.rest, { pick: kind });
    render();
  }

  function viewRest(p) {
    if (p) { ui.rest = F.restTrack(ui.rest, p); ui.shownProposalId = p.id; }
    var it = state.itinerary;
    var hope = condition("return_by");
    var view = F.restView({
      record: ui.rest, proposal: p, itinerary: it, version: state.itineraryVersion,
      here: F.restHere(it, state.trip && state.trip.progress),
      hope: hope && !hope.stated_unlimited ? F.conditionText(hope) : null,
      question: ui.question, clock: L.clockText,
    });
    var chips = h("div", { class: "dm-status" },
      view.chips.confirmed ? h("span", { class: "ltm-plan-keep ltm-glass dm-confirmed" }, icon("circle-check"), view.chips.confirmed) : null,
      view.chips.pending ? h("span", { class: "ltm-badge ltm-badge--warn dm-pending" }, icon("circle-help"), F.REST.pending) : null,
      view.chips.here ? h("span", { class: "dm-here ltm-glass" }, icon("map-pin"), view.chips.here) : null);
    var cafeName = view.cafe.name || L.UNKNOWN_NAME;
    var map = mapCard({ view: "rest", stops: it ? it.stops : null, names: state.names, pad: view.stage === "offer" ? [140, 120, 360, 120] : [80, 150, 110, 120],
      detour: { place_id: view.cafe.placeId, name: cafeName }, detourOpen: !!p }, [chips, view.stage === "offer" ? offer() : null]);
    function buttons(cls) {
      return h("div", { class: cls }, view.actions.map(function (a) {
        var opts = { cls: "ltm-btn ltm-btn--lg" + (a.primary ? " ltm-btn--primary" : ""), disabled: (a.op === "visit" || a.op === "later") && !p || (a.op === "finish" && !active()) };
        return btn(a.label, function () { restAction(a, p, view); }, opts);
      }));
    }
    function offer() {
      return h("div", { class: "dm-offer ltm-glass", "aria-label": cafeName + " 제안" },
        h("div", { class: "dm-cafe" }, photo(view.cafe.placeId, cafeName),
          h("div", {}, h("b", {}, cafeName), view.cafe.blurb ? h("small", {}, view.cafe.blurb) : null,
            view.via && view.via.eta ? h("small", {}, "들르면 " + L.clockText(view.via.eta) + " 도착") : null)),
        buttons("dm-row"));
    }
    if (view.stage === "offer") return h("section", { class: "ltm-main ltm-main--focus gm-rest" }, map);

    function stateLine(st, slack) {
      if (st === "late") return h("span", { class: "dm-late" }, icon("triangle-alert"), slack ? "희망 귀가보다 " + slack : F.REST.late);
      if (st === "ok") return h("span", { class: "dm-ok" }, icon("circle-check"), F.REST.inTime + (slack ? " · " + slack : ""));
      return null;
    }
    function timeLine(eta) {
      return h("p", { class: "dm-time" }, h("b", {}, eta ? L.clockText(eta) : "—"), F.REST.arrive);
    }
    var directCard = h("article", { class: "dm-option", "data-kind": "sure", "data-picked": view.pick === "direct" ? "" : null },
      h("button", { type: "button", class: "dm-option__pick cursor-interaction", "aria-pressed": String(view.pick === "direct"), onclick: function () { restPick("direct"); } },
        h("span", { class: "dm-option__home" }, icon("house")), h("h2", {}, F.REST.directTitle)),
      timeLine(view.direct.eta), stateLine(view.direct.state, view.direct.note), h("p", {}, F.REST.noExtra),
      view.direct.version ? h("span", { class: "ltm-plan-keep" }, icon("circle-check"), "확정 코스") : null);
    var cafeCard;
    if (view.via) {
      var v = view.via;
      var cell = function (label, value, up) {
        return h("li", { "data-up": up ? "" : null }, label, h("b", {}, value === null ? "—" : value + "분"));
      };
      cafeCard = h("article", { class: "dm-option", "data-kind": "ask", "data-picked": view.pick === "cafe" ? "" : null },
        h("button", { type: "button", class: "dm-option__pick cursor-interaction", "aria-pressed": String(view.pick === "cafe"), onclick: function () { restPick("cafe"); } },
          photo(view.cafe.placeId, cafeName), h("h2", {}, F.REST.cafeTitle)),
        timeLine(v.eta), stateLine(v.state, v.note),
        h("ul", { class: "dm-sum" }, cell(F.REST.drive, v.drive), cell(F.REST.stay, v.stay), cell(F.REST.wait, v.wait, v.waitUp)),
        h("span", { class: "ltm-badge ltm-badge--warn" }, icon("circle-help"), F.REST.pending));
    } else {
      cafeCard = h("article", { class: "dm-option dm-kept", "aria-disabled": "true" },
        h("div", { class: "dm-option__pick" }, photo(view.cafe.placeId, cafeName), h("h2", {}, cafeName)),
        view.cafe.kept ? h("p", { class: "dm-keepnote" }, icon("bookmark"), F.REST.kept) : null);
    }
    var alerts = [
      view.hope ? h("p", { class: "dm-alert dm-alert--plain" }, icon("clock"), F.REST.hope + " ", h("b", {}, view.hope)) : null,
      view.banner ? h("p", { class: "dm-alert" + (view.banner.kind === "ok" ? " dm-alert--ok" : ""), role: "status" },
        icon(view.banner.kind === "ok" ? "circle-check" : "triangle-alert"), view.banner.text,
        view.banner.tag ? h("span", { class: "dm-tag" }, view.banner.tag) : null) : null,
    ];
    return h("section", { class: "ltm-main dm-compare gm-rest" },
      h("div", { class: "dm-pair" }, alerts, directCard, cafeCard, buttons("dm-foot")), map);
  }

  // 확정 코스 = 주행 화면 ---------------------------------------------------------
  /** 지금 구간(F.driveLeg): 다음 목적지는 첫 정류지와 서버 Trip.progress로, 도착은 화면 상태(ui.arrivedAt)로. */
  function leg() {
    return F.driveLeg(state.itinerary, state.trip && state.trip.progress, ui.arrivedAt);
  }

  /** 대본 08의 [도착] 버튼(시연용): 서버를 부르지 않고 이 구간을 '도착'으로 보인다. */
  function arrive(l) {
    ui.arrivedAt = l.index;
    render();
  }

  /** 화면이 직접 하는 말(도착·경유지): 미리 만든 소리가 있으면 그것, 없으면 기기 목소리. 질문 중·듣는 중에는 말하지 않는다. */
  function speakScreen(text) {
    if (!text || ui.question || ui.listening) return;
    talk.stopSpeech();
    talk.announce({ text: text, rideEvent: true, screen_text: true, speech_url: F.screenVoiceUrl(text, window.MateScreenVoice) }, "screen-" + uuid());
  }

  /** 도착 카드: 장소·사진·머묾 분과 [다음 장소로 출발]([울산으로 출발]), 귀가 도착이면 [여행 마무리](endTrip). */
  function arrivalCard(l, it) {
    var card = F.arrivalCard(l, START_NAME);
    var name = l.home ? START_NAME : stopName(l.stop);
    return h("section", { class: "ltm-eta ltm-glass gm-nav-card gm-arrive", "aria-label": name + " 도착" },
      h("span", { class: "ltm-eta__label" }, card.label),
      h("div", { class: "gm-arrive__row" },
        l.home ? h("span", { class: "tm-ph", "aria-hidden": "true" }, icon("house", 30)) : photo(l.stop.place_id, name),
        h("div", {}, h("h1", {}, name + "에 도착했어요"),
          h("p", { class: "gm-arrive__stay" }, l.home
            ? "오늘 들른 곳을 정리할게요."
            : card.stay !== null ? card.stay + "분 머물러요" : "잠시 머물러요"))),
      card.kind === "end"
        ? primary(card.action, endTrip, { glyph: "flag", disabled: !active() })
        : primary(card.action, depart, { glyph: l.last ? "house" : "navigation", disabled: !active() }));
  }

  /** 도착 카드가 처음 뜰 때 한 번만 소리로 안내한다(다시 그려도 반복하지 않는다). */
  function announceArrival(l, it) {
    var key = (state.trip && state.trip.id) + ":" + l.index;
    if (ui.arrivalSpoken === key) return;
    ui.arrivalSpoken = key;
    var text = F.arrivalSay(l.home ? START_NAME : stopName(l.stop));
    setTimeout(function () { speakScreen(text); }, 0);
  }

  function viewCourse() {
    var it = state.itinerary;
    var l = it ? leg() : null;
    var next = l && l.stop;
    var target = next ? stopName(next) : START_NAME;
    var eta = !it
      ? h("section", { class: "ltm-eta ltm-glass gm-nav-card" }, h("span", { class: "ltm-eta__label" }, "확정 코스"),
        h("h1", {}, state.itineraryVersion ? "확정한 코스" : "확정한 코스가 없어요."))
      : l.arrived ? (announceArrival(l, it), arrivalCard(l, it))
        : h("section", { class: "ltm-eta ltm-glass gm-nav-card", "aria-label": "다음 목적지" },
          h("span", { class: "ltm-eta__label" }, F.legLabel(l)),
          h("h1", {}, target),
          // 귀가 구간은 왼쪽 도착 시각이 곧 귀가 예정이라 오른쪽 "귀가 예정"을 두지 않는다.
          h("div", { class: "ltm-eta__row" }, h("b", { class: "gm-eta-time" }, L.clockText(next ? next.arrive : it.return_eta) + " 도착"),
            l.home ? null : h("span", { class: "gm-driving-values" }, "귀가 예정 " + L.clockText(it.return_eta))),
          h("div", { class: "ltm-progress gm-progress", role: "progressbar", "aria-label": "현재 구간 진행률", "aria-valuenow": "0" }, h("div", { style: "width:0%" })));
    return h("section", { class: "ltm-main ltm-main--focus" },
      mapCard({ view: "course", stops: it ? it.stops : null, names: state.names, pad: [80, 140, 120, 220] }, [
        // 시제품의 회전 안내 칸 자리: 경로 안내 자료가 없어 다음 목적지를 보인다(거리·회전은 만들지 않는다).
        it ? h("div", { class: "ltm-turn gm-turn" }, h("span", { class: "ltm-turn__arrow gm-turn-icon" }, icon(l.arrived ? "map-pin" : l.home ? "house" : "navigation")),
          h("div", {}, h("strong", { class: "ltm-turn__dist gm-turn-metres" }, target),
            h("small", { class: "gm-turn-road" }, l.arrived ? "도착" : l.home ? "귀가" : "다음 목적지"))) : null,
        h("div", { class: "gm-nav-status" },
          h("span", { class: "ltm-plan-keep ltm-glass" }, icon("circle-check"), "확정 코스 안내 중"),
          // 시연용 [도착]: 서버는 도착을 판정하지 않는다. 화면만 도착 카드로 바꾼다(대본 08).
          it && !l.arrived ? btn("도착", function () { arrive(l); }, { cls: "ltm-btn ltm-btn--sm ltm-glass", glyph: "map-pin", disabled: !active(), aria: target + " 도착(시연용)" }) : null,
          btn("장소 다시 보기", function () { go("places"); }, { cls: "ltm-btn ltm-btn--sm ltm-glass", disabled: !state.list }),
          // 하단 [여행 끝내기]와 같은 이름·같은 동작(확인창을 거친다). 눈에 띄게 키운다.
          btn("여행 끝내기", confirmEndTrip, { cls: "ltm-btn ltm-glass gm-end-chip", glyph: "flag", disabled: !active() })),
        h("div", { class: "gm-nav-bottom-row" }, eta)]));
  }

  /**
   * 마무리 화면. 확정 대본(기본)은 확정 코스의 방문지와 도착 시각으로 그린다(시연용 대체, F.courseVisits).
   * 명세 시연(?scenario=spec)은 서버 TripSummary.visits(들른 곳)의 모든 곳이 확정 코스 안일 때만 그 목록으로 그리고
   * 이름만 보인다(시연 주행은 실제 도착 시각을 기록하지 않는다). 아니면 확정 코스의 방문지(F.finishVisits).
   */
  function viewFinish() {
    var shown = F.finishVisits(state.summary, state.itinerary, SPEC);
    var visits = shown.visits;
    return h("section", { class: "ltm-main ltm-main--focus" },
      h("div", { class: "ltm-sheet gm-review" }, h("span", { class: "ltm-eyebrow" }, "여행 기록"), h("h1", { class: "ltm-sheet__title" }, "오늘의 여행을 마쳤어요."),
        h("div", { class: "ltm-sheet__body gm-scroll" }, visits.length ? h("ol", { class: "gm-stops" }, visits.map(function (v, i) {
          var name = stopName(v);
          return h("li", { class: "gm-stop gm-stop--plain" }, h("span", { class: "ltm-timeline__node ltm-timeline__node--stop" }, i + 1), photo(v.place_id, name),
            h("div", { class: "gm-stop__text" }, h("b", {}, name), shown.times ? h("small", {}, "도착 예정 " + L.clockText(v.arrive)) : null));
        })) : h("p", { class: "gm-empty" }, "방문 기록이 없어요.")),
        // 시연 마지막 장면(S15 엔딩)으로 가는 버튼. 조작 키 E(글 입력 중이 아닐 때)로도 간다.
        // [마치기] = S14 ThinQ 제안(명세 순서 S13 → S14 → S15). 조작 키 E는 바로 엔딩.
        h("div", { class: "ltm-sheet__foot" }, btn("홈으로", function () { go("mates"); }, { cls: "ltm-btn ltm-btn--lg", glyph: "house" }),
          btn("처음으로", restart, { cls: "ltm-btn ltm-btn--lg", glyph: "rotate-ccw" }),
          primary("마치기", function () { go("thinqOffer"); }, { glyph: "sparkles" }))));
  }

  // U8 여행 회고(S13) -----------------------------------------------------------
  // 서버가 건 rating 질문의 보기를 그대로 그리고, 누르면 터치 턴(choice + observed.question_id)으로 보낸다.
  // 말로 답해도 같은 질문으로 간다. 답한 뒤 응답이 오면 F.ratingOutcome으로 서버 문장을 보이거나 닫는다.

  /** 회고 보기: 장소마다 두 버튼([좋았어요]·[또 갈래요])으로 묶는다. 보내는 값·말은 서버 보기 그대로. */
  function ratingChoices(view) {
    var groups = F.ratingGroups(view.options);
    if (!groups) {
      return h("div", { class: "gm-rating", role: "group", "aria-label": "답 보기" }, view.options.map(function (o) {
        return h("button", { type: "button", class: "gm-feel cursor-interaction", disabled: ui.busy, "aria-pressed": "false",
          onclick: function () { sendRating(view, o); } }, o.label);
      }));
    }
    // 장소마다 별 5개. 별 4 = [좋았어요], 별 5 = [또 갈래요]로 서버에 보낸다. 별 1~3은 화면 표시만(저장 없음).
    return h("div", { class: "gm-rating gm-rating--rows", role: "group", "aria-label": "장소별 별점" }, groups.map(function (g) {
      var n = (ui.stars && ui.stars[g.placeId]) || 0;
      var stars = [];
      for (var i = 1; i <= F.STAR_COUNT; i++) stars.push((function (k) {
        return h("button", { type: "button", class: "gm-star cursor-interaction" + (k <= n ? " gm-star--on" : ""), disabled: ui.busy, "data-star": String(k),
          "aria-pressed": String(k <= n), "aria-label": g.name + " 별 " + k + "개", onclick: function () { rateStar(view, g.placeId, k); } }, icon("star", 28));
      })(i));
      return h("div", { class: "gm-rating__row" }, h("b", {}, g.name), h("span", { class: "gm-stars" }, stars),
        h("span", { class: "gm-rating__stars-text", "aria-live": "polite" }, F.starText(n, g)));
    }));
  }

  /** 별 누르기·말("별 4개")의 같은 길: 별을 칠하고, 서버에 보낼 값(별 4·5)이면 [좋았어요]·[또 갈래요]와 같이 보낸다. */
  function rateStar(view, placeId, n) {
    var groups = F.ratingGroups(view.options) || [];
    var g = groups.filter(function (x) { return x.placeId === placeId; })[0];
    if (!g) return false;
    ui.stars = ui.stars || {};
    ui.stars[placeId] = n;
    var option = F.starOption(g, n);
    if (option) sendRating(view, option); // 보내면 sendRating이 다시 그린다
    else render();
    return true;
  }
  /** 회고 질문이 떠 있을 때 말로 "별 N개"라고 하면 아직 별이 없는 첫 장소에 매긴다(서버로 보내지 않는 말이므로 화면이 먼저 알아본다). */
  function ratingSpeech(text) {
    var n = F.starsFromSpeech(text);
    if (!n || !F.ratingAllowed(ui.view)) return false;
    var view = F.ratingView(ui.question, ui.questionAsk, state.summary && state.summary.visits, state.names, state.itinerary);
    var groups = view && F.ratingGroups(view.options);
    var target = F.starTarget(groups, ui.stars);
    return target ? rateStar(view, target, n) : false;
  }

  function sendRating(view, option) {
    ui.rating = { id: view.questionId, sent: option.value, said: null };
    ui.question = null;
    talk.sendChoice(option.value, option.label, view.questionId);
    render();
  }

  /** 응답이 오면 띄워 둔 회고 질문의 결과를 정한다(버튼·말 같은 규칙). */
  function settleRating(reply) {
    if (!ui.rating || ui.rating.said || !ui.rating.awaiting) return; // 모달이 열린 뒤 보낸 턴(버튼·말)의 응답만
    var outcome = F.ratingOutcome(ui.rating.id, reply);
    if (outcome.kind === "open") { ui.rating.sent = null; ui.rating.awaiting = false; }
    else if (outcome.kind === "closed") ui.rating = null;
    else ui.rating.said = { saved: outcome.kind === "saved", text: outcome.text }; // 서버 문장 그대로
  }

  function ratingModal() {
    var view = F.ratingView(ui.question, ui.questionAsk, state.summary && state.summary.visits, state.names, state.itinerary);
    if (view && (!ui.rating || ui.rating.id !== view.questionId)) { ui.rating = { id: view.questionId, sent: null, said: null }; ui.stars = {}; }
    // 질문이 없어졌는데 버튼으로 보낸 답도 서버 문장도 없으면(말로 답하기 전 만료 등) 모달을 닫는다.
    if (!view && ui.rating && !ui.rating.said && ui.rating.sent === null) ui.rating = null;
    if (!view && !ui.rating) return null;
    function close() { ui.rating = null; render(); }
    var body;
    if (!view) { // 버튼으로 답을 보내고 응답을 기다리는 중, 또는 답한 뒤 서버 문장(저장·건너뛰기·지나감)
      var said = ui.rating.said;
      body = [dialogMate({ move: said && said.saved ? "M08" : "M02", sleep: false }),
        h("h2", { id: "gm-dialog-title", role: "status" }, said ? said.text : "답을 전하고 있어요."),
        h("div", { class: "gm-dialog__actions gm-dialog__actions--one" },
          said ? primary(F.RATING.close, close) : btn(F.RATING.close, close, { cls: "ltm-btn ltm-btn--lg ltm-btn--ghost" }))];
    } else {
      body = [dialogMate({ move: "M02", sleep: false }),
        view.title ? h("h2", { id: "gm-dialog-title" }, view.title) : h("h2", { id: "gm-dialog-title", class: "gm-sr" }, "여행 회고"),
        view.places.length ? h("p", { class: "gm-dialog__sub" }, "오늘 들른 곳 · " + view.places.join(" · ")) : null,
        ratingChoices(view),
        h("p", { class: "gm-dialog__note" }, F.ratingGroups(view.options) ? "별 4개는 좋았어요, 별 5개는 또 갈래요로 기억해요." + (canSendWords() ? " " + view.hint : "") : canSendWords() ? view.hint : "버튼으로 골라 주세요."),
        h("div", { class: "gm-dialog__actions" + (view.later ? "" : " gm-dialog__actions--one") },
          view.later ? btn(view.later.label, function () { sendRating(view, view.later); }, { cls: "ltm-btn ltm-btn--lg ltm-btn--ghost" }) : null,
          btn(ui.listening ? "듣고 있어요" : "메이트 부르기", toggleMic, { cls: "ltm-btn ltm-btn--lg ltm-btn--outline", glyph: "mic", disabled: !canSendWords(), pressed: String(ui.listening) }))];
    }
    return h("div", { class: "gm-modal", "data-key": "rating:" + (view ? view.questionId : ui.rating.id) },
      h("div", { class: "gm-dialog gm-dialog--feedback", role: "dialog", "aria-modal": "true", "aria-labelledby": "gm-dialog-title" }, body));
  }

  // 대화 상태·메이트 -------------------------------------------------------------
  var CONVO_TEXT = { idle: "마이크 버튼을 누르고 말씀하세요", listening: "듣는 중", thinking: "처리 중", speaking: "말하는 중",
    pending: F.PENDING_COURSE, fail: "연결 끊김" };
  function convoState() {
    if (ui.conn === "closed") return "fail";
    if (ui.listening) return "listening";
    if (talk && talk.state.playing) return "speaking";
    if (talk && talk.state.currentTurnId) return "thinking";
    if (state.proposals.length) return "pending";
    return "idle";
  }

  function moving() { return ui.view === "course" && !!state.itinerary; }

  /** 메이트 그림: 상태에 맞는 표정, Travel 여행 중이면 모자 쓴 그림(시제품 paintPose와 같다). */
  function paintMate(now) {
    var mate = $("mate");
    mate.dataset.state = now;
    mate.dataset.size = F.isMapView(ui.view) ? "xs" : { tv: "sm" }[ui.view] || "md";
    if (moving()) mate.dataset.motion = "still"; else delete mate.dataset.motion;
    var key = F.mateKey(ui.mate);
    if (!floatMate || floatMateKey !== key) { // 지금 모드의 메이트(기본 분홍 Travel Mate). 모드가 바뀔 때만 다시 만들고 표정만 바꾼다
      floatMate = mateFigure(key, F.floatFace("idle"));
      floatMateKey = key;
      mate.style.setProperty("--ltm-mate-tint", tint(key));
      mate.querySelector(".gm-bot-art").replaceChildren(floatMate);
    }
    setFace(floatMate, F.floatFace(now));
    if (Ride.reacting()) setFace(floatMate, F.floatFace("speaking")); // 주행 시연 상황 반응 중에는 말하는 얼굴
    var entry = lastMateEntry();
    var sig = F.returnSig(currentPlan());
    if (entry && entry.sig === undefined) entry.sig = sig; // 이 문장을 처음 그릴 때의 코스 귀가 시각(경유지를 바꾸면 낡은 시각 문구를 지운다)
    var last = F.bubbleText(entry, sig);
    var bubble = $("bubble");
    var shown = F.bubbleShown(ui.view, now === "speaking", last, ui.listening);
    if (!shown) bubbleSince = null;
    else if (!bubbleSince || bubbleSince.text !== last) {
      bubbleSince = { text: last, at: Date.now() };
      if (F.bubbleAutoCollapses(ui.view)) setTimeout(function () { if (bubbleSince && bubbleSince.text === last) renderChrome(); }, F.bubbleMs(ui.view) + 50);
    }
    if (shown && bubbleSince && F.bubbleCollapsed(ui.view, bubbleSince.at, Date.now())) shown = false; // 지도 화면: 몇 초 뒤 말풍선 접기(자막은 그대로)
    if(Ride.reacting()){shown=true;last=Ride.reacting();}
    bubble.hidden = !shown;
    bubble.querySelector("p").textContent = last;
  }

  var floatMate = null, floatMateKey = ""; // 떠 있는 메이트 그림(.gm-mt)과 그 메이트 키
  var bubbleSince = null; // 지금 보이는 말풍선 문장과 처음 보인 때(지도 화면에서 접는 기준)
  var captionTimer = null;

  /** 하단 중앙 자막 바(F.caption): 말이 있으면 플레이어 자리에 "성민 …"/"Travel Mate …", 없으면 플레이어. */
  function paintCaption(now) {
    var row = F.MATES.filter(function (m) { return m[0] === ui.mate; })[0];
    var captionInput = {
      listening: ui.listening, partial: ui.partial, speaking: now === "speaking", mateText: lastMateText(), mateAt: ui.mateAt, sound: ui.sound,
      userText: (log.filter(function (m) { return m.who === "me"; }).slice(-1)[0] || {}).text, userAt: ui.userAt, userTouch: ui.userTouch, now: Date.now(),
      userName: USER, mateName: row ? row[1] : "Travel Mate",
    };
    var line = F.caption(captionInput);
    var node = $("caption");
    node.hidden = !line;
    root.dataset.caption = String(!!line);
    // 자막을 플레이어로 되돌리는 타이머는 하나만: 그릴 때마다 지금 줄이 끝나는 때로 다시 건다.
    clearTimeout(captionTimer);
    var left = F.captionExpiresIn(captionInput);
    captionTimer = left === null ? null : setTimeout(renderChrome, left + 50);
    if (!line) return;
    node.dataset.who = line.who;
    node.querySelector(".gm-caption__who").textContent = line.name;
    node.querySelector(".gm-caption__text").textContent = line.text;
  }

  function renderLog() {
    var lines = F.logTail(log).map(function (m) { return h("li", { "data-who": m.who }, m.text); });
    if (ui.partial) lines.push(h("li", { "data-who": "me" }, ui.partial + " …"));
    $("log").replaceChildren.apply($("log"), lines);
  }

  var RAIL_FOR = { mates: "home", hello: "plan", tv: "plan", home: "home", setup: "plan", plan: "plan", places: "plan", review: "plan", course: "map", finish: "plan",
    thinqOffer: "plan", thinq: "home", care: "home", content: "home" };

  function renderChrome() {
    root.dataset.view = ui.view;
    root.dataset.theme = root.dataset.ltmTheme = ui.theme;
    root.dataset.travel = String(active());
    root.dataset.moving = String(moving());
    root.dataset.overlay = ui.listening ? "voice" : "";
    root.querySelectorAll(".gm-themes [data-theme]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.dataset.theme === ui.theme));
    });
    $("back").hidden = !F.backTarget(ui.view) || moving();
    var backText = F.backLabel(ui.view);
    if (moving()) backText = "홈으로"; // 주행 화면: 되돌아가기 대신 [홈으로](여행은 끝나지 않는다)
    if (backText) { $("back").querySelector("span").textContent = backText; $("back").setAttribute("aria-label", backText); }
    $("back").hidden = !F.backTarget(ui.view);
    $("driveEnd").disabled = !active();
    $("brand").hidden = !$("back").hidden;
    $("modeFlag").hidden = !active() && ui.view !== "care" && ui.view !== "content";
    $("modeFlag").textContent = ui.view === "care" ? "Care Mate" : ui.view === "content" ? "Content Mate" : "Travel Mate";
    setGear(moving() && !leg().arrived && Ride.running());
    root.querySelectorAll("[data-rail]").forEach(function (b) {
      if (b.dataset.rail === (ui.view === "places" && ui.tab === "saved" ? "saved" : RAIL_FOR[ui.view])) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    var now = convoState();
    $("convo").dataset.state = now;
    $("convo").querySelector(".ltm-convo__text").textContent = now === "idle" && !canSendWords() ? F.BUTTON_PICK_HINT : CONVO_TEXT[now];
    setStrand(now);
    paintMate(now);
    paintCaption(now);
    $("mic").dataset.state = ui.listening ? "listening" : "idle";
    $("mic").setAttribute("aria-pressed", String(ui.listening));
    $("mic").querySelector("span").textContent = ui.listening ? "듣고 있어요" : "메이트 부르기";
    // 꺼진 마이크는 disabled 대신 흐림 표시로 두어, 눌렀을 때 이유를 알려 준다(버튼 모드)
    [$("mic"), $("driveMic")].forEach(function (b) { b.disabled = false; b.setAttribute("aria-disabled", String(!canSendWords())); b.dataset.off = canSendWords() ? "" : "1"; });
    $("text").disabled = $("sendText").disabled = !canSendWords();
    $("text").placeholder = L.wordsPlaceholder(consent);
    $("sound").setAttribute("aria-pressed", String(ui.sound));
    $("sound").textContent = ui.sound ? "음성 안내 켬" : "음성 안내 끔";
    $("drivePause").querySelector("span:last-child").textContent = ui.sound ? "안내 멈춤" : "안내 다시 켜기";
    $("drivePause").querySelector("span:first-child").replaceChildren(icon(ui.sound ? "volume-x" : "play"));
    $("voice").hidden = !ui.listening;
    $("voiceTitle").textContent = ui.partial ? "듣고 있어요" : "말씀해 주세요";
    var homeTip = (ui.view === "hello" || ui.view === "home") && !active() ? "예: “여행 모드 시작해”" : null; // 규칙만으로 되는 말(“경주 가고 싶어”는 LLM 서버에서만 된다)
    $("voiceSub").textContent = ui.partial ? "“" + ui.partial + "”" : (F.questionView(ui.question) || {}).hint || homeTip || "예시처럼 말해 보세요.";
    $("suggest").replaceChildren.apply($("suggest"), (canSendWords() ? ui.suggestions : []).slice(0, 3).map(function (text) {
      return h("button", { type: "button", class: "ltm-chip ltm-chip--sm cursor-interaction", onclick: function () { sendText(text); } }, "“" + text + "”");
    }));
    renderLog();
    $("consent").hidden = consent !== null;
  }

  var VIEWS = { mates: viewMates, hello: viewHello, tv: viewTv, ending: viewEnding, home: viewHome, setup: viewSetup, plan: viewPlan, places: viewPlaces, review: viewReview, course: viewCourse, finish: viewFinish,
    thinqOffer: viewThinqOffer, thinq: viewThinq, care: viewCare, content: viewContent };

  /**
   * 질문 화면에서 단계가 바뀔 때: 틀(.gm-setup)과 움직이지 않는 단계 표시·아래 줄은 그대로 두고 질문 부분만 바꾼다.
   * 눌러서 쓰는 칸(보기 버튼)은 늘 새로 만든 것을 쓴다(옛 클릭 처리가 남지 않게).
   */
  function patchSetup(content, next, allowed) {
    var old = allowed ? content.querySelector(":scope > .ltm-main .gm-setup") : null;
    var fresh = next.querySelector(".gm-setup");
    if (!old || !fresh || old.children.length !== fresh.children.length) return false;
    Array.from(fresh.children).forEach(function (node, i) {
      var was = old.children[i];
      var still = node.classList.contains("ltm-steps") || node.classList.contains("ltm-sheet__foot");
      if (still && was.outerHTML === node.outerHTML) return;
      was.replaceWith(node);
    });
    return true;
  }

  function render() {
    if (!talk) return;
    expireQuestion();
    followQuestion();
    ui.view = F.guardView(ui.view, active());
    ui.shownProposalId = null;
    var scroll = document.querySelector(".gm-scroll");
    var top = scroll ? scroll.scrollTop : 0;
    var page = ui.view + ui.tab + ui.page;
    mapToDraw = null;
    root.dataset.theme = root.dataset.ltmTheme = ui.theme; // 지도 색(CSS 변수)을 그리기 전에 테마부터
    root.dataset.view = ui.view;
    var content = $("content");
    var next = (VIEWS[ui.view] || viewHome)();
    content.dataset.replay = F.replayEntry(render.view, ui.view) ? "on" : "off";
    Ride.park(); if (!patchSetup(content, next, F.patchableView(render.view, ui.view))) content.replaceChildren(next);
    render.view = ui.view;
    placeModal(askModal() || departModal() || (F.ratingAllowed(ui.view) ? ratingModal() : null));
    Ride.update(ui.view, state.itinerary, syncDrive, ui.clock);
    syncDrive();
    var nextScroll = document.querySelector(".gm-scroll");
    if (nextScroll && page === render.page) nextScroll.scrollTop = top;
    render.page = page;
    renderChrome();
    save();
  }

  /**
   * 모달은 차량 화면 전체를 덮는다(UI.html과 같은 자리). 같은 모달(data-key)이면 틀(.gm-modal·.gm-dialog)과 메이트 그림을
   * 그대로 두고 안의 글·버튼만 바꾼다: 다른 그리기가 있어도 등장 애니메이션이 다시 재생되지 않는다(F.modalStep).
   */
  function placeModal(modal) {
    var screen = root.querySelector(".ltm-screen");
    var old = screen.querySelector(":scope > .gm-modal");
    var step = F.modalStep(old && old.dataset.key, modal && modal.dataset.key);
    if (step === "remove" || step === "replace") old.remove();
    if (step === "add" || step === "replace") screen.appendChild(modal);
    if (step !== "update") return;
    old.onclick = modal.onclick;
    var box = old.firstChild, next = modal.firstChild;
    ["class", "role"].forEach(function (name) { box.setAttribute(name, next.getAttribute(name)); });
    var keep = box.querySelector(":scope > .gm-dialog__mate");
    var face = next.querySelector(":scope > .gm-dialog__mate .gm-mt");
    if (keep && face) setFace(keep.querySelector(".gm-mt"), { move: face.dataset.move, sleep: false }); // 표정만 바꾼다
    var parts = Array.from(next.childNodes).map(function (node) {
      return keep && node.classList && node.classList.contains("gm-dialog__mate") ? keep : node;
    });
    box.replaceChildren.apply(box, parts);
  }

  // --- 털실 표시(시제품의 대화 상태 그림) ------------------------------------

  var reducedMotion = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  var strandWide = 1, strandState = "idle", strandFrom = "idle", strandAt = -9;
  var strandShapes = {
    idle: function (t, s) { var a = s * 0.25, x = 0.36 * Math.sin(t) + 0.5 * Math.sin(2 * t), y = 0.36 * Math.cos(t) - 0.5 * Math.cos(2 * t); return [x * Math.cos(a) - y * Math.sin(a), x * Math.sin(a) + y * Math.cos(a)]; },
    listening: function (t, s) { return [Math.cos(t) * strandWide, (0.16 + 0.3 * Math.abs(Math.sin(s * 2.1))) * Math.sin(3 * t + s * 3.2) * (0.45 + 0.55 * Math.abs(Math.sin(t)))]; },
    thinking: function (t, s) { var a = s * 1.5, x = 0.42 * Math.cos(t) + 0.46 * Math.cos(4 * t), y = 0.42 * Math.sin(t) - 0.46 * Math.sin(4 * t); return [x * Math.cos(a) - y * Math.sin(a), x * Math.sin(a) + y * Math.cos(a)]; },
    speaking: function (t, s) { var r = 0.68 + 0.16 * Math.sin(s * 6) * Math.sin(5 * t + s * 2) + 0.08 * Math.sin(2 * t - s * 3); return [r * Math.cos(t), r * Math.sin(t)]; },
  };
  var strandColors = [[112, 64, 245], [180, 78, 236], [228, 80, 178], [242, 74, 82], [228, 80, 178], [180, 78, 236], [112, 64, 245]];
  var strandTone = Array.from({ length: 140 }, function (_, i) {
    var p = i / 140 * 6, k = Math.floor(p), f = p - k;
    return "rgb(" + strandColors[k].map(function (v, n) { return Math.round(v + (strandColors[k + 1][n] - v) * f); }).join() + ")";
  });
  function setStrand(now) {
    var next = { listening: "listening", thinking: "thinking", speaking: "speaking" }[now] || "idle";
    if (next === strandState) return;
    strandFrom = strandState; strandState = next; strandAt = performance.now() / 1000;
  }
  function drawStrands(s) {
    var blend = Math.min(1, (s - strandAt) / 0.5), ease = blend * blend * (3 - 2 * blend);
    root.querySelectorAll(".gm-strand").forEach(function (canvas) {
      var w = canvas.offsetWidth, hh = canvas.offsetHeight;
      if (!w || canvas.closest("[hidden]")) return;
      if (canvas.width !== w * 2 || canvas.height !== hh * 2) { canvas.width = w * 2; canvas.height = hh * 2; }
      var ctx = canvas.getContext("2d"), size = hh * 0.86, line = Math.max(2.4, hh * 0.085) * 2;
      ctx.clearRect(0, 0, w * 2, hh * 2); ctx.lineCap = "round"; ctx.lineWidth = line;
      strandWide = Math.max(1, w / hh * 0.98);
      var fixed = canvas.dataset.fixed, count = strandTone.length;
      function at(i) {
        var t = i / count * Math.PI * 2, b = strandShapes[fixed || strandState](t, s);
        if (fixed || ease >= 1) return b;
        var a = strandShapes[strandFrom](t, s);
        return [a[0] + (b[0] - a[0]) * ease, a[1] + (b[1] - a[1]) * ease];
      }
      var last = at(0);
      for (var i = 1; i <= count; i++) {
        var next = at(i % count);
        ctx.strokeStyle = strandTone[i - 1]; ctx.beginPath(); ctx.moveTo(w + last[0] * size, hh + last[1] * size); ctx.lineTo(w + next[0] * size, hh + next[1] * size); ctx.stroke();
        last = next;
      }
    });
  }
  var strandFrame = 0;
  function strandLoop(ms) {
    if (!document.hidden && ms - strandFrame > 32) { strandFrame = ms; drawStrands(reducedMotion ? 9 : ms / 1000); }
    requestAnimationFrame(strandLoop);
  }

  /** 1600×900 차량 화면을 창 폭에 맞춰 줄인다(시제품과 같다). */
  function fitStage() {
    var stage = root.querySelector(".ltm-stage"), screen = root.querySelector(".ltm-screen");
    var pad = 52;
    var scale = Math.min(1, Math.max(0.2, Math.min((stage.clientWidth - pad) / 1600, (window.innerHeight - 90 - pad) / 900)));
    screen.style.transform = "scale(" + scale + ")";
    stage.style.height = 900 * scale + pad + "px";
  }

  /** 상단 시각: 시연 시계(sim)를 받았으면 그 시각(서버와 같은 KST), 아니면 기기 시각(F.clockShown). */
  function tickClock() {
    if (Ride.paintClock()) return; var shown = F.clockShown(ui.clock, Date.now());
    var zone = shown.sim ? { timeZone: "Asia/Seoul" } : {};
    $("clock").textContent = new Intl.DateTimeFormat("ko-KR", Object.assign({ hour: "2-digit", minute: "2-digit", hourCycle: "h23" }, zone)).format(shown.date);
    $("date").textContent = new Intl.DateTimeFormat("ko-KR", { month: "long", day: "numeric", weekday: "long" }).format(F.dateShown(ui.clock, Date.now()).date); // 날짜만 오늘(기기), 시각은 위 시연 시계
  }

  /**
   * 시연 시계 다시 읽기(GET /v1/demo/clock, 읽기만). 연결될 때와 확정 코스가 다시 매겨졌을 때(itinerary.updated,
   * 시계 주입 kind=clock 뒤) 부른다. 실패하면(옛 서버 404 등) 기기 시각 그대로.
   */
  function readClock() {
    return http("GET", "/v1/demo/clock?session_id=" + encodeURIComponent(sessionId)).then(function (clock) {
      ui.clock = clock && clock.now ? Object.assign({}, clock, { readAt: Date.now() }) : null;
      tickClock();
    }, function () { /* 기기 시각 그대로 */ });
  }

  // --- 대화·음성·WebSocket ----------------------------------------------------

  function sttUrl() { return API + "/v1/sessions/" + encodeURIComponent(sessionId) + "/stt"; }

  /** auto = 자동 듣기. 기기가 "듣기 시작"을 알릴 때(mate:laptop)부터 "듣는 중"을 보인다(직접 누를 때는 바로). */
  function startListening(auto) {
    if (!canSendWords() || ui.listening) return;
    if (ui.conn !== "open") { if (!auto) banner("서버와 연결이 끊겨 말을 보낼 수 없어요."); return; }
    ui.quietClose = false;
    ui.partial = "";
    var late = auto === true && !nativeBridge;
    ui.autoPending = late;
    if (!late) ui.listening = true;
    if (STT_SERVER) window.mateBridge.startListening({ stt_url: sttUrl() });
    else window.mateBridge.startListening();
    if (!late) render();
  }
  function toggleMic() {
    if (!canSendWords()) { banner(F.BUTTON_ONLY_NOTICE); return; }
    autoListen.cancel(); // 직접 누르면 자동 듣기는 바로 닫는다
    if (ui.listening) { window.mateBridge.stopListening(); if (nativeBridge) { ui.listening = false; render(); } }
    else { ui.autoListen = false; startListening(); }
  }

  /** 질문 뒤 자동 듣기(질문 읽는 동안 마이크 미리 열기 → tts_done 300ms 뒤 담기 시작). 규칙은 F.createAutoListen. */
  var autoListen = F.createAutoListen({
    setTimer: function (fn, ms) { return setTimeout(fn, ms); },
    clearTimer: function (id) { clearTimeout(id); },
    prepare: function () { if (STT_SERVER && window.mateBridge.prepareListening) window.mateBridge.prepareListening({ stt_url: sttUrl() }); },
    release: function () { if (window.mateBridge.releaseListening) window.mateBridge.releaseListening(); },
    start: function () { startListening(true); },
    stop: function () {
      if (!ui.listening && !ui.autoPending) return;
      ui.quietClose = true;
      window.mateBridge.stopListening();
      if (nativeBridge) { ui.listening = false; render(); }
    },
    valid: function (key) { return !!ui.question && F.questionKey(ui.question) === key && canSendWords() && ui.conn === "open" && !ui.listening; },
  });

  function sendText(text) {
    if (!canSendWords()) return;
    if (ui.conn !== "open") { say("system", "서버와 연결이 끊겨 말을 보낼 수 없어요."); return; }
    talk.sendText(text);
  }

  /** 화면 동작(ui_action): 서버가 통과시킨 이름만 실행한다(계약 1.5). */
  function runUiAction(action) {
    if (!action) return;
    if (ui.view !== "places") { if (/^(next|prev)_recommendation$/.test(action.action)) say("mate", F.nextRecOffView(state.list ? F.themePages(state.list).length : undefined)); return; } // 추천 목록이 아니면 이유를 알린다(YJ3-5)
    var count = F.themePages(state.list).length;
    if (count <= 1 && /^(next|prev)_recommendation$/.test(action.action)) { say("mate", F.ONLY_ONE_PAGE); return; } // 넘길 쪽이 없으면 화면이 그대로인 이유를 알린다(YJ3-5)
    if (action.action === "next_recommendation") { ui.tab = "pick"; ui.page = F.turnPage(ui.page, count, 1); }
    else if (action.action === "prev_recommendation") { ui.tab = "pick"; ui.page = F.turnPage(ui.page, count, -1); }
    else if (action.action === "show_all_places") ui.tab = "all";
    else if (action.action === "show_recommended") ui.tab = "pick";
  }

  /** 방금 받은 질문을 읽는 동안 자동 듣기를 준비한다: 음성으로 시작한 준비 질문(setup)이면 마이크도 미리 열고, 주행 화면 질문은 스위치·규칙을 만족할 때만(7초). */
  function armAutoListen(q, source) {
    if (!q || !canSendWords()) return;
    var key = F.questionKey(q);
    var ttsId = source && (source.turnId || source.announceId) || null;
    if ((ui.autoListen || ui.lastInput === "voice") && (ui.view === "setup" || ui.view === "plan") && // 말로 여행을 시작했으면(직전 입력이 말) 질문을 읽은 뒤 이어 듣는다
         F.questionView(q)) { autoListen.arm(key, { prepare: true, ttsId: ttsId }); return; }
    // 주행 화면: 말로 보낸 턴의 응답에 실린 질문에만(턴 없이 오는 안내·버튼으로 만든 변경안의 확정 질문은 아니다)
    if (!(source && source.turnId)) return;
    if (F.autoListenAllowed({ enabled: AUTOLISTEN, lastInput: ui.lastInput, canSendWords: canSendWords() }) && F.autoListenWanted(q, ui.view)) {
      autoListen.arm(key, { limitMs: F.AUTO_LISTEN_LIMIT_MS, ttsId: ttsId });
    }
  }

  function makeTalk() {
    return window.MateTalk.createTalk({
      bridge: window.mateBridge,
      uuid: uuid,
      get sessionId() { return sessionId; },
      pendingTurnId: saved.pendingTurnId,
      canSend: function () { return ui.conn === "open"; },
      canSendWords: canSendWords,
      // 코스 비교 카드가 떠 있을 때 "C 코스로 할게요" 같은 말은 화면이 먼저 알아보고 [코스 확인]과 같은 길로 보낸다(카드가 없으면 가로채지 않는다)
      intercept: function (text, mode) {
        if (ratingSpeech(text)) return true; // 회고 별점("별 4개")은 버튼과 같은 길
        if (ui.view !== "places") return false;
        var names = Ride.courseCards();
        var i = F.courseFromSpeech(text, names);
        if (i >= 0) return Ride.pickCourse(i);
        // [코스 확인]·[조건 수정]·[직접 담기]와 같은 말("그렇게 해" = [코스 확인]). 질문이 걸려 있거나(승인 질문 등) 대안 고르기 창이
        // 떠 있으면 가로채지 않는다(그 말은 서버·창의 몫이다)
        var act = names.length && !ui.question && !ui.confirmAsk ? F.courseActionFromSpeech(text) : null;
        if (act) return Ride.courseAction(act);
        // 장소 빼기·추가 말("첨성대 빼 줘"): 초안이 없으면 서버가 코스를 바꾸지 못한다(2026-12-22 평가 화면 건). 고른 카드로
        // [코스 확인]과 같은 길로 초안을 먼저 만들고, 초안이 열리면 같은 말을 보낸다(makeCourse). 확정은 그 뒤 승인 질문이다.
        // 고른 카드가 모호하면(빼는 곳이 다른 카드에만 있음) 가로채지 않는다: 서버가 되묻는다
        var edit = names.length && !ui.question && !ui.confirmAsk ? F.courseEditFromSpeech(text) : null;
        if (edit && F.courseEditTarget(edit, Ride.coursePlaces(), Ride.selectedIndex()) && Ride.courseAction("confirm")) {
          ui.pendingEdit = { text: text, mode: mode || "voice", at: Date.now() };
          return true;
        }
        return false;
      },
      canSpeak: function () { return ui.sound && !(nativeBridge && document.hidden); },
      // 즉시 맞장구(응답이 0.6초 안에 안 오면 미리 만든 짧은 말을 먼저 튼다). 미리 만든 소리가 없으면 틀지 않는다.
      filler: function () {
        var text = F.FILLERS[ui.fillerIndex++ % F.FILLERS.length];
        return { text: text, url: F.screenVoiceUrl(text, window.MateScreenVoice) };
      },
      canFill: function () { return F.fillerAllowed(ui.question); },
      speechUrl: function (id) { return API + "/v1/speech/" + encodeURIComponent(id); },
      observed: function () {
        return {
          proposal_id: ui.shownProposalId,
          itinerary_version: state.trip ? state.itineraryVersion : null,
          list_version: state.list && !L.listBeforeSituation(state) ? state.list.list_version : null,
          condition_version: state.ledger ? state.ledger.version : null,
          question_id: ui.question ? ui.question.question_id : null,
          ui_actions: F.uiActions(ui.view),
        };
      },
      postTurn: function (body) {
        L.noteRequest(state, body.request_id);
        return http("POST", "/v1/turns", body);
      },
      postCancel: function (turnId, body) {
        return http("POST", "/v1/turns/" + encodeURIComponent(turnId) + "/cancel", body);
      },
      onSent: function (text, inputMode) {
        autoListen.cancel(); // 턴을 보내면(말·글·버튼) 자동 듣기는 닫는다
        ui.lastInput = inputMode;
        ui.partial = "";
        ui.userAt = Date.now();
        ui.userTouch = inputMode === "touch"; // 보기 버튼 터치는 자막에 사용자 말로 띄우지 않는다(기록에는 남긴다)
        if (ui.rating && !ui.rating.said) ui.rating.awaiting = true; // 회고 모달이 열린 동안 보낸 답(U8)
        say("me", text); // 자막을 플레이어로 되돌리는 때는 paintCaption이 정한다
        var miss = F.nextRecMissNotice(text, ui.view, state.list ? F.themePages(state.list).length : undefined); // 서버가 "할 수 없어요"만 답하는 화면에서는 이유를 화면이 한 줄 덧붙인다(서버 응답은 그대로)
        if (miss) setTimeout(function () { say("mate", miss); }, 900);
      },
      onReply: function (reply, source) {
        if(reply.rideEvent){ say("mate",reply.text);return; }
        var q = reply.pending_question;
        settleRating(reply); // 회고 질문에 답한 응답이면 저장 문구·닫기(U8)
        setQuestion(L.knownQuestion(q), reply.text);
        if (q) ui.leftQuestionId = null; // 메이트가 방금 말로 물은 질문이면 다시 질문 화면으로 따라간다
        ui.replyAt = Date.now();
        setTimeout(render, F.REPLY_GRACE_MS + 100); // 추천이 안 오면 '질문이 지나갔어요'로
        // 승인을 묻는 응답이면 그 변경안을 앞에 띄운다(BRIDGE.md "본 것 보내기"): 코스 화면으로 가고
        // viewReview가 ui.shownProposalId에 그 ID를 넣어 다음 턴의 observed.proposal_id로 보낸다.
        if (q && q.proposal_id) {
          state.frontId = q.proposal_id;
          state.held = state.held.filter(function (id) { return id !== q.proposal_id; });
        }
        ui.view = F.viewForReply(ui.view, q);
        armAutoListen(q, source);
        // S10~S12: 비교·카페 강조·남겨 둠·직행 확정은 서버 응답(template_id)으로 정한다(말·버튼 같은 길)
        var rest = F.restAfterReply(ui.rest, reply);
        if (rest !== ui.rest) { ui.rest = rest; if (active()) ui.view = "review"; }
        ui.suggestions = reply.suggestions || [];
        runUiAction(reply.ui_action);
        ui.mateAt = Date.now();
        say("mate", reply.text); // 소리를 끈 자막을 되돌리는 때도 paintCaption이 정한다(답을 받은 뒤 소리를 꺼도)
      },
      onNotice: function (text) { say("system", text); },
      onChange: function () { renderChrome(); save(); },
    });
  }

  var socket = null, retryTimer = null, failures = 0;

  function setConnection(value) {
    ui.conn = value;
    $("conn").dataset.state = value;
    $("conn").textContent = value === "open" ? "서버 연결됨" : value === "closed" ? "서버 끊김 · 다시 연결 중" : "서버 연결 중";
    $("conn").title = API;
    renderChrome();
  }

  /**
   * 말로 한 출발(ack.depart)을 화면 진행 상태에 반영한다(F.voiceDepart, 같은 turn_id는 한 번만).
   * talk.turnState보다 먼저 본다: 끼어들기로 talk가 버린 턴도 서버에는 출발이 반영돼 있다.
   */
  function followVoiceDepart(event) {
    if (!active() || !state.itinerary) return;
    var next = F.voiceDepart(state.trip.progress, event, ui.departTurns, state.itinerary.stops.length);
    if (!next) return;
    state.trip.progress = next;
    ui.arrivedAt = null;
    ui.departTurns = ui.departTurns.concat(event.data.turn_id).slice(-20);
    render();
  }

  function connect() {
    clearTimeout(retryTimer);
    if (socket) { socket.onopen = socket.onclose = socket.onmessage = null; socket.close(); }
    var ws = new WebSocket(API.replace(/^http/, "ws") + "/v1/ws?session_id=" + encodeURIComponent(sessionId) + "&replay=live");
    socket = ws;
    ws.onopen = function () {
      failures = 0;
      var wasDown = ui.conn === "closed";
      setConnection("open");
      if (wasDown) banner("");
      refresh().catch(function (error) { banner(L.errorText(error)); }).then(render).then(syncSession);
      readClock();
    };
    ws.onclose = function () {
      setConnection("closed");
      retryTimer = setTimeout(connect, L.reconnectDelay(failures)); // 1→2→4→8→15초(상한). 연결되면 처음부터
      failures += 1;
    };
    ws.onmessage = function (message) {
      var event;
      try { event = JSON.parse(message.data); } catch (error) { return; }
      if (!event || !event.data) return;
      if (L.needsSessionSync(event)) syncSession();
      followVoiceDepart(event);
      if (event.type === "turn.state") { talk.turnState(event.data); return; }
      if (event.type === "mode.changed" && event.data.session) ui.mate = F.mateForMode(event.data.session.mode);
      // 시계 주입(kind=clock) 뒤 서버가 같은 버전의 확정 코스를 새 시각으로 다시 보낸다: 시연 시계도 다시 읽어
      // 상단 시각과 코스의 귀가 예정(예: S10 17:20)이 함께 바뀌게 한다(시각은 서버 값만 쓴다).
      if (event.type === "itinerary.updated" && state.trip && event.data.trip_id === state.trip.id) { if(!Ride.reacting()) talk.stopSpeech(); readClock(); }
      if (!L.applyEvent(state, event)) {
        if (event.type === "mode.changed" && event.data.announce) {
          talk.announce(event.data.announce, "announce-mode-" + event.data.session.mode_version);
        }
        return;
      }
      if (event.type === "candidates.ready") {
        // 세 답이 모이면 서버가 바로 추천한다. 목록을 받으면 후보 화면으로 간다(주제는 처음부터).
        state.selected = [];
        ui.page = 0;
        ui.tab = "pick";
        if (ui.view === "plan" && ui.planHold) ui.planReady = true; // 버튼으로 채운 조건: 요약을 보고 [추천 코스 보기]로 넘어간다
        else if (["home", "setup", "plan"].indexOf(ui.view) >= 0) ui.view = "places";
      } else if (event.type === "proposal.open") {
        ui.view = "review";
        // 새 카페 안이면 앞 카페 기록을 지워 제안 카드부터(대기 변동 알림을 실은 안만 이어 간다, F.restOpened)
        ui.rest = F.restOpened(ui.rest, event.data.proposal, event.data.announce);
        if (event.data.announce) talk.announce(event.data.announce, "announce-" + event.data.proposal.id);
      } else if (event.type === "proposal.resolved" && event.data.trip_id === (state.trip && state.trip.id)) {
        var restClosed = !!ui.rest && ui.rest.proposalId === event.data.proposal_id;
        if (event.data.status === "approved") { ui.view = "course"; if (restClosed) ui.rest = null; }
        // 카페 안의 거절(말 "다음에 갈게요")은 장소 화면이 아니라 남겨 둠·직행 확인 화면에 머문다(S12)
        else if (event.data.status === "rejected" && ui.view === "review" && !state.proposals.length && !restClosed) ui.view = state.itinerary ? "course" : "places";
      }
      render();
    };
  }

  // --- 시작 ----------------------------------------------------------------

  function loadPhotos() {
    function list(path) {
      return fetch(path, { cache: "no-store" }).then(function (r) { return r.ok ? r.text() : ""; }).then(F.photoFiles, function () { return []; });
    }
    // 폴더 목록을 먼저 읽는다(없는 index.json을 먼저 부르면 404가 콘솔에 남았다). 목록을 못 읽을 때만 index.json을 쓴다.
    list("assets/places/").then(function (files) {
      return files.length ? files : list("assets/places/index.json");
    }).then(function (files) {
      ui.photos = files;
      render();
    });
  }

  function start() {
    var bridge = window.mateBridge;
    talk = makeTalk();
    window.addEventListener("mate:bridge", function (e) {
      var event = e.detail;
      if (!canSendWords() && /^(stt_partial|stt_final|mate:wake)$/.test(event.name)) return;
      if (event.name === "error" && event.error_code === "STT_EMPTY" && ui.quietClose) { // 자동 듣기 7초: 말이 없으면 조용히 닫는다
        ui.quietClose = false; ui.autoPending = false; ui.listening = false; ui.partial = ""; autoListen.ended(); render(); return;
      }
      if (event.name === "stt_partial") { ui.partial = event.text; renderChrome(); return; }
      if (event.name === "stt_final") { ui.partial = ""; ui.listening = nativeBridge ? ui.listening : false; autoListen.ended(); }
      if (event.name === "error" && /^(MIC_DENIED|STT_)/.test(event.error_code)) { ui.listening = false; ui.autoPending = false; ui.partial = ""; autoListen.ended(); }
      talk.bridgeEvent(event);
      // 질문을 다 읽었으면(tts_done) 자동 듣기를 켠다: 음성으로 시작한 준비 질문, 또는 주행 화면 질문(스위치).
      if (event.name === "tts_done") autoListen.ttsDone(event.turn_id);
      renderChrome();
    });
    window.addEventListener("mate:laptop", function (e) {
      if (e.detail.listening && ui.autoPending) { ui.autoPending = false; ui.listening = true; render(); return; } // 자동 듣기: 담기가 실제로 시작된 때
      if (!e.detail.listening) ui.autoPending = false;
      if (ui.listening && !e.detail.listening) { ui.listening = false; autoListen.ended(); render(); }
    });

    // 시제품 틀의 아이콘(data-icon)과 차량 조작(온도·열선·음악은 화면 안에서만 바뀐다)
    root.querySelectorAll("[data-icon]").forEach(function (node) { node.prepend(icon(node.dataset.icon)); });
    $("restart").prepend(icon("rotate-ccw"));
    $("avatar").textContent = USER.slice(0, 2);
    $("avatar").setAttribute("aria-label", "운전자 프로필 " + USER);
    $("voiceStop").replaceChildren(icon("x"));
    var longPressed = false, pressTimer = null;
    $("mic").onclick = $("driveMic").onclick = toggleMic;
    // B18: 주행 중 메이트를 길게(0.7초) 누르면 안내를 멈추거나 다시 켠다. 기존 [안내 멈춤] 버튼은 그대로 둔다(잘못 눌러도 되돌릴 수 있게).
    $("bot").onclick = function () { if (longPressed) { longPressed = false; return; } toggleMic(); };
    $("bot").onpointerdown = function () {
      longPressed = false;
      clearTimeout(pressTimer);
      if (!moving()) return;
      pressTimer = setTimeout(function () { longPressed = true; $("sound").onclick(); }, 700);
    };
    ["onpointerup", "onpointerleave", "onpointercancel"].forEach(function (name) { $("bot")[name] = function () { clearTimeout(pressTimer); }; });
    $("drivePause").onclick = function () { $("sound").onclick(); };
    $("driveEnd").onclick = confirmEndTrip;
    var car = { temp: 22, seat: 0, playing: false };
    function paintCar() {
      $("temp").textContent = $("tempStill").textContent = car.temp.toFixed(1) + "°";
      $("seatState").textContent = car.seat ? car.seat + "단" : "꺼짐";
      $("seat").setAttribute("aria-label", "열선 시트 " + $("seatState").textContent);
      $("seat").setAttribute("aria-pressed", String(car.seat > 0));
      $("trackState").textContent = "드라이브 믹스 · " + (car.playing ? "재생 중" : "재생 대기");
      $("trackPlay").replaceChildren(icon(car.playing ? "pause" : "play"));
      $("trackPlay").setAttribute("aria-label", car.playing ? "음악 일시정지" : "음악 재생");
    }
    $("tempDown").onclick = function () { car.temp = Math.max(16, car.temp - 0.5); paintCar(); };
    $("tempUp").onclick = function () { car.temp = Math.min(30, car.temp + 0.5); paintCar(); };
    $("seat").onclick = function () { car.seat = (car.seat + 1) % 4; paintCar(); };
    $("trackPlay").onclick = function () { car.playing = !car.playing; paintCar(); };
    paintCar();
    root.querySelectorAll("[data-rail]").forEach(function (b) {
      b.onclick = function () { chooseRail(b.dataset.rail); };
    });
    $("voiceStop").onclick = function () { bridge.stopListening(); };
    $("back").replaceChildren(icon("arrow-left"), h("span", {}, "되돌아가기"));
    $("back").onclick = function () {
      if (moving()) { banner(F.DRIVE_HOME_NOTICE); go("home"); return; } // 안내 상태·여행은 그대로 둔다
      go(F.backTarget(ui.view) || "mates");
    };
    $("restart").onclick = function () {
      var warning = F.restartWarning(active(), !!state.itineraryVersion);
      if (warning) askConfirm({ key: "restart", title: warning, yes: "처음부터 다시", no: "취소", run: restart });
      else restart();
    };
    $("bannerClose").onclick = function () { notice.hide(); };
    // 시연 조작 키: 마무리·S14 화면에서 E = S15 엔딩(한글 입력 중이면 code "KeyE", 글 입력 칸에 쓰는 중에는 받지 않는다).
    document.addEventListener("keydown", function (e) {
      if (F.endingKey(e, ui.view)) showEnding();
    });
    $("sound").onclick = function () {
      ui.sound = !ui.sound;
      if (!ui.sound) talk.stopSpeech();
      renderChrome();
      save();
    };
    root.querySelectorAll(".gm-themes [data-theme]").forEach(function (b) {
      b.onclick = function () { ui.theme = b.dataset.theme; render(); }; // 지도 색도 테마를 따른다
    });
    $("say").onsubmit = function (e) {
      e.preventDefault();
      if (!canSendWords()) return; // 버튼으로만 쓰는 중: 입력을 지우지도 않는다
      var text = $("text").value.trim();
      if (!text) return;
      $("text").value = "";
      sendText(text);
    };
    $("sttMode").textContent = nativeBridge ? "음성: 앱 브리지" : (STT_SERVER ? "음성 인식: 서버 STT" : "음성 인식: 브라우저") +
      (window.laptopBridge && window.laptopBridge.audioWake ? " · 블루투스 깨우기 " + window.laptopBridge.audioWake : "");

    $("consentTitle").textContent = L.CONSENT_TEXT.title;
    $("consentNotice").textContent = L.CONSENT_TEXT.notice;
    $("consentMore").textContent = L.CONSENT_TEXT.more;
    L.CONSENT_TEXT.details.forEach(function (item) { $("consentDetails").append(h("dt", {}, item[0]), h("dd", {}, item[1])); });
    $("agree").textContent = L.CONSENT_TEXT.agree;
    $("decline").textContent = L.CONSENT_TEXT.decline;
    $("agree").onclick = function () { consent = "agreed"; L.writeConsent(consentStorage(), consent); render(); };
    $("decline").onclick = function () {
      consent = "declined";
      L.writeConsent(consentStorage(), consent);
      if (ui.listening) bridge.stopListening();
      ui.listening = false;
      render();
    };

    if (window.ResizeObserver) new ResizeObserver(fitStage).observe(root.querySelector(".ltm-stage"));
    window.addEventListener("resize", fitStage);
    fitStage();
    tickClock();
    setInterval(tickClock, 15000);
    setInterval(function () { if (expireQuestion()) render(); }, 1000);
    requestAnimationFrame(strandLoop);
    render();
    connect();
    loadPhotos();
    loadMap();
  }

  // 시연 조작용 진입 함수(화면 밖 콘솔·다음 작업의 장면 연결에서 부른다).
  window.MateTravel = { showEnding: function () { if (talk) showEnding(); } };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
