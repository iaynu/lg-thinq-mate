# TTS 청취 테스트 키트

길목이 실제로 말할 문장 12개를 후보 목소리 4개로 만들어서 **첫 소리 시간**을 재고, **이름을 가린 채 들으며 1~5점**을 매기는 도구입니다. 파이썬 3.9 이상이면 되고 **설치할 것이 없습니다**(표준 라이브러리만 씁니다).

- 후보: Google Chirp 3 HD(`Kore`, `Charon`), OpenAI gpt-4o-mini-tts(`marin`, `cedar`), Azure AI Speech(`ko-KR-InJoonNeural`, `ko-KR-SunHiNeural`), ElevenLabs Flash v2.5(음성 ID는 직접 넣음)
- 기본은 **dry-run**입니다. 아무것도 부르지 않고 계획만 보여 줍니다. 돈이 드는 호출은 `--run`을 붙였을 때만, **주인이 직접** 합니다.
- 키는 환경 변수로만 읽습니다. 화면·로그·파일 어디에도 키 값은 남지 않습니다(이름만 나옵니다).

## 1. 준비

| 엔진 | 환경 변수 | 비고 |
|---|---|---|
| OpenAI | `OPENAI_API_KEY` | STT에 쓰는 키와 같은 것 |
| Google | `GOOGLE_API_KEY` **또는** `GOOGLE_ACCESS_TOKEN` | GCP 프로젝트에서 Text-to-Speech API를 켜야 합니다. API 키가 Chirp 3 HD에서 안 되면 `gcloud auth print-access-token` 값을 `GOOGLE_ACCESS_TOKEN`에 넣습니다. |

| Azure | `AZURE_SPEECH_KEY` **그리고** `AZURE_SPEECH_REGION` | Azure 포털의 Speech 리소스 "키 및 엔드포인트"에서 키와 리전(예 `koreacentral`)을 복사. 리전이 없으면 키가 없는 것으로 봅니다. 월 50만 자 무료 |
| ElevenLabs | `ELEVENLABS_API_KEY` 그리고 `ELEVENLABS_VOICE_IDS`(쉼표) | 음성 ID는 **기본값이 없습니다**(한국어에 어울리는 ID를 확신할 수 없어 지어내지 않았습니다). ElevenLabs 화면에서 한국어로 들어 보고 ID를 복사해 넣으세요. 비어 있으면 안내만 하고 그 엔진은 건너뜁니다 |

PowerShell 예(이 창에서만 유효):

```powershell
$env:OPENAI_API_KEY = "여기에 키"
$env:GOOGLE_API_KEY = "여기에 키"
$env:AZURE_SPEECH_KEY = "여기에 키"
$env:AZURE_SPEECH_REGION = "koreacentral"
$env:ELEVENLABS_API_KEY = "여기에 키"
$env:ELEVENLABS_VOICE_IDS = "음성ID1,음성ID2"
```

**어떤 엔진이 도나**: `--engines`를 안 주면 `google,openai`(기본, 키가 없으면 그 엔진은 건너뜀)에 **키가 이미 설정된 Azure·ElevenLabs가 자동으로 더해집니다**(ElevenLabs는 키와 음성 ID가 다 있어야 호출). 명시하고 싶으면 `--engines azure,elevenlabs`. 키(또는 음성 ID)가 없는 엔진은 "키 없음" 안내를 내고 건너뛰며, 부를 엔진이 하나도 없을 때만 멈춥니다.

## 2. 실행 순서

`tools/tts-test-kit` 폴더에서 실행합니다.

```powershell
python run_kit.py                  # 1) dry-run: 읽을 문장, 글자 수, 호출 수, 예상 비용만 출력
python run_kit.py --fake           # 2) 가짜 응답으로 끝까지 연습(키 필요 없음): 측정·파일 저장·듣기 화면
python run_kit.py --run            # 3) 실제 호출(유료). 키가 있어야 하고, 먼저 계획을 한 번 더 보여 줍니다
```

