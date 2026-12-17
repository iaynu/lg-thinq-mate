"""발표 운영용 상황 주입(명세 흐름 S10·S11). 서버 코드는 바꾸지 않고 공개 API만 부른다.

    python scripts/demo_inject.py clock --session <세션ID>            # 시계 16:00 (S10, 세 곳을 다 들른 뒤)
    python scripts/demo_inject.py wait --session <세션ID>             # 카페 대기 25분 (S11, "그럼 카페에 들르자" 뒤)
    python scripts/demo_inject.py clock --session <세션ID> --dry-run  # 서버를 부르지 않고 보낼 것만 찍는다
    옵션: --api http://127.0.0.1:8000(기본), --at 16:00, --wait-min 25, --stops 3, --force

- 보낼 때마다 새 request_id(UUID)를 만든다. 같은 request_id를 다시 쓰면 서버가 처음 결과를 replayed=true로 돌려주고
  아무것도 하지 않는다(재전송 멱등). 그래서 이 스크립트는 request_id를 받지 않는다.
- 보내기 전 한 줄: 모드, 진행 중 여행, 확정 코스(itinerary_version), 들른 곳(progress.stop_index / --stops), 시계.
  확정 코스가 없거나 아직 다 들르지 않았으면 보내지 않는다(--force면 보낸다).
- 보낸 뒤 한 줄: 응답의 replayed(false여야 정상)와 GET /v1/demo/clock 값.
- 여행 상태를 읽는 GET이 없어서, 모드가 이미 travel일 때만 PUT /v1/sessions/{id}/mode {"mode": "travel"}로 Trip을
  읽는다. 같은 모드면 서버가 아무것도 바꾸지 않는다(버전·이벤트 없음, app/core.py _set_mode). 모드가 travel이 아니면
  이 호출을 하지 않는다(모드를 바꾸면 안 되므로).
- 표준 라이브러리만 쓴다(urllib). 실제 호출은 운영자가 한다. 시험은 가짜 클라이언트로만 한다(tests/test_demo_inject.py).
"""

import argparse
import json
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULT_API = "http://127.0.0.1:8000"
KINDS = ("clock", "wait")


