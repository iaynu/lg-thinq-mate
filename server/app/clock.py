"""서버의 시각 출처. 다른 파일은 datetime.now()를 부르지 않고 now()만 쓴다.

M5 clock stub(day1-prompts ②번 4번)이 생기기 전까지의 임시 자리다. 그때 이 구현을 M5 호출로 바꾼다.
"""

from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def now() -> datetime:
    return datetime.now(KST)
