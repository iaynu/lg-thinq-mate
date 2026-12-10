"""오류 응답. 모든 실패는 schemas.ErrorResponse로 나간다."""

from typing import Optional

from fastapi.responses import JSONResponse

from schemas import ErrorCode, ErrorResponse

# contract-v1.1-notes.md의 표. INSUFFICIENT_CANDIDATES는 대응 상태가 정해지지 않아 넣지 않았다.
HTTP_STATUS = {
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.STALE_VERSION: 409,
    ErrorCode.TURN_CANCELLED: 409,
    ErrorCode.PROPOSAL_NOT_OPEN: 409,
    ErrorCode.REQUEST_ID_REUSED: 409,
    ErrorCode.AMBIGUOUS_TARGET: 409,
    ErrorCode.INVALID_STATE: 409,
    ErrorCode.VALIDATION_ERROR: 422,
    ErrorCode.PROVIDER_RATE_LIMITED: 429,
    ErrorCode.JOB_FAILED: 500,
    ErrorCode.INTERNAL: 500,
    ErrorCode.PROVIDER_UNAVAILABLE: 503,
}

RETRYABLE = {ErrorCode.PROVIDER_RATE_LIMITED, ErrorCode.PROVIDER_UNAVAILABLE}


class ApiError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        request_id: Optional[str] = None,
        current_version: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.request_id = request_id
        self.current_version = current_version


def error_response(
    code: ErrorCode,
    message: str,
    request_id: Optional[str] = None,
    current_version: Optional[int] = None,
) -> JSONResponse:
    body = ErrorResponse(
        code=code,
        message=message,
        request_id=request_id,
        current_version=current_version,
        retryable=code in RETRYABLE,
    )
    return JSONResponse(body.model_dump(mode="json"), status_code=HTTP_STATUS[code])
