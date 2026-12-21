/*
 * 화면 규칙만 모은 순수 함수. DOM·통신을 쓰지 않는다(브라우저와 node --test가 같이 쓴다).
 * 서버가 주지 않은 값은 만들지 않는다: 없으면 '확인 중'·'확인 불가'로 보인다.
 */
(function (root) {
  "use strict";

  var UNKNOWN_NAME = "이름 확인 중";

  var CHECK_STATE = { met: "충족", violated: "위반", unknown: "확인 불가", not_applicable: "적용 제외" };
  var CONDITION_LABEL = {
    origin: "출발지", return_by: "귀가 시각", arrive_by: "도착 시각", max_distance: "이동 거리",
    weather: "날씨", hours: "영업 시간", companions: "동행", parking: "주차", crowd: "혼잡",
    place_type: "장소 종류", walking: "걷기", destination: "목적지", mood: "분위기",
  };
  var ORIGIN_LABEL = {
    saved_exact: "찜한 곳", preference: "취향에 맞는 곳", similar_to: "비슷한 곳",
    destination_area: "목적지 근처", preloaded: "미리 등록한 곳",
  };
  var SOURCE_LABEL = { video: "영상 분석", team: "팀 등록", kto: "한국관광공사", kakao: "카카오 장소 검색" };
  var TRIGGER_LABEL = {
    user: "코스 초안", rain: "비 상황", delay: "지연 상황", hours: "영업 시간 상황",
    rest: "휴식 제안", revert: "이전 코스로 되돌리기", nearby: "근처 들르기 제안",
  };
  // 외부 AI 안내·동의 문구. 확정 전 초안이며 화면의 문구는 여기서만 바꾼다(README '남은 확인거리').
  var CONSENT_TEXT = {
    title: "말 이해를 위한 외부 전송 안내",
    notice: "대화로 보낸 글과 여행 조건은 말을 이해하기 위해 OpenAI(미국 등)로 보내며, 악용 감시를 위해 최대 30일 " +
      "보관될 수 있습니다. 위치는 저희가 따로 보내지 않습니다. 동의하지 않아도 버튼으로 쓸 수 있습니다.",
    more: "자세히 보기",
    // 항목은 server/nlu/llm.py의 _payload가 보내는 값과 맞춘다.
    details: [
      ["항목", "발화 글자, 말 속에서 읽은 시각(말한 표현과 '시:분' 값. 말한 때의 시각은 보내지 않음), " +
        "여행 조건(귀가·도착 시각, 이동 거리, 동행, 주차, 혼잡, 장소 종류, 걷기), 여행 중인지, 후보 개수, " +
        "대기 중인 질문 종류와 그 질문이 묻는 조건 이름. 목적지 칸에 쓴 글은 들지 않음"],
      ["받는 곳", "OpenAI OpCo, LLC, 1455 3rd Street, San Francisco, CA 94158, privacy@openai.com"],
      ["국가·시기·방법", "미국 등(재수탁자 국가는 https://openai.com/policies/sub-processor-list/), " +
        "서버의 정해진 규칙으로 알아듣지 못한 말을 보냈을 때마다, HTTPS 전송"],
      ["목적·기간", "발화 이해. 악용 감시 기록은 최대 30일. 기본 설정에서 학습에 쓰지 않음"],
      ["질문 뒤 자동 듣기", "질문 뒤 잠깐 자동으로 듣는다(주행 화면, 기본 꺼짐, 주소에 ?autolisten=on을 붙였을 때만). " +
        "7초 안에 말이 없으면 조용히 닫고, 마이크 버튼을 누르면 바로 닫습니다."],
      ["거부", "'동의하지 않고 버튼으로만 쓰기'를 누릅니다. 말과 대화 글은 꺼집니다. 목적지 입력과 버튼은 쓸 수 있고, " +
        "목적지 글은 우리 서버에서만 찾아 OpenAI로 보내지 않습니다."],
    ],
    // 아래 두 줄은 앱(네이티브 브리지)에서만 보인다. PC의 가짜 브리지는 마이크를 쓰지 않는다.
    // 음성 인식 업체의 이름·국가·보관 기간은 시연 기기를 정한 뒤 채운다(docs/doosh2311/android-demo.md).
    voiceNotice: "음성 인식을 위해 목소리가 기기의 음성 인식 서비스(예: Google) 서버로 전송될 수 있습니다.",
    voiceDetail: ["음성 인식", "듣기를 켠 동안 기기의 음성 인식 서비스가 목소리를 글자로 바꿉니다. " +
      "업체·국가·보관 기간은 기기 제조사와 음성 서비스의 방침을 따릅니다. 동의하지 않으면 마이크를 켜지 않습니다."],
    agree: "동의하고 시작",
    decline: "동의하지 않고 버튼으로만 쓰기",
    declined: "OpenAI 전송에 동의하지 않아 말과 대화 글은 꺼 두었어요. 목적지 입력과 버튼은 쓸 수 있고, " +
      "목적지 글은 우리 서버에서만 찾아 OpenAI로 보내지 않아요.",
    agreed: "OpenAI 전송에 동의한 상태예요.",
    change: "선택 바꾸기",
    newVisitor: "새 참가자로 시작",
    ending: "앞 여행을 끝내는 중이에요.",
    endFailed: "앞 여행을 서버에서 끝내지 못했어요. 서버를 확인하고 '새 참가자로 시작'을 다시 눌러 주세요. " +
      "그대로 두면 비 상황 넣기가 오류가 될 수 있어요.",
  };

  /** 대화 글과 말(OpenAI로 갈 수 있는 길)을 보내도 되는가. 고르기 전(null)과 거부는 안 된다. */
  function canSendWords(consent) {
    return consent === "agreed";
  }

  /** 화면에 저장된 것 중 다음 참가자에게 넘기면 안 되는 것(여행, 대화, 못 끝낸 여행)이 있는가. */
  function hasRecord(record) {
    return !!(record.state && record.state.trip) || !!(record.log && record.log.length) ||
      !!(record.unended && record.unended.length);
  }

  /** 새 참가자에게 넘기는 저장 내용: 끝내야 할 여행 ID만. 세션·대화·조건은 넘기지 않는다. */
  function freshRecord(record) {
    var ids = (record.unended || []).slice();
    var trip = record.state && record.state.trip;
    if (trip && trip.status === "active" && ids.indexOf(trip.id) < 0) ids.push(trip.id);
    return { unended: ids };
  }

  /** end(tripId)로 차례로 끝내고, 끝내지 못한 ID를 돌려준다. 서버에 없는 여행은 끝난 것으로 본다. */
  function endTrips(ids, end) {
    return Promise.all(ids.map(function (id) {
      return end(id).then(function () { return null; }, function (error) {
        return error && error.code === "NOT_FOUND" ? null : id;
      });
    })).then(function (left) { return left.filter(Boolean); });
  }

  /** 목적지 글은 우리 서버의 장소표에서만 찾는다(OpenAI를 부르지 않는다). 고르기 전만 막는다. */
  function canSendDestination(consent) {
    return consent === "agreed" || consent === "declined";
  }

  var SITUATION_LABEL = { rain: "비", delay: "지연", rest: "휴식" };
  var RAIN_PROB = 90;
  // 귀가 시각을 넘기는 폭. 너무 크면 방문을 빼도 맞출 수 없어 서버가 낼 변경안이 없다.
  var DELAY_OVER_MINUTES = 30;

  /** 상황 값의 기본값. 확정 코스가 있으면 그 시각에 맞춘다: 비는 코스 시간대(시 단위),
   *  지연은 귀가 시각("HH:MM", 없으면 30분)을 30분 넘기는 분. */
  function situationDefaults(itinerary, returnBy) {
    var values = { start: "10:00", end: "16:00", minutes: String(DELAY_OVER_MINUTES) };
    var first = itinerary && itinerary.stops[0] ? clockText(itinerary.stops[0].arrive) : "";
    var last = itinerary ? clockText(itinerary.return_eta) : "";
    if (/^\d\d:/.test(first) && /^\d\d:/.test(last)) {
      var end = Number(last.slice(0, 2)) + (last.slice(3) === "00" ? 0 : 1);
      values.start = first.slice(0, 2) + ":00";
      values.end = end > 23 ? "23:59" : String(end).padStart(2, "0") + ":00";
      if (values.end <= values.start) values.end = "23:59";
    }
    var toMinutes = function (hhmm) { return Number(hhmm.slice(0, 2)) * 60 + Number(hhmm.slice(3)); };
    if (/^\d\d:\d\d$/.test(returnBy || "") && /^\d\d:/.test(last) && toMinutes(returnBy) >= toMinutes(last)) {
      values.minutes = String(Math.min(1440, toMinutes(returnBy) - toMinutes(last) + DELAY_OVER_MINUTES));
    }
    return values;
  }

  /** 계약의 params. 서버가 받지 않을 값이면 null. */
  function situationParams(kind, values) {
    if (kind === "rest") return {};
    if (kind === "delay") {
      var minutes = Number(values.minutes);
      return Number.isInteger(minutes) && minutes >= 1 && minutes <= 1440 ? { minutes: minutes } : null;
    }
    var time = /^([01]\d|2[0-3]):[0-5]\d$/;
    return time.test(values.start) && time.test(values.end) && values.start < values.end
      ? { start: values.start, end: values.end, prob: RAIN_PROB } : null;
  }

  /** 버튼에 적는 글: 실제로 보내는 값. */
  function situationButton(kind, params) {
    if (!params) return SITUATION_LABEL[kind] + " (값 확인)";
    if (kind === "rain") return "비 " + params.start + "~" + params.end + " · " + params.prob + "%";
    if (kind === "delay") return "지연 " + params.minutes + "분";
    return SITUATION_LABEL[kind];
  }

  /** 주입 응답(result)과 그 요청의 WS 이벤트로 실제 결과를 말한다. */
  function situationResult(result, events) {
    var label = SITUATION_LABEL[result.kind] + " 상황";
    if (result.replayed) return "이미 접수한 요청이에요. 코스 탭을 확인해 주세요.";
    var types = events.filter(function (e) { return e.request_id === result.request_id; })
      .map(function (e) { return e.type; });
    if (types.indexOf("proposal.open") >= 0) {
      return label + "에 맞춘 변경안이 왔어요. 승인하기 전에는 코스가 바뀌지 않아요.";
    }
    // 상황을 넣으면 서버가 앞의 열린 변경안을 닫을 수 있다(proposal.resolved).
    var closed = types.indexOf("proposal.resolved") >= 0 ? "앞의 변경안은 닫혔어요. " : "";
    if (types.indexOf("situation.detected") < 0) {
      return closed + label + "이 이 여행에 적용됐다는 알림을 받지 못했어요. 변경안도 오지 않았어요.";
    }
    return closed + label + "은 알렸지만 더 나은 안을 찾지 못했어요. 지금 코스가 조건을 지키는지는 다시 확인하지 않았어요.";
  }

  /** 상황을 넣은 뒤 확정 코스가 그대로면, 코스의 판정은 상황을 넣기 전의 값이다(화면은 새로 계산하지 않는다). */
  function checksBeforeSituation(state) {
    return !!state.itinerary && state.situationVersion === state.itinerary.version;
  }

  var QUESTION_KINDS = [
    "approve_proposal", "more_candidates", "keep_attrs", "destination_choice", "memory_scope",
    "other", "place_confirm", "rating", "mode_switch", "destination", "condition_value",
  ];
  var ERROR_TEXT = {
    STALE_VERSION: "그사이 내용이 바뀌었어요. 최신 내용을 확인하고 다시 눌러 주세요.",
    TURN_CANCELLED: "취소한 말이라 처리하지 않았어요.",
    PROPOSAL_NOT_OPEN: "이미 닫힌 변경안이에요.",
    REQUEST_ID_REUSED: "같은 요청이 겹쳤어요. 다시 눌러 주세요.",
    AMBIGUOUS_TARGET: "어느 것인지 골라 주세요.",
    NOT_FOUND: "서버에서 찾을 수 없어요.",
    VALIDATION_ERROR: "입력한 값을 확인해 주세요.",
    JOB_FAILED: "작업에 실패했어요.",
    INSUFFICIENT_CANDIDATES: "조건에 맞는 곳이 모자라요.",
    PROVIDER_UNAVAILABLE: "바깥 정보를 지금 가져올 수 없어요. 잠시 뒤 다시 해 주세요.",
    PROVIDER_RATE_LIMITED: "요청이 많아요. 잠시 뒤 다시 해 주세요.",
    INTERNAL: "서버에서 문제가 생겼어요. 잠시 뒤 다시 해 주세요.",
    INVALID_STATE: "지금은 할 수 없는 요청이에요.",
    NETWORK: "서버에 연결할 수 없어요. 서버가 켜져 있는지 확인해 주세요.",
    TIMEOUT: "서버 응답이 늦어요. 다시 눌러 주세요.",
  };

  function errorText(error) {
    return (error && ERROR_TEXT[error.code]) || "요청을 처리하지 못했어요. 다시 해 주세요.";
  }

  var TIME_FORMAT = new Intl.DateTimeFormat("ko-KR", {
    hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: "Asia/Seoul",
  });

  function clockText(iso) {
    var date = new Date(iso || "");
    return isNaN(date.getTime()) ? "확인 불가" : TIME_FORMAT.format(date);
  }

  /** 분 값. null·없음은 0분이 아니라 '확인 불가'. */
  function minutesText(value) {
    return typeof value === "number" && isFinite(value) ? value + "분" : "확인 불가";
  }

  function conditionLabel(key) {
    return CONDITION_LABEL[key] || key;
  }

  /** 서버의 고정(stub) 데이터인지. 예시를 진짜 추천처럼 보이지 않게 표시한다. */
  function isExampleId(placeId) {
    return /^stub-|:stub-/.test(String(placeId || ""));
  }

  function emptyState() {
    return {
      trip: null,          // {id, status}
      ledger: null,        // ConditionLedger
      list: null,          // RecommendResponse
      listOutdated: false,
      listSeq: 0,          // 목록을 요청할 때의 situationSeq
      situationSeq: 0,     // 상황이 들어올 때마다 1씩
      asked: {},           // request_id → 처음 보낼 때의 situationSeq
      selected: [],        // 후보 ID(고른 순서)
      names: {},           // place_id → 이름
      proposals: [],       // 열린 변경안
      closed: [],          // 닫힌 변경안 ID(늦게 온 proposal.open을 버린다)
      held: [],            // '나중에' 한 변경안 ID
      frontId: null,       // 먼저 보일 변경안
      itinerary: null,     // 확정 일정
      itineraryVersion: 0,
      situationVersion: null, // 상황을 넣었을 때의 확정 버전
      summary: null,       // TripSummary
    };
  }

  function sameTrip(state, tripId) {
    return !!state.trip && state.trip.status === "active" && tripId === state.trip.id;
  }

  function close(state, proposalId) {
    if (state.closed.indexOf(proposalId) < 0) state.closed.push(proposalId);
    state.proposals = state.proposals.filter(function (p) { return p.id !== proposalId; });
  }

  /** 조건·일정 버전이 지나간 변경안은 서버에서도 승인할 수 없다. */
  function pruneProposals(state) {
    state.proposals.slice().forEach(function (p) {
      if ((state.ledger && p.condition_version < state.ledger.version) ||
          p.base_version < state.itineraryVersion) close(state, p.id);
    });
  }

  function applyLedger(state, ledger) {
    if (!ledger || !sameTrip(state, ledger.trip_id)) return false;
    if (state.ledger && ledger.version < state.ledger.version) return false;
    state.ledger = ledger;
    pruneProposals(state);
    return true;
  }

  /** 이 여행에 상황이 들어왔다(들어왔을 수 있다). 그 전에 요청한 목록은 옛 것이다. */
  function markSituation(state) { state.situationSeq = (state.situationSeq || 0) + 1; }

  /** 값을 틀려 거절당한 주입 말고는, 실패해도 서버가 상황을 반영했을 수 있다(server/app/core.py). */
  function situationMayHaveApplied(code) {
    return ["VALIDATION_ERROR", "NOT_FOUND", "INVALID_STATE"].indexOf(code) < 0;
  }

  /** 요청을 보낸 시점을 적는다. 같은 request_id로 다시 보내면 서버가 처음 답을 줄 수 있어 처음 것을 남긴다. */
  function noteRequest(state, requestId) {
    if (!state.asked) state.asked = {};
    if (!(requestId in state.asked)) state.asked[requestId] = state.situationSeq || 0;
  }

  function listBeforeSituation(state) {
    return !!state.list && (state.listSeq || 0) < (state.situationSeq || 0);
  }

  function applyCandidates(state, list, requestId) {
    if (!list || !state.trip) return false;
    if (list.trip_id && !sameTrip(state, list.trip_id)) return false;
    if (state.list && list.list_version < state.list.list_version) return false;
    state.list = list;
    state.listOutdated = false;
    state.listSeq = state.asked && requestId in state.asked ? state.asked[requestId] : state.situationSeq || 0;
    var ids = list.candidates.map(function (c) {
      if (c.place && c.place.name) state.names[c.place_id] = stripPlaceTag(c.place.name);
      return c.id;
    });
    state.selected = state.selected.filter(function (id) { return ids.indexOf(id) >= 0; });
    return true;
  }

  /** 코스 짜기를 켤 수 있는가: 목록이 지금 조건 원장으로 계산한 것일 때만(BRIDGE.md). */
  function listIsCurrent(state) {
    return !!(state.list && state.ledger && !state.listOutdated && !listBeforeSituation(state) &&
      state.list.condition_version === state.ledger.version);
  }

  /** 화면에 보이는 장소 이름에서 끝의 대괄호 꼬리표("[유네스코 세계유산]")를 뺀다. 원본 데이터는 그대로 두고 표시용 이름만 바꾼다. */
  function stripPlaceTag(name) {
    var s = String(name == null ? "" : name);
    var t = s.replace(/\s*\[[^\]]*\]\s*$/, "").trim();
    return t || s;
  }

  /** 코스에 든 장소 이름(계약 1.5.1 Stop.place)을 이름표에 더한다. 추천에 없던 곳(근처 제안, 경유지)도 이름이 보인다. */
  function noteStopNames(state, itinerary) {
    ((itinerary && itinerary.stops) || []).forEach(function (stop) {
      if (stop.place && stop.place.name) state.names[stop.place_id] = stripPlaceTag(stop.place.name);
    });
  }

  function applyProposal(state, proposal) {
    if (!proposal || !sameTrip(state, proposal.trip_id) || proposal.status !== "open") return false;
    if (state.closed.indexOf(proposal.id) >= 0) return false;
    if (state.ledger && proposal.condition_version < state.ledger.version) return false;
    if (proposal.base_version < state.itineraryVersion) return false;
    var known = state.proposals.some(function (p) { return p.id === proposal.id; });
    if (!known) {
      state.proposals.push(proposal);
      noteStopNames(state, proposal.proposed);
      state.frontId = proposal.id;
    }
    return true;
  }

  function applyItinerary(state, itinerary) {
    if (!itinerary || itinerary.status !== "confirmed") return false;
    if (itinerary.version < state.itineraryVersion) return false;
    state.itinerary = itinerary;
    state.itineraryVersion = itinerary.version;
    noteStopNames(state, itinerary);
    pruneProposals(state);
    return true;
  }

  /** 내용 없이 확정 버전만 알게 된 경우(409, proposal.resolved). 옛 내용을 최신처럼 보이지 않게 지운다. */
  function noteItineraryVersion(state, version) {
    if (typeof version !== "number" || version <= state.itineraryVersion) return false;
    state.itineraryVersion = version;
    state.itinerary = null;
    pruneProposals(state);
    return true;
  }

  /** 지금 화면 앞에 둘 변경안. '나중에' 한 것은 뺀다. */
  function frontProposal(state) {
    var open = state.proposals.filter(function (p) { return state.held.indexOf(p.id) < 0; });
    var front = open.filter(function (p) { return p.id === state.frontId; })[0];
    return front || open[open.length - 1] || null;
  }

  /** 상태를 바꾸는 WS 이벤트. 모르는 종류는 무시하고 false. turn.state는 talk.js가 받는다. */
  function applyEvent(state, event) {
    var data = (event && event.data) || {};
    switch (event && event.type) {
      case "condition.updated":
        return applyLedger(state, data.ledger);
      case "candidates.ready":
        return sameTrip(state, data.trip_id) && applyCandidates(state, data, event.request_id);
      case "proposal.open":
        return applyProposal(state, data.proposal);
      case "situation.detected":
        if (!sameTrip(state, data.trip_id)) return false;
        state.situationVersion = data.itinerary_version;
        markSituation(state);
        return true;
      case "proposal.resolved":
        if (!sameTrip(state, data.trip_id)) return false;
        close(state, data.proposal_id);
        if (data.status === "approved") noteItineraryVersion(state, data.itinerary_version);
        return true;
      case "itinerary.updated":
        return sameTrip(state, data.trip_id) && applyItinerary(state, data.itinerary);
      default:
        return false;
    }
  }

  /** 승인·거절이 끝난 화면: 상황 안내를 지우고 코스 탭. 버튼 승인(REST)과 말 승인(WS)이 같이 따른다.
   * 새 변경안, 바뀌어 닫힌 안(stale), 다른 여행의 이벤트에는 손대지 않는다. */
  function applyDecisionScreen(state, ui, event) {
    var data = (event && event.data) || {};
    if (!event || event.type !== "proposal.resolved" || !sameTrip(state, data.trip_id)) return false;
    if (data.status !== "approved" && data.status !== "rejected") return false;
    ui.injectNote = "";
    ui.tab = "course";
    return true;
  }

  /** 이 이벤트 뒤에는 서버의 세션 상태를 다시 읽는다: 말로 바꾼 모드·여행은 화면이 요청한 것이 아니다.
   * 여행 모드 밖에서 말로 끝낸 여행은 mode.changed 없이 응답 문장만 온다. */
  function needsSessionSync(event) {
    var data = (event && event.data) || {};
    if (!event) return false;
    if (event.type === "mode.changed") return true;
    return event.type === "turn.state" && !!data.reply && data.reply.template_id === "ack.end_trip";
  }

  /** 서버 세션(SessionState)과 화면의 여행이 다른가. "started": 화면에 없는 여행이 진행 중,
   * "ended": 화면의 진행 중 여행이 서버에서 끝났다. 같으면 null(모드만 바뀐 것은 여행을 건드리지 않는다). */
  function tripChange(state, session) {
    var active = session && session.active_trip_id;
    if (active) return !state.trip || state.trip.id !== active ? "started" : null;
    return state.trip && state.trip.status === "active" ? "ended" : null;
  }

  /** 화면이 보여 줄 질문(PendingQuestion). 없거나 모르는 종류면 null. */
  function knownQuestion(question) {
    return question && QUESTION_KINDS.indexOf(question.kind) >= 0 ? question : null;
  }

  // --- 화면 QA 반영: 오류 배너 자동 해제, 재연결 간격, 눌러도 반응 없던 곳의 안내 ------------------------------------

  var NOTICE_MS = 8000;           // 배너가 저절로 사라지는 시간
  var RECONNECT_FIRST_MS = 1000;  // 재연결 첫 간격. 실패할 때마다 두 배로 늘어난다
  var RECONNECT_MAX_MS = 5000;    // 재연결 간격의 상한(서버를 다시 띄운 뒤 오래 기다리지 않게 예전과 같은 5초)
  var NOTICE_NEEDS_SERVER = "서버에 연결되면 쓸 수 있어요.";
  var NOTICE_NOT_READY = "아직 준비 중이에요.";
  var PLACEHOLDER_TEXT = "글로 말하기 (예: 혼자 가요)";
  var PLACEHOLDER_BUTTONS_ONLY = "버튼으로만 사용 중";

  /** 다음 재연결까지 기다릴 ms. failures는 이어서 실패한 횟수(0부터): 1→2→4→5초(상한). 연결되면 0으로 돌린다. */
  function reconnectDelay(failures) {
    var n = failures > 0 ? Math.min(failures, 30) : 0;
    return Math.min(RECONNECT_FIRST_MS * Math.pow(2, n), RECONNECT_MAX_MS);
  }

  /**
   * 오류 배너 제어: show(text)는 글을 띄우고 NOTICE_MS 뒤에 지운다. 같은 글이 또 오면(같은 오류가 이어짐) 다시 띄우고
   * 시간을 새로 센다. hide()는 닫기 버튼과 성공 때 쓴다. 타이머는 밖에서 받는다(시험은 가짜 타이머를 넣는다).
   */
  function createNotice(onChange, timers, ms) {
    var timer = null;
    var text = "";
    var wait = ms || NOTICE_MS;
    function stop() { if (timer !== null) { timers.clear(timer); timer = null; } }
    function hide() { stop(); text = ""; onChange(""); }
    function show(next) {
      stop();
      if (!next) { hide(); return; }
      text = next;
      onChange(text);
      timer = timers.set(function () { timer = null; hide(); }, wait);
    }
    return { show: show, hide: hide, text: function () { return text; } };
  }

  /** 서버가 있어야 하는 버튼: 연결이 안 됐으면 이유(없으면 null: 그대로 진행). */
  function serverNeededNotice(conn) {
    return conn === "open" ? null : NOTICE_NEEDS_SERVER;
  }

  /** 아직 화면이 없는 곳(저장 장소·쉬어가기 같은 메뉴, 모의 버튼)을 눌렀을 때 말. */
  function notReadyNotice() { return NOTICE_NOT_READY; }

  /**
   * 왼쪽 메뉴를 눌렀는데 갈 곳이 없을 때 말(F.railChoice가 null일 때). 지도는 확정 코스가 있어야 보인다:
   * 진행 중 여행이 있으면 "코스를 확정하면…", 여행이 없으면 시작부터 알린다. 그 밖의 메뉴는 준비 중이다.
   */
  function railNotice(rail, tripActive) {
    if (rail === "saved") return "여행을 시작하면 저장 장소를 볼 수 있어요.";
    if (rail === "map") return tripActive ? "코스를 확정하면 볼 수 있어요." : "여행을 시작하고 코스를 확정하면 볼 수 있어요.";
    return notReadyNotice();
  }

  /** 글 입력칸 안내 문구: 말·글을 보낼 수 없으면(동의 안 함·고르기 전) "버튼으로만 사용 중". */
  function wordsPlaceholder(consent) {
    return canSendWords(consent) ? PLACEHOLDER_TEXT : PLACEHOLDER_BUTTONS_ONLY;
  }

  // 동의 선택은 이번 탭 동안만 기억한다(sessionStorage). 탭을 닫으면 사라져 다시 묻고, 저장할 수 없는 환경이면 지금처럼 매번 묻는다.
  var CONSENT_KEY = "lg-mate-consent";
  /** 저장된 선택: "agreed" | "declined" | null(없음·모르는 값·저장소를 못 읽음). */
  function readConsent(storage) {
    try {
      var value = storage && storage.getItem(CONSENT_KEY);
      return value === "agreed" || value === "declined" ? value : null;
    } catch (error) { return null; }
  }
  /** 선택을 저장한다. 두 값 말고는 저장하지 않고, 실패(사생활 보호 모드 등)는 조용히 넘긴다. 저장했으면 true. */
  function writeConsent(storage, value) {
    if (value !== "agreed" && value !== "declined") return false;
    try { storage.setItem(CONSENT_KEY, value); return true; } catch (error) { return false; }
  }

  var api = {
    stripPlaceTag: stripPlaceTag,
    CONSENT_KEY: CONSENT_KEY, readConsent: readConsent, writeConsent: writeConsent,
    CONSENT_TEXT: CONSENT_TEXT, canSendWords: canSendWords, canSendDestination: canSendDestination,
    hasRecord: hasRecord, freshRecord: freshRecord, endTrips: endTrips,
    situationDefaults: situationDefaults, situationParams: situationParams,
    situationButton: situationButton, situationResult: situationResult, checksBeforeSituation: checksBeforeSituation,
    UNKNOWN_NAME: UNKNOWN_NAME, CHECK_STATE: CHECK_STATE, ORIGIN_LABEL: ORIGIN_LABEL,
    SOURCE_LABEL: SOURCE_LABEL, TRIGGER_LABEL: TRIGGER_LABEL, QUESTION_KINDS: QUESTION_KINDS,
    errorText: errorText, clockText: clockText, minutesText: minutesText,
    conditionLabel: conditionLabel, isExampleId: isExampleId, emptyState: emptyState,
    applyLedger: applyLedger, applyCandidates: applyCandidates, listIsCurrent: listIsCurrent,
    markSituation: markSituation, situationMayHaveApplied: situationMayHaveApplied, noteRequest: noteRequest,
    listBeforeSituation: listBeforeSituation,
    applyProposal: applyProposal, applyItinerary: applyItinerary, applyEvent: applyEvent,
    applyDecisionScreen: applyDecisionScreen, needsSessionSync: needsSessionSync, tripChange: tripChange, knownQuestion: knownQuestion,
    noteItineraryVersion: noteItineraryVersion, frontProposal: frontProposal, closeProposal: close,
    NOTICE_MS: NOTICE_MS, RECONNECT_FIRST_MS: RECONNECT_FIRST_MS, RECONNECT_MAX_MS: RECONNECT_MAX_MS,
    reconnectDelay: reconnectDelay, createNotice: createNotice, serverNeededNotice: serverNeededNotice,
    notReadyNotice: notReadyNotice, railNotice: railNotice, wordsPlaceholder: wordsPlaceholder,
  };

  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.MateLogic = api;
})(this);
