"""Start the local Travel demo from the repository root."""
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

env = dict(os.environ, STUB_MODE='m3,m7', TRAVEL_FIXTURE='demo16.json',
           TRAVEL_SIM_FREEZE='1', TRAVEL_SIM_START='2026-12-19T10:30+09:00',
           CORS_ALLOW_ORIGINS='http://localhost:5512,http://127.0.0.1:5512')
env_file = ROOT / '.env'
if env_file.exists():
    for line in env_file.read_text(encoding='utf-8-sig').splitlines():
        name, sep, value = line.partition('=')
        if sep and name.strip() in ('KAKAO_JS_KEY', 'KAKAO_REST_API_KEY', 'KMA_SERVICE_KEY'):
            env.setdefault(name.strip(), value.strip().strip('"\''))
            os.environ.setdefault(name.strip(), value.strip().strip('"\''))
qa = subprocess.Popen([sys.executable, '-m', 'travel.console', '--port', '8765'], cwd=ROOT / 'demo_runtime', env=env)
api = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app.main:app', '--port', '8013', '--no-access-log'], cwd=ROOT / 'server', env=env)
try:
    with ThreadingHTTPServer(('127.0.0.1', 5512), Web) as server:
        server.serve_forever()
finally:
    qa.terminate()
    api.terminate()