새 엔진만 먼저 보려면(PowerShell):

```powershell
python run_kit.py --engines azure,elevenlabs                          # dry-run: 키 상태·호출 수·예상 비용
python run_kit.py --fake --engines google,openai,azure,elevenlabs      # 가짜 연습(ElevenLabs는 가짜 음성 이름 사용)
python run_kit.py --run --engines azure,elevenlabs --lines L01,L05 --repeats 1   # 실제 호출(유료일 수 있음)
```

처음에는 적게 돌려 보세요: `python run_kit.py --run --lines L01,L05 --repeats 1` (호출 8번).

| 옵션 | 뜻 |
|---|---|
| `--engines google,openai,azure,elevenlabs` | 엔진 고르기(기본: google·openai + 키가 있는 azure·elevenlabs) |
| `--voices "google=Kore,Puck;openai=marin,cedar;azure=ko-KR-SunHiNeural;elevenlabs=<id>,<id>"` | 음성 바꾸기(엔진 사이는 `;`, 음성 사이는 `,`) |
| `--lines L01,L05` | 문장 일부만 |
| `--repeats 5` | 문장마다 반복(기본 5, 중앙값을 냅니다) |
| `--out 폴더` | 결과 폴더(기본 `out/`, 저장소에 올라가지 않습니다) |
| `--seed 1` | 가려 듣기 순서를 섞는 씨앗 |
| `--variants v0,v1,v2,v3` | OpenAI 말투·표기 변형(아래 11절). `openai`에만 적용, 안 주면 기존 동작 |
| `--variants-file 파일` | 변형 문구 파일(기본 `variants.json`) |
| `--no-device` | 듣기 화면에 기기 내장 음성 샘플을 넣지 않음(기본은 넣음, 아래 8절) |
| `--import-audio 폴더` | 폰으로 녹음한 `L01.*`~`L12.*`를 듣기 화면에 더함(아래 8절) |

결과가 나오면:

1. `out/listen.html`을 브라우저로 열어 듣고 점수를 매깁니다(인터넷 필요 없음, 파일 하나만 옮겨도 됩니다).
2. 화면 위 **[점수 내려받기]**로 `ratings.json`을 저장합니다.
3. `python run_kit.py --score ratings.json` → 엔진·음성별 평균 점수가 나옵니다(이때 정답표 `out/answer_key.json`이 쓰입니다).

## 3. 대사 고치기

`lines.json`의 `text`가 실제로 읽는 글입니다. 고치거나 더해도 됩니다(`id`는 겹치면 안 됩니다). `speak`를 더하면 `text` 대신 그 글을 읽습니다. 읽는 방식 고정용입니다. 예: `"speak": "지에스 이십오 양평역점"`. OpenAI는 발음 사전이 없어서 이렇게 표기를 바꿔 보내야 하고, Google은 IPA 발음 사전을 쓸 수 있습니다(이 키트는 쓰지 않음).

12개 구성: 되묻기 2, 확정 질문 2, 추천 안내 3(장소 이름 포함), 시각이 든 문장 2, 영어·숫자 섞인 이름 2, 긴 문장 1. 서버 문장(`server/nlu/templates.py`)에 장소 이름(`양평 카페 봄`, `양평 전시관`, `양평역 공원`: 서버 골든·스텁에서 쓰는 이름)과 시각을 넣어 만들었습니다.

## 4. 예상 비용 계산

dry-run이 계산해 줍니다. 계산식(모두 **어림**이고, 가격은 비교 보고서 2026-12-09 기준이라 실제는 각 콘솔에서 확인하세요):

