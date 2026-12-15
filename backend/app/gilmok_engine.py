import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit


MARGIN_MIN = 5
MAX_DETOUR_MIN = 12
RETURN_BASE_ETA = 17 * 60 + 6


@dataclass(frozen=True)
class Stop:
    id: str
    name: str
    category: str
    detour_min: int
    dwell: tuple[int, int] | None  # None이면 기본 체류 시간을 모르는 종류라 사용자가 정해야 비교합니다.
    onward_min: int = 0  # 경유지에서 집까지 남은 이동 시간
    source: str = "scenario"  # scenario: 시연용 고정값, kakao: 실제 길찾기


BAKERY = Stop("bakery", "양평 빵집", "빵집", 6, (5, 10))
CAFE = Stop("cafe", "젤라또 카페", "카페", 9, (5, 12), 30)
MART = Stop("mart", "두물머리 마트", "마트", 4, (8, 15), 30)


def default_dwell(category: str) -> tuple[int, int] | None:
    """시연 엔진에 기본 체류 시간이 있는 종류만 돌려줍니다. 관광지처럼 근거가 없는 종류는 None입니다."""
    for words, stop in ((("빵", "베이커리", "제과"), BAKERY), (("카페", "커피"), CAFE), (("마트",), MART)):
        if any(word in category for word in words):
            return stop.dwell
    return None


def compare_stops(entries, *, direct_eta: int, promise: int | None) -> list[dict]:
    evaluated = []
    for item, stop in entries:
        if stop is None:
            evaluated.append({"item_id": item["id"], "name": item["title"], "verdict": "unavailable",
                              "reason": item["hold_reason"]})
            continue
        override = item.get("dwell_min")
        facts = {"item_id": item["id"], "name": stop.name, "category": stop.category, "detour_min": stop.detour_min,
                 "detour_source": stop.source, "onward_min": stop.onward_min}
        if override is None and stop.dwell is None:
            exceeded = stop.detour_min > MAX_DETOUR_MIN
            evaluated.append({**facts, "verdict": "detour_exceeded" if exceeded else "dwell_needed",
                              "reason": "최대 우회 시간을 넘어요" if exceeded else "머물 시간을 정하면 귀가 시각을 비교할 수 있어요"})
            continue
        low, high = stop.dwell if override is None else (override, override)
        arrival_base = direct_eta + stop.detour_min
        first, last = arrival_base + low, arrival_base + high
        deadline = item.get("deadline")
        deadline_limit = deadline["minute"] if deadline else None
        # The fixture models task completion at the stop, before driving the final leg home.
        onward = stop.onward_min
        margin_limit = promise - MARGIN_MIN if promise is not None else None
        limits = [limit for limit in (margin_limit, deadline_limit + onward if deadline else None) if limit is not None]
        limit = min(limits, default=None)
        borderline = limit is not None and first <= limit < last
        verdict, reason = "eligible", "귀가 여유와 우회 한도 충족" if promise is not None else "우회 한도 충족"
        if stop.detour_min > MAX_DETOUR_MIN:
            verdict, reason = "detour_exceeded", "최대 우회 시간을 넘어요"
        elif deadline_limit is not None and last - onward > deadline_limit:
            verdict = "borderline" if borderline else "deadline_late"
            reason = "부탁 마감을 지키려면 체류 시간을 줄여야 해요"
        elif promise is not None and last > promise:
            verdict = "borderline" if borderline else "promise_late"
            reason = "기본 체류 시간으로는 귀가 약속을 넘길 수 있어요"
        elif margin_limit is not None and last > margin_limit:
            verdict, reason = "margin_short", "귀가 여유 5분을 확보하기 어려워요"

        evaluated.append({**facts, "dwell": {"min": low, "max": high,
                          "source": "category_default" if override is None else "visit_override"},
                          "eta": [first, last], "verdict": verdict, "reason": reason,
                          "max_dwell_for_margin": limit - arrival_base if borderline else None,
                          "max_dwell_for_promise": promise - arrival_base if borderline and promise is not None else None})
    eligible = [row for row in evaluated if row["verdict"] == "eligible"]
    if eligible:
        priority = {item["id"]: item["kind"] != "errand" for item, _ in entries}
        winner = min(eligible, key=lambda row: (priority[row["item_id"]], row["eta"][1], row["item_id"]))
        winner["verdict"] = "chosen"
    return evaluated


CATEGORIES = {
    "마트": ("마트", "두부", "대파", "우유", "계란", "달걀", "장보기"),
    "약국": ("약국", "감기약", "약 "),
    "편의점": ("편의점",),
    "카페": ("카페", "커피", "젤라또"),
    "빵집": ("빵집", "베이커리"),
}
PRODUCTS = ("두부", "대파", "우유", "계란", "달걀", "감기약", "커피", "젤라또", "빵")
DEADLINE = re.compile(
    r"(?:(오전|오후|저녁|밤)\s*)?(\d{1,2})(?::([0-5]\d)|\s*시(?:\s*(반|[0-5]?\d\s*분))?)\s*(까지|이전|전에)"
)


def understand_request(text: str) -> dict:
    source = text.strip()
    category = next((name for name, words in CATEGORIES.items() if name in source), None)
    if category is None:
        category = next((name for name, words in CATEGORIES.items() if any(word in source for word in words)), None)
    products = [word for word in PRODUCTS if word in source]
    deadline = None
    match = DEADLINE.search(source)
    if match:
        period, hour_text, colon, korean, _ = match.groups()
        hour = int(hour_text)
        if period and 1 <= hour <= 12:
            hour = hour % 12 + (0 if period == "오전" else 12)
        elif not period and hour < 12 and colon is None:
            # A bare Korean hour is ambiguous in a family message.
            hour = 24
        if hour < 24 and (not period or 1 <= int(hour_text) <= 12):
            minute = int(colon) if colon else 30 if korean == "반" else int(korean.rstrip("분 ")) if korean else 0
            deadline = {"minute": hour * 60 + minute, "evidence": match.group()}
    hold = None
    if "주문" in source or "배달" in source:
        hold = "주문·배달은 지원하지 않아요"
    elif not category:
        hold = "지원하는 장소 종류를 찾지 못했어요"
    return {"kind": "errand", "title": "·".join(products) or category or "가족 부탁", "category": category,
            "source": source, "items": products, "deadline": deadline, "hold_reason": hold}


def video_id(url: str) -> str | None:
    try:
        parsed = urlsplit(url.strip())
        if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port is not None:
            return None
        if parsed.hostname == "youtu.be":
            candidate = parsed.path.strip("/")
        elif parsed.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
            if parsed.path == "/watch":
                candidate = parse_qs(parsed.query).get("v", [""])[0]
            else:
                prefix, _, candidate = parsed.path.strip("/").partition("/")
                if prefix not in {"shorts", "live"}:
                    return None
        else:
            return None
    except ValueError:
        return None
    return candidate if re.fullmatch(r"[A-Za-z0-9_-]{11}", candidate) else None


def classify_approval(transcript: str) -> str | None:
    words = re.sub(r"[\s.,!?]+", "", transcript)
    if words in {"응", "네", "예", "그래", "좋아요", "응들러", "네들러요", "들러줘", "그래들러"}:
        return "accept"
    if words in {"아니", "아니요", "그냥가", "아니그냥가", "가지마", "들르지마"}:
        return "decline"
    return None
