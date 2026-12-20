"""시연 시나리오 프로필(TRAVEL_DEMO_SCENARIO=script|spec|places216). 개발 A, 명세 서버 1차.

서버 시작 때 한 번, 기존 환경 변수(TRAVEL_FIXTURE, TRAVEL_SIM_START, TRAVEL_SIM_FREEZE, TRAVEL_DEMO_VIA)의 값을 채우는
일만 한다(2차부터 TRAVEL_DEMO_FLOW도). 값을 읽는 코드(fixture_name(), sim_from_env(), demo_via.enabled(), spec_flow())는 그대로이고, 프로필을 모른다.
- 변수가 없거나 비어 있으면 아무것도 하지 않는다(코드에 기본 프로필이 없다: 지금과 같다).
- 프로필과 다른 값이 이미 들어 있으면 시작에 실패한다(반쪽 조합을 막는다). 같은 값이면 그대로 둔다.
- 프로필이 끄는 스위치(값 "")는 비어 있거나 없어야 한다.
프로필끼리의 차이(장소별 머무는 분·대기 분·비 시간대·구간표)는 코드가 아니라 지역 파일 데이터다(planner/region_extra.py).
"""

import os
from typing import Dict, MutableMapping, Optional, Tuple
from travel import demo_env  # 통합 시연의 요청별 덧씌우기(travel/demo_env.py)

ENV = "TRAVEL_DEMO_SCENARIO"

# 확정 시연 대본(docs/iaynu/script-align.md "설정" 줄과 글자 그대로 같다: tests/test_spec_profile.py)
SCRIPT = {
    "TRAVEL_FIXTURE": "demo16.json",
    "TRAVEL_SIM_START": "2026-12-19T10:30+09:00",
    "TRAVEL_SIM_FREEZE": "1",
    "TRAVEL_DEMO_VIA": "saved_end",
    "TRAVEL_DEMO_FLOW": "",
}
# 명세(시연 영상 S1~S15, docs/iaynu/spec-align.md). 경유 시연 규칙은 쓰지 않는다(카페는 2차의 rest 변경안)
SPEC = {
    "TRAVEL_FIXTURE": "demo16-spec.json",
    "TRAVEL_SIM_START": "2026-12-19T10:30+09:00",
    "TRAVEL_SIM_FREEZE": "1",
    "TRAVEL_DEMO_VIA": "",
    "TRAVEL_DEMO_FLOW": "spec",
}
# 216곳 시연(places216 실사용, 시연 모드 ②): 시작 지역 선택·지역 우선 추천·먼 곳 안내·검색 담기. 구간 추정은 지역 파일의
# legs_fallback 표시로 켜진다(여기서 따로 채우지 않는다). 시계는 spec과 같은 날·시각에 멈춘다. 경유 규칙·명세 흐름은 끈다
PLACES216 = {
    "TRAVEL_FIXTURE": "places216.json",
    "TRAVEL_SIM_START": "2026-12-19T10:30+09:00",
    "TRAVEL_SIM_FREEZE": "1",
    "TRAVEL_DEMO_VIA": "",
    "TRAVEL_DEMO_FLOW": "",
}
# 통합 시연(시도, feat/iaynu/unify-spec-216): 서버 하나. 기본(경로 그대로)은 216곳 시연(PLACES216)이고, 경로 앞에
# UNIFIED_SPEC_PREFIX(/spec)를 붙인 요청은 그 요청 동안 명세 시연 값(SPEC)을 덧씌운다(travel/demo_env.py). 화면은
# spec 탭을 ?scenario=spec&api=http://127.0.0.1:8000/spec 으로 연다. 두 서버 구성(②)은 그대로 둔다.
UNIFIED = "unified"
UNIFIED_SPEC_PREFIX = "/spec"
PROFILES: Dict[str, Dict[str, str]] = {"script": SCRIPT, "spec": SPEC, "places216": PLACES216, UNIFIED: PLACES216}
# 프로필별 덧씌우기: 경로 앞부분 → 그 요청에서 쓰는 값. spec의 OFF(구간 추정 환경 변수)는 빈 값으로 덧씌워 끈다
OVERLAYS: Dict[str, Dict[str, Dict[str, str]]] = {
    UNIFIED: {UNIFIED_SPEC_PREFIX: {**SPEC, "TRAVEL_LEGS_FALLBACK": ""}},
}
_active_overlays: Dict[str, Dict[str, str]] = {}
# 프로필이 끄기만 하는 스위치(시작 로그 한 줄에는 넣지 않는다). spec은 구간 추정 대체(travel/providers/fixture.py)를 켜지 않는다:
# demo16-spec은 구간이 모두 있어 결과는 같지만, 시연 설정에서 추정 구간이 생길 길을 막는다. 예외는 검색 전용 보조 카탈로그
# (demo16-spec의 search_catalog, 216곳)의 장소가 낀 구간뿐이다: 보조 장소가 낀 구간만 추정하고 spec 곳끼리는 기록값 그대로다.
OFF: Dict[str, tuple] = {"spec": ("TRAVEL_LEGS_FALLBACK",)}

