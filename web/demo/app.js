/* 시연용 화면: DOM, REST, WebSocket, 브리지 연결. 규칙은 logic.js, 대화 턴은 talk.js. */
(function () {
  "use strict";

  var L = window.MateLogic;
  var X = window.MateExplain;
  var HTTP_TIMEOUT_MS = 8000; // 서버 REST 계산 제한(1~3초)보다 길게

  function $(id) { return document.getElementById(id); }

  /** 글은 모두 textContent로 넣는다(서버·음성에서 온 글을 HTML로 해석하지 않는다). */
  function h(tag, attrs) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (key) {
      var value = attrs[key];
      if (value === null || value === undefined || value === false) return;
      if (key === "onclick" || key === "oninput") node[key] = value;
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

  // crypto.randomUUID는 http://10.0.2.2 같은 주소(보안 컨텍스트 아님)에는 없다.
  function uuid() {
    var b = crypto.getRandomValues(new Uint8Array(16));
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    var x = Array.from(b, function (n) { return (n + 256).toString(16).slice(1); }).join("");
    return x.slice(0, 8) + "-" + x.slice(8, 12) + "-" + x.slice(12, 16) + "-" + x.slice(16, 20) + "-" + x.slice(20);
  }

  function apiBase() {
    var fallback = "http://127.0.0.1:8000";
    var given = new URLSearchParams(location.search).get("api");
    if (!given) return fallback;
    try {
      var url = new URL(given);
      if (url.protocol === "http:" || url.protocol === "https:") return url.href.replace(/\/+$/, "");
    } catch (error) { /* 아래 기본값 */ }
    return fallback;
  }

  var API = apiBase();
  var STORE_KEY = "mate-demo:" + API;

  function load() {
    try { return JSON.parse(sessionStorage.getItem(STORE_KEY)) || {}; } catch (error) { return {}; }
  }

  var saved = load();
  // 앱에서 '뒤로'를 누르면 화면이 없어져 sessionStorage가 사라진다. 끝내야 할 여행 ID만 따로 남겨 다음에 끝낸다.
  var OPEN_KEY = STORE_KEY + ":open";
  if (!window.fakeBridge && window.mateBridge && !saved.sessionId) {
    try { saved.unended = JSON.parse(localStorage.getItem(OPEN_KEY)) || []; } catch (error) { saved.unended = []; }
  }
  var sessionId = saved.sessionId || uuid();
  var state = Object.assign(L.emptyState(), saved.state || {});
  var log = saved.log || [];
  var requestIds = saved.requestIds || {}; // 답을 못 받은 요청은 같은 request_id로 다시 보낸다
  var ui = {
    tab: saved.tab || "conditions",
    question: saved.question || null,  // 직전 질문(PendingQuestion)
    destChoices: null,                 // REST 목적지 보기 질문
    shownProposalId: saved.shownProposalId || null,
    partial: "",
    listening: false,
    busy: false,
    failed: false,
    conn: "connecting",
    drafts: {},
    injectNote: "",
    events: null,                      // 상황을 넣는 동안 받은 WS 이벤트
  };

  var talk;
  var unended = saved.unended || []; // 앞 참가자의 여행 중 아직 끝내지 못한 것
  var ending = false;
  var leaving = false; // 저장을 비우고 새로 여는 중
  // OpenAI 전송 동의: null(고르기 전) | "agreed" | "declined". 저장하지 않아 새로 고치면 다시 묻는다.
  var consent = null;

  function canSendWords() { return L.canSendWords(consent); }

  // 앱(네이티브 브리지)인가. 가짜 브리지는 진짜가 없을 때만 설치되며 window.fakeBridge를 함께 남긴다(fake-bridge.js).
  var nativeBridge = !window.fakeBridge && !!window.mateBridge;
  var sttRetryAt = 0;

  function save() {
    if (leaving) return; // 늦게 온 응답이 비운 기록을 되살리지 않게
    try {
      sessionStorage.setItem(STORE_KEY, JSON.stringify({
        unended: unended,
        sessionId: sessionId, state: state, log: log.slice(-30), requestIds: requestIds, tab: ui.tab,
        question: ui.question, shownProposalId: ui.shownProposalId,
        pendingTurnId: talk && talk.state.pendingTurnId,
      }));
      if (nativeBridge) {
        localStorage.setItem(OPEN_KEY, JSON.stringify(L.freshRecord({ state: state, unended: unended }).unended));
      }
    } catch (error) { /* 저장 못 해도 화면은 계속 쓴다 */ }
  }

  function say(who, text) {
    if (!text) return;
    log.push({ who: who, text: text });
    if (log.length > 30) log.shift();
    renderTalk();
    save();
  }

  function banner(text, kind) {
    var node = $("banner");
    node.hidden = !text;
    node.textContent = text || "";
    node.dataset.kind = kind || "error";
  }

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

  /** 버튼 하나의 동작: 겹쳐 누르기를 막고, 실패는 쉬운 말로 알린다. */
  function act(work) {
    if (ui.busy) return;
    ui.busy = true;
    ui.failed = false;
    banner("");
    render();
    work().catch(function (error) {
      return recover(error);
    }).finally(release);
  }

  function release() {
    ui.busy = false;
    render();
    runSync(); // 요청 중에 온 세션 변화
  }

  function recover(error) {
    if (!error || !error.code) {
      console.error(error);
      error = { code: "UNEXPECTED" };
    }
    ui.failed = true;
    banner(L.errorText(error));
    if (error.code === "STALE_VERSION" || error.code === "PROPOSAL_NOT_OPEN" || error.code === "NOT_FOUND") {
      return refresh().catch(function () {});
    }
    return null;
  }

  /** 서버에서 다시 읽을 수 있는 것은 조건 원장뿐이다(여행·후보·일정 조회 API는 없다). */
  function refresh() {
    if (!state.trip || state.trip.status !== "active") return Promise.resolve();
    var tripId = state.trip.id;
    return http("GET", "/v1/trips/" + encodeURIComponent(tripId) + "/conditions").then(function (ledger) {
      if (L.applyLedger(state, ledger)) render();
    }, function (error) {
      if (error.code === "NOT_FOUND" && state.trip && state.trip.id === tripId) return forgetTrip();
      throw error;
    });
  }

  function forgetTrip() {
    state = L.emptyState();
    ui.question = ui.destChoices = null;
    banner("서버가 다시 시작돼 여행 기록이 없어요. 여행을 새로 시작해 주세요.");
    render();
  }

  function tripPath(suffix) {
    return "/v1/trips/" + encodeURIComponent(state.trip.id) + suffix;
  }

  /** 새 여행을 화면에 연다(버튼으로 시작했거나 서버에서 이미 시작됐다). */
  function openTrip(tripId, ledger) {
    state = L.emptyState();
    state.trip = { id: tripId, status: "active" };
    state.ledger = ledger;
    ui.tab = "conditions";
    ui.question = ui.destChoices = null;
    ui.injectNote = "";
    say("system", "여행을 시작했어요.");
  }

  function startTrip() {
    act(function () {
      return mutate("POST", "/v1/trips", { session_id: sessionId }).then(function (trip) {
        openTrip(trip.id, { trip_id: trip.id, version: trip.condition_version, conditions: [] });
      }, function (error) {
        // 이 세션의 여행을 화면이 잃었다(저장이 지워짐). 진행 중 여행 조회 API가 없어 새 세션으로 시작한다.
        if (error.code === "INVALID_STATE") {
          sessionId = uuid();
          connect();
          say("system", "이전 여행을 이어 볼 수 없어 새 연결로 바꿨어요. 여행 시작을 다시 눌러 주세요.");
          return;
        }
        throw error;
      });
    });
  }

  function patchConditions(sets, removes) {
    return mutate("PATCH", tripPath("/conditions"), {
      base_version: state.ledger.version, set: sets, remove: removes || [],
    }).then(function (ledger) { L.applyLedger(state, ledger); });
  }

  function condition(key) {
    return state.ledger && state.ledger.conditions.filter(function (c) { return c.key === key; })[0];
  }

  function timeInput(key, value, margin) {
    return { key: key, value: value, scope: "trip", source: "touch", margin_min: margin };
  }

  function saveTime(key) {
    var value = ui.drafts[key];
    if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(value || "")) {
      banner(L.conditionLabel(key) + "을 시:분으로 골라 주세요.");
      return;
    }
    var current = condition(key);
    act(function () {
      var margin = current && current.margin_min !== undefined ? current.margin_min : null;
      return patchConditions([timeInput(key, value, margin)]).then(function () { delete ui.drafts[key]; });
    });
  }

  function saveMargin(minutes) {
    var sets = ["arrive_by", "return_by"].map(condition).filter(Boolean).map(function (c) {
      return timeInput(c.key, c.value, minutes);
    });
    if (sets.length) act(function () { return patchConditions(sets); });
  }

  /** target: {query} 또는 {place_id}. 저장됐는지는 응답이 아니라 조건 원장으로 확인한다. */
  function setDestination(target) {
    if (target.query !== undefined && !L.canSendDestination(consent)) return; // 고르기 전에는 쓴 글이 나가지 않는다
    act(function () {
      return mutate("POST", tripPath("/destination"),
        Object.assign({ base_version: state.ledger.version }, target)).then(function (result) {
        ui.destChoices = null;
        if (result.status === "choose" && result.question) {
          ui.destChoices = result.question;
          return null;
        }
        if (result.status === "not_found") {
          banner("그 이름의 장소를 찾지 못했어요. 다른 말로 입력해 주세요.");
          return null;
        }
        return refresh().then(function () {
          var stored = condition("destination");
          var value = stored && stored.value;
          if (value && (target.place_id ? value.place_id === target.place_id : value.query === target.query)) {
            delete ui.drafts.destination;
          } else {
            banner("서버가 아직 목적지를 저장하지 않아요. 조건에는 반영되지 않았어요.", "info");
          }
        });
      });
    });
  }

  function recommend() {
    act(function () {
      var sent;
      return mutate("POST", tripPath("/recommend"), { base_version: state.ledger.version }, function (id) {
        L.noteRequest(state, (sent = id));
      }).then(function (list) {
        L.applyCandidates(state, list, sent);
        state.selected = [];
        ui.tab = "places";
      });
    });
  }

  function makeCourse() {
    act(function () {
      return mutate("POST", "/v1/itineraries", {
        trip_id: state.trip.id, candidate_ids: state.selected, list_version: state.list.list_version,
      }).then(function (result) {
        L.applyProposal(state, result.proposal);
        ui.tab = "course";
      }, function (error) {
        // 같은 목록 버전이 돌아오면 추천을 다시 받아야 한다는 뜻이다(BRIDGE.md).
        if (error.code === "STALE_VERSION") state.listOutdated = true;
        throw error;
      });
    });
  }

  function decide(proposal, decision) {
    ui.injectNote = "";
    act(function () {
      return mutate("POST", "/v1/proposals/" + encodeURIComponent(proposal.id) + "/decision", {
        base_version: state.itineraryVersion, decision: decision, input_mode: "touch",
      }).then(function (result) {
        if (decision === "hold") {
          state.held.push(proposal.id);
          say("system", "변경안을 나중에 정하기로 했어요.");
        } else {
          L.applyItinerary(state, result.itinerary);
          L.closeProposal(state, proposal.id);
          say("system", decision === "approve" ? "코스를 확정했어요." : "변경안을 거절했어요.");
          ui.tab = "course";
        }
      }, function (error) {
        if (error.code === "PROPOSAL_NOT_OPEN") L.closeProposal(state, proposal.id);
        if (error.code === "STALE_VERSION") L.noteItineraryVersion(state, error.current_version);
        throw error;
      });
    });
  }

  function revert() {
    act(function () {
      return mutate("POST", tripPath("/revert"), { base_version: state.itineraryVersion }).then(function (result) {
        L.applyProposal(state, result.proposal);
      }, function (error) {
        if (error.code === "STALE_VERSION") L.noteItineraryVersion(state, error.current_version);
        throw error;
      });
    });
  }

  function showSummary(summary) {
    state.summary = summary;
    state.trip.status = summary.trip.status;
    state.proposals = [];
    ui.question = ui.destChoices = null;
    ui.injectNote = "";
    say("system", "여행을 마쳤어요.");
  }

  function endTrip() {
    act(function () {
      return mutate("POST", tripPath("/end"), {}).then(function (summary) {
        talk.stopSpeech();
        showSummary(summary);
      });
    });
  }

  // --- 말로 바꾼 모드·여행 따라가기 ------------------------------------------

  var syncWanted = false;

  function syncSession() {
    syncWanted = true;
    runSync();
  }

  /** 버튼 요청 중에는 미룬다: 그 요청의 응답이 같은 변화를 반영한다. 읽는 동안에는 버튼을 막는다.
   * act와 달리 떠 있는 안내는 지우지 않는다. */
  function runSync() {
    if (!syncWanted || ui.busy || leaving) return;
    syncWanted = false;
    ui.busy = true;
    render();
    followSession().catch(function (error) { banner(L.errorText(error)); }).finally(release);
  }

  function followSession() {
    return http("GET", "/v1/sessions/" + encodeURIComponent(sessionId)).then(function (session) {
      var change = L.tripChange(state, session);
      if (change === "started") {
        var id = session.active_trip_id;
        return http("GET", "/v1/trips/" + encodeURIComponent(id) + "/conditions").then(function (ledger) {
          openTrip(id, ledger);
          ui.question = L.knownQuestion(session.pending_question); // 말로 시작하면 서버가 "어디로 가세요?"를 걸어 둔다
        });
      }
      if (change !== "ended") return null;
      // 끝난 여행의 종료는 처음 요약을 다시 돌려준다. 읽고 있는 응답("여행을 마칠게요")은 멈추지 않는다.
      return mutate("POST", tripPath("/end"), {}).then(showSummary, function (error) {
        if (error.code !== "NOT_FOUND") throw error;
        forgetTrip();
      });
    });
  }

  function situationValues() {
    var returnBy = condition("return_by");
    var values = L.situationDefaults(state.itinerary, returnBy && returnBy.value);
    if (ui.drafts.rainStart !== undefined) values.start = ui.drafts.rainStart;
    if (ui.drafts.rainEnd !== undefined) values.end = ui.drafts.rainEnd;
    if (ui.drafts.delay !== undefined) values.minutes = ui.drafts.delay;
    return values;
  }

  function situationLabel(kind) {
    return L.situationButton(kind, L.situationParams(kind, situationValues()));
  }

  /** 이 요청의 변경안이 오면 바로, 아니면 잠깐 기다린 뒤 넘어간다(변경안이 없으면 이벤트가 더 오지 않는다). */
  function awaitProposal(requestId) {
    var until = Date.now() + 1500;
    return new Promise(function (resolve) {
      (function check() {
        var came = ui.events.some(function (e) { return e.type === "proposal.open" && e.request_id === requestId; });
        if (came || Date.now() >= until) resolve(); else setTimeout(check, 100);
      })();
    });
  }

  function inject(kind) {
    var params = L.situationParams(kind, situationValues());
    if (!params) {
      banner(kind === "rain" ? "비 시간대를 시작이 끝보다 이르게 골라 주세요." : "지연은 1~1440 사이의 정수(분)로 적어 주세요.");
      return;
    }
    if (ui.conn !== "open") { banner("서버와 연결이 끊겨 결과를 받을 수 없어요. 다시 연결한 뒤 눌러 주세요."); return; }
    act(function () {
      ui.events = [];
      ui.injectNote = "";
      return mutate("POST", "/v1/demo/inject", { kind: kind, params: params, simulated: true }).then(function (result) {
        return awaitProposal(result.request_id).then(function () {
          state.situationVersion = state.itineraryVersion; // WS 알림을 놓쳐도 옛 판정으로 본다
          if (state.itineraryVersion) L.markSituation(state);
          ui.injectNote = L.situationResult(result, ui.events);
          say("system", ui.injectNote);
        });
      }, function (error) {
        if (state.itineraryVersion && L.situationMayHaveApplied(error.code)) L.markSituation(state);
        if (error.code !== "VALIDATION_ERROR" || !error.message) throw error;
        ui.failed = true;
        banner("서버가 상황을 받지 않았어요: " + error.message); // 여행이 여러 개일 때 등 까닭이 여러 가지다
      }).finally(function () { ui.events = null; });
    });
  }

  // --- 화면 그리기 ----------------------------------------------------------

  function button(label, onclick, options) {
    var o = options || {};
    return h("button", {
      type: "button", class: "btn" + (o.primary ? " btn-primary" : ""), onclick: onclick,
      disabled: ui.busy || o.disabled, "aria-pressed": o.pressed,
    }, label);
  }

  /** before: 상황을 넣기 전의 판정. '충족'은 점선으로 낮추고 그 사실을 붙인다. */
  function checkList(checks, before) {
    if (!checks || !checks.length) return h("p", { class: "note" }, "조건 판정: 확인 불가");
    return h("div", { class: "conds" }, checks.map(function (c) {
      var short = (c.flags || []).indexOf("margin_short") >= 0 ? " (여유 부족)" : "";
      var old = before && c.state === "met";
      return h("span", { class: "cond", "data-cond": old ? "unknown" : c.state, title: c.evidence },
        L.conditionLabel(c.key) + " " + (L.CHECK_STATE[c.state] || "확인 불가") + short + (old ? " (상황 넣기 전)" : ""));
    }));
  }

  function exampleBadge(show) {
    return show ? h("span", { class: "badge badge-warn" }, "서버 예시 데이터") : null;
  }

  function placeName(placeId) {
    return state.names[placeId] || L.UNKNOWN_NAME;
  }

  function conditionText(c) {
    if (!c) return "정하지 않음";
    if (c.stated_unlimited) return "제한 없음";
    if (c.key === "destination") return (c.value && c.value.name) || L.UNKNOWN_NAME;
    return X.valueText(c);
  }

  /** 조건 버튼: 시각 저장과 같은 PATCH를 쓴다. 켜진 것을 다시 누르면 지운다. */
  function toggleCondition(key, value) {
    var change = X.conditionToggle(state.ledger.conditions, key, value);
    act(function () { return patchConditions(change.set, change.remove); });
  }

  function choiceRow(label, buttons, now) {
    return h("div", { class: "field" }, h("span", {}, label), h("div", { class: "row" }, buttons), h("span", {}),
      h("p", { class: "field-value" }, "지금: " + conditionText(now)));
  }

  function confirmList(items) {
    var lines = X.toConfirm(items, state.ledger ? state.ledger.conditions : []);
    return lines.length ? h("div", { class: "confirm" }, h("h3", {}, "직접 확인할 것"),
      h("ul", {}, lines.map(function (line) { return h("li", {}, line); }))) : null;
  }

  function field(key, label, inputAttrs, buttonLabel, onSave) {
    var id = "field-" + key;
    var input = h("input", Object.assign({
      id: id, value: ui.drafts[key] || "",
      oninput: function (e) { ui.drafts[key] = e.target.value; },
    }, inputAttrs));
    input.onkeydown = function (e) { if (e.key === "Enter") onSave(); };
    return h("div", { class: "field" },
      h("label", { for: id }, label), input, button(buttonLabel, onSave),
      h("p", { class: "field-value" }, "지금: " + conditionText(condition(key))));
  }

  /** 값 하나를 고르는 조건. 다시 누르면 지운다. */
  function pickRow(label, key, choices) {
    var now = condition(key);
    return choiceRow(label, choices.map(function (c) {
      return button(c[1], function () { toggleCondition(key, c[0]); }, { pressed: String(!!now && now.value === c[0]) });
    }), now);
  }

  function viewConditions() {
    var times = ["arrive_by", "return_by"].map(condition).filter(Boolean);
    var margins = times.map(function (c) { return c.margin_min; });
    var margin = margins.length && margins.every(function (m) { return m === margins[0]; }) ? margins[0] : undefined;
    var choices = ui.destChoices && (ui.destChoices.choices || []);
    var rain = condition("weather");
    return [
      field("destination", "목적지", { maxlength: 50, placeholder: "예: 양평" }, "정하기", function () {
        var query = (ui.drafts.destination || "").trim();
        if (!query) { banner("목적지를 입력해 주세요."); return; }
        setDestination({ query: query });
      }),
      choices ? h("div", { class: "row" }, choices.map(function (c) {
        return button(c.label, function () { setDestination({ place_id: c.value }); });
      })) : null,
      field("arrive_by", "도착 시각", { type: "time" }, "저장", function () { saveTime("arrive_by"); }),
      field("return_by", "귀가 시각", { type: "time" }, "저장", function () { saveTime("return_by"); }),
      pickRow("동행", "companions", X.COMPANIONS),
      pickRow("분위기", "mood", X.MOODS),
      choiceRow("날씨", [button("비 피하기", function () { toggleCondition("weather", X.AVOID_RAIN); },
        { pressed: String(!!rain && X.avoidsRain(rain.value)) })], rain),
      h("div", { class: "field" },
        h("span", {}, "여유"),
        h("div", { class: "row" }, [10, 20, 30].map(function (m) {
          return button(m + "분", function () { saveMargin(m); }, { pressed: String(margin === m), disabled: !times.length });
        })),
        h("span", {}),
        h("p", { class: "field-value" }, !times.length ? "도착·귀가 시각을 저장하면 고를 수 있어요."
          : "지금: " + times.map(function (c) {
            return L.conditionLabel(c.key) + " " + (typeof c.margin_min === "number" ? c.margin_min + "분" : "지정 안 함");
          }).join(", "))),
    ];
  }

  function candidateCard(c) {
    var order = state.selected.indexOf(c.id);
    var place = c.place;
    var source = place && L.SOURCE_LABEL[place.data_source];
    var destination = condition("destination");
    var example = L.isExampleId(c.place_id) || c.checks.some(function (x) { return x.data_source === "stub"; });
    // 조건이 바뀐 옛 목록에는 지금 조건의 시각을 붙일 수 없어 이유를 말하지 않는다.
    var why = L.listIsCurrent(state) ? X.reason(c, state.ledger.conditions) : { good: "", bad: "" };
    return h("button", {
      type: "button", class: "place", "aria-pressed": String(order >= 0),
      onclick: function () {
        if (order >= 0) state.selected.splice(order, 1); else state.selected.push(c.id);
        render();
      },
    },
      h("span", { class: "row" },
        h("span", { class: "badge" }, order >= 0 ? "고름 " + (order + 1) : c.rank + "순위"),
        h("span", { class: "badge" }, L.ORIGIN_LABEL[c.origin] || "추천"), exampleBadge(example)),
      h("span", { class: "place-name" }, (place && place.name) || L.UNKNOWN_NAME),
      why.good ? h("span", { class: "why" }, why.good) : null,
      why.bad ? h("span", { class: "why why-bad" }, why.bad) : null,
      h("span", { class: "place-meta" }, "이동 시간 " + L.minutesText(c.travel_min) +
        (typeof c.detour_min === "number" || destination ? " · 돌아가는 시간 " + L.minutesText(c.detour_min) : "")),
      L.listBeforeSituation(state) ? null : checkList(c.checks), // 상황 전의 판정은 지금 사실이 아니다
      h("span", { class: "place-src" },
        "출처: " + (source ? source + (place.as_of ? " (" + place.as_of + " 기준)" : "") : "확인 불가")));
  }

  function viewPlaces() {
    if (!state.list) return [h("p", { class: "empty" }, "아직 후보가 없어요. 추천 받기를 눌러 주세요.")];
    return [
      L.listIsCurrent(state) ? null
        : h("p", { class: "banner", "data-kind": "info" }, L.listBeforeSituation(state)
          ? "상황이 바뀌었을 수 있어 이 목록은 옛 것이에요. 추천을 다시 받아 주세요."
          : "조건이 바뀌어 이 목록은 옛 것이에요. 추천을 다시 받아 주세요."),
      state.list.candidates.length === 0 ? h("p", { class: "empty" }, "조건에 맞는 곳이 없어요.")
        : h("div", { class: "places" }, state.list.candidates.map(candidateCard)),
      L.listIsCurrent(state) ? confirmList([].concat.apply([], state.list.candidates.map(function (c) {
        return c.checks.map(function (check) { return { name: c.place && c.place.name, check: check }; });
      }))) : null,
      state.list.shortage && state.list.candidates.length ? h("p", { class: "note" }, "조건에 맞는 곳이 5곳보다 적어요.") : null,
    ];
  }

  function stopList(itinerary, draft, mark) {
    var stops = itinerary.stops.map(function (stop, index) {
      return h("li", {},
        h("span", { class: "node" }, index + 1),
        h("div", {},
          h("p", { class: "stop-name" }, placeName(stop.place_id), mark && mark(stop.place_id)),
          h("p", { class: "stop-time" }, "도착 " + L.clockText(stop.arrive) + " · 출발 " + L.clockText(stop.depart))));
    });
    stops.push(h("li", {}, h("span", { class: "node" }, "집"),
      h("div", {}, h("p", { class: "stop-name" }, "귀가"),
        h("p", { class: "stop-time" }, L.clockText(itinerary.return_eta)))));
    return h("ol", { class: "timeline", "data-draft": String(draft) }, stops);
  }

  function isExampleItinerary(itinerary) {
    return itinerary.stops.some(function (s) { return L.isExampleId(s.place_id); });
  }

  function viewProposal(p) {
    var now = state.itinerary;
    var ids = function (it) { return it.stops.map(function (s) { return s.place_id; }); };
    var tag = function (other, text) {
      return function (placeId) {
        return other && ids(other).indexOf(placeId) < 0 ? h("span", { class: "tag" }, text) : null;
      };
    };
    return [h("article", { class: "proposal" },
      h("div", { class: "row" },
        h("h2", {}, "승인 대기 · " + (L.TRIGGER_LABEL[p.trigger] || "변경안")),
        exampleBadge(isExampleItinerary(p.proposed))),
      h("p", { class: "impact" }, X.impact(p, now, state.names)),
      h("p", { class: "keep" }, state.itineraryVersion
        ? "승인하기 전에는 확정 코스(v" + state.itineraryVersion + ")는 그대로예요."
        : "승인하기 전에는 아무것도 확정되지 않아요."),
      h("div", { class: "compare" },
        now ? h("div", {}, h("h3", {}, "지금 (v" + now.version + ")"), stopList(now, false, tag(p.proposed, "빠짐"))) : null,
        h("div", {}, h("h3", {}, "바뀌면 (v" + p.proposed.version + ")"), stopList(p.proposed, true, tag(now, "새로")))),
      h("h3", {}, "위반"),
      p.violations.length ? checkList(p.violations) : h("p", { class: "note" }, "서버가 알린 위반이 없어요."),
      h("h3", {}, "조건 판정"),
      checkList(p.proposed.checks),
      confirmList(X.courseItems(p.proposed.checks, state.names)))];
  }

  function viewCourse() {
    var held = state.proposals.filter(function (p) { return state.held.indexOf(p.id) >= 0; });
    var parts = [];
    if (held.length) {
      parts.push(h("div", { class: "row proposal" }, h("span", {}, "나중에 정할 변경안 " + held.length + "개"),
        button("다시 보기", function () {
          state.held = [];
          state.frontId = held[held.length - 1].id;
          render();
        })));
    }
    if (state.itinerary) {
      parts.push(h("div", { class: "row" }, h("h2", {}, "확정 코스 v" + state.itinerary.version),
        exampleBadge(isExampleItinerary(state.itinerary))));
      var before = L.checksBeforeSituation(state);
      if (before) {
        parts.push(h("p", { class: "banner", "data-kind": "info" },
          "상황을 넣은 뒤 코스는 바뀌지 않았어요. 코스의 판정은 상황을 넣기 전의 값이에요."));
      }
      parts.push(stopList(state.itinerary, false));
      parts.push(checkList(state.itinerary.checks, before));
      if (state.ledger && state.itinerary.condition_version !== state.ledger.version) {
        parts.push(h("p", { class: "note" }, "코스를 짠 뒤 조건이 바뀌었어요. 위 판정은 바뀌기 전 조건이에요."));
      }
      parts.push(confirmList(X.courseItems(state.itinerary.checks, state.names)));
    } else if (state.itineraryVersion) {
      parts.push(h("p", { class: "empty" }, "확정 코스(v" + state.itineraryVersion +
        ")가 있지만, 서버에 일정을 다시 읽는 API가 없어 내용을 보여 줄 수 없어요."));
    } else {
      parts.push(h("p", { class: "empty" }, "확정한 코스가 없어요. 후보에서 장소를 골라 코스를 짜 주세요."));
    }
    return parts.filter(Boolean);
  }

  function viewSituation() {
    var values = situationValues();
    // 다시 그리면 누르는 중인 버튼이 바뀌므로 글자만 고친다.
    function input(key, id, value, kind, attrs) {
      return h("input", Object.assign({ id: id, value: value, oninput: function (e) {
        ui.drafts[key] = e.target.value;
        $("sit-" + kind).textContent = situationLabel(kind);
      } }, attrs));
    }
    return [
      h("p", { class: "banner", "data-kind": "info" }, "시뮬레이션이에요. 지금 코스가 조건을 어기게 될 때 서버가 변경안을 보내요."),
      state.itineraryVersion ? null : h("p", { class: "note" }, "확정 코스가 없어 지금은 상황을 넣을 수 없어요."),
      h("div", { class: "field" }, h("label", { for: "rain-start" }, "비 시작"),
        input("rainStart", "rain-start", values.start, "rain", { type: "time" })),
      h("div", { class: "field" }, h("label", { for: "rain-end" }, "비 끝"),
        input("rainEnd", "rain-end", values.end, "rain", { type: "time" })),
      h("div", { class: "field" }, h("label", { for: "delay-min" }, "지연(분)"),
        input("delay", "delay-min", values.minutes, "delay", { type: "number", min: 1, max: 1440, step: 1 })),
      ui.injectNote ? h("p", { class: "keep", role: "status" }, ui.injectNote) : null,
    ];
  }

  function viewSummary() {
    var summary = state.summary;
    return [
      h("h2", {}, "여행을 마쳤어요"),
      exampleBadge(summary.visits.some(function (v) { return L.isExampleId(v.place_id); })),
      summary.visits.length ? h("ol", { class: "timeline" }, summary.visits.map(function (v, i) {
        return h("li", {}, h("span", { class: "node" }, i + 1), h("div", {},
          h("p", { class: "stop-name" }, placeName(v.place_id)),
          h("p", { class: "stop-time" }, "도착 " + L.clockText(v.arrive) + " · 출발 " + L.clockText(v.depart))));
      })) : h("p", { class: "note" }, "방문 기록이 없어요."),
      summary.expired_condition_keys.length
        ? h("p", { class: "note" }, "끝난 조건: " + summary.expired_condition_keys.map(L.conditionLabel).join(", ")) : null,
    ];
  }

  var TABS = [["conditions", "조건"], ["places", "장소"], ["course", "코스"], ["situation", "상황"]];

  function renderWork() {
    var active = document.activeElement && document.activeElement.id;
    var scroll = $("body").scrollTop;
    var tabs = [], body = [], foot = [];
    var proposal = L.frontProposal(state);
    var view = "start";
    ui.shownProposalId = null; // 지금 카드가 보이는 안만 '본 것'으로 보낸다(아래에서 다시 적는다)

    if (!state.trip) {
      body = [h("p", { class: "empty" }, "출발하기 전에 여행을 시작해 주세요.")];
      foot = [button("여행 시작", startTrip, { primary: true })];
    } else if (state.trip.status !== "active") {
      view = "summary";
      body = viewSummary();
      foot = [button("새 여행 시작", startTrip, { primary: true })];
    } else if (proposal) {
      view = "proposal:" + proposal.id;
      ui.shownProposalId = proposal.id;
      body = viewProposal(proposal);
      foot = [
        button("승인", function () { decide(proposal, "approve"); }, { primary: true }),
        button("거절", function () { decide(proposal, "reject"); }),
        button("나중에", function () { decide(proposal, "hold"); }),
      ];
    } else {
      view = ui.tab;
      tabs = TABS.map(function (t) {
        return h("button", {
          type: "button", "aria-current": ui.tab === t[0] ? "step" : null,
          onclick: function () { ui.tab = t[0]; banner(""); render(); },
        }, t[1]);
      });
      if (ui.tab === "places") {
        body = viewPlaces();
        var current = L.listIsCurrent(state);
        foot = [
          button(state.list ? "추천 다시 받기" : "추천 받기", recommend, { primary: !current }),
          button("코스 짜기 (" + state.selected.length + "곳)", makeCourse,
            { primary: current, disabled: !current || !state.selected.length }),
        ];
      } else if (ui.tab === "course") {
        body = viewCourse();
        foot = [
          button("되돌리기", revert, { disabled: state.itineraryVersion < 2 }),
          button("여행 종료", endTrip, { primary: !!state.itineraryVersion }),
        ];
      } else if (ui.tab === "situation") {
        body = viewSituation();
        foot = ["rain", "delay", "rest"].map(function (kind) {
          var node = button(situationLabel(kind), function () { inject(kind); }, { disabled: !state.itineraryVersion });
          node.id = "sit-" + kind;
          return node;
        });
      } else {
        body = viewConditions();
        foot = [button("추천 받기", recommend, { primary: true }), button("여행 종료", endTrip)];
      }
    }

    $("tabs").replaceChildren.apply($("tabs"), tabs);
    var fill = h("div", {}, body);
    $("body").replaceChildren.apply($("body"), Array.from(fill.childNodes));
    $("foot").replaceChildren.apply($("foot"), foot);
    $("body").scrollTop = view === ui.view ? scroll : 0;
    ui.view = view;
    if (active && $(active)) $(active).focus();
  }

  function convoState() {
    if (ui.conn === "closed") return ["fail", "연결 끊김"];
    if (talk.state.playing) return ["speaking", "말하는 중"];
    if (talk.state.currentTurnId) return ["thinking", "처리 중"];
    if (ui.failed) return ["fail", "실패"];
    if (state.proposals.length) return ["pending", "승인 대기"];
    if (ui.listening) return ["listening", "듣는 중"];
    return ["idle", "대기"];
  }

  function renderTalk() {
    if (!talk) return;
    var list = $("log");
    var items = log.map(function (m) { return h("li", { "data-who": m.who }, m.text); });
    if (ui.partial) items.push(h("li", { "data-who": "me" }, ui.partial + " …"));
    list.replaceChildren.apply(list, items);
    list.scrollTop = list.scrollHeight;

    var q = ui.question;
    var known = q && L.QUESTION_KINDS.indexOf(q.kind) >= 0 && state.trip && state.trip.status === "active";
    $("choices").replaceChildren.apply($("choices"), (known ? q.choices || [] : []).map(function (c) {
      return button(c.label, function () {
        ui.question = null;
        talk.sendChoice(c.value, c.label, q.question_id);
      });
    }));

    var convo = convoState();
    $("convo").dataset.state = convo[0];
    $("convo").textContent = convo[1];
    $("hush").disabled = !talk.state.playing;
    $("mic").textContent = ui.listening ? "듣기 중지" : "듣기 시작";
    $("mic").setAttribute("aria-pressed", String(ui.listening));
  }

  function renderConsent() {
    var allowed = canSendWords();
    $("consent").hidden = consent !== null;
    $("main").hidden = consent === null;
    $("text").disabled = $("sendText").disabled = $("mic").disabled = $("fake").disabled = !allowed;
    $("consentState").textContent = allowed ? L.CONSENT_TEXT.agreed : L.CONSENT_TEXT.declined;
    $("agree").disabled = $("decline").disabled = ending;
    $("newVisitor").hidden = !L.hasRecord({ state: state, log: log, unended: unended });
    $("newVisitor").disabled = ending || ui.busy; // 처리 중인 요청(여행 시작 등)이 끝난 뒤에
    $("endNote").hidden = !ending && !unended.length;
    $("endNote").textContent = ending ? L.CONSENT_TEXT.ending : L.CONSENT_TEXT.endFailed;
  }

  /** 앞사람의 것은 먼저 모두 비우고 화면을 새로 연다. 여행 종료는 새 화면에서 한다(endPrevious). */
  function startNewVisitor() {
    talk.stopSpeech();
    talk.dispose();
    if (ui.listening) window.mateBridge.stopListening();
    leaving = true;
    try {
      sessionStorage.setItem(STORE_KEY, JSON.stringify(
        L.freshRecord({ state: state, unended: unended })));
    } catch (error) { sessionStorage.removeItem(STORE_KEY); }
    location.reload();
  }

  function endPrevious() {
    if (!unended.length) return;
    ending = true;
    render();
    L.endTrips(unended, function (tripId) {
      return http("POST", "/v1/trips/" + encodeURIComponent(tripId) + "/end", { request_id: uuid() });
    }).then(function (left) {
      unended = left;
      ending = false;
      render();
    });
  }

  /** 선택을 정하거나(null이면) 다시 묻는다. 보낼 수 없게 되면 듣기부터 끈다. */
  function setConsent(value) {
    consent = value;
    if (!canSendWords()) {
      // 앱에서는 화면이 모르는 듣기(권한 대기 등)가 있을 수 있어 늘 끈다.
      if (ui.listening || nativeBridge) window.mateBridge.stopListening();
      ui.listening = false;
      ui.partial = "";
      $("text").value = "";
    }
    if (value !== null && unended.length) banner(L.CONSENT_TEXT.endFailed);
    render();
  }

  function render() {
    renderConsent();
    renderWork();
    renderTalk();
    save();
  }

  // --- 대화·WebSocket --------------------------------------------------------

  function makeTalk() {
    return window.MateTalk.createTalk({
      bridge: window.mateBridge,
      uuid: uuid,
      get sessionId() { return sessionId; },
      pendingTurnId: saved.pendingTurnId,
      canSend: function () { return ui.conn === "open"; },
      canSendWords: canSendWords,
      // 앱이 뒤에 있는 동안 온 답은 읽지 않고 글만 남긴다.
      canSpeak: function () { return !(nativeBridge && document.hidden); },
      observed: function () {
        return {
          proposal_id: ui.shownProposalId,
          itinerary_version: state.trip ? state.itineraryVersion : null,
          // 상황 전의 목록은 본 것으로 치지 않아, 말로 번호를 골라도 서버가 코스를 짜지 않는다.
          list_version: state.list && !L.listBeforeSituation(state) ? state.list.list_version : null,
          condition_version: state.ledger ? state.ledger.version : null,
          question_id: ui.question ? ui.question.question_id : null,
        };
      },
      postTurn: function (body) {
        L.noteRequest(state, body.request_id);
        return http("POST", "/v1/turns", body);
      },
      postCancel: function (turnId, body) {
        return http("POST", "/v1/turns/" + encodeURIComponent(turnId) + "/cancel", body);
      },
      onSent: function (text) {
        ui.partial = "";
        ui.failed = false;
        say("me", text);
      },
      onReply: function (reply) {
        var q = reply.pending_question;
        ui.question = L.knownQuestion(q);
        if (q && q.kind === "approve_proposal" && q.proposal_id) {
          state.frontId = q.proposal_id;
          state.held = state.held.filter(function (id) { return id !== q.proposal_id; });
        }
        say("mate", reply.text);
        render();
      },
      onNotice: function (text) {
        ui.failed = true;
        say("system", text);
      },
      onChange: function () {
        renderTalk();
        save();
      },
    });
  }

  var socket = null;
  var retryTimer = null;
  var retryMs = 500;

  function setConnection(value) {
    ui.conn = value;
    $("conn").dataset.state = value;
    $("conn").textContent = value === "open" ? "서버 연결됨" : value === "closed" ? "서버 끊김 · 다시 연결 중" : "서버 연결 중";
    $("conn").title = API;
    renderTalk();
  }

  function connect() {
    clearTimeout(retryTimer);
    if (socket) {
      socket.onopen = socket.onclose = socket.onmessage = null;
      socket.close();
    }
    var ws = new WebSocket(API.replace(/^http/, "ws") + "/v1/ws?session_id=" +
      encodeURIComponent(sessionId) + "&replay=live");
    socket = ws;
    ws.onopen = function () {
      retryMs = 500;
      var wasDown = ui.conn === "closed";
      setConnection("open");
      if (wasDown) banner("");
      // 끊긴 동안 상황이 들어왔는지 읽을 API가 없다. 확정 코스가 있으면 들어왔을 수 있다고 본다.
      if (wasDown && state.itineraryVersion) L.markSituation(state);
      // 끊긴 동안의 이벤트는 다시 오지 않는다. 읽을 수 있는 것만 다시 읽는다.
      refresh().catch(function (error) { banner(L.errorText(error)); }).then(render).then(syncSession);
    };
    ws.onclose = function () {
      setConnection("closed");
      banner(L.errorText({ code: "NETWORK" }) + (state.trip ? " 화면은 마지막으로 받은 내용이에요." : ""));
      retryTimer = setTimeout(connect, retryMs);
      retryMs = Math.min(retryMs * 2, 5000);
    };
    ws.onmessage = function (message) {
      var event;
      try { event = JSON.parse(message.data); } catch (error) { return; }
      if (!event || !event.data) return;
      if (ui.events) ui.events.push(event);
      if (L.needsSessionSync(event)) syncSession();
      if (event.type === "turn.state") {
        talk.turnState(event.data);
      } else if (L.applyEvent(state, event)) {
        L.applyDecisionScreen(state, ui, event);
        if (event.type === "proposal.open" && event.data.announce) {
          talk.announce(event.data.announce, "announce-" + event.data.proposal.id);
        }
        render();
      } else if (event.type === "mode.changed" && event.data.announce) {
        talk.announce(event.data.announce, "announce-mode-" + event.data.session.mode_version);
      }
    };
  }

  // --- 시작 ----------------------------------------------------------------

  function start() {
    var bridge = window.mateBridge;
    // 새로 고침으로 화면이 없던 동안의 상황도 알 수 없다.
    if (state.itineraryVersion) L.markSituation(state);
    talk = makeTalk();
    window.addEventListener("mate:bridge", function (e) {
      var event = e.detail;
      // 동의하지 않았으면 단말이 보낸 말(받아쓴 글, 호출어)은 화면에도 서버에도 쓰지 않는다.
      if (!canSendWords() && /^(stt_partial|stt_final|mate:wake)$/.test(event.name)) return;
      if (event.name === "stt_partial") { ui.partial = event.text; renderTalk(); return; }
      if (event.name === "stt_final") ui.partial = "";
      // 앱이 다시 듣기를 걸 때 인식 서비스 연결이 끊기면(오류 11) 듣기가 꺼진다(SttController). 켜 둔 동안이면 다시 켠다.
      // 3초 안에 또 끊기면 그만두고 알린다.
      if (nativeBridge && event.name === "error" && event.error_code === "STT_ERROR_11" && ui.listening &&
          canSendWords() && !document.hidden && Date.now() - sttRetryAt > 3000) {
        sttRetryAt = Date.now();
        bridge.startListening();
        return;
      }
      if (event.name === "mate:wake" && !ui.listening) toggleMic();
      // 권한 거부·음성 인식 오류면 단말은 이미 듣기를 멈췄다.
      if (event.name === "error" && /^(MIC_DENIED|STT_)/.test(event.error_code)) ui.listening = false;
      talk.bridgeEvent(event);
    });

    function toggleMic() {
      if (!canSendWords()) return;
      ui.listening = !ui.listening;
      if (ui.listening) bridge.startListening(); else bridge.stopListening();
      renderTalk();
    }

    $("mic").onclick = toggleMic;
    $("hush").onclick = function () { talk.stopSpeech(); };
    $("say").onsubmit = function (e) {
      e.preventDefault();
      if (!canSendWords()) return;
      var text = $("text").value.trim();
      if (!text) { say("system", "보낼 말을 입력해 주세요."); return; }
      if (ui.conn !== "open") { say("system", "서버와 연결이 끊겨 말을 보낼 수 없어요."); return; }
      $("text").value = "";
      talk.sendText(text);
    };
    if (window.fakeBridge) {
      $("bridgeNote").textContent = "가짜 브리지: 마이크 없이 동작해요. ‘음성처럼 보내기’는 입력한 글을 말한 것으로 흉내 냅니다.";
      $("fake").hidden = false;
      $("fake").onclick = function () {
        var text = $("text").value.trim();
        if (!text) { say("system", "흉내 낼 말을 입력해 주세요."); return; }
        if (!window.fakeBridge.say(text)) { say("system", "듣기를 켠 뒤에 눌러 주세요."); return; }
        $("text").value = "";
      };
    }
    $("consentTitle").textContent = L.CONSENT_TEXT.title;
    $("consentNotice").textContent = L.CONSENT_TEXT.notice;
    $("consentMore").textContent = L.CONSENT_TEXT.more;
    var details = L.CONSENT_TEXT.details.slice();
    if (nativeBridge) {
      $("consentVoice").textContent = L.CONSENT_TEXT.voiceNotice;
      $("consentVoice").hidden = false;
      details.splice(details.length - 1, 0, L.CONSENT_TEXT.voiceDetail); // '거부' 앞에
      // 앱은 화면을 새로 열어도 듣기·읽기가 남는다. 고르기 전에는 둘 다 끈다.
      bridge.stopListening();
      bridge.cancelSpeech();
      // 앱이 뒤로 가도 단말은 멈추지 않는다. 화면에서 끄고, 돌아오면 다시 눌러서 켠다.
      document.addEventListener("visibilitychange", function () {
        if (!document.hidden) return;
        bridge.stopListening();
        ui.listening = false;
        ui.partial = "";
        talk.stopSpeech();
        renderTalk();
      });
    }
    details.forEach(function (item) {
      $("consentDetails").append(h("dt", {}, item[0]), h("dd", {}, item[1]));
    });
    $("agree").textContent = L.CONSENT_TEXT.agree;
    $("decline").textContent = L.CONSENT_TEXT.decline;
    $("consentChange").textContent = L.CONSENT_TEXT.change;
    $("agree").onclick = function () { setConsent("agreed"); };
    $("decline").onclick = function () { setConsent("declined"); };
    $("newVisitor").textContent = L.CONSENT_TEXT.newVisitor;
    $("newVisitor").onclick = startNewVisitor;
    $("consentChange").onclick = function () { setConsent(null); };

    $("theme").onclick = function () {
      var root = document.documentElement;
      root.dataset.ltmTheme = root.dataset.ltmTheme === "dark" ? "light" : "dark";
    };

    render();
    connect();
    endPrevious();
  }

  // Android의 뒤늦은 브리지 주입에 맞춰 DOM이 준비된 뒤에 시작한다(BRIDGE.md).
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
