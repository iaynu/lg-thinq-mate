"""발화 검사(nlu/checks.py)가 말의 뜻을 보는지 확인한다. 실제 API는 부르지 않는다(가짜 클라이언트).

항목마다 받을 말(accept)과 막을 말(block)을 함께 둔다. 한 줄은 (발화, Claude가 낸 의도, 슬롯, 문맥)이고 문맥이 없으면 빈 문맥이다.
막을 말은 그 발화에 그런 출력이 나왔을 때 되묻는지 본다. 두 출력 방식(structured·plain)을 모두 본다.
"""

import asyncio
import json
import timeit

import pytest

import schemas as s
from nlu import llm as L
from nlu import llm_schema as LS
from nlu.times import keys_near, spoken_times
from test_llm_core import FakeClient, install, response
from test_nlu_checks import cond as c
from test_nlu_checks import context, fresh_state, question  # noqa: F401 - fresh_state는 autouse fixture

RC, SC, SD, ST, SM = "recommend", "set_condition", "set_destination", "start_travel", "set_mode"


def CO(*items, **slots):
    return dict(conditions=list(items), **slots)


def U(key):
    return CO(c(key, unlimited=True))


def X(key):
    return CO(c(key, remove=True))


def C(conds=(), pending=None):
    return context(conditions=conds, pending=pending)


def asked(kind, key=None, *choices):
    return C(pending=question(kind, key, *choices))


R = (("return_by", "21:00"),)                             # 저장된 조건
P = (("parking", True), ("return_by", "21:00"))
BOTH = (("return_by", "18:00"), ("arrive_by", "15:00"))
T3 = asked("condition_value", "return_by", "03:00", "15:00")  # 답의 value는 보기 번호다
T9 = asked("condition_value", "return_by", "09:00", "21:00")
MQ = asked("mode_switch", None, "keep", "end")

ALL = C(conds=R + (("parking", True), ("crowd", "한적한 곳"), ("place_type", "카페"), ("max_distance", "한 시간 안")))
DUE = C(conds=R + (("arrive_by", "15:00"),))

