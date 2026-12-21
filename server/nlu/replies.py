"""긍정·부정·보류를 짧은 표현의 조합으로 알아듣는다("네 그걸로 할게요"). rules.py의 고정 문구 다음에 부른다.

- 발화 전체가 아래 닫힌 목록의 조각으로 남김없이 나뉠 때만 맞는다. 부분 일치는 없다. 남는 말이 있으면 None.
- 종류마다 조각 목록이 따로라 긍정·부정·보류가 섞인 말은 어느 쪽에도 맞지 않는다.
- 물음표가 있으면 답이 아니라 질문이다. normalize()가 물음표를 지우므로 원문에서 본다.
- 무엇에 대한 답인지(직전 질문, 열린 변경안)는 understand.py가 고정 문구와 같은 코드로 정한다.
- 이름이 _ASKED로 끝나는 목록은 승인 질문이 걸려 있을 때만 맞는다. 질문이 없으면 새 요청일 수 있는 말이다
  ("그걸로 바꿔 줘", "원래대로 해 줘").

일부러 넣지 않은 말
- "괜찮아"(좋다와 됐다로 갈린다), "알겠어"(들었다는 뜻), "그걸로"만 있는 말(잘린 발화일 수 있다), "좋을 것 같아"(머뭇거림).
- "이대로 가자"·"그대로 하자": 새 안과 지금 일정 가운데 어느 쪽인지 갈린다. "그대로 둬"는 지금 일정이라 부정이다.
  (주인 결정 2026-12-21: "이대로 가자"·"이대로 출발하자" 등은 nlu/rules.py APPROVE_AS_IS가 승인 질문의 답으로 따로 읽고,
  첫 초안이 아니면 파이프라인이 되묻는다. 이 파일의 조각에는 넣지 않는다.)
- "어"만 있는 말: 질문 중이어도 긍정으로 보지 않는다. 말을 고르는 "어…"나 운전 중 놀란 "어어"와 글자가 같고, 잘못 승인하는
  것이 한 번 더 묻는 것보다 나쁘다. "어 좋아"처럼 분명한 말이 붙으면 추임새로 본다.
  "웅"은 머뭇거릴 때 쓰지 않는 말이라 승인 질문 중에는 긍정으로 본다.
- 앞말 없는 "바꿔 줘"·"변경해 줘": 승인 질문이 "확정할까요?"라서 이 안을 고쳐 달라는 뜻일 수 있다. 놓치면 되묻지만 잘못
  승인하면 일정이 바뀐다. "바꿀까요?"라고 묻는 질문이 생기면 다시 본다.
- "그거 바꿔 줘"·"이 코스 바꿔 줘": 그 안을 고쳐 달라는 말이다("그걸로 바꿔 줘"와 다르다).
"""

import re
from typing import Optional

from nlu.normalize import normalize

# 조각은 normalize()를 거친 모양(공백·문장부호 없음)으로 적는다. 공백이 없어 "그, 안 확정해"와 "그 안 확정해"가 같아지므로
# "안"으로 끝나는 조각을 긍정에 넣지 않는다(부정이 승인이 된다).
_POLITE = r"(?:요)?"
_HM = r"(?:음|아|어|그럼|그러면)"
_PLEASE = r"부탁해|부탁드려|부탁합니다|부탁드립니다|부탁드릴게"
_DOING = r"해|해줘|할게|할래|하자|하죠|하시죠|합시다|합니다|하겠습니다|해주세요|해주시죠|해주십시오|" + _PLEASE


def _either(*parts: str) -> str:
    return "(?:" + "|".join(parts) + ")"


# --- 긍정 --------------------------------------------------------------------------

_OK = _either(r"(?:응|네|네에|넵|넹|예|예에|옙|그래|좋아|좋네|오케이|오케|오키|ok|콜)" + _POLITE, r"좋습니다|좋다",
              r"그럼요|물론이지|물론이죠|당연하지|당연하죠|그러자|그러죠|그러시죠")
_CONFIRM = r"(?:확정|승인|진행)" + _either(_DOING) + "?" + _POLITE
_DO = _either(_DOING, r"가자|갈게|가죠|가시죠|갑시다") + _POLITE
_WITH = r"(?:(?:그|이)(?:걸로|거로|렇게|코스로|안으로|일정으로))"
_THIS = r"(?:(?:그|이)(?:거|걸|건|코스|코스를|일정|일정을)|(?:그|이)대로)"
_YES_CORE = _either(
    _WITH + _either(_DO, _CONFIRM),
    _THIS + _CONFIRM,
    r"(?:그|이)(?:거|코스|일정)좋(?:아|네)" + _POLITE,
    _CONFIRM,
    _OK,
)
_YES_HM = _either(_HM, "웅")
# "가자"·"해줘"만으로는 답이 아니다. 앞에 "네"·"좋아" 같은 긍정이 있을 때만 이어 말한 것으로 본다.
_YES = re.compile(_YES_HM + "*" + _either(_OK + _either(_HM, _YES_CORE, _DO) + "*",
                                          _YES_CORE + _either(_HM, _YES_CORE) + "*"))
