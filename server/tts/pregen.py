"""미리 만든 소리(scripts/pregen_tts.py가 만든 폴더)를 서버 시작 때 메모리에 올린다. 엔진은 부르지 않는다.

- 폴더: TTS_PREGEN_DIR(비우면 올리지 않는다). 파일 이름은 글의 SHA-256 앞 16자 + ".mp3"다.
- 서버는 올릴 글을 안다: nlu.templates의 자리표시 없는 문장(템플릿을 문장으로 자른 뒤 자리표시 없는 조각)
  + 모드 안내 문장(app.core.ANNOUNCE_TEXT) + 준비 질문(app.prep.PREP_QUESTIONS) + TTS_PREGEN_TEXTS 파일의 글(시연 대본의 동적 문장, pregen_tts --texts에 준 파일). 글마다 파일 이름을 서버가
  계산해서 그 파일만 읽는다. index.json의 파일 이름은 믿지 않는다(경로를 따라가지 않는다).
- 소리 단위는 **문장 하나**다(tts.sentences.split_sentences로 자른 조각). 서버는 응답을 같은 함수로 잘라 문장마다
  캐시에서 찾고 이어 붙인다(tts/service.py). 그래서 여기 목록도, 파일 이름도 자른 문장 기준이다.
- index.json의 conditions(엔진·모델·음성·지시문 해시·발음 규칙 해시)가 지금 설정과 다르면 하나도 올리지 않는다.
- 올릴 때 파일 하나의 크기 상한(engine.MAX_AUDIO_BYTES)과 MP3 모양(engine.check_audio)을 보고, 고정 소리 합은
  TTS_CACHE_MB를 넘지 않는다. speech_id는 지금 프로세스의 비밀값으로 계산한다(고정 비밀값은 없다).
- 로그는 올린 수·없는 수만 남긴다(글·파일 이름 없음).
"""

import hashlib
import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from tts import config, engine as tts_engine
from tts.sentences import split_sentences

INDEX_NAME = "index.json"
log = config.log


def file_name(text: str) -> str:
    """글의 소리 파일 이름. pregen_tts와 서버가 같은 계산을 쓴다."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] + ".mp3"


def units(label: str, text: str) -> List[Tuple[str, str]]:
    """글 하나를 소리 단위(문장)로: [(이름표, 문장)]. 문장이 둘 이상이면 이름표 뒤에 #1, #2…를 붙인다."""
    pieces = split_sentences(text)
    if len(pieces) == 1:
        return [(label, pieces[0])]
    return [("%s#%d" % (label, number), piece) for number, piece in enumerate(pieces, 1)]


def fixed_sentences() -> List[Tuple[str, str]]:
    """(이름표, 문장). 템플릿·모드 안내·준비 질문을 문장 단위로 자른 뒤 자리표시({…})가 없는 조각만 고른다.
    먼저 자르므로 자리표시가 든 템플릿의 고정 문장("{name}, 목적지로 저장했어요. 몇 시까지 도착하면 될까요?"의
    뒤 문장)도 들어간다. 같은 문장은 처음 것만."""
    from nlu import templates  # 지연 가져오기: 시험 모듈이 필요 없을 때 무거운 가져오기를 피한다
    from app import core, prep

    found: Dict[str, Tuple[str, str]] = {}

    def add(label: str, text: str) -> None:
        for unit_label, sentence in units(label, text):
            if "{" not in sentence:
                found.setdefault(sentence, (unit_label, sentence))

    for template_id, text in templates._TEMPLATES.items():  # TEMPLATE_IDS는 글을 주지 않아 내부 사전을 읽기만 한다
        add(template_id, text)
    for key, text in core.ANNOUNCE_TEXT.items():
        add("announce." + str(key), text)
    for key in prep.PREP_QUESTIONS:  # 준비 질문(버튼 POST /ask가 그대로 읽는다). 템플릿 표에 없는 것이 있어 따로 더한다
        add("ask.prep." + key, prep.text(key))
    return list(found.values())


_VARIABLE = re.compile(r"^@([^\s=]+)\s*=\s*(.+)$")
_PLACEHOLDER = re.compile(r"\{([^{}\s]+)\}")


def _value_text(value: str) -> str:
    """변수 값의 글. "HH:MM"이면 서버가 되읽는 말(app/times.label, "13:34" → "오후 1시 34분"), 아니면 그대로."""
    from app import times  # 지연 가져오기(고정 문장 쪽과 같은 이유)

    return times.label(value) if times.is_hhmm(value) else value


def _expand(line: str, variables: Dict[str, List[str]]) -> List[str]:
    names = list(dict.fromkeys(_PLACEHOLDER.findall(line)))
    for name in names:
        if name not in variables:
            raise ValueError("글 목록의 자리표시 {%s}에 @%s = 값 | 값 줄이 없다" % (name, name))
    results = [line]
    for name in names:
        results = [text.replace("{%s}" % name, _value_text(value)) for text in results for value in variables[name]]
    return results


