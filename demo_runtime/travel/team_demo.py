"""Local integration overlay for the team's 85ac957 demo. Run python -m travel.team_demo."""
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


from .providers.kakao import KakaoLocal, KakaoRoutes
from .providers.kma import KmaForecast, KST
from .engine.schemas import GeoPoint

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / "outputs"
SOURCE = Path(os.environ.get("MATE_TEAM_DIR", ROOT / "team-audit-85ac")).resolve()
OUT = ROOT / "mate-local-5512"


def edit(file, before, after):
    path = OUT / file
    data = path.read_text(encoding="utf8")
    if data.count(before) != 1:
        raise RuntimeError(f"팀 버전 확인 필요: {file} {before[:25]}")
    path.write_text(data.replace(before, after), encoding="utf8")


def prepare():
    for src, dest in (("fixtures","fixtures"), ("server", "server"), ("web/demo", "web")):
        shutil.copytree(SOURCE / src, OUT / dest, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".env*", ".venv", "__pycache__", "*.db", "*.sqlite*"))
    data = json.loads((OUT / "server/travel/fixtures/demo16.json").read_text(encoding="utf8"))
    origins = {"울산 태화강역": data["points"]["home"], "경주": data["points"]["gyeongju"]}
    origins.update({p["name"]: p["location"] for p in data["places"]})
    (OUT / "web/origins.json").write_text(json.dumps(origins), encoding="utf8")
    (OUT / "web/visits.json").write_text(json.dumps({
        p["place_id"]: dict(name=p["name"], point=p["location"],
                            saved=p["place_id"] in data["saved"],
                            hours=(p.get("hours") or {}).get("value"),
                            indoor=(p.get("indoor") or {}).get("value"))
        for p in data["places"]}), encoding="utf8")
    edit("server/schemas.py", "class TripCreate(Contract):", """class TripCreate(Contract):
    departure: Optional[str] = Field(None, pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")""")
    edit("server/travel/context.py", 'return load_fixture(fixture_name())["destinations"].get(name.strip())',
         '''data = load_fixture(fixture_name())
    return data["destinations"].get(name.strip()) or next(
        (p["place_id"] for p in data["places"] if p["name"] == name.strip()), None)''')
    edit("server/travel/context.py", "home = home or fixture.points[fixture.home]",
         """home = home or next((p.location for p in fixture.places if p.place_id == start), fixture.points[fixture.home])""")
    edit("server/app/core.py", "drive.set_start(trip.id, start)", """drive.set_start(trip.id, start)
            if body.departure:
                from travel.context import contexts, sim_from_env
                sim = sim_from_env()
                h, m = map(int, body.departure.split(":"))
                sim.jump(sim.now().sim.replace(hour=h, minute=m, second=0, microsecond=0))
                contexts.start(trip.id, sim)""")
    edit("server/schemas.py", "class DemoInject(Contract):", """class DemoInject(Contract):
    trip_id: ID""")
    edit("server/app/core.py", "records = [w.trip(i) for i in self._trip_ids]",
         "records = [w.trip(body.trip_id)] if body.trip_id in self._trip_ids else []")
    edit("server/planner/demo_clock.py", "class ClockParams(BaseModel):", """class ClockParams(BaseModel):
    leg: Optional[int] = Field(None, ge=0)
    roads: Optional[list[tuple[int,int]]] = Field(None, max_length=8)
    fraction: float = Field(0, ge=0, le=1)
    lat: float = Field(36, ge=33, le=39)
    lng: float = Field(129, ge=125, le=131)""")
    edit("server/planner/demo_clock.py", 'return {"sim": frozen_clock(at)}', '''if params.leg is None:
            return {"sim": frozen_clock(at)}
        stops = itinerary.stops
        i = params.leg
        if i > len(stops):
            raise ApiError(ErrorCode.VALIDATION_ERROR, "주행 구간 오류")
        src = current.home if not i else current.places[stops[i-1].place_id].location
        dst = current.home if i == len(stops) else current.places[stops[i].place_id].location
        fx = current.providers
        fx.clear_enroute()
        pos = dst if params.fraction == 1 else src
        if params.roads and len(params.roads)==len(stops)+1:
            points = [current.home, *(current.places[s.place_id].location for s in stops), current.home]
            for j, (seconds, meters) in enumerate(params.roads):
                if j >= i and 0 < seconds < 86400 and 0 < meters < 2000000:
                    pair = f"{fx._key(points[j])}>{fx._key(points[j+1])}"
                    fx._legs._recorded[pair] = {"s":seconds, "m":meters}
        if 0 < params.fraction < 1:
            pos = type(src)(lat=params.lat, lng=params.lng)
            fx.set_enroute(pos, fx._key(src), fx._key(dst), params.fraction)
        delay = current.head_delay_s
        if delay:
            if params.fraction >= 1:
                delay = 0
            else:
                previous = getattr(fx, "_previous_fraction", 0)
                delay = round(delay * (1-params.fraction) / max(.001,1-previous))
        fx._previous_fraction = params.fraction if params.fraction < 1 else 0
        return {"sim": frozen_clock(at), "position": pos, "head_delay_s":delay}''')
    anchor = '@app.get("/v1/trips/{trip_id}/conditions"'
    preview = (HERE / "preview_endpoint.txt").read_text(encoding="utf8")
    edit("server/app/main.py", anchor, preview + anchor)
    js = "web/travel.js"
    (OUT / "web/controls.html").write_text('<!doctype html><html lang="ko"><meta charset="utf-8"><title>Travel Mate 시연 설정</title><body><script src="ride.js"></script></body></html>',encoding="utf8")
    edit(js, 'function () { makeCourse(picks); }',
         'function () { ui.tab="pick"; ui.manualList=false; render(); }')
    edit(js, 'function viewPlaces() {', '''function viewPlaces() {
      if(state.list && L.listIsCurrent(state) && ui.tab==="pick" && !ui.manualList && !L.frontProposal(state)){
        return Ride.compare(state.list,F.coursePick(state.list),makeCourse,photo,mapCard,mapControls,groups=>http("POST",tripPath("/preview"),groups),
          ()=>{ui.manualList=true;ui.tab="all";render();},()=>go("plan"));
      }''')
    edit(js, 'function savePlan(tab) {', 'function savePlan(tab) { ui.manualList=false;')
    edit(js, 'var mdl = M.model(opts);','var mdl = M.model(opts); mdl.options=opts.options;')
    edit(js, 'btn("맞춤 코스",', 'btn("코스 비교",')
    edit(js, 'onReply: function (reply, source) {', '''onReply: function (reply, source) {
        if(reply.rideEvent){ say("mate",reply.text);return; }''')
    edit(js, '    setFace(floatMate, F.floatFace(now));',
         '''    setFace(floatMate, F.floatFace(Ride.reacting()?"speaking":now));''')
    edit(js, 'bubble.hidden = !shown;', '''if(Ride.reacting()){shown=true;last=Ride.reacting();}
    bubble.hidden = !shown;''')
    edit(js, "var START_NAME = M.START.name;", "var START_NAME = params.get('from') || M.START.name;")
    edit(js, "if (event.type === \"itinerary.updated\" && state.trip && event.data.trip_id === state.trip.id) readClock();",
         'if (event.type === "itinerary.updated" && state.trip && event.data.trip_id === state.trip.id) { if(!Ride.reacting()) talk.stopSpeech(); readClock(); }')
    edit(js, 'var fallback = "http://127.0.0.1:8000";','var fallback = "http://127.0.0.1:8013";')
    edit(js, 'if (!patchSetup(content, next,', 'Ride.park(); if (!patchSetup(content, next,')
    edit(js, 'var shown = F.clockShown(ui.clock, Date.now());',
         'if (Ride.paintClock()) return; var shown = F.clockShown(ui.clock, Date.now());')
    edit(js, 'F.tripBody(sessionId, start, SPEC)', 'Object.assign({session_id:sessionId}, Ride.trip())')
    edit(js, 'var mapToDraw = null;', '''Ride.init(M, openPlan, (kind, params) =>
      mutate("POST", "/v1/demo/inject", {trip_id:state.trip.id,kind, params, simulated:true}).then(refreshRideClock),
      text=>{ if(text && !ui.question && !ui.listening && ui.view==="course"){
        talk.stopSpeech();talk.announce({text,rideEvent:true},"ride-"+uuid());
      } renderChrome(); });
  function refreshRideClock(result) { refreshClockForRide(); return result; }
  function refreshClockForRide() { http("GET", "/v1/demo/clock?session_id="+encodeURIComponent(sessionId)).then(c=>{
    ui.clock = Object.assign({}, c, {readAt:Date.now()}); tickClock(); }); }
  var mapToDraw = null;''')
    edit(js, "openTrip(trip.id, {", "refreshClockForRide(); openTrip(trip.id, {")
    edit(js, 'F.driveRatio(Date.now() - ui.driveAt, F.DRIVE_LEG_MS, reducedMotion)',
         'Ride.progress(key, reducedMotion)')
    edit(js, 'return ratio < 1 && !reducedMotion;', 'return ratio < 1 && Ride.running();')
    edit(js, 'M.draw(mapToDraw.canvas, mapData, mapToDraw.model, root);',
         'Ride.draw(mapToDraw, () => M.draw(mapToDraw.canvas, mapData, mapToDraw.model, root));')
    edit(js, '    syncDrive();', '''    Ride.update(ui.view, state.itinerary, syncDrive, ui.clock);
    syncDrive();''')
    edit(js, 'var STORE_KEY = "mate-travel:" + API;',
         'var STORE_KEY = "mate-travel:" + API + location.search;')
    edit("web/travel.html", '<script src="travel.js"></script>',
         '<script src="ride.js"></script><script src="travel.js"></script>')


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(OUT / "web"), **kwargs)

    def log_message(self, *args):
        pass

    def reply(self, data, mime="application/json"):
        raw = data.encode("utf8")
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/ride.js":
            return self.reply((HERE / "team_ride.js").read_text(encoding="utf8"), "text/javascript")
        super().do_GET()

    def do_POST(self):
        port = self.server.server_port
        origins = {f"http://localhost:{port}", f"http://127.0.0.1:{port}"}
        if self.headers.get("Origin") not in origins or self.path not in ("/road", "/forecast", "/geocode", "/place"):
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size < 1024:
                raise ValueError()
            raw = json.loads(self.rfile.read(size))
            if self.path == "/geocode":
                # 출발지 자유 검색: 카카오 장소 검색(공급자 경유). 이름·주소·좌표만 돌려준다.
                query = raw.get("q") if isinstance(raw, dict) else None
                if not isinstance(query, str) or not 2 <= len(query.strip()) <= 40:
                    raise ValueError()
                local = KakaoLocal.from_env()
                if not local:
                    raise ValueError()
                found = []
                for place, doc in local.keyword(query.strip(), size=5):
                    loc = place.location
                    if 33 < loc.lat < 39 and 125 < loc.lng < 131:
                        found.append(dict(name=place.name, address=doc.get("address") or "",
                                          lat=loc.lat, lng=loc.lng))
                return self.reply(json.dumps(found))
            if self.path == "/place":
                # 영업 정보를 못 구한 방문지의 연락처(전화번호·장소 페이지). 이름과 좌표만 보내고, 이름이 일치하는 유일한 결과만 돌려준다.
                name = raw.get("name") if isinstance(raw, dict) else None
                lat, lng = (raw.get("lat"), raw.get("lng")) if isinstance(raw, dict) else (None, None)
                if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40 \
                        or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (lat, lng)) \
                        or not (33 < lat < 39 and 125 < lng < 131):
                    raise ValueError()
                local = KakaoLocal.from_env()
                if not local:
                    raise ValueError()
                key = name.strip().replace(" ", "")
                matches = []
                for place, doc in local.keyword(name.strip(), center=GeoPoint(lat=lat, lng=lng), radius_m=3000, size=5):
                    found = place.name.replace(" ", "")
                    if key == found:
                        matches.append((place, doc))
                if len(matches) == 1:
                    place, doc = matches[0]
                    return self.reply(json.dumps(dict(name=place.name, phone=doc.get("phone"), url=doc.get("url"))))
                return self.reply(json.dumps(dict(name=name.strip(), phone=None, url=None)))
            points = [GeoPoint(lng=x, lat=y) for x,y in raw]
            if self.path == "/forecast":
                if len(points) != 1 or not (33 < points[0].lat < 39 and 125 < points[0].lng < 131):
                    raise ValueError()
                now = datetime.now(KST)
                provider = KmaForecast.from_env()
                if not provider:
                    raise ValueError()
                slot = provider.weather(points[0], now)
                return self.reply(json.dumps(dict(at=slot.start.strftime("%m/%d %H시"), prob=slot.precip_prob)))
            if not 2 <= len(points) <= 8 or any(not (33 < p.lat < 39 and 125 < p.lng < 131) for p in points):
                raise ValueError()
            routes = KakaoRoutes.from_env()
            if not routes:
                raise ValueError()
            legs = routes.route_via(points)
            return self.reply(json.dumps([dict(path=[[p.lng,p.lat] for p in road.points], seconds=s, meters=m)
                                          for road,s,m in legs]))
        except Exception:
            return self.reply("null")


if __name__ == "__main__":
    prepare()
    env = dict(os.environ, STUB_MODE="m3,m7", TRAVEL_FIXTURE="demo16.json",
               TRAVEL_SIM_FREEZE="1", TRAVEL_SIM_START="2026-12-19T10:30+09:00",
               CORS_ALLOW_ORIGINS="http://localhost:5512,http://127.0.0.1:5512")
    with ThreadingHTTPServer(("127.0.0.1",5512),Handler) as web:
        backend = subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app","--port","8013",
                                    "--no-access-log"],cwd=OUT / "server",env=env)
        try:
            web.serve_forever()
        finally:
            backend.terminate()





