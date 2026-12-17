/*
 * 새 화면(travel.html)의 규칙만 모은 순수 함수. DOM·통신을 쓰지 않는다(브라우저와 node --test가 같이 쓴다).
 * 값 이름은 계약 1.5.3을 따른다: 동행 solo·friends·family("연인과"는 friends), 분위기 relaxed·food·culture·view
 * (화면의 휴식=relaxed, 자연=view, 즉흥=skip). 질문 순서·주제 순서·코스 후보는 서버가 정하고 화면은 받은 대로 그린다.
 */
(function (root) {
  "use strict";

  var MAX_STOPS = 4; // schemas.MAX_STOPS: 목적지 포함 방문지 상한

  // [화면 ID, 라벨, 아이콘, 설명, 서버 값]. 서버 값이 그 질문의 보기에 없으면 버튼을 그리지 않는다.
  var PARTY = [
    ["solo", "혼자", "user-round", "내 페이스로", "solo"],
    ["couple", "연인과", "heart", "둘이서 나란히", "friends"],
    ["friends", "친구와", "users-round", "함께 즐기는 코스", "friends"],
    ["family", "가족과", "heart-handshake", "편하게 둘러볼 수 있게", "family"],
  ];
  var MOODS = [
    ["rest", "느긋한 휴식", "leaf", "풍경을 보며 잠시 쉬고 싶어요", "relaxed"],
    ["food", "맛집 중심", "utensils", "한 끼와 함께 동네를 즐기고 싶어요", "food"],
    ["culture", "문화와 산책", "landmark", "이야기가 있는 곳을 걷고 싶어요", "culture"],
    ["nature", "바다와 자연", "waves", "탁 트인 풍경을 보고 싶어요", "view"],
    ["any", "즉흥 여행", "shuffle", "발길 닿는 대로 가고 싶어요", "skip"],
  ];
  var RETURNS = [
    ["18", "오후 6시까지", "sunset", "해 지기 전에 돌아와요", "18:00"],
    ["21", "밤 9시까지", "moon", "저녁까지 여유 있게", "21:00"],
    ["24", "자정까지", "clock", "야경까지 보고 와요", "00:00"],
    ["any", "내일 아무 때나", "calendar-clock", "시간은 신경 쓰지 않아요", "unlimited"],
  ];
  var PREP = {
    companions: { ask: "누구와 함께 가세요?", hint: "“혼자”, “친구랑”, “가족과”처럼 말해 보세요.", rows: PARTY },
    mood: { ask: "오늘은 어떤 여행이 끌리세요?", hint: "“쉬고 싶어”, “맛집 가자”, “산책하고 싶어”처럼 말해 보세요.", rows: MOODS },
    return_by: { ask: "언제까지 집에 돌아오면 될까요?", hint: "“9시까지”, “자정까지”, “내일 아무 때나”처럼 말해 보세요.", rows: RETURNS },
  };
  var SKIP_ROW = ["skip", "건너뛰기", "skip-forward", "나중에 정할게요", "skip"];

  /**
   * 서버 질문(PendingQuestion)을 화면 질문으로. 버튼은 서버 보기(choices)에 있는 값만 만든다.
   * 준비 질문(동행·분위기·귀가)은 새 UI의 버튼 모양으로, 그 밖의 질문은 서버 라벨 그대로 그린다.
   * 버튼은 터치 턴(choice + observed.question_id)으로 보낸다(PATCH가 아니다, 계약 1.5.3).
   */
  function questionView(question) {
    if (!question || !question.question_id) return null;
    var values = (question.choices || []).map(function (c) { return c.value; });
    var prep = question.kind === "condition_value" && PREP[question.condition_key];
    var rows = prep ? prep.rows.slice() : [];
    if (values.indexOf("skip") >= 0 && !rows.some(function (r) { return r[4] === "skip"; })) rows.push(SKIP_ROW);
    // 서버 보기가 모두 화면 표에 있을 때만 새 UI 버튼. 하나라도 없으면(예: 오전·오후를 되묻는 [정오, 자정]) 서버 라벨 그대로.
    // 질문 ID는 해석하지 않는다.
    var known = !!prep && values.length > 0 && values.every(function (v) { return rows.some(function (r) { return r[4] === v; }); });
    if (!known) {
      return {
        key: question.condition_key || question.kind, ask: null, hint: "", questionId: question.question_id,
        options: (question.choices || []).map(function (c) {
          return { id: c.value, label: c.label, glyph: "circle-check", detail: "", value: c.value };
        }),
      };
    }
    return {
      key: question.condition_key, ask: prep.ask, hint: prep.hint, questionId: question.question_id,
      options: rows.filter(function (r) { return values.indexOf(r[4]) >= 0; }).map(function (r) {
        return { id: r[0], label: r[1], glyph: r[2], detail: r[3], value: r[4] };
      }),
    };
  }

  function find(conditions, key) {
    return (conditions || []).filter(function (c) { return c.key === key; })[0];
  }

  /** 원장 값을 화면 말로(답한 질문 줄·조건 배지). 모르는 값은 그대로. */
  function conditionText(c) {
    if (!c) return "";
    if (c.stated_unlimited && c.key === "return_by") return "내일 아무 때나";
    if (c.stated_unlimited) return "제한 없음";
    var rows = c.key === "companions" ? PARTY : c.key === "mood" ? MOODS : c.key === "return_by" ? RETURNS : null;
    var values = [].concat(c.value);
    if (!rows) return values.join(", ");
    return values.map(function (v) {
      if (c.key === "companions" && v === "friends") return "친구·연인과";
      var row = rows.filter(function (r) { return r[4] === v; })[0];
      return row ? row[1] : String(v);
    }).join(", ");
  }

  /** 조건 한 화면(조건 수정)의 고른 값 → PATCH. 바뀐 것만 보낸다(같은 값을 다시 보내도 서버가 거른다). */
  function planPatch(conditions, pick) {
    var sets = [], removes = [];
    var party = PARTY.filter(function (r) { return r[0] === pick.party; })[0];
    if (party) sets.push({ key: "companions", value: party[4], scope: "trip", source: "touch" });
    var moods = MOODS.filter(function (r) { return (pick.moods || []).indexOf(r[0]) >= 0 && r[4] !== "skip"; })
      .map(function (r) { return r[4]; });
    if (moods.length) sets.push({ key: "mood", value: moods.length === 1 ? moods[0] : moods, scope: "trip", source: "touch" });
    else if ((pick.moods || []).length && find(conditions, "mood")) removes.push("mood"); // 즉흥만 고르면 분위기를 지운다
    var back = RETURNS.filter(function (r) { return r[0] === pick.back; })[0];
    if (back) {
      var current = find(conditions, "return_by");
      var margin = current && typeof current.margin_min === "number" ? current.margin_min : null;
      sets.push(back[4] === "unlimited"
        ? { key: "return_by", value: null, stated_unlimited: true, scope: "trip", source: "touch" }
        : { key: "return_by", value: back[4], scope: "trip", source: "touch", margin_min: margin });
    }
    return { set: sets, remove: removes };
  }

  /** 원장 → 조건 한 화면의 처음 값. */
  function planFromLedger(conditions) {
    var pick = { party: "", moods: [], back: "" };
    var c = find(conditions, "companions");
    if (c) pick.party = c.value === "friends" ? "friends" : (PARTY.filter(function (r) { return r[4] === c.value; })[0] || [""])[0];
    var m = find(conditions, "mood");
    if (m) pick.moods = MOODS.filter(function (r) { return [].concat(m.value).indexOf(r[4]) >= 0; }).map(function (r) { return r[0]; });
    var b = find(conditions, "return_by");
    if (b) pick.back = b.stated_unlimited ? "any" : (RETURNS.filter(function (r) { return r[4] === b.value; })[0] || [""])[0];
    return pick;
  }

  /** 담을 수 있는 곳 수: 목적지가 있으면 목적지가 마지막 방문지로 붙어 하나 줄어든다(계약 1.5.3). */
  function pickLimit(conditions) {
    var destination = find(conditions, "destination");
    return MAX_STOPS - (destination && destination.value ? 1 : 0);
  }

  /** 담기·빼기. 상한이면 담지 않고 refused. */
  function togglePick(selected, id, limit) {
    if (selected.indexOf(id) >= 0) return { selected: selected.filter(function (x) { return x !== id; }), refused: false };
    if (selected.length >= limit) return { selected: selected, refused: true };
    return { selected: selected.concat(id), refused: false };
  }

  /** 맞춤 추천의 쪽: 서버 themes 순서 그대로, 주제마다 서버 목록 순서 그대로. themes가 없으면 한 쪽. */
  function themePages(list) {
    if (!list) return [];
    var cands = list.candidates || [];
    if (!list.themes || !list.themes.length) return [{ title: null, candidates: cands }];
    return list.themes.map(function (title) {
      return { title: title, candidates: cands.filter(function (c) { return c.theme === title; }) };
    });
  }

  /** 다음·이전 추천: 서버를 다시 부르지 않고 받은 주제 안에서 넘긴다. */
  function turnPage(index, count, step) {
    if (!count) return 0;
    return ((index + step) % count + count) % count;
  }

  function isSaved(c) {
    return c.origin === "saved_exact" || !!(c.place && c.place.data_source === "video");
  }

  /**
   * 탭별 후보: all = 서버 목록 순서, saved = 찜·영상에서 온 곳, pick = 지금 주제.
   * 주제 쪽(themes가 있을 때)에는 다른 주제에 든 찜도 함께 보인다: 이 주제의 찜 → 다른 주제의 찜 → 이 주제의 나머지.
   * 서버도 찜을 묶음 맨 앞에 두므로 찜끼리·나머지끼리는 서버 순서 그대로이고 번호(rank)도 서버 값이다.
   * 예: 시연 대본 05에서 경주 쪽(day: 월정교·불국사·…)에 실내 식당이라 rain에 든 찜 여미온도 보인다.
   * 묶음은 서버가 정한 그대로다(쪽 수·주제 제목은 바뀌지 않는다).
   */
  function tabCandidates(list, tab, page) {
    if (!list) return [];
    if (tab === "all") return list.candidates || [];
    if (tab === "saved") return (list.candidates || []).filter(isSaved);
    var pages = themePages(list);
    if (!pages.length) return [];
    var own = pages[turnPage(page, pages.length, 0)];
    if (!own.title) return own.candidates;
    var others = (list.candidates || []).filter(function (c) { return isSaved(c) && c.theme !== own.title; });
    return own.candidates.filter(isSaved).concat(others, own.candidates.filter(function (c) { return !isSaved(c); }));
  }

  /** 서버가 골라 둔 코스 후보 중 지금 목록에 있는 것(순서 그대로). */
  function coursePick(list) {
    if (!list || !list.course_pick) return [];
    var ids = (list.candidates || []).map(function (c) { return c.id; });
    return list.course_pick.filter(function (id) { return ids.indexOf(id) >= 0; });
  }

  // --- 코스 초안 방문지 줄 ------------------------------------------------------
  // 방문지 빼기(POST /v1/proposals/{id}/revise op=remove_stop)는 서버가 아직 받지 않는다(app/core.py: 409 INVALID_STATE
  // "방문지 빼기는 아직 할 수 없습니다", 음성도 "지금은 할 수 없어요"). 서버가 받기 전까지 [x 빼기] 버튼을 그리지 않는다.
  var CAN_REMOVE_STOP = false;

  /** 방문지 한 줄의 칸(travel.js stopRows, travel.css .gm-stop의 열과 같은 순서). 빼기를 못 하면 끌기 손잡이도 없다. */
  function stopCells(canRemove) {
    var cells = ["node", "photo", "text"];
    return canRemove ? cells.concat("remove", "drag") : cells;
  }

  // --- 사진 ---------------------------------------------------------------
  // assets/places/<place_id>.jpg(tour-<contentid>.jpg, places-16 이름 규칙)를 먼저 찾는다. 없으면 예전 이름
  // <DB번호>_<이름>.jpg(DB번호 = place_id 끝의 숫자, tour-3367497 → 3367497), 그다음 이름으로 찾는다.
  // 사진은 저장소에 없다(.gitignore). 아무것도 없으면 기본 그림을 쓴다.

  /** http.server 폴더 목록 HTML이나 index.json(파일명 배열)에서 사진 파일명을 뽑는다. */
  function photoFiles(text) {
    var names = [];
    try {
      var data = JSON.parse(text);
      if (Array.isArray(data)) return data.filter(function (n) { return typeof n === "string" && /\.(jpe?g|png|webp)$/i.test(n); });
    } catch (error) { /* HTML 목록 */ }
    var re = /href="([^"?#]+\.(?:jpe?g|png|webp))"/gi, m;
    while ((m = re.exec(String(text || "")))) {
      var name = m[1].split("/").pop();
      try { name = decodeURIComponent(name); } catch (error) { /* 그대로 */ }
      if (names.indexOf(name) < 0) names.push(name);
    }
    return names;
  }

  function squash(text) { return String(text || "").replace(/\s+/g, "").normalize("NFC"); }

  var ID_FILE = /^[a-z]+-\d+\.[^.]+$/i; // place_id 이름의 사진(tour-126166.jpg). 이름 맞추기에서는 뺀다.

  /**
   * 후보·정류지의 사진 파일명. <place_id>.jpg가 있으면 그것, 아니면 DB번호가 맞는 것, 아니면 이름이 같은 것,
   * 없으면 null(기본 그림).
   */
  function photoFor(placeId, name, files) {
    files = files || [];
    var id = String(placeId || "");
    if (id && files.indexOf(id + ".jpg") >= 0) return id + ".jpg";
    var num = (id.match(/(\d+)$/) || [])[1];
    var hit = null;
    if (num) hit = files.filter(function (f) { return f.indexOf(num + "_") === 0; })[0];
    if (!hit && name) {
      var target = squash(name);
      hit = files.filter(function (f) {
        if (ID_FILE.test(f)) return false;
        var bare = squash(f.replace(/\.[^.]+$/, "").replace(/^\d+_/, ""));
        return bare && (bare === target || target.indexOf(bare) >= 0 || bare.indexOf(target) >= 0);
      })[0];
    }
    return hit || null;
  }

  // --- 화면 동작(ui_action) --------------------------------------------------

  /** 지금 화면에서 할 수 있는 화면 동작 이름(observed.ui_actions). */
  function uiActions(view) {
    if (view === "places") return ["next_recommendation", "prev_recommendation", "show_all_places", "show_recommended"];
    return [];
  }

  var QUESTION_TTL_MS = 60000; // 서버는 처음 물은 지 60초가 지난 질문을 버린다(dev-a-rules 승인 규칙)
  var REPLY_GRACE_MS = 2000;   // 마지막 답 뒤 추천(candidates.ready)이 올 때까지 기다리는 시간

  /**
   * 준비 화면에 무엇을 보일지. ask = 질문과 보기, checking = 답을 확인하는 중, expired = 질문이 지나갔다(다시 받기),
   * preparing = 세 답이 모여 추천을 기다린다. 질문 시각은 화면이 그 질문을 처음 받은 때(서버보다 늦거나 같다).
   * s: {question, questionAt, now, turnPending, expired, prepDone, replyAt}
   */
  function setupState(s) {
    var fresh = !!s.question && s.now - (s.questionAt || 0) < QUESTION_TTL_MS;
    if (fresh) return "ask";
    if (s.turnPending) return "checking";
    if (s.question || s.expired) return "expired";
    if (!s.prepDone && s.now - (s.replyAt || 0) >= REPLY_GRACE_MS) return "expired";
    return "preparing";
  }

  /**
   * 준비 질문(동행·분위기·귀가)이 열려 있으면 홈·조건·질문 화면에서 질문 화면으로 따라간다.
   * 다만 사용자가 그 질문을 두고 직접 다른 화면으로 간 경우(leftId = 그때 열려 있던 question_id)에는
   * 같은 질문으로 되돌리지 않는다(홈 버튼·되돌아가기가 질문 화면으로 튕기던 문제). 새 질문이 오면 다시 따라간다.
   */
  function viewForQuestion(view, question, leftId) {
    var q = question;
    var prep = !!q && q.kind === "condition_value" && ["companions", "mood", "return_by"].indexOf(q.condition_key) >= 0;
    if (!prep || ["mates", "home", "hello", "plan", "setup"].indexOf(view) < 0) return view;
    if (leftId && q.question_id === leftId) return view;
    return "setup";
  }

  /** 응답의 질문이 변경안을 가리키면(pending_question.proposal_id) 코스 화면으로, 아니면 지금 화면 그대로. */
  function viewForReply(view, question) {
    if (question && question.proposal_id && view !== "finish") return "review";
    return view;
  }

  // --- 주행·도착·마무리(대본 08, 시연용) ----------------------------------------
  // 서버는 도착을 판정하지 않는다(app/drive.py). [도착]은 화면 상태(arrivedAt = 도착을 누른 때의 stop_index)일 뿐이고,
  // 서버에 가는 것은 [다음 장소로 출발](POST /v1/trips/{id}/depart)과 [여행 마무리](POST .../end)뿐이다.

  /** 낱말 뒤에 '으로/로'(받침이 없거나 ㄹ이면 '로'). 한글이 아니면 '로'. */
  function toward(word) {
    var w = String(word || "");
    var code = w.charCodeAt(w.length - 1) - 0xac00;
    if (!(code >= 0 && code <= 11171)) return w + "로";
    var last = code % 28;
    return w + (last === 0 || last === 8 ? "로" : "으로");
  }

  /** 출발지 이름의 첫 낱말("울산 태화강역" → "울산"). */
  function homeTown(startName) {
    return String(startName || "").trim().split(/\s+/)[0] || "집";
  }

  /**
   * 지금 구간. 다음 목적지는 확정 일정의 첫 정류지와 서버 Trip.progress.stop_index로 정한다(Stop.visited는 보지 않는다).
   * 출발 전(progress 없음)이면 첫 방문지로 가는 중이고, stop_index == stops.length면 귀가 구간이다.
   * arrived는 화면 상태: 도착을 누른 때의 구간(arrivedAt)이 지금 구간과 같을 때만 참이다(출발하면 저절로 풀린다).
   */
  function driveLeg(itinerary, progress, arrivedAt) {
    var stops = (itinerary && itinerary.stops) || [];
    var raw = progress && typeof progress.stop_index === "number" ? progress.stop_index : 0;
    var index = Math.max(0, Math.min(stops.length, raw));
    var home = index >= stops.length;
    return {
      index: index, total: stops.length, stop: home ? null : stops[index], home: home,
      last: !home && index === stops.length - 1, arrived: arrivedAt === index,
    };
  }

  /** 주행 카드 위 글: "목적지 · k/N 구간"(N = 방문지 수), 귀가 구간은 "귀가 구간". */
  function legLabel(leg) {
    return leg.home ? "귀가 구간" : "목적지 · " + (leg.index + 1) + "/" + leg.total + " 구간";
  }

  function stayMinutes(stop) {
    var d = stop ? (new Date(stop.depart) - new Date(stop.arrive)) / 60000 : NaN;
    return isFinite(d) && d >= 0 ? Math.round(d) : null;
  }

  /**
   * 도착 카드. 도착하지 않았으면 null. 방문지: 머묾 분과 [다음 장소로 출발](마지막 방문지는 [울산으로 출발], 출발지 이름에서).
   * 귀가(출발지) 도착: [여행 마무리].
   */
  function arrivalCard(leg, startName) {
    if (!leg || !leg.arrived) return null;
    if (leg.home) {
      return { kind: "end", label: "귀가 · 도착", placeId: null, stay: null, action: "여행 마무리" };
    }
    return {
      kind: "depart", label: "도착 · " + (leg.index + 1) + "/" + leg.total, placeId: leg.stop.place_id,
      stay: stayMinutes(leg.stop), action: leg.last ? toward(homeTown(startName)) + " 출발" : "다음 장소로 출발",
    };
  }

  /**
   * depart 응답(Trip)의 진행 상태를 받는다. 다른 여행의 응답, progress가 없는 응답, 지금보다 앞선(stop_index가 작은)
   * 늦은 응답은 버리고 지금 것을 둔다. 같은 request_id를 다시 보내 받은 같은 응답은 그대로 받아도 같다.
   */
  function newerProgress(current, trip, tripId) {
    if (!trip || trip.id !== tripId || !trip.progress || typeof trip.progress.stop_index !== "number") return current || null;
    if (current && current.stop_index > trip.progress.stop_index) return current;
    return trip.progress;
  }

  /**
   * 말로 한 출발: 서버가 depart를 반영한 턴(turn.state speaking, reply.template_id "ack.depart")이면 다음 진행 상태
   * (stop_index + 1, 출발 전이면 1, 방문지 수를 넘지 않는다)를 돌려주고, 아니면 null.
   * 서버 core._op_depart가 버튼과 같이 한 칸 올리므로 화면도 한 칸 올린다(응답 Trip이 WS에 오지 않는다).
   * seen = 이미 센 turn_id 목록: 같은 턴은 한 번만 센다. speaking만 보므로 processing·cancelled·failed는 세지 않는다.
   * 끼어들기로 talk가 버린 턴도 서버에는 반영돼 있으니 talk.turnState 앞에서 부른다(onReply에서 부르지 않는다).
   */
  function voiceDepart(progress, event, seen, stopCount) {
    var data = event && event.type === "turn.state" ? event.data : null;
    if (!data || data.state !== "speaking" || !data.reply || data.reply.template_id !== "ack.depart") return null;
    if (!data.turn_id || (seen || []).indexOf(data.turn_id) >= 0) return null;
    var raw = progress && typeof progress.stop_index === "number" ? progress.stop_index : 0;
    var next = raw + 1;
    if (typeof stopCount === "number") next = Math.min(stopCount, next);
    return { stop_index: next, at_stop: false };
  }

  /**
   * 마무리 화면의 방문 목록: 확정 코스의 방문지를 코스 순서대로(시연용 대체).
   * 서버 요약(TripSummary.visits, 고정 요약)은 쓰지 않는다: 시연 주행은 실제 도착을 기록하지 않는다.
   */
  function courseVisits(itinerary) {
    return ((itinerary && itinerary.stops) || []).map(function (s) {
      return { place_id: s.place_id, arrive: s.arrive, place: s.place || null };
    });
  }

  // --- 명세 앞·뒤 화면: S1 메이트 4종 홈, S2 Travel 인사, S15 엔딩, 하단 자막 바 ----------------------
  // 이름·문구는 서비스 흐름 명세와 디자인 기준(UI.html)을 따른다. 카드 순서·설명·기본 동작(M01~M10)은 UI.html 장면 1.

  /** 사용자 이름 기본값(명세: 시연 사용자 "성민"). 설정값(?user=)이 있으면 그것을 쓴다. */
  var USER_NAME = "성민";
  var USER_NAME_MAX = 10;

  /** 설정값을 화면 이름으로: 앞뒤 공백·제어 문자를 지우고 10자까지. 비면 기본값. */
  function userName(raw) {
    var name = String(raw == null ? "" : raw).replace(/[\u0000-\u001f\u007f<>]/g, "").trim().slice(0, USER_NAME_MAX).trim();
    return name || USER_NAME;
  }

  // [메이트 키, 이름, 카드 설명, 서버 모드, 기본 동작, 고르기 직전(hover·포커스) 동작, 눈 감기]
  var MATES = [
    ["Content", "Content Mate", "음악을 듣고 싶을 때", "content", "M01", "M03", false],
    ["Care", "Care Mate", "잠깐 쉬고 싶을 때", "care", "M01", "M01", true],
    ["ThinQ", "ThinQ Mate", "집 안 가전이 궁금할 때", "thinq", "M07", "M05", false],
    ["Travel", "Travel Mate", "가볍게 떠나고 싶을 때", "travel", "M02", "M08", false],
  ];

  function mateRow(key) {
    return MATES.filter(function (m) { return m[0] === key; })[0] || null;
  }

  /** 서버 모드(daily·travel·care·content·thinq) → 메이트 키. daily(홈)와 모르는 값은 Travel(이 화면의 주인공). */
  function mateForMode(mode) {
    var row = MATES.filter(function (m) { return m[3] === mode; })[0];
    return row ? row[0] : "Travel";
  }

  /** 카드 그림의 표정: 평소 동작, hover·포커스면 명세의 표정 변화(Care는 눈 감음, Travel은 기뻐하기). */
  function mateFace(key, hovered) {
    var row = mateRow(key);
    if (!row) return { move: "M01", sleep: false };
    return hovered ? { move: row[5], sleep: row[6] } : { move: row[4], sleep: false };
  }

  /**
   * S1 카드를 골랐을 때 할 일. mode = PUT /v1/sessions/{id}/mode로 보낼 값(null이면 부르지 않는다), view = 갈 화면.
   * Travel + 진행 중 여행 없음: 모드를 바꾸지 않고 S2로. 서버는 travel로 바꿀 때 여행이 없으면 새로 만들므로, 여기서
   * 바꾸면 확정 대본 01("여행 모드 시작해")이 "이미 여행 모드"로 끝나고 첫 질문이 나오지 않는다.
   * Travel + 진행 중 여행 있음: travel로 바꾸고 이어가기 홈으로. 이때 PUT은 새 여행을 만들지 않고 "하던 여행을 이어서
   * 할게요."로 돌아오는 안전한 연산이다. 부르지 않으면 Care 등을 눌렀다 돌아온 뒤에도 서버가 그 모드라 추천이 409가 되고,
   * 걸린 mode_switch 질문에 "아니" 한마디로 여행이 끝날 수 있다.
   * Content·Care·ThinQ는 서버 모드만 바꾸고 이 화면에 머문다(모드 화면은 다음 작업).
   */
  function mateChoice(key, tripActive) {
    var row = mateRow(key);
    if (!row) return { mode: null, view: "mates" };
    if (row[3] === "travel") return tripActive ? { mode: "travel", view: "home" } : { mode: null, view: "hello" };
    return { mode: row[3], view: "mates" };
  }

  /** S2 인사 문장(명세 그대로). 화면 제목은 이 문장을 줄 나눔만 해서 쓴다. */
  function greeting(name) {
    return userName(name) + " 님, 반가워요. 오늘 여행은 제가 도울게요!";
  }

  var ENDING = { title: "LG AI Mate", line: "내 상황에 맞춰 켜는 친구" };

  /** 여행 없이 볼 수 있는 화면. 나머지는 진행 중 여행이 없으면 여행 홈으로 돌린다. */
  var TRIPLESS_VIEWS = ["mates", "hello", "tv", "home", "finish", "ending"];
  function guardView(view, tripActive) {
    if (tripActive || TRIPLESS_VIEWS.indexOf(view) >= 0) return view;
    return "home";
  }

  /** 되돌아가기의 목적지. 맨 앞 화면(S1)과 엔딩에는 되돌아가기가 없다(null). */
  var BACK = { hello: "mates", tv: "hello", home: "mates", setup: "home", plan: "home", places: "plan", review: "places", course: "places", finish: "home" };
  function backTarget(view) {
    if (view === "mates" || view === "ending") return null;
    return BACK[view] || "mates";
  }

  var CAPTION_USER_MS = 4000; // 사용자가 말을 마친 뒤 메이트가 답하기 전까지 자막에 남기는 시간
  var CAPTION_MATE_MS = 6000; // 소리를 껐을 때 메이트 말을 자막에 남기는 시간(읽는 소리가 없어 '말하는 중'이 오지 않는다)

  function within(at, now, ms) {
    return typeof at === "number" && typeof now === "number" && now - at >= 0 && now - at < ms;
  }

  /**
   * 하단 중앙 자막 바(명세 0절): 사용자 발화는 "성민 …", 메이트 발화는 "Travel Mate …", 발화가 없으면 null(미디어 플레이어).
   * s = { listening, partial, speaking, mateText, mateAt, sound, userText, userAt, userTouch, now, userName, mateName }.
   * 듣는 중의 부분 인식 > 메이트가 말하는 중 > 방금 끝난 말(CAPTION_USER_MS·CAPTION_MATE_MS 안, 더 나중 것) 순서로 고른다.
   * 보기 버튼 터치(userTouch)는 사용자 발화가 아니라 자막에 띄우지 않는다. 소리를 껐으면(sound === false) 메이트 말이
   * 읽히지 않으므로 받은 때(mateAt)부터 CAPTION_MATE_MS 동안 자막에 둔다.
   */
  function caption(s) {
    var o = s || {};
    var user = userName(o.userName);
    var mate = o.mateName || "Travel Mate";
    if (o.listening && o.partial) return { who: "user", name: user, text: String(o.partial) };
    if (o.speaking && o.mateText) return { who: "mate", name: mate, text: String(o.mateText) };
    var said = !o.userTouch && o.userText && within(o.userAt, o.now, CAPTION_USER_MS);
    var silent = o.sound === false && o.mateText && within(o.mateAt, o.now, CAPTION_MATE_MS);
    if (silent && (!said || o.mateAt >= o.userAt)) return { who: "mate", name: mate, text: String(o.mateText) };
    if (said) return { who: "user", name: user, text: String(o.userText) };
    return null;
  }

  /** 캐릭터 옆 말풍선: 말하는 중이고 듣는 중이 아닐 때만. 질문 화면(setup)은 제목·자막에 같은 문장이 있어 숨긴다. */
  function bubbleShown(view, speaking, text, listening) {
    return !!(speaking && text && !listening && view !== "setup");
  }

  // --- U3 TV 시청 목록(S3, 시연 예시) -------------------------------------------
  // 목록·영상·감지 장소는 시연용 고정 데이터다(화면에 "시연 예시"로 적는다). 시청 시간은 이 고정 데이터의 글이고
  // 화면이 계산하지 않는다. 장소 이름은 서버 목록에 있으면 서버 값, 없으면 고정 데이터. 거리·시간 줄은 서버 값이
  // 없으므로 그리지 않는다. 월정교(tour-2603509)는 지역 파일(demo16.json)의 saved에 이미 있어 찜 호출을 하지 않는다.
  var TV = {
    source: "거실 TV · webOS 시청 목록",
    title: "어제 이 영상을 보셨어요",
    note: "시청 기록 연동에 동의한 계정이에요. 목록은 시연 예시예요.",
    videos: [
      { id: "bridge", title: "경주 하루 걷기 여행", watched: "어제 저녁 · 42분 시청", place_id: "tour-2603509", name: "월정교" },
      { id: "jusangjeolli", title: "동해 바다 드라이브", watched: "어제 저녁 · 18분 시청", place_id: "tour-2614515", name: "양남 주상절리" },
      { id: "donggung", title: "밤에 더 예쁜 여행지", watched: "어제 저녁 · 11분 시청", place_id: "tour-128526", name: "동궁과 월지" },
    ],
    scene: "월정교가 나온 장면",
    spot: { place_id: "tour-2603509", name: "월정교", plain: "남천을 가로지르는 복원 목조 다리" },
  };

  /** 서버 후보 목록에서 그 장소의 이름(없으면 null). */
  function serverName(list, placeId) {
    var hit = ((list && list.candidates) || []).filter(function (c) { return c.place_id === placeId; })[0];
    return hit && hit.place && hit.place.name ? hit.place.name : null;
  }

  /**
   * U3 화면 모델. step 0 = 영상 목록과 플레이어(제목·[영상 속 장소 찾기]), 1 = 장면 칩과 감지 장소 카드.
   * 첫 영상만 누를 수 있다(UI.html 장면 3). 카드 이름은 서버 목록 값 > 고정 데이터, 거리·시간은 없다(null).
   */
  function tvView(step, list) {
    var found = step >= 1;
    return {
      source: TV.source, title: TV.title, note: TV.note, demo: true,
      videos: TV.videos.map(function (v, i) {
        return { id: v.id, title: v.title, watched: v.watched, place_id: v.place_id, name: v.name, enabled: i === 0, pressed: i === 0 && found };
      }),
      playing: TV.videos[0].title,
      chip: found ? TV.scene : null,
      offer: found ? { place_id: TV.spot.place_id, name: serverName(list, TV.spot.place_id) || TV.spot.name, plain: TV.spot.plain, distance: null } : null,
    };
  }

  /**
   * U3 [여행 후보에 넣기]: 찜 호출 없이 다음 화면. 진행 중 여행의 지금 목록에 그 장소가 있으면 장소 화면(S4)의
   * '영상 찜' 탭, 여행은 있지만 목록에 없으면 이어가기(resume), 여행이 없으면 기존 시작 경로(start = 여행 조건 고르기).
   */
  function tvAdd(tripActive, list, listCurrent) {
    if (!tripActive) return { go: "start" };
    if (listCurrent && serverName(list, TV.spot.place_id) !== null) return { go: "places", tab: "saved" };
    return { go: "resume" };
  }

  // --- U6 출발 전 확인(S8, 계약 1.6 advisories) ----------------------------------
  var ADVISORY_GLYPH = { rain: "cloud-rain" };
  var ADVISORY_NOTE = "날씨는 시연 예시이고, 실시간 교통은 반영하지 않았어요.";

  /**
   * [승인하고 출발] 전에 띄울 모달. 변경안에 알아보는 종류(kind)의 advisories가 있을 때만 모델, 없으면 null(바로 승인).
   * 문장은 서버 text 그대로(숫자를 만들지 않는다). 모르는 kind와 글이 빈 것은 무시한다(계약 1.6 화면 규칙).
   * note는 시연 자료(simulated)로 만든 안내가 하나라도 있을 때만. 모달은 안내일 뿐이고, [그래도 확정]이 평소 승인을 보낸다.
   */
  function departCheck(proposal) {
    var items = ((proposal && proposal.advisories) || []).filter(function (a) {
      return a && ADVISORY_GLYPH[a.kind] && typeof a.text === "string" && a.text.trim();
    });
    if (!items.length) return null;
    return {
      title: "출발 전에 확인해 주세요",
      items: items.map(function (a) { return { glyph: ADVISORY_GLYPH[a.kind], text: a.text }; }),
      note: items.some(function (a) { return a.simulated === true; }) ? ADVISORY_NOTE : null,
      edit: "다시 설정", confirm: "그래도 확정",
    };
  }

  var api = {
    USER_NAME: USER_NAME, userName: userName, MATES: MATES, mateForMode: mateForMode, mateFace: mateFace,
    mateChoice: mateChoice, greeting: greeting, ENDING: ENDING, guardView: guardView, backTarget: backTarget,
    CAPTION_USER_MS: CAPTION_USER_MS, CAPTION_MATE_MS: CAPTION_MATE_MS, caption: caption, bubbleShown: bubbleShown,
    TV: TV, tvView: tvView, tvAdd: tvAdd, departCheck: departCheck, ADVISORY_NOTE: ADVISORY_NOTE,
    MAX_STOPS: MAX_STOPS, PARTY: PARTY, MOODS: MOODS, RETURNS: RETURNS,
    toward: toward, homeTown: homeTown, driveLeg: driveLeg, legLabel: legLabel, stayMinutes: stayMinutes,
    arrivalCard: arrivalCard, newerProgress: newerProgress, voiceDepart: voiceDepart, courseVisits: courseVisits,
    questionView: questionView, conditionText: conditionText, planPatch: planPatch, planFromLedger: planFromLedger,
    pickLimit: pickLimit, togglePick: togglePick, themePages: themePages, turnPage: turnPage, isSaved: isSaved,
    tabCandidates: tabCandidates, coursePick: coursePick, photoFiles: photoFiles, photoFor: photoFor,
    CAN_REMOVE_STOP: CAN_REMOVE_STOP, stopCells: stopCells,
    uiActions: uiActions, viewForReply: viewForReply, viewForQuestion: viewForQuestion,
    QUESTION_TTL_MS: QUESTION_TTL_MS, REPLY_GRACE_MS: REPLY_GRACE_MS, setupState: setupState,
  };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.MateFlow = api;
})(this);
