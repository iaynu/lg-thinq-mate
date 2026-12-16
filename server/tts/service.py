"""서버 TTS 한 번의 흐름과 그 상태(메모리). docs/iaynu/tts-server-design.md.

순서: 꺼짐 → 빈 문장·글자 상한 → 문장 단위로 자르기(tts.sentences.split_sentences) → 문장마다 캐시 적중(고정
소리 포함) → 없는 문장만 진행 중 호출에 합치거나 새로 만들기(하루 한도: 호출 수·글자 수, 호출을 시작할 때 한 번) → 엔진
→ 캐시에 넣기. 소리는 문장 하나 단위로 캐시하고, 응답 하나의 소리는 GET 때 문장 소리를 이어 붙여 낸다(tts.mp3.join).
- 문장이 둘 이상이면 응답의 speech_id는 응답 글 전체의 ID이고, 그 ID가 어떤 문장 ID들로 이뤄지는지(조립표)를 메모리에
  둔다(RECIPES_MAX개, 오래된 것부터 버린다). 문장이 하나면 그 문장의 ID를 그대로 쓴다.
- speech_id는 (만든 조건, 문장)으로 정해진다(프로세스마다 새 비밀값을 섞은 HMAC). 만든 조건은 엔진·모델·음성·지시문
  해시·발음 규칙 해시다(tts.engine.conditions). 같은 조건·같은 문장이면 같은 ID라서 고정 대사는 한 번 만든 뒤로
  캐시의 ID를 그대로 쓴다. 서버 시작 때 엔진은 부르지 않고, 미리 만든 파일(tts/pregen.py)만 읽어 고정 소리로 올린다.
- **턴은 소리를 기다리지 않는다**(시연 음성 2단계). speech_for는 캐시에 없는 문장의 만들기를 시작만 하고 speech_id를
  바로 돌려준다. 기다리는 쪽은 GET /v1/speech/{id}(audio_wait)다: 진행 중인 호출을 최대 config.get_wait_s()(3.5초)까지
  기다렸다가 다 되면 이어 붙여 내고, 넘거나 실패하면 None(404, 화면·셸은 단말 TTS로 읽는다). 호출 자체는 마감
  (config.CALL_DEADLINE_S, 4초)까지 끝까지 받아 캐시에 넣는다. 같은 speech_id를 만드는 중이면 새로 부르지 않고 그
  호출에 합친다. 소리는 상태가 아니라서 승인 게이트·턴 반영 전에 만들기 시작해도 된다(버려진 턴의 소리는 하루 한도만 쓴다).
- 하루 한도에 닿으면(시작할 때 안다) speech_id를 주지 않는다(None). 엔진 실패는 GET에서 404로 드러난다.
- 문장 글과 만든 소리는 로그·지표에 남기지 않는다. 로그는 이유 코드만. 소리는 메모리 캐시(크기 상한)에만 둔다.
"""

import asyncio
import hashlib
import hmac
import json
import secrets
import threading
from datetime import date, datetime, timedelta, timezone
from collections import OrderedDict
from typing import Any, Callable, Dict, Iterable, List, MutableMapping, Optional, Sequence, Tuple

from tts import config, engine as tts_engine, mp3
from tts.cache import SpeechCache
from tts.sentences import split_sentences

log = config.log
KST = timezone(timedelta(hours=9))
# made·failed·timeout·limit·joined는 문장(엔진 호출) 단위, hit·too_long은 응답 단위다. sentence_hit·sentence_miss는
# 응답을 찾을 때 캐시에 있던·없던 문장 수, spliced는 GET에서 문장 소리를 이어 붙여 낸 수다.
STAT_KEYS = ("made", "hit", "timeout", "failed", "limit", "too_long", "joined", "sentence_hit", "sentence_miss",
             "spliced")
RECIPES_MAX = 4096  # 응답 ID → 문장 ID들(조립표)을 기억하는 수. 넘으면 가장 오래 안 쓴 것부터 버린다