- 호출 수 = 문장 수 × 음성 수(엔진당 2) × 반복 수. 기본 12 × 4 × 5 = **240번**
- 보낼 글자 수 = 문장 글자 합(379자) × 음성 수 × 반복 수 = 엔진당 3,790자
- Google: 월 100만 자까지 무료. 넘으면 100만 자당 $30 → 이 테스트는 **$0**
- OpenAI: 글자 → 토큰(글자당 약 0.5토큰) × $0.60/100만 토큰 + 소리 길이(초당 약 5글자) × 분당 $0.015 → 이 테스트는 **약 $0.19**
- Azure: 월 50만 자까지 무료, 넘으면 100만 자당 약 $15(어림) → 이 테스트는 엔진당 3,790자라 **약 $0**
- ElevenLabs: 글자당 크레딧 약 0.5(Flash, 어림) × 크레딧 단가 약 $0.0002(요금제마다 다름, 어림) → dry-run이 "크레딧 약 N개, 어림"으로 보여 줍니다. 무료 요금제는 월 크레딧이 작으니(약 1만) 줄여서 돌리세요.
- 줄이려면 `--repeats 1`(약 $0.04)이나 `--lines`.

## 5. 결과 읽는 법 (`out/`)

| 파일 | 내용 |
|---|---|
| `results.csv` | 문장 × 음성마다 한 줄: `first_median_s`(첫 소리까지 중앙값), `total_median_s`(전체), `ok_runs`(성공 수), `meets_0.5s`(첫 소리 0.5초 이하면 O), `first_kind`, `error` |
| `results_raw.csv` | 호출마다 한 줄(반복 전체와 실패 이유) |
| `audio/` | 문장 × 음성마다 첫 성공 소리 파일 |
| `listen.html` | 가려 듣기 화면(소리가 안에 들어 있는 한 장) |
| `answer_key.json` | 샘플 이름(S01가 …) → 엔진·음성. **듣기 전에는 열지 마세요**. 내장 음성은 `engine: device`, `voice: 내장(기기 기본)`(파일 없음), 녹음은 `engine: device_rec`, `voice: 폰 녹음` |
| `score.txt` | `--score` 결과를 UTF-8(BOM)로 남긴 것 |

주의해서 볼 것:

- `first_kind`가 `stream`이면 첫 소리 조각이 오는 시간, `full_response`면 **응답 전체가 오는 시간**입니다. Google은 이 키트에서 REST 한 번 호출이라 `full_response`이고, OpenAI는 조각을 흘려 보내서 `stream`입니다. 그래서 둘의 첫 소리 숫자를 그대로 비교하면 Google이 불리합니다. 서버에 쓸 Google 스트리밍(`StreamingSynthesize`)의 첫 소리 시간은 이 키트로 재지 못합니다(다음 지시).
- **Azure·ElevenLabs는 `stream`으로 적히지만 같은 뜻이 아닐 수 있습니다.** 이 키트는 응답을 조각으로 읽어 첫 조각 시간을 잽니다. ElevenLabs는 `/stream` 주소라 진짜 스트리밍이 맞을 가능성이 높고, Azure는 서버가 조각으로 보내는지 확인하지 못했습니다(아래 [확인 필요]). `first_median_s`와 `total_median_s`가 거의 같으면 사실상 `full_response`로 보세요. 엔진끼리 첫 소리를 비교할 때는 `first_kind`가 같은 것끼리만 맞붙이세요.
- MP3의 첫 조각은 짧은 머리 부분일 수 있어 실제 "소리"보다 약간 이르게 나올 수 있습니다.
- 자연스러움은 숫자가 아니라 귀로 정합니다. 점수는 문장 12개 × 후보 4개의 작은 표본입니다.
- 가짜 모드(`--fake`)의 소리는 사인파이고 지연 숫자는 의미가 없습니다. 연습용입니다.

## 6. 확인하지 못한 것 [확인 필요]

공식 문서를 읽고 만들었지만 실제 호출은 하지 않았습니다. 처음 `--run`에서 확인하세요.

