"""서버 실행. `python -m scripts.serve` (server/ 에서).

워커는 1개로 고정한다: 상태(여행·변경안·턴·멱등 기록)가 프로세스 메모리에 있다.
HOST(기본 127.0.0.1), PORT(기본 8000)만 환경변수로 받는다.
시작 때 저장소 루트 `.env`의 키(app/envfile.py KEYS)만 환경 변수로 읽는다. 이미 있는 환경 변수는 덮어쓰지 않고,
값은 화면에 내지 않는다(읽은 이름·건너뛴 줄 번호만). `.env`가 없으면(Docker 이미지 등) 환경 변수만 쓴다.
"""

import os

import uvicorn

from app import envfile


def main() -> None:
    for line in envfile.report_lines(envfile.load()):
        print(line, flush=True)
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run("app.main:app", host=host, port=port, workers=1)


if __name__ == "__main__":
    main()
