"""규칙 목록. 여기에 없는 말은 규칙이 아니다(남는 말이 있으면 LLM 자리로 간다).

목록의 문구는 normalize()를 거쳐 비교하므로 공백·문장부호 차이는 신경 쓰지 않아도 된다.
슬롯 키는 Fable 규칙표를 따른다: select_candidate{ranks}, revert{which}, more_details{what},
approve/reject/hold{proposal_id?}.
"""

import re
from typing import Dict, List, Optional, Tuple

from nlu import mode_phrases, place_names
from nlu import common_rules
from nlu.normalize import normalize
from schemas import IntentType


def _table(mapping: Dict[str, Tuple[IntentType, Dict[str, str]]]) -> Dict[str, Tuple[IntentType, Dict[str, str]]]:
    return {normalize(phrase): value for phrase, value in mapping.items()}


# --- 직전 질문에 묶는 짧은 답: 긍정·부정·보류 ------------------------------------------

YES = {normalize(p) for p in (
    "응", "네", "예", "좋아", "그래", "그래요", "오케이", "좋아요", "그걸로 해", "그걸로 해줘", "응 그렇게 해",
    "그렇게 해", "그렇게 해줘", "좋아 그 코스로 가자", "그걸로 확정해", "오케이 승인", "승인", "승인해",
    "그대로 진행해", "그대로 해줘", "확정해",
)}
NO = {normalize(p) for p in (
    "아니", "아니요", "싫어", "됐어", "아니 됐어", "그건 별로야", "이번 건 취소해", "싫어 다른 걸로",
    "그거 말고", "취소해", "거절",
)}
# 승인 질문(approve_proposal)이 걸려 있을 때만 승인인 "이 코스로" 출발 말(확정 시연 대본 07). 가리키는 것 없는 출발 말
# ("출발하자"·"출발해", nlu/drive.py GO_WHILE_ASKED)은 승인인지 출발인지 알 수 없어 되묻지만, 이 말은 지금 묻는 코스를
# 가리킨다. 질문이 없거나 다른 질문이면 규칙이 아니다(YES에 넣지 않는다: mode_switch의 "유지"가 되면 안 된다).
# 확정본이 없는 첫 코스 초안의 승인 질문일 때만 승인이다. 확정본이 있는 여행의 승인 질문(비 변경안, 확정 뒤 고친 안 등)에서는
# "이 코스"가 지금 일정일 수 있어 파이프라인이 되묻는다(app/pipeline.py _decision, M2 문맥에는 확정 버전이 없다).
# "이대로 출발해줘"·"이대로 출발하자"는 여기 넣지 않고 아래 APPROVE_AS_IS로 따로 둔다(더 좁게 쓴다).
# 승인 질문 중에는 nlu/drive.py GO_WHILE_ASKED가 되묻는다. "이 코스로 가자"는 replies.py의 긍정 조각이 이미 승인으로 읽는다.
APPROVE_COURSE = {normalize(p) for p in (
    "이 코스로 출발해줘", "이 코스로 출발해", "이 코스로 출발하자", "이 코스로 출발할게",
    "이 코스로 가줘", "이 코스로 안내해줘", "이 코스로 안내해",
    "승인하고 출발을 눌러 볼게요",  # 명세 시연 S7(LG_AI_Mate_음성_스크립트.md 2:06)
    # 같은 문장의 음성 인식 표기 변형(닫힌 문구, docs/iaynu/spec-phrase-variants.md)
    "승인하고 출발 눌러 볼게요", "승인하고 출발을 누를게요", "승인하고 출발 누를게요",
)}
# "확정할까요?" 뒤 "이대로" 출발 말(주인 결정 2026-12-21, YJ 시험, docs/iaynu/uiux-voice-changelog.md 5-1).
# 걸린 승인 질문(approve_proposal)이 있을 때만 승인 답으로 읽는다(nlu/understand.py). 승인으로 남는 것은 확정본이 없는
# 첫 코스 초안이고 열린 변경안이 그 하나뿐일 때뿐이다. 확정본이 있거나 다른 변경안이 같이 열려 있으면 "이대로"가 지금
# 일정일 수 있어 파이프라인이 되묻는다(app/pipeline.py _decision). 물음표가 붙으면 승인이 아니다. 닫힌 문구만 둔다
# (정규화 확장으로 늘리지 않는다). 승인 질문 없이 말한 "이대로 출발하자"는 규칙이 아니다.
APPROVE_AS_IS = {normalize(p) for p in (
    "이대로 출발하자", "이대로 출발해", "이대로 출발해줘", "이대로 출발할게", "이대로 가자", "이대로 가줘", "이대로 갈게",
    "좋아 이대로 출발하자", "좋아 이대로 출발해", "좋아 이대로 출발해줘", "좋아 이대로 가자",
    "응 이대로 출발하자", "응 이대로 가자", "네 이대로 출발해주세요", "네 이대로 가주세요",
)}
HOLD = {normalize(p) for p in (
    "나중에", "나중에 할게", "나중에 정할게", "잠깐만", "잠깐만 생각해 볼게", "일단 보류해줘", "보류",
    "보류해", "이거 잠깐 미뤄둬", "결정은 조금 있다 할게",
)}