# 변경 동사는 앞에 긍정("응 바꿔 줘")이나 가리키는 말("그걸로 바꿔 줘")이 있어야 한다. "어"·"그럼" 같은 추임새로는 모자라다.
# _THIS("그거")와는 붙이지 않고, "네"·"좋아" 밖의 긍정도 앞에 올 수 없다("확정 바꿔 줘"는 긍정이 아니다).
_CHANGE = _either(r"바꿔|바꿔줘|바꿔주세요|바꿔주시죠|바꿔주십시오|바꾸자|바꾸죠|바꾸시죠|바꿉시다|바꿀게",
                  r"변경" + _either(_DOING)) + _POLITE
_INTO = _either(_WITH, "(?:그|이)대로")
_YES_ASKED = re.compile(_either(
    _either(_HM + "*" + _either("웅", _OK) + _either(_YES_HM, _OK) + "*" + _INTO + "?" + _CHANGE,
            _HM + "*" + _INTO + _CHANGE,
            _either(_YES_HM, _OK) + "*" + _either(_PLEASE) + _POLITE)
    + _either(_HM, _OK, _either(_PLEASE) + _POLITE) + "*",
    _HM + "*웅+" + _either(_DO) + "?",
))

# --- 부정 --------------------------------------------------------------------------

_IT = r"(?:(?:그|이)(?:거|건|코스|코스는|일정|일정은|안은|번건))?"
_PLAN = r"(?:일정|코스|계획)"
_DONT = _either(r"마|마세요|마십시오|말자|말아줘|말아주세요|않을래|않을게")
_GO = _either(r"하자|할게|할래|해|해줘|해주세요|하죠|합시다|가자|갈게|갈래|가죠|갑시다")
_LEAVE = _either(r"둬|두자|둘게|두세요|놔둬|놔두자|놔둘게|놔두세요|내버려둬")
_KEEP = _either(r"유지" + _either(_DOING))
_NOW_PLAN = r"(?:지금|현재)" + _PLAN
_OBJECT = _either(_NOW_PLAN + r"(?:은|는|을|를)?", _PLAN + r"(?:은|는|을|를)?", r"(?:그|이)(?:거|건|코스|코스는|일정|일정은)") + "?"
_NO_CORE = _either(
    r"아니|아니야|아뇨|싫은데|싫다|됐어",
    r"그냥" + _LEAVE,
    r"(?:그냥)?" + _either(
        _IT + r"(?:별로야|별로다|별로네|별로예요|별로인데|싫어|안할래|안할게|안해|안갈래|안돼|필요없어|마음에안들어|좋지않아)",
        _IT + _either(r"(?:확정|승인|진행)?하지" + _DONT, r"(?:확정|승인|진행)안(?:해|할래|할게)"),
        _IT + r"(?:취소|거절)" + _either(_DOING),
        # 바꾸지 말라는 말
        _OBJECT + _either(r"(?:바꾸|변경하)지" + _either(_DONT, r"않아도(?:돼|괜찮아)"),
                          r"안바(?:꿔|꿀래|꿀게|꿔도돼|꿔도괜찮아)", r"변경안(?:해|할래|할게|해도돼|해도괜찮아)",
                          r"(?:바꿀|변경할)필요(?:는)?없(?:어|습니다)", r"(?:바꾸|변경하)기싫어"),
        r"변경없이" + _GO,
        # 지금 일정을 두자는 말. "그대로"는 "둬·유지"와만 붙는다.
        _either(_NOW_PLAN + r"(?:은|는|을|를)?", r"지금|현재") + "?그대로" + _either(_LEAVE, _KEEP),
        _either(_NOW_PLAN + r"(?:은|는|을|를|으로|로)?", _PLAN + r"(?:은|는|을|를)?") + "?" + _KEEP,
        _either(_NOW_PLAN + r"(?:그)?대로", r"지금처럼|지금대로") + _GO + "?",
    ),
) + _POLITE
# "원래대로"는 질문이 없으면 되돌리기 요청(revert)일 수 있고, 되돌리는 변경안을 묻는 중이면 긍정일 수도 있다.
_ORIGINAL = (r"(?:그냥)?" + _either(r"(?:원래|기존|하던)" + _PLAN + r"?(?:그)?대로" + _either(_GO, _LEAVE, _KEEP) + "?",
                                  r"(?:원래|기존)" + _PLAN + r"(?:으로|로)" + _GO,
                                  r"(?:원래|기존)" + _PLAN + r"(?:을|를)?" + _KEEP) + _POLITE)


def _ending_with(filler: str, core: str) -> "re.Pattern[str]":
    return re.compile(_either(filler, core) + "*" + core)


_NO = _ending_with(_HM, _NO_CORE)
_NO_ASKED = _ending_with(_HM, _either(_NO_CORE, _ORIGINAL))

# --- 보류 --------------------------------------------------------------------------

