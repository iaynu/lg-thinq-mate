"""연속 주행 시연을 돌리고 그 궤적을 카카오맵 위에 재생하는 로컬 확인 페이지.

  python -m travel.map_view                 http://localhost:8765 에서 열기
  python -m travel.map_view --port 9000 --seed 3 --fixture yangpyeong.json

- 카카오맵 JavaScript 키는 .env의 KAKAO_JS_KEY에서 읽어 페이지에만 넣는다(파일로 저장하거나 출력하지 않는다).
  JavaScript 키는 브라우저에서 쓰도록 만든 키이고, 카카오 개발자 사이트의 앱 설정 → 플랫폼 → Web에
  이 주소(예: http://localhost:8765)를 등록해야 지도가 뜬다. 등록 전에는 좌표만 그린 그림으로 대신 보여 준다.
- 서버는 이 PC(127.0.0.1)에서만 열린다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .drive_demo import DEFAULT_FIXTURE, run, trace_data

PAGE = Path(__file__).with_name("map_view.html")
JS_KEY_ENV = "KAKAO_JS_KEY"


def load_js_key() -> str | None:
    key = os.getenv(JS_KEY_ENV)
    if not key:
        env_file = Path(__file__).resolve().parents[2] / ".env"   # 저장소 루트 .env(키는 한 곳에)
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8-sig").splitlines():
                name, _, value = line.partition("=")
                if name.strip() == JS_KEY_ENV:
                    key = value.strip().strip("\"'")
    return key or None


def build_page(js_key: str | None) -> bytes:
    return PAGE.read_text(encoding="utf-8").replace("__KAKAO_JS_KEY__", json.dumps(js_key or "")).encode("utf-8")


def make_handler(page: bytes, trace: bytes):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                self._send(200, "text/html; charset=utf-8", page)
            elif path == "/trace.json":
                self._send(200, "application/json; charset=utf-8", trace)
            else:
                self._send(404, "text/plain; charset=utf-8", b"not found")

        def _send(self, status: int, ctype: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args) -> None:   # 요청 로그를 남기지 않는다
            pass
    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--variation", type=float, default=0.05)
    parser.add_argument("--fixture", default=DEFAULT_FIXTURE)
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    result = run(args.seed, args.variation, quiet=True, fixture=args.fixture)
    trace = json.dumps(trace_data(result["runtime"]), ensure_ascii=False).encode("utf-8")
    key = load_js_key()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(build_page(key), trace))
    print(f"지도 페이지: http://localhost:{args.port}  (카카오 JS 키 {'있음' if key else '없음: 좌표 그림으로 표시'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