# mode_switch("진행 중인 여행은 그대로 둘까요?")의 답. 긍정(YES)은 keep이다. 끝내는 답은 되돌릴 수 없으므로
# 분명한 말만 둔다("됐어"·"싫어"·"취소해" 같은 NO의 다른 말은 뜻이 갈려 되묻는다).
MODE_SWITCH_KEEP = {normalize(p) for p in ("유지", "유지해", "유지해줘", "그대로 둬", "그대로 둬줘", "그대로 두자")}
MODE_SWITCH_END = {normalize(p) for p in (
    "아니", "아니요", "끝내", "끝내줘", "끝낼게", "종료", "종료해", "종료해줘",
)}

# place_confirm("이 장소가 맞나요?")의 답: 승인이 아니라 answer{yes|no}다. 그 질문이 걸려 있을 때만 쓴다.
PLACE_YES = {normalize(p) for p in ("맞아", "맞아요", "응", "네", "예", "그래", "그래요", "그 장소야", "그 장소예요")}
PLACE_NO = {normalize(p) for p in ("아니야", "아니요", "아니", "아냐", "아니에요", "틀려", "틀려요")}

# rating("몇 점인가요?")의 답: 점수는 말한 숫자 그대로, 건너뛰기는 skip.
_RATING_WORDS = {"1": ("1", "한", "일"), "2": ("2", "두", "이"), "3": ("3", "세", "삼"), "4": ("4", "네", "사"),
                 "5": ("5", "다섯", "오")}
RATING_SCORE = {normalize(w + "점"): value for value, words in _RATING_WORDS.items() for w in words}
RATING_SKIP = {normalize(p) for p in (
    "건너뛰어", "건너뛰어줘", "넘어가", "넘어가줘", "그냥 넘어가", "그냥 건너뛰어", "패스", "스킵", "스킵해",
)}

# 시각 질문(arrive_by·return_by)의 "시간은 상관없어요": 값 없이 제한 없음(unlimited)으로 저장한다.
TIME_FREE = {normalize(p) for p in (
    "상관없어", "상관없어요", "상관 없어", "아무 때나", "아무때나", "아무 때나 괜찮아", "아무 때나 돼",
    "시간은 괜찮아", "시간은 상관없어", "시간 상관없어", "시간 제한 없어", "시간 제한 없어요", "시간 안 정해",
    "시간은 안 정했어", "정해진 시간 없어", "언제든", "언제든 괜찮아", "언제든 돼", "따로 없어",
    "제한 없어", "제한 없어요", "시간 제한 없음",
    "내일 아무 때나",  # 귀가 시각 보기 [내일 아무 때나](unlimited) 글자 그대로
    # 말 범위 측정(2026-12-21)에서 놓친 "시각 없음" 답(시각 질문이 걸려 있을 때만 본다)
    "아무 때나 와도 돼", "그냥 아무 때나 와도 돼", "그냥 아무 때나", "상관없고 아무 때나", "그냥 상관없고 아무 때나",
    "시간은 따로 없어", "시간 따로 없어", "도착 시간은 안 정했어", "시간은 상관없어", "시간은 아무 때나",
    "늦어도 돼", "늦어도 돼요", "늦어도 괜찮아", "늦어도 상관없어",  # 음성 점검 2차(2026-12-22)
)}

