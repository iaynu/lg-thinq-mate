"""화면 동작(ui_action) 닫힌 문구(서버 ⑥). 발화 전체가 목록과 같을 때만 규칙이다. 부정·물음·섞인 말은 규칙이 아니다.

처리는 app/screen.py: 동작이 observed.ui_actions 안에 있을 때만 TurnReply.ui_action으로 화면에 넘긴다(서버 상태는 그대로).
"""

import re
from typing import Dict, Optional, Tuple

from nlu.normalize import normalize

_PHRASES = {
    "show_current_location": ("내 위치 보여줘", "현재 위치 보여줘", "지금 위치 보여줘", "내 위치 보여 줘", "내 위치 알려줘"),
    "show_overview": ("전체 코스 보여줘", "전체 일정 보여줘", "코스 전체 보여줘", "전체 코스 보여 줘"),
    "pause_guidance": ("안내 멈춰", "안내 멈춰줘", "안내 잠깐 멈춰", "안내 잠시 멈춰", "안내 잠깐 멈춰줘", "길 안내 멈춰"),
    "resume_guidance": ("안내 다시 시작", "안내 다시 시작해", "안내 다시 시작해줘", "길 안내 다시 시작해", "안내 다시 켜줘", "안내 계속해", "안내 계속해줘"),
    # UI(1216)에는 [그 외 장소 보기] 버튼이 없고 탭 [전체 / 영상 찜 / 맞춤 추천]이 있다: "그 외 장소"는 [전체] 탭이다.
    # "그 외 장소들로 가자"는 "…로 가자"(주행 규칙)보다 먼저 여기서 잡힌다(understand_rules가 화면 동작을 먼저 본다).
    "show_all_places": ("후보 전체 보여줘", "후보 목록 전체 보여줘", "목록 전체 보여줘", "후보 전부 보여줘",
                        "그 외 장소들로 가자", "그 외 장소 보여줘", "전체 장소 보여줘"),
    "show_recommended": ("추천 화면으로 돌아가", "추천 화면으로 돌아가줘", "추천 화면으로 가줘", "추천 화면으로",
                         "맞춤 추천 보여줘", "맞춤 추천 탭 보여줘", "맞춤 추천으로"),  # 탭 [맞춤 추천]
    "next_recommendation": ("다음 추천 보여줘", "다른 추천 보여줘", "다음 추천", "다른 추천 보여 줘", "다른 추천도 볼래", "다른 추천 볼래"),
    "prev_recommendation": ("이전 추천 보여줘", "이전 추천", "앞에 추천 다시 보여줘", "앞의 추천 보여줘"),
    "show_map": ("지도 보여줘", "지도 열어줘", "지도 보여 줘", "지도 열어",
                 # 코스 추천 구간 말 점검(2026-12-22, docs/iaynu/course-voice-audit.md): 화면만 바뀌는 지도 열기 말투
                 "코스 지도 보여줘", "코스 지도로 보여줘", "지도 띄워줘", "지도 켜줘"),
    "mute_voice": ("소리 꺼", "소리 꺼줘", "음성 안내 꺼", "음성 안내 꺼줘", "안내 소리 꺼줘", "소리 좀 꺼줘", "음성 꺼줘"),
    "unmute_voice": ("소리 켜", "소리 켜줘", "음성 안내 켜줘", "음성 안내 다시 켜줘", "안내 소리 켜줘"),
}
TABLE: Dict[str, str] = {normalize(p): action for action, phrases in _PHRASES.items() for p in phrases}

# "목록에서 카페 찾아줘": 받은 목록 안의 검색어. 검색어는 말한 글자 그대로 넘긴다(화면이 글자로만 쓴다).
_SEARCH = re.compile(r"^\s*(?:받은\s*)?목록에서\s+(?P<q>[^?？!！.,]{1,20}?)\s*(?:찾아\s*줘|찾아\s*봐|찾아\s*봐줘|검색해\s*줘)\s*$")


def match(text: str, norms: list) -> Optional[Tuple[str, dict]]:
    """(의도 슬롯 action, 슬롯) 또는 None."""
    for n in norms:
        if n in TABLE:
            return TABLE[n], {"action": TABLE[n]}
    found = _SEARCH.match(text)
    if found and found.group("q").strip():
        return "search_places", {"action": "search_places", "text": found.group("q").strip()}
    return None
