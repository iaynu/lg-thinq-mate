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
        "relaxed": ("여유", "여유롭게", "여유로운 여행", "푸근하게", "푸근한 여행", "푸근한 곳", "휴식", "쉬는 여행", "편하게"),
        "food": ("맛집", "맛집 투어", "맛집으로", "먹는 여행", "맛있는 거"),
        "culture": ("문화", "전시", "문화 전시", "문화 산책", "문화·전시", "문화·산책", "문화 산책으로", "전시 보는 여행",
                    # 화면 보기 "문화와 산책"(web/demo flow.js)과 확정 시연 대본 03의 말
                    "문화와 산책", "문화와 산책으로", "문화와 산책을 즐기고 싶어", "문화와 산책을 즐길래",
                    "문화와 산책을 즐기고 싶어요"),
        "view": ("풍경", "뷰", "경치", "풍경 좋은 곳", "뷰 좋은 곳", "경치 좋은 곳", "자연"),
    },
    "companions": {
        "solo": ("혼자", "혼자 가요", "혼자 갈래", "나 혼자", "나 혼자 가요", "혼자서", "혼자요"),
        "friends": ("친구", "친구랑", "친구와", "친구랑 가요", "친구들이랑", "연인이랑", "친구 연인", "친구·연인",
                    "친구·연인과", "연인", "연인과",
                    # 확정 시연 대본 02의 말
                    "친구와 함께 갈래", "친구와 함께", "친구와 함께 가요", "친구와 함께 갈게", "친구랑 같이 갈래",
                    "친구랑 함께 갈래", "친구랑 갈래"),
        "family": ("가족", "가족이랑", "가족과", "가족이랑 같이", "가족이랑 가요", "가족끼리"),
    },
}
_KEY_SKIP: Dict[str, tuple] = {"mood": ("즉흥",)}  # 화면의 분위기 "즉흥"은 원장에 넣지 않는다(skip과 같다)
KEYS = tuple(_VALUES)
_TABLE: Dict[str, Dict[str, str]] = {
    key: {**{normalize(p): v for v, ps in values.items() for p in ps},
          **{normalize(p): "skip" for p in SKIP + _KEY_SKIP.get(key, ())}}
    for key, values in _VALUES.items()}


def match(norms: list, condition_key: Optional[str]) -> Optional[str]:
    """걸린 질문의 조건 키에 맞는 답 값 또는 None."""
    table = _TABLE.get(condition_key or "")
    if table is None:
        return None
    for n in norms:
        if n in table:
            return table[n]
    return None