# 시각이 애매할 때 서버가 되묻는 "오전 3시요, 오후 3시요?"(보기 2개)에 대한 한마디 답.
# 단어 + 꼬리 전체가 발화와 같을 때만 맞는다. 어느 보기인지는 걸린 질문의 choices에서 고른다.
_MERIDIEM_TAILS = ("", "이요", "으로", "로", "으로 해줘", "로 해줘", "으로 해", "로 해", "으로 할게", "로 할게", "할게", "이야")


def _meridiem_words(*words: str):
    return {normalize(w + tail) for w in words for tail in _MERIDIEM_TAILS}


ANSWER_AM = _meridiem_words("오전", "아침", "새벽")
ANSWER_PM = _meridiem_words("오후", "낮", "저녁", "밤")
# 보기가 [정오(12:00), 자정(00:00)]인 12시 질문
ANSWER_NOON = _meridiem_words("정오", "낮", "오후")
ANSWER_MIDNIGHT = _meridiem_words("자정", "밤", "오전")

# --- 제어: 직전 질문과 무관한 고정 문구 ----------------------------------------------

# 코스 상태 묻기(ask_status what=itinerary): 전체 일치하는 닫힌 말만. 다른 뜻이 섞일 수 있는 말은 넣지 않는다(LLM 몫).
STATUS_ITINERARY_PHRASES = (
    "얼마나 남았어", "얼마나 남았어요", "얼마나 남았지", "몇 시에 도착해", "몇 시에 도착해요", "몇 시에 도착하지",
    "언제 도착해", "언제 도착해요", "언제 도착하지", "다음은 어디야", "다음은 어디예요", "다음 어디야",
    "다음 목적지는 어디야", "다음 목적지는 어디예요", "귀가 몇 시야", "귀가는 몇 시야", "귀가는 몇 시예요",
    "몇 시에 집에 도착해", "몇 시에 집에 도착해요", "집에 몇 시에 도착해", "집에 몇 시에 도착해요",
)

