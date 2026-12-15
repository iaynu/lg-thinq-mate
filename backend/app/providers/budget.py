"""바깥 서비스 호출 한도. 호출 수를 한 곳에서 세고, 넘으면 부르지 않습니다(K-02)."""
from collections import deque
from datetime import date
from time import monotonic

from .types import ProviderQuotaExceeded


class CallBudget:
    def __init__(self, name: str, per_day: int, per_minute: int):
        self.name, self.per_day, self.per_minute = name, per_day, per_minute
        self.day, self.used_today, self.total = date.today(), 0, 0
        self.recent: deque[float] = deque()

    def spend(self):
        """호출 한 번을 씁니다. 한도를 넘으면 ProviderQuotaExceeded입니다."""
        now = monotonic()
        if date.today() != self.day:
            self.day, self.used_today = date.today(), 0
        while self.recent and now - self.recent[0] >= 60:
            self.recent.popleft()
        if self.used_today >= self.per_day:
            raise ProviderQuotaExceeded(f"{self.name}: 하루 호출 한도 {self.per_day}회를 넘었습니다.")
        if len(self.recent) >= self.per_minute:
            raise ProviderQuotaExceeded(f"{self.name}: 1분 호출 한도 {self.per_minute}회를 넘었습니다.")
        self.recent.append(now)
        self.used_today += 1
        self.total += 1

    def usage(self) -> dict:
        return {"provider": self.name, "used_today": self.used_today, "per_day": self.per_day,
                "per_minute": self.per_minute, "total": self.total}


_budgets: dict[str, CallBudget] = {}


def budget(name: str, per_day: int, per_minute: int) -> CallBudget:
    """프로세스 안에서 서비스마다 하나만 둡니다. 여러 모듈이 불러도 같은 한도를 나눠 씁니다."""
    found = _budgets.get(name)
    if not found or (found.per_day, found.per_minute) != (per_day, per_minute):
        found = _budgets[name] = CallBudget(name, per_day, per_minute)
    return found


def usage() -> list[dict]:
    return [item.usage() for item in _budgets.values()]


def reset():
    _budgets.clear()
