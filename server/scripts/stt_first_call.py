"""서버 STT 첫 실제 호출 점검. 주인이 직접 실행한다(봇은 부르지 않는다). 기본은 dry-run: 네트워크 없이 보낼 요청의 모양만 본다.

  python -m scripts.stt_first_call --wav 녹음.wav            # dry-run (키도 필요 없다)
  python -m scripts.stt_first_call --wav 녹음.wav --run      # 실제로 한 번 부른다(OPENAI_API_KEY 필요, 비용이 든다)
  python -m scripts.stt_first_call --wav 녹음.wav --run --show-text   # 받아쓴 글도 터미널에 본다

--wav는 16kHz 모노 PCM16 WAV(15초 이하). 키는 환경 변수 OPENAI_API_KEY에서만 읽고 출력하지 않는다.
--run이 없으면 아무것도 보내지 않는다. 받아쓴 글은 --show-text를 줄 때만 출력하고, 어디에도 저장하지 않는다.
출력: 요청 칸 이름, 크기, 지연(ms), 글자 수. 확인할 것은 설계 메모 6절의 [확인 필요] 세 가지다:
 (1) 배열 칸(languages[], keywords[])을 서버가 받는지  (2) 응답 usage의 모양(초/토큰)  (3) 단가 단위.
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path

from scripts import keyenv
from stt import config, engine, hints as hint_rules, wav as stt_wav


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="서버 STT 첫 실제 호출 점검(기본 dry-run)")
    parser.add_argument("--wav", required=True, help="16kHz 모노 PCM16 WAV 파일")
    parser.add_argument("--run", action="store_true", help="실제로 OpenAI를 한 번 부른다(없으면 dry-run)")
    parser.add_argument("--hint", action="append", default=[], help="keywords 힌트(장소 이름, 최대 3개)")
    parser.add_argument("--show-text", action="store_true", help="받아쓴 글을 터미널에 출력한다")
    args = parser.parse_args(argv)
    keyenv.load_keys(("OPENAI_API_KEY",))  # 저장소 루트 .env(이미 있는 환경 변수가 먼저)

    data = Path(args.wav).read_bytes()
    if len(data) > config.MAX_BYTES:
        print("파일이 %d바이트라 서버 상한(%d)을 넘는다" % (len(data), config.MAX_BYTES))
        return 2
    try:
        audio_ms = stt_wav.duration_ms(data)
    except stt_wav.WavError as error:
        print("WAV가 약속한 형식(16kHz 모노 PCM16)이 아니다: %s" % error)
        return 2
    hints = hint_rules.clean(args.hint)
    fields = engine.request_fields(hints, config.prompt(), config.model())
    body, content_type = engine.multipart(fields, data)
    print("녹음 %dms, %d바이트 / 요청 본문 %d바이트 / %s" % (audio_ms, len(data), len(body), content_type.split(";")[0]))
    print("칸: " + ", ".join(name for name, _ in fields) + ", file")
    print("추정 비용 %.5f달러 (단가 %s달러/분, 확정 아님)" % (audio_ms / 60000.0 * config.usd_per_minute(), config.usd_per_minute()))
    if not args.run:
        print("dry-run: 아무것도 보내지 않았다. 실제 호출은 --run")
        return 0
    key = config.api_key()
    if key is None:
        print("OPENAI_API_KEY가 없다(저장소 루트 .env 또는 환경 변수). 호출하지 않았다")
        return 2
    started = time.monotonic()
    try:
        transcript = asyncio.run(engine.openai_transcribe(data, hints, config.prompt(), key, config.timeout_s(),
                                                          config.model()))
    except engine.SttEngineError as error:
        print("실패: %s (%dms)" % (error, (time.monotonic() - started) * 1000))
        return 1
    print("성공: %dms, 글자 %d개, usage 초 단위 %s" % ((time.monotonic() - started) * 1000, len(transcript.text),
                                              transcript.billed_s if transcript.billed_s is not None else "없음/다른 모양"))
    if args.show_text:
        print(transcript.text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