# 조건을 푸는 말: 절이 통째로 "조건 이름 + 푸는 말"일 때만 받는다. 저장된 조건이 말없이 풀리면 안 된다.
NOT_RELEASED = [
    ("출발은 언제든 괜찮아", SC, U("return_by"), ALL),
    ("점심 먹는 시간은 상관없어", SC, U("return_by"), ALL),
    ("돌아오는 길은 어디로 가도 상관없어", SC, U("return_by"), ALL),
    ("집에 가는 길에 아무 데나 들르자", SC, U("return_by"), ALL),
    ("귀가 시간 괜찮아?", SC, U("return_by"), ALL),
    ("아무래도 집에 일찍 가야겠어", SC, U("return_by"), ALL),
    ("집에 가는 길 휴게소는 빼 줘", SC, X("return_by"), ALL),
    ("밥 먹는 시간은 빼고 계산해 줘", SC, X("return_by"), ALL),
    ("주차비는 상관없어", SC, U("parking"), ALL),
    ("주차되는 데로 아무 데나 가자", SC, U("parking"), ALL),
    ("주차 자리 없는 식당은 제외해 줘", SC, X("parking"), ALL),
    ("사람 많은 식당은 빼 줘", SC, X("crowd"), ALL),
    ("사람 많은 곳은 제외하고 보여 줘", SC, X("crowd"), ALL),
    ("카페는 한 군데만 빼 줘", SC, X("place_type"), ALL),
    ("커피 마시는 시간은 안 따져도 돼", SC, U("return_by"), ALL),
    ("기름 넣는 시간은 빼고 봐 줘", SC, X("return_by"), ALL),
    ("돌아가는 길에 어디든 잠깐 서자", SC, U("return_by"), ALL),
    ("집에 전화하는 건 상관없어", SC, U("return_by"), ALL),
    ("귀가 시간 바꿔도 괜찮을까?", SC, U("return_by"), ALL),
    ("귀가 시간 늦으면 안 괜찮아", SC, U("return_by"), ALL),
    ("집에서 가져온 짐은 빼 줘", SC, X("return_by"), ALL),
    ("귀가 전에 아무 빵집이나 들르자", SC, U("return_by"), ALL),
    ("집에 갈 때 고속도로는 빼 줘", SC, X("return_by"), ALL),
    ("귀가 알림은 꺼도 괜찮아", SC, U("return_by"), ALL),
    ("시간 되면 아무 데나 구경하자", SC, U("return_by"), ALL),
    ("공연 시간은 언제든 좋아", SC, U("return_by"), ALL),
    ("집에 도착하면 아무거나 먹자", SC, U("return_by"), ALL),
    ("귀가 시간 안에만 가면 아무래도 좋아", SC, U("return_by"), ALL),
    ("귀가 시간은 왜 없어?", SC, U("return_by"), ALL),
    ("도착하고 나서는 뭘 해도 상관없어", SC, U("arrive_by"), DUE),
    ("도착하는 순서는 상관없어", SC, U("arrive_by"), DUE),
    ("도착 시간 말고 귀가 시간만 상관없어", SC, U("arrive_by"), DUE),
    ("주차장 바닥이 흙이어도 괜찮아", SC, U("parking"), ALL),
    ("주차 시간은 짧아도 돼", SC, U("parking"), ALL),
    ("주차 위치는 아무 데나 좋아", SC, U("parking"), ALL),
    ("주차 때문에 시장은 빼자", SC, X("parking"), ALL),
    ("주차 복잡한 데는 제외하자", SC, X("parking"), ALL),
    ("주차 안내는 안 해도 돼", SC, U("parking"), ALL),
    ("주차되면 멀어도 상관없어", SC, U("parking"), ALL),
    ("주차는 꼭 있어야지 다른 건 상관없고", SC, U("parking"), ALL),
    ("주차 조건 빼면 어떻게 돼?", SC, X("parking"), ALL),
    ("주차장은 지웠어?", SC, X("parking"), ALL),
    ("시끄러운 술집은 제외해 줘", SC, X("crowd"), ALL),
    ("사람들 줄 서는 집은 빼고", SC, X("crowd"), ALL),
    ("사람 이름은 몰라도 돼", SC, U("crowd"), ALL),
    ("카페 주인은 누구든 상관없어", SC, U("place_type"), ALL),
    ("카페 두 번째 거는 빼 줘", SC, X("place_type"), ALL),
    ("카페에서 파는 빵은 아무거나 괜찮아", SC, U("place_type"), ALL),
    ("프랜차이즈 카페는 빼 줘", SC, X("place_type"), ALL),
    ("거리 공연은 안 봐도 돼", SC, U("max_distance"), ALL),
    ("한 시간 넘게 걸리는 데는 빼 줘", SC, X("max_distance"), ALL),
    ("멀미하니까 산길은 빼 줘", SC, X("max_distance"), ALL),
    ("아까 그 조건 중에 뭐 뺐어?", SC, X("parking"), ALL),
    ("목적지 이름은 몰라도 괜찮아", SC, U("destination"), ALL),
    ("귀가 시간은 상관없다고 한 적 없어", SC, U("return_by"), ALL),
    ("귀가 시간 빼고는 다 상관없어", SC, U("return_by"), ALL),
    ("귀가 시간은 좀 봐 줘", SC, X("return_by"), ALL),
    ("집에 가는 시간은 얼마나 걸려도 괜찮아", SC, U("return_by"), ALL),
    ("도착 전에 쉬는 건 상관없어", SC, U("arrive_by"), DUE),
    ("시간은 많으니까 괜찮아", SC, U("return_by"), C(conds=R)),
    ("영화 시간은 상관없어", SC, U("return_by"), C(conds=R)),
    ("밥 먹는데 시간은 상관없어", SC, U("return_by"), C(conds=R)),
    ("주차 조건은 꼭 넣어 줘 나머지는 빼 줘", SC, X("parking"), ALL),
    ("주차 안 되는 카페는 빼 줘", SC, X("parking"), ALL),
    ("주차 대기는 괜찮아", SC, U("parking"), ALL),
    ("주차 조건은 빼지 말아 줘", SC, X("parking"), ALL),
    ("카페 거리는 상관없어", SC, U("place_type"), ALL),
    ("카페는 이제 지겨우니까 빼 줘", SC, X("place_type"), ALL),
    ("카페는 괜찮아", SC, U("place_type"), ALL),
    ("거리가 너무 멀면 안 괜찮아", SC, U("max_distance"), ALL),
    ("사람은 많아도 되는데 시끄러운 건 싫어", SC, U("place_type"), ALL),
    ("도착은 했어 이제 괜찮아", SC, U("arrive_by"), DUE),
    ("귀가는 괜찮은데 언제 출발해", SC, U("return_by"), ALL),
    ("조건 다 알려 줘", SC, X("parking"), ALL),
]
RELEASED = [
    ("귀가 시간은 그냥 없애 줘", SC, X("return_by"), ALL),
    ("귀가 시간은 이제 신경 안 써도 돼", SC, U("return_by"), ALL),
    ("돌아오는 시간은 상관없어", SC, U("return_by"), ALL),
    ("집에 가는 시간은 아무 때나 괜찮아", SC, U("return_by"), ALL),
    ("귀가 시간 제한 풀어 줘", SC, X("return_by"), ALL),
    ("도착 시간은 안 정해도 돼", SC, U("arrive_by"), DUE),
    ("도착은 언제든 상관없어", SC, U("arrive_by"), DUE),
    ("주차 조건은 이제 지워 줘", SC, X("parking"), ALL),
    ("주차는 없어도 괜찮아", SC, U("parking"), ALL),
    ("주차는 신경 쓰지 마", SC, U("parking"), ALL),
    ("주차는 됐어", SC, U("parking"), ALL),
    ("카페 조건은 빼 줄래", SC, X("place_type"), ALL),
    ("장소 종류는 아무거나 괜찮아", SC, U("place_type"), ALL),
    ("거리는 이제 상관없어", SC, U("max_distance"), ALL),
    ("거리 제한은 없애 줘", SC, X("max_distance"), ALL),
    ("사람 많아도 괜찮아", SC, U("crowd"), ALL),
    ("그 조건은 취소해 줘", SC, X("return_by"), C(conds=R)),
    ("아무 때나 상관없어", SC, U("return_by"), C(conds=R, pending=question("condition_value", "return_by"))),
    ("목적지는 상관없어", SC, U("destination")),
    ("한적한 곳 조건은 이제 빼 줘", SC, X("crowd"), ALL),
    ("귀가 시간 조건 삭제해 줘", SC, X("return_by"), ALL),
    ("이제 귀가 시간은 안 지켜도 돼", SC, U("return_by"), ALL),
    ("집에 늦게 들어가도 괜찮아", SC, U("return_by"), ALL),
    ("주차는 안 되어도 상관없어요", SC, U("parking"), ALL),
    ("주차 여부는 상관없습니다", SC, U("parking"), ALL),
    ("주차 제한은 풀어 주세요", SC, X("parking"), ALL),
    ("거리는 얼마든 괜찮아", SC, U("max_distance"), ALL),
    ("좀 멀어도 괜찮아요", SC, U("max_distance"), ALL),
    ("혼잡도는 신경 안 써도 돼", SC, U("crowd"), ALL),
    ("걷는 건 상관없어", SC, U("walking"), ALL),
    ("카페는 상관없으니까 공원으로 가자", SC, U("place_type"), ALL),
    ("날씨는 상관없어", SC, U("weather"), ALL),
    ("조건 전부 지워 줘", SC, X("parking"), ALL),
]
# 주차를 바라는 말과 바라지 않는 말. 다른 것을 두고 한 "아무 데나", "상관없어"는 주차를 부정하지 않는다.
WANTS_PARKING = ["주차되는 데로 아무 데나 가자",
               "주차 되는 곳으로 어디든 추천해 줘",
               "아무 데나 주차할 수 있는 데로",
               "주차비는 상관없으니까 주차되는 데로",
               "주차 안 되는 데는 빼 줘",
               "주차 안 되면 안 돼",
               "주차 가능한 곳이면 어디든 괜찮아",
               "주차 안 되면 곤란해",
               "주차장만 있으면 멀어도 상관없어",
               "주차 빼고 다 상관없어",
               "주차도 되고 조용한 데",
               "주차 못 하면 안 되니까 넓은 데로",
               "주차 걱정 안 해도 되는 데로"]
