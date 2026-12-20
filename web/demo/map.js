/*
 * 지도. 새 UI 시제품(261216)의 지도 자료(map-data.json: OpenStreetMap에서 뽑은 경주·울산·양산·경산·밀양·청도의
 * 도로·물·공원 선과 지명)를 캔버스에 그린다. 외부 지도·키·라이브러리를 쓰지 않는다(시제품의 d3 대신 아래 투영 하나).
 *
 * 좌표 → 화면 위치: 웹 메르카토르로 바꾼 뒤(x = 경도(라디안), y = -ln(tan(π/4 + 위도/2))) 보일 점들(출발지·장소)이
 * 칸 안에 꼭 맞게 한 배율로 줄이고 가운데로 옮긴다(fit). 시제품의 지도 자료도 경도·위도라 같은 투영으로 겹친다.
 *
 * 장소 좌표: 계약 1.5.3의 후보(Candidate.place)·정류지(Stop.place)에는 좌표 칸이 없다. 그래서 서버가 쓰는 시연 fixture
 * (server/travel/fixtures/gyeongju.json, demo16.json)의 좌표를 place_id로 찾는다(아래 PLACES). 서버가 place.location
 * {lat, lng}을 주면 그것을 먼저 쓴다. 표에도 없는 곳은 지도에 찍지 않고 개수만 알린다.
 * 지도 자료 범위는 경도 128.68~129.72, 위도 35.42~35.96이다. 그 밖(간절곶 35.36)은 점·선은 그리되 바탕 도로가 없다.
 *
 * DOM에 의존하는 것은 draw()뿐이고 나머지는 순수 함수다(node --test).
 */
