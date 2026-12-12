"""서버 실행. `python -m scripts.serve` (server/ 에서).

워커는 1개로 고정한다: 상태(여행·변경안·턴·멱등 기록)가 프로세스 메모리에 있다.
HOST(기본 127.0.0.1), PORT(기본 8000)만 환경변수로 받는다.
"""

import os

import uvicorn


def main() -> None:
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run("app.main:app", host=host, port=port, workers=1)


if __name__ == "__main__":
    main()
