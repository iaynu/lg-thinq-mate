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
- 하루 한도에 닿으면(시작할 때 안다) speech_id를 주지 않는다(None). 엔진 실패는 GET에서 404로 드러난다. GET은 기다리는
  문장 하나라도 실패한 것을 알면 남은 문장을 기다리지 않고 바로 None(404)이다(3단계).
- 미리 데우기(warm_soon)는 줄에 넣고 한 번에 하나씩 만든다(3단계: 데우기가 엔진 풀을 채워 새 문장 응답이 줄 서다
  404가 되지 않게). 응답이 그 문장을 먼저 만들기 시작하면 데우기는 건너뛴다. 응답 호출이 도는 동안에는 데우기의 다음
  문장을 시작하지 않는다(4단계, 그 호출들이 끝나면 이어 간다).
- 시간 초과 쉼(3단계, LLM의 연속 실패 쉼과 같은 방식): GET 대기 시간 초과가 연속 config.REST_AFTER_TIMEOUTS(3)번이면
  config.REST_S(30초) 동안 캐시에 다 있는 응답에만 speech_id를 준다(없는 문장은 만들지 않고 None, 데우기도 쉰다).
  연속 수는 기다린 GET이 소리를 다 받으면 0으로 돌아가고 쉬기를 시작할 때도 0이 된다. 엔진 실패(404)는 세지도 되돌리지도
  않는다. 30초가 지나면 저절로 풀린다. TTS_TIMEOUT_REST=off면 쉬지 않는다(연속 수는 센다).
  4단계: 같은 speech_id의 GET 시간 초과는 연속 수에 한 번만 센다(셈 timeout은 GET마다). 다만 센 뒤
  counted_window_s()(QUEUE_MAX_S + CALL_DEADLINE_S + 0.5초, 호출 하나가 살 수 있는 가장 긴 시간) 안의 재수신만 "이미 셈"
  이다. 그 뒤의 같은 ID는 새 호출(엔진이 마감을 넘겨 캐시에 못 들어간 같은 글의 다음 응답)이라서 새로 센다. 쉼이 풀린 뒤
  기다린 GET의 첫 결과가 시간 초과면 셋을 기다리지 않고 바로 다시 쉬고, 소리를 다 받았으면 평소처럼 3번으로 돌아간다
  (probation).
