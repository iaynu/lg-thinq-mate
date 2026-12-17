"""코스 문장의 값 만들기(확정 시연 대본 05~07, docs/iaynu/script-align.md).

문장은 nlu/templates.py에 있고 여기서는 자리에 넣을 값만 만든다. 시각·분은 M5가 계산한 값(귀가 예정 return_eta,
경유 후보의 return_eta)을 app.times.label 모양("오후 1시 34분")으로 옮길 뿐 새로 만들지 않는다(통합 규칙 4).
서버 TTS의 미리 만든 문장(tts/pregen_texts_script.txt)도 같은 모양이라 문장 글자가 같아야 캐시가 맞는다.

- 부르는 이름(spoken_place_name): 끝 낱말이 지점 이름("…점")이면 뺀다. "여미온 황리단길점" → "여미온".
  한 낱말 이름은 그대로 둔다("첨성대").
- 찜(saved): 지금 후보 목록에서 origin이 saved_exact인 장소. 둘러보기·목적지 추천 모두 찜한 장소는 이 값으로 온다.
- 05 미리보기(preview): 화면이 코스 미리보기로 연 초안(POST /v1/itineraries)을 읽어 주는 한 줄. proposal.open의
  announce로 싣는다(계약에 이미 있는 칸, 사용자 턴 없이 읽어 주는 한 줄). 들어갈 것이 없으면 싣지 않는다.
"""

from datetime import datetime
from typing import Any, Dict, Iterable, Optional, Sequence, Set, Tuple

from app import times
from nlu.templates import COURSE_PREVIEW, particle

BRANCH_SUFFIX = "점"  # 지점 이름의 끝 글자("황리단길점")


def spoken_place_name(name: str) -> str:
    """문장에 넣는 장소 이름. 두 낱말 이상이고 마지막 낱말이 지점 이름이면 그 낱말을 뺀다."""
    words = name.split()
    if len(words) >= 2 and len(words[-1]) > 1 and words[-1].endswith(BRANCH_SUFFIX):
        return " ".join(words[:-1])
    return name


def clock_label(at: Optional[datetime]) -> Optional[str]:
    """M5가 낸 시각 → 말하기 표현. 분 아래는 버린다(화면의 HH:MM과 같은 값)."""
    if at is None:
        return None
    return times.label(at.strftime("%H:%M"))


def join_names(names: Sequence[str]) -> str:
    """"월정교와 여미온", 셋이면 "월정교, 여미온과 대왕암공원"."""
    if len(names) < 2:
        return "".join(names)
    return ", ".join(names[:-2] + [particle(names[-2], "와") + " " + names[-1]])


def saved_place_ids(candidates: Iterable[Any]) -> Set[str]:
    """지금 후보 목록에서 찜한 장소(origin saved_exact)의 place_id."""
    return {c.place_id for c in candidates if c.origin == "saved_exact"}


def _name(place: Any) -> Optional[str]:
    return spoken_place_name(place.name) if place is not None and place.name else None


def preview(proposal: Any, saved: Set[str]) -> Optional[Tuple[str, Dict[str, str]]]:
    """대본 05: (템플릿 ID, 값). 부분은 차례대로 찜한 곳을 넣었다(.saved), 귀가 예정(.home), 첫 경유 후보에
    들르면의 귀가 예정(찜한 곳이면 .via_saved, 아니면 .via)이다. 하나도 없으면 None."""
    stops = [x for x in proposal.proposed.stops if not x.visited]
    saved_names = [n for n in (_name(x.place) for x in stops if x.place_id in saved) if n]
    home = clock_label(proposal.proposed.return_eta)
    via = (proposal.via_options or [None])[0]
    via_home = clock_label(via.return_eta) if via is not None else None
    via_name = spoken_place_name(via.name) if via is not None and via.name else None
    suffix, values = "", {}
    if saved_names:
        suffix, values["saved"] = suffix + ".saved", join_names(saved_names)
    if home:
        suffix, values["home"] = suffix + ".home", home
    if via_home and via_name:
        suffix += ".via_saved" if via.place_id in saved else ".via"
        values.update(via=via_name, home_via=via_home)
    return (COURSE_PREVIEW + suffix, values) if suffix else None


def added_first(target: Any, added: Any, proposed: Any) -> Optional[Dict[str, str]]:
    """대본 06: 더한 곳이 고치기 전 초안의 첫 경유 후보이고 새 초안의 귀가 예정이 있으면 문장 값, 아니면 None."""
    options = target.via_options or []
    home = clock_label(proposed.return_eta)
    if added is None or not options or options[0].place_id != added.place_id or not home:
        return None
    name = added.name or options[0].name
    return {"name": spoken_place_name(name), "home": home} if name else None