_LATER = r"(?:(?:조금|좀)?(?:이따가|이따|있다가)|나중에)"
_SLOWLY = r"(?:천천히|(?:조금|좀)?있다)"  # 이 말만으로는 보류가 아니다("천천히"는 운전 이야기일 수 있다)
_DECIDE_ACT = _either(r"할게|할래|하자|하죠|볼게|보자|생각하자|생각할게|생각해볼게|생각해보자|고민해볼게|고를게|고르자",
                      r"(?:정|결정|확정)(?:할게|할래|하자|하죠|하겠습니다|해볼게)")
_DECIDE_TALK = r"(?:다시)?(?:얘기하자|얘기할게|얘기해줘|말할게|말해줄게|말해줘|알려줄게|물어봐|물어봐줘)"
_DECIDE = _either(_DECIDE_ACT, _DECIDE_TALK)
_HOLD_CORE = _either(
    # "천천히"에는 말하는 끝말을 붙이지 않는다: "천천히 (다시) 말해 줘"는 대개 느리게 다시 말해 달라는 말이다(보류 아님,
    # 말 범위 측정 2026-12-21). "이따 다시 말해 줘"처럼 때를 미루는 말은 그대로 보류다.
    r"(?:결정은)?" + _either(_LATER + _DECIDE + "?", _SLOWLY + _DECIDE_ACT),
    r"(?:지금|지금은)말고" + "(?:" + _LATER + _DECIDE + "?)?",
    r"(?:잠깐|잠깐만|잠시|잠시만|조금만|좀만)(?:기다려|기다려줘|기다려봐|기다려주세요)?",
    r"기다려|기다려줘|기다려봐|기다려주세요",
    _IT + r"(?:잠깐|잠시)?(?:보류(?:해|해줘|할게|하자|해주세요|해둬)?|미뤄|미뤄줘|미뤄둬|미루자|미룰게)",
    r"(?:좀|조금|좀더|조금더|더)?(?:생각|고민)(?:좀|좀더|더)?" + _either(
        r"해볼게|해보자|할게|해봐야겠어|해봐야할것같아", r"(?:해)?보고" + _DECIDE, r"하고" + _DECIDE, r"중이야"),
    r"(?:생각할)?시간(?:을)?(?:좀|조금|좀더|더)?(?:줘|주세요)",
    r"가면서" + _DECIDE,
    r"아직(?:은)?(?:잘)?" + _either(r"모르겠어|고민중이야|생각중이야", r"(?:결정|정)(?:을)?못(?:했어|하겠어)", r"못정(?:했어|하겠어)",
                                 r"안정했어"),
    r"(?:지금은)?(?:결정(?:을)?못하겠어|못정하겠어)",
    # 말 범위 측정(2026-12-21)에서 놓친 "나중에" 말투(승인 질문이 걸렸을 때의 보류)
    r"(?:이건|그건)?" + _LATER + r"다시" + _DECIDE,
    r"결정(?:은)?" + _LATER + _DECIDE,
    r"아직(?:은)?보류(?:할게|하자|해줘)?",
    r"(?:이건|그건)?(?:다음기회에|나중으로)" + _either(_DECIDE, r"미뤄|미뤄줘|미루자|미뤄둘게|미뤄두자"),
    r"(?:잠깐|잠시|일단)?미뤄(?:두자|둘게|둬|놓자|놓을게)",
    r"(?:일단)?넘어가고" + _LATER + _DECIDE,
) + _POLITE
# 질문이 없으면 무엇을 모르겠다는 말인지, 무엇을 다음에 하자는 말인지 알 수 없다.
_HOLD_ASKED_CORE = _either(_HOLD_CORE, r"글쎄" + _POLITE, r"(?:잘)?모르겠(?:어|네)" + _POLITE, r"(?:다음에|담에)" + _DECIDE + _POLITE)
_HOLD = _ending_with(_either(_HM, "일단"), _HOLD_CORE)
_HOLD_ASKED = _ending_with(_either(_HM, "일단"), _HOLD_ASKED_CORE)

_QUESTION = re.compile(r"[?？]")


def is_question(text: str) -> bool:
    return bool(_QUESTION.search(text))


def reply_kind(text: str, approve_asked: bool = False, reverting: bool = False) -> Optional[str]:
    """"yes" | "no" | "hold". 하나로 정해지지 않으면 None.

    approve_asked: 승인 질문(approve_proposal)이 걸려 있는가. reverting: 그 변경안이 되돌리기인가."""
    if is_question(text):
        return None
    norm = normalize(text)
    if not norm or len(norm) > 40:  # 짧은 답만 본다
        return None
    yes, no, hold = [_YES], [_NO], [_HOLD]
    if approve_asked:
        yes.append(_YES_ASKED)
        hold.append(_HOLD_ASKED)
        if not reverting:
            no.append(_NO_ASKED)
    kinds = [kind for kind, patterns in (("yes", yes), ("no", no), ("hold", hold))
             if any(pattern.fullmatch(norm) for pattern in patterns)]
    return kinds[0] if len(kinds) == 1 else None
