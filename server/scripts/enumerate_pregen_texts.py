"""미리 만들 소리 문장 열거(작업 C): 템플릿 × 장소 이름 × 시각·분 조합을 코드·데이터에서 늘어놓는다. 소리는 만들지 않는다.

    python -m scripts.enumerate_pregen_texts --table                 # 조합 수·글자 수·비용 어림 표만(파일 안 씀, 먼저 이것부터)
    python -m scripts.enumerate_pregen_texts --write --places spec --time-step 10   # tts/pregen_texts_enumerated.txt를 쓴다
    python -m scripts.enumerate_pregen_texts --write --places all --time-step 30 --out tts/pregen_texts_enum_all.txt
    python -m scripts.enumerate_pregen_texts --check                 # tts/pregen_texts_enumerated.txt가 머리 줄의 조건으로 다시 만든 것과 같은지

실제 OpenAI 호출·키·서버 기동은 없다(템플릿 글, 지역 파일 JSON, 서버의 시각 말하기 함수만 읽는다). 소리 만들기는 주인이 직접:
    python -m scripts.pregen_tts --texts-only --texts tts/pregen_texts_enumerated.txt   # 어림만(비용 없음)
    python -m scripts.pregen_tts --run --texts-only --texts tts/pregen_texts_enumerated.txt   # 실제 생성(비용 발생, 키 필요)
서버: TTS_PREGEN_DIR=tts_pregen, TTS_PREGEN_TEXTS=<목록 파일 하나>(여러 목록을 함께 쓰려면 한 파일로 이어 붙인다).

방법: 템플릿·모드 안내를 문장 단위로 자르고(tts.sentences.split_sentences, 서버 캐시와 같은 단위) 자리표시({...})가 든 문장만 본다.
문장 하나에 든 자리표시마다 값 목록을 곱한다: 장소 이름(name·place·first·second·saved·via), 시각(home·home_via·eta·direct),
분(wait·drive·stay), 순번(rank), 주제 제목(theme). 서버가 읽는 글과 같게 렌더링한다(nlu.templates의 조사 처리,
app.times.label, app.course_speech.spoken_place_name). 문장 단위로 곱하므로 장소 × 시각이 한 문장에 함께 든 것만 곱이 커진다.
한 문장의 조합이 --max-per-sentence를 넘으면 그 문장은 건너뛰고 표에 적는다(그 문장은 단말 소리나 실시간 소리가 된다).

명세 카페 장면(S10~S11): 주행 시연(#204)으로 귀가 구간이 움직이면 16:00 장면의 바로 귀가가 17:20이 아니게 된다
(docs/iaynu/spec-align.md 8-6). 그래서 카페 문장은 따로 늘어놓는다(rest_scene_sentences): 바로 귀가(REST_DIRECT, 10분 간격)
× 카페 이동 분(REST_DRIVE, 10분 간격)에서 카페 귀가 = 바로 귀가 + 이동 + 머묾 + 대기, 대기가 바뀐 뒤 = 그 + 늘어난 대기.
비교 문장(이동·머묾·대기·시각 넷)은 일반 열거에서 조합이 커서 건너뛰므로 이 조합만 넣는다.
주행이 멈춘 자리에 따라 시각은 아무 분이나 될 수 있어, 시각 하나만 든 카페·직행 문장 넷은 REST_MINUTES 동안
1분 간격으로 모두 넣는다. 비교 문장은 분 조합이 너무 많아 10분 간격 조합만이다(그 밖의 값은 실시간 소리나 단말 소리).

한계(정직하게): 시각은 --time-step 간격 값만 만든다. 엔진이 내는 시각이 그 값이 아니면 미리 만든 소리를 못 찾는다
(분 단위 전부를 만들려면 --time-step 1, 문장 수가 크게 늘어난다). 장소 이름은 지역 파일의 모든 곳(카페가 아닌 곳 포함)이라
실제로 나올 수 있는 것보다 많은 상한이다. 위 한계는 --table의 열로 보인다.
"""

import argparse
import itertools
import json
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

SERVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER))  # 다른 워크트리의 설치본보다 이 서버 코드가 먼저

FIXTURES = SERVER / "travel" / "fixtures"
PLACE_SETS = {"spec": ["demo16-spec.json"], "places216": ["places216.json"], "all": ["demo16-spec.json", "places216.json"]}
EXISTING = [SERVER / "tts" / name for name in ("pregen_texts_spec.txt", "pregen_texts_places216.txt",
                                               "pregen_texts_unified.txt", "pregen_texts_script.txt",
                                               "pregen_texts_demo.txt")]