1. **Google REST 모양**: 주소 `https://texttospeech.googleapis.com/v1/text:synthesize`와 JSON 이름(camelCase)은 문서 페이지의 파이썬 예에 없어 알려진 REST 모양을 따랐습니다.
2. **Google 음성 `Kore`·`Charon`이 ko-KR에서 되는지**: 문서에는 이름 30개 표만 있고 로캘별 목록이 없습니다. 안 되면 `--voices`로 다른 이름을 고르세요.
3. **Google API 키로 Chirp 3 HD 호출이 되는지**: 안 되면 `GOOGLE_ACCESS_TOKEN`을 쓰세요.
4. **Google 첫 소리**: 위 5절 참고(스트리밍 아님).
5. **OpenAI 한국어에 어울리는 음성**: 문서에 한국어 추천이 없습니다(`marin`·`cedar`는 문서가 품질 좋다고 권한 음성). 억양은 들어 보고 판단하세요.
6. **OpenAI gpt-4o-mini-tts 종료 예고**: 문서에 **2027-01-06 종료**(실시간 API의 새 모델로 이전 안내)라고 적혀 있습니다. 시연(12월)에는 쓸 수 있지만, 서버에 오래 쓸 엔진으로 정하기 전에 확인이 필요합니다.
7. **가격·무료량**: 위 4절은 비교 보고서의 숫자이고, 글자당 토큰·말하는 속도는 어림입니다.
8. **장소 이름 목록**: 보고서가 말한 "STT 키트의 장소 목록"을 이 저장소에서 찾지 못해, 서버 골든·스텁의 장소 이름과 보고서 예시 이름을 썼습니다. 다른 이름을 쓰려면 `lines.json`을 고치세요.

새 엔진(Azure·ElevenLabs) 관련, 실제 호출 없이 만들어서 못 확인한 것:

9. **Azure**: REST 주소·머리글·SSML 모양과 출력 형식 이름(`audio-24khz-96kbitrate-mono-mp3`)은 알려진 모양을 따랐고 공식 문서로 다시 확인하지 못했습니다. 응답이 조각으로 오는지(첫 소리 시간이 진짜 스트리밍인지), 리전 이름, 두 음성 이름이 유효한지, SSML 발음 사전 사용법(이 키트는 안 씀)은 처음 `--run`에서 확인하세요. 4xx가 나면 `results_raw.csv`의 `status` 칸에 이유가 남습니다.
10. **ElevenLabs**: 주소(`/v1/text-to-speech/{voice_id}/stream?output_format=mp3_44100_128`), 본문의 `language_code: "ko"` 지원 여부(안 되면 400이 나니 `engines/elevenlabs.py`에서 그 줄을 빼세요), 한국어에 어울리는 음성 ID, 크레딧 배율·단가는 확인하지 못했습니다. 기본 음성 ID는 일부러 비워 뒀습니다.
11. **새 엔진 가격**: Azure 무료 월 50만 자·유료 약 $15/100만 자, ElevenLabs 글자당 0.5크레딧·크레딧 단가 $0.0002는 모두 어림입니다. 각 콘솔에서 확인하세요.

## 7. 시험

```powershell
python -m unittest discover -s tests
```

가짜 응답만 씁니다(키·네트워크·유료 호출 없음).

## 8. 기기 내장 TTS(안드로이드) 비교

**내장 음성(자동, 호출 없음)**: `listen.html`에는 기본으로 12문장마다 "내장 음성" 샘플이 한 개씩 섞여 들어갑니다. 소리 파일이 아니라, 화면이 열린 기기가 브라우저의 `speechSynthesis`(lang ko-KR, 한국어 음성 중 첫 번째)로 직접 읽습니다. 안드로이드 크롬이면 폰에 설치된 TTS 엔진이 읽습니다. 다른 샘플처럼 이름이 가려지고(`S01다` 식) 순서도 섞입니다. 정답표에는 `engine=device`, `voice=내장(기기 기본)`으로 기록됩니다.