class TtsService:
    def __init__(self, today: Callable[[], date] = lambda: datetime.now(KST).date()) -> None:
        self._today = today
        self._lock = threading.Lock()
        self.cache = SpeechCache()
        self._generation = 0
        self._inflight: Dict[str, Tuple[asyncio.AbstractEventLoop, "asyncio.Task[Optional[str]]"]] = {}
        self._recipes: "OrderedDict[str, Tuple[str, ...]]" = OrderedDict()
        self.pregen: Dict[str, int] = {}
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._salt = secrets.token_bytes(16)  # 재시작하면 옛 speech_id는 모두 404(캐시도 메모리뿐이다)
            self._generation += 1  # 이전 세대의 진행 중 호출은 끝나도 캐시에 넣지 않는다
            self._inflight = {}
            self._recipes = OrderedDict()
            self._day: Optional[date] = None
            self._calls = 0
            self._chars = 0
            self._limit_logged = False
            self.stats: Dict[str, int] = {key: 0 for key in STAT_KEYS}
            self.pregen = {}
        self.cache.clear()

    def speech_id(self, engine_name: str, text: str) -> str:
        made_by = json.dumps(tts_engine.conditions(engine_name), sort_keys=True, separators=(",", ":"))
        digest = hmac.new(self._salt, (made_by + "\0" + text).encode("utf-8"), hashlib.sha256).hexdigest()
        return "sp-" + digest[:32]

    def _count(self, key: str) -> None:
        with self._lock:
            self.stats[key] += 1

    # --- 하루 한도 -------------------------------------------------------------------------------

    def _roll_day(self) -> None:
        today = self._today()
        if today != self._day:
            self._day, self._calls, self._chars, self._limit_logged = today, 0, 0, False

    def _take_daily(self, chars: int) -> Optional[str]:
        """호출 하나를 센다. 한도에 닿았으면 이유(calls·chars)를 돌려주고 세지 않는다."""
        with self._lock:
            self._roll_day()
            reason = None
            if self._calls >= config.daily_calls():
                reason = "calls"
            elif self._chars + chars > config.daily_chars():
                reason = "chars"
            if reason is None:
                self._calls += 1
                self._chars += chars
                return None
            first = not self._limit_logged
            self._limit_logged = True
        if first:
            log.warning("TTS 하루 한도(%s)에 닿아 오늘은 만들지 않는다", reason)
        return reason

    # --- 고정 소리(미리 만든 파일) ---------------------------------------------------------------

    def pin(self, engine_name: str, text: str, audio: bytes) -> bool:
        """미리 만든 소리를 고정 소리로 올린다(LRU가 버리지 않는다). 엔진은 부르지 않는다."""
        return self.cache.pin(self.speech_id(engine_name, text), bytes(audio), config.cache_bytes())

    # --- 만들기 ----------------------------------------------------------------------------------

    # --- 문장 단위 ---------------------------------------------------------------------------------

    def parts(self, engine_name: str, text: str) -> List[Tuple[str, str]]:
        """응답 글의 (문장, 문장 speech_id) 목록. 자르는 규칙은 tts.sentences.split_sentences 하나다."""
        return [(sentence, self.speech_id(engine_name, sentence)) for sentence in split_sentences(text)]

    def _whole_id(self, engine_name: str, text: str, part_ids: Sequence[str]) -> str:
        """응답의 speech_id. 문장이 하나면 그 문장의 ID, 둘 이상이면 글 전체의 ID이고 조립표를 기억한다."""
        if len(part_ids) == 1:
            return part_ids[0]
        whole = self.speech_id(engine_name, text)
        with self._lock:
            self._recipes[whole] = tuple(part_ids)
            self._recipes.move_to_end(whole)
            while len(self._recipes) > RECIPES_MAX:
                self._recipes.popitem(last=False)
        return whole

    def _note(self, report: Optional[MutableMapping[str, Any]], hit: int, miss: int) -> None:
        with self._lock:
            self.stats["sentence_hit"] += hit
            self.stats["sentence_miss"] += miss
        if report is not None:
            report["sentences"] = hit + miss
            report["hit"] = hit
            report["miss"] = miss

    def cached(self, text: str) -> Optional[str]:
        """모든 문장이 캐시에 있으면 응답의 speech_id, 하나라도 없으면 None. 만들지 않는다(기다릴 수 없는 동기 경로용)."""
        name = config.engine()
        if name is None or not text:
            return None
        parts = self.parts(name, text)
        if not parts or any(part_id not in self.cache for _, part_id in parts):
            return None
        self._count("hit")
        return self._whole_id(name, text, [part_id for _, part_id in parts])

    def _start(self, name: str, text: str, speech_id: str) -> "Optional[asyncio.Task[Optional[str]]]":
        """만드는 호출을 시작하거나, 같은 speech_id를 만드는 중이면 그 호출을 돌려준다(합치기).
        새로 시작할 때만 하루 한도를 센다. 한도에 닿았으면 None. 부르는 쪽은 실행 중인 이벤트 루프 안에 있어야 한다."""
        loop = asyncio.get_running_loop()
        with self._lock:
            entry = self._inflight.get(speech_id)
            if entry is not None and entry[0] is loop and not entry[1].done():
                self.stats["joined"] += 1
                return entry[1]
        if self._take_daily(len(text)) is not None:
            self._count("limit")
            return None
        generation = self._generation
        task = loop.create_task(self._make(name, text, speech_id, generation))
        with self._lock:
            self._inflight[speech_id] = (loop, task)

        def forget(done: "asyncio.Task[Optional[str]]") -> None:
            with self._lock:
                current = self._inflight.get(speech_id)
                if current is not None and current[1] is done:
                    del self._inflight[speech_id]

        task.add_done_callback(forget)
        return task

    async def _make(self, name: str, text: str, speech_id: str, generation: int) -> Optional[str]:
        """엔진을 한 번 불러(마감 CALL_DEADLINE_S) 캐시에 넣는다. GET이 기다리기를 그만두거나 턴이 버려져도 끝까지 돈다."""
        deadline = config.CALL_DEADLINE_S
        try:
            audio = await asyncio.wait_for(tts_engine.make(name, deadline).synthesize(text), deadline + 0.5)
        except asyncio.TimeoutError:
            self._count("failed")
            log.info("TTS failed: deadline")
            return None
        except tts_engine.TtsEngineError as error:
            self._count("failed")
            log.info("TTS failed: %s", str(error) or "engine")
            return None
        except asyncio.CancelledError:
            raise
        except Exception:  # 예외 메시지에 문장이 실릴지 몰라 버린다
            self._count("failed")
            log.info("TTS failed: engine")
            return None
        if generation != self._generation:
            return None  # 그사이 reset(새 비밀값): 옛 ID의 소리는 넣지 않는다
        if not audio or not self.cache.put(speech_id, bytes(audio), config.cache_bytes()):
            self._count("failed")
            log.info("TTS failed: %s", "empty" if not audio else "too_large")
            return None
        self._count("made")
        return speech_id

    async def speech_for(self, text: str, left_s: Optional[float] = None,
                         report: Optional[MutableMapping[str, Any]] = None) -> Optional[str]:
        """응답 글의 speech_id. 문장 단위로 잘라 캐시에서 찾고, 없는 문장의 만들기를 시작만 하고 기다리지 않는다
        (같은 문장이 두 번 나와도 한 번, 이미 만드는 중이면 합친다). 소리는 GET(audio_wait)이 기다렸다가 낸다.
        꺼짐·빈 글·글자 상한·하루 한도면 None. left_s는 예전 호출 모양을 위해 받기만 한다(턴은 기다리지 않는다).
        report에 사전을 주면 문장 수·적중·누락(sentences·hit·miss)을 적는다(글 없이 수만)."""
        name = config.engine()
        if name is None or not text:
            return None
        if len(text) > config.max_chars():
            self._count("too_long")
            return None
        parts = self.parts(name, text)
        if not parts:
            return None
        missing: Dict[str, str] = {}  # 문장 ID → 문장(같은 문장이 두 번 나와도 한 번만 만든다)
        for sentence, part_id in parts:
            if part_id not in missing and part_id not in self.cache:
                missing[part_id] = sentence
        part_ids = [part_id for _, part_id in parts]
        miss = sum(1 for part_id in part_ids if part_id in missing)
        self._note(report, len(part_ids) - miss, miss)
        if not missing:
            self._count("hit")
        for part_id, sentence in missing.items():
            if self._start(name, sentence, part_id) is None:
                return None  # 하루 한도. 이미 시작한 문장은 끝까지 받아 캐시에 넣는다
        return self._whole_id(name, text, part_ids)

    def warm_soon(self, texts: Iterable[str]) -> int:
        """여러 고정 문장을 뒤에서 만들기 시작한다(기다리지 않는다. 이미 캐시에 있거나 만드는 중이면 그대로).
        실행 중인 이벤트 루프 안에서 부른다. 새로 시작한 호출 수를 돌려준다."""
        name = config.engine()
        if name is None:
            return 0
        started = 0
        for text in texts:
            if not text or len(text) > config.max_chars():
                continue
            for sentence, speech_id in self.parts(name, text):
                if speech_id in self.cache:
                    continue
                with self._lock:
                    running = speech_id in self._inflight
                if not running and self._start(name, sentence, speech_id) is not None:
                    started += 1
        return started

    def audio(self, speech_id: str) -> Optional[bytes]:
        """지금 캐시에 있는 소리만(기다리지 않는다). 문장 하나의 ID면 캐시의 소리, 응답 ID면 문장 소리를 이어 붙인 것.
        꺼져 있거나, 캐시에 없거나, 문장 하나라도 빠졌으면 None. GET 경로는 audio_wait를 쓴다."""
        if config.engine() is None:
            return None
        audio = self.cache.get(speech_id)
        if audio is not None:
            return audio
        with self._lock:
            recipe = self._recipes.get(speech_id)
        if recipe is None:
            return None
        return self._splice(recipe)

    async def audio_wait(self, speech_id: str, wait_s: Optional[float] = None) -> Optional[bytes]:
        """GET /v1/speech/{speech_id}. 소리가 다 있으면 바로, 만드는 중인 문장이 있으면 그 호출들을 최대 wait_s(기본
        config.get_wait_s(), 3.5초)까지 기다렸다가 낸다. 넘거나, 문장 하나라도 실패했거나, 모르는 ID면 None(404).
        기다리기를 그만둬도(시간 초과·요청 끊김) 호출은 끊지 않는다(shield)."""
        if config.engine() is None:
            return None
        audio = self.cache.get(speech_id)
        if audio is not None:
            return audio
        with self._lock:
            recipe = self._recipes.get(speech_id)
        part_ids = recipe if recipe is not None else (speech_id,)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + (config.get_wait_s() if wait_s is None else wait_s)
        mine: List["asyncio.Task[Optional[str]]"] = []
        elsewhere: List[str] = []  # 다른 이벤트 루프에서 만드는 문장(시험 도구 등): 캐시를 조금씩 본다
        for part_id in dict.fromkeys(part_ids):
            if part_id in self.cache:
                continue
            with self._lock:
                entry = self._inflight.get(part_id)
            if entry is None:
                if part_id in self.cache:
                    continue  # 방금 끝났다
                return None  # 만들지도 않고 캐시에도 없다(실패·LRU가 버림·모르는 ID)
            if entry[0] is loop:
                mine.append(entry[1])
            else:
                elsewhere.append(part_id)
        try:
            if mine:
                # return_exceptions: 문장 호출이 밖에서 취소돼도(서버 종료 등) 이 GET이 취소된 것처럼 보이지 않게 한다.
                made = await asyncio.wait_for(asyncio.shield(asyncio.gather(*mine, return_exceptions=True)),
                                              max(0.0, deadline - loop.time()))
                if not all(isinstance(result, str) for result in made):
                    return None  # 문장 하나라도 못 만들었다(실패·취소)
            for part_id in elsewhere:
                while part_id not in self.cache:
                    with self._lock:
                        running = part_id in self._inflight
                    if not running:
                        return None
                    if loop.time() >= deadline:
                        raise asyncio.TimeoutError
                    await asyncio.sleep(0.02)
        except asyncio.TimeoutError:
            self._count("timeout")
            log.info("TTS timeout")
            return None
        if recipe is None:
            return self.cache.get(speech_id)
        return self._splice(recipe)

    def _splice(self, recipe: Sequence[str]) -> Optional[bytes]:
        pieces = []
        for part_id in recipe:
            piece = self.cache.get(part_id)
            if piece is None:
                return None  # 그사이 LRU가 버렸다
            pieces.append(piece)
        try:
            audio = mp3.join(pieces)
        except mp3.Mp3Error as error:
            self._count("failed")
            log.info("TTS failed: splice_%s", error)
            return None
        self._count("spliced")
        return audio

    # --- 지표 ------------------------------------------------------------------------------------

    def summary(self) -> Dict[str, Any]:
        """GET /v1/metrics/summary의 metrics.tts. 셈과 상태뿐이다(문장 글·소리·키 없음)."""
        name = config.engine()
        with self._lock:
            self._roll_day()
            stats = dict(self.stats)
            calls, chars = self._calls, self._chars
            inflight = len(self._inflight)
            pregen = dict(self.pregen)
        return {"enabled": name is not None, "engine": name, **stats, "calls_today": calls, "chars_today": chars,
                "inflight": inflight, "pinned": self.cache.pinned_count, "pregen": pregen}
