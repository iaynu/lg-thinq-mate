/* Team travel demo adapter. Route geometry and planning times are independent. */
window.Ride = (() => {
  const q = new URLSearchParams(location.search);
  const origin = q.get("from") || "울산 태화강역";
  const departure = q.get("at") || "10:30";
  let model, inject, sync, clock, itinerary, view, current, frame;
  let key, ratio = 0, playing = false, last, road, roadKey, speed = 9;
  const panel = document.createElement("details");
  panel.id = "ride";
  panel.innerHTML = `<summary>주행 시연</summary>
    <div><strong>여행 설정</strong><label>출발·귀가<input id="rideFrom" list="ridePlaces"><datalist id="ridePlaces"></datalist></label>
    <label>출발 시각<input type="time" id="rideAt"></label>
    <button id="rideNew">새 여행 시작</button><button id="ridePlan">조건 설정 열기</button>
    <label>자동 시연<select id="rideScene"><option value="delay">교통 정체</option><option value="rain">갑작스러운 비</option><option value="hours">조기 마감</option><option value="nearby">근처 찜</option><option value="rest">휴식 제안</option><option value="">자유 주행</option></select></label>
    <label>메이트 위치 안내<input id="rideRoam" type="checkbox" checked style="width:20px;height:20px"></label><small id="rideMap">지도 연결 중</small>
    <section hidden><b>지도 이동</b>
    <button id="ridePlay">재생</button><button id="rideSkip">구간 +20%</button>
    <select id="rideSpeed"><option value="9">구간 9초</option><option value="5">구간 5초</option><option value="18">구간 18초</option><option value="60">구간 60초</option></select>
    <small id="rideInfo"></small><button id="rideWeather">목적지 기상청 예보</button>
    <small id="rideSky"></small><small id="rideCheck"></small><b>상황 시연</b>
    <label>판단 시각<input type="time" id="rideClock"></label>
    <button data-event="clock">시각 적용</button><button data-event="rain">비 90%</button>
    <button data-event="delay">정체 +20분</button><button data-event="hours">조기 마감</button>
    <button data-event="rest">휴식</button><button data-event="nearby">근처 찜</button></section>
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
  #lg-mate-gyeongju .route-menu{display:flex;flex-direction:column;gap:14px;justify-content:center}
  .route-menu h2{margin:0 0 4px;font-size:28px;letter-spacing:-1px}
  .route-menu button{cursor:pointer;color:inherit;font:inherit;border:0;border-radius:20px;background:#85809825}
  .route-menu button.route-choice{display:grid;grid-template-columns:124px 1fr;gap:18px;align-items:center;padding:9px;text-align:left;border:2px solid transparent;transition:background .22s,transform .22s}
  .route-choice img,.route-choice .tm-ph{width:124px;height:96px;object-fit:cover;border-radius:13px}
  .route-menu .route-choice[aria-pressed=true]{border-color:var(--route);background:color-mix(in srgb,var(--route) 20%,transparent)}
  .route-choice strong{display:flex;align-items:center;gap:9px;font-size:22px}
  .route-choice i{font:700 16px sans-serif;border-radius:50%;background:var(--route);color:white;padding:6px 9px}
  .route-choice span{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:17px;margin-top:7px}
  .route-choice div{min-width:0}
  .route-menu footer{display:flex;gap:10px;margin-top:8px}
  .route-menu footer button{padding:16px;font-weight:700;font-size:17px}
  .route-menu footer button:last-child{flex:1;background:#8150df;color:white}
  .route-menu button:active{transform:scale(.98)}
  #ride[hidden]{display:none!important}
  #ride-state{pointer-events:none}
  @media(prefers-reduced-motion:no-preference){
  #mate{transition:translate .9s cubic-bezier(.22,.85,.23,1.1),scale .4s}
  #ride-compare[open]{animation:rideIn .32s ease-out}
  @keyframes rideIn{from{opacity:0;transform:translateY(14px) scale(.97)}}
  }
  `;
  let focusPoint=null, speak, reaction="", reactionTimer;
  const reduced=matchMedia("(prefers-reduced-motion: reduce)");
  const badge=document.createElement("button");
  badge.id="ride-state";badge.onclick=()=>el("Play").click();
  function motion(){
    const mate=document.getElementById("mate");
    if(!mate)return;
    const point=view==="course"&&reaction&&el("Roam").checked?focusPoint:null;
    if(frame?.ready)frame.host.contentWindow.postMessage({focusPoint:point},qa);
    mate.style.translate="none";
    mate.style.scale=point&&!reduced.matches?"1.055":"1";
  }
  panel.querySelector("#rideRoam").onchange=motion;
  function react(kind){
    const lines={delay:"앞쪽 도로가 막혀 20분 정도 늦어질 것 같아요. 귀가 시간을 다시 계산할게요.",
      rain:"비 예보가 있어요. 야외 일정에 영향이 있는지 살펴볼게요.",
      hours:"다음 방문지가 일찍 문을 닫아요. 방문 시간을 다시 확인할게요.",
      rest:"잠시 쉬어 갈 만한 곳을 찾아볼게요.",nearby:"찜한 장소에 들를 시간이 있는지 확인할게요."};
    if(!lines[kind]||view!=="course")return;
    const target=kind==="nearby"?visits[nearby]:visits[itinerary?.stops[legIndex]?.place_id];
    focusPoint=target&&(kind==="nearby"||kind==="hours"||(kind==="rain"&&target.indoor===false))?[target.point.lng,target.point.lat]:null;
    clearTimeout(reactionTimer);reaction=lines[kind];motion();speak(reaction);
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
  let selected=0,previousList,selectRoute,allRoutes=false;
  function compare(list,picks,choose,photo,mapCard,controls,preview,manual,settings){
    const fit=list.candidates.filter(c=>c.place&&!c.checks.some(k=>k.state==="violated"));
    const favorite=picks.map(id=>fit.find(c=>c.id===id)).filter(Boolean);
    const close=fit.filter(c=>Number.isFinite(c.travel_min)).sort((a,b)=>a.travel_min-b.travel_min||a.rank-b.rank);
    const seen=new Set(),mixed=[];
    for(const c of [...fit].sort((a,b)=>Number(b.origin==="saved_exact")-Number(a.origin==="saved_exact")||a.rank-b.rank)){
      const tag=c.place.category||c.theme;
      if(!seen.has(tag)){mixed.push(c);seen.add(tag);}
    }
    const root=document.createElement("section");root.className="ltm-main gm-main--split";
    const menu=document.createElement("aside");menu.className="ltm-sheet gm-places route-menu";
    menu.innerHTML="<h2>오늘의 코스</h2>";
    const switcher=document.createElement("button");
    switcher.style.cssText="float:right;font:600 16px sans-serif;padding:9px 14px;color:inherit";
    const toggleLabel=()=>{switcher.textContent=allRoutes?"선택만 보기":"전체 보기";switcher.setAttribute("aria-pressed",String(allRoutes));};
    toggleLabel();menu.querySelector("h2").append(switcher);
    switcher.onclick=()=>{allRoutes=!allRoutes;toggleLabel();if(frame?.payload.options){frame.payload.allRoutes=allRoutes;showMap();}};
    const groups=[],used=new Set();
    for(const [name,items] of [["취향 맞춤",favorite],["가볍게",close.slice(0,2)],["다채롭게",mixed.slice(0,3)]]){
      const sig=items.map(c=>c.id).sort().join();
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
      info.innerHTML="<strong><i>"+"ABC"[i]+"</i>"+name+"</strong><span></span>";
      const names=items.map(c=>c.place.name);
      info.lastChild.textContent=names.length>2?names.slice(0,2).join(" · ")+" 외 "+(names.length-2)+"곳":names.join(" · ");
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
    let compared=[];
    if(groups.length)preview(groups.map(g=>g.items.map(c=>c.place_id))).catch(()=>[]).then(results=>{
      if(!root.isConnected)return;
      groups.forEach((g,i)=>{
        const result=results[i];
        if(!result){metrics[i].textContent="운전·귀가 시각 확인 불가";return;}
        const ordered=result.order.map(id=>g.items.find(c=>c.place_id===id));
        if(ordered.every(Boolean)){
          options[i]=[model.START.xy,...ordered.map(c=>model.placeXY(c.place_id,c.place)),model.START.xy];
          cards[i].title=ordered.map(c=>c.place.name).join(" → ");
          cards[i].querySelector("span").textContent=ordered.map(c=>c.place.name).join(" · ");
          cards[i].firstChild.replaceWith(photo(ordered[0].place_id,ordered[0].place.name));
        }
        const labels={hours:"영업시간",return_by:"귀가",weather:"날씨",arrive_by:"도착"};
        const warn=result.warnings.map(k=>labels[k]||"조건").join("·");
        metrics[i].textContent="운전 "+result.drive+"분 · "+result.eta+" 귀가"+(warn?" · "+warn+" 주의":result.unknown?" · 확인 필요":"");
      });

      const routes=options.map((route,i)=>results[i]?route:null);

      async function display(job){
        liveValues.forEach(row=>row.textContent="도로 조회 중…");
        compared=await job;
        if(!root.isConnected)return;
        compared.forEach((legs,i)=>{
          liveValues[i].textContent=legs?"현재 교통 · 운전 "+Math.ceil(legs.reduce((t,l)=>t+l.seconds,0)/60)+"분":"도로 확인 불가";
          metrics[i].textContent="시연 · "+metrics[i].textContent.replace(/^시연 · /,"");
        });
        if(frame?.payload.options===options){
          frame.payload.geometry=compared.map(legs=>legs?.flatMap(l=>l.path)||null);
          if(frame.ready)showMap();
        }
      }
      display(roadsFor(routes));
      if(frame?.ready&&frame.payload.options===options)showMap();
    });
    const footer=document.createElement("footer");
    footer.innerHTML="<button>조건 수정</button><button>직접 담기</button><button>코스 확인</button>";
    footer.children[0].onclick=settings;footer.children[1].onclick=manual;
    const next=footer.lastChild;
    next.onclick=()=>{
      road=compared[selected]||null;
      roadKey=road?JSON.stringify(options[selected]):null;
      choose(groups[selected].items.map(c=>c.id));
    };
    if(!groups.length){menu.querySelector("h2").textContent="추천 가능한 코스가 없어요";next.hidden=true;}
    selectRoute=i=>{
      if(!cards[i])return;
      selected=i;cards.forEach((c,n)=>c.setAttribute("aria-pressed",String(n===i)));
      next.style.background=["#7441de","#007567","#b93c13"][i];next.textContent="ABC"[i]+" 코스 확인 ›";
      if(frame?.canvas===map.querySelector("canvas")&&frame.payload.options){
        frame.payload.selected=i;if(frame.ready)showMap();
      }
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
    const hint=document.createElement("small");hint.textContent="목록에서 출발지를 고르고 새 여행에 적용하세요. 날짜는 시연일 기준입니다.";el("From").parentElement.before(hint);
  }
  if(controlPage){
    document.body.style.cssText="background:#10131e;color:white;font:16px sans-serif";
    panel.open=true;panel.style.cssText="position:relative;inset:auto;margin:5vh auto;width:min(500px,94vw);padding:18px";
    panel.firstChild.textContent="Travel Mate · 시연 설정";
    panel.querySelector("div").style.cssText="width:auto;max-height:none";
    el("New").textContent="설정한 여행 열기";el("Plan").textContent="서비스에서 조건 열기";
    fetch("/origins.json").then(r=>r.json()).then(data=>{
      for(const name of Object.keys(data))el("Places").append(new Option(name,name));
      el("New").onclick=()=>{
        if(!Object.hasOwn(data,el("From").value)||!el("At").value)return msg("목록의 출발지와 시간을 선택하세요.");
        window.open("travel.html?"+new URLSearchParams({from:el("From").value,at:el("At").value,scene:el("Scene").value,speed:el("Speed").value,run:crypto.randomUUID()}),"mateDemo");
      };
    });
    panel.onchange=()=>channel.postMessage({config:true,scene:el("Scene").value,speed:el("Speed").value,roam:el("Roam").checked});
    panel.querySelectorAll("button:not(#rideNew)").forEach(b=>b.onclick=()=>channel.postMessage({action:b.id,event:b.dataset.event,at:el("Clock").value}));
    channel.onmessage=({data})=>{if(data.status)for(const [k,v] of Object.entries(data.status))el(k).textContent=v;};
    return {};
  }
  if(["5","9","18","60"].includes(q.get("speed")))speed=Number(el("Speed").value=q.get("speed"));
  channel.onmessage=({data})=>{
    if(data.config){el("Scene").value=data.scene;speed=Number(el("Speed").value=data.speed);el("Roam").checked=data.roam;motion();return;}
    if(data.action==="ridePlan")return el("Plan").click();
    if(view!=="course")return;
    el("Clock").value=data.at;
    const b=Array.from(panel.querySelectorAll("button")).find(b=>data.event?b.dataset.event===data.event:b.id===data.action);
    if(b&&b!==el("New"))b.click();
  };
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
      const point=places[origin];
      if (!point) return msg("목록의 출발지를 선택하세요.");
      model.START.name=origin; model.START.xy=[point.lng,point.lat];
      el("New").onclick=()=>{
        const from=el("From").value.trim(), at=el("At").value;
        if(!Object.hasOwn(places,from)||!at) return msg("목록의 장소와 출발 시간을 입력하세요.");
        location.search=new URLSearchParams({from,at,scene:el("Scene").value,speed:el("Speed").value,roam:el("Roam").checked?"1":"0",run:crypto.randomUUID()});
      };
    });
    el("Map").textContent="일정은 시연 구간표 기준";
  }
  const qa = "http://localhost:8765";
  addEventListener("message", e=>{
    if(e.origin!==qa||!frame||e.source!==frame.host.contentWindow)return;
    if(Number.isInteger(e.data?.pick)&&frame.payload.options){selectRoute(e.data.pick);return;}
    if(e.data==="map-ready")frame.ready=true;
    if(!current||!frame.canvas.isConnected)return;
    if(e.data==="map-failed"){el("Map").textContent="기본 지도 · 카카오 연결 불가";return;}
    if(e.data!=="map-ready")return;
    frame.ready=true;showMap();
    if(current.data.model.car)sync();
  });
  const garage=document.createElement("div");
  garage.style.cssText="position:fixed;left:-3000px;top:0;width:1400px;height:700px;visibility:hidden";
  document.body.append(garage);
  function park(){
    if(frame?.host.isConnected && garage.moveBefore)garage.moveBefore(frame.host,null);
  }
  function showMap(){
    el("Map").textContent=frame.lines?"카카오 도로 · 다음 동기화부터 교통 반영":"카카오 지도 · 일정은 시연 구간표 기준";
    frame.host.style.visibility="visible";
    frame.canvas.style.visibility="hidden";
    const credit=frame.canvas.parentElement.querySelector(".gm-attribution");
    if(credit){
      credit.style.bottom="35px";
      const p=frame.payload;
      credit.textContent=frame.lines||p.geometry?.[p.selected]?"카카오 도로 · 조회 시점 기준":
        p.geometry||frame.failed?"도로 확인 불가":p.options||current.data.model.route?"도로 조회 중…":"카카오 지도";
    }
    frame.host.contentWindow.postMessage(frame.payload,qa);
  }
  let folded=false;
  function setup(data) {
    const {canvas,model:m}=data;
    const box=canvas.parentElement, split=box.closest(".gm-main--split");
    const canReuse=frame?.host.isConnected && box.moveBefore;
    const host=canReuse?frame.host:document.createElement("iframe");
    canvas.style.visibility="hidden";
    const credit=box.querySelector(".gm-attribution");
    if(credit)credit.textContent="지도 연결 중";
    if(canReuse)box.moveBefore(host,canvas.nextSibling);
    else{
      host.className="gm-map";host.title="카카오 지도";
      host.style.cssText="border:0;visibility:hidden";host.src=qa+"/?team-map";
      canvas.after(host);
    }
    const lines=road && JSON.stringify(m.route)===roadKey ? road.map(l=>l.path) : null;
    frame={canvas,host,ready:canReuse&&frame.ready,lines,payload:{options:m.options,selected,allRoutes,pins:m.pins,paths:lines||[],roads:!!lines}};
    if(m.route&&!lines){
      const target=frame;
      const id=JSON.stringify(m.route);
      const request=m.missing?Promise.resolve([null]):roadsFor([m.route]);
      request.then(([legs])=>{
        if(frame!==target||!canvas.isConnected)return;
        if(legs){
          road=legs;roadKey=id;
          frame.lines=frame.payload.paths=legs.map(l=>l.path);
          frame.payload.roads=true;
        }else frame.failed=true;
        if(frame.ready)showMap();
        if(view==="course")sync();
      });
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
    if(frame.ready)showMap();
    else setTimeout(()=>{
      if(frame.canvas!==canvas||frame.ready||!canvas.isConnected)return;
      host.style.visibility="hidden";canvas.style.visibility="visible";
      if(credit)credit.textContent=model.ATTRIBUTION;
      el("Map").textContent="기본 지도 · QA 8765 연결 확인 필요";current.fallback();
    },4500);
  }
  function onPath(path,t){
    const lengths=path.slice(1).map((b,i)=>Math.hypot((b[0]-path[i][0])*Math.cos(b[1]*Math.PI/180),b[1]-path[i][1]));
    let d=lengths.reduce((a,b)=>a+b,0)*t;
    for(let i=0;i<lengths.length;i++){
      if(d<=lengths[i])return model.carAt(path,i,d/(lengths[i]||1)).xy;
      d-=lengths[i];
    }
    return path.at(-1);
  }
  function draw(data,fallback){
    const original=fallback;
    fallback=()=>{
      const m=data.model, saved=[m.route,m.car,m.detour];
      m.route=m.car=m.detour=null;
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
      badge.textContent=frame.failed?"도로 확인 불가 · 정차 중":"도로 조회 중…";
      data.canvas.parentElement.append(badge);
      return;
    }
    const pos=onPath(frame.lines[car.leg],car.t);
    if(view==="course"){
      if(badge.parentElement!==data.canvas.parentElement)data.canvas.parentElement.append(badge);
      badge.className=ratio>=1?"done":playing?"moving":"";
      badge.textContent=(ratio>=1?"도착 · 정차 중":playing?"이동 중":"일시정지")+"  ·  "+Math.round(ratio*100)+"%"+(ratio>=1?"":playing?"  Ⅱ":"  ▶");
      badge.disabled=ratio>=1;
    }
    lastPos=pos; if(frame.ready)frame.host.contentWindow.postMessage({pos},qa);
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
      const minutes=Math.floor(drive.seconds*car.t/60);
      notes.push("현 구간 운전 추정 "+minutes+"분"+(minutes>=90?" · 휴식 권장":""));
    }
    nearby=Object.keys(visits).find(id=>{
      const p=visits[id];
      return p.saved&&!stops.some(s=>s.place_id===id)&&Math.hypot((p.point.lng-pos[0])*91,(p.point.lat-pos[1])*111)<=3;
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
  function minutes(iso){
    if(!iso)return null;
    const [h,m]=iso.slice(11,16).split(":").map(Number);
    return h*60+m;
  }
  function hhmm(min){
    return [Math.floor(min/60)%24,min%60].map(x=>String(x).padStart(2,"0")).join(":");
  }
  let anchor=0;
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
  const events={delay:"전방 정체 · 20분 지연",rain:"비 예보 · 야외 일정 재검토",hours:"예정 방문지 조기 마감",nearby:"근처 찜 장소 검토",rest:"휴식 장소 추천 요청"};
  async function checkpoint(force=false){
    if(view!=="course"||busy||!lastPos||!ratio||!itinerary)return;
    const scene=el("Scene").value;
    const event=!fired&&scene&&ratio>=.35;
    if(!event&&!force&&ratio-sent<.245&&ratio<1)return;
    if(sent===ratio&&!event)return;
    const at=hhmm(nowMin()), fraction=ratio, before=key;
    const stop=itinerary.stops[legIndex];
    const [lng,lat]=lastPos;
    busy=true;
    try{
      if(nowMin()>(minutes(clock?.now)??startMin)){
        const roads=frame?.lines?road.map(l=>[l.seconds,l.meters]):undefined;
        await inject("clock",{at,leg:legIndex,fraction,lat,lng,roads});
        if(before!==key)return;
        clock={...clock,now:"2000-01-01T"+at+":00+09:00"};
      }
      sent=fraction;
      if(event && before===key && view==="course"){
        fired=true;
        const params={delay:{minutes:20},rain:{start:at,end:"23:59",prob:90},
          hours:{place_id:stop?.place_id,close:at},nearby:nearby?{place_id:nearby}:{},rest:{}}[scene];
        msg("시연 · "+events[scene]);react(scene);
        await inject(scene,params);
        if(scene==="delay"){retarget(params.minutes);sent=Math.max(0,ratio-.24);}
        if(scene==="rain")rain=true;
      }
    }catch{pause();announce("진행 동기화 실패 · 시각과 변경안을 확인하세요.");}
    finally{busy=false;last=performance.now();if(key===before&&ratio<1&&playing)sync();}
  }
  function progress(k,reduced){
    const index=Number(k.split(":").at(-1));
    if(key!==k){
      key=k;legIndex=index;ratio=sent=anchor=0;lastPos=null;
      const trip=k.slice(0,k.lastIndexOf(":"));
      if(trip!==tripKey){tripKey=trip;fired=false;rain=false;}
      startMin=minutes(itinerary?.stops[index-1]?.depart)??minutes(clock?.now)??minutes("2000-01-01T"+departure);
      endMin=minutes(itinerary?.stops[index]?.arrive||itinerary?.return_eta)??startMin;
      if(endMin<startMin)endMin+=1440;
      playing=!reduced;el("Play").textContent=playing?"정지":"재생";last=performance.now();
    }
    const now=performance.now();
    if(!ratio&&roadKey===JSON.stringify(current?.data.model.route)&&road?.[index])endMin=startMin+Math.ceil(road[index].seconds/60);
    if(playing&&!busy&&frame?.lines?.[index]&&frame.canvas.isConnected)ratio=Math.min(1,ratio+(now-last)/(1000*speed));
    last=now;
    if(ratio>=1)pause();
    paintClock();
    el("Info").textContent="구간 "+Math.round(100*ratio)+"% · 시연 시각 "+hhmm(nowMin())+
      (ratio>=1?" · 도착을 눌러 주세요":"");
    if(!busy&&ratio>sent)queueMicrotask(()=>checkpoint(!playing));
    return ratio;
  }
  function update(v,it,s,c){
    view=v; itinerary=it;sync=s;clock=c;
    if(v==="course"&&key&&it&&sent===0&&!ratio&&c?.now)startMin=minutes(c.now);
    panel.querySelector("section").hidden=v!=="course";
    if(v!=="course"){pause();reaction="";clearTimeout(reactionTimer);motion();badge.remove();}
    if(v!=="course" && !current?.data.canvas.isConnected)current=null;
  }
  el("Speed").onchange=e=>speed=Number(e.target.value);
  el("Play").onclick=()=>{
    if(playing){pause();checkpoint(true);}else{if(ratio>=1)return;playing=true;last=performance.now();el("Play").textContent="정지";}
    sync();
  };
  el("Skip").onclick=()=>{if(busy||!frame?.lines)return;pause();ratio=Math.min(1,ratio+.2);sync();};
  panel.querySelectorAll("[data-event]").forEach(button=>button.onclick=async()=>{
    pause();
    const kind=button.dataset.event;
    const at=el("Clock").value;
    const now=clock?.now?.slice(11,16)||departure;
    const stop=itinerary?.stops[current?.data.model.car?.leg||0];
    const params={clock:{at},delay:{minutes:20},rain:{start:now,end:"23:59",prob:90},
      hours:{place_id:stop?.place_id,close:now},rest:{},nearby:nearby?{place_id:nearby}:{}}[kind];
    button.disabled=true;
    try{await inject(kind,params);react(kind);if(kind==="delay")retarget(params.minutes);if(kind==="clock"){const delta=minutes("2000-01-01T"+at)-nowMin();startMin+=delta;endMin+=delta;paintClock();}if(kind==="rain")rain=true;msg(button.textContent+" 반영 · 변경안은 화면에서 확인하세요.");}
    catch{msg("상황 적용 불가 · 확정 코스, 시각과 대기 중인 제안을 확인하세요.");}
    finally{button.disabled=false;}
  });
  return {compare,reacting:()=>reaction,init,draw,progress,update,paintClock,park,running:()=>playing,
    trip:()=>({...(origin==="울산 태화강역"?{}:{start:origin}),departure})};
})();




