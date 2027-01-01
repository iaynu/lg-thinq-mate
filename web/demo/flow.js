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
    ["any", "즉흥 여행", "shuffle", "발길 닿는 대로 가고 싶어요", "skip"], // 명세 "축제 여행"은 서버 말 규칙(prep_answers "즉흥")과 계약 BRIDGE.md 1.5.3 때문에 두지 않는다
  ];
  // 기분 카드 사진(UI 시제품 UI.html과 같은 사진). 파일이 없으면 화면이 그라데이션 그림으로 남는다.
  function moodPhoto(id) {
    return MOODS.some(function (r) { return r[0] === id; }) ? "assets/moods/" + id + ".jpg" : null;
  }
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

  /**
   * 코스 카드(ride.js compare)에 붙일 한 줄: 왜 이 묶음인지(화면이 묶은 규칙 그대로)와 첫 곳까지 이동 시간(서버 travel_min 그대로).
   * items: 서버 후보(place, travel_min, origin). 서버 칸이 없으면 그 줄만 비운다(값을 지어내지 않는다).
   */
  var COURSE_REASON = { "취향 맞춤": "고른 곳 위주로 짰어요", "여유롭게": "가까운 곳부터 가볍게 둘러봐요", "다채롭게": "서로 다른 종류를 섞었어요" };
  /** 화면에 보이는 장소 이름에서 끝의 [꼬리표]를 뺀다(logic.js stripPlaceTag와 같은 규칙. ride.js는 flow.js만 쓴다). 비면 원래 이름. */
  function placeLabel(name) {
    var s = String(name == null ? "" : name), t = s.replace(/\s*\[[^\]]*\]\s*$/, "").trim();
    return t || s;
  }
  function courseNote(name, items) {
    var list = items || [];
    var first = list[0];
    var min = first && typeof first.travel_min === "number" && isFinite(first.travel_min) ? Math.round(first.travel_min) : null;
    var firstName = first && first.place && first.place.name ? first.place.name : "";
    var saved = list.some(function (c) { return c && c.origin === "saved_exact"; });
    var reason = COURSE_REASON[name] || "";
    if (reason && saved) reason += " · 영상 찜한 곳 포함";
    return { reason: reason, travel: min !== null ? (firstName ? "첫 곳 " + placeLabel(firstName) + "까지 " : "첫 곳까지 ") + "약 " + min + "분" : "" };
  }

  /**
   * 말로 답해 장부가 바뀌었을 때, 화면에서 직접 고른 칸은 두고 장부에서 새로 바뀐 칸(prev → next)만 말한 값으로 바꾼다.
   * (예: 동행을 손으로 고른 뒤 "밤 9시까지"라고 말하면 귀가 버튼만 장부 값으로 켜진다.)
   */
  function mergePlan(local, prev, next) {
    var out = { party: local.party, moods: (local.moods || []).slice(), back: local.back };
    if (next.party !== prev.party) out.party = next.party;
    if (JSON.stringify(next.moods) !== JSON.stringify(prev.moods)) out.moods = next.moods.slice();
    if (next.back !== prev.back) out.back = next.back;
    return out;
  }

  /** "고른 여행" 요약 글: 동행, 분위기, 귀가 시각 순. 아무것도 안 골랐으면 안내 문장. */
  function planSummary(p) {
    var party = PARTY.filter(function (r) { return r[0] === p.party; })[0];
    var back = RETURNS.filter(function (r) { return r[0] === p.back; })[0];
    var moods = (p.moods || []).map(function (id) { return (MOODS.filter(function (r) { return r[0] === id; })[0] || [])[1]; }).filter(Boolean);
    var parts = [party && party[1], moods.join(", "), back && back[1]].filter(Boolean);
    return parts.length ? parts.join(", ") : "동행과 분위기를 골라 주세요.";
  }

  /**
   * 코스 비교(A·B·C 카드)가 떠 있을 때 말·글이 가리키는 카드 번호(0부터). 모호하거나 못 알아보면 -1(가로채지 않는다).
   * names: 지금 화면 카드 이름(예: ["취향 맞춤", "가볍게", "다채롭게"]). 서버는 쓰지 않는다(화면이 먼저 알아보는 말).
   * 규칙: 묻는 말·되묻는 말(?, 어때, 뭐, 알려, 비교, 설명, 차이, 왜, 보여)은 가로채지 않고,
   * 카드를 가리키는 말(A·B·C, 에이·비·씨, 첫째·둘째·셋째, 1·2·3번, 카드 이름)이 코스·번·로 같은 꼬리나 고르는 말(할게…)과 함께 있을 때만,
   * 그리고 정확히 한 카드만 가리킬 때만 센다.
   */
  var COURSE_ASK = /[?？]|어때|어떤|뭐|무엇|알려|비교|설명|차이|왜|보여|궁금/;
  var COURSE_CUE = /할게|할래|하자|할까|하고싶|해줘|해주세요|해요|줄래|주세요|줘|선택|골라|고를|갈게|가자|가줘|확인|진행|결정|정할|정해/;
  var COURSE_ALIAS = [
    { latin: "a", ko: "에이", ord: "첫|일", digit: "1" },
    { latin: "b", ko: "비", ord: "두|이", digit: "2" },
    { latin: "c", ko: "씨", ord: "세|삼", digit: "3" },
  ];
  function courseFromSpeech(text, names) {
    var count = (names || []).length;
    if (!count || typeof text !== "string") return -1;
    var s = text.toLowerCase().replace(/[\s.,!~"'“”‘’]/g, "");
    if (!s || COURSE_ASK.test(s)) return -1;
    var cue = COURSE_CUE.test(s);
    var hit = [];
    // pattern: 카드를 가리키는 말(꼬리 없음). 꼬리가 코스·안·쪽·으로·로면 가리키는 말, 나머지가 "요"뿐이면 그 말만 한 것(예: "세 번째")으로 센다.
    function point(i, pattern, needTail) {
      // 꼬리 "코스로"·"안으로"도 한 덩어리로 본다("비 코스로": 고르는 말 없이 "…로"만 붙은 말)
      var m = new RegExp(pattern + "(코스(?:으로|로)?|안(?:으로)?|쪽(?:으로)?|으로|로|번코스)?").exec(s);
      if (!m) return;
      var tail = m[m.length - 1];
      var rest = s.replace(m[0], "");
      var bare = /^(이?요|입니다|이에요|예요)?$/.test(rest);
      var to = /로$/.test(tail || "");
      if (needTail && !tail && !bare) return;
      if (hit.indexOf(i) < 0 && i < count && (cue || to || bare)) hit.push(i);
    }
    COURSE_ALIAS.slice(0, count).forEach(function (a, i) {
      point(i, "(?:^|[^a-z0-9])" + a.latin, true);
      point(i, "(?:^|[^가-힣]|코스)" + a.ko, true); // "코스 씨로 하자": 받아쓰기가 C를 "씨"로 적고 "코스"를 앞에 둔 말
      point(i, "(?:" + a.ord + ")(?:번째|째)", true);
      point(i, "(?:^|[^0-9])" + a.digit + "번(?:째)?", true);
    });
    point(0, "첫째", true); point(1, "둘째", true); point(2, "셋째", true);
    (names || []).forEach(function (name, i) {
      var n = String(name).toLowerCase().replace(/\s/g, "").split("").map(function (ch) { return "\^$.*+?()[]{}|".indexOf(ch) >= 0 ? "\\" + ch : ch; }).join("");
      if (n) point(i, n, false);
    });
    return hit.length === 1 ? hit[0] : -1;
  }

  /**
   * 코스 비교 화면 아래 버튼과 같은 말(닫힌 문구, 띄어쓰기·문장부호·끝의 "요"는 보지 않는다). 없으면 null.
   * confirm = [코스 확인](지금 고른 카드로 코스 초안을 만든다. 승인이 아니다), settings = [조건 수정], manual = [직접 담기].
   * 묻는 말(?)은 버튼이 아니다. "응"·"좋아"처럼 무엇을 하라는지 없는 말은 넣지 않는다(서버가 승인 질문의 답으로만 읽는다).
   */
  var COURSE_BUTTONS = {
    confirm: ["그렇게해", "그렇게해줘", "그렇게하자", "그렇게할게", "응그렇게해", "좋아그렇게해", "그걸로해", "그걸로해줘",
      "그걸로할게", "그걸로하자", "이걸로해", "이걸로해줘", "이걸로할게", "이걸로하자", "이걸로확인해줘", "이걸로확인",
      "이코스로해", "이코스로해줘", "이코스로할게", "이코스로하자", "코스확인", "코스확인해줘", "이코스확인해줘", "확인해줘"],
    settings: ["조건수정", "조건수정할래", "조건수정할게", "조건수정해줘", "조건바꿀래", "조건바꿀게", "조건바꿔줘",
      "조건다시정할래", "조건고칠래"],
    manual: ["직접담기", "직접담을래", "직접담을게", "직접고를래", "직접고를게", "내가담을래", "내가고를래", "내가직접고를래",
      "내가직접담을래", "직접선택할래"],
  };
  function courseActionFromSpeech(text) {
    if (typeof text !== "string" || /[?？]/.test(text)) return null;
    var s = text.replace(/[\s.,!~"'“”‘’]/g, "").replace(/주세요$/, "줘").replace(/요$/, "");
    for (var kind in COURSE_BUTTONS) if (COURSE_BUTTONS[kind].indexOf(s) >= 0) return kind;
    return null;
  }

  /**
   * 코스 비교 화면(초안 전)에서 장소 빼기·추가 말("첨성대 빼 줘", "대릉원도 넣어 줘"). {op: "remove"|"add", name} 또는 null.
   * 초안이 없으면 서버는 이 말로 코스를 바꾸지 못한다(2026-12-22 평가 화면 건): 화면이 [코스 확인]과 같은 길로 초안을 먼저
   * 만들고 같은 말을 다시 보낸다(travel.js). 이름이 없는 말·묻는 말·코스·조건·번호, 빼기와 더하기를 한 말에 한 것은 null(서버 몫).
   */
  var EDIT_REMOVE = /^(.+?)(?:은|는|을|를)?(?:빼줘|빼고가자|빼고가|빼자|빼|제외해줘|제외하자|제외해|제외)$/;
  var EDIT_ADD = /^(.+?)(?:을|를|도)?(?:추가해줘|추가하자|추가해|추가|넣어줘|넣자|넣어|더해줘)$/;
  var EDIT_NOT_PLACE = /코스|조건|카드|번째|[0-9]번|한곳|하나|아무|빼고|말고|대신|그리고/;
  function courseEditFromSpeech(text) {
    if (typeof text !== "string" || /[?？]/.test(text)) return null;
    var raw = text.trim().replace(/[.,!~"'“”‘’]+$/g, "").trim();
    var s = raw.replace(/\s+/g, "").replace(/주세요$/, "줘").replace(/요$/, "");
    var m = EDIT_REMOVE.exec(s), op = "remove";
    if (!m) { m = EDIT_ADD.exec(s); op = "add"; }
    if (!m || m[1].length < 2 || EDIT_NOT_PLACE.test(m[1])) return null;
    // 이름은 말한 띄어쓰기 그대로("성심당 본점"): 붙여 쓴 이름 글자 수만큼 원래 말에서 되찾는다
    var name = "", count = 0;
    for (var i = 0; i < raw.length && count < m[1].length; i++) { name += raw[i]; if (!/\s/.test(raw[i])) count++; }
    return { op: op, name: name.trim() };
  }

  /**
   * 말한 빼기·추가를 지금 고른 카드로 할 수 있는가. 고른 카드가 없으면 false. 빼는 곳이 고른 카드에 없고 다른 카드에만
   * 있으면 어느 카드인지 모호하다: false(서버로 가서 되묻는다). 어느 카드에도 없는 곳·더하기는 true(서버 응답 그대로).
   * cards: 카드마다 장소 이름 목록(ride.js coursePlaces). 이름은 꼬리표([영상 찜])와 띄어쓰기를 빼고 서로 포함되면 같은 곳.
   */
  function courseEditTarget(edit, cards, selected) {
    if (!edit || !cards || !cards[selected]) return false;
    if (edit.op !== "remove") return true;
    var key = String(edit.name).replace(/\s/g, "");
    function has(names) {
      return (names || []).some(function (n) {
        var label = placeLabel(n).replace(/\s/g, "");
        return !!label && (label.indexOf(key) >= 0 || key.indexOf(label) >= 0);
      });
    }
    if (has(cards[selected])) return true;
    return !cards.some(has);
  }

  /** 초안을 만든 뒤 보낼 말이 아직 유효한가(말한 뒤 30초 안). */
  var PENDING_EDIT_MS = 30000;
  function pendingEditDue(pending, now) {
    return !!pending && typeof pending.at === "number" && now - pending.at <= PENDING_EDIT_MS;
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
  var ONLY_ONE_PAGE = "지금 보신 게 마지막 추천이에요. 조건을 바꿔 볼까요?";
  var NOT_PLACES_VIEW = "추천 목록 화면에서 말해 주세요.";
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

  /** 장소 검색: 받아 둔 후보를 이름·분류·주제·위치(가는 길/목적지 근처)로 거른다. 띄어 쓴 낱말은 모두 들어 있어야 한다. 서버를 부르지 않는다. */
  var AREA_LABEL = { on_route: "가는 길", near_destination: "목적지 근처" };
  function searchCandidates(list, query) {
    if (!list) return [];
    var words = String(query || "").toLowerCase().split(/\s+/).filter(Boolean);
    var all = list.candidates || [];
    if (!words.length) return all;
    return all.filter(function (c) {
      var place = c.place || {};
      var hay = [place.name, place.category, c.theme, AREA_LABEL[c.area], place.address, place.region, isSaved(c) ? "영상 찜" : ""].join(" ").toLowerCase();
      return words.every(function (w) { return hay.indexOf(w) >= 0; });
    });
  }

  // --- 서버 장소 검색(GET /v1/places/search, 계약 1.6.7) -------------------------------------------
  // 화면은 서버 값을 그대로 보인다. 아래는 서버 없이 시험하는 순수 함수다.
  var SEARCH_DELAY_MS = 300;       // 입력을 멈춘 뒤 서버를 부르기까지
  var SEARCH_ADD_MAX = 4;          // RecommendRequest.include_place_ids 상한
  var SEARCH_MAX_LEN = 40;         // 서버 q 길이 상한

  /** 서버에 보낼 검색어: 앞뒤 공백을 떼고 40자까지. 비면 null(부르지 않는다). */
  function searchQuery(text) {
    var q = String(text || "").trim().slice(0, SEARCH_MAX_LEN);
    return q || null;
  }

  /** 장소의 지역 이름(목적지 질의·카드 줄). place.region이 있으면 그 값, 없으면 place.address에서 "…시/군" 하나를 뽑는다(경주시 → 경주). 못 뽑으면 null. */
  function regionOf(place) {
    place = place || {};
    if (place.region) return String(place.region);
    var words = String(place.address || "").split(/\s+/);
    for (var i = 0; i < words.length; i++) {
      var m = /(특별시|광역시|특별자치시)$/.test(words[i]) ? null : words[i].match(/^(.{1,6})(시|군)$/); // 서울특별시 같은 광역 이름은 제외
      if (m) return m[1];
    }
    return null;
  }

  /** 검색 결과 한 칸 → 카드 모델. picked는 이미 코스에 담김, blocked는 담기를 막는 이유 한 줄(없으면 null). */
  function searchCard(hit, list, selected, limit, added) {
    var place = hit.place || {};
    var cand = ((list && list.candidates) || []).filter(function (c) { return c.place_id === hit.place_id; })[0];
    var picked = !!(cand && selected.indexOf(cand.id) >= 0);
    var blocked = null;
    if (!picked) {
      if (!hit.addable) blocked = "위치 정보가 없어 코스에 담을 수 없어요.";
      else if (selected.length >= limit) blocked = "코스에는 " + limit + "곳까지 담을 수 있어요.";
      else if (added.indexOf(hit.place_id) < 0 && added.length >= SEARCH_ADD_MAX) blocked = "검색으로는 " + SEARCH_ADD_MAX + "곳까지 담을 수 있어요.";
    }
    return { placeId: hit.place_id, candidateId: cand ? cand.id : null, name: place.name || "", category: place.category || "",
      region: regionOf(place), photo: hit.photo || null, saved: !!hit.saved, addable: !!hit.addable, picked: picked, blocked: blocked };
  }

  /** 검색칸 아래에 무엇을 보일까. local=받아 둔 후보 걸러내기(입력 전후·서버 실패), loading=찾는 중, hits=서버 결과. */
  function searchMode(query, search) {
    if (!searchQuery(query)) return "local";
    if (!search || search.q !== searchQuery(query)) return "loading";
    if (search.status === "ok") return "hits";
    if (search.status === "failed") return "local";
    return "loading";
  }

  /** 담기 한 번의 단계(서버 호출 순서). trip=여행이 없을 때만(start에 지역), destination=지역이 있고 방금 정한 지역과 다를 때만, recommend=항상. */
  function searchSteps(o) {
    var steps = [];
    if (!o.hasTrip) steps.push("trip");
    if (o.region && o.region !== o.lastRegion) steps.push("destination");
    steps.push("recommend");
    return steps;
  }

  /** POST /v1/trips 본문. start는 새 여행이고 지역이 있고 명세 시연(spec)이 아닐 때만 보낸다. */
  function tripBody(sessionId, start, spec) {
    var body = { session_id: sessionId };
    if (start && !spec) body.start = start;
    return body;
  }

  /** 새 추천 목록에서 코스에 담을 후보 ID: 남아 있던 선택 + 검색으로 고른 곳(목록에 있는 것만), 중복 없이 limit까지. missing은 목록에 없던 place_id. */
  function selectAfterSearch(prev, list, placeIds, limit) {
    var cands = (list && list.candidates) || [];
    var ids = prev.filter(function (id) { return cands.some(function (c) { return c.id === id; }); });
    var missing = [];
    placeIds.forEach(function (pid) {
      var c = cands.filter(function (x) { return x.place_id === pid; })[0];
      if (!c) missing.push(pid);
      else if (ids.indexOf(c.id) < 0 && ids.length < limit) ids.push(c.id);
    });
    return { selected: ids, missing: missing };
  }

  /** 후보 카드에 작게 보일 서버 안내(Candidate.notice). */
  function noticeOf(c) { return c && c.notice ? String(c.notice) : ""; }


  /** 화면 그리기: 같은 화면을 다시 그릴 때는 등장 애니메이션을 다시 재생하지 않는다(첫 등장 한 번만). */
  function replayEntry(prevView, nextView) { return prevView !== nextView; }

  /** 같은 화면 안에서 바뀐 칸만 갈아 끼울 수 있나(질문 화면 setup만: 단계가 바뀌어도 틀·단계 표시·아래 줄은 그대로 둔다). */
  function patchableView(prevView, nextView) { return prevView === nextView && nextView === "setup"; }

  // --- 주행 화면 차 이동(시연 속도) ----------------------------------------------------------
  // 시연 시계는 고정이라 실제 시간으로 못 움직인다. 구간 하나를 DRIVE_LEG_MS(수 초)에 지나가는 것으로 보이고,
  // 거리는 지도 위 직선거리(시연)이며 서버 값이 아니다. 도착 판정은 서버도 화면도 하지 않는다([도착] 버튼은 그대로).
  var DRIVE_LEG_MS = 9000;

  /** 구간 진행 비율 0~1. 동작 줄이기(reduced-motion)면 늘 0(정지). */
  function driveRatio(elapsedMs, legMs, reduced) {
    if (reduced || !(legMs > 0)) return 0;
    var r = Number(elapsedMs) / legMs;
    return r > 0 ? Math.min(1, r) : 0;
  }

  /** 주행 카드 작은 줄: "다음 목적지 · 남은 약 3.2km"(거리를 모르면 base 그대로). */
  function driveLabel(base, km, ratio) {
    if (!(km > 0)) return base;
    var left = Math.max(0, km * (1 - ratio));
    return base + " · 남은 약 " + (left >= 10 ? Math.round(left) : left.toFixed(1)) + "km";
  }

  /** 차를 움직일 수 있나: 확정 코스가 있고 아직 도착하지 않은 구간. */
  function driveActive(itinerary, leg) { return !!(itinerary && leg && !leg.arrived); }

  /** 구간이 바뀌었는지 알아보는 열쇠(여행 ID + 구간 번호). */
  function driveKey(tripId, leg) { return tripId + ":" + (leg ? leg.index : -1); }

  // --- 질문 뒤 자동 듣기 ---------------------------------------------------------------------
  // 질문을 읽는 동안(arm) 마이크를 열어 두고(prepare), 다 읽으면(ttsDone) AUTO_LISTEN_DELAY_MS 뒤 듣기를 시작한다.
  // 질문 하나(key)에는 한 번만 켜고, 그 질문이 아직 화면에 있을 때(valid)만 시작한다. limitMs가 있으면 그 시간 뒤 조용히 닫는다.
  // 마이크 버튼·글 입력·화면 이동은 cancel로 바로 닫는다. 시계·마이크는 받은 함수로만 만져 서버 없이 시험한다.
  var AUTO_LISTEN_DELAY_MS = 300;   // tts_done 뒤 담기 시작까지(읽기 끝소리가 녹음에 들어가지 않게)
  var AUTO_LISTEN_LIMIT_MS = 7000;  // 주행 화면 질문 뒤 듣기 제한
  var AUTO_LISTEN_ARM_MS = 30000;   // 읽기가 끝났다는 소식이 안 오면 미리 연 마이크를 놓는 때
  var AUTO_LISTEN_KINDS = ["approve_proposal", "destination_choice", "place_confirm", "condition_value", "rating", "more_candidates", "keep_attrs"];
  var AUTO_LISTEN_SCREENS = ["course", "review", "finish"];

  /** 질문 하나를 알아보는 열쇠: question_id + (변경안 ID, 없으면 대상 ID). 승인 질문의 question_id는 늘 같아도(ask.confirm_course) 변경안마다 다르다. */
  function questionKey(q) {
    if (!q || !q.question_id) return null;
    return q.question_id + "|" + (q.proposal_id || q.target_id || "");
  }

  /** 주행 화면 자동 듣기를 켤 질문인가: 승인 질문·되묻기·직행 확인·회고만. 여행 종료 재확인(mode_switch)·질문 없는 안내는 아니다. */
  function autoListenWanted(q, view) {
    if (!q || AUTO_LISTEN_SCREENS.indexOf(view) < 0) return false;
    return AUTO_LISTEN_KINDS.indexOf(q.kind) >= 0;
  }

  /** 켜도 되는 때: 스위치가 켜져 있고, 직전 입력이 말(voice)이었고, 말을 보낼 수 있다. */
  function autoListenAllowed(o) {
    return !!(o && o.enabled && o.lastInput === "voice" && o.canSendWords);
  }

  function createAutoListen(o) {
    var armed = null, used = {}, startTimer = null, limitTimer = null, armTimer = null, listening = false;
    var delay = o.delayMs === undefined ? AUTO_LISTEN_DELAY_MS : o.delayMs;
    function clearAll() {
      [startTimer, limitTimer, armTimer].forEach(function (t) { if (t !== null) o.clearTimer(t); });
      startTimer = limitTimer = armTimer = null;
    }
    function disarm(release) {
      var was = armed;
      clearAll();
      armed = null;
      if (was && was.prepare && release && !listening && o.release) o.release();
      listening = false;
    }
    return {
      /** 질문을 읽기 시작할 때. 같은 key는 한 번만 받는다. */
      arm: function (key, opts) {
        if (!key || used[key] || (armed && armed.key === key)) return false;
        disarm(true);
        used[key] = true;
        armed = { key: key, limitMs: (opts && opts.limitMs) || 0, prepare: !!(opts && opts.prepare), fired: false, ttsId: (opts && opts.ttsId) || null };
        if (armed.prepare && o.prepare) o.prepare();
        armTimer = o.setTimer(function () { armTimer = null; disarm(true); }, o.armMs || AUTO_LISTEN_ARM_MS);
        return true;
      },
      /** 읽기가 끝났을 때(tts_done). 늦게 와도 그 질문이 아직 화면에 있으면 시작한다. */
      ttsDone: function (ttsId) {
        if (!armed || armed.fired) return false;
        if (armed.ttsId && ttsId !== armed.ttsId) return false; // 그 질문을 읽은 소리가 아니다
        var mine = armed;
        mine.fired = true;
        if (armTimer !== null) { o.clearTimer(armTimer); armTimer = null; }
        startTimer = o.setTimer(function () {
          startTimer = null;
          if (armed !== mine) return;
          if (!o.valid(mine.key)) { disarm(true); return; }
          listening = true;
          o.start();
          if (mine.limitMs) {
            limitTimer = o.setTimer(function () {
              limitTimer = null;
              if (armed !== mine) return;
              listening = false;
              armed = null;
              o.stop(); // 말이 없으면 조용히 닫는다(안내 글을 띄우지 않는다)
            }, mine.limitMs);
          }
        }, delay);
        return true;
      },
      /** 사용자가 마이크 버튼·글·다른 화면으로 끼어들었을 때: 시작 전이면 취소, 듣는 중이면 이 쪽 시간 제한만 지운다. */
      cancel: function () { disarm(true); },
      /** 듣기가 (말·오류·사용자 멈춤으로) 끝났을 때. */
      ended: function () { clearAll(); armed = null; listening = false; },
      isArmed: function () { return !!armed; },
    };
  }

  /** 화면이 직접 말하는 문장(주행 반응)의 미리 만든 소리 주소. voice/manifest.js(server/scripts/screen_voice.py)에
   *  그 글이 있을 때만 "voice/<파일>"이고, 없거나 글이 바뀌었으면 null이다(그때는 기기 목소리로 읽는다). */
  function screenVoiceUrl(text, manifest) {
    if (!manifest || typeof text !== "string" || !Object.prototype.hasOwnProperty.call(manifest, text)) return null;
    var file = manifest[text];
    return typeof file === "string" && /^[0-9a-f]{16}\.mp3$/.test(file) ? "voice/" + file : null;
  }

  // 즉시 맞장구(talk.js): 응답이 늦을 때 먼저 트는 미리 만든 짧은 말. "네"로 시작하지 않는다(승인·동의로 들리면 안 된다).
  // 글은 server/scripts/screen_voice.py FILLER_TEXTS·tts/pregen_texts_screen.txt·tts/pregen_texts_eol_fixed.txt와 같아야 한다.
  var FILLERS = ["잠시만요.", "확인해 볼게요.", "한번 볼게요.", "금방 알아볼게요."];
  /** 맞장구를 틀어도 되는가: 승인 질문·종료 확인(mode_switch)이 걸려 있으면 틀지 않는다(그 질문에 답하려는 말이라 소리가 겹치면 안 된다). */
  function fillerAllowed(question) {
    return !question || ["approve_proposal", "mode_switch"].indexOf(question.kind) < 0;
  }

  /** 서버가 골라 둔 코스 후보 중 지금 목록에 있는 것(순서 그대로). */
  function coursePick(list) {
    if (!list || !list.course_pick) return [];
    var ids = (list.candidates || []).map(function (c) { return c.id; });
    return list.course_pick.filter(function (id) { return ids.indexOf(id) >= 0; });
  }

  // --- 코스 초안 방문지 줄 ------------------------------------------------------
  // 방문지 빼기(POST /v1/proposals/{id}/revise op=remove_stop)는 서버가 받는다. 남은 방문지가 하나뿐이면 서버가 거절하므로
  // 그때는 버튼을 끈다(travel.js stopRows). 끌어서 순서 바꾸기는 아직 없어 끌기 손잡이는 그리지 않는다.
  var CAN_REMOVE_STOP = true;

  /** 방문지를 더하고 뺄 수 있는 변경안인가(서버 core.EDITABLE_TRIGGERS와 같다). 주행 중 상황 변경안도 된다. 휴식은 전용 화면이 있다. */
  var EDITABLE_TRIGGERS = ["user", "delay", "rain", "hours", "nearby"];
  function canEditStops(proposal) { return !!proposal && EDITABLE_TRIGGERS.indexOf(proposal.trigger) >= 0; }

  /** 방문지 한 줄의 칸(travel.js stopRows, travel.css .gm-stop의 열과 같은 순서). */
  function stopCells(canRemove) {
    var cells = ["node", "photo", "text"];
    return canRemove ? cells.concat("remove") : cells;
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
  // 서버가 보기 버튼을 60초가 지나도 받는 질문(server/app/core.py TOUCH_UNTIMED): 직행 확인과 회고.
  // 일정을 바꾸지 않는 질문이라 설명하느라 1분이 넘어도 버튼을 남긴다. 승인·mode_switch·준비 질문은 60초에 지운다.
  var UNTIMED_QUESTIONS = [["direct:", "other"], ["rating:", "rating"]];

  /** 화면이 받은 지 60초가 지난 질문을 지울 때인가(직행 확인·회고는 지우지 않는다). questionAt·now는 ms. */
  function questionExpired(question, questionAt, now) {
    if (!question || now - (questionAt || 0) < QUESTION_TTL_MS) return false;
    var id = question.question_id || "";
    return !UNTIMED_QUESTIONS.some(function (u) { return id.indexOf(u[0]) === 0 && question.kind === u[1]; });
  }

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
  function viewForQuestion(view, question, leftId, tripActive) {
    var q = question;
    // 진행 중 여행이 없으면 따라가지 않는다: 대본 01 직후 응답(첫 질문)이 여행을 받아 오기(followSession) 전에 오면
    // 질문 화면으로 갔다가 guardView가 여행 홈으로 돌려 한 프레임 보였다. 여행을 받으면 followSession이 질문 화면으로 간다.
    if (tripActive === false) return view;
    var prep = !!q && q.kind === "condition_value" && ["companions", "mood", "return_by"].indexOf(q.condition_key) >= 0;
    if (!prep || ["mates", "home", "hello", "plan", "setup"].indexOf(view) < 0) return view;
    if (leftId && q.question_id === leftId) return view;
    // 서버 보기가 화면 표에 다 있으면 [조건 고르기] 한 화면에서 질문 칸을 강조하며 보인다(askingKey). 모르는 보기(오전·오후 되묻기 등)는 질문 화면.
    var qv = questionView(q);
    return qv && qv.ask ? "plan" : "setup";
  }

  /** 지금 [조건 고르기]에서 강조할 질문 칸(companions·mood·return_by). 질문이 없거나 지났거나 모르는 보기면 null. */
  function askingKey(question, questionAt, now) {
    if (!question || question.kind !== "condition_value") return null;
    var qv = questionView(question);
    if (!qv || !qv.ask || PREP_KEYS_ORDER.indexOf(question.condition_key) < 0) return null;
    if (typeof questionAt === "number" && typeof now === "number" && now - questionAt >= QUESTION_TTL_MS) return null;
    return question.condition_key;
  }
  var PREP_KEYS_ORDER = ["companions", "mood", "return_by"];

  /** 칸의 보기 한 개를 눌렀을 때 서버 질문의 답으로 보낼 보기(없으면 null = 화면에서만 고르기). rowId = PARTY·MOODS·RETURNS의 첫 칸. */
  function planChoice(questionView_, rowId) {
    var found = ((questionView_ && questionView_.options) || []).filter(function (o) { return o.id === rowId; })[0];
    return found || null;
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

  /** 첫 화면(S1) 제목: 216곳 화면은 "오늘은 어떤 메이트가 필요하세요?", 명세 대본 모드(?scenario=spec)는 명세 문구 그대로. */
  function mateTitle(spec) {
    return spec ? "오늘 차 안에서 뭘 하고 싶으세요?" : "오늘은 어떤 메이트가 필요하세요?";
  }

  function mateRow(key) {
    return MATES.filter(function (m) { return m[0] === key; })[0] || null;
  }

  /** 지금 메이트 키(Travel·Content·Care·ThinQ). 모르는 값은 Travel. 떠 있는 메이트·창의 캐릭터를 모드에 맞출 때 쓴다. */
  function mateKey(mate) { return mateRow(mate) ? mate : "Travel"; }

  /** 서버 모드(daily·travel·care·content·thinq) → 메이트 키. daily(홈)와 모르는 값은 Travel(이 화면의 주인공). */
  function mateForMode(mode) {
    var row = MATES.filter(function (m) { return m[3] === mode; })[0];
    return row ? row[0] : "Travel";
  }

  /**
   * 떠 있는 메이트(분홍 Travel Mate)의 표정. state = convoState(idle·listening·thinking·speaking·pending·fail).
   * idle·pending = 평소(M01), listening = 귀 기울임(listen), thinking = 귀 기울임 + 생각 점(M04), speaking = 말하는 동작(M03), fail = 졸림.
   */
  function floatFace(state) {
    if (state === "listening") return { move: "M01", sleep: false, listen: true };
    if (state === "thinking") return { move: "M04", sleep: false, listen: true };
    if (state === "speaking") return { move: "M03", sleep: false, listen: false };
    if (state === "fail") return { move: "M01", sleep: true, listen: false };
    return { move: "M01", sleep: false, listen: false };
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
   * ThinQ는 서버 모드를 바꾸고 S14 ThinQ 모의 화면(thinq)으로 간다. Content·Care는 서버 모드만 바꾸고 이 화면에 머문다.
   */
  function mateChoice(key, tripActive, spec) {
    var row = mateRow(key);
    if (!row) return { mode: null, view: "mates" };
    if (row[3] === "travel") return tripActive ? { mode: "travel", view: "home" } : { mode: null, view: "hello" };
    // Care·Content 카드는 216곳 화면에서 자기 화면으로 간다(명세 대본 모드 spec은 예전 그대로 S1에 머문다)
    var own = !spec && (row[3] === "care" || row[3] === "content") ? row[3] : null;
    return { mode: row[3], view: row[3] === "thinq" ? "thinq" : own || "mates" };
  }

  /**
   * 왼쪽 메뉴. 진행 중 여행이 있으면 [여행 모드]·[지도]도 S1 Travel 카드와 같이 PUT mode=travel을 먼저 거친다
   * (Care 등으로 바꾼 뒤 메뉴로 돌아와도 서버가 그 모드라 추천이 409가 되고, 걸린 mode_switch 질문에 "아니" 한마디로
   * 여행이 끝나는 것을 막는다). 돌려줌: {mode: 보낼 모드(null이면 부르지 않는다), then: 할 일} 또는 null(아무것도 안 함).
   * then: "mates"(S1), "resume"(하던 단계), "plan"(여행을 열고 조건 한 화면), "course"(확정 코스).
   */
  function railChoice(rail, tripActive, hasCourse) {
    if (rail === "home") return { mode: null, then: "mates" };
    if (rail === "plan") return tripActive ? { mode: "travel", then: "resume" } : { mode: null, then: "plan" };
    if (rail === "map" && tripActive && hasCourse) return { mode: "travel", then: "course" };
    if (rail === "saved" && tripActive) return { mode: "travel", then: "saved" }; // 저장 장소 = 영상 찜 장소(장소 화면의 저장 탭)
    return null;
  }

  /** S2 인사 문장(명세 그대로). 화면 제목은 이 문장을 줄 나눔만 해서 쓴다. */
  function greeting(name) {
    return userName(name) + " 님, 반가워요. 오늘 여행은 제가 도울게요!";
  }

  var ENDING = { title: "LG AI Mate", line: "내 상황에 맞춰 켜는 친구" };

  /** 여행 없이 볼 수 있는 화면. 나머지는 진행 중 여행이 없으면 여행 홈으로 돌린다. */
  var TRIPLESS_VIEWS = ["mates", "hello", "tv", "home", "finish", "ending", "thinqOffer", "thinq", "care", "content"];
  function guardView(view, tripActive) {
    if (tripActive || TRIPLESS_VIEWS.indexOf(view) >= 0) return view;
    return "home";
  }

  /** 되돌아가기의 목적지. 맨 앞 화면(S1)과 엔딩에는 되돌아가기가 없다(null). */
  var BACK = { hello: "mates", tv: "hello", home: "mates", setup: "home", plan: "home", places: "plan", review: "places", course: "places", finish: "home",
    thinqOffer: "finish", thinq: "mates", care: "mates", content: "mates" };
  function backTarget(view) {
    if (view === "mates" || view === "ending") return null;
    return BACK[view] || "mates";
  }

  /** 주행 화면의 [홈으로]를 눌렀을 때 알려 줄 말(여행은 끝나지 않는다)과 [여행 끝내기] 확인창 문구(결과를 말해 준다). */
  var DRIVE_HOME_NOTICE = "여행은 계속 진행돼요. 홈에서 [이어가기]로 돌아올 수 있어요.";
  /** 버튼 모드(동의 안 함)에서 꺼진 마이크 버튼을 눌렀을 때의 안내. */
  var BUTTON_PICK_HINT = "버튼으로 골라 주세요";
  var BUTTON_ONLY_NOTICE = "지금은 버튼으로만 쓰고 있어요.";
  /** 꺼진 경유지 검색·추가의 이유 안내. */
  var SEARCH_NOT_READY = "경유지 검색은 아직 준비 중이에요. 아래 [경유지 추가]로 추천 후보를 넣어 주세요.";
  function addStopOffReason(busy, hasOptions, stops) {
    if (busy) return "";
    if (stops >= MAX_STOPS) return "경유지는 최대 " + MAX_STOPS + "곳까지 넣을 수 있어요.";
    if (!hasOptions) return stops > 1 ? "지금 조건으로는 더 넣을 곳이 없어요. 한 곳을 빼면 다시 찾아볼게요." : "지금 넣을 수 있는 경유 후보가 없어요.";
    return "";
  }
  var TV_ADDED_NOTICE = "후보에 넣었어요.";
  var ALWAYS_ON_NOTE = "항상 켜져 있어요. 끌 수 없어요.";
  var END_TRIP_CONFIRM = "여행을 끝낼까요? 안내가 멈추고 회고로 넘어가요.";

  /** 되돌아가기 버튼에 함께 보이는 목적지 이름(A9). 목적지가 없는 화면은 null. */
  var VIEW_NAME = { mates: "메이트 고르기", hello: "인사", tv: "TV에서 본 곳", home: "여행 홈", setup: "질문", plan: "조건 고르기",
    places: "장소 고르기", review: "코스 확인", course: "코스", finish: "마무리", thinqOffer: "마무리", thinq: "메이트 고르기", care: "Care Mate", content: "Content Mate" };
  function backLabel(view) {
    var to = backTarget(view);
    return to ? "되돌아가기 · " + (VIEW_NAME[to] || "") : null;
  }

  /** [처음부터]를 누를 때 확인창에 띄울 경고(A9). 진행 중인 여행이 없으면 null(바로 처음부터). */
  function restartWarning(tripActive, hasCourse) {
    if (!tripActive) return null;
    return hasCourse ? "처음부터 다시 하면 지금 짠 코스가 지워져요. 계속할까요?" : "처음부터 다시 하면 지금까지 고른 조건과 장소가 지워져요. 계속할까요?";
  }

  /** 메이트 고르기 화면의 "눌러서 메이트 바꾸기" 안내는 처음 몇 번만(A3). count = 메이트를 골라 본 횟수. */
  var MATE_HINT_MAX = 3;
  function mateHintShown(count) {
    var n = Number(count);
    return !(isFinite(n) && n >= MATE_HINT_MAX);
  }

  /**
   * [조건 고르기]에 들어갔을 때 서버의 첫 질문(동행)을 열어 메이트가 읽게 할지(PR9).
   * 열린 질문이 있거나, 이미 답한 칸·받은 후보가 있거나, 이 여행에서 이미 한 번 물었으면 다시 묻지 않는다(중복 요청 방지).
   * s = { tripId, question, hasCompanions, hasList, askedFor }
   */
  function shouldAskOnPlan(s) {
    if (!s || !s.tripId) return false;
    return !s.question && !s.hasCompanions && !s.hasList && s.askedFor !== s.tripId;
  }

  /** 단계 표시(A6): 질문에 답하지 않고 건너뛴 '조건' 단계는 완료로 보이되 "자동으로 골랐어요"를 붙인다. 아니면 null. */
  function stepNote(index, current, prepAnswered) {
    return index === 0 && index < current && !prepAnswered ? "자동으로 골랐어요" : null;
  }

  /** 지역 버튼(A7): 이 지역에 이미 담은 곳 수와, 다른 지역으로 옮길 때의 안내. */
  function regionPicked(list, selected, region) {
    if (!list || !region) return 0;
    return (list.candidates || []).filter(function (c) {
      return (selected || []).indexOf(c.id) >= 0 && regionOf(c.place) === region;
    }).length;
  }
  function regionKeepNote(prevRegion, count) {
    return prevRegion && count > 0 ? prevRegion + "에 담은 " + count + "곳은 그대로 있어요." : null;
  }

  /** 장소 카드의 출처(A8): 내가 찜함 / TV 시청 기록. 상태(후보에 담음)와 따로 보인다. */
  function sourceLabel(c) {
    if (!c) return null;
    if (c.origin === "saved_exact" || c.saved) return "영상 찜";
    if (c.place && c.place.data_source === "video") return "TV 시청 기록";
    return null;
  }
  var PICKED_LABEL = "후보에 담음";

  /** 지도 화면(A12): 메이트를 더 작게, 말풍선은 몇 초 뒤 접는다. */
  var MAP_VIEWS = ["places", "review", "course"];
  var BUBBLE_MAP_MS = 5000;
  function isMapView(view) { return MAP_VIEWS.indexOf(view) >= 0; }
  /** 조건·설정 화면: 메이트가 오른쪽 위에 있어 말풍선이 제목을 가리므로 지도 화면처럼 몇 초 뒤 접는다(자막은 그대로). */
  var CORNER_VIEWS = ["plan", "settings"];
  function bubbleAutoCollapses(view) { return isMapView(view) || CORNER_VIEWS.indexOf(view) >= 0; }
  /** 조건·설정 화면은 말풍선 아래에 선택 버튼(귀가 시각 등)이 있어 더 빨리 접는다. */
  /** 도로 조회 결과 → 화면이 쓸 구간 선. 도로가 오면 그 선, 안 오면(null·실패) 방문지를 직선으로 이은 예상 경로, 좌표가 없으면 멈춤(ride.js). */
  function roadOutcome(route, legs, missing) {
    if (legs) return { kind: "road", lines: legs.map(function (l) { return l.path; }) };
    if (!missing && route && route.length > 1) return { kind: "estimate", lines: route.slice(1).map(function (p, i) { return [route[i], p]; }) };
    return { kind: "failed", lines: null };
  }
  /** 한 구간을 시연에서 지나는 데 걸리는 초: 도로 시간이 있으면 그것, 없으면 예상 시간(planMin). ride.js legSeconds와 같은 식. */
  function legSeconds(roadSeconds, planMin, speed) {
    var min = roadSeconds > 0 ? roadSeconds / 60 : Math.max(1, planMin || 10);
    return Math.min(90, Math.max(8, min * speed));
  }
  function advanceRatio(ratio, dtMs, legSec) { return Math.min(1, ratio + dtMs / (1000 * legSec)); }
  /** 주행 시연 반응 문장을 지금 화면에서 말·기록할 수 있나. 코스 화면은 질문·듣는 중이 아닐 때, 변경안(재승인) 화면은 듣는 중이 아니면(두 번째 이후 재승인도 한 문장을 말한다). */
  function rideSpeakOk(view, hasQuestion, listening, text) {
    if (!text || listening) return false;
    return view === "course" ? !hasQuestion : view === "review";
  }
  /** 코스 카드 꼬리표: "운전 가장 짧음"은 모든 코스 중, "가장 일찍 귀가"는 귀가 시간을 넘기지 않는 코스(경고에 return_by 없음) 중에서만. 자정 넘은 귀가(00~05시)는 저녁보다 늦다. */
  function etaKey(eta) {
    var m = /^(\d{1,2}):(\d{2})/.exec(String(eta || ""));
    if (!m) return Infinity;
    var h = Number(m[1]);
    return (h < 6 ? h + 24 : h) * 60 + Number(m[2]);
  }
  function courseTags(valid) {
    if (!valid || valid.length < 2) return {};
    var least = Math.min.apply(null, valid.map(function (v) { return v.drive; }));
    var fit = valid.filter(function (v) { return (v.warnings || []).indexOf("return_by") < 0; });
    var early = fit.length ? Math.min.apply(null, fit.map(function (v) { return etaKey(v.eta); })) : null;
    var out = {};
    valid.forEach(function (v) {
      var tags = [];
      if (v.drive === least) tags.push("운전 가장 짧음");
      if (early !== null && fit.indexOf(v) >= 0 && etaKey(v.eta) === early) tags.push("가장 일찍 귀가");
      if (tags.length) out[v.i] = tags;
    });
    return out;
  }
  /** "다음 추천 보여줘"류 말인데 추천 목록 화면이 아니면(코스 화면 등: 서버가 "지금 화면에서는 할 수 없어요"만 답한다) 화면이 알려 줄 문장, 아니면 null. */
  function nextRecMissNotice(text, view, pageCount) {
    if (view === "places" || !/(다음|다른|이전)\s*추천/.test(String(text || ""))) return null;
    return nextRecOffView(pageCount);
  }
  /** 추천 목록이 아닌 화면(코스 등)에서 다음·이전 추천을 부르면: 추천이 한 쪽뿐이면 "마지막 추천" 안내, 아니면 목록 화면에서 말하라는 안내. pageCount를 모르면(목록 없음) 후자. */
  function nextRecOffView(pageCount) {
    return typeof pageCount === "number" && pageCount <= 1 ? ONLY_ONE_PAGE : NOT_PLACES_VIEW;
  }
  // --- 카카오 지도(iframe) 안전장치: 한국 밖 좌표를 보내지 않고, 타일이 안 뜨면 다시 시도한 뒤 기본 지도로 돌린다(console.html도 같은 규칙) ---
  /** 지도 iframe(카카오 지도 페이지)의 출처와 주소. 내 컴퓨터(localhost·127.0.0.1·파일)에서는 전과 같은 8765/8766 포트,
   *  배포 도메인에서는 같은 출처의 /map(Caddy가 접두를 떼어 지도 서버로 전달). origin은 메시지 출처 검사·postMessage에, base는 iframe 주소에 쓴다. */
  function mapEndpoint(loc) {
    var host = String((loc && loc.hostname) || "");
    if (!host || host === "localhost" || host === "127.0.0.1") {
      var local = loc && String(loc.port) === "5513" ? "http://localhost:8766" : "http://localhost:8765";
      return { origin: local, base: local };
    }
    return { origin: loc.origin, base: loc.origin + "/map" };
  }
  var KOREA = { lngMin: 124, lngMax: 132, latMin: 33, latMax: 39 };
  var MAP_LEVEL_MIN = 1, MAP_LEVEL_MAX = 14;
  /** [경도, 위도]가 한국 범위 안의 유한한 수인가(위·경도 순서가 바뀐 값도 걸러낸다). */
  function koreaPoint(p) {
    return Array.isArray(p) && isFinite(p[0]) && isFinite(p[1]) && p[0] >= KOREA.lngMin && p[0] <= KOREA.lngMax && p[1] >= KOREA.latMin && p[1] <= KOREA.latMax;
  }
  /** 지도 창에 보낼 값에서 한국 밖 점을 뺀다: 핀·선·우회선·도로 기하. 선은 점이 2개 미만이면 버린다. 입력은 바꾸지 않는다. */
  function cleanMapPayload(payload) {
    var out = Object.assign({}, payload);
    function line(l) { return Array.isArray(l) ? l.filter(koreaPoint) : []; }
    if (Array.isArray(payload.pins)) out.pins = payload.pins.filter(function (p) { return p && koreaPoint(p.xy); });
    if (Array.isArray(payload.paths)) out.paths = payload.paths.map(line).filter(function (l) { return l.length > 1; });
    // 코스 비교(options)에서는 고른 코스의 선을 geometry로 그린다. 한 코스의 도로선(paths)을 같이 보내면 코스를 바꿔도 처음 코스의 선이 남는다.
    if (Array.isArray(payload.options) && payload.options.length) out.paths = [];
    if (Array.isArray(payload.detour)) out.detour = payload.detour.every(koreaPoint) ? payload.detour : null;
    if (Array.isArray(payload.geometry)) out.geometry = payload.geometry.map(function (g) { return g ? (line(g).length > 1 ? line(g) : null) : g; });
    return out;
  }
  /** 코스 비교 중 기본 지도(캔버스) 핀: 출발 핀 + 고른 코스의 방문지(번호 = 방문 순서)만. 후보 장소 핀(번호 = 추천 순위)은 섞지 않는다. 코스가 없으면 null. */
  function comparePins(options, selected, start) {
    var route = options && options[selected];
    if (!Array.isArray(route) || route.length < 3 || !start) return null;
    var pins = [start];
    route.slice(1, -1).forEach(function (xy, i) { pins.push({ key: "opt:" + selected + ":" + i, kind: "stop", xy: xy, number: i + 1, name: "" }); });
    return pins;
  }
  /** 지도 두 장 중 어느 쪽을 보일까: 카카오가 준비됐으면 항상 카카오, 아니면 기본 지도(캔버스). 두 지도를 같이 보이지 않는다. */
  function mapSurface(ready) { return ready ? "kakao" : "canvas"; }
  /** 카카오 지도가 실패(map-failed)했을 때 다시 불러 볼까: 최대 3번(그 뒤로는 기본 지도로 둔다). */
  var MAP_RETRY_MAX = 3, MAP_RETRY_MS = 6000;
  function mapRetryDue(tries) { return tries < MAP_RETRY_MAX; }
  function clampMapLevel(level, step) { return Math.min(MAP_LEVEL_MAX, Math.max(MAP_LEVEL_MIN, level + step)); }
  /** 타일이 떴나: 떴으면 ok, 못 떴으면 지도 안에서 다시 요청(retry, 최대 2번), 그래도 안 뜨면 그대로 둔다(stay). 기본 지도로 자동 전환하지 않는다. */
  function mapBlankAction(tilesLoaded, tries) { return tilesLoaded ? "ok" : tries < 2 ? "retry" : "stay"; }
  /** 조건 화면의 코스 버튼 하나: 후보가 이미 와서 보러 갈 수 있으면 "view"(추천 코스 보기), 아니면 "make"(맞춤 코스 만들기). 둘을 같이 그리지 않는다. */
  function planCourseButton(planReady, hasList) { return planReady && hasList ? "view" : "make"; }
  var BUBBLE_CORNER_MS = 2000;
  function bubbleMs(view) { return CORNER_VIEWS.indexOf(view) >= 0 ? BUBBLE_CORNER_MS : BUBBLE_MAP_MS; }
  function bubbleCollapsed(view, shownAt, now) {
    return bubbleAutoCollapses(view) && typeof shownAt === "number" && typeof now === "number" && now - shownAt >= bubbleMs(view);
  }

  /** 회고 보기 두 개씩 묶기(A11): 장소마다 [좋았어요]·[또 갈래요]. 값·라벨은 서버 것 그대로, 모르는 모양이면 null(예전처럼 한 줄씩). */
  function ratingGroups(options) {
    var order = [], by = {};
    for (var i = 0; i < (options || []).length; i++) {
      var o = options[i], m = /^(good|again):(.+)$/.exec(String(o.value));
      if (!m) return null;
      var g = by[m[2]];
      if (!g) { g = by[m[2]] = { placeId: m[2], name: String(o.label).replace(/\s*·?\s*(또 가고 싶어요|좋았어요)$/, ""), good: null, again: null }; order.push(g); }
      g[m[1]] = o;
    }
    return order;
  }
  var RATING_SHORT = { good: "좋았어요", again: "또 갈래요" };

  // --- 별점(회고 화면, 장소마다 별 5개) ---------------------------------------------------------------
  // 서버가 저장하는 값은 두 가지뿐(good·again, 계약 불변)이라 별 4 = good, 별 5 = again으로 옮긴다. 별 1~3은 화면 표시만(저장 없음).
  var STAR_COUNT = 5;
  var STAR_MARK = { 4: "good", 5: "again" };
  var STAR_WORDS = { "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "일": 1, "이": 2, "삼": 3, "사": 4, "오": 5 };
  /** 별 n개가 서버에 보낼 값(good·again)인가. 1~3이나 그 값이 없는 장소는 null(화면 표시만). g = F.ratingGroups의 한 장소. */
  function starOption(g, n) {
    var mark = STAR_MARK[n];
    return (mark && g && g[mark]) || null;
  }
  /** 닫힌 말 "별 4개"·"네 점"·"별점 5점"·"별 다섯 개요"만 별 수로 읽는다(그 밖의 말은 0 = 서버로). */
  function starsFromSpeech(text) {
    var s = String(text || "").replace(/[\s.,!?]+/g, "").replace(/(요|예요|이요|으로|로)$/, "");
    var m = /^(?:별점|별)?(1|2|3|4|5|한|두|세|네|다섯|일|이|삼|사|오)(?:개|점)$/.exec(s);
    return m ? STAR_WORDS[m[1]] : 0;
  }
  /** 말로 별을 매길 장소: 아직 별이 없는 첫 장소(모두 있으면 첫 장소). groups가 없으면 null. */
  function starTarget(groups, stars) {
    if (!groups || !groups.length) return null;
    var open = groups.filter(function (g) { return !(stars && stars[g.placeId]); })[0];
    return (open || groups[0]).placeId;
  }
  /** 별 줄 글: "별 4개 · 좋았어요"(저장), "별 2개"(표시만), 별이 없으면 "". */
  function starText(n, g) {
    if (!n) return "";
    var mark = STAR_MARK[n];
    return "별 " + n + "개" + (mark && g && g[mark] ? " · " + RATING_SHORT[mark] : "");
  }

  /** TV 시청 기록 표시(B16): 화면 설정이 켜져 있고 동행이 없을 때만 출처를 보인다(혼자·건너뜀·미정은 보임). */
  function showTvSource(tvOn, companions) {
    if (tvOn === false) return false;
    return !companions || companions === "solo" || companions === "skip";
  }

  /** 시연 값 틀(B15): 실제 값이 아닌 곳에 붙이는 말. */
  var DEMO_VALUE = "시연 값";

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

  /**
   * 지금 자막 줄이 저절로 바뀔 때까지 남은 ms(그때 화면을 다시 그린다). 바뀔 일이 없으면 null.
   * 듣는 중 부분 인식·말하는 중 줄은 다음 브리지 이벤트가 바꾸므로 null. 남긴 사용자 말·소리 끈 메이트 말은 남은 시간.
   * 화면은 타이머를 하나만 두고 그릴 때마다 이 값으로 다시 건다(소리를 켠 채 답을 받고 6초 안에 꺼도 되돌린다).
   */
  function captionExpiresIn(s) {
    var o = s || {};
    var line = caption(o);
    if (!line || (o.listening && o.partial) || (o.speaking && o.mateText)) return null;
    var left = line.who === "mate" ? CAPTION_MATE_MS - (o.now - o.mateAt) : CAPTION_USER_MS - (o.now - o.userAt);
    return left > 0 ? left : null;
  }

  /** 캐릭터 옆 말풍선: 말하는 중이고 듣는 중이 아닐 때만. 질문 화면(setup)은 제목·자막에 같은 문장이 있어 숨긴다. */
  function bubbleShown(view, speaking, text, listening) {
    // 질문(setup)·조건(plan)·설정(settings) 화면은 말풍선이 버튼을 가려서 띄우지 않는다. 같은 문장은 하단 자막 줄에 나온다.
    return !!(speaking && text && !listening && view !== "setup" && CORNER_VIEWS.indexOf(view) < 0);
  }

  /** 말풍선 문장이 가리키는 "돌아와요" 시각이 지금 보이는 코스의 귀가 시각과 같은가를 가르는 열쇠. 코스가 없으면 "". */
  function returnSig(itinerary) {
    return itinerary && itinerary.return_eta ? String(itinerary.return_eta) : "";
  }

  /**
   * 말풍선에 보일 메이트 문장. 귀가 시각을 말한 문장("…에 돌아와요")은 그 말을 할 때의 코스 귀가 시각(entry.sig)이
   * 지금 코스와 다르면(경유지를 더하거나 뺀 뒤) 낡은 시각이므로 지운다. 시각을 말하지 않은 문장은 그대로.
   */
  function bubbleText(entry, sig) {
    if (!entry || typeof entry.text !== "string") return "";
    if (/돌아와요/.test(entry.text) && typeof entry.sig === "string" && entry.sig !== sig) return "";
    return entry.text;
  }

  var LOG_SHOWN = 6;
  /** 입력창 아래 대화 기록 칩: 가장 최근 몇 개만(빽빽함을 줄인다). */
  function logTail(log, n) {
    var count = typeof n === "number" && n > 0 ? n : LOG_SHOWN;
    return (log || []).slice(-count);
  }

  // --- U3 TV 시청 목록(S3, 시연 예시) -------------------------------------------
  // 목록·영상·감지 장소는 시연용 고정 데이터다(화면에 "시연 예시"로 적는다). 시청 시간은 이 고정 데이터의 글이고
  // 화면이 계산하지 않는다. 장소 이름은 서버 목록에 있으면 서버 값, 없으면 고정 데이터. 거리·시간 줄은 서버 값이
  // 없으므로 그리지 않는다. 월정교(tour-2603509)는 지역 파일(demo16.json)의 saved에 이미 있어 찜 호출을 하지 않는다.
  var TV = {
    source: "거실 TV · webOS 시청 목록",
    title: "어제 이 영상을 보셨어요",
    note: "시청 기록 연동에 동의한 계정이에요. 목록은 시연 예시예요.",
    hint: "세 영상 모두 고를 수 있어요. 눌러서 그 영상에 나온 장소를 찾아보세요.",
    videos: [
      { id: "bridge", title: "경주 하루 걷기 여행", watched: "어제 저녁 · 42분 시청", place_id: "tour-2603509", name: "월정교",
        scene: "월정교가 나온 장면", plain: "남천을 가로지르는 복원 목조 다리" },
      { id: "jusangjeolli", title: "동해 바다 드라이브", watched: "어제 저녁 · 18분 시청", place_id: "tour-2614515", name: "양남 주상절리",
        scene: "양남 주상절리가 나온 장면", plain: "바닷가에 기둥 모양 바위가 펼쳐진 곳" },
      { id: "donggung", title: "밤에 더 예쁜 여행지", watched: "어제 저녁 · 11분 시청", place_id: "tour-128526", name: "동궁과 월지",
        scene: "동궁과 월지가 나온 장면", plain: "연못에 밤 조명이 비치는 옛 궁궐 터" },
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
  function tvView(step, list, pick) {
    var found = step >= 1;
    var at = pick >= 0 && pick < TV.videos.length ? pick : 0;
    var chosen = TV.videos[at];
    return {
      source: TV.source, title: TV.title, note: TV.note, hint: TV.hint, demo: true, pick: at,
      videos: TV.videos.map(function (v, i) {
        return { id: v.id, title: v.title, watched: v.watched, place_id: v.place_id, name: v.name, enabled: true, pressed: i === at };
      }),
      playing: chosen.title,
      chip: found ? chosen.scene : null,
      offer: found ? { place_id: chosen.place_id, name: serverName(list, chosen.place_id) || chosen.name, plain: chosen.plain, distance: null } : null,
    };
  }

  /**
   * U3 [여행 후보에 넣기]: 찜 호출 없이 다음 화면. 진행 중 여행의 지금 목록에 그 장소가 있으면 장소 화면(S4)의
   * '영상 찜' 탭, 여행은 있지만 목록에 없으면 이어가기(resume), 여행이 없으면 기존 시작 경로(start = 여행 조건 고르기).
   */
  function tvAdd(tripActive, list, listCurrent, placeId) {
    if (!tripActive) return { go: "start" };
    if (listCurrent && serverName(list, placeId || TV.spot.place_id) !== null) return { go: "places", tab: "saved" };
    return { go: "resume" };
  }

  // --- U6 출발 전 확인(S8, 계약 1.6 advisories) ----------------------------------
  var ADVISORY_GLYPH = { rain: "cloud-rain" };

  /**
   * [승인하고 출발] 전에 띄울 모달. 변경안에 알아보는 종류(kind)의 advisories가 있을 때만 모델, 없으면 null(바로 승인).
   * 문장은 서버 text 그대로(숫자를 만들지 않는다). 모르는 kind와 글이 빈 것은 무시한다(계약 1.6 화면 규칙).
   * note는 서버 Advisory.note(1.6) 그대로: 남은 안내 중 처음 나온 note, 없으면 null(화면에 문장을 두지 않는다).
   * 모달은 안내일 뿐이고, [그래도 확정]이 평소 승인을 보낸다.
   */
  function departCheck(proposal) {
    var items = ((proposal && proposal.advisories) || []).filter(function (a) {
      return a && ADVISORY_GLYPH[a.kind] && typeof a.text === "string" && a.text.trim();
    });
    if (!items.length) return null;
    return {
      title: "출발 전에 확인해 주세요",
      items: items.map(function (a) { return { glyph: ADVISORY_GLYPH[a.kind], text: a.text }; }),
      note: items.map(function (a) { return typeof a.note === "string" ? a.note.trim() : ""; }).filter(Boolean)[0] || null,
      edit: "닫고 코스 보기", confirm: "그래도 확정",
    };
  }

  // --- 모달 자리(U6·U8 공통) ------------------------------------------------------
  /**
   * 그릴 때마다 모달을 새로 붙이면 등장 애니메이션이 다시 재생된다. 같은 모달(key)이면 틀을 두고 안만 바꾼다.
   * 돌려줌: "none"(없음 → 없음), "add", "remove", "update"(같은 key), "replace"(다른 key).
   */
  function modalStep(oldKey, newKey) {
    if (!newKey) return oldKey ? "remove" : "none";
    if (!oldKey) return "add";
    return oldKey === newKey ? "update" : "replace";
  }

  // --- U8 여행 회고(S13, 서버 rating 질문) ----------------------------------------
  // 화면은 서버가 준 질문(PendingQuestion kind=rating, question_id "rating…")의 보기를 그대로 그리고, 고른 값을 터치 턴
  // (choice + observed.question_id)으로 보낸다. 말("월정교 좋았어", "나중에 할게요")은 같은 질문에 음성 턴으로 간다(같은 길).
  // 제목·답한 뒤 문장은 서버 문장 그대로(BRIDGE.md 1.6 "명세 서버 2차"). 들른 곳은 서버 TripSummary.visits(이름 표시만).
  var RATING = {
    voice: "말로 답해도 돼요.",
    close: "닫기",
  };

  /** 회고 질문인가. 종류(kind)만 본다(question_id 모양은 서버 내부 약속이라 보지 않는다). */
  function isRating(question) {
    return !!question && !!question.question_id && question.kind === "rating";
  }

  /**
   * 회고 모달 모델. 질문이 rating이 아니면 null. 제목은 서버가 그 질문을 물은 문장(ask = reply.text, 없으면 빈 제목).
   * 보기는 서버 choices 순서 그대로, skip(약속한 건너뛰기 값)은 보조 버튼으로 맨 뒤.
   * places = 서버 TripSummary.visits(실제로 들른 곳, 서버 순서)의 이름. 이름은 names[place_id], 없으면 확정 코스의 장소 이름.
   * 확정 코스 전체를 들른 곳으로 보이지 않는다(visits가 없으면 빈 목록).
   */
  function ratingView(question, ask, visits, names, itinerary) {
    if (!isRating(question)) return null;
    var choices = (question.choices || []).filter(function (c) { return c && c.value !== undefined && c.label; });
    var later = choices.filter(function (c) { return c.value === "skip"; })[0] || null;
    return {
      key: "rating:" + question.question_id, questionId: question.question_id,
      title: String(ask || "").trim(),
      options: choices.filter(function (c) { return c.value !== "skip"; }).map(function (c) { return { value: c.value, label: c.label }; }),
      later: later ? { value: later.value, label: later.label } : null,
      places: (visits || []).map(function (v) {
        return v && ((names && names[v.place_id]) || stopPlaceName(itinerary, v.place_id));
      }).filter(Boolean),
      hint: RATING.voice,
    };
  }

  /**
   * 여행 종료 응답(TripSummary)을 받은 뒤 화면 질문. 돌려줌 {question, ask, reply}:
   * - 응답에 reply(1.6, 버튼 종료도 말 종료와 같은 문장·질문)가 있으면 그 질문과 문장. reply는 읽어 줄 것(speech_id가 있으면 서버 소리, 없으면 셸 TTS가 text를 읽는다).
   * - reply가 없으면(재전송 replayed, 말 종료 뒤 화면이 종료를 다시 보냄) 이미 걸린 회고 질문을 지우지 않는다.
   * - 그 밖의 질문은 지운다(끝난 여행의 질문).
   */
  function afterEnd(question, ask, summary) {
    var reply = summary && summary.reply;
    if (reply && String(reply.text || "").trim()) {
      return { question: isRating(reply.pending_question) ? reply.pending_question : null, ask: reply.text, reply: reply };
    }
    if (isRating(question)) return { question: question, ask: ask || "", reply: null };
    return { question: null, ask: "", reply: null };
  }

  /** 회고 모달은 S15 엔딩 화면 위에는 그리지 않는다. */
  function ratingAllowed(view) { return view !== "ending"; }

  /** 세션에서 질문만 받았을 때 제목: 종료 응답(TripSummary.reply)이 같은 질문을 물은 문장이면 그 문장, 아니면 "". */
  function ratingAsk(question, summary) {
    var reply = summary && summary.reply;
    var asked = reply && reply.pending_question;
    return question && asked && asked.question_id === question.question_id ? String(reply.text || "") : "";
  }

  function stopPlaceName(itinerary, placeId) {
    var stop = ((itinerary && itinerary.stops) || []).filter(function (s) { return s && s.place_id === placeId; })[0];
    return (stop && stop.place && stop.place.name) || null;
  }

  /**
   * 회고 질문에 답한 뒤 응답(TurnReply)이 오면 모달이 할 일. 돌려줌 {kind, text}:
   * - "open": 같은 질문이 다시 걸렸다(되묻기). 보기를 다시 보인다.
   * - "closed": 다른 질문으로 넘어갔거나 문장이 없다. 모달을 닫는다.
   * - "saved": 서버가 저장했다(template_id answer.rating). text = 서버 문장("기억해 둘게요.").
   * - "said": 그 밖의 응답(건너뛰기 answer.rating.skip, 지나간 질문 등). text = 서버 문장 그대로("기억해 둘게요"를 보이지 않는다).
   */
  function ratingOutcome(openId, reply) {
    var question = reply && reply.pending_question;
    if (question && question.question_id === openId) return { kind: "open", text: null };
    if (question) return { kind: "closed", text: null }; // 다른 질문으로 넘어갔다(답이 아닌 말)
    var text = String((reply && reply.text) || "").trim();
    if (!text) return { kind: "closed", text: null };
    return { kind: reply.template_id === "answer.rating" ? "saved" : "said", text: text };
  }

  // --- U9 ThinQ 모의(S14) ------------------------------------------------------
  // 화면 모의만(결정 D1): 가전 상태는 고정 시연 값이고 [응, 부탁해]는 화면 표시만 바꾼다. 서버는 모드 전환(thinq)만 한다.
  var THINQ = {
    offer: "집에 도착하기 전에 ThinQ Mate를 불러 볼까요?",
    call: "ThinQ Mate 부르기",
    skip: "괜찮아요",
    title: "집은 이렇게 지내고 있어요.",
    // [아이콘, 이름, 설명, 상태]
    appliances: [
      ["refrigerator", "냉장고", "냉장 3° · 냉동 -18°", "정상"],
      ["washing-machine", "세탁기", "표준 코스 12분 남음", "작동 중"],
      ["air-vent", "에어컨", "꺼짐", "대기"],
      ["fan", "공기청정기", "실내 공기 보통", "대기"],
    ],
    idea: { tag: "귀가 연동 구성", ask: "거실 공기청정기를 켤까요?", done: "거실 공기청정기를 켰어요", confirm: "응, 부탁해" },
    note: "시연용 고정 값이에요(출처 확인 불가). 실제 가전과 연결되어 있지 않아요.",
    finish: "마치기",
    // 서버 질문이 걸려 있을 때(예: 여행 모드를 나가며 건 mode_switch). 서버 문장이 없을 때만 아래 문장을 쓴다.
    asked: { tag: "메이트 질문", text: { mode_switch: "진행 중인 여행은 그대로 둘까요?" }, other: "메이트가 물어본 게 있어요." },
  };

  /**
   * ThinQ 화면 모델. airOn이면 공기청정기를 '작동 중'으로(화면 표시만).
   * question(서버 질문)이 걸려 있으면 공기청정기 제안 대신 그 질문을 보인다: 이때 "응"·"아니"는 그 질문의 답이라
   * (mode_switch면 "아니"가 여행을 끝낸다) 화면이 다른 물음을 보이면 안 된다. ask = 서버가 물은 문장(없으면 종류별 문장).
   * 보기는 서버 choices의 값·라벨 그대로(asked.choices), 이때 idea.confirm은 null.
   */
  function thinqView(airOn, question, ask) {
    var appliances = THINQ.appliances.map(function (a, i) {
      return { glyph: a[0], name: a[1], detail: a[2], now: i === 3 && airOn ? "작동 중" : a[3] };
    });
    var asked = null;
    if (question && question.question_id) {
      asked = {
        questionId: question.question_id, tag: THINQ.asked.tag,
        text: String(ask || "").trim() || (THINQ.asked.text.hasOwnProperty(question.kind) ? THINQ.asked.text[question.kind] : THINQ.asked.other),
        choices: (question.choices || []).filter(function (c) { return c && c.value !== undefined && c.label; })
          .map(function (c) { return { value: c.value, label: c.label }; }),
      };
    }
    return {
      title: THINQ.title, note: THINQ.note, appliances: appliances, asked: asked,
      idea: asked ? null : { tag: THINQ.idea.tag, text: airOn ? THINQ.idea.done : THINQ.idea.ask, confirm: airOn ? null : THINQ.idea.confirm },
    };
  }

  /** ThinQ 화면에 새로 들어오는가(다른 화면 → thinq). 들어올 때마다 공기청정기 표시(airOn)를 처음으로 돌린다. */
  function entersThinq(from, to) {
    return to === "thinq" && from !== "thinq";
  }

  /**
   * 서버 모드가 바뀌었을 때 화면. 말로 "씽큐 메이트 불러 줘"(모드 thinq)를 해도 버튼과 같이 ThinQ 화면으로 간다
   * (S1·마무리·S14 제안·엔딩에서만). ThinQ 화면에 있는데 다른 모드가 되면 S1로. 그 밖에는 그대로.
   */
  function viewForMode(view, mode, spec) {
    if (mode === "thinq" && ["mates", "finish", "thinqOffer", "ending"].indexOf(view) >= 0) return "thinq";
    if (view === "thinq" && mode && mode !== "thinq") return "mates";
    // 말로 "케어 메이트"·"콘텐츠 메이트"를 해도 버튼과 같이 그 화면으로(216곳 화면)
    if (!spec && (mode === "care" || mode === "content") && view === "mates") return mode;
    if ((view === "care" || view === "content") && mode && mode !== view) return "mates";
    return view;
  }

  // --- Care·Content 메이트 화면(216곳 화면, 화면 모의만: 진짜 타이머·소리·음악 재생 없음) ----------------------------
  var CARE_NOTE = "시연 화면이라 타이머와 소리는 없어요.";
  var CARE = [
    { key: "rest", name: "잠깐 쉬기", minutes: 3, glyph: "armchair", title: "지금은 아무것도 하지 않아도 괜찮아요.",
      body: "등을 기대고 어깨의 힘을 내려놓으세요. 시간은 메이트가 보고 있을게요.", button: "3분 쉬기" },
    { key: "breath", name: "숨 고르기", minutes: 1, glyph: "wind", title: "천천히 숨을 들이쉬고 내쉬어 보세요.",
      body: "코로 깊게 들이쉬고, 입으로 길게 내쉬어요. 서두르지 않아도 괜찮아요.", button: "1분 숨 고르기" },
    { key: "eyes", name: "눈 쉬기", minutes: 2, glyph: "eye", title: "눈의 힘을 풀고 먼 곳을 바라보세요.",
      body: "화면에서 눈을 떼고 멀리 보거나 지그시 감아 보세요.", button: "2분 눈 쉬기" },
    { key: "nap", name: "잠깐 자기", minutes: 15, glyph: "moon", title: "잠깐 눈을 붙여도 괜찮아요.",
      body: "안전하게 멈춘 곳에서만 쉬어 가세요.", button: "15분 자기" },
  ];
  /** Care 화면 내용. sel = 고른 메뉴 키(모르면 첫째), resting = [N분 쉬기]를 눌렀는가. */
  function careView(sel, resting) {
    var current = CARE.filter(function (c) { return c.key === sel; })[0] || CARE[0];
    return {
      items: CARE.map(function (c) { return { key: c.key, name: c.name, minutes: c.minutes, glyph: c.glyph, selected: c.key === current.key }; }),
      eyebrow: "Care Mate · " + current.name, title: current.title, body: current.body, button: current.button,
      resting: resting ? "쉬는 중이에요 · " + current.minutes + "분" : null, note: CARE_NOTE,
    };
  }
  var CONTENT_NOTE = "시연 화면이라 실제 소리는 나지 않아요.";
  var CONTENT = [
    { title: "파도를 따라", sub: "드라이브 믹스" },
    { title: "비 오는 날의 창가", sub: "잔잔한 연주 모음" },
    { title: "노을까지 40분", sub: "저녁 드라이브" },
  ];
  /** Content 화면 내용. playing = 재생 중 표시할 곡 번호(없으면 -1). */
  function contentView(playing) {
    return {
      eyebrow: "Content Mate", title: "오늘 길에 어울리는 음악이에요.", note: CONTENT_NOTE,
      tracks: CONTENT.map(function (t, i) { return { title: t.title, sub: t.sub, playing: i === playing }; }),
    };
  }
  /** Care·Content 화면에 새로 들어오는가(처음 상태로 돌린다: 첫 메뉴, 쉬는 중 아님, 재생 없음). */
  function entersMateScreen(from, to) {
    return (to === "care" || to === "content") && from !== to;
  }

  // --- 시연 조작 키 E ---------------------------------------------------------------
  /** E(한글 입력 중이면 key가 "ㄷ"라 code "KeyE"로도 받는다) = S15 엔딩. 마무리·S14 화면에서만, 글 입력 중·조합 키는 받지 않는다. */
  function endingKey(e, view) {
    if (!e || e.ctrlKey || e.metaKey || e.altKey) return false;
    if (e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return false;
    if (["finish", "thinqOffer", "thinq"].indexOf(view) < 0) return false;
    return e.key === "e" || e.key === "E" || e.code === "KeyE";
  }

  // --- 시연 시계(계약 1.6 GET /v1/demo/clock) --------------------------------------
  /**
   * 상단 시각. clock = {now, basis_clock, frozen, readAt(받은 때 ms)}. sim이고 멈춰 있으면 서버 값 그대로,
   * sim이고 흐르면 서버 값 + 받은 뒤 지난 시간, 없거나 real이면 기기 시각. 돌려줌: {date, sim}.
   */
  /** 상단 날짜 글자는 시연 시계가 아니라 기기의 오늘 날짜를 쓴다(시연 시계 날짜는 엔진·영업시간·날씨용이라 그대로 두고 화면 표시만 오늘로). 시각은 clockShown 그대로. */
  /** 상단 칩("승인 대기 · 코스 초안")과 홈 지도 카드가 같은 단계를 말하게 하는 문구. 승인 대기 초안이 있으면 둘 다 이 문구. */
  var PENDING_COURSE = "승인 대기 · 코스 초안";
  function driveCardTitle(itineraryVersion, pendingCount) {
    return pendingCount > 0 ? PENDING_COURSE : itineraryVersion ? "확정 코스" : "코스를 고르는 중";
  }
  function dateShown(clock, nowMs) { return { date: new Date(nowMs), sim: false }; }
  function clockShown(clock, nowMs) {
    var at = clock ? Date.parse(clock.now) : NaN;
    if (!clock || clock.basis_clock !== "sim" || !isFinite(at)) return { date: new Date(nowMs), sim: false };
    return { date: new Date(clock.frozen ? at : at + Math.max(0, nowMs - (clock.readAt || nowMs))), sim: true };
  }

  // --- U4 장소 카드 거리·시간(결정 D9: 명세 프로필에서만) ----------------------------
  /**
   * 장소 카드의 운전 분 줄("46분"). 서버 값(travel_min)만 쓰고, 없으면 null.
   * Candidate.area는 on_route·near_destination 같은 영문 구분 값이라 지역 이름으로 보이지 않는다.
   */
  function placeMeta(c) {
    return c && typeof c.travel_min === "number" && isFinite(c.travel_min) ? c.travel_min + "분" : null;
  }

  /** U4 장소 화면 담기 줄(명세 S4): 아무것도 안 담았으면 "한 곳만 담아도 코스를 만들 수 있어요." 상한은 서버 값. */
  function pickSummary(count, limit) {
    return { count: count + "/" + limit + "곳 담음", hint: count ? "담은 곳으로 코스를 확인해요." : "한 곳만 담아도 코스를 만들 수 있어요." };
  }

  // --- S7 빠른 순서 비교(계약 1.6 revise move·fastest) ------------------------------
  // 숫자·순서는 모두 서버 초안 값이다(proposed.stops·return_eta, diff.return_eta_before·after·return_delta_min).
  // 화면은 빠른 순서를 스스로 계산하지 않는다: [빠른 순서 적용하기]를 눌러(서버 op fastest) 새 초안이 오기 전에는
  // 빠른 순서 칸을 비워 둔다.
  var ORDER = {
    mine: "직접 바꾼 순서", fast: "빠른 순서", apply: "빠른 순서 적용하기", applied: "빠른 순서 적용됨",
    same: "이미 그 순서예요.", waiting: "적용하면 보여요",
  };

  /** 방문 순서만 바꾼 초안인가(reorder·move·fastest의 결과: diff.order_changed가 있고 더하거나 뺀 곳이 없다). */
  function isReorder(p) {
    var d = p && p.diff;
    if (!d || typeof d.order_changed !== "boolean") return false;
    return !(d.added_place_ids || []).length && !(d.removed_place_ids || []).length && (d.kept_place_ids || []).length > 1;
  }

  function stopNames(itinerary, names) {
    return ((itinerary && itinerary.stops) || []).map(function (s) {
      return (s.place && s.place.name) || (names && names[s.place_id]) || null;
    });
  }

  /**
   * S7 비교 표 모델. 순서만 바꾼 사용자 초안일 때만(아니면 null).
   * - fastFrom.to가 이 초안이면(화면이 [빠른 순서 적용하기]로 연 초안): 직접 바꾼 순서 = 누르기 전 초안의 이름(fastFrom.names)과
   *   이 초안의 diff.return_eta_before, 빠른 순서 = 이 초안의 순서와 diff.return_eta_after·return_delta_min. 버튼은 적용됨.
   *   diff.order_changed가 false면 "이미 그 순서예요."(계약 1.6 화면 규칙).
   * - 아니면(순서를 바꾼 초안, order_changed true): 직접 바꾼 순서만 채우고 빠른 순서 칸은 비운다. 버튼을 보인다.
   */
  function orderCompare(p, fastFrom, names) {
    if (!p || p.trigger !== "user" || !isReorder(p)) return null;
    var d = p.diff;
    var own = stopNames(p.proposed, names);
    if (fastFrom && fastFrom.to === p.id) {
      return {
        canFastest: false, applied: true, same: d.order_changed === false,
        mine: { label: ORDER.mine, names: (fastFrom.names || []).slice(), eta: d.return_eta_before || null },
        fast: { label: ORDER.fast, names: own, eta: d.return_eta_after || null,
          delta: typeof d.return_delta_min === "number" ? d.return_delta_min : null },
      };
    }
    if (d.order_changed !== true) return null;
    return {
      canFastest: true, applied: false, same: false,
      mine: { label: ORDER.mine, names: own, eta: (p.proposed && p.proposed.return_eta) || null },
      fast: { label: ORDER.fast, names: null, eta: null, delta: null },
    };
  }

  /** 서버 분 차이(return_delta_min)를 말로: 음수면 빨라요, 양수면 늦어요, 0이면 같아요. 숫자가 없으면 null. */
  function deltaText(delta) {
    if (typeof delta !== "number" || !isFinite(delta)) return null;
    if (delta < 0) return -delta + "분 빨라요";
    if (delta > 0) return delta + "분 늦어요";
    return "귀가 시각이 같아요";
  }

  // --- S10~S12 귀가 길 카페(명세 서버 2차, trigger=rest + detour) -----------------------
  // 화면은 서버 변경안(detour·proposed·diff·violations)과 확정 코스·조건 원장의 값만 그린다. 시각 차이·여유 분은 계산하지
  // 않는다(서버가 주지 않으므로 보이지 않는다). 상태를 바꾸는 버튼은 말과 같은 서버 연산으로 간다:
  // [다음에 갈게요]·[바로 귀가] = 거절(POST decision reject). 서버가 말과 같은 결정 계획(거절 + 다음에 갈 곳 저장 + 직행
  //   확인 질문)을 하고 그 문장·질문을 DecisionResult.reply로 준다(F.laterReply, 계약 1.6.1),
  // [카페 들르기]·[그래도 들르기] = 승인 게이트(POST decision approve, 말의 "응"과 같은 게이트),
  // [얼마나 걸리나?] = 화면 전환 + 텍스트 턴 "들렀을 때랑 바로 갈 때, 얼마나 차이 나?"(말과 같은 읽기),
  // 직행 확인의 보기 = 서버 choices 그대로 터치 턴(choice + observed.question_id).
  var REST = {
    pending: "승인 대기", stopped: "에 정차 중",
    ask: "얼마나 걸리나?", later: "다음에 갈게요", home: "바로 귀가", visit: "카페 들르기", anyway: "그래도 들르기",
    finish: "여행 마치기", directTitle: "바로 귀가", cafeTitle: "카페 들르기", noExtra: "추가로 걸리는 시간이 없어요.",
    drive: "추가 이동", stay: "카페 체류", wait: "대기", arrive: "도착 예상", hope: "희망 귀가",
    kept: "다음에 갈 곳으로 남겨 뒀어요", demoTag: "시연용 값",
    inTime: "희망 귀가 안에 도착해요", late: "희망 귀가보다 늦어요",
    // 명세 S10 카드 설명. 서버가 장소 설명을 주지 않아 place_id별 화면 문구로 둔다(없으면 그리지 않는다).
    blurb: { "spec-bomun-lakeside": "호수가 보이는 카페 거리" },
    // [얼마나 걸리나?]가 보내는 말(서버 규칙이 말과 같은 의도로 읽는 문장: nlu/spec_phrases.py COMPARE)
    sayCompare: "들렀을 때랑 바로 갈 때, 얼마나 차이 나?",
  };

  /** 귀가 길 카페 변경안인가(trigger rest + detour). */
  function isRest(p) {
    return !!p && p.trigger === "rest" && !!p.detour && !!p.detour.place_id;
  }

  function waitOf(detour) {
    return detour && typeof detour.wait_min === "number" ? detour.wait_min : null;
  }

  /**
   * 화면이 기억하는 카페 장면 기록(저장한다). 새 카페 안을 보면 기록을 만들거나 고친다. 돌려줌: 새 기록(같으면 그대로).
   * 같은 카페의 새 안(대기 주입으로 앞 안이 stale)이면 대기 분이 달라졌을 때 waitFrom·waitTo를 남기고 비교 화면으로 간다.
   * 기록: {proposalId, placeId, name, wait, waitFrom, waitTo, stage: offer|compare|later|direct, pick: direct|cafe|null}
   */
  function restTrack(record, p) {
    if (!isRest(p)) return record || null;
    if (record && record.proposalId === p.id) return record;
    var d = p.detour;
    if (record && record.placeId === d.place_id && (record.stage === "offer" || record.stage === "compare")) {
      var wait = waitOf(d);
      var changed = record.wait !== null && wait !== null && record.wait !== wait;
      return Object.assign({}, record, {
        proposalId: p.id, name: d.name || record.name, wait: wait,
        waitFrom: changed ? record.wait : record.waitFrom, waitTo: changed ? wait : record.waitTo,
        stage: changed ? "compare" : record.stage, carried: true,
      });
    }
    return { proposalId: p.id, placeId: d.place_id, name: d.name || null, wait: waitOf(d), waitFrom: null, waitTo: null, stage: "offer", pick: null };
  }

  /** 같은 카페 기록을 이어 가는 새 안의 알림(서버 core.REST_WAIT_CHANGED: 주입 rest wait_min으로 대기 분이 바뀐 새 안). */
  var REST_WAIT_CHANGED = "rest.wait_changed";

  /**
   * proposal.open 이벤트(서버가 새 변경안을 연다)가 카페 장면 기록을 어떻게 바꾸나. 돌려줌: 기록 또는 null(지운다).
   * 새 카페 안이 열리면 앞 기록을 지운다: 시계 주입 등으로 앞 안이 그냥 stale로 닫힌 뒤 같은 카페를 다시 열어도 제안 카드(offer)부터
   * 보인다. 서버가 대기 변동 알림(announce.template_id rest.wait_changed)을 실은 안만 앞 기록을 이어 간다(restTrack의 대기 변동 비교).
   * 이미 이 안을 그리며 앞 기록을 이어 받은 기록(carried)이면 그것도 지운다. 카페 안이 아니면 그대로.
   */
  function restOpened(record, proposal, announce) {
    if (!record || !isRest(proposal)) return record || null;
    if (announce && announce.template_id === REST_WAIT_CHANGED) return record;
    if (record.proposalId !== proposal.id || record.carried) return null;
    return record;
  }

  /**
   * 응답(TurnReply)이 카페 장면을 어떻게 바꾸나(말·버튼 같은 규칙, template_id만 본다). 기록이 없으면 그대로.
   * rest.compare → 비교, clarify.visit_rest·ask.confirm_course*(그 카페 안을 묻는 재확인) → 카페 카드 강조,
   * rest.later(.noq) → 남겨 둠(바로 귀가 강조), answer.direct → 직행 확정. 그 밖은 그대로.
   */
  function restAfterReply(record, reply) {
    if (!record || !reply) return record || null;
    var t = String(reply.template_id || "");
    var q = reply.pending_question;
    if (t === "rest.compare") return Object.assign({}, record, { stage: "compare" });
    if ((t === "clarify.visit_rest" || t.indexOf("ask.confirm_course") === 0) && q && q.proposal_id === record.proposalId) {
      return Object.assign({}, record, { pick: "cafe", stage: record.stage === "offer" ? "compare" : record.stage });
    }
    if (t === "rest.later" || t === "rest.later.noq") return Object.assign({}, record, { stage: "later", pick: "direct" });
    if (t === "answer.direct") return Object.assign({}, record, { stage: "direct", pick: "direct" });
    return record;
  }

  /**
   * 카페 안 거절 버튼의 응답(DecisionResult)에서 말과 같은 문장·질문(reply)을 꺼낸다. 화면은 이것을 말 응답처럼
   * 읽고(자막·소리, speech_id가 있으면 서버 소리) 남겨 둠 단계·직행 확인 보기(reply.pending_question)를 그린다.
   * reply가 없으면(명세 흐름이 아님·이미 거절된 안) null: 일반 거절(카페 기록을 지우고 확정 코스로).
   */
  function laterReply(result) {
    var reply = result && result.reply;
    return reply && reply.text ? reply : null;
  }

  /** 카페 안이 닫힌 뒤에도 카페 화면을 둘 단계인가(남겨 둠·직행 확정). */
  function restStays(record) {
    return !!record && (record.stage === "later" || record.stage === "direct");
  }

  /** 지금 정차한 곳의 이름(서버 Trip.progress): 머무는 중이면 그 방문지, 아니면 마지막으로 떠난 방문지. 없으면 null. */
  function restHere(itinerary, progress) {
    var stops = (itinerary && itinerary.stops) || [];
    if (!progress || typeof progress.stop_index !== "number") return null;
    var i = progress.at_stop ? progress.stop_index : progress.stop_index - 1;
    var stop = stops[Math.min(i, stops.length - 1)];
    return i >= 0 && stop ? (stop.place && stop.place.name) || null : null;
  }

  function hasReturnCheck(checks) {
    return Array.isArray(checks) && checks.some(function (x) { return x && x.key === "return_by"; });
  }

  function returnState(checks) {
    var c = (checks || []).filter(function (x) { return x && x.key === "return_by"; })[0];
    return c ? (c.state === "violated" ? "late" : c.state === "met" ? "ok" : null) : null;
  }

  /** 귀가 판정의 여유 글(서버 ConditionCheck.slack_min 그대로, 시각에서 다시 빼지 않는다). 늦었는지는 state로만 정한다.
   * met·양수 "N분 여유", violated·음수 "N분 늦어요", violated·0 "늦어요", 그 밖(null·met 0)은 null. */
  function slackText(checks) {
    var c = (checks || []).filter(function (x) { return x && x.key === "return_by"; })[0];
    if (!c || typeof c.slack_min !== "number" || !isFinite(c.slack_min)) return null;
    var n = Math.floor(Math.abs(c.slack_min));
    if (c.state === "violated") return c.slack_min < 0 && n > 0 ? n + "분 늦어요" : "늦어요";
    if (c.state === "met" && c.slack_min > 0 && n > 0) return n + "분 여유";
    return null;
  }

  /**
   * S10~S12 화면 모델. s: {record, proposal(열린 카페 안 또는 null), itinerary, version, progress, hope(희망 귀가 글),
   * question(서버 질문), clock(시각 글 만들기)}. 숫자는 서버 값 그대로이고, 없으면 null(화면은 비운다).
   */
  function restView(s) {
    var o = s || {};
    var r = o.record;
    if (!r) return null;
    var p = isRest(o.proposal) ? o.proposal : null;
    var clock = o.clock || function (x) { return x; };
    var it = o.itinerary;
    var stage = p ? (r.stage === "later" || r.stage === "direct" ? "compare" : r.stage) : r.stage;
    var d = p ? p.detour : null;
    var diff = (p && p.diff) || {};
    var waitChanged = r.waitFrom !== null && r.waitTo !== null && r.waitFrom !== r.waitTo && !!p;
    var q = o.question && o.question.kind === "other" && /^direct:/.test(o.question.question_id || "") ? o.question : null;
    // 바로 귀가 카드의 판정: 안이 열려 있어도 확정 코스(it)의 checks를 읽되, 그 코스가 이 안이 비교하는 바로 그 코스일 때만
    // (확정 귀가 시각 = diff.return_eta_before, 안의 base_version = 화면의 확정 버전). 다르면 비운다.
    var sameBase = !!(p && it && o.version && p.base_version === o.version && it.return_eta && it.return_eta === diff.return_eta_before);
    var directChecks = p ? (sameBase ? it.checks : null) : it && it.checks;
    // 카페 카드의 판정: 서버가 귀가 판정(proposed.checks)을 주면 그것, 없으면 어긴 것만 담긴 violations
    var viaChecks = p && p.proposed && hasReturnCheck(p.proposed.checks) ? p.proposed.checks : p && p.violations;
    var model = {
      stage: stage, pick: r.pick || null,
      chips: { confirmed: o.version ? "확정 코스" : null, here: o.here ? o.here + REST.stopped : null, pending: !!p },
      cafe: { placeId: r.placeId, name: (d && d.name) || r.name || null, blurb: REST.blurb[r.placeId] || null, kept: !p && restStays(r) },
      hope: o.hope || null,
      direct: {
        eta: (p ? diff.return_eta_before : it && it.return_eta) || null,
        version: o.version || null, state: returnState(directChecks),
      },
      via: p ? {
        eta: (p.proposed && p.proposed.return_eta) || d.return_eta || null,
        drive: typeof d.extra_drive_min === "number" ? d.extra_drive_min : null,
        stay: typeof d.stay_min === "number" ? d.stay_min : null,
        wait: waitOf(d), waitUp: waitChanged && r.waitTo > r.waitFrom,
        state: returnState(viaChecks), // violations에는 어긴 것만 있다: 판정 칸이 없으면 null(판정을 지어내지 않는다)
      } : null,
      banner: null, question: null, actions: [],
    };
    // 귀가 여유 글: 서버 slack_min이 있을 때만 칸을 만든다(없으면 지금과 같다)
    var directNote = slackText(directChecks);
    var viaNote = p ? slackText(viaChecks) : null;
    if (directNote) model.direct.note = directNote;
    if (viaNote) model.via.note = viaNote;
    if (stage === "direct" && it) {
      model.banner = { kind: "ok", text: "바로 귀가로 확정했어요. " + clock(it.return_eta) + "에 도착해요.", tag: null };
    } else if (waitChanged) {
      model.banner = { kind: "warn", text: "카페 대기가 " + r.waitFrom + "분에서 " + r.waitTo + "분으로 " + (r.waitTo > r.waitFrom ? "늘었어요" : "줄었어요"), tag: REST.demoTag };
    }
    if (stage === "offer") {
      model.actions = [{ op: "later", label: REST.later }, { op: "compare", label: REST.ask, primary: true }];
    } else if (p && waitChanged) {
      model.actions = [{ op: "visit", label: REST.anyway }, { op: "later", label: REST.later, primary: true }];
    } else if (p) {
      model.actions = [{ op: "later", label: REST.home }, { op: "visit", label: REST.visit, primary: true }];
    } else if (q && stage === "later") {
      model.question = { questionId: q.question_id };
      model.actions = (q.choices || []).filter(function (c) { return c && c.value !== undefined && c.label; }).map(function (c) {
        return { op: "choice", value: c.value, label: c.label, primary: c.value === "direct" };
      });
    } else {
      model.actions = [{ op: "finish", label: REST.finish, primary: true }];
    }
    return model;
  }

  // --- 마무리 화면 방문 목록(S13) ------------------------------------------------------
  /**
   * 명세 시연(spec)에서는 서버 TripSummary.visits(실제로 들른 곳)의 모든 곳이 확정 코스 안에 있을 때만 그 목록으로 그리고
   * 이름만 보인다(times false: "HH:MM 도착"을 빼다). 하나라도 코스 밖이거나 비었으면 지금처럼 확정 코스의 방문지.
   * 확정 대본(spec 아님)은 지금 그대로(확정 코스 방문지, 도착 시각).
   */
  function finishVisits(summary, itinerary, spec) {
    var course = courseVisits(itinerary);
    if (!spec) return { visits: course, times: true };
    var stops = (itinerary && itinerary.stops) || [];
    var ids = stops.map(function (s) { return s.place_id; });
    var visits = (summary && summary.visits) || [];
    var inside = visits.length > 0 && visits.every(function (v) { return v && ids.indexOf(v.place_id) >= 0; });
    if (!inside) return { visits: course, times: false };
    return {
      visits: visits.map(function (v) {
        var stop = stops[ids.indexOf(v.place_id)];
        return { place_id: v.place_id, arrive: v.arrive || null, place: (stop && stop.place) || null };
      }),
      times: false,
    };
  }

  var api = {
    ORDER: ORDER, isReorder: isReorder, orderCompare: orderCompare, deltaText: deltaText, stopNames: stopNames,
    REST: REST, isRest: isRest, restTrack: restTrack, restOpened: restOpened, restAfterReply: restAfterReply, laterReply: laterReply, restStays: restStays,
    restHere: restHere, restView: restView, slackText: slackText, finishVisits: finishVisits,
    modalStep: modalStep, RATING: RATING, isRating: isRating, ratingView: ratingView, ratingOutcome: ratingOutcome,
    afterEnd: afterEnd, ratingAllowed: ratingAllowed, ratingAsk: ratingAsk,
    THINQ: THINQ, thinqView: thinqView, entersThinq: entersThinq, careView: careView, contentView: contentView, entersMateScreen: entersMateScreen, CARE: CARE, CONTENT: CONTENT, viewForMode: viewForMode, endingKey: endingKey, clockShown: clockShown, dateShown: dateShown, PENDING_COURSE: PENDING_COURSE, driveCardTitle: driveCardTitle,
    placeMeta: placeMeta, pickSummary: pickSummary, railChoice: railChoice, captionExpiresIn: captionExpiresIn,
    USER_NAME: USER_NAME, userName: userName, MATES: MATES, mateTitle: mateTitle, mateForMode: mateForMode, mateKey: mateKey, mateFace: mateFace, floatFace: floatFace,
    mateChoice: mateChoice, greeting: greeting, ENDING: ENDING, guardView: guardView, backTarget: backTarget,
    askingKey: askingKey, planChoice: planChoice, DRIVE_HOME_NOTICE: DRIVE_HOME_NOTICE, END_TRIP_CONFIRM: END_TRIP_CONFIRM, BUTTON_ONLY_NOTICE: BUTTON_ONLY_NOTICE, BUTTON_PICK_HINT: BUTTON_PICK_HINT, SEARCH_NOT_READY: SEARCH_NOT_READY, addStopOffReason: addStopOffReason, TV_ADDED_NOTICE: TV_ADDED_NOTICE, ALWAYS_ON_NOTE: ALWAYS_ON_NOTE, shouldAskOnPlan: shouldAskOnPlan, backLabel: backLabel, restartWarning: restartWarning, mateHintShown: mateHintShown, MATE_HINT_MAX: MATE_HINT_MAX, stepNote: stepNote,
    isMapView: isMapView, bubbleAutoCollapses: bubbleAutoCollapses, bubbleCollapsed: bubbleCollapsed, BUBBLE_MAP_MS: BUBBLE_MAP_MS, bubbleMs: bubbleMs, placeLabel: placeLabel, planCourseButton: planCourseButton, koreaPoint: koreaPoint, mapEndpoint: mapEndpoint, cleanMapPayload: cleanMapPayload, clampMapLevel: clampMapLevel, comparePins: comparePins, mapSurface: mapSurface, mapRetryDue: mapRetryDue, MAP_RETRY_MS: MAP_RETRY_MS, mapBlankAction: mapBlankAction, nextRecMissNotice: nextRecMissNotice, nextRecOffView: nextRecOffView, courseTags: courseTags, etaKey: etaKey, rideSpeakOk: rideSpeakOk, roadOutcome: roadOutcome, legSeconds: legSeconds, advanceRatio: advanceRatio, ONLY_ONE_PAGE: ONLY_ONE_PAGE, NOT_PLACES_VIEW: NOT_PLACES_VIEW, FILLERS: FILLERS, fillerAllowed: fillerAllowed, ratingGroups: ratingGroups, RATING_SHORT: RATING_SHORT, STAR_COUNT: STAR_COUNT, starOption: starOption, starsFromSpeech: starsFromSpeech, starTarget: starTarget, starText: starText,
    showTvSource: showTvSource, DEMO_VALUE: DEMO_VALUE, regionPicked: regionPicked, regionKeepNote: regionKeepNote, sourceLabel: sourceLabel, PICKED_LABEL: PICKED_LABEL,
    CAPTION_USER_MS: CAPTION_USER_MS, CAPTION_MATE_MS: CAPTION_MATE_MS, caption: caption, bubbleShown: bubbleShown,
    TV: TV, tvView: tvView, tvAdd: tvAdd, departCheck: departCheck,
    MAX_STOPS: MAX_STOPS, PARTY: PARTY, MOODS: MOODS, moodPhoto: moodPhoto, RETURNS: RETURNS,
    toward: toward, homeTown: homeTown, driveLeg: driveLeg, legLabel: legLabel, stayMinutes: stayMinutes,
    arrivalCard: arrivalCard, newerProgress: newerProgress, voiceDepart: voiceDepart, courseVisits: courseVisits,
    questionView: questionView, conditionText: conditionText, planPatch: planPatch, planFromLedger: planFromLedger, courseFromSpeech: courseFromSpeech, courseActionFromSpeech: courseActionFromSpeech, courseEditFromSpeech: courseEditFromSpeech, courseEditTarget: courseEditTarget, pendingEditDue: pendingEditDue, mergePlan: mergePlan, planSummary: planSummary, courseNote: courseNote,
    pickLimit: pickLimit, togglePick: togglePick, themePages: themePages, turnPage: turnPage, isSaved: isSaved,
    tabCandidates: tabCandidates, createAutoListen: createAutoListen, questionKey: questionKey, autoListenWanted: autoListenWanted, autoListenAllowed: autoListenAllowed, AUTO_LISTEN_DELAY_MS: AUTO_LISTEN_DELAY_MS, AUTO_LISTEN_LIMIT_MS: AUTO_LISTEN_LIMIT_MS, DRIVE_LEG_MS: DRIVE_LEG_MS, driveRatio: driveRatio, driveLabel: driveLabel, driveActive: driveActive, driveKey: driveKey, replayEntry: replayEntry, patchableView: patchableView, searchCandidates: searchCandidates, searchQuery: searchQuery, regionOf: regionOf, searchCard: searchCard, searchMode: searchMode,
    searchSteps: searchSteps, tripBody: tripBody, selectAfterSearch: selectAfterSearch, noticeOf: noticeOf, SEARCH_DELAY_MS: SEARCH_DELAY_MS, SEARCH_ADD_MAX: SEARCH_ADD_MAX, coursePick: coursePick, screenVoiceUrl: screenVoiceUrl, photoFiles: photoFiles, photoFor: photoFor,
    CAN_REMOVE_STOP: CAN_REMOVE_STOP, canEditStops: canEditStops, stopCells: stopCells,
    uiActions: uiActions, viewForReply: viewForReply, viewForQuestion: viewForQuestion,
    QUESTION_TTL_MS: QUESTION_TTL_MS, REPLY_GRACE_MS: REPLY_GRACE_MS, setupState: setupState,
    questionExpired: questionExpired,
    returnSig: returnSig, bubbleText: bubbleText, LOG_SHOWN: LOG_SHOWN, logTail: logTail,
  };
  /**
   * 화면이 직접 말하는 새 문장(서버 응답이 아니다). 미리 만든 소리 목록: server/tts/pregen_texts_screen.txt → voice/manifest.js.
   * 목록에 없는 글(장소·시각이 다른 문장)은 기기 목소리로 읽는다. 값이 없으면 null(말하지 않는다).
   */
  function hasBatchim(word) {
    var last = String(word).replace(/[^가-힣0-9a-zA-Z]+$/, "").slice(-1);
    if (!last) return false;
    if (/[가-힣]/.test(last)) return (last.charCodeAt(0) - 0xAC00) % 28 !== 0;
    return "013678lmnLMN".indexOf(last) >= 0;
  }
  function arrivalSay(name) {
    return typeof name === "string" && name ? name + "에 도착했어요." : null;
  }
  function clockWords(hour, minute) {
    var h12 = hour % 12 === 0 ? 12 : hour % 12;
    var base = (hour < 12 ? "오전 " : "오후 ") + h12 + "시";
    return minute ? base + " " + minute + "분이에요." : base + "예요.";
  }
  function viaAddedSay(name, returnIso) {
    var m = /T(\d{2}):(\d{2})/.exec(String(returnIso || ""));
    if (typeof name !== "string" || !name || !m) return null;
    return name + (hasBatchim(name) ? "을" : "를") + " 넣었어요. 귀가는 " + clockWords(+m[1], +m[2]);
  }
  api.arrivalSay = arrivalSay; api.viaAddedSay = viaAddedSay;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.MateFlow = api;
})(this);
