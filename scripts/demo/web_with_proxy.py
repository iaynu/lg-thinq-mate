"""시연 화면 서버(5500 등): web/demo를 서빙하고, 화면이 같은 주소로 부르는 /road·/forecast·/geocode·/place POST를 처리한다.

예전엔 `python -m http.server`를 썼는데 이 표준 서버는 POST를 못 받아(501) 주행(ride)이 '정차 중 · 도로 다시 조회'에서 멈췄다.
팀원 실행기(demo_runtime/run.py)와 같은 처리기(travel.team_demo.Handler)를 import만 해서 쓴다(demo_runtime은 고치지 않는다).
키(KAKAO_REST_API_KEY 등)는 저장소 루트 .env에서 이 프로세스가 스스로 읽고(이미 있는 환경 변수가 먼저), 값은 출력하지 않는다.

  python scripts/demo/web_with_proxy.py --port 5500 [--bind 127.0.0.1]
"""
import argparse
import importlib.util
import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web" / "demo"


def make_handler():
    """팀원 Handler를 이어받되 화면 파일(web/demo)을 그대로 서빙한다(/ride.js도 우리 파일)."""
    sys.path.insert(0, str(ROOT / "demo_runtime"))
    from travel.team_demo import Handler

    class Web(Handler):
        def __init__(self, *args, **kwargs):
            SimpleHTTPRequestHandler.__init__(self, *args, directory=str(WEB), **kwargs)

        def do_GET(self):
            return SimpleHTTPRequestHandler.do_GET(self)

    return Web


def load_keys():
    """저장소 루트 .env의 키를 이 프로세스 환경에 읽는다. server 폴더를 sys.path에 넣으면 travel 이름이 겹쳐 파일 경로로 읽는다."""
    spec = importlib.util.spec_from_file_location("mate_envfile", ROOT / "server" / "app" / "envfile.py")
    envfile = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(envfile)
    for line in envfile.report_lines(envfile.load(ROOT / ".env", os.environ), ROOT / ".env"):
        print(line, flush=True)
    print(envfile.status(envfile.KEY_NAMES), flush=True)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=5500)
    p.add_argument("--bind", default="127.0.0.1")
    args = p.parse_args(argv)
    load_keys()
    handler = make_handler()
    with ThreadingHTTPServer((args.bind, args.port), handler) as server:
        print("화면 서버: http://%s:%d (web/demo + /road·/forecast·/geocode·/place)" % (args.bind, args.port), flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
