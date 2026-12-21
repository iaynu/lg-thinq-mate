# TTS 미리 생성 문장 열거 (작업 C)

서버가 읽을 수 있는 안내 문장을 코드·데이터에서 늘어놓아 `tts/pregen_texts_enumerated.txt`로 만든다. **소리는 만들지 않는다.**
소리 만들기는 비용이 들고 키가 필요해서 주인이 직접 실행한다.

## 쓰는 법 (server/ 에서)

```powershell
# 1) 먼저 표만 본다(파일을 안 쓴다, 비용 없음)
python -m scripts.enumerate_pregen_texts --table --places all

# 2) 목록 파일을 쓴다(소리는 안 만든다). 기본: places=all, 시각 간격 10분, 한 문장 조합 상한 5000
python -m scripts.enumerate_pregen_texts --write

# 3) 지금 파일이 코드·데이터와 맞는지(머리 줄의 조건으로 다시 만들어 비교)
python -m scripts.enumerate_pregen_texts --check

# 4) 소리를 만든다(주인이 실행: OpenAI 호출, 비용 발생, 키 필요)
python -m scripts.pregen_tts --texts-only --texts tts/pregen_texts_enumerated.txt        # 어림만(비용 없음)
python -m scripts.pregen_tts --run --texts-only --texts tts/pregen_texts_enumerated.txt  # 실제 생성
```

서버에는 `TTS_PREGEN_DIR=tts_pregen`과 `TTS_PREGEN_TEXTS=<목록 파일 하나>`를 준다. 서버는 목록 파일을 **하나만** 받으므로,
기존 목록(`pregen_texts_unified.txt` 등)과 이 목록을 함께 쓰려면 한 파일로 이어 붙인다: **합친 목록 `tts/pregen_texts_all.txt`**(`python scripts/make_all_pregen_texts.py`, 확인 `--check`). start-demo.ps1의 unified·llm-unified가 이 파일과 `TTS_CACHE_MB=256`을 쓴다(합친 소리 약 211MB라 128MB로는 일부만 올라간다). (같은 소리 폴더 `tts_pregen`에는 두 목록의 소리가 함께 쌓이지만, 서버가 올리는 것은 `TTS_PREGEN_TEXTS`에 적힌 글뿐이다).

옵션: `--places spec|places216|all`(장소 이름을 읽을 지역 파일), `--time-step N`(시각 값 간격 분), `--max-per-sentence N`(한 문장의 조합 상한), `--out 경로`.

## 어떻게 늘어놓나

1. `nlu/templates.py`의 템플릿과 `app/core.py`의 모드 안내를 **문장 단위로 자르고**(서버 캐시와 같은 `tts.sentences.split_sentences`) 자리표시(`{…}`)가 든 문장만 본다.
2. 문장 하나에 든 자리표시마다 값 목록을 곱한다.

| 자리표시 | 값 |
|---|---|
| `name`, `place`, `first`, `second`, `saved`, `via` | 지역 파일의 장소 이름(부르는 이름: `…점` 뺌, `app.course_speech.spoken_place_name`). `name`은 목적지 이름도 |
| `home`, `home_via`, `eta`, `direct` | 10:00~23:59를 `--time-step`분 간격으로, `app.times.label`로 말하기 표현(오후 1시 30분) |
| `wait`, `drive`, `stay` | 분 몇 가지(5~60) |
| `rank` | 1~5 |
| `theme` | `travel/engine/policy.py`의 주제 제목 |

조사(이/가, 을/를, 는/은, 으로/로)는 서버와 같은 코드(`nlu.templates._Word`)로 붙인다. 이미 고정 문장·기존 목록(spec·places216·unified·script·demo)에 있는 문장은 새 문장에서 뺀다.

## 문장 수·비용 표 (이 저장소의 지역 파일 기준)

비용은 `scripts/pregen_tts.py`의 어림(분당 0.015달러, 글자당 0.12초, **[확인 필요]**)이다. "새 문장"은 기존 목록·고정 문장 155개를 뺀 수.

`--places all`(spec 17곳 + 216곳 = 장소 이름 229개, 목적지 이름 36개), 한 문장 조합 상한 5000:

| 시각 간격 | 새 문장 | 새 글자 수 | 소리 약(분) | 비용 어림(달러) | 건너뛴 문장 틀 |
|---|---|---|---|---|---|
| 30분 | 2,838 | 62,662 | 125 | 1.88 | 7 |
| **10분(기본)** | **3,172** | **69,720** | **139** | **2.09** | 7 |
| 5분 | 3,673 | 80,215 | 160 | 2.41 | 7 |
| 1분 | 7,695 | 164,457 | 329 | 4.93 | 7 |

`--places spec`(17곳)만이면 조합이 작아 장소 × 시각 문장까지 들어온다(상한 5000): 30분 2,085개·1.997달러, 10분 5,275개·5.40달러. 상한을 100000으로 올려 **장소 × 시각이 한 문장에 든 것까지 모두** 넣으면 spec 10분 간격 46,099개·약 69.5달러, all 10분 간격 154,145개·약 190달러다. `--table`이 두 상한 행을 함께 보여 준다(상한을 넘는 문장 틀은 건너뛰므로 간격이 촘촘해지면 오히려 줄 수 있다).

건너뛰는 문장 틀(기본 상한): `rec.many.noq`(장소 × 장소), `rest.offer.announce`(장소 × 시각), `rest.compare`의 분·시각 곱, `course.preview.via_saved`·`course.preview.via`(장소 × 시각), `ask.time_choice`(시각 말), 시각 말 통째(`readback`). 이 문장은 미리 만든 소리가 없어 평소처럼 서버 TTS가 실시간으로 만들거나 단말 소리로 간다. `--table`이 틀별 조합 수를 보여 준다.

## 한계 (정직하게)

- **시각은 간격 값만** 만든다. 엔진이 내는 시각이 그 값이 아니면(예: 13:34) 미리 만든 소리를 못 찾는다. 분 단위 전부(`--time-step 1`)는 문장이 크게 늘어난다. 실제로 나온 시각을 모으는 길은 기존 흐름 시험 기반 목록(`make_spec_pregen_texts.py` 등)이 맞다.
- 장소 이름은 지역 파일의 **모든 곳**(카페 아닌 곳 포함)이라 실제로 나올 수 있는 것보다 많은 상한이다(예: `rest.offer`의 `place`는 카페여야 한다).
- 기존 목록이 대본 흐름에서 **실제로 읽은 문장**을 뽑은 것이라면, 이 목록은 **나올 수 있는 문장의 조합**이다. 둘은 겹치지만 같지 않다.
- 요청 문서에는 "현재 unified 147문장"이라고 적혀 있었다. 이 저장소의 `tts/pregen_texts_unified.txt`는 줄 수 38(머리 4줄 포함)이고, 문장으로 자른 고정 문장·기존 목록 전체는 155문장이다. 147의 근거 파일은 확인하지 못했다(다른 브랜치일 수 있다).