(function (root) {
  "use strict";

  var START = { key: "start", name: "울산 태화강역", xy: [129.35327, 35.53867] };
  var BOUNDS = [128.68, 35.42, 129.72, 35.96]; // 지도 자료가 있는 범위 [서, 남, 동, 북]
  var ATTRIBUTION = "© OpenStreetMap · OpenFreeMap";

  // place_id → [경도, 위도]. gyeongju.json 80곳 + demo16.json 16곳(feat/iaynu/places-16, 같은 ID는 demo16 값).
  var PLACES = {
    "tour-3367497": [129.213499, 35.83659],
    "tour-1492402": [129.215781, 35.835486],
    "tour-971032": [129.212263, 35.838521],
    "tour-2658227": [129.209954, 35.837408],
    "tour-126214": [129.210469, 35.838644],
    "tour-2609826": [129.21071, 35.839166],
    "tour-1621397": [129.209542, 35.836161],
    "tour-3032585": [129.214309, 35.839954],
    "tour-4152230": [129.212068, 35.840785],
    "tour-3453929": [129.212964, 35.833332],
    "tour-3417731": [129.217367, 35.83562],
    "tour-2992067": [129.214802, 35.841982],
    "tour-126207": [129.218535, 35.83433],
    "tour-2756694": [129.1964, 35.8453],
    "tour-2756706": [129.1952, 35.8456],
    "tour-2997657": [129.2108, 35.8583],
    "tour-127619": [129.214242, 35.858997],
    "tour-2781625": [129.1994, 35.8586],
    "tour-3029628": [129.208179, 35.864152],
    "tour-704151": [129.2391, 35.8118],
    "tour-2774281": [129.255251, 35.834581],
    "tour-3336522": [129.242273, 35.798198],
    "tour-3032563": [129.327036, 35.784426],
    "tour-3090417": [129.364065, 35.815597],
    "tour-128680": [129.4913, 35.7857],
    "tour-128679": [129.491755, 35.782942],
    "tour-126095": [129.483457, 35.739641],
    "tour-129161": [129.5095, 35.8223],
    "tour-2756648": [129.4732, 35.701],
    "tour-1621854": [129.4522, 35.6597],
    "tour-3451999": [129.210494, 35.835252],
    "tour-3036287": [129.214309, 35.839954],
    "tour-3453492": [129.207266, 35.838579],
    "tour-3532127": [129.210009, 35.841582],
    "tour-3442528": [129.210009, 35.841582],
    "tour-3486762": [129.207636, 35.840548],
    "tour-3006834": [129.217435, 35.844309],
    "tour-130030": [129.210395, 35.846031],
    "tour-3453420": [129.22088, 35.844958],
    "tour-3022997": [129.2269, 35.8293],
    "tour-131885": [129.215663, 35.854427],
    "tour-3064928": [129.183169, 35.861997],
    "tour-2730791": [129.184458, 35.863542],
    "tour-131413": [129.240183, 35.805276],
    "tour-2737961": [129.258231, 35.815306],
    "tour-3029666": [129.265614, 35.848792],
    "tour-2738736": [129.256657, 35.808603],
    "tour-131557": [129.262999, 35.864433],
    "tour-2988973": [129.210308, 35.837627],
    "tour-4054306": [129.210308, 35.837627],
    "tour-3555942": [129.209744, 35.836257],
    "tour-3302551": [129.20955, 35.837822],
    "tour-990539": [129.206724, 35.843929],
    "tour-990516": [129.216312, 35.845394],
    "tour-2902711": [129.224863, 35.873441],
    "tour-2904146": [129.222615, 35.990153],
    "tour-2903779": [129.211835, 35.836488],
    "tour-2902777": [129.211424, 35.836877],
    "tour-2807684": [129.212407, 35.835879],
    "tour-2736687": [129.211247, 35.836963],
    "tour-2902799": [129.211955, 35.835983],
    "tour-2903751": [129.211841, 35.835905],
    "tour-3396283": [129.212291, 35.835701],
    "tour-2840421": [129.212435, 35.835463],
    "tour-2904510": [129.213838, 35.838747],
    "tour-2839062": [129.212738, 35.835286],
    "tour-2902092": [129.210813, 35.836422],
    "tour-2810867": [129.211898, 35.835388],
    "tour-2904048": [129.212388, 35.835069],
    "tour-2902488": [129.210683, 35.836016],
    "tour-2840787": [129.211959, 35.835058],
    "tour-2840804": [129.214585, 35.835277],
    "tour-2903556": [129.209916, 35.836416],
    "tour-2765375": [129.209205, 35.837269],
    "tour-2903989": [129.209163, 35.836402],
    "tour-2904334": [129.209046, 35.83721],
    "tour-2902567": [129.209183, 35.835847],
    "tour-2838694": [129.209488, 35.839255],
    "tour-2902900": [129.209758, 35.833091],
    "tour-2989036": [129.205814, 35.838578],
    "tour-129778": [129.228682, 35.82943],
    "tour-130649": [129.38079, 35.502738],
    "tour-2904241": [129.212543, 35.835137],
    "tour-126134": [129.27275, 35.85185],
    "tour-128202": [129.291159, 35.548712],
    "tour-126186": [129.06444, 35.48778],
    "tour-127515": [129.435245, 35.490418],
    "tour-2603509": [129.2181, 35.8294],
    "tour-128526": [129.226556, 35.834806],
    "tour-2614515": [129.474195, 35.68607],
    "tour-126166": [129.33222, 35.79],
    "tour-3043602": [129.320873, 35.55767],
    "tour-128022": [129.360574, 35.358967],
    "tour-3032505": [129.242125, 35.811909],
    // 명세 시연 가상 장소(server/travel/fixtures/demo16-spec.json, 보문호 북쪽 호숫가 카페 거리)
    "spec-bomun-lakeside": [129.2781, 35.8562],
  };

  /** 장소 좌표 [경도, 위도]. 서버 place.location이 있으면 그것, 없으면 표, 둘 다 없으면 null. */
  function placeXY(placeId, place) {
    var loc = place && place.location;
    if (loc && isFinite(loc.lat) && isFinite(loc.lng)) return [Number(loc.lng), Number(loc.lat)];
    var known = PLACES[placeId];
    return known ? known.slice() : null;
  }

  function inBounds(xy) {
    return xy[0] >= BOUNDS[0] && xy[0] <= BOUNDS[2] && xy[1] >= BOUNDS[1] && xy[1] <= BOUNDS[3];
  }

  var RAD = Math.PI / 180;
  function mercator(xy) {
    return [xy[0] * RAD, -Math.log(Math.tan(Math.PI / 4 + xy[1] * RAD / 2))];
  }

  /**
   * 점들이 box [왼, 위, 오른, 아래](px) 안에 꼭 맞는 투영. 점이 모여 있으면 minSpan(도) 폭까지는 넓혀 보여 준다
   * (경주 시내 몇 곳만 있을 때 골목 한 칸으로 확대되지 않게). 돌려준 함수는 [경도, 위도] → [x, y], .invert는 그 반대.
   */
  function fit(points, box, minSpan) {
    var list = (points && points.length ? points : [START.xy]).map(mercator);
    var x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    list.forEach(function (m) {
      x0 = Math.min(x0, m[0]); x1 = Math.max(x1, m[0]); y0 = Math.min(y0, m[1]); y1 = Math.max(y1, m[1]);
    });
    var span = (minSpan || 0.06) * RAD;
    if (x1 - x0 < span) { var cx0 = (x0 + x1) / 2; x0 = cx0 - span / 2; x1 = cx0 + span / 2; }
    if (y1 - y0 < span) { var cy0 = (y0 + y1) / 2; y0 = cy0 - span / 2; y1 = cy0 + span / 2; }
    var scale = Math.min((box[2] - box[0]) / (x1 - x0), (box[3] - box[1]) / (y1 - y0));
    var cx = (x0 + x1) / 2, cy = (y0 + y1) / 2, bx = (box[0] + box[2]) / 2, by = (box[1] + box[3]) / 2;
    function project(xy) {
      var m = mercator(xy);
      return [bx + (m[0] - cx) * scale, by + (m[1] - cy) * scale];
    }
    project.invert = function (p) {
      var mx = (p[0] - bx) / scale + cx, my = (p[1] - by) / scale + cy;
      return [mx / RAD, (2 * Math.atan(Math.exp(-my)) - Math.PI / 2) / RAD];
    };
    project.scale = scale;
    return project;
  }

  /** 가까운 점을 gap(px) 이상 벌린다(번호가 겹치지 않게). fixed인 점은 움직이지 않는다. 새 배열을 돌려준다. */
  function spread(spots, gap, fixed) {
    var out = spots.map(function (p) { return [p[0], p[1]]; });
    var still = fixed || [];
    for (var turn = 0; turn < 120; turn++) {
      var moved = false;
      for (var i = 0; i < out.length; i++) {
        for (var j = i + 1; j < out.length; j++) {
          var a = out[i], b = out[j];
          var dx = b[0] - a[0], dy = b[1] - a[1], d = Math.hypot(dx, dy);
          if (d < 0.5) { dx = Math.cos(i + j); dy = Math.sin(i + j); d = 1; }
          var push = gap - d;
          if (push <= 0) continue;
          moved = true;
          var ai = still.indexOf(i) >= 0, bj = still.indexOf(j) >= 0;
          var ka = ai ? 0 : bj ? 1 : 0.5, kb = bj ? 0 : ai ? 1 : 0.5;
          a[0] -= dx / d * push * ka; a[1] -= dy / d * push * ka;
          b[0] += dx / d * push * kb; b[1] += dy / d * push * kb;
        }
      }
      if (!moved) break;
    }
    return out;
  }

  /**
   * 화면별로 지도에 그릴 것.
   * - places: 출발지 + 지금 보이는 후보(번호 = rank, 영상 힌트는 hint). 담은 곳은 picked로 강조하고 이름을 붙인다. 담았지만 지금 탭에 안
   *   보이는 곳도 찍는다.
   * - review(승인 대기 초안)·course(확정 코스): 출발지 → 정류지 순서 → 출발지(귀가)로 선을 잇는다. 초안은 점선.
   * - rest(귀가 길 카페, 명세 S10~S12): 확정 코스는 실선, 열린 카페 안이면 마지막 방문지 → 카페 → 출발지를 노란 점선(detour)으로.
   *   카페 핀은 열린 안이면 제안 색(detour), 남겨 둔 곳이면 흐린 핀(kept). 점선은 서버 detour가 있을 때만 그린다.
   * opts: {view, candidates, all, picked, stops, names, detour, detourOpen}. 돌려줌: {region, route, draft, detour, pins, missing}.
   */
  function model(opts) {
    var o = opts || {};
    var pins = [{ key: START.key, kind: "start", xy: START.xy, name: START.name }];
    var missing = 0;
    var route = null;
    var detour = null;
    if (o.view === "places") {
      var shown = o.candidates || [];
      var picked = o.picked || [];
      var extra = (o.all || []).filter(function (c) { return picked.indexOf(c.id) >= 0 && shown.indexOf(c) < 0; });
      shown.concat(extra).forEach(function (c) {
        var xy = placeXY(c.place_id, c.place);
        if (!xy) { missing++; return; }
        var on = picked.indexOf(c.id) >= 0;
        // 영상 힌트(찜·영상에서 온 곳, flow.isSaved와 같은 기준)는 범례 "영상 힌트" 색으로(명세 S4).
        var hint = c.origin === "saved_exact" || !!(c.place && c.place.data_source === "video");
        pins.push({ key: c.id, kind: on ? "picked" : hint ? "hint" : "cand", xy: xy, number: c.rank,
          name: on ? (c.place && c.place.name) || "" : "" });
      });
    } else if ((o.view === "review" || o.view === "course" || o.view === "rest") && o.stops) {
      route = [START.xy];
      o.stops.forEach(function (s, i) {
        var xy = placeXY(s.place_id, s.place);
        if (!xy) { missing++; return; }
        route.push(xy);
        pins.push({ key: s.place_id + ":" + i, kind: "stop", xy: xy, number: i + 1,
          name: (s.place && s.place.name) || (o.names && o.names[s.place_id]) || "" });
      });
      var last = route[route.length - 1];
      route.push(START.xy);
      if (route.length < 3) route = null;
      var cafe = o.view === "rest" && o.detour ? placeXY(o.detour.place_id, null) : null;
      if (o.view === "rest" && o.detour && !cafe) missing++;
      if (cafe) {
        pins.push({ key: "detour:" + o.detour.place_id, kind: o.detourOpen ? "detour" : "kept", xy: cafe, name: o.detour.name || "" });
        if (o.detourOpen) detour = [last, cafe, START.xy];
      }
    }
    return {
      region: pins.map(function (p) { return p.xy; }), route: route, draft: o.view === "review",
      detour: detour, pins: pins, missing: missing,
    };
  }

  /**
   * 핀 이름 자리. names: [이름, x, y, must]. 이름은 다른 핀을 가리지 않는 쪽(위·아래)에만 쓴다.
   * must(귀가 길 카페 핀)는 먼저 자리를 잡고, 위·아래가 모두 막히면 오른쪽·왼쪽, 그래도 막히면 위에 쓴다(이름이 꼭 보이게).
   * 돌려줌: [이름, x, y] 목록(must가 앞). 이름이 빈 핀은 뺀다.
   */
  function placeNames(names) {
    var list = (names || []).filter(function (n) { return n && n[0]; });
    function free(n, dx, dy) {
      return list.every(function (m) { return m === n || Math.abs(m[1] - (n[1] + dx)) > 48 || Math.abs(m[2] - (n[2] + dy)) > 24; });
    }
    var out = [];
    list.filter(function (n) { return n[3]; }).forEach(function (n) {
      var side = [[0, -28], [0, 29], [74, 0], [-74, 0]].filter(function (d) { return free(n, d[0], d[1]); })[0] || [0, -28];
      out.push([n[0], n[1] + side[0], n[2] + side[1]]);
    });
    list.filter(function (n) { return !n[3]; }).forEach(function (n) {
      var side = [-28, 29].filter(function (dy) { return free(n, 0, dy); })[0];
      if (side !== undefined) out.push([n[0], n[1], n[2] + side]);
    });
    return out;
  }

  // --- 그리기(브라우저) --------------------------------------------------------

  // 지도 자료가 끝나는 동쪽·남쪽 바다를 이어 칠하는 해안선(시제품 값. 남쪽은 간절곶이 육지에 오도록 고쳤다).
  var COASTS = [
    [[129.715, 36.9], [129.715, 34.4]],
    [[129.352, 35.4215], [129.346, 35.385], [129.366, 35.358], [129.33, 35.33], [129.27, 35.28], [129.2, 35.17],
      [129, 35.06], [128.8, 34.9], [128.8, 34.4]],
    [[129.57, 35.958], [129.565, 36.06], [129.44, 36.08], [129.39, 36.04], [129.42, 36.4], [129.42, 36.9]],
  ];

  function groups(data) {
    if (data._groups) return data._groups;
    var out = {};
    Object.keys(data).forEach(function (layer) {
      if (layer === "place" || layer.charAt(0) === "_") return;
      var polygon = layer === "water" || layer === "park";
      out[layer] = data[layer].map(function (coords) {
        var pts = polygon ? [].concat.apply([], coords) : coords;
        var b = [180, 90, -180, -90];
        pts.forEach(function (p) {
          b[0] = Math.min(b[0], p[0]); b[1] = Math.min(b[1], p[1]); b[2] = Math.max(b[2], p[0]); b[3] = Math.max(b[3], p[1]);
        });
        return { bounds: b, rings: polygon ? coords : [coords] };
      });
    });
    Object.defineProperty(data, "_groups", { value: out, enumerable: false });
    return out;
  }

  function colorsOf(node) {
    var style = getComputedStyle(node);
    function v(name) { return style.getPropertyValue("--ltm-" + name).trim(); }
    return {
      land: v("map-land"), water: v("map-water"), park: v("map-park"), road: v("map-road-case"), roadCore: v("map-road"),
      label: v("map-label"), labelBg: v("map-label-bg"), route: v("route"), glow: v("route-glow"),
      proposed: v("route-proposed"), pin: v("surface"), pinBorder: v("pin-border"), ink: v("text"),
      inverse: v("inverse-bg"), inverseText: v("inverse-text"),
    };
  }

  /** canvas에 지도(data가 없으면 바탕색만)와 mdl(model()의 결과)을 그린다. 색은 themeNode의 CSS 변수. */
  function draw(canvas, data, mdl, themeNode) {
    var width = canvas.offsetWidth, height = canvas.offsetHeight;
    if (width < 2 || height < 2) return;
    var pixel = Math.min(window.devicePixelRatio || 1, 2);
    if (canvas.width !== Math.round(width * pixel)) canvas.width = Math.round(width * pixel);
    if (canvas.height !== Math.round(height * pixel)) canvas.height = Math.round(height * pixel);
    var ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(pixel, 0, 0, pixel, 0, 0);
    var c = colorsOf(themeNode || canvas);
    ctx.fillStyle = c.land; ctx.fillRect(0, 0, width, height);
    ctx.lineJoin = "round"; ctx.lineCap = "round";
    // 지도 위 글래스 카드를 피해 맞춘다. pad = [왼, 위, 오른, 아래] 여백(px). 기본은 아래 범례·출처 자리.
    var pad = mdl.pad || [60, 70, 60, 110];
    var project = fit(mdl.region, [pad[0], pad[1], width - pad[2], height - pad[3]], 0.06);
    var lower = project.invert([0, height]), upper = project.invert([width, 0]);
    function visible(b) { return b[2] >= lower[0] && b[0] <= upper[0] && b[3] >= lower[1] && b[1] <= upper[1]; }
    function trace(rings) {
      rings.forEach(function (ring) {
        ring.forEach(function (p, i) { var q = project(p); if (i) ctx.lineTo(q[0], q[1]); else ctx.moveTo(q[0], q[1]); });
      });
    }
    function layer(name, fill, line, lineWidth, close) {
      var rows = data && groups(data)[name];
      if (!rows) return;
      ctx.beginPath();
      rows.forEach(function (item) {
        if (!visible(item.bounds)) return;
        item.rings.forEach(function (ring) { trace([ring]); if (close) ctx.closePath(); });
      });
      if (fill) { ctx.fillStyle = fill; ctx.fill(); }
      if (line) { ctx.strokeStyle = line; ctx.lineWidth = lineWidth; ctx.stroke(); }
    }
    if (data) {
      COASTS.forEach(function (coast) {
        var edge = coast.map(project), far = project([133, 35])[0];
        ctx.beginPath(); ctx.moveTo(far, edge[0][1]);
        edge.forEach(function (p) { ctx.lineTo(p[0], p[1]); });
        ctx.lineTo(far, edge[edge.length - 1][1]); ctx.closePath(); ctx.fillStyle = c.water; ctx.fill();
      });
      layer("park", c.park, null, 0, true);
      layer("water", c.water, null, 0, true);
      layer("stream", null, c.water, 1);
      layer("road", null, c.road, 3);
      layer("road", null, c.roadCore, 1.35);
    }

    if (mdl.route) {
      var line = mdl.route.map(project);
      function stroke(color, w, dash, glow) {
        ctx.beginPath();
        line.forEach(function (p, i) { if (i) ctx.lineTo(p[0], p[1]); else ctx.moveTo(p[0], p[1]); });
        ctx.strokeStyle = color; ctx.lineWidth = w; ctx.setLineDash(dash || []);
        if (glow) { ctx.shadowColor = glow; ctx.shadowBlur = 14; }
        ctx.stroke(); ctx.setLineDash([]); ctx.shadowBlur = 0; ctx.shadowColor = "transparent";
      }
      stroke(c.land, 8);
      if (mdl.draft) stroke(c.proposed, 4, [10, 7]);
      else stroke(c.route, 4.5, [], c.glow);
    }
    if (mdl.detour) { // 제안 경로(승인 대기): 확정 실선과 겹쳐도 보이게 노란 점선을 위에 그린다
      var way = mdl.detour.map(project);
      ctx.beginPath();
      way.forEach(function (p, i) { if (i) ctx.lineTo(p[0], p[1]); else ctx.moveTo(p[0], p[1]); });
      ctx.strokeStyle = c.proposed; ctx.lineWidth = 4.2; ctx.setLineDash([10, 9]); ctx.stroke(); ctx.setLineDash([]);
    }

    if (mdl.route && mdl.car) { // 주행 중인 차: 지금 구간의 경로선 위
      var at = carAt(mdl.route, mdl.car.leg, mdl.car.t);
      if (at) {
        var from = project(mdl.route[mdl.car.leg]), to = project(mdl.route[mdl.car.leg + 1]);
        var cx = from[0] + (to[0] - from[0]) * Math.max(0, Math.min(1, mdl.car.t)), cy = from[1] + (to[1] - from[1]) * Math.max(0, Math.min(1, mdl.car.t));
        var ang = Math.atan2(to[1] - from[1], to[0] - from[0]);
        ctx.save(); ctx.translate(cx, cy);
        ctx.beginPath(); ctx.arc(0, 0, 13, 0, Math.PI * 2); ctx.fillStyle = c.pin; ctx.shadowColor = c.glow; ctx.shadowBlur = 10; ctx.fill();
        ctx.shadowBlur = 0; ctx.lineWidth = 2.5; ctx.strokeStyle = c.route; ctx.stroke();
        ctx.rotate(ang); ctx.beginPath(); ctx.moveTo(7, 0); ctx.lineTo(-5, -5.5); ctx.lineTo(-2.5, 0); ctx.lineTo(-5, 5.5); ctx.closePath();
        ctx.fillStyle = c.route; ctx.fill(); ctx.restore();
      }
    }

    var used = [];
    function label(text, x, y, strong, plate) {
      if (!text || x < 15 || x > width - 15 || y < 15 || y > height - 20) return;
      if (used.some(function (u) { return Math.abs(u[0] - x) < 74 && Math.abs(u[1] - y) < 24; })) return;
      ctx.font = (strong ? "600 13px " : "500 11px ") + '"Pretendard Variable",Pretendard,"Apple SD Gothic Neo","Malgun Gothic",sans-serif';
      ctx.textAlign = "center"; ctx.textBaseline = "middle";
      if (plate) {
        var tw = ctx.measureText(text).width + 14;
        x = Math.max(tw / 2 + 5, Math.min(width - tw / 2 - 5, x));
        ctx.fillStyle = c.labelBg; ctx.beginPath();
        if (ctx.roundRect) ctx.roundRect(x - tw / 2, y - 11, tw, 22, 11); else ctx.rect(x - tw / 2, y - 11, tw, 22);
        ctx.fill();
      }
      ctx.fillStyle = plate ? c.ink : c.label; ctx.fillText(text, x, y);
      used.push([x, y]);
    }
    function dot(x, y, r, fill, line, dash) {
      ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fillStyle = fill; ctx.fill();
      ctx.setLineDash(dash || []); ctx.strokeStyle = line; ctx.lineWidth = 2; ctx.stroke(); ctx.setLineDash([]);
    }
    function number(text, x, y, color) {
      ctx.font = '700 13px "Pretendard Variable",Pretendard,"Malgun Gothic",sans-serif';
      ctx.fillStyle = color; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(String(text), x, y + 0.5);
    }

    var real = mdl.pins.map(function (p) { return project(p.xy); });
    var shown = spread(real, 30, [0]);
    var names = [];
    mdl.pins.forEach(function (pin, i) {
      var x = shown[i][0], y = shown[i][1], rx = real[i][0], ry = real[i][1];
      if (x < 8 || y < 8 || x > width - 8 || y > height - 8) return;
      if (Math.hypot(x - rx, y - ry) > 4) {
        ctx.beginPath(); ctx.moveTo(rx, ry); ctx.lineTo(x, y); ctx.strokeStyle = c.label; ctx.lineWidth = 1.3; ctx.stroke();
        ctx.beginPath(); ctx.arc(rx, ry, 2.5, 0, Math.PI * 2); ctx.fillStyle = c.label; ctx.fill();
      }
      if (pin.kind === "start") {
        dot(x, y, 13, c.inverse, c.pin);
        ctx.fillStyle = c.inverseText; ctx.beginPath();
        ctx.moveTo(x, y - 6); ctx.lineTo(x + 6, y - 1); ctx.lineTo(x + 4, y - 1); ctx.lineTo(x + 4, y + 5);
        ctx.lineTo(x - 4, y + 5); ctx.lineTo(x - 4, y - 1); ctx.lineTo(x - 6, y - 1); ctx.closePath(); ctx.fill();
        label(pin.name, x, y + 27, true, true);
        return;
      }
      if (pin.kind === "cand" || pin.kind === "hint") {
        dot(x, y, 12, c.pin, pin.kind === "hint" ? c.proposed : c.label);
        number(pin.number, x, y, c.ink);
        return;
      }
      if (pin.kind === "detour" || pin.kind === "kept") {
        dot(x, y, 14, pin.kind === "detour" ? c.proposed : c.pin, pin.kind === "detour" ? c.pinBorder : c.label, pin.kind === "kept" ? [4, 3] : null);
        names.push([pin.name, x, y, true]); // 카페 이름은 늘 붙인다(placeNames must)
        return;
      }
      var draft = pin.kind === "stop" && mdl.draft;
      dot(x, y, 14, draft ? c.proposed : c.route, c.pinBorder);
      number(pin.number, x, y, draft ? c.inverseText : c.pinBorder);
      names.push([pin.name, x, y]);
    });
    placeNames(names).forEach(function (n) { label(n[0], n[1], n[2], true, true); });
    // 지명은 점·번호를 가리지 않는 곳에만 쓴다.
    shown.forEach(function (p) { used.push([p[0], p[1]]); });
    if (data) data.place.forEach(function (p) {
      var q = project([p[1], p[2]]);
      label(p[0], q[0], q[1], p[3] === "city", false);
    });
  }

  /** 경로(route, [경도,위도] 점 목록)의 leg번째 구간(route[leg] → route[leg+1]) 위 t(0~1) 지점과 가는 방향(라디안, 경도·위도 평면). 구간이 없으면 null. */
  function carAt(route, leg, t) {
    if (!route || leg < 0 || leg + 1 >= route.length) return null;
    var a = route[leg], b = route[leg + 1];
    var r = Math.max(0, Math.min(1, Number(t) || 0));
    return { xy: [a[0] + (b[0] - a[0]) * r, a[1] + (b[1] - a[1]) * r], heading: Math.atan2(b[1] - a[1], b[0] - a[0]) };
  }

  /** 구간 직선거리(km, 하버사인). 시연 화면에서 남은 거리를 보이는 데만 쓴다(서버가 준 거리가 아니다). */
  function legKm(route, leg) {
    if (!route || leg < 0 || leg + 1 >= route.length) return 0;
    var a = route[leg], b = route[leg + 1], rad = Math.PI / 180;
    var dLat = (b[1] - a[1]) * rad, dLng = (b[0] - a[0]) * rad;
    var h = Math.sin(dLat / 2) * Math.sin(dLat / 2) + Math.cos(a[1] * rad) * Math.cos(b[1] * rad) * Math.sin(dLng / 2) * Math.sin(dLng / 2);
    return 6371 * 2 * Math.atan2(Math.sqrt(h), Math.sqrt(1 - h));
  }

  var api = {
    carAt: carAt, legKm: legKm, START: START, BOUNDS: BOUNDS, ATTRIBUTION: ATTRIBUTION, PLACES: PLACES,
    placeXY: placeXY, inBounds: inBounds, mercator: mercator, fit: fit, spread: spread, model: model, placeNames: placeNames, draw: draw,
  };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.MateMap = api;
})(this);