- 한국어 음성이 없으면 화면 위에 안내가 뜨고 그 샘플들은 건너뜁니다(진행 칸의 전체 개수도 줄어듭니다).
- 어떤 음성이 읽었는지는 화면 **맨 아래** "내장 음성 이름 보기" 버튼을 눌러야 보입니다(다 듣고 점수를 매긴 뒤에). 점수를 내려받으면 `ratings.json`에 `_device_voice`로 같이 들어가고 `--score`가 한 줄로 보여 줍니다.
- 빼려면 `--no-device`. PC 크롬·엣지에서도 열리지만 그때는 PC의 한국어 음성이 읽습니다.

**폰 녹음 가져오기(보조)**: 폰의 TTS 설정에서 12문장을 읽게 해 녹음하고, 파일 이름을 `L01.m4a`, `L02.m4a` … `L12.m4a`로 맞춰 한 폴더에 둡니다(id가 같으면 확장자는 `wav`, `mp3`, `m4a`, `ogg`, `aac`, `webm` 등 무엇이든 됩니다. AMR·3gp는 크롬이 못 틀 수 있으니 피하세요).

```powershell
python run_kit.py --fake --import-audio C:\녹음폴더          # 연습: 가짜 소리 + 내장 음성 + 녹음
python run_kit.py --run --import-audio C:\녹음폴더           # 실제 호출 + 녹음(유료)
python run_kit.py --import-audio C:\녹음폴더                 # 호출 없이: out/에 이미 있는 결과에 내장 음성·녹음만 더해 listen.html을 다시 만듦
```

세 번째 방법은 이미 OpenAI·Google 소리를 만들어 둔 `out/`에 더할 때 씁니다(다시 부르지 않음). 샘플 이름(`S01가`…)이 바뀔 수 있으니 **점수를 매기기 전에** 하세요. 없는 파일은 경고만 내고 건너뜁니다. 녹음은 `engine=device_rec`, `voice=폰 녹음`으로 기록되어 `--score`에 따로 나옵니다.

`--score`는 `device/내장(기기 기본)`, `device_rec/폰 녹음`도 다른 엔진처럼 평균을 냅니다. 출력이 파이프·파일로 갈 때는 UTF-8로 내보내고(PowerShell 5.1의 cp949에서 깨지던 문제), 같은 내용을 `out/score.txt`(UTF-8 BOM)에도 남깁니다. 그래도 콘솔이 깨져 보이면 `score.txt`를 열거나 `chcp 65001`을 먼저 실행하세요.

## 9. 폰(안드로이드 크롬)에서 listen.html 여는 법

1. **파일 옮기기**: PC에서 `out/listen.html` 한 개만 폰으로 보내면 됩니다(소리가 안에 들어 있어 인터넷도 필요 없음). USB 케이블로 폰의 `Download` 폴더에 복사하거나, 본인에게 카카오톡 "나와의 채팅"·이메일·구글 드라이브로 보내 폰에서 내려받으세요. 파일 크기는 소리 때문에 수 MB~수십 MB입니다.
2. **열기**: 폰의 **크롬**에서 주소창에 `file:///sdcard/Download/listen.html`을 입력합니다. 안 열리면 "내 파일"(또는 파일 앱)에서 `listen.html`을 눌러 "Chrome으로 열기"를 고르세요. 삼성 인터넷 등 다른 브라우저는 음성 읽기를 못 할 수 있으니 크롬을 권합니다.
3. **소리 켜기**: 폰 **미디어 볼륨**을 올리고(무음·방해금지 모드를 끄고 볼륨 버튼으로 미디어 볼륨 확인), 블루투스 이어폰이 연결돼 있으면 소리가 그쪽으로 갑니다. 처음 ▶ 듣기를 누르기 전에는 소리가 나지 않는 게 정상입니다(자동 재생 안 함).
4. **한국어 음성이 없다고 나오면**: 폰 설정 > 일반(또는 접근성) > 텍스트 음성 변환(TTS) > 선호 엔진에서 한국어 음성 데이터를 설치한 뒤 크롬을 새로 고칩니다. 설치 후에도 안 나오면 이 샘플은 건너뛰어도 됩니다.
5. **점수 내려받기**: 다 듣고 점수를 매긴 뒤 위쪽 **[점수 내려받기]**를 누르면 `ratings.json`이 폰의 `Download` 폴더에 저장됩니다. 점수는 그 크롬에 자동 저장되니 중간에 닫아도 이어서 할 수 있습니다(단, 같은 파일 주소로 다시 열어야 합니다. 파일을 다른 곳으로 옮기면 처음부터입니다).
6. **PC로 가져오기**: `ratings.json`을 USB로 복사하거나 카카오톡·이메일·드라이브로 보내 PC에 받습니다. 그리고 PC에서 `python run_kit.py --score ratings.json`을 실행합니다(PC의 `out/answer_key.json`이 필요하므로, 같은 `listen.html`을 만든 PC의 `out/`에서 실행하세요).