# 명세 시연 흐름 스위치(명세 서버 2차): 카페 쉬어 가기 변경안(planner/demo_rest.py)과 여행 종료 뒤 회고 질문(core.rating_question).
# spec 프로필이 채운다. 비어 있거나 없으면 예전과 같다(확정 대본 흐름).
FLOW_ENV = "TRAVEL_DEMO_FLOW"
FLOW_SPEC = "spec"


def spec_flow() -> bool:
    """명세 시연 흐름 스위치가 켜져 있는가(부를 때마다 읽는다: 테스트가 바꿀 수 있게)."""
    return demo_env.get(FLOW_ENV).strip().lower() == FLOW_SPEC


class ScenarioError(RuntimeError):
    """프로필을 쓸 수 없다(모르는 이름, 이미 다른 값). 서버 시작이 실패한다."""


def name(environ: Optional[MutableMapping[str, str]] = None) -> Optional[str]:
    value = (os.environ if environ is None else environ).get(ENV, "").strip().lower()
    return value or None


def apply(environ: Optional[MutableMapping[str, str]] = None) -> Optional[str]:
    """프로필의 값을 environ(기본 os.environ)에 채운다. 시작 로그 한 줄을 돌려준다(프로필이 없으면 None).
    부딪히는 값이 하나라도 있으면 아무것도 채우지 않고 ScenarioError."""
    env = os.environ if environ is None else environ
    chosen = name(env)
    if environ is None:
        _active_overlays.clear()  # 서버 시작마다 다시 정한다(앞 시작의 덧씌우기가 남지 않게)
        from travel import demo_env

        demo_env.watch_outside(False)
    if chosen is None:
        return None
    if chosen not in PROFILES:
        raise ScenarioError("{}의 값을 알 수 없습니다: {} (script, spec 또는 places216, 통합 시도는 unified)".format(ENV, env.get(ENV)))
    values = PROFILES[chosen]
    clashes = ["{}={!r}(프로필 {!r})".format(k, env[k], v) for k, v in values.items()
               if k in env and env[k].strip() != v]
    clashes += ["{}={!r}(프로필은 끔)".format(k, env[k]) for k in OFF.get(chosen, ())
                if env.get(k, "").strip().lower() not in ("", "off")]   # 끄는 값(off)은 받는다
    if clashes:
        raise ScenarioError("{}={}와 다른 값이 이미 있습니다: {}. 그 변수를 지우거나 프로필을 빼 주세요".format(
            ENV, chosen, ", ".join(clashes)))
    for key, value in values.items():
        if value:
            env[key] = value
        else:
            env.pop(key, None)  # 끄는 스위치: 비어 있거나 없는 것과 같다
    for key in OFF.get(chosen, ()):
        env.pop(key, None)
    shown = ", ".join("{}={}".format(k, v or "(끔)") for k, v in values.items())
    extra = OVERLAYS.get(chosen, {})
    if environ is None:
        _active_overlays.update(extra)
        from travel import demo_env

        demo_env.watch_outside(bool(extra))
    for prefix, over in extra.items():
        shown += "; {} 아래: {}".format(prefix, ", ".join("{}={}".format(k, v or "(끔)") for k, v in over.items()))
    return "시연 시나리오 {}: {}".format(chosen, shown)


def unified_active() -> bool:
    """이 서버가 통합 프로필로 시작했는가(덧씌우기가 하나라도 있다)."""
    return bool(_active_overlays)


def overlay_for(path: str) -> Optional[Tuple[str, Dict[str, str]]]:
    """이 경로가 덧씌우기 앞부분(/spec)으로 시작하면 (앞부분, 값). 통합 프로필로 시작한 서버에서만 있다."""
    for prefix, values in _active_overlays.items():
        if path == prefix or path.startswith(prefix + "/"):
            return prefix, values
    return None
