/* Team travel demo adapter. Route geometry and planning times are independent. */
window.Ride = (() => {
  const q = new URLSearchParams(location.search);
  // main 통합: 새 여행 주소에 받은 api 주소를 그대로 넘긴다(시연 스크립트처럼 ?api=로 연 화면이 새 여행에서 서버를 잃지 않게)
  const rideQuery=extra=>new URLSearchParams({...(q.get("api")?{api:q.get("api")}:{}),...extra});
  const origin = q.get("from") || "울산 태화강역";
  // 자유 주소로 고른 출발지: 주소 검색 결과의 좌표가 주소창에 실려 온다(한국 범위만 받는다).
  const customLat=Number(q.get("lat")), customLng=Number(q.get("lng"));
  const custom=q.has("lat")&&customLat>33&&customLat<39&&customLng>125&&customLng<131?{lat:customLat,lng:customLng}:null;
  let picked=custom?{...custom,name:origin}:null;
  const departure = q.get("at") || "10:30";
  let model, inject, sync, clock, itinerary, view, current, frame;
  let key, ratio = 0, playing = false, last, road, roadKey, speed = 1;
  const panel = document.createElement("details");
  panel.id = "ride";
  panel.innerHTML = `<summary>주행 시연</summary>
    <div><strong>여행 설정</strong><label>출발·귀가<input id="rideFrom" list="ridePlaces"><datalist id="ridePlaces"></datalist></label>
    <label>출발 시각<input type="time" id="rideAt"></label>
    <button id="rideNew">새 여행 시작</button><button id="ridePlan">조건 설정 열기</button>
    <small>자동 시연은 설정한 상황만 재생합니다. 실제 교통·기상·근처 제안은 자유 주행에서 작동합니다.</small>
    <label>자동 시연<select id="rideScene"><option value="all">기본 시연 · 변경 상황 순서대로</option><option value="delay">교통 정체</option><option value="rain">갑작스러운 비</option><option value="hours">조기 마감</option><option value="nearby">근처 찜</option><option value="rest">휴식 제안</option><option value="">자유 주행</option></select></label>
    <fieldset id="rideSeq" style="border:1px solid #fff3;padding:6px 8px;margin:6px 0"><legend>기본 시연에 넣을 상황 (구간마다 최대 두 번, 순서대로)</legend>
    <label>정체 +20분<input type="checkbox" id="rideSeqdelay" checked style="width:20px;height:20px"></label>
    <label>근처 찜 제안<input type="checkbox" id="rideSeqnearby" checked style="width:20px;height:20px"></label>
    <label>방문지 대기 +25분<input type="checkbox" id="rideSeqwait" checked style="width:20px;height:20px"></label>
    <label>조기 마감<input type="checkbox" id="rideSeqhours" checked style="width:20px;height:20px"></label>
    <label>비 (야외 일정)<input type="checkbox" id="rideSeqrain" checked style="width:20px;height:20px"></label>
    <label>휴식 (카페·공원)<input type="checkbox" id="rideSeqrest" style="width:20px;height:20px"></label>
    <label>비 피하기 조건 자동 추가<input type="checkbox" id="rideAutoRain" checked style="width:20px;height:20px"></label></fieldset>
    <label>메이트 위치 안내<input id="rideRoam" type="checkbox" checked style="width:20px;height:20px"></label><label>실시간 교통 갱신<input id="rideLive" type="checkbox" checked style="width:20px;height:20px"></label><label>실시간 기상 갱신<input id="rideWx" type="checkbox" checked style="width:20px;height:20px"></label><label>비 판단 기준 %<input id="rideWxMin" type="number" min="0" max="100" value="60" style="width:70px"></label><label>근처 찜·휴식 제안<input id="rideSug" type="checkbox" checked style="width:20px;height:20px"></label><label>휴식 기준(연속 운전 분)<input id="rideRestMin" type="number" min="10" max="300" value="120" style="width:70px"></label><small id="rideMap">지도 연결 중</small>
    <section hidden><b>지도 이동</b>
    <button id="ridePlay">재생</button><button id="rideSkip">구간 +20%</button>
    <select id="rideSpeed"><option value="1">실제 1분 = 1초 (권장)</option><option value="0.5">실제 1분 = 0.5초</option><option value="2">실제 1분 = 2초</option><option value="4">실제 1분 = 4초</option></select>
    <small id="rideInfo"></small><small id="rideTraffic"></small><small id="rideWx2"></small><button id="rideWeather">목적지 기상청 예보</button>
    <small id="rideSky"></small><small id="rideCheck"></small><b>상황 시연</b>
    <label>판단 시각<input type="time" id="rideClock"></label>
    <button data-event="clock">시각 적용</button><button data-event="rain">비 90%</button>
    <button data-event="delay">정체 +20분</button><button data-event="hours">조기 마감</button>
    <button data-event="rest">휴식</button><button data-event="nearby">근처 찜</button><button data-event="wait">대기 +25분</button><button id="rideContactGo">영업 확인 · 전화</button><div id="rideContact"></div></section>
    <small id="rideMsg" role="status"></small></div>`;
  const css = document.createElement("style");
  css.textContent = `#ride{position:fixed;z-index:9999;bottom:12px;right:16px;font:14px/1.5 "Malgun Gothic",sans-serif;color:white;background:#191e2bfa;border:1px solid #ffffff35;border-radius:18px;box-shadow:0 6px 30px #0003}
  #ride summary{cursor:pointer;font-weight:700;padding:10px 16px}#ride>div{width:258px;padding:0 14px 12px;max-height:76vh;overflow:auto}
  #ride b,#ride small{display:block;margin:8px 0;color:#dadfee}#ride small{white-space:pre-line;font-size:13px}
  #ride label{display:flex;justify-content:space-between;align-items:center}#ride input{width:139px}
  #ride button,#ride select,#ride input{background:#30384d;border:none;color:white;border-radius:9px;padding:9px;margin:3px;cursor:pointer;font:inherit;color-scheme:dark}
  #ride button:hover,#ride #rideNew,#ride #ridePlay{background:#bc1244}#ride #rideMsg{color:#ffd78e}
  .ride-pin{font:bold 14px sans-serif;display:grid;place-items:center;width:30px;height:30px;border-radius:50%;border:2px solid white;color:white;box-shadow:0 2px 8px #0005}`;
  css.textContent+=`
  #lg-mate-gyeongju .gm-main--split:has(>.gm-map-view):has(>.gm-places,>.gm-review){display:block;position:relative;isolation:isolate;overflow:hidden;border-radius:26px}
  #lg-mate-gyeongju .gm-main--split>.gm-map-view{position:absolute;inset:0;width:100%}
  #lg-mate-gyeongju .gm-main--split:has(>.gm-map-view)>:is(.gm-places,.gm-review){position:absolute;inset:14px auto 14px 14px;width:552px;z-index:6;background:rgba(18,18,32,.88);backdrop-filter:blur(26px) saturate(140%);border:1px solid #ffffff38;box-shadow:0 8px 32px #10102033;transition:transform .28s ease;padding:16px 18px}
  #lg-mate-gyeongju[data-theme=light] .gm-main--split:has(>.gm-map-view)>:is(.gm-places,.gm-review){background:rgba(255,255,255,.9)}
  #lg-mate-gyeongju .gm-main--split.folded>:is(.gm-places,.gm-review){transform:translateX(-106%)}
  #lg-mate-gyeongju .gm-main--split .ride-toggle{position:absolute;z-index:7;left:574px;top:50%;transform:translateY(-50%);color:white;background:#211e32ea;font-size:26px;border:1px solid #fff5;box-shadow:0 4px 15px #0002;border-radius:16px;width:42px;height:78px;transition:left .28s;cursor:pointer}
  #lg-mate-gyeongju .gm-main--split.folded .ride-toggle{left:14px}
  #lg-mate-gyeongju .gm-main--split:not(.folded):has(.ride-toggle) :is(.gm-context,.gm-route-info,.ltm-route-legend,.gm-versus){left:584px}
  #lg-mate-gyeongju .gm-main--split:has(.ride-toggle) .gm-places-head .ltm-sheet__title{font-size:22px}
  #lg-mate-gyeongju .gm-map-controls{pointer-events:auto}
  #ride-note{position:fixed;top:18%;left:50%;transform:translateX(-50%);background:#211e32ee;color:white;border:1px solid #ffffff44;border-radius:18px;padding:14px 22px;z-index:9990;box-shadow:0 6px 28px #0003;font:bold 17px sans-serif;pointer-events:none}
  `;
  const note=document.createElement("div");note.id="ride-note";note.hidden=true;note.role="status";document.body.append(note);
  let hideNote;
  function announce(text){msg(text);note.textContent=text;note.hidden=false;clearTimeout(hideNote);hideNote=setTimeout(()=>note.hidden=true,4200);}
  css.textContent+=`
  #ride-state{position:absolute;top:82px;left:50%;translate:-50% 0;z-index:5;border:1px solid #ffffff50;background:#161628eb;color:white;box-shadow:0 4px 20px #0002;backdrop-filter:blur(22px);border-radius:22px;font:bold 17px sans-serif;padding:11px 19px;display:flex;gap:10px;align-items:center;cursor:pointer}
  #ride-state:before{content:"";width:10px;height:10px;border-radius:50%;background:#ffc963}
  #ride-state.moving:before{background:#60edc6;box-shadow:0 0 0 5px #60edc622}
  #ride-state.done:before{background:#a89bff}
  #lg-mate-gyeongju .route-menu{display:flex;flex-direction:column;gap:10px;justify-content:center}
  .route-menu h2{margin:0 0 4px;font-size:28px;letter-spacing:-1px}
  .route-menu button{cursor:pointer;color:inherit;font:inherit;border:0;border-radius:20px;background:#85809825}
  .route-menu button.route-choice{display:grid;grid-template-columns:124px 1fr;gap:18px;align-items:center;padding:9px;text-align:left;border:2px solid transparent;transition:background .22s,transform .22s}
  .route-choice img,.route-choice .tm-ph{width:124px;height:96px;object-fit:cover;border-radius:13px}
  .route-menu .route-choice[aria-pressed=true]{border-color:var(--route);background:color-mix(in srgb,var(--route) 20%,transparent)}
  .route-choice strong{display:flex;align-items:center;gap:9px;font-size:22px}
  .route-choice i{font:700 16px sans-serif;border-radius:50%;background:var(--route);color:white;padding:6px 9px}
  .route-choice span{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:17px;margin-top:7px}
  .route-choice div{min-width:0}
  .route-choice small.route-why{display:block;margin-top:5px;font-size:15px;color:inherit;opacity:.9;white-space:normal}
  .route-choice small.route-min{display:block;margin-top:2px;font-size:14px;opacity:.75;white-space:normal}
  .route-choice small:empty{display:none}
  .route-menu footer{display:flex;gap:10px;margin-top:8px}
  .route-menu footer button{padding:16px;font-weight:700;font-size:17px}
  .route-menu footer button:last-child{flex:1;background:#8150df;color:white}
  .route-menu button:active{transform:scale(.98)}
  #ride[hidden]{display:none!important}
  #ride-state:disabled{pointer-events:none}
  #ride-state:not(:disabled){pointer-events:auto}
  @media(prefers-reduced-motion:no-preference){
  #mate{transition:translate .9s cubic-bezier(.22,.85,.23,1.1),scale .4s}
  #ride-compare[open]{animation:rideIn .32s ease-out}
  @keyframes rideIn{from{opacity:0;transform:translateY(14px) scale(.97)}}
  }
  `;
  let focusPoint=null, speak, reaction="", reactionTimer;
  const reduced=matchMedia("(prefers-reduced-motion: reduce)");
  const badge=document.createElement("button");
  badge.id="ride-state";badge.onclick=()=>{
    if(!frame?.failed)return el("Play").click();
    frame.retry();
  };
  function motion(){
    const mate=document.getElementById("mate");
    if(!mate)return;
    const point=view==="course"&&reaction&&el("Roam").checked?focusPoint:null;
    if(frame?.ready)frame.host.contentWindow.postMessage({focusPoint:point},qa);
    mate.style.translate="none";
    mate.style.scale=point&&!reduced.matches?"1.055":"1";
  }
  panel.querySelector("#rideRoam").onchange=motion;
  function react(kind,minutes=20,text=""){
    const lines={delay:"앞쪽 도로가 막혀 20분 정도 늦어질 것 같아요. 귀가 시간을 다시 계산할게요.",
      rain:"비 예보가 있어요. 야외 일정에 영향이 있는지 살펴볼게요.",
      hours:"다음 방문지가 일찍 문을 닫아요. 방문 시간을 다시 확인할게요.",
      rest:"잠시 쉬어 갈 만한 곳을 찾아볼게요.",nearby:"찜한 장소에 들를 시간이 있는지 확인할게요."};
    if(!lines[kind]||(view!=="course"&&!(text&&view==="review")))return; // 변경안(재승인) 화면에서도 보고 문장(text)은 말한다
    const target=kind==="nearby"?visits[nearby]:visits[itinerary?.stops[legIndex]?.place_id];
    focusPoint=target&&(kind==="nearby"||kind==="hours"||(kind==="rain"&&target.indoor===false))?[target.point.lng,target.point.lat]:null;
    const said=text||(kind==="delay"&&minutes!==20?lines.delay.replace("20분",minutes+"분"):lines[kind]);
    if(reaction===said&&reactionTimer)return; // 같은 문장이 반응 시간(4.6초) 안에 다시 오면 기록에 두 번 남기지 않는다(YJ3-4)
    clearTimeout(reactionTimer);reaction=text||(kind==="delay"&&minutes!==20?lines.delay.replace("20분",minutes+"분"):lines[kind]);motion();speak(reaction);
    reactionTimer=setTimeout(()=>{reaction="";motion();speak("");},4600);
  }
  // Coordinates are directional. Share requests only within this demo tab.
  const legsCache=new Map(), comparisons=new Map();
  function roadsFor(routes){
    const signature=JSON.stringify(routes);
    const cached=comparisons.get(signature);
    if(cached&&Date.now()-cached.at<120000)return cached.job;
    const job=compareRoads(routes);
    comparisons.set(signature,{job,at:Date.now()});
    return job;
  }
  async function compareRoads(routes){
    const work=new Map();
    const keys=routes.map(route=>route?.slice(1).map((point,j)=>{
      const key=JSON.stringify([route[j],point]);
      const cached=legsCache.get(key);
      if(!cached||Date.now()-cached.at>120000)work.set(key,null);
      return key;
    }));
    const queue=[...work.keys()];
    async function worker(){
      while(queue.length){
        const key=queue.shift();
        try{
          const response=await fetch("/road",{method:"POST",body:key,signal:AbortSignal.timeout(15000)});
          const leg=(await response.json())?.[0];
          if(!response.ok||!(leg?.seconds>0&&leg.meters>0&&leg.path?.length>1))throw Error();
          legsCache.set(key,{at:Date.now(),leg});
        }catch{legsCache.delete(key);}
      }
    }
    await Promise.all([worker(),worker()]);
    return keys.map(ids=>{
      const legs=ids?.map(k=>legsCache.get(k)?.leg);
      return legs?.length&&legs.every(Boolean)?legs:null;
    });
  }
  let selected=0,previousList,selectRoute,allRoutes=false,shown=null;   // shown: 지금 떠 있는 코스 비교 카드(말로 고르기용)
  function compare(list,picks,choose,photo,mapCard,controls,preview,manual,settings,ask,read,notify){
    const fit=list.candidates.filter(c=>c.place&&!c.checks.some(k=>k.state==="violated"));
    // 한 코스는 한 지역으로만 묶는다(지역을 모르면 그대로): 세 곳이 여러 도시에 흩어지지 않게 한다. 목록·course_pick은 그대로다.
    const oneArea=items=>{const area=items[0]?.place.region;return area?items.filter(c=>c.place.region===area):items;};
    // 취향 맞춤: 서버가 고른 곳(picks) 중 가장 가까운 곳의 지역에서, 고른 곳 먼저 → 취향 점수 순으로 채운다.
    const picked=picks.map(id=>fit.find(c=>c.id===id)).filter(Boolean);
    const anchor=[...picked].sort((a,b)=>(a.travel_min??Infinity)-(b.travel_min??Infinity))[0];
    const byTaste=[...fit].sort((a,b)=>(b.taste?.score||0)-(a.taste?.score||0)||a.rank-b.rank);
    const favorite=anchor?oneArea([...new Set([anchor,...picked,...byTaste])]).slice(0,Math.max(picked.length,1)):[];
    const close=fit.filter(c=>Number.isFinite(c.travel_min)).sort((a,b)=>a.travel_min-b.travel_min||a.rank-b.rank);
    // 세 코스는 선정 기준이 서로 다르다: 취향 맞춤(취향 점수), 여유롭게(이동이 짧은 곳), 다채롭게(취향 맞춤에 없는 곳 중 서로 다른 종류).
    const inFavorite=new Set(favorite.map(c=>c.id)),relaxed=oneArea(close);
    // 다채롭게: 종류가 가장 다양한 지역 하나(같으면 가까운 지역)에서 종류마다 한 곳씩.
    const rest=[...fit].sort((a,b)=>Number(inFavorite.has(a.id))-Number(inFavorite.has(b.id))||a.rank-b.rank);
    const variety=first=>{
      const seen=new Set();
      return oneArea([first,...rest]).filter(c=>{const tag=c.place.category||c.theme;return !seen.has(tag)&&seen.add(tag);}).slice(0,3);
    };
    const mixed=close.map(variety).reduce((best,items)=>items.length>best.length?items:best,[]);
    const root=document.createElement("section");root.className="ltm-main gm-main--split";
    const menu=document.createElement("aside");menu.className="ltm-sheet gm-places route-menu";
    menu.innerHTML="<h2>오늘의 코스</h2>";
    const switcher=document.createElement("button");
    switcher.style.cssText="float:right;font:600 16px sans-serif;padding:9px 14px;color:inherit";
    const toggleLabel=()=>{switcher.textContent=allRoutes?"선택만 보기":"전체 보기";switcher.setAttribute("aria-pressed",String(allRoutes));};
    toggleLabel();menu.querySelector("h2").append(switcher);
    switcher.onclick=()=>{allRoutes=!allRoutes;toggleLabel();if(frame?.payload.options){frame.payload.allRoutes=allRoutes;showMap();}};
    const groups=[],used=new Set();
    const sigOf=items=>items.map(c=>c.id).sort().join();
    // 가까운 곳들이 취향 맞춤과 같으면 여유롭게는 한 곳을 덜 들른다(같은 코스를 두 번 보이지 않게).
    const easy=relaxed.slice(0,sigOf(relaxed.slice(0,3))===sigOf(favorite)?favorite.length-1:3);
    for(const [name,items] of [["취향 맞춤",favorite],["여유롭게",easy],["다채롭게",mixed]]){
      const sig=sigOf(items);
      if(!sig||used.has(sig)||items.some(c=>!model.placeXY(c.place_id,c.place)))continue;
      used.add(sig);groups.push({name,items});
    }
    if(previousList!==list){selected=0;folded=false;previousList=list;}
    if(selected>=groups.length)selected=0;
    const options=groups.map(g=>[model.START.xy,...g.items.map(c=>model.placeXY(c.place_id,c.place)),model.START.xy]);
    const map=mapCard({view:"places",candidates:groups.flatMap(g=>g.items),options},[controls()]);
    const cards=groups.map(({name,items},i)=>{
      const btn=document.createElement("button");btn.className="route-choice";
      btn.style.setProperty("--route",["#8355ee","#008674","#d04b17"][i]);
      const first=items[0], info=document.createElement("div");
      info.innerHTML="<strong><i>"+"ABC"[i]+"</i>"+name+"</strong><span></span><small class=\"route-why\"></small><small class=\"route-min\"></small>";
      const names=items.map(c=>window.MateFlow.placeLabel(c.place.name));
      info.querySelector("span").textContent=names.length>2?names.slice(0,2).join(" · ")+" 외 "+(names.length-2)+"곳":names.join(" · ");
      const note=window.MateFlow?.courseNote?.(name,items)||{reason:"",travel:""};   // 추천 이유 한 줄·이동 시간(서버 travel_min 그대로, 없으면 비움)
      info.querySelector(".route-why").textContent=note.reason;info.querySelector(".route-min").textContent=note.travel;
      btn.title=names.join(" · ");btn.setAttribute("aria-pressed",String(i===selected));
      btn.append(photo(first.place_id,first.place.name),info);menu.append(btn);
      btn.onclick=()=>selectRoute(i);return btn;
    });
    const metrics=cards.map(card=>{
      const node=document.createElement("small");node.style.cssText="display:block;font-size:15px;margin-top:6px;font-weight:600";
      node.textContent="일정 계산 중…";card.lastChild.append(node);return node;
    });
    const liveValues=cards.map(card=>{
      const row=document.createElement("small");
      row.style.cssText="display:block;font-size:15px;font-weight:700;margin-top:3px";
      card.lastChild.append(row);return row;
    });
    let compared=[], latest=[], checking=false;
    function arrival(result){
      const day=result.return_day;
      return (day===1?"다음 날 ":day>1?day+"일 뒤 ":"")+result.eta;
    }
    function orderedItems(group,result){
      return result.order.map(id=>group.items.find(c=>c.place_id===id));
    }
    const placeIds=groups.map(g=>g.items.map(c=>c.place_id));
    const labels={hours:"영업시간",return_by:"귀가",weather:"날씨",arrive_by:"도착"};
    // 엔진 결과를 카드에 그린다. realRoads면 카카오 실도로 시간으로 다시 계산한 값이다.
    function applyResults(results,realRoads){
      latest=results;
      groups.forEach((g,i)=>{
        const result=results[i];
        if(!result){metrics[i].textContent="운전·귀가 시각 확인 불가";return;}
        const ordered=orderedItems(g,result);
        // 서버가 너무 먼 곳·귀가를 넘기는 곳을 묶음에서 뺐으면(server/app/course_fit.py) 카드·[코스 확인]도 그 묶음을 쓴다
        if(ordered.length&&ordered.every(Boolean)&&ordered.length<g.items.length){
          g.items=ordered;placeIds[i]=result.order;
          const note=window.MateFlow?.courseNote?.(g.name,ordered)||{reason:"",travel:""};
          cards[i].querySelector(".route-why").textContent=note.reason;cards[i].querySelector(".route-min").textContent=note.travel;
        }
        if(ordered.every(Boolean)){
          options[i]=[model.START.xy,...ordered.map(c=>model.placeXY(c.place_id,c.place)),model.START.xy];
          const firstLeg=realRoads&&compared[i]?.[0];
          cards[i].querySelector(".route-min").textContent=firstLeg?
            "첫 곳 "+window.MateFlow.placeLabel(ordered[0].place.name)+"까지 약 "+Math.ceil(firstLeg.seconds/60)+"분":"";
          cards[i].title=ordered.map(c=>window.MateFlow.placeLabel(c.place.name)).join(" → ");
          cards[i].querySelector("span").textContent=ordered.map(c=>window.MateFlow.placeLabel(c.place.name)).join(" · ");
          cards[i].firstChild.replaceWith(photo(ordered[0].place_id,ordered[0].place.name));
        }
        const warn=result.warnings.map(k=>labels[k]||"조건").join("·");
        metrics[i].textContent=(realRoads?"":"예상 시간 기준 · ")+"운전 "+result.drive+"분 · "+arrival(result)+" 귀가"+(result.late_min?" · "+result.late_min+"분 초과":"")+(warn?" · "+warn+" 주의":result.unknown?" · 확인 필요":"");
      });
      // 서버가 곳을 빼서 앞 카드와 같은 코스가 되면 그 카드는 숨긴다.
      groups.forEach((g,i)=>{
        const same=groups.findIndex(x=>sigOf(x.items)===sigOf(g.items));
        cards[i].style.display=same<i?"none":"";
        if(same<i&&selected===i)selectRoute(same);
      });
      const valid=results.map((r,i)=>r&&!cards[i].style.display?{i,drive:r.drive,eta:r.eta,warnings:r.warnings}:null).filter(Boolean);
      cards.forEach(card=>card.querySelector("[data-tag]")?.remove());
      if(valid.length>1){
        const tagged=window.MateFlow.courseTags(valid);   // 귀가 주의 코스에는 "가장 일찍 귀가"를 붙이지 않는다
        for(const v of valid){
          const tags=tagged[v.i]||[];
          if(!tags.length)continue;
          const tag=document.createElement("small");tag.dataset.tag="";
          tag.style.cssText="display:block;font-size:14px;font-weight:700;margin-top:2px;color:var(--route)";
          tag.textContent="✓ "+tags.join(" · ");cards[v.i].lastChild.append(tag);
        }
      }
    }
    // 코스마다 도로를 조회하고, 그 시간을 서버 구간표에 기록한 뒤 엔진이 다시 계산한다.
    // 그래야 코스 카드·확정 안내·귀가 예정이 모두 같은 숫자를 쓴다. 조회 실패 구간은 구간표 값으로 둔다(0분 처리 안 함).
    async function settle(first){
      let current=first;
      for(let round=0;round<2;round++){
        liveValues.forEach(row=>row.textContent="실도로 조회 중…");
        const routes=options.map((route,i)=>current[i]?route:null);
        compared=await roadsFor(routes);
        if(!root.isConnected)return;
        const roads=new Map();
        compared.forEach((legs,i)=>{
          if(!legs||!current[i])return;
          const ids=["home",...current[i].order,"home"];
          legs.forEach((l,j)=>roads.set(ids[j]+">"+ids[j+1],{from:ids[j],to:ids[j+1],seconds:Math.round(l.seconds),meters:Math.round(l.meters)}));
        });
        compared.forEach((legs,i)=>liveValues[i].textContent=legs?"카카오 실도로 기준":"실시간 도로를 못 받아 예상 시간 기준");
        if(frame?.payload.options===options){
          frame.payload.geometry=compared.map(legs=>legs?.flatMap(l=>l.path)||null);
          if(frame.ready)showMap();
          else frame.redrawCanvas();
        }
        if(!roads.size)return;
        let next;
        try{next=await preview({groups:placeIds,roads:[...roads.values()]});}catch{return;}
        if(!root.isConnected||!Array.isArray(next))return;
        const sameOrder=next.every((n,i)=>!n||!current[i]||n.order.join()===current[i].order.join());
        current=next;applyResults(next,true);
        if(sameOrder)return;
      }
      // 재계산으로 순서가 바뀐 경우 이전 순서의 도로를 주행에 쓰지 않는다.
      compared=await roadsFor(options.map((route,i)=>current[i]?route:null));
      if(root.isConnected&&frame?.payload.options===options){
        frame.payload.geometry=compared.map(legs=>legs?.flatMap(l=>l.path)||null);
        if(frame.ready)showMap();
        else frame.redrawCanvas();
      }
    }
    const ready=preview(placeIds).then(results=>{
      if(!root.isConnected)return;
      applyResults(results,false);
      return settle(results);
    }).catch(()=>{
      latest=[];
      if(root.isConnected)metrics.forEach(node=>node.textContent="귀가 시각 확인 불가 · 조건을 다시 확인해 주세요.");
    });
    const footer=document.createElement("footer");
    footer.innerHTML="<button>조건 수정</button><button>직접 담기</button><button>코스 확인</button>";
    footer.children[0].onclick=settings;footer.children[1].onclick=manual;
    const next=footer.lastChild;
    async function improvements(group){
      const pool=fit.filter(c=>model.placeXY(c.place_id,c.place));
      const byPlace=new Map(pool.map(c=>[c.place_id,c]));
      const drafts=await preview({groups:[group.items.map(c=>c.place_id)],alternatives:[...byPlace.keys()]});
      const choices=[];
      const seen=new Set();
      const names=ids=>ids.map(id=>byPlace.get(id).place.name).join(" · ");
      const kinds=["trim","replace","drop","multi"];
      // 다양한 방법을 먼저 비교하고 남은 자리는 같은 방식의 다른 경로로 채운다.
      const queues=kinds.map(kind=>drafts.filter(d=>d.kind===kind)
        .sort((a,b)=>Number(b.estimated_ok)-Number(a.estimated_ok)));
      while(root.isConnected&&choices.length<3&&queues.some(q=>q.length)){
        const batch=queues.filter(q=>q.length).map(q=>q.shift());
        const routes=batch.map(d=>[model.START.xy,...d.order.map(id=>{
          const c=byPlace.get(id);
          return model.placeXY(id,c.place);
        }),model.START.xy]);
        const roadsByRoute=await roadsFor(routes);
        for(const [i,draft] of batch.entries()){
          const legs=roadsByRoute[i];
          if(!legs||!root.isConnected)continue;
          const ids=["home",...draft.order,"home"];
          const roads=legs.map((leg,j)=>({from:ids[j],to:ids[j+1],seconds:Math.round(leg.seconds),meters:Math.round(leg.meters)}));
          let trim=draft.kind==="trim";
          let [plan]=await preview({groups:[draft.order],roads,trim,fixed:true});
          let reduction=0;
          if(draft.replacement&&plan&&(plan.return_state==="violated"||plan.warnings.length)){
            const [short]=await preview({groups:[draft.order],trim:true,fixed:true});
            if(short){
              reduction=plan.stay-short.stay;
              trim=true;
              plan=short;
            }
          }
          if(plan?.return_state!=="met"||plan.warnings.length)continue;
          const signature=draft.order.slice().sort().join();
          if(seen.has(signature))continue;
          seen.add(signature);
          const removed=names(draft.removed);
          const title=draft.kind==="trim"?"체류 총 "+draft.saved+"분 단축":
            draft.replacement?removed+" → "+names([draft.replacement])+(reduction>0?" · 체류 "+reduction+"분 단축":""):removed+" 제외";
          choices.push({title,eta:arrival(plan),unknown:plan.unknown,run:()=>{
            road=legs;
            roadKey=JSON.stringify(routes[i]);
            choose(draft.order.map(id=>byPlace.get(id).id),{trim,expected_return:plan.return_at});
          }});
          if(choices.length===3)break;
        }
      }
      return choices;
    }
    next.onclick=async()=>{
      if(checking)return;
      checking=true;
      const index=selected, group=groups[index];
      next.disabled=true;
      next.textContent="귀가 시간 확인 중…";
      try{
        await ready;
        if(!root.isConnected||index!==selected)return;
        const result=latest[index];
        if(!result||result.return_state==="unknown")return notify("귀가 시각을 확인할 수 없어요. 조건을 다시 확인해 주세요.");
        if(result.return_state==="violated"){
          next.textContent="대안 실도로 확인 중…";
          const choices=await improvements(group);
          if(!root.isConnected||index!==selected)return;
          const late=arrival(result)+" 귀가 예정으로 "+(result.late_min?result.late_min+"분 ":"")+"늦어요. ";
          if(!choices.length){
            const message=late+"장소를 다시 고르거나 귀가 시간을 바꿔 주세요.";
            notify(message);read(message);return;
          }
          ask({key:"adjustments",title:late+"어떻게 바꿀까요?",choices});
          read(late+choices.map((option,i)=>(i+1)+"번, "+option.title+", "+option.eta+" 귀가.").join(" "));
          return;
        }
        road=compared[index]||null;
        roadKey=road?JSON.stringify(options[index]):null;
        choose(orderedItems(group,result).map(c=>c.id));
      }catch{
        if(root.isConnected)notify("코스 계산에 실패했어요. 다시 시도해 주세요.");
      }finally{
        checking=false;next.disabled=false;next.textContent="ABC"[selected]+" 코스 확인 ›";
      }
    };
    const explain=document.createElement("button");
    explain.textContent="코스 설명 듣기";
    explain.style.cssText="margin-left:12px;font-size:15px;color:inherit";
    explain.onclick=()=>read(groups.map((group,i)=>{
      if(cards[i].style.display)return "";
      const result=latest[i];
      const first=result?orderedItems(group,result)[0]:group.items[0];
      return "ABC"[i]+"는 "+group.name+" 코스로 "+first.place.name+"부터 방문해요."+
        (result?.late_min?" 귀가 시간보다 "+result.late_min+"분 늦어요.":"");
    }).filter(Boolean).join(" "));
    menu.querySelector("h2").append(explain);
    if(!groups.length){menu.querySelector("h2").textContent="추천 가능한 코스가 없어요";next.hidden=true;}
    shown={names:groups.map(g=>g.name),root,next,places:()=>groups.map((g,i)=>cards[i].style.display?[]:g.items.map(c=>c.place?.name||"")),  // 카드마다 장소 이름(숨긴 카드는 빈 목록, 말 빼기·추가용)
      pick:i=>{if(!cards[i]||next.hidden)return false;if(cards[i].style.display)return false;selectRoute(i);next.onclick();return true;},
      // 아래 버튼과 같은 말(flow.js courseActionFromSpeech): 버튼을 누른 것과 같은 함수를 부른다
      act:{confirm:()=>{next.onclick();return true;},settings:()=>{settings();return true;},manual:()=>{manual();return true;}}};
    selectRoute=i=>{
      if(!cards[i])return;
      selected=i;cards.forEach((c,n)=>c.setAttribute("aria-pressed",String(n===i)));
      next.style.background=["#7441de","#007567","#b93c13"][i];next.textContent="ABC"[i]+" 코스 확인 ›";
      const cp=window.MateFlow.comparePins(current?.data?.model?.options,i,current?.data?.model?.pins?.[0]);
      if(cp){current.data.model.pins=cp;if(frame?.payload)frame.payload.pins=cp;}
      if(frame?.canvas===map.querySelector("canvas")&&frame.payload.options){
        frame.payload.selected=i;if(frame.ready)showMap();
      }
      // 기본 지도(8765 지도가 없을 때): 고른 코스의 연결선으로 바꿔 그린다(전에는 카드를 골라도 기본 지도가 그대로였다)
      const fm=current?.data?.model;
      if(fm?.options?.[i]&&!frame?.ready&&current.data.canvas.isConnected){fm.route=fm.options[i];current.fallback();}
    };
    selectRoute(selected);menu.append(footer);root.append(menu,map);return root;
  }
  document.head.append(css);
  document.body.append(panel);
  const el = id => panel.querySelector("#ride"+id);
  const msg = text => el("Msg").textContent = text;
  el("From").value = origin;
  if(q.has("roam"))el("Roam").checked=q.get("roam")==="1";
  if(q.has("scene"))el("Scene").value=q.get("scene");
  el("At").value = el("Clock").value = departure;
  const controlPage=location.pathname.endsWith("/controls.html");
  const channel=new BroadcastChannel("mate-demo-5512");
  panel.hidden=false;
  if(!controlPage){
    const handle=panel.querySelector("summary");
    handle.textContent="시연 설정";
    handle.style.cssText="touch-action:none;cursor:grab;user-select:none";
    panel.style.cssText="right:18px;bottom:12px;max-width:95vw";
    const body=panel.querySelector("div");
    body.style.cssText="width:min(300px,82vw);max-height:72vh;overflow:auto";
    let drag, moved=false;
    function place(x,y){
      const left=Math.max(0,Math.min(x,innerWidth-panel.offsetWidth));
      const top=Math.max(0,Math.min(y,innerHeight-panel.offsetHeight));
      Object.assign(panel.style,{left:left+"px",top:top+"px",right:"auto",bottom:"auto"});
    }
    function clamp(){place(panel.offsetLeft,panel.offsetTop);}
    handle.onpointerdown=e=>{
      moved=false;drag=[e.clientX,e.clientY,panel.offsetLeft,panel.offsetTop];
      handle.setPointerCapture(e.pointerId);
    };
    handle.onpointermove=e=>{
      if(!drag)return;
      const dx=e.clientX-drag[0],dy=e.clientY-drag[1];
      if(Math.hypot(dx,dy)>5)moved=true;
      if(moved)place(drag[2]+dx,drag[3]+dy);
    };
    handle.onpointerup=handle.onpointercancel=()=>{drag=null;};
    handle.onclick=e=>{if(moved){e.preventDefault();moved=false;}};
    panel.ontoggle=()=>{if(panel.style.left)clamp();};
    addEventListener("resize",clamp);
    addEventListener("keydown",e=>{if(e.key==="F2"){e.preventDefault();panel.hidden=!panel.hidden;if(!panel.hidden)panel.open=true;}});
    const hide=document.createElement("button");hide.textContent="설정 숨기기 · F2";hide.onclick=()=>panel.hidden=true;body.append(hide);

    const speedLabel=document.createElement("label");speedLabel.textContent="주행 속도";speedLabel.append(el("Speed"));el("Scene").parentElement.after(speedLabel);
    el("New").textContent="출발 조건 적용 · 새 여행";
    el("From").onfocus=()=>el("From").select();
    el("Plan").textContent="조건 열기";
    const now=document.createElement("button");now.textContent="현재 시각";
    now.onclick=()=>el("At").value=new Intl.DateTimeFormat("en-GB",{timeZone:"Asia/Seoul",hour:"2-digit",minute:"2-digit",hourCycle:"h23"}).format(new Date());
    el("At").parentElement.after(now);
    const hint=document.createElement("small");hint.textContent="목록에서 고르거나 아래에서 주소·장소를 검색해 출발지로 정하세요. 날짜는 시연일 기준입니다.";el("From").parentElement.before(hint);
  }
  {
    // 자유 주소 검색(카카오 장소 검색). 결과를 고르면 출발·귀가 칸에 채우고, 새 여행에서 그 좌표로 계산한다.
    const search=document.createElement("div");
    search.innerHTML='<label>주소·장소 검색<input id="rideAddr" placeholder="예: 울산시청, 경주역"></label><button id="rideAddrGo" type="button">검색</button><div id="rideAddrList"></div>';
    el("From").parentElement.after(search);
    const list=search.querySelector("#rideAddrList");
    async function find(){
      const text=search.querySelector("#rideAddr").value.trim();
      list.textContent="";
      if(text.length<2)return msg("검색어를 두 글자 이상 입력하세요.");
      msg("검색 중…");
      let found=null;
      try{
        const res=await fetch("/geocode",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({q:text})});
        found=await res.json();
      }catch{found=null;}
      if(!Array.isArray(found))return msg("주소 검색을 쓸 수 없어요 · 목록에서 골라 주세요.");
      if(!found.length)return msg("검색 결과가 없어요.");
      msg("출발지를 골라 주세요.");
      for(const item of found){
        const b=document.createElement("button");b.type="button";b.dataset.addr="";
        b.textContent=item.name+(item.address?" · "+item.address:"");
        b.onclick=()=>{picked=item;el("From").value=item.name;list.textContent="";msg("‘"+item.name+"’ 선택 · 새 여행을 눌러 적용하세요.");};
        list.append(b);
      }
    }
    search.querySelector("#rideAddrGo").onclick=find;
    search.querySelector("#rideAddr").onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();find();}};
  }
  if(controlPage){
    document.body.style.cssText="background:#10131e;color:white;font:16px sans-serif";
    panel.querySelector("section").hidden=false;
    el("ContactGo").hidden=true; // 연락처는 주행 화면에서만 표시한다.
    panel.open=true;panel.style.cssText="position:relative;inset:auto;margin:5vh auto;width:min(500px,94vw);padding:18px";
    panel.firstChild.textContent="Travel Mate · 시연 설정";
    panel.querySelector("div").style.cssText="width:auto;max-height:none";
    el("New").textContent="설정한 여행 열기";el("Plan").textContent="서비스에서 조건 열기";
    fetch("/origins.json").then(r=>r.json()).then(data=>{
      for(const name of Object.keys(data))el("Places").append(new Option(name,name));
      el("New").onclick=()=>{
        const free=picked?.name===el("From").value?picked:null;
        if((!free&&!Object.hasOwn(data,el("From").value))||!el("At").value)return msg("검색한 출발지나 목록의 장소와 시간을 선택하세요.");
        window.open("travel.html?"+rideQuery({from:el("From").value,...(free?{lat:free.lat,lng:free.lng}:{}),at:el("At").value,scene:el("Scene").value,speed:el("Speed").value,run:crypto.randomUUID()}),"mateDemo");
      };
    });
    const sendConfig=()=>channel.postMessage({config:true,scene:el("Scene").value,speed:el("Speed").value,
      flags:Object.fromEntries([...panel.querySelectorAll("input[type=checkbox]")].map(input=>[input.id,input.checked])),
      rest:el("RestMin").value,wx:el("WxMin").value});
    panel.onchange=sendConfig;
    panel.querySelectorAll("button:not(#rideNew):not(#rideAddrGo)").forEach(b=>b.onclick=()=>channel.postMessage({action:b.id,event:b.dataset.event,at:el("Clock").value}));
    channel.onmessage=({data})=>{if(data.ready)sendConfig();if(data.status)for(const [k,v] of Object.entries(data.status))el(k).textContent=v;};
    return {};
  }
  if(["0.5","1","2","4"].includes(q.get("speed")))speed=Number(el("Speed").value=q.get("speed"));
  // 설정은 적용 버튼 없이 바로 쓰인다(쓰는 순간에 값을 읽는다). 바꿨을 때 언제부터 반영되는지 알려 준다.
  const applied={AutoRain:"비 피하기 조건 자동 추가",Seqdelay:"기본 시연 · 정체",Seqnearby:"기본 시연 · 근처 찜",Seqwait:"기본 시연 · 대기 증가",Seqhours:"기본 시연 · 조기 마감",Seqrain:"기본 시연 · 비",Seqrest:"기본 시연 · 휴식",Live:"실시간 교통",Wx:"실시간 기상",WxMin:"비 판단 기준",Sug:"근처 찜·휴식 제안",RestMin:"휴식 기준",Roam:"메이트 위치 안내",Speed:"주행 속도",Scene:"자동 시연"};
  panel.addEventListener("change",e=>{
    const id=e.target.id?.slice(4), name=applied[id];
    if(!name)return;
    const on=e.target.type==="checkbox"?(e.target.checked?" 켬":" 끔"):"";
    const when=id==="Speed"||id==="Roam"?"바로 적용":id==="Scene"?"새 여행부터 적용(이번 여행에서 이미 실행했으면 다시 안 일어나요)":id.startsWith("Seq")?"이번 여행에서도 아직 안 일어난 상황부터 바로 적용":"다음 점검 때부터 적용(구간의 약 25%마다 점검)";
    msg(name+on+" · "+when);
  });
  channel.onmessage=({data})=>{
    if(data.config){
      el("Scene").value=data.scene;
      speed=Number(el("Speed").value=data.speed);
      for(const input of panel.querySelectorAll("input[type=checkbox]")){
        if(typeof data.flags?.[input.id]==="boolean")input.checked=data.flags[input.id];
      }
      el("RestMin").value=data.rest;el("WxMin").value=data.wx;motion();return;
    }
    if(data.action==="ridePlan")return el("Plan").click();
    if(view!=="course")return;
    el("Clock").value=data.at;
    const b=Array.from(panel.querySelectorAll("button")).find(b=>data.event?b.dataset.event===data.event:b.id===data.action);
    if(b&&b!==el("New"))b.click();
  };
  channel.postMessage({ready:true});
  setInterval(()=>channel.postMessage({status:Object.fromEntries(["Info","Msg","Play","Sky","Check","Map"].map(k=>[k,el(k).textContent]))}),500);
  let visits={}, nearby=null, lastCheck=0, rain=false;
  function init(m, a, send, speaker) {
    speak=speaker;
    fetch("/visits.json").then(r=>r.json()).then(data=>visits=data);
    model=m; inject=send; el("Plan").onclick=()=>{
      if(el("From").value.trim()!==origin||el("At").value!==departure)return msg("출발 조건 적용 · 새 여행을 먼저 눌러 주세요.");
      panel.open=false;a();
    };
    fetch("/origins.json").then(r=>r.json()).then(places=>{
      for (const name of Object.keys(places)) el("Places").append(new Option(name,name));
      const point=custom||places[origin];
      if (!point) return msg("목록의 출발지를 고르거나 주소를 검색하세요.");
      model.START.name=origin; model.START.xy=[point.lng,point.lat];
      el("New").onclick=()=>{
        const from=el("From").value.trim(), at=el("At").value;
        const free=picked&&picked.name===from?picked:null;
        if((!Object.hasOwn(places,from)&&!free)||!at) return msg("목록의 장소나 검색한 주소와 출발 시간을 입력하세요.");
        location.search=rideQuery({from,at,...(free?{lat:free.lat,lng:free.lng}:{}),scene:el("Scene").value,speed:el("Speed").value,roam:el("Roam").checked?"1":"0",run:crypto.randomUUID()});
      };
    });
    el("Map").textContent="일정은 예상 시간 기준";
  }
  const qaEnd = window.MateFlow.mapEndpoint(location), qa = qaEnd.origin;   // 배포 도메인에서는 같은 도메인의 /map
  addEventListener("message", e=>{
    if(e.origin!==qa||!frame||e.source!==frame.host.contentWindow)return;
    if(Number.isInteger(e.data?.pick)&&frame.payload.options){selectRoute(e.data.pick);return;}
    if(e.data==="map-ready"){frame.ready=true;mapDown=false;mapRetries=0;}
    if(!current||!frame.canvas.isConnected)return;
    if(e.data==="map-failed"){frame.useCanvas();retryMap(frame);return;}
    if(e.data==="map-blank"){frame.ready=false;frame.useCanvas();return;} // 지도는 떴는데 타일이 하얗다: 기본 지도로 돌린다
    if(e.data!=="map-ready")return;
    frame.ready=true;showMap();
    if(current.data.model.car)sync();
  });
  // 카카오 지도(SDK)가 한 번 실패해도 영영 기본 지도에 머물지 않게: 몇 초 뒤 같은 지도 창을 다시 불러 본다(최대 3번).
  let mapRetries=0;
  function retryMap(f){
    if(!window.MateFlow.mapRetryDue(mapRetries))return;
    mapRetries++;
    setTimeout(()=>{if(frame===f&&!f.ready&&f.host.isConnected)f.host.src=f.host.src;},window.MateFlow.MAP_RETRY_MS);
  }
  const garage=document.createElement("div");
  garage.style.cssText="position:fixed;left:-3000px;top:0;width:1400px;height:700px;visibility:hidden";
  document.body.append(garage);
  function park(){
    if(frame?.host.isConnected && garage.moveBefore)garage.moveBefore(frame.host,null);
  }
  // 지도 두 장(카카오 iframe·기본 지도 캔버스) 중 보일 쪽을 정하는 곳은 여기 하나다(flow.js mapSurface).
  function surface(f,ready){
    const kakao=window.MateFlow.mapSurface(ready)==="kakao";
    f.host.style.visibility=kakao?"visible":"hidden";
    f.canvas.style.visibility=kakao?"hidden":"visible";
  }
  function showMap(){
    el("Map").textContent=frame.estimated?"예상 경로 · 예상 시간 기준":frame.lines?"카카오 도로 · 다음 동기화부터 교통 반영":"카카오 지도 · 일정은 예상 시간 기준";
    surface(frame,true);
    const credit=frame.canvas.parentElement.querySelector(".gm-attribution");
    if(credit){
      credit.style.bottom="35px";
      const p=frame.payload;
      credit.textContent=frame.estimated?"예상 경로 · 예상 시간 기준":frame.lines||p.geometry?.[p.selected]?"카카오 도로 · 조회 시점 기준":
        p.geometry||frame.failed?"도로 확인 불가":p.options||current.data.model.route?"도로 조회 중…":"카카오 지도";
    }
    frame.host.contentWindow.postMessage(window.MateFlow.cleanMapPayload(frame.payload),qa);
  }
  let estimateSpoken="";
  const ESTIMATE_SAY="실시간 도로 정보를 못 받아 예상 시간으로 안내할게요.";
  let folded=false, mapDown=false;   // mapDown: 8765 지도가 한 번 응답하지 않았다(다음 지도부터 기본 지도를 바로 보인다)
  function setup(data) {
    const {canvas,model:m}=data;
    if(m.options){const cp=window.MateFlow.comparePins(m.options,selected,m.pins?.[0]);if(cp)m.pins=cp;}   // 코스 비교 중 기본 지도: 후보 핀 대신 고른 코스의 방문지 핀
    const box=canvas.parentElement, split=box.closest(".gm-main--split");
    const canReuse=frame?.host.isConnected && box.moveBefore;
    const host=canReuse?frame.host:document.createElement("iframe");
    canvas.style.visibility="hidden";
    const credit=box.querySelector(".gm-attribution");
    if(credit)credit.textContent="지도 연결 중";
    if(canReuse)box.moveBefore(host,canvas.nextSibling);
    else{
      host.className="gm-map";host.title="카카오 지도";
      host.style.cssText="border:0;visibility:hidden";host.src=qaEnd.base+"/?team-map";
      canvas.after(host);
    }
    const lines=road && JSON.stringify(m.route)===roadKey ? road.map(l=>l.path) : null;
    frame={canvas,host,ready:canReuse&&frame.ready,lines,payload:{options:m.options,selected,allRoutes,pins:m.pins,paths:lines||[],roads:!!lines}};
    if(m.route&&!lines){
      const target=frame;
      const id=JSON.stringify(m.route);
      target.retry=()=>{
        if(frame!==target||!canvas.isConnected)return;
        target.failed=false;
        badge.disabled=true;
        badge.textContent="도로 조회 중…";
        // 성공한 구간은 재사용하고 실패한 비교 결과만 만료시킨다.
        comparisons.delete(JSON.stringify([m.route]));
        loadRoad();
      };
      function loadRoad(){
        const request=m.missing?Promise.resolve([null]):roadsFor([m.route]);
        request.then(([legs])=>{
          if(frame!==target||!canvas.isConnected)return;
          if(legs){
            road=legs;roadKey=id;
            frame.lines=frame.payload.paths=legs.map(l=>l.path);
            frame.payload.roads=true;
            if(view==="course"&&wantPlay&&ratio<1){
              playing=true;last=performance.now();el("Play").textContent="정지";
            }
          }else if(window.MateFlow.roadOutcome(m.route,null,m.missing).kind==="estimate"){
            // 도로 조회가 안 되면(키 없음·쿼터·네트워크) 멈추지 않고 방문지를 직선으로 이은 예상 경로로 계속 간다. 시간은 이미 있는 예상 시간(legPlanMin)을 쓴다.
            frame.lines=frame.payload.paths=window.MateFlow.roadOutcome(m.route,null,m.missing).lines;
            frame.payload.roads=false;frame.estimated=true;
            if(estimateSpoken!==id){estimateSpoken=id;msg("시연 · 도로 조회 실패, 예상 시간으로 진행");speak(ESTIMATE_SAY);}
            if(view==="course"&&wantPlay&&ratio<1){
              playing=true;last=performance.now();el("Play").textContent="정지";
            }
          }else frame.failed=true;
          if(frame.ready)showMap();
          if(view==="course")sync();
          else if(!frame.ready)current.fallback();
        });
      }
      loadRoad();
    }
    if(split?.querySelector(".gm-places,.gm-review")){
      const toggle=split.querySelector(".ride-toggle")||document.createElement("button");
      toggle.className="ride-toggle";split.append(toggle);
      function resize(){
        split.classList.toggle("folded",folded);
        toggle.textContent=folded?"›":"‹";
        toggle.title=folded?"목록 펼치기":"목록 접기";
        toggle.setAttribute("aria-label",toggle.title);toggle.setAttribute("aria-expanded",String(!folded));
        split.querySelector(".ltm-sheet").inert=folded;
        frame.payload.inset=folded?80:620;
      }
      toggle.onclick=()=>{folded=!folded;resize();if(frame.ready)showMap();};resize();
    }
    const controls=box.querySelector(".gm-map-controls");
    if(controls)Array.from(controls.children).forEach((btn,i)=>{
      btn.style.pointerEvents="auto";btn.style.cursor="pointer";
      btn.onclick=()=>{if(frame.ready)i===2?showMap():host.contentWindow.postMessage({zoom:i?1:-1},qa);};
    });
    const target=frame;
    target.redrawCanvas=()=>current?.fallback();
    target.useCanvas=()=>{
      if(frame!==target||frame.ready||!canvas.isConnected)return;
      mapDown=true;
      surface(target,false);
      if(credit)credit.textContent=model.ATTRIBUTION;
      el("Map").textContent="기본 지도 · 카카오 지도 연결 확인 필요";
      current.fallback();
    };
    if(frame.ready)showMap();
    else {
      // SDK를 기다리는 동안에도 실도로와 차를 그린다. 두 지도를 동시에 노출하지 않는다.
      surface(target,false);
      if(credit)credit.textContent=model.ATTRIBUTION;
      if(mapDown)target.useCanvas();
      else setTimeout(target.useCanvas,9000);   // SDK가 느린 망(배포)에서 4.5초만에 기본 지도로 떨어지지 않게
    }
  }
  function onPath(path,t,segment=false){
    const lengths=path.slice(1).map((b,i)=>Math.hypot((b[0]-path[i][0])*Math.cos(b[1]*Math.PI/180),b[1]-path[i][1]));
    let d=lengths.reduce((a,b)=>a+b,0)*t;
    for(let i=0;i<lengths.length;i++){
      if(d<=lengths[i]){
        const part=d/(lengths[i]||1);
        return segment?{leg:i,t:part}:model.carAt(path,i,part).xy;
      }
      d-=lengths[i];
    }
    return segment?{leg:path.length-2,t:1}:path.at(-1);
  }
  function draw(data,fallback){
    const original=fallback;
    fallback=()=>{
      const m=data.model, saved=[m.route,m.car,m.detour];
      const lines=frame?.lines;
      const car=m.car;
      m.route=m.options?frame.payload.geometry?.[selected]:lines?.flat();
      m.detour=m.car=null;
      if(car&&lines?.[car.leg]&&m.route){
        m.car=onPath(lines[car.leg],car.t,true);
        for(let i=0;i<car.leg;i++)m.car.leg+=lines[i].length;
      }
      try{original();}finally{[m.route,m.car,m.detour]=saved;}
    };
    current={data,fallback};

    if(!data.canvas.isConnected)return;
    if(frame?.canvas!==data.canvas)setup(data);
    if(!frame.ready && data.canvas.style.visibility==="visible")fallback();
    const {route,car}=data.model;
    if(!car || !route?.[car.leg+1]){if(view==="course"){pause();badge.disabled=true;badge.className="done";badge.textContent="도착 · 정차 중";data.canvas.parentElement.append(badge);}return;}
    if(!frame.lines?.[car.leg]){
      lastPos=null;
      if(frame.failed)pause();
      badge.className="";
      badge.disabled=!frame.failed||data.model.missing;
      badge.textContent=data.model.missing?"좌표 확인 불가 · 코스를 다시 선택하세요":
        frame.failed?"정차 중 · 도로 다시 조회":"도로 조회 중…";
      data.canvas.parentElement.append(badge);
      return;
    }
    const pos=onPath(frame.lines[car.leg],car.t);
    if(view==="course"){
      if(badge.parentElement!==data.canvas.parentElement)data.canvas.parentElement.append(badge);
      badge.className=ratio>=1?"done":playing?"moving":"";
      badge.textContent=(ratio>=1?"도착 · 정차 중":playing?"이동 중":"주행 일시정지")+"  ·  "+Math.round(ratio*100)+"%"+(ratio>=1?"":playing?"  Ⅱ":"  ▶");
      badge.disabled=ratio>=1;
    }
    lastPos=pos; if(frame.ready&&window.MateFlow.koreaPoint(pos))frame.host.contentWindow.postMessage({pos},qa);
    if(performance.now()-lastCheck>450 || !playing){
      lastCheck=performance.now();
      inspect(pos,car);
    }
  }
  function inspect(pos,car){
    if(!itinerary)return;
    const stops=itinerary.stops, notes=[];
    const drive=roadKey===JSON.stringify(current.data.model.route)?road?.[car.leg]:null;
    if(drive){
      notes.push("연속 운전 추정 "+Math.floor(driven)+"분"+(driven>=(Number(el("RestMin").value)||120)?" · 휴식 권장":""));
    }
    nearby=Object.keys(visits).find(id=>{
      const p=visits[id];
      return p.saved&&p.set===visits[stops[0]?.place_id]?.set&&!stops.some(s=>s.place_id===id)&&Math.hypot((p.point.lng-pos[0])*91,(p.point.lat-pos[1])*111)<=3;
    });
    if(nearby)notes.push("약 3km 내 찜 · "+visits[nearby].name+" (영업·우회 확인 필요)");
    stops.slice(car.leg).forEach(s=>{
      const p=visits[s.place_id];
      if(!p)return;
      const fits=p.hours?.some(h=>Date.parse(h.open)<=Date.parse(s.arrive)&&Date.parse(h.close)>=Date.parse(s.depart));
      notes.push(s.arrive.slice(11,16)+" "+p.name+" · "+(!p.hours?.length?"영업 미확인":fits?"표 기준 가능":"영업시간 주의")+
        (rain&&p.indoor===false?" · 야외 우천 주의":""));
    });
    el("Check").textContent=notes.join("\n");
  }
  el("Weather").onclick=async()=>{
    const m=current?.data.model, target=m?.route?.[(m.car?.leg||0)+1];
    if(!target)return msg("다음 목적지를 확인하세요.");
    el("Weather").disabled=true;
    el("Sky").textContent="기상청 조회 중…";
    try{
      const result=await fetch("/forecast",{method:"POST",body:JSON.stringify([target])}).then(r=>r.json());
      el("Sky").textContent=result?.prob==null?"강수확률 확인 불가":result.at+" 강수확률 "+result.prob+"% · 시연 날짜와 별도";
    }catch{el("Sky").textContent="예보 확인 불가";}
    finally{el("Weather").disabled=false;}
  };
  function pause(){playing=false;el("Play").textContent="재생";}
  let lastPos, startMin, endMin, legIndex=0, sent=0, busy=false, fired=false, tripKey;
  const SEQ=["delay","nearby","wait","hours","rain","rest"], seqDone=new Set();
  let seqLeg="", seqCount=0, demoTrip=null, wantPlay=false;   // wantPlay: 주행을 이어 가고 싶은 상태(사용자가 직접 정지하거나 도착하기 전까지)
  function minutes(iso){
    if(!iso)return null;
    const [h,m]=iso.slice(11,16).split(":").map(Number);
    return h*60+m;
  }
  function hhmm(min){
    return [Math.floor(min/60)%24,min%60].map(x=>String(x).padStart(2,"0")).join(":");
  }
  // 비동기 화면 갱신에서 이전 시계 응답이 늦게 와도 같은 분을 다시 보내지 않는다.
  let anchor=0, syncedMinute=-1;
  function nowMin(){return Math.floor(startMin+(endMin-startMin)*(ratio-anchor)/(1-anchor));}
  function retarget(extra){
    if(ratio>=1)return;
    const now=nowMin();
    endMin+=extra;anchor=ratio;startMin=now;
  }
  function paintClock(){
    if(view!=="course"||!Number.isFinite(startMin)||!Number.isFinite(endMin))return false;
    document.getElementById("clock").textContent=hhmm(nowMin());return true;
  }
  const events={wait:"방문지 대기 +25분",delay:"전방 정체 · 20분 지연",rain:"비 예보 · 야외 일정 재검토",hours:"예정 방문지 조기 마감",nearby:"근처 찜 장소 검토",rest:"휴식 장소 추천 요청"};
  // 주행 중 남은 구간을 카카오로 다시 조회해, 처음 계산보다 3분 이상 늦어지면 지연으로 반영한다.
  // 조회 실패는 0분이 아니라 "확인 불가"로 두고 일정은 바꾸지 않는다.
  let liveAt=0, liveSkip=0;
  async function liveTraffic(){
    const path=road?.[legIndex]?.path;
    if(!el("Live").checked||!path||!lastPos||ratio>=.95||Date.now()-liveAt<15000)return false;
    liveAt=Date.now();
    try{
      const body=JSON.stringify([lastPos,path[path.length-1]]);
      const response=await fetch("/road",{method:"POST",body,signal:AbortSignal.timeout(8000)});
      const leg=(await response.json())?.[0];
      if(!response.ok||!(leg?.seconds>0))throw Error();
      const planned=Math.max(0,endMin-nowMin())*60;
      const extra=Math.round((leg.seconds-planned)/60);
      el("Traffic").textContent="실시간 교통 · 남은 "+Math.round(leg.seconds/60)+"분 (계획 "+Math.round(planned/60)+"분)";
      if(extra<3)return false;
      msg("시연 · 실시간 교통 "+extra+"분 지연 감지");
      await inject("delay",{minutes:extra});
      retarget(extra);
      return {kind:"delay",minutes:extra};
    }catch{el("Traffic").textContent="실시간 교통 · 확인 불가";return false;}
  }
  // 구간마다 한 번, 다음 목적지의 기상청 예보를 확인한다. 기준 이상이고 야외 장소일 때만 비 이벤트를 보낸다.
  // 예보 조회 실패·강수확률 없음은 "확인 불가"로 두고 일정은 바꾸지 않는다(0%로 보지 않는다).
  let wxKey="";
  async function liveWeather(){
    const m=current?.data.model, target=m?.route?.[legIndex+1], stop=itinerary?.stops[legIndex];
    const k=key+"|"+legIndex;
    if(!el("Wx").checked||rain||!target||!stop||wxKey===k||ratio<.2)return false;
    wxKey=k;
    try{
      const result=await fetch("/forecast",{method:"POST",body:JSON.stringify([target]),signal:AbortSignal.timeout(8000)}).then(r=>r.json());
      if(result?.prob==null)throw Error();
      const limit=Number(el("WxMin").value);
      const outdoor=visits[stop.place_id]?.indoor===false;
      el("Wx2").textContent="실시간 기상 · "+visits[stop.place_id]?.name+" "+result.at+" 강수확률 "+result.prob+"%"+(outdoor?" (야외)":" (실내)");
      if(result.prob<limit||!outdoor)return false;
      const at=hhmm(nowMin());
      msg("시연 · 실시간 기상 강수확률 "+result.prob+"%");
      await inject("rain",{start:at,end:"23:59",prob:result.prob});
      rain=true;return {kind:"rain",prob:result.prob};
    }catch{el("Wx2").textContent="실시간 기상 · 확인 불가";return false;}
  }
  // 말 걸기 규칙: 한 점검에서 나온 결과는 한 번에 묶어 말하고, 한 구간에 한 번만 말한다(변경안이 필요한 경우만 예외).
  // 엔진이 변경안을 만들면 화면이 변경안으로 넘어간다 → "승인 필요". 그대로 두면 "알림"만 한다.
  function spoken(min){
    const h=Math.floor(min/60)%24, m=min%60;
    return (h<12?"오전 ":"오후 ")+(h%12||12)+"시"+(m?" "+m+"분":"");
  }
  const autoSpoken=new Set();
  let spokenLeg="", driven=0, restOffered=false;
  const offeredNear=new Set();
  // 근처 찜·휴식 제안. 연속 운전이 기준을 넘었거나 3km 안에 일정에 없는 찜이 있을 때만, 둘이 겹치면 찜 제안으로 합쳐 한 번만 보낸다.
  // 우회 시간·귀가 시각·영업 여부는 엔진의 nearby/rest 계산이 만든다. 엔진이 변경안을 못 만들면 제안하지 않는다.
  async function liveSuggest(){
    if(!el("Sug").checked||view!=="course")return null;
    const limit=Number(el("RestMin").value)||120;
    const near=nearby&&!offeredNear.has(nearby)?nearby:null;
    const tired=!restOffered&&driven>=limit;
    if(!near&&!tired)return null;
    // 엔진이 변경안을 열었을 때(화면이 변경안으로 넘어갔을 때)만 제안으로 친다. 못 만들면 아무 말도 하지 않는다.
    const opened=async()=>{
      for(let i=0;i<8&&view==="course";i++)await new Promise(r=>setTimeout(r,300));
      return view!=="course";
    };
    try{
      if(near){
        offeredNear.add(near);if(tired)restOffered=true;
        await inject("nearby",{place_id:near});
        return await opened()?{kind:"nearby",name:visits[near]?.name,tired,driven:Math.round(driven)}:null;
      }
      restOffered=true;
      await inject("rest",{});
      return await opened()?{kind:"rest",driven:Math.round(driven)}:null;
    }catch{return null;}
  }
  // 엔진 ETA는 지연을 넣은 직후가 아니라 다음 시계 동기화 때 바뀐다. 바뀐 것을 확인한 뒤에만 시각을 말한다(낡은 숫자를 말하지 않는다).
  async function report(found,etaBefore){
    for(let i=0;i<14&&itinerary?.return_eta===etaBefore&&view==="course";i++)await new Promise(r=>setTimeout(r,300));
    {
      const delay=found.find(f=>f.kind==="delay"), wet=found.find(f=>f.kind==="rain");
      const approval=view!=="course";
      const fresh=itinerary?.return_eta&&itinerary.return_eta!==etaBefore;
      const eta=fresh?minutes(itinerary.return_eta):null;
      const waited=delay?.wait;   // 방문지 대기가 늘어난 경우(대기 시간은 엔진에서 지연과 같은 분으로 계산한다)
      const lead=waited?waited+" 대기가 "+delay.minutes+"분 늘었어요.":delay&&wet?"비 예보도 있고 "+delay.minutes+"분 늦어졌어요.":delay?delay.minutes+"분 늦어졌어요.":"비 예보가 있어요.";
      const tail=approval?(waited?" 방문을 취소하거나 다른 곳으로 바꾸는 게 좋겠어요. 변경안을 확인해 주세요.":" 일정을 바꾸면 좋겠어요. 변경안을 확인해 주세요."):
        delay?(eta!=null?" 그래도 "+spoken(eta)+"에 돌아올 수 있어요.":" 귀가 시각을 다시 계산했어요."):" 그래도 일정은 그대로 괜찮아요.";
      const where=key+"|"+legIndex;
      if(!approval&&spokenLeg===where){msg("시연 · "+lead+tail+" (이번 구간 안내는 이미 했어요)");return;}
      spokenLeg=where;
      react(wet?"rain":"delay",delay?.minutes,lead+tail);
    }
  }
  // 기본 시연: 켜 둔 상황을 정해진 순서로 구간마다 최대 두 번 일으킨다. 지금 일으킬 수 없는 상황(근처 찜이 없음, 남은 야외 일정이
  // 없음 등)은 건너뛰고 다음 구간에 다시 본다. 변경안이 열려 있는 동안은 점검이 멈추므로 승인·거절한 뒤 다음 상황으로 이어진다.
  function nextSeq(){
    if(!itinerary||legIndex>=itinerary.stops.length)return null;
    // 구간이 3개뿐이어도 상황이 다 나오도록 한 구간에 최대 2개: 35%에서 하나, 70%에서 하나
    const here=key+"|"+legIndex; if(seqLeg!==here){seqLeg=here;seqCount=0;}
    if(seqCount>=2||(seqCount===1&&ratio<.7))return null;
    const stop=itinerary.stops[legIndex];
    const ok={delay:()=>true,nearby:()=>!!nearby,wait:()=>!!stop?.place_id,hours:()=>!!stop?.place_id,
      rain:()=>itinerary.stops.some(x=>!x.visited&&visits[x.place_id]?.indoor===false),rest:()=>true};
    return SEQ.find(kind=>!seqDone.has(kind)&&el("Seq"+kind).checked&&ok[kind]())||null;
  }
  // 비가 변경안을 열려면 "비 피하기" 조건이 있어야 한다(엔진은 조건을 어길 때만 바꾼다). 시연에서 없으면 한 번 붙인다.
  async function ensureRainCondition(){
    if(!el("AutoRain").checked||!demoTrip)return;
    try{
      const path="/v1/trips/"+demoTrip.id+"/conditions", ledger=await demoTrip.http("GET",path);
      if(ledger.conditions.some(c=>c.key==="weather"))return;
      await demoTrip.http("PATCH",path,{request_id:crypto.randomUUID(),base_version:ledger.version,
        set:[{key:"weather",value:{avoid:"rain"},scope:"trip",source:"touch"}]});
    }catch{msg("비 피하기 조건을 붙이지 못했어요 · 비 변경안이 안 열릴 수 있어요.");}
  }
  async function checkpoint(force=false){
    if(view!=="course"||busy||!lastPos||!ratio||!itinerary)return;
    const scene=el("Scene").value;
    const kind=scene==="all"?nextSeq():(!fired&&scene?scene:null);
    const event=!!kind&&ratio>=.35&&(kind!=="nearby"||!!nearby);
    if(!event&&!force&&ratio-sent<.245&&ratio<1)return;
    if(sent===ratio&&!event)return;
    const at=hhmm(nowMin()), fraction=ratio, before=key;
    const stop=itinerary.stops[legIndex];
    const [lng,lat]=lastPos;
    busy=true;
    try{
      if(nowMin()>Math.max(syncedMinute,minutes(clock?.now)??startMin)){
        const roads=frame?.lines&&road&&!frame.estimated?road.map(l=>[l.seconds,l.meters]):undefined;
        await inject("clock",{at,leg:legIndex,fraction,lat,lng,roads});
        if(before!==key)return;
        syncedMinute=minutes("2000-01-01T"+at);
        clock={...clock,now:"2000-01-01T"+at+":00+09:00"};
      }
      sent=fraction;
      if(!event&&scene===""){
        const etaBefore=itinerary?.return_eta;
        const found=[await liveTraffic(),await liveWeather()].filter(Boolean);
        if(found.length){sent=Math.max(0,ratio-.24);report(found,etaBefore);return;}
        if(spokenLeg!==key+"|"+legIndex){
          const sug=await liveSuggest();
          if(sug){
            spokenLeg=key+"|"+legIndex;
            msg("시연 · "+(sug.kind==="nearby"?(sug.tired?"연속 "+sug.driven+"분 운전, ":"")+"근처 찜 "+sug.name+" 제안":"연속 운전 "+sug.driven+"분 · 휴식 제안"));
            sent=Math.max(0,ratio-.24);return;
          }
        }
      }
      if(event && before===key && view==="course"){
        if(scene==="all"){seqDone.add(kind);seqCount++;}else fired=true;
        if(kind==="rain")await ensureRainCondition();
        const etaBefore=itinerary?.return_eta;
        const params={delay:{minutes:20},rain:{start:at,end:"23:59",prob:90},wait:{minutes:25,place_id:stop?.place_id},
          hours:{place_id:stop?.place_id,close:at},nearby:nearby?{place_id:nearby}:{},rest:{}}[kind];
        msg("시연 · "+events[kind]);
        if(kind==="wait"){
          await inject("delay",params);sent=Math.max(0,ratio-.24);
          report([{kind:"delay",minutes:params.minutes,wait:visits[stop?.place_id]?.name||"방문지"}],etaBefore);
        }else{
          const once=key+"|"+legIndex+"|"+kind; // 기본 시연 순서는 같은 구간에서 같은 상황을 한 번만 말한다(YJ3-4). 수동 버튼은 그대로
          if(!autoSpoken.has(once)){autoSpoken.add(once);react(kind);}
          await inject(kind,params);
          if(kind==="delay"){retarget(params.minutes);sent=Math.max(0,ratio-.24);}
          if(kind==="rain")rain=true;
        }
      }
    }catch{wantPlay=false;pause();announce("진행 동기화 실패 · 시각과 변경안을 확인하세요.");}
    finally{busy=false;last=performance.now();if(key===before&&ratio<1&&playing)sync();}
  }
  // 시연 구간 길이 = 실제 운전 분 × 배율(초). 도로 조회값이 있으면 그것을, 없으면 일정표 시간을 쓴다.
  // 짧은 구간도 상황 판단이 보이도록 8초, 긴 구간도 지루하지 않도록 90초로 제한한다.
  function legSeconds(index){
    const roadSec=road?.[index]?.seconds>0&&roadKey===JSON.stringify(current?.data.model.route)?road[index].seconds:0;
    return window.MateFlow.legSeconds(roadSec,legPlanMin,speed);
  }
  let legPlanMin=0;
  function progress(k,reduced){
    const index=Number(k.split(":").at(-1));
    if(key!==k){
      key=k;legIndex=index;ratio=sent=anchor=0;lastPos=null;
      const trip=k.slice(0,k.lastIndexOf(":"));
      if(trip!==tripKey){syncedMinute=-1;tripKey=trip;fired=false;seqDone.clear();seqLeg="";seqCount=0;rain=false;driven=0;restOffered=false;offeredNear.clear();}
      const prev=itinerary?.stops[index-1];
      if(prev&&(Date.parse(prev.depart)-Date.parse(prev.arrive))/60000>=15){driven=0;restOffered=false;}
      startMin=minutes(itinerary?.stops[index-1]?.depart)??minutes(clock?.now)??minutes("2000-01-01T"+departure);
      endMin=minutes(itinerary?.stops[index]?.arrive||itinerary?.return_eta)??startMin;
      if(endMin<startMin)endMin+=1440;
      legPlanMin=endMin-startMin;
      playing=!reduced;wantPlay=playing;el("Play").textContent=playing?"정지":"재생";last=performance.now();
    }
    const now=performance.now();
    if(!ratio&&roadKey===JSON.stringify(current?.data.model.route)&&road?.[index])endMin=startMin+Math.ceil(road[index].seconds/60);
    if(playing&&!busy&&frame?.lines?.[index]&&frame.canvas.isConnected){
      const before=ratio;
      ratio=window.MateFlow.advanceRatio(ratio,now-last,legSeconds(index));
      driven+=(ratio-before)*(road?.[index]?.seconds>0&&roadKey===JSON.stringify(current?.data.model.route)?road[index].seconds/60:Math.max(1,legPlanMin||10));
    }
    last=now;
    if(ratio>=1){wantPlay=false;pause();}
    paintClock();
    el("Info").textContent="구간 "+Math.round(100*ratio)+"% · 시연 시각 "+hhmm(nowMin())+
      (ratio>=1?" · 도착을 눌러 주세요":"");
    if(!busy&&ratio>sent)queueMicrotask(()=>checkpoint(!playing));
    return ratio;
  }
  function update(v,it,s,c){
    view=v; itinerary=it;sync=s;clock=c;
    if(v==="course"&&key&&it&&sent===0&&!ratio&&c?.now)startMin=Math.max(startMin,minutes(c.now));
    panel.querySelector("section").hidden=v!=="course";
    // 변경안 화면을 보는 동안은 멈추고, 승인·거절하고 코스 화면으로 돌아오면 가던 중이었던 경우에만 이어서 간다
    // (자동 재생은 새 구간이 시작될 때만 켜지므로, 같은 구간에서 변경안을 처리한 뒤에는 이어 가기가 없으면 멈춰 있다).
    if(v!=="course"){pause();reaction="";clearTimeout(reactionTimer);motion();badge.remove();}
    else if(wantPlay&&!playing&&!busy&&ratio<1&&!reduced.matches&&key){playing=true;el("Play").textContent="정지";last=performance.now();}
    if(v!=="course" && !current?.data.canvas.isConnected)current=null;
  }
  el("Speed").onchange=e=>speed=Number(e.target.value);
  el("Play").onclick=()=>{
    if(playing){wantPlay=false;pause();checkpoint(true);}else{if(ratio>=1)return;playing=true;wantPlay=true;last=performance.now();el("Play").textContent="정지";}
    sync();
  };
  el("Skip").onclick=()=>{if(busy||!frame?.lines)return;wantPlay=false;pause();ratio=Math.min(1,ratio+.2);sync();};
  // 수동 상황 버튼은 자동 점검과 겹치면 안 된다: 정지하면 곧바로 점검(checkpoint)이 강제로 돌아 시각 동기화(clock)를 보내는데,
  // 시각을 옮기면 방금 열린 변경안이 stale로 닫힌다. 그래서 점검이 끝나길 기다렸다가 busy를 잡고 주입하고,
  // 변경안 열림 신호(WS)가 화면에 닿아 view가 바뀔 시간만큼 더 잡고 있다가 푼다.
  panel.querySelectorAll("[data-event]").forEach(button=>button.onclick=async()=>{
    pause();
    for(let i=0;i<50&&busy;i++)await new Promise(r=>setTimeout(r,100));
    if(busy)return msg("점검 중이라 적용하지 못했어요. 잠시 뒤 다시 눌러 주세요.");
    busy=true;
    try{await runSituation(button);}
    finally{setTimeout(()=>{busy=false;},1800);}
  });
  async function runSituation(button){
    const kind=button.dataset.event;
    if(kind==="nearby"&&!nearby)return msg("현재 3km 안에 들를 수 있는 찜 장소가 없어요.");
    const at=el("Clock").value;
    const now=clock?.now?.slice(11,16)||departure;
    const stop=itinerary?.stops[current?.data.model.car?.leg||0];
    if(kind==="wait"){
      // 방문지 대기 시간 증가: 그 방문지에서 늘어난 분만큼 이후 일정이 밀린다. 엔진의 지연 계산으로 귀가 시각을 다시 구한다.
      const extra=25, name=visits[stop?.place_id]?.name||"다음 방문지", etaBefore=itinerary?.return_eta;
      button.disabled=true;
      try{
        if(!stop?.place_id)throw new Error("no stop");
        await inject("delay",{minutes:extra,place_id:stop.place_id});spokenLeg="";
        msg("대기 증가 반영 · "+name+" +"+extra+"분");
        await report([{kind:"delay",minutes:extra,wait:name}],etaBefore);
      }catch{msg("상황 적용 불가 · 확정 코스와 대기 중인 제안을 확인하세요.");}
      finally{button.disabled=false;}
      return;
    }
    if(kind==="rain")await ensureRainCondition();
    const params={clock:{at},delay:{minutes:20},rain:{start:now,end:"23:59",prob:90},
      hours:{place_id:stop?.place_id,close:now},rest:{},nearby:nearby?{place_id:nearby}:{}}[kind];
    button.disabled=true;
    try{await inject(kind,params);react(kind);if(kind==="delay")retarget(params.minutes);if(kind==="clock"){syncedMinute=minutes("2000-01-01T"+at);const delta=syncedMinute-nowMin();startMin+=delta;endMin+=delta;paintClock();}if(kind==="rain")rain=true;let opened=true;if(kind==="rain"){opened=false;for(let i=0;i<8&&view==="course"&&!opened;i++)await new Promise(r=>setTimeout(r,300));opened=view!=="course";}msg(button.textContent+(opened?" 반영 · 변경안은 화면에서 확인하세요.":" 반영 · 바뀐 일정은 없어요(남은 야외 방문지가 없거나 비 조건을 붙이지 못했어요)."));}
    catch{msg("상황 적용 불가 · 확정 코스, 시각과 대기 중인 제안을 확인하세요.");}
    finally{button.disabled=false;}
  }
  // 영업 정보를 못 구했을 때 쓰는 연락처: 카카오 장소 검색(서버 프록시)에서 전화번호·장소 페이지를 받아 전화 걸기와 웹 확인을 붙인다.
  // 이름과 좌표만 보낸다. 번호를 못 찾으면 못 찾았다고 보여 주고(번호를 지어내지 않는다) 웹 검색 링크만 남긴다.
  const contacts=new Map();
  function lookup(id){
    const place=visits[id];
    if(!place)return Promise.resolve(null);
    if(!contacts.has(id)){
      contacts.set(id,fetch("/place",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({name:place.name,lat:place.point.lat,lng:place.point.lng})}).then(r=>r.json()).catch(()=>null)
        .then(data=>{if(!data)contacts.delete(id);return data;}));
    }
    return contacts.get(id);
  }
  function contactRow(id,data){
    const place=visits[id], row=document.createElement("div");
    row.dataset.contact="";row.style.cssText="margin-top:6px;line-height:1.5";
    const title=document.createElement("b");title.textContent=place?.name||"방문지";row.append(title);
    const line=document.createElement("div");row.append(line);
    const phone=typeof data?.phone==="string"&&/^[0-9+\-() ]{6,20}$/.test(data.phone)?data.phone:null;
    if(data===null)line.textContent="연락처 조회 불가 · 잠시 뒤 다시 시도하세요.";
    else if(phone){
      const call=document.createElement("a");call.href="tel:"+phone.replace(/[^0-9+]/g,"");call.textContent="전화 걸기 "+phone;
      call.style.cssText="font-weight:700;margin-right:12px";line.append(call);
    }else line.textContent="전화번호를 찾지 못했어요. ";
    const query=encodeURIComponent((place?.name||"")+" 영업시간");
    const web=document.createElement("a");web.href=/^https?:\/\/place\.map\.kakao\.com\/\d+$/.test(data?.url||"")?data.url.replace(/^http:/,"https:"):"https://search.naver.com/search.naver?query="+query;
    web.target="_blank";web.rel="noopener";web.textContent="웹에서 확인";line.append(web);
    return row;
  }
  async function fillContacts(box,ids){
    const results=await Promise.all(ids.map(lookup));
    box.querySelector("[data-wait]")?.remove();
    ids.forEach((id,i)=>box.append(contactRow(id,results[i])));
  }
  el("ContactGo").onclick=()=>{
    const id=itinerary?.stops[current?.data.model.car?.leg||0]?.place_id, box=el("Contact");
    box.textContent="";
    if(!id)return msg("확정 코스가 있을 때 쓸 수 있어요.");
    const wait=document.createElement("small");wait.dataset.wait="";wait.textContent="연락처 조회 중…";box.append(wait);
    fillContacts(box,[id]);
  };
  // 변경안 비교 카드: 지금 코스와 바뀐 코스를 귀가 시각·추가 운전·방문·조건 확인으로 나란히 보여 준다.
  // 숫자는 서버 변경안(diff·detour·checks)의 값 그대로이고 화면에서 새로 계산하지 않는다. 값이 없으면 "—"다.
  function change(p,now,names){
    const d=p?.diff;
    if(!d||!Object.keys(d).length||!p.proposed||!now)return null;
    const clock=iso=>iso?String(iso).slice(11,16):"—";
    const name=id=>names?.[id]||visits[id]?.name||"장소";
    const count=(it,state)=>(it?.checks||[]).filter(c=>c.state===state).length;
    // "지금 코스"는 확정 코스의 현재 귀가 시각(지연이 이미 반영된 값)이다. 변경안의 전후 차이(return_delta_min)는
    // 지연을 반영하기 전 확정 코스 기준이라, 두 기준이 같을 때만 차이를 보여 준다(어긋나면 낡은 숫자를 말하지 않는다).
    const same=clock(now.return_eta)===clock(d.return_eta_before);
    const eta=!same||d.return_delta_min==null?"":(d.return_delta_min>0?" (+"+d.return_delta_min+"분)":d.return_delta_min<0?" ("+d.return_delta_min+"분)":" (변화 없음)");
    // 남은 운전 시간의 전후는 서버가 diff에 담아 준다(없으면 "—"). 경유지를 더한 안이면 늘어나는 운전 분도 덧붙인다.
    const before=Number.isInteger(d.drive_before_min)?d.drive_before_min:null, after=Number.isInteger(d.drive_after_min)?d.drive_after_min:null;
    const gap=before!=null&&after!=null?after-before:null;
    const driveNow=before!=null?before+"분":"—";
    const driveNew=after!=null?after+"분"+(gap===null?"":gap>0?" (+"+gap+"분)":gap<0?" ("+gap+"분)":" (변화 없음)")
      :p.detour?.extra_drive_min!=null?"+"+p.detour.extra_drive_min+"분":"—";
    const rows=[
      ["귀가 예정",clock(now.return_eta),clock(p.proposed.return_eta)+eta],
      ["남은 운전",driveNow,driveNew],
      ["방문",now.stops.length+"곳",p.proposed.stops.length+"곳"],
      ["조건 위반",count(now,"violated")+"건",count(p.proposed,"violated")+"건"],
      ["확인 필요",count(now,"unknown")+"건",count(p.proposed,"unknown")+"건"]];
    // 추가·제외도 "지금 코스"(확정)와 견준다. diff는 직전 변경안 기준이라, 변경안을 한 번 고치면 앞서 바뀐 곳이 빠진다.
    const ids=course=>course.stops.map(x=>x.place_id), lacks=(a,b)=>ids(a).filter(id=>!ids(b).includes(id));
    const added=lacks(p.proposed,now).map(name), removed=lacks(now,p.proposed).map(name);
    const box=document.createElement("div");box.className="gm-route-info ltm-glass";box.dataset.rideChange="";
    box.style.cssText="padding:12px 16px;font-size:15px;line-height:1.5";
    const head=document.createElement("b");head.textContent="변경 전후 비교";head.style.cssText="display:block;font-size:16px;margin-bottom:6px";
    box.append(head);
    const table=document.createElement("table");table.style.cssText="width:100%;border-collapse:collapse";
    const th=document.createElement("tr");
    for(const t of ["","지금 코스","바뀐 코스"]){const c=document.createElement("th");c.textContent=t;c.style.cssText="text-align:left;font-weight:600;opacity:.75;padding:2px 8px 2px 0";th.append(c);}
    table.append(th);
    for(const [label,a,b] of rows){
      const tr=document.createElement("tr");
      [label,a,b].forEach((t,i)=>{const c=document.createElement(i?"td":"th");c.textContent=t;c.style.cssText="text-align:left;padding:2px 8px 2px 0;"+(i===2?"font-weight:700":i?"":"font-weight:600;opacity:.75");tr.append(c);});
      table.append(tr);
    }
    box.append(table);
    // 영업시간 조건이 충족으로 확인되지 않은 방문지(위반·확인 불가)는 전화번호와 웹 확인을 같이 보여 준다.
    const doubtful=p.proposed.stops.filter(stop=>{
      const label=visits[stop.place_id]?.name;
      return label&&(p.proposed.checks||[]).some(c=>c.key==="hours"&&(c.state==="unknown"||c.state==="violated")&&String(c.evidence||"").startsWith(label));
    }).map(stop=>stop.place_id);
    if(doubtful.length){
      const info=document.createElement("div");info.style.cssText="margin-top:8px;border-top:1px solid #fff3;padding-top:6px";
      const head2=document.createElement("b");head2.textContent="영업 정보를 확인해 보세요";info.append(head2);
      const wait=document.createElement("small");wait.dataset.wait="";wait.textContent=" 연락처 조회 중…";info.append(wait);
      box.append(info);fillContacts(info,doubtful);
    }
    if(added.length||removed.length){
      const note=document.createElement("div");note.style.cssText="margin-top:6px;opacity:.9";
      note.textContent=(added.length?"추가 "+added.join("·"):"")+(added.length&&removed.length?" / ":"")+(removed.length?"제외 "+removed.join("·"):"");
      box.append(note);
    }
    return box;
  }
  return {compare,selectedIndex:()=>selected,change,
    courseCards:()=>shown&&shown.root.isConnected&&!shown.next.hidden?shown.names:[],
    coursePlaces:()=>shown&&shown.root.isConnected&&!shown.next.hidden?shown.places():[],pickCourse:i=>!!shown&&shown.root.isConnected&&shown.pick(i),
    courseAction:k=>!!shown&&shown.root.isConnected&&!shown.next.hidden&&!!shown.act[k]&&shown.act[k](),
    reacting:()=>reaction,init,draw,progress,update,paintClock,park,running:()=>playing&&!!frame?.lines?.[legIndex],
    trip:()=>({...(origin==="울산 태화강역"||custom?{}:{start:origin}),departure}),
    // 자유 주소 출발지는 여행을 만든 직후 서버에 좌표를 알린다(코스를 만들기 전에만 받는다). 실패하면 알린다.
    origin:(tripId,http)=>{
      demoTrip={id:tripId,http};
      if(!custom)return;
      return http("PUT","/v1/demo/origin",{trip_id:tripId,lat:custom.lat,lng:custom.lng});
    }};
})();




