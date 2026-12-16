"""미리 만든 소리(scripts/pregen_tts.py가 만든 폴더)를 서버 시작 때 메모리에 올린다. 엔진은 부르지 않는다.

- 폴더: TTS_PREGEN_DIR(비우면 올리지 않는다). 파일 이름은 글의 SHA-256 앞 16자 + ".mp3"다.
- 서버는 올릴 글을 안다: nlu.templates의 자리표시 없는 문장 + 모드 안내 문장(app.core.ANNOUNCE_TEXT)
  + TTS_PREGEN_TEXTS 파일의 글(시연 대본의 동적 문장, pregen_tts --texts에 준 파일). 글마다 파일 이름을 서버가
  계산해서 그 파일만 읽는다. index.json의 파일 이름은 믿지 않는다(경로를 따라가지 않는다).
- index.json의 conditions(엔진·모델·음성·지시문 해시·발음 규칙 해시)가 지금 설정과 다르면 하나도 올리지 않는다.
- 올릴 때 파일 하나의 크기 상한(engine.MAX_AUDIO_BYTES)과 MP3 모양(engine.check_audio)을 보고, 고정 소리 합은
  TTS_CACHE_MB를 넘지 않는다. speech_id는 지금 프로세스의 비밀값으로 계산한다(고정 비밀값은 없다).
- 로그는 올린 수·없는 수만 남긴다(글·파일 이름 없음).
"""

import hashlib
import json
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from tts import config, engine as tts_engine

INDEX_NAME = "index.json"
log = config.log


def file_name(text: str) -> str:
    """글의 소리 파일 이름. pregen_tts와 서버가 같은 계산을 쓴다."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] + ".mp3"


def fixed_sentences() -> List[Tuple[str, str]]:
    """(template_id, 글). 자리표시가 없는 문장만, 글이 같으면 처음 것만."""
    from nlu import templates  # 지연 가져오기: 시험 모듈이 필요 없을 때 무거운 가져오기를 피한다
    from app import core

    found: Dict[str, Tuple[str, str]] = {}
    for template_id, text in templates._TEMPLATES.items():  # TEMPLATE_IDS는 글을 주지 않아 내부 사전을 읽기만 한다
        if "{" not in text:
            found.setdefault(text, (template_id, text))
    for key, text in core.ANNOUNCE_TEXT.items():
        found.setdefault(text, ("announce." + str(key), text))
    return list(found.values())


def read_texts(path: Path) -> List[str]:
    """글 목록 파일: 한 줄에 한 문장(UTF-8). 빈 줄과 #으로 시작하는 줄은 건너뛴다. 같은 글은 한 번만."""
    seen: Dict[str, None] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if text and not text.startswith("#"):
            seen.setdefault(text, None)
    return list(seen)


def sentences(texts: Sequence[str] = ()) -> List[Tuple[str, str]]:
    """올릴(만들) 글 전체: 고정 문장 + 글 목록(text.<번호>). 같은 글은 한 번만."""
    items = fixed_sentences()
    known = {text for _, text in items}
    for number, text in enumerate(texts, 1):
        if text not in known:
            known.add(text)
            items.append(("text.%d" % number, text))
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
        except (OSError, UnicodeDecodeError):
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
    loaded = missing = 0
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
    log.warning("TTS 미리 만든 소리: %d개 올림, %d개 없음", loaded, missing)
    result = {"loaded": loaded, "missing": missing, "skipped": 0}
    service.pregen = result
    return result