- 문장 글과 만든 소리는 로그·지표에 남기지 않는다. 로그는 이유 코드만. 소리는 메모리 캐시(크기 상한)에만 둔다.
"""

import asyncio
import hashlib
import hmac
import json
import secrets
import threading
import time
from datetime import date, datetime, timedelta, timezone
from collections import OrderedDict, deque
from typing import Any, Callable, Deque, Dict, Iterable, List, MutableMapping, Optional, Sequence, Set, Tuple

from tts import config, engine as tts_engine, mp3
from tts.cache import SpeechCache
from tts.sentences import split_sentences

log = config.log
KST = timezone(timedelta(hours=9))
# made·failed·timeout·limit·joined는 문장(엔진 호출) 단위, hit·too_long은 응답 단위다. sentence_hit·sentence_miss는
# 응답을 찾을 때 캐시에 있던·없던 문장 수, spliced는 GET에서 문장 소리를 이어 붙여 낸 수다.
# failed_fast는 문장 하나의 실패를 알고 남은 대기 없이 404를 낸 GET 수, warmed는 데우기로 시작한 호출 수,
# rests는 시간 초과 쉼을 시작한 수, rested는 쉬는 중이라 speech_id를 주지 않은 응답 수다.
# waited는 진행 중 호출을 기다려서 소리를 다 받은 GET 수다(캐시에서 바로 낸 GET은 세지 않는다, 4단계).
# GET 셈(timeout·waited·failed_fast)은 클라이언트가 먼저 끊은 GET도 센다(서버는 끊김을 모르고 대기를 끝까지 한다).
STAT_KEYS = ("made", "hit", "timeout", "failed", "limit", "too_long", "joined", "sentence_hit", "sentence_miss",
             "spliced", "failed_fast", "warmed", "rests", "rested", "waited")
RECIPES_MAX = 4096  # 응답 ID → 문장 ID들(조립표)을 기억하는 수. 넘으면 가장 오래 안 쓴 것부터 버린다
TIMED_OUT_MAX = 256  # 연속 수에 이미 센 speech_id를 기억하는 수(소리를 받으면 비운다). 넘으면 오래된 것부터 버린다


def counted_window_s() -> float:
    """센 speech_id를 "이미 셈"으로 보는 시간(초). 호출 하나가 줄 서고(QUEUE_MAX_S) 엔진 마감(CALL_DEADLINE_S)까지 도는
    가장 긴 시간에 바깥 안전 마감의 여유 0.5초를 더한 것(_make의 wait_for와 같다). 이 안의 시간 초과는 같은 호출을 다시
    받으려던 GET이고, 이보다 늦은 같은 ID는 새 호출이다."""
    return config.QUEUE_MAX_S + config.CALL_DEADLINE_S + 0.5


class TtsService:
    def __init__(self, today: Callable[[], date] = lambda: datetime.now(KST).date(),
                 monotonic: Callable[[], float] = time.perf_counter) -> None:
        # monotonic: 쉼의 길이만 재는 단조 시계(app.clock.monotonic과 같은 perf_counter, dev-a-rules 5 예외). 시험에서 바꾼다.
        self._today = today
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self.cache = SpeechCache()
        self._generation = 0
        self._inflight: Dict[str, Tuple[asyncio.AbstractEventLoop, "asyncio.Task[Optional[str]]"]] = {}
        self._recipes: "OrderedDict[str, Tuple[str, ...]]" = OrderedDict()
        self._warm_queue: Deque[Tuple[str, str, str]] = deque()  # (엔진 이름, 문장, 문장 speech_id)
        self._warm_queued: Set[str] = set()
        self._warm_runner: Optional[Tuple[asyncio.AbstractEventLoop, "asyncio.Task[None]"]] = None
        self.pregen: Dict[str, int] = {}
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._salt = secrets.token_bytes(16)  # 재시작하면 옛 speech_id는 모두 404(캐시도 메모리뿐이다)
            self._generation += 1  # 이전 세대의 진행 중 호출은 끝나도 캐시에 넣지 않는다(데우기 줄도 멈춘다)
            self._inflight = {}
            self._recipes = OrderedDict()
            self._warm_queue = deque()
            self._warm_queued = set()
            self._warm_runner = None
            self._day: Optional[date] = None
            self._calls = 0
            self._chars = 0
            self._limit_logged = False
            self._timeouts_in_row = 0
            # 이번 연속에서 이미 센 speech_id → 센 시각(단조 시계). 센 순서대로 쌓이고 counted_window_s()가 지나면 지운다.
            self._timed_out: "OrderedDict[str, float]" = OrderedDict()
            self._rest_until: Optional[float] = None
            self._probation = False  # 쉬기를 시작했고, 그 뒤 기다린 GET이 아직 소리를 다 받지 못했다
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

    # --- 시간 초과 쉼 ------------------------------------------------------------------------------

    def _rest_left(self) -> float:
        """쉬는 중이면 남은 초, 아니면 0. 꺼졌으면(TTS_TIMEOUT_REST=off) 늘 0."""
        if not config.timeout_rest():
            return 0.0
        with self._lock:
            until = self._rest_until
        return 0.0 if until is None else max(0.0, until - self._monotonic())

    def resting(self) -> bool:
        return self._rest_left() > 0.0

    def _after_get(self, speech_id: str, timed_out: bool) -> None:
        """진행 중 호출을 기다린 GET의 결과를 센다. 소리를 다 받았으면 연속 수·센 ID·풀린 뒤 시험(probation)을 지운다.
        시간 초과면 그 speech_id를 이번 연속에서 처음 볼 때만 센다(같은 ID의 GET 여러 번은 한 번). 단 센 지
        counted_window_s()가 지난 같은 ID는 새 호출의 시간 초과라 새로 센다(지난 항목은 지운다). 쉼이 풀린 뒤의 첫
        시간 초과면(probation) 셋을 기다리지 않고 바로 다시 쉰다. 쉬는 동안의 시간 초과는 평소처럼 센다."""
        started = None
        with self._lock:
            if not timed_out:
                self._timeouts_in_row = 0
                self._timed_out.clear()
                self._probation = False
                self.stats["waited"] += 1
                return
            now = self._monotonic()
            window = counted_window_s()
            while self._timed_out and now - next(iter(self._timed_out.values())) > window:
                self._timed_out.popitem(last=False)  # 센 지 오래된 ID: 그 호출은 이미 끝났다
            if speech_id in self._timed_out:
                return  # 이미 센 ID(같은 호출의 소리를 다시 받으려던 GET)
            self._timed_out[speech_id] = now
            while len(self._timed_out) > TIMED_OUT_MAX:
                self._timed_out.popitem(last=False)
            rest_on = config.timeout_rest()
            if (rest_on and self._probation and self._rest_until is not None and now >= self._rest_until):
                started = "again"
            else:
                self._timeouts_in_row += 1
                if self._timeouts_in_row >= config.REST_AFTER_TIMEOUTS and rest_on:
                    started = "row"
            if started is not None:
                self._rest_until = now + config.REST_S
                self._timeouts_in_row = 0
                self._probation = True
                self.stats["rests"] += 1
        if started == "row":
            log.warning("TTS 시간 초과가 연속 %d번: %d초 동안 캐시에 다 있는 응답에만 소리를 준다",
                        config.REST_AFTER_TIMEOUTS, int(config.REST_S))
        elif started == "again":
            log.warning("TTS 쉼이 풀린 뒤 첫 GET도 시간 초과: 다시 %d초 동안 캐시에 다 있는 응답에만 소리를 준다",
                        int(config.REST_S))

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
            # 엔진이 마감을 실제 시작부터 재므로(줄 서는 시간 QUEUE_MAX_S 별도) 바깥 안전 마감은 둘을 더한 것이다.
            audio = await asyncio.wait_for(tts_engine.make(name, deadline).synthesize(text),
                                           config.QUEUE_MAX_S + deadline + 0.5)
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
        report에 사전을 주면 문장 수·적중·누락(sentences·hit·miss)을 적는다(글 없이 수만).
        시간 초과 쉼 동안은 캐시에 없는 문장이 있으면 만들지 않고 None이다(report의 rest가 True)."""
        return self._speech_for(text, report)

    def start_for(self, text: str) -> Optional[str]:
        """턴 없이 서버가 읽는 문장(REST 응답의 reply)용 speech_for의 동기판: 캐시에 있으면 그 ID, 없으면 만들기를
        시작만 하고 ID를 바로 준다(기다리지 않는다. 소리는 GET이 기다렸다가 낸다). 꺼짐·빈 글·글자 상한·하루 한도·
        쉬는 중이면 None. 실행 중인 이벤트 루프 밖(스레드 풀 등)에서 불리면 만들 수 없으므로 cached와 같다."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return self.cached(text)
        return self._speech_for(text, None)

    def _speech_for(self, text: str, report: Optional[MutableMapping[str, Any]]) -> Optional[str]:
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
        elif self.resting():
            self._count("rested")
            if report is not None:
                report["rest"] = True
            return None  # 쉬는 중: 새 문장은 만들지 않는다(화면·셸이 바로 단말 TTS로 읽는다)
        for part_id, sentence in missing.items():
            if self._start(name, sentence, part_id) is None:
                return None  # 하루 한도. 이미 시작한 문장은 끝까지 받아 캐시에 넣는다
        return self._whole_id(name, text, part_ids)

    def warm_soon(self, texts: Iterable[str]) -> int:
        """여러 고정 문장을 뒤에서 만들도록 줄에 넣는다(기다리지 않는다. 이미 캐시에 있거나 만드는 중이거나 줄에 있으면
        그대로). 줄은 한 번에 하나씩 만든다(엔진 풀을 하나 넘게 차지하지 않는다). 쉬는 중이면 넣지 않는다.
        실행 중인 이벤트 루프 안에서 부른다. 새로 줄에 넣은 문장 수를 돌려준다."""
        name = config.engine()
        if name is None or self.resting():
            return 0
        loop = asyncio.get_running_loop()
        queued = 0
        for text in texts:
            if not text or len(text) > config.max_chars():
                continue
            for sentence, speech_id in self.parts(name, text):
                if speech_id in self.cache:
                    continue
                with self._lock:
                    if speech_id in self._inflight or speech_id in self._warm_queued:
                        continue
                    self._warm_queue.append((name, sentence, speech_id))
                    self._warm_queued.add(speech_id)
                queued += 1
        with self._lock:
            runner = self._warm_runner
            if self._warm_queue and (runner is None or runner[0] is not loop or runner[1].done()):
                task = loop.create_task(self._warm_run(self._generation))
                self._warm_runner = (loop, task)
        return queued

    async def _warm_run(self, generation: int) -> None:
        """데우기 줄을 하나씩 만든다. 응답이 먼저 만들기 시작한 문장은 건너뛰고(합치지 않는다), 쉬기·하루 한도·
        재설정이면 남은 줄을 버린다. 응답 호출이 도는 동안에는 다음 문장을 시작하지 않고 그 호출들이 끝나기를 기다린다
        (4단계). 만드는 호출은 기다리기만 한다(이 작업이 멈춰도 그 호출은 취소되지 않는다)."""
        loop = asyncio.get_running_loop()
        while True:
            await self._replies_done(loop, generation)
            with self._lock:
                if generation != self._generation or not self._warm_queue:
                    return
                name, sentence, speech_id = self._warm_queue.popleft()
                self._warm_queued.discard(speech_id)
                running = speech_id in self._inflight
            if running or speech_id in self.cache:
                continue
            if self.resting():
                self._drop_warm(generation)
                return
            task = self._start(name, sentence, speech_id)
            if task is None:  # 하루 한도
                self._drop_warm(generation)
                return
            self._count("warmed")
            await asyncio.wait([task])  # 끝날 때까지(성공·실패 모두) 다음 문장을 시작하지 않는다

    async def _replies_done(self, loop: asyncio.AbstractEventLoop, generation: int) -> None:
        """이 루프에서 도는 다른 호출(응답 호출)이 없을 때까지 기다린다. 데우기는 자기 호출이 끝난 뒤에만 여기 오므로
        진행 중 호출은 모두 응답(또는 준비 질문) 호출이다. 기다리기만 하고 취소하지 않는다. 재설정이면 바로 돌아간다."""
        while True:
            with self._lock:
                if generation != self._generation:
                    return
                busy = [task for owner, task in self._inflight.values() if owner is loop and not task.done()]
            if not busy:
                return
            await asyncio.wait(busy)

    def _drop_warm(self, generation: int) -> None:
        with self._lock:
            if generation == self._generation:
                self._warm_queue.clear()
                self._warm_queued.clear()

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
        문장 하나의 실패를 알면 남은 문장을 기다리지 않고 바로 None이다(failed_fast). 기다리기를 그만둬도(시간 초과·
        실패·요청 끊김) 호출은 끊지 않는다(asyncio.wait는 기다리는 호출을 취소하지 않는다). 기다린 GET의 시간 초과는
        연속 수에 세고(시간 초과 쉼, 같은 speech_id는 한 번), 다 받으면 연속 수를 0으로 돌리고 waited를 센다."""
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
            pending: Set["asyncio.Task[Optional[str]]"] = set(mine)
            while pending:
                left = deadline - loop.time()
                if left <= 0:
                    raise asyncio.TimeoutError
                # 하나가 끝날 때마다 본다: 실패(None·예외·밖에서 취소)면 남은 대기 없이 404. 기다리는 호출은 취소하지 않는다.
                done, pending = await asyncio.wait(pending, timeout=left, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    if task.cancelled() or task.exception() is not None or not isinstance(task.result(), str):
                        self._count("failed_fast")
                        return None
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
            self._after_get(speech_id, timed_out=True)
            return None
        audio = self.cache.get(speech_id) if recipe is None else self._splice(recipe)
        if audio is not None and (mine or elsewhere):
            self._after_get(speech_id, timed_out=False)  # 기다린 호출이 제때 다 끝났다: 연속 시간 초과를 0으로
        return audio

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
            warm_queue = len(self._warm_queue)
            timeouts_in_row = self._timeouts_in_row
            probation = self._probation
        rest_left = self._rest_left()
        rest = {"on": config.timeout_rest(), "resting": rest_left > 0.0, "left_s": round(rest_left, 1),
                "timeouts_in_row": timeouts_in_row, "after": config.REST_AFTER_TIMEOUTS, "rest_s": config.REST_S,
                "probation": probation and config.timeout_rest()}
        return {"enabled": name is not None, "engine": name, **stats, "calls_today": calls, "chars_today": chars,
                "inflight": inflight, "warm_queue": warm_queue, "pinned": self.cache.pinned_count, "pregen": pregen,
                "rest": rest}
