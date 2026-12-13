"""서버의 시각 출처. 실제 시각(KST)을 돌려준다.

가상 시계(travel/engine/clock.py SimClock)를 여기에 연결하지 않는다. 서버는 여행 시작 시각, 조건 updated_at,
지표 t_first_response·t_result에 모두 이 값을 쓴다. 30배속이면 실제 2초 응답이 1분으로 기록되고, 단말이 보낸
t_utterance_end(실제 시각)와 순서가 뒤집히며, 배속을 바꾸거나 시각을 옮기면 기록이 거꾸로 갈 수 있다.
시연 시각은 판단에만 필요하므로 여행별 문맥(travel/context.py의 sim)에 두고 basis_clock="sim"으로 표시한다.
"""

from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))


def now() -> datetime:
    return datetime.now(KST)