DEFAULT_OUT = SERVER / "tts" / "pregen_texts_enumerated.txt"
TABLE_STEPS = (30, 10, 5, 1)
ALL_LIMIT = 100000  # 표의 "모두 넣기" 행: 이 한도까지의 조합을 모두 센다
PLACE_VARS = {"name", "place", "first", "second", "saved", "via"}
TIME_VARS = {"home", "home_via", "eta", "direct", "arrive"}
MINUTE_VARS = {"wait", "drive", "stay"}
MINUTE_VALUES = {"wait": [5, 10, 15, 20, 25, 30, 40, 50, 60], "drive": [5, 10, 15, 20, 25, 30, 40, 50, 60],
                 "stay": [10, 20, 30, 40, 50, 60]}
RANKS = [1, 2, 3, 4, 5]
_PLACEHOLDER = re.compile(r"\{([^{}:\s]+)(?::[^{}]*)?\}")
# 명세 카페 장면(demo16-spec.json 카페: 머묾 20분, 대기 5분, 대기 주입 25분). 바로 귀가는 16:00(집에 닿음)~17:50,
# 이동 분은 10~150분(집에서 되돌아가면 150분). 10분 간격 밖의 값(실제 주행이 멈춘 자리에 따른 분)은 만들지 않는다.
REST_DIRECT = ("16:00", "17:50")
REST_DRIVE = list(range(10, 151, 10))
REST_STAY, REST_WAIT, REST_WAIT_AFTER = 20, 5, 25
REST_MINUTES = ("16:00", "21:59")  # 시각 하나만 든 카페·직행 문장을 1분 간격으로 넣는 범위
REST_ONE_TIME = ("들르면 {eta}에 도착해요.", "그러면 {eta} 도착이에요.", "바로 가면 {direct}에 도착해요.", "{eta}에 도착해요.")
# 귀가 시각 문장 넷(코스 미리보기 05와 그 경유 귀가 조각·예상 귀가 06·늦은 귀가 안내)은 엔진이 내는 시각이 아무 분이나 되므로 10:00~23:59를
# 1분 간격으로 모두 넣는다(2026-12-22 주인 승인). 문장 글자는 서버 템플릿 그대로, 시각은 app.times.label이 만든다.
MINUTE_TIME_RANGE = ("10:00", "23:59")
MINUTE_TIME_SENTENCES = ("지금 코스로는 {home}에 돌아와요.", "예상 귀가 시각은 {home:이에요}.",
                         "그런데 지금 코스는 {eta}에 돌아와서 그 시각을 넘어요.",
                         "그러면 {home_via}에 돌아올 예정이에요.",  # 05 경유 귀가(2026-12-22 두 문장으로 나눈 뒤 조각)
                         "귀가는 {home} 예정이에요.", "{arrive}에 도착 예정이에요.")  # 마지막 둘은 상태 묻기 답(app/status.py)
# "돌아오는 시각은 이미 {limit}까지로 되어 있어요."의 {limit}: 화면 귀가 보기(flow.js RETURNS 18:00·21:00·00:00)와 말로 정하는
# 정각 시각(낮 12시~오후 11시, 자정). 서버는 원장 값(HH:MM)을 times.label로 말한다.
LIMIT_VALUES = tuple("%02d:00" % h for h in range(12, 24)) + ("00:00",)
# "{first}, {second}?"처럼 시각 말이 통째로 들어오는 자리표시(readback)는 말투가 달라 만들지 않는다
SKIP_VARS = {"readback"}
SKIP_LABELS = ("ask.time_choice",)  # {first}·{second}가 장소가 아니라 시각 말이다
HEADER = """# 미리 만들 소리 문장 열거(템플릿 × 장소 이름 × 시각·분): scripts/enumerate_pregen_texts.py가 만든다. 손으로 고치지 않는다.
# 만든 조건: {conditions}
# 쓰는 법: python -m scripts.pregen_tts --run --texts-only --texts tts/pregen_texts_enumerated.txt   (비용 발생, 주인이 실행)
#          서버에는 TTS_PREGEN_DIR=tts_pregen, TTS_PREGEN_TEXTS=이 파일(목록 파일은 하나만 줄 수 있다)
# 한 줄에 한 문장. 빈 줄과 #으로 시작하는 줄은 건너뛴다.
"""