class HttpClient:
    """공개 API를 JSON으로 부른다. (상태 코드, 본문 dict)를 돌려준다."""

    def __init__(self, api: str, timeout_s: float = 10.0) -> None:
        self.api, self.timeout_s = api.rstrip("/"), timeout_s

    def call(self, method: str, path: str, body: Optional[dict] = None) -> Tuple[int, Any]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(self.api + path, data=data, method=method,
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                return response.status, json.loads(response.read().decode("utf-8") or "null")
        except urllib.error.HTTPError as error:
            text = error.read().decode("utf-8", "replace")
            try:
                return error.code, json.loads(text)
            except ValueError:
                return error.code, {"detail": text[:200]}


def new_request_id(kind: str) -> str:
    return "ops-%s-%s" % (kind, uuid.uuid4().hex)


def inject_body(kind: str, at: str, wait_min: int, request_id: str) -> dict:
    """POST /v1/demo/inject 본문. clock = 시계 옮기기(1.6), wait = 카페 대기 변동(kind rest, params.wait_min)."""
    if kind == "clock":
        return {"request_id": request_id, "kind": "clock", "params": {"at": at}, "simulated": True}
    return {"request_id": request_id, "kind": "rest", "params": {"wait_min": wait_min}, "simulated": True}


def clock_text(status: int, body: Any) -> str:
    if status != 200 or not isinstance(body, dict) or "now" not in body:
        return "시계 읽기 실패(%s)" % status
    try:
        shown = datetime.fromisoformat(str(body["now"]).replace("Z", "+00:00")).strftime("%H:%M")
    except ValueError:
        shown = str(body["now"])
    return "시계 %s %s%s" % (shown, body.get("basis_clock", "?"), " 멈춤" if body.get("frozen") else "")


def before(client, session_id: str, stops: int) -> Tuple[bool, str]:
    """(보내도 되는지, 한 줄). 확정 코스가 있고 --stops 곳을 다 들렀으면 보내도 된다."""
    status, session = client.call("GET", "/v1/sessions/%s" % session_id)
    if status != 200 or not isinstance(session, dict):
        return False, "세션 읽기 실패(%s)" % status
    parts = ["모드 %s" % session.get("mode")]
    ready = False
    trip_id = session.get("active_trip_id")
    if session.get("mode") != "travel":
        parts.append("여행 모드가 아님(확인 못 함)")
    elif not trip_id:
        parts.append("진행 중 여행 없음")
    else:
        status, changed = client.call("PUT", "/v1/sessions/%s/mode" % session_id,
                                      {"request_id": new_request_id("read"), "mode": "travel"})
        trip = changed.get("trip") if status == 200 and isinstance(changed, dict) else None
        if not trip:
            parts.append("여행 읽기 실패(%s)" % status)
        else:
            version = trip.get("itinerary_version") or 0
            progress = trip.get("progress") or {}
            visited = progress.get("stop_index", 0)
            parts.append("여행 %s" % trip.get("id"))
            parts.append("확정 코스 %s" % ("v%d" % version if version else "없음"))
            parts.append("들른 곳 %d/%d" % (visited, stops))
            ready = version > 0 and visited >= stops
    parts.append(clock_text(*client.call("GET", "/v1/demo/clock?session_id=%s" % session_id)))
    return ready, ", ".join(parts)


def after(client, session_id: str, status: int, body: Any) -> Tuple[bool, str]:
    """(정상인지, 한 줄). 정상 = 200이고 replayed false."""
    if status != 200 or not isinstance(body, dict):
        detail = body.get("detail", body) if isinstance(body, dict) else body
        return False, "실패 %s %s" % (status, json.dumps(detail, ensure_ascii=False)[:200])
    replayed = bool(body.get("replayed"))
    line = "replayed %s%s, %s" % (str(replayed).lower(), " (경고: 처음 보낸 것이 아님)" if replayed else "",
                                  clock_text(*client.call("GET", "/v1/demo/clock?session_id=%s" % session_id)))
    return not replayed, line


def run(argv: List[str], client_for: Callable[[str], Any] = HttpClient, out=None) -> int:
    out = out or sys.stdout
    parser = argparse.ArgumentParser(description="발표 운영용 상황 주입(시계 16:00, 카페 대기 25분)")
    parser.add_argument("kind", choices=KINDS)
    parser.add_argument("--session", required=True, help="화면의 세션 ID")
    parser.add_argument("--api", default=DEFAULT_API)
    parser.add_argument("--at", default="16:00", help="clock: 옮길 시각 HH:MM")
    parser.add_argument("--wait-min", type=int, default=25, help="wait: 카페 대기 분")
    parser.add_argument("--stops", type=int, default=3, help="다 들렀다고 볼 방문지 수(명세 코스 3곳)")
    parser.add_argument("--dry-run", action="store_true", help="서버를 부르지 않고 보낼 본문만 찍는다")
    parser.add_argument("--force", action="store_true", help="확인이 안 맞아도 보낸다")
    args = parser.parse_args(argv)

    request_id = new_request_id(args.kind)
    body = inject_body(args.kind, args.at, args.wait_min, request_id)
    if args.dry_run:
        print("[dry-run] POST %s/v1/demo/inject %s" % (args.api.rstrip("/"), json.dumps(body, ensure_ascii=False)),
              file=out)
        print("[dry-run] 보내기 전: GET /v1/sessions/%s, (travel이면) PUT /v1/sessions/%s/mode travel, "
              "GET /v1/demo/clock / 보낸 뒤: GET /v1/demo/clock" % (args.session, args.session), file=out)
        return 0

    client = client_for(args.api)
    ready, line = before(client, args.session, args.stops)
    print("[전] %s %s" % (args.kind, line), file=out)
    if not ready and not args.force:
        print("[중지] 확정 코스가 없거나 아직 다 들르지 않았다. 확인했으면 --force", file=out)
        return 1
    status, result = client.call("POST", "/v1/demo/inject", body)
    ok, line = after(client, args.session, status, result)
    print("[후] %s request_id=%s %s" % (args.kind, request_id, line), file=out)
    return 0 if ok else 1


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    return run(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
