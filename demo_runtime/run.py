"""Start the local Travel demo from the repository root."""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'demo_runtime'))
from travel.team_demo import Handler
import travel.team_demo as demo

demo.OUT = ROOT
class Web(Handler):
    def __init__(self, *args, **kwargs):
        SimpleHTTPRequestHandler.__init__(self, *args, directory=str(ROOT / 'web' / 'demo'), **kwargs)
    def do_GET(self):
        return SimpleHTTPRequestHandler.do_GET(self)

# 기존 시연을 건드리지 않고 리허설하려면 --rehearsal로 별도 포트를 사용한다.
web_port, map_port, api_port = (5513, 8766, 8014) if '--rehearsal' in sys.argv else (5512, 8765, 8013)
env = dict(os.environ, STUB_MODE='m3,m7', TRAVEL_FIXTURE='demo16.json',
           TRAVEL_PARK_REST='1', TRAVEL_SIM_FREEZE='1', TRAVEL_SIM_START='2026-12-19T10:30+09:00',
           CORS_ALLOW_ORIGINS=f'http://localhost:{web_port},http://127.0.0.1:{web_port}')
# 키는 저장소 루트 .env 한 곳에서 읽는다(server/app/envfile.py, 이미 있는 환경 변수는 덮어쓰지 않고 값은 내지 않는다).
# server 폴더를 sys.path에 넣으면 travel 패키지 이름이 겹치므로 파일 경로로 읽는다.
_spec = importlib.util.spec_from_file_location('mate_envfile', ROOT / 'server' / 'app' / 'envfile.py')
envfile = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(envfile)
for line in envfile.report_lines(envfile.load(ROOT / '.env', os.environ), ROOT / '.env'):
    print(line, flush=True)
for name in envfile.KEY_NAMES:
    if os.environ.get(name):
        env.setdefault(name, os.environ[name])
print(envfile.status(envfile.KEY_NAMES), flush=True)
qa = subprocess.Popen([sys.executable, '-m', 'travel.console', '--port', str(map_port)], cwd=ROOT / 'demo_runtime', env=env)
api = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app.main:app', '--port', str(api_port), '--no-access-log'], cwd=ROOT / 'server', env=env)
try:
    with ThreadingHTTPServer(('127.0.0.1', web_port), Web) as server:
        server.serve_forever()
finally:
    qa.terminate()
    api.terminate()
