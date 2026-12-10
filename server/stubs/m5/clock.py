"""서버의 시각 출처. 시각을 직접 읽는 곳은 여기(와 진짜 M5의 clock)뿐이다.

stub은 실제 시각(KST)을 돌려준다. 가상 시계는 진짜 M5가 맡는다.
"""

from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def now() -> datetime:
    return datetime.now(KST)