def place_names(files: Sequence[str]) -> Dict[str, List[str]]:
    """지역 파일에서 장소의 부르는 이름과 목적지 이름. 키: places(문장에 넣는 이름), destinations."""
    from app.course_speech import spoken_place_name

    places: Dict[str, None] = {}
    destinations: Dict[str, None] = {}
    for name in files:
        data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
        for place in data.get("places", []):
            if place.get("name"):
                places.setdefault(spoken_place_name(place["name"]), None)
        dest = data.get("destinations") or []
        for item in dest if isinstance(dest, list) else list(dest):
            label = item if isinstance(item, str) else (item.get("name") if isinstance(item, dict) else None)
            if label:
                destinations.setdefault(label, None)
    return {"places": list(places), "destinations": list(destinations)}


def time_labels(step: int, start: str = "10:00", end: str = "24:00") -> List[str]:
    """step분 간격의 시각 말("오후 1시 30분")을 서버와 같은 함수로. end가 24:00이면 23:59까지."""
    from app import times

    def minutes(text: str) -> int:
        return int(text[:2]) * 60 + int(text[3:])

    out: Dict[str, None] = {}
    for m in range(minutes(start), min(minutes(end), 24 * 60), max(1, step)):
        out.setdefault(times.label("%02d:%02d" % divmod(m, 60)), None)
    return list(out)


def _time_word(hhmm: str) -> str:
    from app import times

    return times.label(hhmm)


def minute_time_sentences(start: str = MINUTE_TIME_RANGE[0], end: str = MINUTE_TIME_RANGE[1]) -> List[str]:
    """귀가 시각 문장 셋을 start~end(포함) 1분 간격으로 늘어놓는다. 서버 템플릿에 그 문장이 없으면 멈춘다."""
    known = {s for _, s in template_sentences()}
    first, last = (int(x[:2]) * 60 + int(x[3:]) for x in (start, end))
    out: Dict[str, None] = {}
    for sentence in MINUTE_TIME_SENTENCES:
        assert sentence in known, "서버 템플릿에 없는 문장: " + sentence
        var = _PLACEHOLDER.findall(sentence)[0]
        for m in range(first, last + 1):
            out.setdefault(render_one(sentence, {var: _time_word("%02d:%02d" % divmod(m, 60))}), None)
    return list(out)


def theme_titles() -> List[str]:
    from travel.engine import policy

    return [theme.title for theme in policy.THEMES]


def template_sentences() -> List[Tuple[str, str]]:
    """(이름표, 자리표시가 든 문장). 템플릿·모드 안내를 문장으로 자른 뒤 자리표시가 든 것만, 같은 문장은 한 번만."""
    from app import core
    from nlu import templates
    from tts.sentences import split_sentences

    found: Dict[str, str] = {}
    sources = list(templates._TEMPLATES.items()) + [("announce." + str(k), v) for k, v in core.ANNOUNCE_TEXT.items()]
    for label, text in sources:
        for sentence in split_sentences(text):
            if "{" in sentence:
                found.setdefault(sentence, label)
    return [(label, sentence) for sentence, label in found.items()]


def domain(var: str, names: Dict[str, List[str]], times_: List[str], themes: List[str]) -> Optional[List]:
    if var == "name":
        return list(dict.fromkeys(names["places"] + names["destinations"]))
    if var in PLACE_VARS:
        return names["places"]
    if var in TIME_VARS:
        return times_
    if var in MINUTE_VARS:
        return MINUTE_VALUES[var]
    if var == "rank":
        return RANKS
    if var == "limit":
        return [_time_word(v) for v in LIMIT_VALUES]
    if var == "theme":
        return themes
    return None


def rest_scene_sentences() -> List[str]:
    """명세 카페 장면의 시각 문장(모듈 설명 참고). 서버 템플릿 rest.offer·rest.compare·rest.wait_changed의 문장을 그대로 쓴다."""
    from app import times

    def minutes(text: str) -> int:
        return int(text[:2]) * 60 + int(text[3:])

    def label(m: int) -> str:
        return times.label("%02d:%02d" % divmod(m, 60))

    sentences = {(label_, tuple(dict.fromkeys(_PLACEHOLDER.findall(s)))): s for label_, s in template_sentences()}
    offer = sentences[("rest.offer", ("eta",))]
    compare = sentences[("rest.compare", ("drive", "stay", "wait", "eta"))]
    direct = sentences[("rest.compare", ("direct",))]
    changed = sentences[("rest.wait_changed", ("eta",))]
    out: Dict[str, None] = {}
    first, last = (minutes(x) for x in REST_DIRECT)
    for home in range(first, last + 1, 10):
        out.setdefault(render_one(direct, {"direct": label(home)}), None)
        for drive in REST_DRIVE:
            eta = home + drive + REST_STAY + REST_WAIT
            if eta >= 24 * 60:
                continue
            out.setdefault(render_one(offer, {"eta": label(eta)}), None)
            out.setdefault(render_one(compare, {"drive": drive, "stay": REST_STAY, "wait": REST_WAIT,
                                                "eta": label(eta)}), None)
            later = eta + REST_WAIT_AFTER - REST_WAIT
            if later < 24 * 60:
                out.setdefault(render_one(changed, {"eta": label(later)}), None)
    known = {s for _, s in template_sentences()}
    first, last = (minutes(x) for x in REST_MINUTES)
    for sentence in REST_ONE_TIME:
        assert sentence in known, "서버 템플릿에 없는 문장: " + sentence
        var = _PLACEHOLDER.findall(sentence)[0]
        for m in range(first, last + 1):
            out.setdefault(render_one(sentence, {var: label(m)}), None)
    return list(out)


