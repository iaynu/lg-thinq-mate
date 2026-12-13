"""비를 피하자는 말("비 오면 실내로") → weather 조건, 비가 와도 된다는 말 → weather 조건 삭제. 고정 문구·짧은 답 다음에 부른다.

- 발화 전체가 닫힌 조각으로 나뉠 때만 맞는다. "비" 뒤에 정해진 말이 와야 해서 "비싼", "비슷한", "비밀", "준비", "비켜"는
  맞지 않는다. 남는 말이 있으면("비 오면 실내로 하고 …", "좋은데 비 오면 어떡해") 다음 단계로 넘긴다.
- 물음표가 있으면 부탁("…줄래?")이 아닌 한 질문이다.
- 조건을 바꿀 뿐이라 승인·거절이 되지 않는다.
- 넣지 않은 말: "비 피해"("비 피해가 크대"와 갈린다), "실내로"만 있는 말(비 때문인지 알 수 없다).
"""

import re
from typing import Any, Dict, Optional

from nlu.normalize import normalize

_LEAD = r"(?:음|아|그럼|그러면|그냥|혹시|만약에?|오늘은?|나는|난|우리)*"
_WHEN = r"비(?:가)?(?:오면|내리면|올때(?:는|엔|에는)?|올것같으면|올거같으면|오니까|오는데)"
_INDOOR = (r"실내(?:(?:위주)?로)?(?:가자|가줘|갈래|가고싶어|해|해줘|해주세요|하자|할래|바꿔|바꿔줘|골라|골라줘|"
           r"찾아줘|추천해줘|부탁해)?")
_MOVE = r"(?:가자|가줘|갈래|가고싶어|해|해줘|해주세요|하자|골라줘|찾아줘|추천해줘|다니자)"
_AVOID = (r"비(?:는|를)?(?:좀)?(?:"
          r"피하고싶어|피하자|피할래|피해줘|피해줄래|피해주세요|피하게해(?:줘|주세요)|피해서" + _MOVE + "|"
          r"안맞(?:고싶어|게해(?:줘|주세요)|았으면(?:좋겠어|해)|는(?:데|곳)(?:으)?로" + _MOVE + "?)|"
          r"맞기(?:는)?싫어|맞고싶지않아)")
_RAIN_AVOID = re.compile(_LEAD + "(?:" + _WHEN + "(?:" + _INDOOR + "|안맞게해(?:줘|주세요))|(?:" + _WHEN + ")?" + _AVOID + ")(?:요)?")
_RAIN_OK = re.compile(_LEAD + r"비(?:가|는)?(?:좀)?(?:와도|내려도|맞아도)(?:괜찮아|상관없어)(?:요)?")
_ASKING_FOR = re.compile(r"줄래(?:요)?$")  # 물음표가 붙어도 부탁인 말


def rain_condition(text: str) -> Optional[Dict[str, Any]]:
    """set_condition의 conditions 항목. 비 조건을 말한 문장이 아니면 None."""
    norm = normalize(text)
    if len(norm) > 40 or (("?" in text or "？" in text) and not _ASKING_FOR.search(norm)):
        return None
    if _RAIN_AVOID.fullmatch(norm):
        return {"key": "weather", "value": {"avoid": "rain"}}
    if _RAIN_OK.fullmatch(norm):
        return {"key": "weather", "remove": True}
    return None