## 10. 확인하지 못한 것(내장 음성 부분) [확인 필요]

- `speechSynthesis`로 **실제 소리가 나는지**는 폰 없이 확인하지 못했습니다(자바스크립트 문법 검사와 파이썬 시험만 했습니다). 안드로이드 크롬에서 한국어 음성이 늦게 올라오는 경우를 위해 `voiceschanged`를 기다리지만, 처음 한 번은 직접 눌러 들어 보세요.
- 안드로이드는 음성 언어 표기가 `ko-KR` 또는 `ko_KR`로 다를 수 있어 둘 다 찾습니다.
- 내장 음성의 말하는 속도·높이는 기본값(`rate`/`pitch` 1)입니다.

## 11. OpenAI 말투·발음 개선 시험(변형 v0~v3)

지난 청취에서 cedar 2.25점, marin 1.50점(5점 만점)으로 "발음이 이상하다"는 평이 많았고, 장소 이름(양평역)과 영어 섞인 이름(GS25, CU)이 약했습니다. 같은 12문장·같은 음성으로 **말투 지시문**과 **발음 표기 고치기**를 바꿔 가며 어느 쪽이 도움이 되는지 가려 듣는 시험입니다.

**변형 4가지**(문구는 `variants.json`에서 고칩니다. 코드는 건드리지 않아도 됩니다)

| 변형 | 지시문(`instructions`) | 읽는 글 | 보려는 것 |
|---|---|---|---|
| `v0` | 없음 | `text` 그대로 | 기준(지난 결과와 같은 조건) |
| `v1` | 있음(차분한 내비게이션 안내 톤, 천천히, 장소 이름은 한국어 발음) | `text` 그대로 | 말투 지시만으로 나아지는가 |
| `v2` | 없음 | `lines.json`의 `speak` | 표기만 고쳐도 나아지는가 |
| `v3` | 있음 | `speak` | 둘을 함께 쓰면 |

- `speak`는 L08~L11에 채웠습니다(영어·숫자·시각): GS25→"지에스 이십오", CU→"씨유", "3시"→"세 시". 화면에 보이는 원문(`text`)은 그대로이고, 각 줄의 `speak_note`에 **[확인 필요: 청취로 검증]**이라고 적어 두었습니다. 한국어로 자연스럽게 읽히는지는 직접 듣고 판단하세요. 틀렸다고 느끼면 `lines.json`의 `speak`를 고치면 됩니다.
- 변형은 **OpenAI에만** 적용됩니다. 다른 엔진은 변형 없이 한 번씩만 돕니다.
- 호출 수 = 문장 12 × 음성 수 × 변형 수 × 반복. 예: cedar 하나, 변형 4개, 반복 1 → **48번**. 변형 칸이 늘어날수록 비용도 늘고, 지시문 글자도 보내는 글에 포함해 어림합니다(dry-run이 호출 수·예상 비용을 보여 줍니다).
- `--variants`를 안 주면 기존과 똑같이 한 번씩만 돌고(지시문은 기존 기본 문구), CSV·정답표 모양도 그대로입니다. **주의:** 이번에 `speak`를 채웠기 때문에, 변형 없이 도는 경우에도 L08~L11은 `speak`(예: "지에스 이십오")가 읽힙니다. 원문 그대로를 원하면 `--variants v0`를 쓰세요.