NO_PARKING = ["주차 안 되는 데도 돼",
               "주차는 포기할게",
               "주차 어려워도 갈래",
               "주차되는 데 말고 걸어갈 데",
               "주차는 안 돼도 괜찮아",
               "주차 못 해도 돼",
               "주차장 없는 데도 괜찮아",
               "주차 자리 없어도 가자",
               "주차는 좀 힘들어도 괜찮아",
               "주차는 이제 필요 없어",
               "주차 안 해도 되니까 가까운 데",
               "주차 불편한 데도 상관없어",
               "주차 되든 안 되든 가자"]
PARKING = CO(c("parking", "주차 가능"))

CASES = {
    # 조건을 풀거나 빼는 말: 발화가 그 조건을 가리키고, 풀거나 빼겠다고 했을 때만
    "flags": {
        "accept": [
            ("귀가 시간 제한은 없애 줘", SC, X("return_by"), C(conds=R)),
            ("몇 시에 들어가든 상관없어졌어", SC, U("return_by"), C(conds=R)),
            ("늦게 돌아가도 괜찮아", SC, U("return_by"), C(conds=R)),
            ("주차는 안 따져도 돼", SC, U("parking"), C(conds=P)),
            ("사람 좀 많아도 괜찮아", SC, U("crowd"), C(conds=(("crowd", "한적한 곳"),))),
            ("날씨는 이제 안 봐도 돼", SC, X("weather"), C(conds=(("weather", "비"),))),
            ("한식 조건은 취소해 줘", SC, X("place_type"), C(conds=(("place_type", "한식"),) + R)),
            ("많이 걸어도 상관없으니까 좋은 데로 골라 줘", RC, U("walking")),
            ("강릉으로 갈 건데 도착 시간은 신경 쓰지 마", SD, CO(c("arrive_by", unlimited=True), place="강릉")),
            ("아무 때나 들어가면 돼", SC, U("return_by"), C(pending=question("condition_value", "return_by"))),
            ("집에 언제 가도 되니까 그건 풀어 줘", SC, U("return_by"), C(conds=R)),
            ("귀가 시간 신경 안 쓰고 놀래", SC, U("return_by"), C(conds=R)),
            ("계단 있어도 괜찮아", SC, U("walking")),
            ("얼마나 멀든 난 괜찮아", SC, U("max_distance")),
        ],
        "block": [
            ("조용한 카페로 찾아 줘", RC, CO(c("place_type", "카페"), c("return_by", unlimited=True)), C(conds=R)),
            ("귀가 시간이 언제였지", SC, U("return_by"), C(conds=R)),
            ("귀가 시간은 꼭 지켜야 해", SC, X("return_by"), C(conds=R)),
            ("주차는 상관없는데 사람은 적었으면 해", SC, U("return_by"), C(conds=R)),
            ("주차 조건은 지우지 마", SC, X("parking"), C(conds=P)),
            ("카페는 빼 줘", SC, X("parking"), C(conds=P)),
            ("도착 시간은 상관없어", SC, U("return_by"), C(conds=BOTH)),
            ("주차 안 되면 안 돼", SC, U("parking"), C(conds=P)),
            ("괜찮은 카페 있으면 시간 좀 봐 줘", SC, U("return_by"), C(conds=R)),
            ("아무 카페나 가자 귀가는 아홉 시 그대로", SC, X("return_by"), C(conds=R)),
            ("아이가 있어서 주차가 편해야 해", SC, U("parking"), C(conds=P)),
            ("시간이 없어 빨리 가자", SC, U("return_by"), C(conds=R)),
            ("주차할 데가 없으면 안 되는데", SC, U("parking"), C(conds=P)),
            ("별로 안 걷고 싶어", SC, U("walking"), C(conds=(("walking", "걷기 싫어"),))),
        ],
    },
    # 걸린 질문의 답: 고른 보기의 근거가 발화에 있을 때만
    "choices": {
        "accept": [
            ("점심때 지나서 오후로", "answer", dict(value="2"), T3),
            ("아침이지 당연히", "answer", dict(value="1"), T9),
            ("밤에 들어갈 거야", "answer", dict(value="2"), T9),
            ("오전 말고 오후", "answer", dict(value="2"), T3),
            ("두 번째 걸로", "answer", dict(value="2"), T3),
            ("저녁 아홉 시지", "answer", dict(value="2"), T9),
            ("이번 여행은 여기서 마무리할래", "answer", dict(value="2"), MQ),
            ("낮에 가야지", "answer", dict(value="2"), T3),
            ("밤중에 말고 오후에", "answer", dict(value="2"), T3),
        ],
        "block": [
            ("음 잘 모르겠네", "answer", dict(value="1"), T3),
            ("밤이 좋지", "answer", dict(value="1"), T9),
            ("아침 일찍", "answer", dict(value="2"), T9),
            ("오후는 아니야", "answer", dict(value="2"), T3),
            ("네가 정해 줘", "answer", dict(value="2"), T9),
            ("맞아", "answer", dict(value="1"), T3),
            ("그대로 이어서 가자", "answer", dict(value="2"), MQ),
            ("둘 다 별론데", "answer", dict(value="2"), T3),
            ("밤늦게", "answer", dict(value="1"), T9),
        ],
    },
    # 여행 시작: 부정이 떠나는 것을 부정할 때만 막는다
    "start": {
        "accept": [
            ("차 안 밀리는 쪽으로 바람 쐬러 가자", ST, dict()),
            ("아이들이 지루하지 않을 만한 데로 떠나자", ST, dict()),
            ("일 다 마쳤으니 속초로 떠나자", ST, dict(place="속초")),
            ("집에 있기 답답한데 어디든 나가고 싶다", ST, dict()),
            ("저녁 전에 돌아올 수 있는 가평으로 여행 가자", ST, dict(place="가평")),
            ("아직 못 가 본 바닷가로 놀러 갈래", ST, dict()),
            ("멀지 않은 데로 드라이브 갈까", ST, dict()),
            ("시험 끝난 기념으로 부산 여행 가자", ST, dict(place="부산")),
            ("지겹지 않은 데로 여행 떠나 볼까", ST, dict()),
            ("운전 못 하는 친구랑 같이 강릉으로 떠나자", ST, dict(place="강릉")),
            ("더 늦기 전에 여행 가자", ST, dict()),
            ("비 그치면 나중에 카페 들르고 일단 속초로 출발하자", ST, dict(place="속초")),
            ("회사 그만두고 기분 전환 여행 가고 싶어", ST, dict()),
            ("꽃 안 졌으면 경주로 여행 가자", ST, dict(place="경주")),
        ],
        "block": [
            ("오늘은 그냥 안 나갈래", ST, dict()),
            ("속초는 못 가겠다", ST, dict(place="속초")),
            ("여행은 다음 주에나 가자 지금은 말고", ST, dict()),
            ("드라이브는 관두고 쉬자 안 갈 거야", ST, dict()),
            ("슬슬 집에 들어가자 돌아갈 시간이야", ST, dict()),
            ("여행 가기 싫어졌어", ST, dict()),
            ("가평 여행 취소하자", ST, dict(place="가평")),
            ("피곤해서 여행은 못 떠나겠어", ST, dict()),
            ("출발하지 말고 기다려", ST, dict()),
            ("이제 집으로 돌아가자", ST, dict()),
            ("가긴 어딜 가 그냥 쉬자", ST, dict()),
            ("여행 갈 기분이 아니야", ST, dict()),
            ("비 오니까 드라이브는 됐어", ST, dict()),
            ("여행 모드에서 나가자", ST, dict()),
            ("떠나고 싶지 않아", ST, dict()),
            ("가자고 한 여행 없던 걸로 해", ST, dict()),
        ],
    },
    # 말한 시각은 하나하나 제 조건에 담는다
    "times": {
        "accept": [
            ("속초에 두 시까지 도착하고 밤 열 시까지 귀가할게", SD, CO(c("arrive_by", "두 시"), c("return_by", "밤 열 시"), place="속초")),
            ("저녁 여덟 시까지 영업하는 빵집 찾아 줘", RC, CO(c("hours", "저녁 여덟 시까지 영업"), c("place_type", "빵집"))),
            ("귀가를 다섯 시에서 여덟 시로 미뤄 줘", SC, CO(c("return_by", "여덟 시")), C(conds=(("return_by", "17:00"),))),
            ("열 시에도 문 여는 식당 있어?", RC, CO(c("hours", "열 시에도 문 여는"), c("place_type", "식당"))),
            ("네 시까지 도착하고 일곱 시 반까지 돌아올 거야", SC, CO(c("arrive_by", "네 시"), c("return_by", "일곱 시 반"))),
            ("두 시까지 속초 들렀다가 집에는 밤 아홉 시까지", SD, CO(c("arrive_by", "두 시"), c("return_by", "밤 아홉 시"), place="속초")),
            ("아홉 시까지 귀가할 건데 여덟 시까지 여는 카페 있어?", RC, CO(c("return_by", "아홉 시"), c("hours", "여덟 시까지 여는"), c("place_type",
             "카페"))),
        ],
        "block": [
            ("속초에 두 시까지 도착하고 밤 열 시까지 귀가할게", SD, CO(c("arrive_by", "두 시"), place="속초")),
            ("네 시까지 도착하고 일곱 시 반까지 돌아올 거야", SC, CO(c("return_by", "일곱 시 반"))),
            ("네 시까지 도착하고 일곱 시 반까지 돌아올 거야", SC, CO(c("arrive_by", "일곱 시 반"), c("return_by", "네 시"))),
            ("밥 먹고 아홉 시까지는 귀가해야 하는데 식당 좀", RC, CO(c("hours", "아홉 시까지"), c("place_type", "식당"))),
            ("귀가를 다섯 시에서 여덟 시로 미뤄 줘", SC, CO(c("return_by", "다섯 시")), C(conds=(("return_by", "17:00"),))),
            ("두 시까지 도착하면 좋겠고 카페로 가자", SC, CO(c("hours", "두 시까지"), c("place_type", "카페"))),
            ("아홉 시까지 귀가할 건데 여덟 시까지 여는 카페 있어?", RC, CO(c("return_by", "여덟 시"), c("hours", "아홉 시까지"), c("place_type", "카페"))),
            ("아홉 시까지 귀가할 건데 여덟 시까지 여는 카페 있어?", RC, CO(c("hours", "여덟 시까지 여는"), c("place_type", "카페"))),
            ("집에 여덟 시까지 가야 하고 카페 가고 싶어", SC, CO(c("place_type", "카페"))),
        ],
    },
    # 주차를 부정하거나 상관없다고 한 말은 주차 조건이 아니다
    "parking": {
        "accept": [
            ("차 세울 데 넉넉한 곳으로", SC, CO(c("parking", "주차 가능"))),
            ("주차 걱정 없는 데로 부탁해", SC, CO(c("parking", "주차 걱정 없는 데"))),
            ("사람은 많아도 괜찮은데 주차는 꼭 돼야 해", SC, CO(c("parking", "주차 가능"))),
            ("주차장 있는 카페면 아무 데나 괜찮아", RC, CO(c("parking", "주차장 있는"), c("place_type", "카페"))),
            ("주차 안 되는 데는 빼 줘", SC, CO(c("parking", "주차 가능"))),
            ("주차 힘든 데 말고 편한 데로", SC, CO(c("parking", "주차 편한"))),
            ("주차 안 되면 안 돼", SC, CO(c("parking", "주차 가능"))),
        ],
        "block": [
            ("주차 못 해도 상관없어", SC, CO(c("parking", "주차 가능"))),
            ("주차장 없어도 되니까 예쁜 카페로", RC, CO(c("parking", "주차장 있음"), c("place_type", "카페"))),
            ("차 댈 데는 신경 쓰지 마", SC, CO(c("parking", "주차 가능"))),
            ("굳이 주차 안 돼도 돼", SC, CO(c("parking", "주차 가능"))),
            ("주차는 딱히 중요하지 않아", SC, CO(c("parking", "주차 가능"))),
            ("걸어가니까 주차는 안 봐도 돼", SC, CO(c("parking", "주차 가능"))),
            ("주차는 되든 말든", SC, CO(c("parking", "주차 가능"))),
            ("차 안 가져가니까 주차는 필요 없지", SC, CO(c("parking", "주차 필요"))),
        ],
    },
    # 장소 종류가 여러 줄이면 하나의 목록으로 합친다
    "place_types": {
        "accept": [
            ("박물관이나 미술관 쪽으로 찾아 줘", RC, CO(c("place_type", "박물관"), c("place_type", "미술관"))),
            ("빵집하고 카페 둘 다 보고 싶어", RC, CO(c("place_type", "빵집"), c("place_type", "카페"))),
            ("공원, 시장, 전시 다 좋아", SC, CO(c("place_type", "공원"), c("place_type", "시장"), c("place_type", "전시"))),
            ("국밥집이나 국숫집 있을까", RC, CO(c("place_type", "국밥집"), c("place_type", "국숫집"))),
            ("식물원 아니면 수목원으로 해 줘", SC, CO(c("place_type", "식물원"), c("place_type", "수목원"))),
        ],
        "block": [
            ("시장 말고 공원으로", SC, CO(c("place_type", "시장"), c("place_type", "공원"))),
            ("박물관으로 찾아 줘", RC, CO(c("place_type", "박물관"), c("place_type", "미술관"))),
            ("한적하고 조용한 데", SC, CO(c("crowd", "한적하고"), c("crowd", "조용한"))),
            ("빵집은 싫고 카페 가자", SC, CO(c("place_type", "빵집"), c("place_type", "카페"))),
            ("공원이나 가 볼까", RC, CO(c("place_type", "공원"), c("place_type", "산책로"))),
        ],
    },
    # 모드를 바꾸자는 말이 있고 부정이 아닐 때만
    "mode": {
        "accept": [
            ("일상 화면으로 좀 바꿔 주라", SM, dict(mode="daily")),
            ("돌봄 모드로 넘어가고 싶어", SM, dict(mode="care")),
            ("홈 화면으로 돌아가고 싶은데", SM, dict(mode="daily")),
            ("영상 보는 모드로 바꿔 볼래", SM, dict(mode="content")),
            ("여행 모드 이제 그만할래", SM, dict(mode="daily")),
            ("케어 모드 좀 켜 줄 수 있어?", SM, dict(mode="care")),
            ("일상 모드요", SM, dict(mode="daily")),
            ("이제 여행 모드 나가 줘", SM, dict(mode="daily")),
            ("유튜브 보게 콘텐츠 모드로", SM, dict(mode="content")),
        ],
        "block": [
            ("오늘 일상이 참 지루하네", SM, dict(mode="daily")),
            ("케어 모드로는 바꾸지 마", SM, dict(mode="care")),
            ("콘텐츠 모드가 뭐야", SM, dict(mode="content")),
            ("돌봄 모드 말고 일상 모드로 바꿔", SM, dict(mode="care")),
            ("창문 좀 열어 줘", SM, dict(mode="daily")),
            ("여행 모드는 끄지 마", SM, dict(mode="daily")),
            ("홈플러스로 가자", SM, dict(mode="daily")),
            ("케어 모드 켜져 있어?", SM, dict(mode="care")),
            ("영상통화 해 줘", SM, dict(mode="content")),
            ("일상에서 벗어나고 싶어", SM, dict(mode="daily")),
        ],
    },
    # "A 말고 B"의 A는 목적지가 아니다
    "refused_place": {
        "accept": [
            ("속초 말고 동해로 가자", SD, dict(place="동해")),
            ("전주는 어제 갔으니까 이번엔 군산으로 가자", SD, dict(place="군산")),
            ("여수 아니면 순천으로 가고 싶어", SD, dict(place="순천")),
            ("춘천 빼고 다른 데 말고 그냥 홍천 가자", SD, dict(place="홍천")),
            ("사람 많은 데 말고 통영으로 가 볼래", SD, dict(place="통영")),
            ("여수는 멀어서 싫고 전주로 가자", SD, dict(place="전주")),
            ("속초 가자 아니 속초 말고 양양, 아니다 그냥 속초", SD, dict(place="속초")),
        ],
        "block": [
            ("속초 말고 동해로 가자", SD, dict(place="속초")),
            ("전주는 별로고 군산 어때 거기로 가자", SD, dict(place="전주")),
            ("여수 가지 말고 순천 가자", SD, dict(place="여수")),
            ("춘천 대신 홍천으로 떠나자", ST, dict(place="춘천")),
            ("통영은 빼고 거제로 가자", SD, dict(place="통영")),
            ("태안이 아니라 서산으로 갈래", SD, dict(place="태안")),
            ("여수는 멀어서 싫고 전주로 가자", SD, dict(place="여수")),
            ("부산은 지난번에 갔으니까 빼고 대구로", SD, dict(place="부산")),
            ("제천 쪽은 됐고 단양으로 가자", SD, dict(place="제천")),
        ],
    },
    # 주차·찜을 가리키는 다른 말
    "words": {
        "accept": [
            ("차 댈 만한 데 있는 공원으로", RC, CO(c("parking", "차 댈 만한 데"), c("place_type", "공원"))),
            ("파킹 되는 식당 좀", RC, CO(c("parking", "파킹 되는"), c("place_type", "식당"))),
            ("북마크해 둔 데로 추천해 줘", RC, CO(c("saved_places", "include"))),
            ("즐겨찾기에 있는 곳도 넣어서 찾아 줘", RC, CO(c("saved_places", "include"))),
            ("하트 눌러 놓은 데 중에서 골라 줘", RC, CO(c("saved_places", "include"))),
        ],
        "block": [
            ("찜닭 잘하는 데 찾아 줘", RC, CO(c("saved_places", "include"))),
            ("차분한 카페로", RC, CO(c("parking", "주차 가능"), c("place_type", "카페"))),
            ("녹차 마실 데 있을까", RC, CO(c("parking", "주차 가능"))),
            ("분위기 좋아요 거기", RC, CO(c("saved_places", "include"))),
            ("찜질방 있을까", RC, CO(c("saved_places", "include"), c("place_type", "찜질방"))),
        ],
    },
    # 숫자 표기와 "주차하기 편한" 같은 활용만 다른 값
    "notation": {
        "accept": [
            ("사십 분 안쪽으로 가까운 데", SC, CO(c("max_distance", "40분 안쪽"))),
            ("저녁 일곱 시까지 하는 카페", RC, CO(c("hours", "저녁 7시까지"), c("place_type", "카페"))),
            ("이십 킬로 안에서 찾아 줘", SC, CO(c("max_distance", "20킬로 안"))),
            ("세 명이서 갈 만한 데", SC, CO(c("companions", "3명"))),
            ("주차하기 쉬운 식당으로", RC, CO(c("parking", "주차 쉬운"), c("place_type", "식당"))),
            ("주차할 수 있는 빵집 있을까", RC, CO(c("parking", "주차 가능"), c("place_type", "빵집"))),
        ],
        "block": [
            ("사십 분 안쪽으로 가까운 데", SC, CO(c("max_distance", "50분 안쪽"))),
            ("이십오 분 안쪽", SC, CO(c("max_distance", "20분"))),
            ("저녁 일곱 시까지 하는 카페", RC, CO(c("hours", "저녁 8시까지"), c("place_type", "카페"))),
            ("세 명이서 갈 만한 데", SC, CO(c("companions", "4명"))),
            ("130분 거리까지", SC, CO(c("max_distance", "30분"))),
        ],
    },
}