def render_one(sentence: str, values: Dict[str, object]) -> str:
    from nlu.templates import _Word

    words = {k: _Word(v) if isinstance(v, str) else v for k, v in values.items()}
    return sentence.format(**words)


def enumerate_sentences(names: Dict[str, List[str]], step: int, max_per_sentence: int) -> Dict[str, object]:
    """반환: sentences(순서 있는 고유 문장), rows(문장별 조합 수·건너뜀), skipped(건너뛴 문장 수)."""
    times_ = time_labels(step)
    themes = theme_titles()
    out: Dict[str, None] = {}
    rows = []
    for label, sentence in template_sentences():
        variables = list(dict.fromkeys(_PLACEHOLDER.findall(sentence)))
        row = {"id": label, "sentence": sentence, "vars": variables, "combos": 0, "status": "ok"}
        rows.append(row)
        if any(v in SKIP_VARS for v in variables) or label.startswith(SKIP_LABELS):
            row["status"] = "건너뜀(시각 말 통째)"
            continue
        domains = [domain(v, names, times_, themes) for v in variables]
        if any(d is None for d in domains):
            row["status"] = "건너뜀(값 목록 없음: %s)" % ",".join(v for v, d in zip(variables, domains) if d is None)
            continue
        total = 1
        for d in domains:
            total *= len(d)
        row["combos"] = total
        if total > max_per_sentence:
            row["status"] = "건너뜀(조합 %d > %d)" % (total, max_per_sentence)
            continue
        for combo in itertools.product(*domains):
            out.setdefault(render_one(sentence, dict(zip(variables, combo))), None)
    for sentence in rest_scene_sentences() + minute_time_sentences():
        out.setdefault(sentence, None)
    return {"sentences": list(out), "rows": rows}


def existing_sentences() -> Dict[str, None]:
    from tts import pregen

    known: Dict[str, None] = {}
    for _, text in pregen.fixed_sentences():
        known.setdefault(text, None)
    for path in EXISTING:
        if path.is_file():
            for _, text in pregen.text_sentences(pregen.read_texts(path)):
                known.setdefault(text, None)
    return known


def cost(sentences: Sequence[str]) -> Dict[str, float]:
    from scripts.pregen_tts import estimate

    return estimate([("", s) for s in sentences])


def print_table(files: Sequence[str], max_per_sentence: int) -> None:
    names = place_names(files)
    known = existing_sentences()
    print("장소 세트 %s: 장소 이름 %d개, 목적지 이름 %d개 · 이미 목록·고정 문장에 있는 문장 %d개" % (
        "+".join(files), len(names["places"]), len(names["destinations"]), len(known)))
    print("단가: scripts/pregen_tts.py의 어림(분당 %s달러, 글자당 %s초, [확인 필요])" % _price())
    print()
    print("| 시각 간격 | 한 문장 조합 상한 | 열거 문장 | 새 문장(기존 제외) | 새 글자 수 | 소리 약(분) | 비용 어림(달러) | 건너뛴 문장 틀 |")
    print("|---|---|---|---|---|---|---|---|")
    for limit in dict.fromkeys((max_per_sentence, ALL_LIMIT)):  # 기본 상한과, 장소 × 시각 문장까지 모두 넣은 경우
        for step in TABLE_STEPS:
            result = enumerate_sentences(names, step, limit)
            new = [s for s in result["sentences"] if s not in known]
            est = cost(new)
            skipped = sum(1 for r in result["rows"] if r["status"] != "ok")
            print("| %d분 | %d | %d | %d | %d | %s | %s | %d |" % (step, limit, len(result["sentences"]), len(new),
                                                                est["chars"], est["minutes"], est["usd"], skipped))
    print("(조합이 상한을 넘는 문장 틀은 건너뛰므로, 시각 간격이 촘촘해지면 오히려 문장 수가 줄 수 있다. 위 두 상한 행을 같이 본다.)")
    print()
    result = enumerate_sentences(names, TABLE_STEPS[1], max_per_sentence)
    print("문장 틀별 조합 수(시각 간격 %d분 기준)" % TABLE_STEPS[1])
    print("| 이름표 | 자리표시 | 조합 수 | 상태 |")
    print("|---|---|---|---|")
    for r in result["rows"]:
        print("| %s | %s | %d | %s |" % (r["id"], ",".join(r["vars"]), r["combos"], r["status"]))