def read_texts(path: Path) -> List[str]:
    """글 목록 파일: 한 줄에 한 문장(UTF-8). 빈 줄과 #으로 시작하는 줄은 건너뛴다. 같은 글은 한 번만.
    자리표시: "@이름 = 값 | 값" 줄로 값 목록을 정하면, 그 뒤 줄의 {이름}이 값마다 하나씩 펼쳐진다(값이 "HH:MM"이면
    "오후 1시 34분"처럼 서버가 되읽는 글로). 자리표시가 여럿이면 조합 전부. 변수는 줄보다 먼저 정해져 있어야 한다."""
    seen: Dict[str, None] = {}
    variables: Dict[str, List[str]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        declared = _VARIABLE.match(text)
        if declared:
            variables[declared.group(1)] = [value.strip() for value in declared.group(2).split("|") if value.strip()]
            continue
        for expanded in _expand(text, variables):
            seen.setdefault(expanded, None)
    return list(seen)


def text_sentences(texts: Sequence[str]) -> List[Tuple[str, str]]:
    """글 목록의 문장들(text.<번호>, 문장 단위로 자른 것). 같은 문장은 한 번만."""
    found: Dict[str, Tuple[str, str]] = {}
    for number, text in enumerate(texts, 1):
        for label, sentence in units("text.%d" % number, text):
            found.setdefault(sentence, (label, sentence))
    return list(found.values())


def sentences(texts: Sequence[str] = ()) -> List[Tuple[str, str]]:
    """올릴(만들) 문장 전체: 고정 문장 + 글 목록의 문장(text_sentences). 같은 문장은 한 번만."""
    items = fixed_sentences()
    known = {text for _, text in items}
    for label, sentence in text_sentences(texts):
        if sentence not in known:
            known.add(sentence)
            items.append((label, sentence))
    return items


def conditions_differ(found: object, engine_name: str) -> List[str]:
    """index.json의 conditions와 지금 설정이 다른 항목 이름(값은 돌려주지 않는다). 같으면 빈 목록."""
    current = tts_engine.conditions(engine_name)
    if not isinstance(found, dict):
        return ["conditions"]
    return sorted(key for key in set(current) | set(found) if current.get(key) != found.get(key))


def _read_index(directory: Path) -> Optional[dict]:
    try:
        data = json.loads((directory / INDEX_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def load(service, directory: Optional[Path], texts_path: Optional[Path] = None) -> Dict[str, int]:
    """폴더의 미리 만든 소리를 service의 고정 소리로 올린다. 반환: loaded·missing(없거나 못 쓴 파일)·skipped(조건 다름).
    TTS가 꺼졌거나 폴더를 정하지 않았으면 아무것도 하지 않는다."""
    name = config.engine()
    if name is None or directory is None:
        return {}
    texts: List[str] = []
    if texts_path is not None:
        try:
            texts = read_texts(texts_path)
        except (OSError, UnicodeDecodeError, ValueError):
            log.warning("TTS 글 목록 파일(TTS_PREGEN_TEXTS)을 읽지 못해 고정 문장만 올린다")
    items = sentences(texts)
    service.cache.unpin_all()
    index = _read_index(directory)
    if index is None:
        log.warning("TTS 미리 만든 소리: 0개 올림, %d개 없음(index.json 없음)", len(items))
        result = {"loaded": 0, "missing": len(items), "skipped": 0}
        service.pregen = result
        return result
    differ = conditions_differ(index.get("conditions"), name)
    if differ:
        log.warning("TTS 미리 만든 소리: 만든 조건(%s)이 지금 설정과 달라 올리지 않는다. pregen_tts --run으로 다시 만든다",
                    ", ".join(differ))
        result = {"loaded": 0, "missing": 0, "skipped": len(items)}
        service.pregen = result
        return result
    loaded = missing = over = 0
    limit = config.max_chars()
    for _, text in items:
        path = directory / file_name(text)  # 서버가 글에서 계산한 이름만 읽는다
        try:
            if len(text) > limit or not path.is_file() or path.stat().st_size > tts_engine.MAX_AUDIO_BYTES:
                missing += 1
                continue
            audio = tts_engine.check_audio(path.read_bytes())
        except (OSError, tts_engine.TtsEngineError):
            missing += 1
            continue
        if service.pin(name, text, audio):
            loaded += 1
        else:
            missing += 1  # 고정 소리 합이 TTS_CACHE_MB를 넘는다
            over += 1
    log.warning("TTS 미리 만든 소리: %d개 올림, %d개 없음", loaded, missing)
    if over:
        log.warning("TTS 미리 만든 소리 %d개는 합이 TTS_CACHE_MB(%.0fMB)를 넘어 올리지 못했다. 시연 조합 전체는 "
                    "TTS_CACHE_MB=128로 띄운다", over, config.cache_bytes() / (1024 * 1024))
    result = {"loaded": loaded, "missing": missing, "skipped": 0}
    service.pregen = result
    return result