CONTROLS = _table({    # start_travel
    "여행 모드": (IntentType.START_TRAVEL, {}),
    "여행 모드 켜줘": (IntentType.START_TRAVEL, {}),
    "여행 모드 시작": (IntentType.START_TRAVEL, {}),
    "여행 모드 시작해": (IntentType.START_TRAVEL, {}),
    "나들이 모드 시작해": (IntentType.START_TRAVEL, {}),
    "여행 모드로 바꿔줘": (IntentType.START_TRAVEL, {}),
    "여행 모드로": (IntentType.START_TRAVEL, {}),
    "여행 모드로 바꿔": (IntentType.START_TRAVEL, {}),
    "여행 모드 들어갈게": (IntentType.START_TRAVEL, {}),
    "오늘 나들이 계획 좀 짜자": (IntentType.START_TRAVEL, {}),
    # set_mode: 모드를 나가는 말(여행을 끝내는 말이 아니다). 여행 모드로 들어가는 말은 위의 start_travel이다.
    "일상 모드": (IntentType.SET_MODE, {"mode": "daily"}),
    "일상 모드로": (IntentType.SET_MODE, {"mode": "daily"}),
    "일상 모드 켜줘": (IntentType.SET_MODE, {"mode": "daily"}),
    "일상 모드로 바꿔줘": (IntentType.SET_MODE, {"mode": "daily"}),
    "일상 모드로 바꿔": (IntentType.SET_MODE, {"mode": "daily"}),
    "여행 모드 꺼줘": (IntentType.SET_MODE, {"mode": "daily"}),
    "여행 모드 꺼": (IntentType.SET_MODE, {"mode": "daily"}),
    "케어 모드": (IntentType.SET_MODE, {"mode": "care"}),
    "케어 모드로": (IntentType.SET_MODE, {"mode": "care"}),
    "케어 모드 켜줘": (IntentType.SET_MODE, {"mode": "care"}),
    "케어 모드로 바꿔줘": (IntentType.SET_MODE, {"mode": "care"}),
    "케어 모드로 바꿔": (IntentType.SET_MODE, {"mode": "care"}),
    "케어 모드 해줘": (IntentType.SET_MODE, {"mode": "care"}),
    "케어 모드로 전환해": (IntentType.SET_MODE, {"mode": "care"}),
    "케어 모드 시작해": (IntentType.SET_MODE, {"mode": "care"}),
    "케어 모드 전환해": (IntentType.SET_MODE, {"mode": "care"}),
    "돌봄 모드": (IntentType.SET_MODE, {"mode": "care"}),
    "돌봄 모드로": (IntentType.SET_MODE, {"mode": "care"}),
    "돌봄 모드 켜줘": (IntentType.SET_MODE, {"mode": "care"}),
    "돌봄 모드로 바꿔줘": (IntentType.SET_MODE, {"mode": "care"}),
    "돌봄 모드로 바꿔": (IntentType.SET_MODE, {"mode": "care"}),
    "돌봄 모드 해줘": (IntentType.SET_MODE, {"mode": "care"}),
    "돌봄 모드로 전환해": (IntentType.SET_MODE, {"mode": "care"}),
    "돌봄 모드 시작해": (IntentType.SET_MODE, {"mode": "care"}),
    "돌봄 모드 전환해": (IntentType.SET_MODE, {"mode": "care"}),
    "일상 모드로 돌아가줘": (IntentType.SET_MODE, {"mode": "daily"}),
    "일상 모드로 돌아가": (IntentType.SET_MODE, {"mode": "daily"}),
    "일상 모드로 전환해": (IntentType.SET_MODE, {"mode": "daily"}),
    "일상 모드 해줘": (IntentType.SET_MODE, {"mode": "daily"}),
    # stop_suggestions
    "추천 그만": (IntentType.STOP_SUGGESTIONS, {}),
    "추천 그만해": (IntentType.STOP_SUGGESTIONS, {}),
    "추천 그만해줘": (IntentType.STOP_SUGGESTIONS, {}),
    "이제 추천 안 해도 돼": (IntentType.STOP_SUGGESTIONS, {}),
    "추천은 그만 말해": (IntentType.STOP_SUGGESTIONS, {}),
    "그만 추천해": (IntentType.STOP_SUGGESTIONS, {}),
    # revert
    "아까 코스로": (IntentType.REVERT, {"which": "previous"}),
    "아까 거로 되돌려줘": (IntentType.REVERT, {"which": "previous"}),
    "방금 전 일정으로 돌아가": (IntentType.REVERT, {"which": "previous"}),
    "이전 코스 다시 해줘": (IntentType.REVERT, {"which": "previous"}),
    # 말 범위 측정(2026-12-21)에서 놓친 되돌리기 말(되돌리기도 새 안이라 승인이 다시 필요하다)
    "아까 코스로 되돌려줘": (IntentType.REVERT, {"which": "previous"}),
    "아까 코스로 돌려줘": (IntentType.REVERT, {"which": "previous"}),
    "이전 코스로 되돌려줘": (IntentType.REVERT, {"which": "previous"}),
    "그 전 코스로 되돌려줘": (IntentType.REVERT, {"which": "previous"}),
    "전에 짠 거로 돌아가자": (IntentType.REVERT, {"which": "previous"}),
    "처음 짠 코스로 바꿔": (IntentType.REVERT, {"which": "first"}),
    "처음 코스로": (IntentType.REVERT, {"which": "first"}),
    # more_details
    "나머지도 들려줘": (IntentType.MORE_DETAILS, {"what": "rest"}),
    "나머지도 알려줘": (IntentType.MORE_DETAILS, {"what": "rest"}),
    "나머지 목록 읽어줘": (IntentType.MORE_DETAILS, {"what": "rest"}),
    "다른 후보도 더 말해줘": (IntentType.MORE_DETAILS, {"what": "rest"}),
    "그 밖에 뭐 있는지 다 알려줘": (IntentType.MORE_DETAILS, {"what": "rest"}),
    "더 자세히 말해줘": (IntentType.MORE_DETAILS, {"what": "detail"}),
    # end_trip (끝내는 말만. "이제 집에 갈게"·"오늘은 여기까지 하자"는 확신이 낮아 규칙에 두지 않는다: LLM 연결 뒤 종료 확인 질문)
    "여행 끝내줘": (IntentType.END_TRIP, {}),
    "여행 끝낼게": (IntentType.END_TRIP, {}),
    "나들이 종료해": (IntentType.END_TRIP, {}),
    # "여행 끝내줘"와 같은 뜻의 말투(주인 결정 12/21). "여행"·"나들이"를 꼭 붙인 닫힌 말만 받는다. 대상 없는 "끝내자"·"다 끝내자"·
    # "이 얘기는 끝내자"·"비 오면 끝내자"는 무엇을 끝내는지 모르니 넣지 않는다(LLM이 종료로 읽어도 확신도 상한 0.8이라 종료 재확인 질문).
    # 규칙 확신도는 1.0이라 "여행 끝내줘"와 같은 종료 절차(pipeline._end: 끼어들기면 재확인, 아니면 종료)를 탄다.
    **{f"{prefix}{trip} {verb}": (IntentType.END_TRIP, {})
       for prefix in ("", "이제 ")
       for trip in ("여행", "나들이")
       for verb in ("끝내자", "끝낼래", "끝내", "끝낼게", "끝내줘", "종료하자", "종료해", "종료해줘", "종료할게", "종료할래",
                    "마치자", "마칠게", "마칠래", "그만하자", "그만할래", "그만할게")},
})
CONTROLS.update(_table({phrase: (IntentType.ASK_STATUS, {"what": "itinerary"}) for phrase in STATUS_ITINERARY_PHRASES}))
# request_rest(쉬기·커피, 규칙 놓침 4단계 2026-12-21). CONTROLS와 달리 걸린 질문의 답을 먼저 보고 나서 본다
# (nlu/understand.py _rest. 준비 질문 "어떤 분위기?"의 "쉬고 싶어"는 relaxed다). app/rest.py가 확정 코스가 있고 열린 변경안이
# 없을 때만 카페 변경안을 계산해 승인 질문으로 묻는다(그 밖에는 "지금은 할 수 없어요"). 바로 바뀌는 것은 없다.
# 화장실·식당·"카페에 들르자"(열린 카페 안의 재확인, nlu/spec_phrases.py VISIT)는 넣지 않는다: 이 흐름은 카페만 찾는다
REST = _table({
    **{f"{prefix}휴게소{particle} {verb}": (IntentType.REQUEST_REST, {"place": "휴게소"})
       for prefix in ("", "가는 길에 ", "근처 ")
       for particle in ("", "에", " 좀")
       for verb in ("들러 줘", "들러줘", "들러 주세요", "들르자", "들렀다 가자")},
    **{f"{head}{verb}": (IntentType.REQUEST_REST, {})
       for head in ("", "좀 ", "잠깐 ", "잠깐 좀 ", "우리 좀 ", "우리 잠깐 ")
       for verb in ("쉬고 싶어", "쉬고 싶다", "쉬었다 가자", "쉬었다 갈래", "쉬어 가자", "쉬어 갈래", "쉬자", "쉬고 가자",
                    "휴식 할래", "휴식하자", "휴식 좀 할래", "휴식 좀 하자")},
    # 음성 점검 2차(2026-12-22): 화장실·가는 길 휴게소도 휴게소 찾기다(확인된 휴게소가 없으면 서버가 그렇게 말한다)
    **{phrase: (IntentType.REQUEST_REST, {"place": "휴게소"}) for phrase in (
        "가는 길에 휴게소", "가는 길에 휴게소 들르고 싶어", "화장실 가고 싶어", "화장실 들르고 싶어", "화장실 갈래", "화장실 가자",
        "화장실 좀 가고 싶어", "화장실 좀 들르자")},
    "쉬는 시간 좀 줘": (IntentType.REQUEST_REST, {}),
    "쉬는 시간 줘": (IntentType.REQUEST_REST, {}),
    "다리 아파 좀 앉자": (IntentType.REQUEST_REST, {}),
    "다리 아파 좀 쉬자": (IntentType.REQUEST_REST, {}),
    **{phrase: (IntentType.REQUEST_REST, {"place": "카페"}) for phrase in (
        "커피 마시고 싶어", "커피 마시고 싶다", "커피 한 잔 하고 싶어", "커피 한잔 하고 싶어", "커피 한 잔 마시고 싶어",
        "커피 한 잔 하자", "커피 한잔 하자", "커피 마시자", "커피 마시러 가자", "근처 카페 찾아줘", "카페 찾아줘",
        "가까운 카페 찾아줘", "쉬면서 커피 마실 곳 하나", "커피 마실 데 찾아줘", "커피 마실 곳 찾아줘")},
})
for _phrase, _rule in mode_phrases.PHRASES.items():  # 서버 ⑤: 모드 전환 닫힌 문구(기존 항목이 먼저)
    CONTROLS.setdefault(_phrase, _rule)
