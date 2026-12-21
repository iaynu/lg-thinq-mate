"""지도 컨테이너 시작 파일: 카카오 지도 페이지(travel.console)를 켜고, 컨테이너 밖에서 닿게 중계한다.

travel.console은 127.0.0.1에만 묶인다(demo_runtime 코드, 고치지 않는다). 다른 컨테이너(Caddy)가 닿으려면 0.0.0.0 쪽 포트가 필요해
8775(0.0.0.0) → 127.0.0.1:8765 로 바이트를 그대로 넘기는 작은 중계를 같이 돌린다. 키(KAKAO_JS_KEY)는 환경 변수에서 읽고 출력하지 않는다.
--offline: 카카오 API(REST)를 부르지 않는다. 이 페이지는 지도 그림만 낸다.
"""
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

INNER = ("127.0.0.1", 8765)
OUTER = ("0.0.0.0", 8775)
DEMO = Path(__file__).resolve().parents[1] / "demo_runtime"


def pipe(src, dst):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def handle(client):
    try:
        upstream = socket.create_connection(INNER, timeout=5)
    except OSError:
        client.close()
        return
    threading.Thread(target=pipe, args=(client, upstream), daemon=True).start()
    threading.Thread(target=pipe, args=(upstream, client), daemon=True).start()


def main():
    child = subprocess.Popen([sys.executable, "-m", "travel.console", "--port", str(INNER[1]), "--offline"], cwd=DEMO)
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(OUTER)
    listener.listen(32)
    listener.settimeout(1)
    print("지도 중계: %s:%d -> %s:%d" % (OUTER + INNER), flush=True)
    try:
        while child.poll() is None:
            try:
                client, _ = listener.accept()
            except socket.timeout:
                continue
            handle(client)
    finally:
        child.terminate()
        time.sleep(0.2)
    return child.returncode or 1


if __name__ == "__main__":
    sys.exit(main())
