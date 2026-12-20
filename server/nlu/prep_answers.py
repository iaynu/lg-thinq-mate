"""준비 질문 분위기(mood)·동행(companions)의 닫힌 말 답. 해당 질문이 걸려 있을 때만 규칙이다(질문 없이 "혼자"는 조건이 아니다).

값은 보기 값(PendingQuestion.choices)과 같다: mood = relaxed·food·culture·view(1.5.3부터 view도 보기), companions = solo·friends·family,
건너뛰기 = skip. 처리는 app/prep.py(answer): 버튼 보기와 같은 길이다. 발화 전체가 목록과 같을 때만 맞는다.
보기 글자(app/prep.py PREP_QUESTIONS의 label)와 화면 버튼 글자(BRIDGE.md 1.5.3: "연인과"=friends, "자연"=view, "즉흥"=skip)를
그대로 말해도 그 버튼과 같은 값이다(tests/test_prep_voice.py가 모든 보기 글자를 확인한다).
"""

from typing import Dict, Optional

from nlu.normalize import normalize

SKIP = ("건너뛰어", "건너뛸게", "건너뛰기", "건너뛰자", "상관없어", "상관 없어", "아무거나", "패스", "패스할게", "넘어가", "넘어갈게", "다음")
_VALUES: Dict[str, Dict[str, tuple]] = {
    "mood": {
        "relaxed": ("여유", "여유롭게", "여유로운 여행", "푸근하게", "푸근한 여행", "푸근한 곳", "휴식", "쉬는 여행", "편하게",
                    # 화면 보기 "느긋한 휴식"(web/demo flow.js)과 화면 힌트 "쉬고 싶어"
                    "느긋한 휴식", "느긋한 휴식으로", "느긋하게", "느긋한 여행", "쉬고 싶어", "쉬고 싶다", "쉬자", "쉴래",
                    "푹 쉬고 싶어", "좀 쉬고 싶어", "쉬러 가자", "휴식으로"),
        "food": ("맛집", "맛집 투어", "맛집으로", "먹는 여행", "맛있는 거",
                 # 화면 보기 "맛집 중심"과 화면 힌트 "맛집 가자"
                 "맛집 중심", "맛집 중심으로", "맛집 위주", "맛집 위주로", "맛집 가자", "맛집 갈래", "맛집 가고 싶어",
                 "맛집 투어 가자", "맛있는 거 먹고 싶어", "맛있는 거 먹자", "맛있는 거 먹으러 가자", "먹방 여행", "먹방"),
        "culture": ("문화", "전시", "문화 전시", "문화 산책", "문화·전시", "문화·산책", "문화 산책으로", "전시 보는 여행",
                    # 화면 보기 "문화와 산책"(web/demo flow.js)과 확정 시연 대본 03의 말
                    "문화와 산책", "문화와 산책으로", "문화와 산책을 즐기고 싶어", "문화와 산책을 즐길래",
                    "문화와 산책을 즐기고 싶어요",
                    # 화면 힌트 "산책하고 싶어"(문화와 산책 보기), 결과 화면 이름 "전시·역사"(web/demo explain.js)
                    "산책하고 싶어", "산책", "산책하자", "산책할래", "전시·역사", "전시 역사", "역사", "전시 보고 싶어"),
        "view": ("풍경", "뷰", "경치", "풍경 좋은 곳", "뷰 좋은 곳", "경치 좋은 곳", "자연",
                 # 화면 보기 "바다와 자연", 결과 화면 이름 "풍경·산책"(web/demo explain.js)
                 "바다와 자연", "바다와 자연으로", "바다", "바다 보고 싶어", "바다 보러 가자", "자연으로", "자연 보고 싶어",
                 "풍경 보고 싶어", "경치 보고 싶어", "풍경·산책", "풍경 산책",
                 "경치 좋은 데", "풍경 좋은 데", "뷰 좋은 데", "바다랑 자연", "자연이랑 바다"),
    },
    "companions": {
        "solo": ("혼자", "혼자 가요", "혼자 갈래", "나 혼자", "나 혼자 가요", "혼자서", "혼자요", "혼자 갈게", "혼자서 갈래",
                 "혼자서 갈게", "혼자 가", "혼자 갈 거야", "나 혼자서"),
        "friends": ("친구", "친구랑", "친구와", "친구랑 가요", "친구들이랑", "연인이랑", "친구 연인", "친구·연인",
                    "친구·연인과", "연인", "연인과",
                    # 확정 시연 대본 02의 말
                    "친구와 함께 갈래", "친구와 함께", "친구와 함께 가요", "친구와 함께 갈게", "친구랑 같이 갈래",
                    "친구랑 함께 갈래", "친구랑 갈래", "친구랑 가", "친구랑 갈게", "친구들이랑 가",
                    "여자친구랑", "여자친구와", "남자친구랑", "남자친구와", "여친이랑", "남친이랑", "애인이랑", "애인과",
                    "연인이랑 가"),
        "family": ("가족", "가족이랑", "가족과", "가족이랑 같이", "가족이랑 가요", "가족끼리", "가족과 함께", "가족이랑 함께",
                   "가족이랑 갈래", "아이들이랑", "아이랑", "애들이랑", "아이들과", "부모님이랑", "부모님과", "엄마랑", "아빠랑",
                   "아내랑", "남편이랑", "와이프랑", "아내와", "남편과",
                   "가족들이랑", "가족들과", "엄마 아빠랑", "엄마아빠랑", "가족 여행", "가족 여행이야"),
    },
}
_KEY_SKIP: Dict[str, tuple] = {"mood": ("즉흥", "즉흥 여행", "즉흥으로", "즉흥 여행으로", "발길 닿는 대로", "아무 데나",
                                       "아무데나")}  # 화면의 분위기 "즉흥"은 원장에 넣지 않는다(skip과 같다)