실행 순서(PowerShell, `tools/tts-test-kit`에서):

```powershell
$env:OPENAI_API_KEY = "여기에 키"
python run_kit.py --engines openai --voices "openai=cedar" --variants v0,v1,v2,v3 --repeats 1 --no-device     # 1) dry-run: 호출 48번·예상 비용 확인
python run_kit.py --fake --engines openai --variants v0,v1,v2,v3 --repeats 1 --no-device                      # 2) 가짜 연습(키 필요 없음)
python run_kit.py --run --engines openai --voices "openai=cedar" --variants v0,v1,v2,v3 --repeats 1 --no-device   # 3) 실제 호출(유료)
python run_kit.py --run --engines openai --voices "openai=marin" --variants v0,v1,v2,v3 --repeats 1 --no-device --out out_marin   # 4) 선택: marin도
```

그다음 `out/listen.html`로 들으며 점수를 매기고, **[점수 내려받기]** → `python run_kit.py --score ratings.json`.

**결과 읽는 법**

- 듣는 화면에는 변형 이름이 보이지 않습니다(샘플 가·나·다·라). 정답표 `answer_key.json`에 `variant`가 기록됩니다.
- 점수 요약은 `openai/cedar [v0]`처럼 변형별 평균입니다. 평균이 높을수록 자연스럽다는 뜻입니다. 같은 12문장을 한 번씩만 듣기 때문에 **0.5점 안쪽 차이는 우연일 수 있습니다**(운 좋게 잘 나온 한 번일 수 있음). 그럴 땐 `--repeats`를 늘려도 소리 파일은 첫 번째만 쓰이니, 다시 한 번 돌려 다시 듣는 편이 낫습니다.
- `v0`보다 `v1`이 높으면 지시문이 효과가 있는 것, `v2`가 높으면 표기 고치기가 효과가 있는 것, `v3`이 가장 높으면 둘 다 쓰는 것이 좋다는 뜻입니다. 메모 칸에 발음이 이상한 낱말을 적어 두면 어디를 더 고칠지 알 수 있습니다.
- **첫 소리 시간**은 `results.csv`의 `variant` 칸과 `first_median_s`(중앙값)를 변형별로 비교합니다. 지시문이 있는 `v1`·`v3`이 `v0`·`v2`보다 눈에 띄게 느리면 지시문이 지연을 늘린다는 뜻입니다. 목표는 0.5초 이내(`meets_0.5s`)이고, 네트워크 상태에 따라 흔들리니 숫자 하나로 단정하지 마세요.

**[확인 필요]**

- `instructions`(말투 지시) 파라미터와 `gpt-4o-mini-tts`의 요청 모양은 키트 코드의 `engines/openai_tts.py` 머리말에 적은 공식 문서 확인(2026-12-15) 기준입니다. 이 작업에서는 외부 호출을 하지 않아 **실제 응답으로는 확인하지 못했습니다.** 지시문이 한국어 발음·억양에 실제로 어떤 영향을 주는지는 청취로만 알 수 있습니다.
- 문서는 `gpt-4o-mini-tts`를 2027-01-06에 종료한다고 적었습니다(시연은 12월이라 가능하지만 장기 선택 전에 확인).
- 예상 비용은 `common.PRICE`의 어림값이라 실제 청구와 다를 수 있습니다.
