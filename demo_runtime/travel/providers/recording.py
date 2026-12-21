"""원응답을 파일로 남기고 다시 읽는 transport. 측정 재현용(S4).

- 파일 이름은 serviceKey를 뺀 URL의 해시다. URL·헤더·키는 저장하지 않는다. 정상 응답은 본문을 저장한다.
- 실패한 요청은 본문 없이 HTTP 상태, 숫자 오류 코드, 연결 오류 종류만 저장해 재생 때 같은 오류가 나게 한다.
- 응답에는 장소 이름·좌표가 들어 있으므로 Git에서 제외된 경로(travel/.cache/)에만 둔다.
- replay=True면 네트워크 없이 저장본만 읽고, 없으면 ConnectionError다.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .kakao import Transport


def request_key(url: str) -> str:
    return hashlib.sha256(re.sub(r"serviceKey=[^&]*&?", "", url).encode("utf-8")).hexdigest()[:24]


def _ok(raw: bytes) -> bool:
    try:
        body = json.loads(raw)
        if "OpenAPI_ServiceResponse" in body:
            return False
        return "response" not in body or body["response"]["header"]["resultCode"] in ("0000", "00", "03")
    except (ValueError, KeyError, TypeError):
        return False


def _error_code(raw: bytes) -> str | None:
    """오류 응답에서 숫자 코드만 꺼낸다."""
    found = re.search(rb'(?:returnReasonCode|resultCode)\W{1,4}?(\d{1,4})(?!\d)', raw)
    return found.group(1).decode() if found else None


def _replayed(saved: bytes) -> tuple[int, bytes]:
    try:
        failure = json.loads(saved).get("_failure")
    except (ValueError, AttributeError):
        failure = None
    if failure is None:
        return 200, saved
    if "error" in failure:
        raise ConnectionError(failure["error"])
    code = failure.get("code")
    body = json.dumps({"response": {"header": {"resultCode": code}}}).encode() if code else b""
    return failure["status"], body


def recording(inner: Transport, directory: Path, replay: bool = False) -> Transport:
    def transport(url: str, headers: dict, timeout: float, data: bytes | None = None) -> tuple[int, bytes]:
        path = directory / f"{request_key(url)}.json"
        if replay:
            if not path.exists():
                raise ConnectionError("network")
            return _replayed(path.read_bytes())

        def save(body: bytes) -> None:
            directory.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)

        try:
            status, raw = inner(url, headers, timeout) if data is None else inner(url, headers, timeout, data)
        except ConnectionError as exc:
            kind = "timeout" if str(exc) == "timeout" else "network"
            save(json.dumps({"_failure": {"error": kind}}).encode())
            raise
        if status == 200 and _ok(raw):
            save(raw)
        else:
            save(json.dumps({"_failure": {"status": status, "code": _error_code(raw) if status == 200 else None}}).encode())
        return status, raw
    return transport


def file_hashes(directory: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(directory.glob("*.json"))}