KEYS = tuple(_VALUES)
_TABLE: Dict[str, Dict[str, str]] = {
    key: {**{normalize(p): v for v, ps in values.items() for p in ps},
          **{normalize(p): "skip" for p in SKIP + _KEY_SKIP.get(key, ())}}
    for key, values in _VALUES.items()}


# 말 범위 측정(2026-12-21)에서 가장 많이 놓친 모양: 표의 답 앞뒤에 붙는 닫힌 앞말·끝말("나 혼자 갈래", "가족이랑 같이
# 가요", "맛집 투어로 할래", "풍경 좋은 곳 위주로"). 앞말 하나와 끝말 하나만 떼고 남은 말이 표에 있을 때만 답이다
# (부분 일치는 만들지 않는다). 부정·거절이 섞인 말("혼자 안 갈래", "맛집 말고")은 떼지 않는다.
_PREFIXES = tuple(normalize(p) for p in ("그냥 나", "그냥", "나는", "나", "저는", "저", "우리는", "우린", "음"))
_ENDINGS: Dict[str, tuple] = {
    "companions": ("같이 가는 걸로 해 줘", "가는 걸로 해 줘", "같이 가는 걸로", "가는 걸로", "같이 갈래", "같이 갈게",
                   "같이 가요", "같이 가 줘", "같이 가", "함께 갈래", "함께 가요", "함께 가", "같이", "함께",
                   "다녀올게", "다녀올래", "다녀올게요", "다닐래", "갈래", "갈게", "가요", "가", "갈 거야", "가고 싶어",
                   "이야", "야", "이에요", "예요"),
    "mood": ("위주로 해 줘", "위주로 갈래", "위주로 할래", "위주로", "위주", "중심으로", "으로 해 줘", "로 해 줘",
             "으로 할래", "로 할래", "으로 할게", "로 할게", "으로 가자", "로 가자", "으로 갈래", "로 갈래", "으로", "로",
             "쪽이 좋아", "이 좋아", "가 좋아", "좋아", "할래", "할게", "가고 싶어", "갈래", "이면 돼", "면 돼",
             "으로요", "로요"),
}
_ENDS = {key: tuple(sorted({normalize(e) for e in ends}, key=len, reverse=True)) for key, ends in _ENDINGS.items()}
_REFUSAL = ("안", "않", "말고", "싫", "별로", "아니", "빼", "못", "없")
_KEY_SKIP_NORM = {normalize(p) for ps in _KEY_SKIP.values() for p in ps}  # "즉흥으로 할게"는 분위기 보기 "즉흥"이다


def _peeled(norm: str, key: str):
    """앞말 하나·끝말 하나를 뗀 형태들(뗀 것이 없으면 내지 않는다)."""
    heads = [norm] + [norm[len(p):] for p in _PREFIXES if norm.startswith(p) and len(norm) > len(p)]
    for head in heads:
        if head != norm:
            yield head
        for end in _ENDS.get(key, ()):
            if head.endswith(end) and len(head) > len(end):
                yield head[: -len(end)]


def match(norms: list, condition_key: Optional[str]) -> Optional[str]:
    """걸린 질문의 조건 키에 맞는 답 값 또는 None."""
    table = _TABLE.get(condition_key or "")
    if table is None:
        return None
    for n in norms:
        if n in table:
            return table[n]
    for n in norms:
        if any(word in n for word in _REFUSAL):
            continue
        for core in _peeled(n, condition_key or ""):
            if core in table and (table[core] != "skip" or core in _KEY_SKIP_NORM):  # "다음"·"패스"는 말 전체만
                return table[core]
    return None