for _phrase, _rule in common_rules.PHRASES.items():  # 흔한 문장의 닫힌 규칙(rules-more)
    CONTROLS.setdefault(_phrase, _rule)
HOLD.update(normalize(p) for p in common_rules.HOLD_EXTRA)

# --- 번호 선택 ---------------------------------------------------------------------

_ORDINALS = {"첫": 1, "한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9}
_PARTICLE = r"(?:가|이|로|으로|를|을|은|는|도)?"
_TAIL = r"(?:거|것|곳|코스)?" + _PARTICLE + r"(?:해줘|해|골라|골라줘|좋아|선택|선택해|할래|로해줘|으로해줘|짜줘|코스짜줘)?"
_RANK = re.compile(
    r"^(?:(?P<ord>첫|한|두|세|네|다섯|여섯|일곱|여덟|아홉)번째|(?P<num>[1-9])번)" + _TAIL + r"$"
)


# 번호 없이 "코스 만들어 줘": 서버가 골라 둔 코스 후보(RecommendResponse.course_pick, 계약 1.5.3)로 번호 선택과 같은
# 연산(select_candidate → 코스 초안)을 한다. 화면의 [코스 만들기]가 같은 ID로 POST /v1/itineraries를 부른다.
COURSE_PICK = {normalize(p) for p in (
    "코스 만들어 줘", "코스 만들어 주세요", "코스 짜 줘", "코스 짜 주세요", "알아서 코스 짜 줘", "알아서 코스 만들어 줘",
    "바로 코스 만들어 줘",
    # 버튼 [맞춤 코스 만들기]와 같은 말(코스 추천 구간 말 점검 2026-12-22): 같은 연산이다
    "맞춤 코스 만들어 줘", "맞춤 코스 만들어 주세요", "맞춤 코스 짜 줘", "맞춤 코스 짜 주세요",
)}


def match_rank(norm: str) -> Optional[int]:
    """"2번", "두 번째 거로 해줘" 같은 번호 선택. 꼬리 문구까지 모두 닫힌 목록과 맞을 때만 번호를 돌려준다."""
    m = _RANK.match(norm)
    if not m:
        return None
    return _ORDINALS[m.group("ord")] if m.group("ord") else int(m.group("num"))


# --- 여러 곳 고르기(이름·번호) -------------------------------------------------------
# "월정교랑 대릉원으로 코스 짜줘", "1번이랑 3번 골라줘", "1번이랑 월정교 담아줘". 고를 것(장소 이름이나 번호)을
# 잇는 말로 이어 말하고 선택 동사로 끝나는 문장 전체만 맞는다. 장소 이름은 별칭 표(nlu/place_names.py)에 있는 말만
# 알아본다. 이름이 지금 목록에 있는지는 서버가 본다(없으면 아무 곳도 고르지 않는다). "가자"는 목적지 말이라 넣지 않는다.

_PICK_ITEM = re.compile(r"(?:%s|%s)" % (place_names.RANK_WORD, "|".join(re.escape(k) for k in place_names.KNOWN)))
_PICK_JOIN = re.compile(r"(?:이랑|랑|하고|그리고|과|와)?")
_PICK_TAIL = r"(?:(?:으로|로|을|를)?고를게|(?:을|를)?골라줘|(?:으로|로)해줘|(?:으로|로)?코스짜줘|(?:을|를|도)?담아줘|(?:으로|로)갈래)"
_PICK = re.compile(r"^(?P<items>.+?)" + _PICK_TAIL + r"$")


def match_pick(norm: str) -> Optional[List[str]]:
    """고른 것들(말한 순서, 정규화한 글자: "월정교", "1번"). 이 모양의 문장이 아니면 None."""
    m = _PICK.match(norm)
    if not m:
        return None
    items, pos, text = [], 0, m.group("items")
    while pos < len(text):
        item = _PICK_ITEM.match(text, pos)
        if item is None:
            return None
        items.append(item.group(0))
        pos = _PICK_JOIN.match(text, item.end()).end()
        if pos == len(text) and pos != item.end():
            return None  # 잇는 말로 끝났다("월정교랑 골라줘")
    return items or None