def _price() -> Tuple[float, float]:
    from scripts import pregen_tts

    return pregen_tts.USD_PER_MINUTE, pregen_tts.SECONDS_PER_CHAR


def render_file(places: str, step: int, max_per_sentence: int) -> Tuple[str, List[str]]:
    """(목록 파일 글, 새 문장들). 새 문장 = 열거한 문장 중 기존 목록·고정 문장에 없는 것."""
    names = place_names(PLACE_SETS[places])
    result = enumerate_sentences(names, step, max_per_sentence)
    known = existing_sentences()
    new = [s for s in result["sentences"] if s not in known]
    conditions = "places=%s, time-step=%d분, max-per-sentence=%d" % (places, step, max_per_sentence)
    return HEADER.format(conditions=conditions) + "".join(s + "\n" for s in new), new


def check(path: Path) -> int:
    """파일 머리 줄의 조건(places·time-step·max-per-sentence)으로 다시 만든 글과 같은지 본다(다르면 1)."""
    current = path.read_text(encoding="utf-8") if path.is_file() else ""
    match = re.search(r"만든 조건: places=(\w+), time-step=(\d+)분, max-per-sentence=(\d+)", current)
    if not match:
        print("다름: 머리 줄의 만든 조건을 읽지 못했다(--write로 다시 만드세요)")
        return 1
    text, _ = render_file(match.group(1), int(match.group(2)), int(match.group(3)))
    same = current == text
    print("같음" if same else "다름: python -m scripts.enumerate_pregen_texts --write 로 다시 만드세요(같은 조건)")
    return 0 if same else 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="미리 만들 소리 문장 열거(소리는 만들지 않는다)")
    parser.add_argument("--places", choices=sorted(PLACE_SETS), default="all", help="장소 이름을 읽을 지역 파일 세트")
    parser.add_argument("--time-step", type=int, default=10, help="시각 값 간격(분, 기본 10)")
    parser.add_argument("--max-per-sentence", type=int, default=5000, help="한 문장의 조합이 이보다 많으면 건너뛴다")
    parser.add_argument("--table", action="store_true", help="조합 수·비용 표만 보인다(파일을 쓰지 않는다)")
    parser.add_argument("--write", action="store_true", help="목록 파일을 쓴다(소리는 만들지 않는다)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--minutes-only", nargs=2, metavar=("FROM", "TO"),
                        help="귀가 시각 문장 셋을 FROM~TO(HH:MM) 1분 간격으로만 --out 파일에 쓴다(구간별 소리 만들기용, 서버 목록은 아니다)")
    parser.add_argument("--check", action="store_true", help="--out 파일이 머리 줄의 조건으로 다시 만든 것과 같은지만 본다")
    args = parser.parse_args(argv)
    if args.check:
        return check(args.out)
    if args.minutes_only:
        known = existing_sentences()
        new = [s for s in minute_time_sentences(*args.minutes_only) if s not in known]
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(HEADER.format(conditions="minutes-only %s~%s" % tuple(args.minutes_only)) + "".join(s + "\n" for s in new))
        est = cost(new)
        print("썼다: %s (문장 %d개, 글자 %d자, 소리 약 %s분, 비용 어림 약 %s달러)" % (args.out, len(new), est["chars"], est["minutes"], est["usd"]))
        return 0
    if args.table or not args.write:
        print_table(PLACE_SETS[args.places], args.max_per_sentence)
        if not args.write:
            return 0
    text, new = render_file(args.places, args.time_step, args.max_per_sentence)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:  # 3.9 write_text에는 newline이 없다
        f.write(text)
    est = cost(new)
    print("썼다: %s (새 문장 %d개, 글자 %d자, 소리 약 %s분, 비용 어림 약 %s달러. 기존 목록·고정 문장과 겹치는 것은 뺐다)" % (
        args.out, len(new), est["chars"], est["minutes"], est["usd"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
