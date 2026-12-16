/*
 * 이유와 영향을 말하는 문장. 서버가 준 값만 쓴다: 없으면 문장에서 빼거나 '확인이 필요해요'라고 한다.
 * 시각·분은 새로 추정하지 않는다(서버가 준 두 시각의 차이만 계산한다). DOM·통신을 쓰지 않는다.
 */
(function (root) {
  "use strict";

  var L = typeof module !== "undefined" && module.exports ? require("./logic.js") : root.MateLogic;

  // 엔진(server/travel/engine/conditions.py)이 읽는 값. 동행은 혼자(solo)와 pet_ok·no_pet 태그를 보는 pet만 낸다.
  var COMPANIONS = [["solo", "혼자"], ["pet", "반려동물"]];
  var AVOID_RAIN = { avoid: "rain" };
  var MOODS = [["relaxed", "느긋한 휴식"], ["food", "맛집"], ["view", "풍경·산책"], ["culture", "전시·역사"]];
  // 준비 질문에 답하면 서버가 저장하는 동행 값(계약 1.5.1). 엔진이 아직 거르지 못해 조건 버튼은 만들지 않고 이름만 보인다.
  var ANSWERED_COMPANIONS = [["friends", "친구·연인"], ["family", "가족"]];
  var CHOICES = { companions: COMPANIONS.concat(ANSWERED_COMPANIONS), mood: MOODS };

  function avoidsRain(value) { // 엔진은 "avoid_rain" 문자열도 읽는다
    return value === "avoid_rain" || !!(value && value.avoid === "rain");
  }

  function find(conditions, key) {
    return (conditions || []).filter(function (c) { return c.key === key; })[0];
  }

  /** 조건 버튼을 누를 때 보낼 PATCH. 켜져 있는 값을 다시 누르면 지운다. */
  function conditionToggle(conditions, key, value) {
    var current = find(conditions, key);
    var on = !!current && (key === "weather" ? avoidsRain(current.value) : current.value === value);
    return on ? { set: [], remove: [key] }
      : { set: [{ key: key, value: value, scope: "trip", source: "touch" }], remove: [] };
  }

  /** 조건 값을 화면 말로. 모르는 값은 그대로 보인다. */
  function valueText(c) {
    if (c.key === "weather" && avoidsRain(c.value)) return "비 피하기";
    var known = (CHOICES[c.key] || []).filter(function (x) { return x[0] === c.value; })[0];
    return known ? known[1] : String(c.value);
  }

  /** 받침에 맞춘 조사. 한글로 끝나지 않으면 '을(를)'처럼 둘 다 적는다. */
  function josa(word, withFinal, without) {
    var code = word.charCodeAt(word.length - 1) - 0xac00;
    if (code < 0 || code > 11171) return word + withFinal + "(" + without + ")";
    var jong = code % 28;
    return word + (jong === 0 || (withFinal === "으로" && jong === 8) ? without : withFinal);
  }

  // --- 1. 추천 이유 ---------------------------------------------------------
  // 문장 조각은 [이어 주는 꼴, 끝맺는 꼴].

  var ORIGIN = {
    saved_exact: "저장해 둔 곳", preference: "취향에 맞는 곳", similar_to: "비슷한 곳", preloaded: "미리 등록한 곳",
  };
  var AREA = { on_route: "가는 길에 있는 곳", near_destination: "목적지 근처" };

  function place(noun) {
    var last = noun.charCodeAt(noun.length - 1) - 0xac00;
    return [noun + "이고", noun + (last >= 0 && last % 28 === 0 ? "예요" : "이에요")];
  }

  /** 후보의 귀가·도착 판정은 '이곳 하나만 들렀을 때'다(service.inputs). */
  function met(check, conditions) {
    var condition = find(conditions, check.key);
    var time = condition && /^\d\d:\d\d$/.test(condition.value) ? condition.value : null;
    var tight = (check.flags || []).indexOf("margin_short") >= 0;
    switch (check.key) {
      case "return_by": {
        if (!time) return null;
        var back = "이곳만 들렀다 오면 " + time + " 전에 돌아올 수 있";
        return tight ? [back + "지만 여유가 빠듯하고", back + "지만 여유가 빠듯해요"] : [back + "고", back + "어요"];
      }
      case "arrive_by": {
        if (!time) return null;
        var arrive = "이곳에 들러도 " + time + "까지 도착할 수 있";
        return tight ? [arrive + "지만 여유가 빠듯하고", arrive + "지만 여유가 빠듯해요"] : [arrive + "고", arrive + "어요"];
      }
      case "max_distance": return ["이동 거리 제한 안이고", "이동 거리 제한 안이에요"];
      case "weather":
        if (check.reason_code === "indoor") return ["실내라 비를 피할 수 있고", "실내라 비를 피할 수 있어요"];
        if (check.reason_code === "no_rain_expected") return ["비 올 가능성이 낮게 예보됐고", "비 올 가능성이 낮게 예보됐어요"];
        return null;
      case "hours": return ["방문 시간에 영업하고", "방문 시간에 영업해요"];
      case "parking": return ["주차할 수 있고", "주차할 수 있어요"];
      case "crowd": return ["붐비지 않는 편이고", "붐비지 않는 편이에요"];
      case "place_type": return ["원하신 장소 종류이고", "원하신 장소 종류예요"];
      case "companions":
        return condition && condition.value === "pet" ? ["반려동물과 갈 수 있고", "반려동물과 갈 수 있어요"]
          : ["동행 조건에 맞고", "동행 조건에 맞아요"];
      case "walking": return ["많이 걷지 않아도 되고", "많이 걷지 않아도 돼요"];
      default: return null;
    }
  }

  var CLOSED = {
    closed_today: "오늘은 쉬는 곳이에요", closed_at_arrival: "도착할 때 문이 닫혀 있어요",
    closes_before_departure: "머무는 중에 문을 닫아요",
  };

  function violated(check, conditions) {
    var condition = find(conditions, check.key);
    var time = condition && /^\d\d:\d\d$/.test(condition.value) ? condition.value : null;
    switch (check.key) {
      case "return_by": return "이곳만 들렀다 와도 " + (time ? time + "보다" : "귀가 시각보다") + " 늦게 돌아와요";
      case "arrive_by": return "이곳에 들르면 " + (time ? time + "까지" : "도착 시각까지") + " 도착할 수 없어요";
      case "max_distance": return "이동 거리 제한을 넘어요";
      case "weather": return "비 예보가 있는 야외 장소예요";
      case "hours": return CLOSED[check.reason_code] || "영업 시간이 맞지 않아요";
      case "parking": return "주차할 수 없어요";
      case "crowd": return "붐비는 곳이에요";
      case "place_type": return "원하신 장소 종류가 아니에요";
      case "companions":
        return condition && condition.value === "pet" ? "반려동물과 갈 수 없어요" : "동행 조건에 맞지 않아요";
      case "walking": return "많이 걸어야 해요";
      default: return L.conditionLabel(check.key) + " 조건에 맞지 않아요";
    }
  }

  /** 취향 사유. "category:빵집"·"tag:…"·"avoid:…" 꼴과, 접두어 없는 한글 명사구("…에 어울리는 카페")를 읽는다.
   *  내부용 영문 태그는 말하지 않는다. */
  function taste(candidate) {
    var good = [], bad = [], phrases = [];
    ((candidate.taste && candidate.taste.reasons) || []).forEach(function (reason) {
      var match = /^(category|tag|avoid):(.*[가-힣].*)$/.exec(reason);
      if (match) (match[1] === "avoid" ? bad : good).push(match[2]);
      else if (/^[^:]*[가-힣][^:]*$/.test(reason)) phrases.push(reason);
    });
    return { good: good, bad: bad, phrases: phrases };
  }

  /** {good: 좋은 점 한 문장 또는 "", bad: 위반을 말하는 문장 또는 ""} */
  function reason(candidate, conditions) {
    var parts = [], problems = [];
    var origin = ORIGIN[candidate.origin] ||
      (candidate.origin === "destination_area" ? AREA[candidate.area] || "목적지 쪽에서 찾은 곳" : null);
    if (origin) parts.push(place(origin));
    var likes = taste(candidate);
    likes.phrases.forEach(function (phrase) { parts.push(place(phrase)); });
    if (likes.good.length) {
      var liked = "좋아하시는 " + likes.good.join("·") + " 특징이 있";
      parts.push([liked + "고", liked + "어요"]);
    }
    if (typeof candidate.travel_min === "number") {
      var away = "지금 위치에서 " + candidate.travel_min + "분 거리";
      parts.push([away + "이고", away + "예요"]);
    }
    (candidate.checks || []).forEach(function (check) {
      if (check.state === "met") {
        var part = met(check, conditions);
        if (part) parts.push(part);
      } else if (check.state === "violated") problems.push(violated(check, conditions));
    });
    if (likes.bad.length) problems.push("피하고 싶어 하신 " + likes.bad.join("·") + " 특징이 있어요");
    return {
      good: parts.map(function (p, i) { return p[i === parts.length - 1 ? 1 : 0]; }).join(" ") +
        (parts.length ? "." : ""),
      bad: problems.length ? "다만 " + problems.join(". ") + "." : "",
    };
  }

  // --- 2. 변경 영향 ---------------------------------------------------------

  // 상황(비·지연·영업) 변경안의 이유는 누른 버튼이 아니라 서버가 reason에 적은 '푼 위반'으로 말한다.
  var LEAD = { rest: "쉬어 가려고", revert: "이전 코스로 되돌려" };
  var SITUATION = { rain: true, delay: true, hours: true };
  // server/planner/__init__.py의 CONDITION_NAMES와 맞춘다.
  var REASON_NAMES = ["비 예보", "귀가 시각", "도착 시각", "영업시간", "이동 거리", "주차", "혼잡", "장소 종류",
    "동행", "걷기", "조건"];

  /** 문장 앞머리. 서버 reason이 아는 모양이 아니면 이유를 지어내지 않고 비운다. */
  function lead(proposal) {
    if (!SITUATION[proposal.trigger]) return LEAD[proposal.trigger] || "";
    if (proposal.reason === "지연으로 바로 귀가") return "지연으로";
    var match = /^(.+)에 맞춘 변경$/.exec(proposal.reason || "");
    var known = match && match[1].split("·").every(function (name) { return REASON_NAMES.indexOf(name) >= 0; });
    return known ? match[1] + "에 맞춰" : "";
  }

  function ids(itinerary) {
    return itinerary.stops.map(function (s) { return s.place_id; });
  }

  function names(list, known) {
    var found = list.map(function (id) { return known[id] || "이름 확인이 필요한 곳"; });
    return found.join(", ");
  }

  /** 화면에 적는 두 시각(초는 버림)의 분 차이. 늦어지면 양수. */
  function minutesBetween(before, after) {
    var diff = Math.floor(Date.parse(after) / 60000) - Math.floor(Date.parse(before) / 60000);
    return isNaN(diff) ? null : diff;
  }

  function returnText(before, after, delta) {
    var to = after ? L.clockText(after) : null;
    var span = before && after ? "(" + L.clockText(before) + " → " + to + ")" : "";
    // 두 시각이 다 보이면 그 차이를 적는다(서버 값은 초를 올려 1분 어긋날 수 있다). 하나뿐이면 서버 값.
    var shown = before && after ? minutesBetween(before, after) : null;
    if (shown !== null) delta = shown;
    if (typeof delta !== "number") {
      return to ? "귀가는 " + to + " 예정이에요" : "귀가 시각은 확인이 필요해요";
    }
    if (delta > 0) return "귀가가 " + delta + "분 늦어져요" + span;
    if (delta < 0) return "귀가가 " + -delta + "분 빨라져요" + span;
    return "귀가 시각은 같아요" + (to ? "(" + to + ")" : "");
  }

  /** proposal: ChangeProposal, current: 지금 확정 일정(없거나 모르면 null), known: place_id → 이름 */
  function impact(proposal, current, known) {
    var diff = proposal.diff || {};
    var proposed = proposal.proposed;
    var after = diff.return_eta_after || proposed.return_eta;
    var before = diff.return_eta_before || (current && current.return_eta) || null;
    var warning = (proposal.violations || []).length ? " 다만 지키지 못하는 조건이 있어요." : "";

    if (!proposal.base_version) { // 첫 코스 초안: 견줄 확정 코스가 없다
      var first = proposed.stops.length
        ? names(ids(proposed), known) + "에 들르는 코스예요. " : "방문지 없이 바로 귀가하는 안이에요. ";
      return first + returnText(null, after) + "." + warning;
    }

    var removed = diff.removed_place_ids || (current
      ? ids(current).filter(function (id) { return ids(proposed).indexOf(id) < 0; }) : []);
    var added = diff.added_place_ids || (current
      ? ids(proposed).filter(function (id) { return ids(current).indexOf(id) < 0; }) : []);
    var action;
    if (!proposed.stops.length) action = "방문지 없이 바로 귀가하면";
    else if (removed.length && added.length) {
      action = names(removed, known) + " 대신 " + josa(names(added, known), "으로", "로") + " 바꾸면";
    } else if (removed.length) action = josa(names(removed, known), "을", "를") + " 빼면";
    else if (added.length) action = josa(names(added, known), "을", "를") + " 더하면";
    else if (diff.order_changed) action = "방문 순서를 바꾸면";
    else if ((diff.dwell_changed_place_ids || []).length) action = "머무는 시간을 바꾸면";
    else action = "이 안으로 바꾸면";

    var why = lead(proposal);
    return (why ? why + " " : "") + action + " " + returnText(before, after, diff.return_delta_min) + "." + warning;
  }

  // --- 3. 직접 확인할 것 ----------------------------------------------------

  var UNKNOWN = {
    parking: "주차 정보가 없어요", crowd: "혼잡 정보가 없어요", hours: "영업 시간 정보가 없어요",
    walking: "얼마나 걷는지 정보가 없어요", place_type: "장소 종류 정보가 없어요",
    return_by: "귀가 시각을 지킬지 알 수 없어요", arrive_by: "도착 시각을 지킬지 알 수 없어요",
    max_distance: "이동 거리를 확인하지 못했어요",
  };

  function unknownText(check, conditions) {
    if (/^(condition_unconfirmed|unsupported_condition|invalid_condition_value|distance_basis_unconfirmed)$/
      .test(check.reason_code)) return L.conditionLabel(check.key) + " 조건은 판정하지 못했어요";
    if (check.key === "weather") {
      if (check.reason_code === "indoor_unknown") return "실내인지 정보가 없어요";
      if (check.reason_code === "forecast_missing") return "방문 시간의 비 예보가 없어요";
      return "비를 피할 수 있는지 확인이 필요해요";
    }
    if (check.key === "companions") {
      var condition = find(conditions, check.key);
      return condition && condition.value === "pet" ? "반려동물 동반 정보가 없어요" : "동행 조건에 맞는지 정보가 없어요";
    }
    return UNKNOWN[check.key] || L.conditionLabel(check.key) + " 확인이 필요해요";
  }

  /** items: [{name: 장소 이름 또는 null, check}]. unknown만 조건별로 모은다(조건에 없는 것은 판정 자체가 없다). */
  function toConfirm(items, conditions) {
    var order = [], places = {};
    items.forEach(function (item) {
      if (item.check.state !== "unknown") return;
      var text = unknownText(item.check, conditions);
      if (!places[text]) { places[text] = []; order.push(text); }
      if (item.name && places[text].indexOf(item.name) < 0) places[text].push(item.name);
    });
    return order.map(function (text) {
      return (places[text].length ? places[text].join(", ") + ": " : "") + text + ". 출발 전에 확인해 주세요.";
    });
  }

  /** 코스 판정에는 장소 칸이 없고 evidence 앞에 장소 이름이 온다(bridge.to_check). 아는 이름일 때만 쓴다. */
  function courseItems(checks, known) {
    var all = Object.keys(known).map(function (id) { return known[id]; });
    return (checks || []).map(function (check) {
      var head = String(check.evidence || "").split(": ")[0];
      return { name: all.indexOf(head) >= 0 ? head : null, check: check };
    });
  }

  var api = {
    COMPANIONS: COMPANIONS, MOODS: MOODS, AVOID_RAIN: AVOID_RAIN, avoidsRain: avoidsRain, conditionToggle: conditionToggle,
    valueText: valueText, josa: josa, reason: reason, impact: impact, toConfirm: toConfirm, courseItems: courseItems,
  };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.MateExplain = api;
})(this);