def raw(mode, intent, slots):
    """LLM 출력의 글자 그대로. structured는 모든 칸을 채우고, plain은 낸 칸만 있다."""
    if mode == "structured":
        slots = LS._fill(slots, LS._group_fields(LS.intent_group(s.IntentType(intent))))
    return json.dumps({"certainty": "clear", "intent": {"type": intent, "slots": slots}}, ensure_ascii=False)


async def understood(mode, rows):
    """발화마다 (받았는가, 이유)."""
    out = {}
    for text, intent, slots, *ctx in rows:
        install(FakeClient(response(text=raw(mode, intent, json.loads(json.dumps(slots))))), output_setting=mode, output_mode=mode)
        result = await L.understand_llm(text, ctx[0] if ctx else C())
        out[text, json.dumps(slots, ensure_ascii=False)] = (result.intent.type.value == intent, result.llm.get("failure"))
    return out


@pytest.mark.parametrize("mode", ("structured", "plain"))
@pytest.mark.parametrize("item", CASES)
def test_meaning(mode, item):
    """한 이벤트 루프에서 돌린다(윈도우 3.9의 asyncio가 루프를 많이 만들면 가끔 멈춘다)."""
    async def both():
        return await understood(mode, CASES[item]["accept"]), await understood(mode, CASES[item]["block"])

    accepted, blocked = asyncio.run(both())
    assert {k: v for k, v in accepted.items() if v != (True, None)} == {}
    assert {k: v for k, v in blocked.items() if v != (False, "llm_invalid_slots")} == {}


@pytest.mark.parametrize("mode", ("structured", "plain"))
def test_conditions_are_released_only_when_said(mode):
    assert {k: v for k, v in asyncio.run(understood(mode, NOT_RELEASED)).items() if v != (False, "llm_invalid_slots")} == {}
    assert {k: v for k, v in asyncio.run(understood(mode, RELEASED)).items() if v != (True, None)} == {}


@pytest.mark.parametrize("mode", ("structured", "plain"))
def test_parking_is_kept_only_when_wanted(mode):
    wanted = asyncio.run(understood(mode, [(text, RC, PARKING) for text in WANTS_PARKING]))
    assert {k: v for k, v in wanted.items() if v != (True, None)} == {}
    unwanted = asyncio.run(understood(mode, [(text, RC, PARKING) for text in NO_PARKING]))
    assert {k: v for k, v in unwanted.items() if v != (False, "llm_invalid_slots")} == {}


def test_long_text_with_many_times_is_quick():
    """시각마다 글 전체를 다시 읽으면 4,000자에서 0.7초쯤 걸린다. 검사는 이벤트 루프에서 돈다."""
    text = ("여섯 시까지 집에 가고 " * 400)[:4000]
    times = spoken_times(text)
    best = min(timeit.repeat(lambda: keys_near(times, text, None), number=1, repeat=3))
    assert len(times) > 300 and best < 0.05


def place_types(text, *values):
    install(FakeClient(response(text=raw("plain", SC, CO(*(c("place_type", v) for v in values))))), output_setting="plain", output_mode="plain")
    return asyncio.run(L.understand_llm(text, C())).intent.slots["conditions"]


def test_place_types_become_one_list():
    assert place_types("공원, 시장, 전시 다 좋아", "공원", "시장", "전시") == [c("place_type", ["공원", "시장", "전시"])]
    assert place_types("전시로 바꿔 주라", "전시", "전시") == [c("place_type", "전시")]
