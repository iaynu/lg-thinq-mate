# 12/22 아침 체크리스트 (발표 당일, 일어나서 할 일 순서대로)

문서만 쓴 것이고 실제로 돌려 보지 않았다. **걸리는 시간은 직접 재 본 것이 아니면 "확인 못 함"으로 적었다.** 키 값은 이 문서에 쓰지 않는다. 키는 입력 칸에 직접 붙여 넣는다(화면·파일·기록에 남지 않는다).

**큰 원칙:** 발표는 **노트북 시연이 기본**이고, AWS 배포·태블릿은 되면 덤이다. 아래 7·8번이 막히면 바로 "대체"로 간다. 발표 전에 코드를 더 바꾸지 않는다(동결).

## 0. 먼저 (준비)

- [ ] 저장소를 최신 main으로: `cd C:\Users\user\orca\lg-thinq-mate` → `git pull --ff-only`
- [ ] 이미 켜진 서버 창이 있으면 닫는다: `scripts\demo\stop-demo.bat`
- [ ] 키 두 개(OpenAI, Anthropic)를 곁에 둔다
- 시간: 몇 분(확인 못 함). 대체: 없음(이게 안 되면 아래가 모두 안 된다)

## 1. 소리 미리 만들기 (먼저 시연 경로 문장만)

서버는 **시작할 때만** 미리 만든 소리를 읽는다. 그래서 소리는 **서버를 켜기 전에** 만든다. 소리 생성은 OpenAI를 부르고 비용이 든다(주인이 직접 실행).

**1-A. 시연 경로 문장만 먼저(권장, 작다):** 기존 목록(`tts/pregen_texts_unified.txt`)에 든 문장이다. `server\`에서 PowerShell:

```powershell
cd C:\Users\user\orca\lg-thinq-mate\server
.\.venv\Scripts\Activate.ps1
python -m scripts.pregen_tts --texts tts/pregen_texts_unified.txt        # 어림만(비용 없음, 아무것도 안 부름)
$o = Read-Host 'OpenAI 키' -AsSecureString; $env:OPENAI_API_KEY = [System.Net.NetworkCredential]::new('', $o).Password
python -m scripts.pregen_tts --run --texts tts/pregen_texts_unified.txt  # 실제 생성(비용 발생)
```

- 이미 만든 파일은 건너뛴다. 어제 만들었다면 금방 끝난다. 비용 어림은 첫 명령(어림만)의 출력을 본다.
- 시간: 문장 수와 호출 속도에 달렸다(확인 못 함).

**1-B. 3,172문장 전체(선택, #165):** 장소 이름·시각 조합까지 미리 만든다. **#165는 아직 초안(병합 전)이라 이 목록 파일이 main에 없다.** 쓰려면 먼저 #165를 병합(또는 그 브랜치 `feat/iaynu/tts-pregen-enumerate`를 받는다)한 뒤:

```powershell
python -m scripts.enumerate_pregen_texts --check                                        # 목록이 코드와 맞는지(같음이 나와야 함)
python -m scripts.pregen_tts --texts-only --texts tts/pregen_texts_enumerated.txt        # 어림만
python -m scripts.pregen_tts --run --texts-only --texts tts/pregen_texts_enumerated.txt  # 실제 생성(OpenAI 비용 발생)
```

- 비용 약 **$2.09**(PR #165 본문 기준: 새 문장 3,172개, 약 139분 분량, 10분 간격, 한 문장 조합 상한 5000. 단가·속도는 어림이라 **확인 필요**).
- 서버는 목록 파일을 **하나만** 읽는다(`TTS_PREGEN_TEXTS`). 1-A의 unified 목록과 이 목록을 함께 쓰려면 두 파일을 한 파일로 이어 붙이고(`docs/iaynu/tts-pregen-enumerate.md` 참고) 그 파일을 서버에 준다. **이 때문에 `start-demo` 스크립트는 unified 목록만 읽으므로, 3,172문장을 서버가 올리게 하려면 환경 변수를 손으로 바꿔야 한다**(발표 전에 하기엔 복잡함: 하려면 개발자에게 먼저 묻는다).
- 시간: 생성 시간 확인 못 함. 발표 전에 끝나지 않으면 중단하고 1-A만으로 간다(만든 파일은 다음에 이어서 쓴다).
- 대체: 소리를 못 만들면 서버가 문장을 즉석에서 OpenAI로 만들거나 브라우저 목소리로 읽는다(느리거나 목소리가 다르다).

## 2. 서버 켜기 (LLM을 켠 채 unified)

- [ ] `scripts\demo\start-demo-llm-unified.bat` 더블클릭 → 키 두 개를 물으면 붙여 넣는다
- [ ] 서버 창 로그에서 확인:
  - `시연 시나리오 unified: …; /spec 아래: …`
  - `LLM 켜짐, claude-haiku-5-5, 출력 plain`
  - `LLM 연결 유지 120초, 데우기 20초마다`
  - 미리 만든 소리를 올린 줄(문구는 확인 못 함)
  - **`LLM 꺼짐`이 보이면** 멈추고 `stop-demo.bat` 후 다시 켠다(키 입력 확인)
- 시간: 스크립트가 서버 응답을 최대 60초 기다린다(`start-demo.ps1`). 전체는 확인 못 함.
- 대체: LLM 없이 가려면 `start-demo-unified.bat`(216곳+`/spec`). 서버 둘로 가려면 `start-demo-both.bat`(spec 8000 + 216곳 8001). 안 켜지면 `scripts\demo\README.md`의 "되돌릴 길"(서버 창 직접 띄우기).

## 3. 두 탭 눈 확인

브라우저가 탭 둘을 연다.

- [ ] 216곳: `http://127.0.0.1:5500/travel.html`
- [ ] spec: `http://127.0.0.1:5500/travel.html?scenario=spec&api=http://127.0.0.1:8000/spec`
- [ ] 각 탭: 동의 화면 → [동의하고 시작] → 마이크 버튼 [메이트 부르기]를 누른 뒤 "하이 메이트, 여행 모드"라고 말해 여행 시작 → 코스 확인까지 눈으로 본다. 홈·질문 화면의 음성 시작 버튼도 이름이 모두 [메이트 부르기]이고 같은 마이크 창을 연다. 소리가 서버 목소리로 나오는지 듣는다.
- [ ] (#204 팀원 주행 시연) 오른쪽 아래 "시연 설정" 패널이 늘 보인다. 가리면 F2로 숨긴다. 추천을 받으면 장소 화면 첫 탭은 후보 카드 대신 "오늘의 코스" A·B·C 비교 화면이다([직접 담기]를 누르면 카드 목록). 지도는 8765 카카오 지도가 없으면 처음 한 번 약 4.5초 뒤 기본 지도로 바뀐다.
- [ ] 같은 장면의 탭은 하나만 연다(두 탭이 한 서버 상태를 같이 쓴다). 승인·종료 말은 대본 도중에 시험하지 않는다.
- 시간: 확인 못 함. 대체: 탭을 닫고 다시 연다. 서버를 다시 켜면 여행·세션이 사라진다.

## 4. LLM 리허설

- [ ] 판정 기준과 절차는 `C:\Users\user\Documents\dx-draft\llm-rehearsal-kit-2026-12-21.md` 6절(저장소 밖). 합격선: 호출 중앙값 1200ms 이하, 30번 중 시간 초과 1번 이하, **게이트를 지나 실제로 실행된 위험 0건**(`docs/iaynu/deploy.md` 시연 합격선).
- [ ] 서버 안에서 지표 확인: 서버를 켠 PowerShell이 아니라 새 창에서 `curl http://127.0.0.1:8000/v1/metrics/summary` → `metrics.llm`의 `judge_*`(#164, 호출 10번마다 서버 창에 "LLM 집계" 줄도 뜬다)
- 주의: **이 리허설은 지금까지 spec 서버로만 했다. 216곳 장면은 LLM을 켠 채 해 본 적이 없다**(`scripts/demo/README.md`).
- 시간: 확인 못 함. 대체: 합격선에 못 닿으면 LLM을 끄고(`stop-demo.bat` → `start-demo-unified.bat`) 규칙만으로 간다.

## 5. 호출어·STT 점검표 (#169 본문의 6항목)

`STT_ENGINE=openai`인 서버(llm-unified는 켜져 있다)에서 마이크로 직접 말해 본다. 화면 주소에 `&stt=server`를 붙인다(`web/demo/README.md`).

1. "하이 메이트, 여행 모드"를 말한다. 여행이 시작되고 동행 질문이 나와야 한다. "하이메이트"처럼 붙여 말해도 같아야 한다.
2. "하이 메이트"만 말한다. 되묻기가 나와야 한다(이상 동작 없음).
3. 테마 질문에서 "맛집 중심", "바다와 자연", "즉흥 여행"을 말한다. 받아쓰기 글자가 화면 보기 이름과 같게 나오는지 본다.
4. 후보 목록이 뜬 뒤 장소 이름(예: 청풍호반케이블카)을 말한다. 받아쓰기가 이름을 맞게 적는지 본다.
5. 조용히 있다가 버튼만 누른다. 첫 번째는 "다시 말씀해 주세요"(STT_EMPTY), 두 번째는 터치 안내(STT_USE_TOUCH)여야 한다. 그다음 정상으로 말하면 다시 처음부터 센다.
6. LLM이 켜진 상태에서 테마 질문에 "배 채우러 가 보자고"를 말한다. 맛집으로 넘어가면 LLM 보조 선택이 동작한 것이다.

- 시간: 항목당 1~2분쯤으로 어림(직접 재 본 값 아님, **확인 못 함**). 대체: 마이크가 말썽이면 글로 말하기(화면의 글 입력)나 버튼으로 진행한다.
- 참고: "여행 끝내자"는 #172 이후 규칙(end_trip)이다. **대본 도중에 말하면 여행이 끝난다**(끼어들기 중이면 "정말 끝낼까요" 재확인). 끝낼 때가 아니면 말하지 않는다. "출발하자"는 규칙 밖이라 되묻는다(실행되지 않는다). 대본의 출발 말은 규칙에 있는 말로 한다(`docs/iaynu/deploy.md`).

## 6. AWS 배포 (되면 덤)

- [ ] 순서서: `docs/iaynu/deploy-aws.md`(Lightsail 1대 + 도커 + Caddy + 도메인, 3절 Vercel 도메인 연결, 13절 APK). 서버는 **반드시 1대**.
- [ ] 순서대로 하되, **소리 파일(`tts_pregen`)은 이미지를 빌드하기 전에 서버로 올려야 한다**(5절 "소리 파일 넣기").
- [ ] 끝나면 8절 확인: `https://도메인/travel.html?api=https://도메인`이 열리고 마이크가 되는지, WebSocket(F12 → Network → WS)이 101인지.
- 시간: **확인 못 함**(AWS 처음이면 길어질 수 있다. Dockerfile은 한 번도 빌드해 본 적이 없다고 `deploy.md`에 적혀 있다). DNS 전파는 몇 분~몇 시간(확인 못 함).
- **정해 둘 것:** 1시간쯤 해 보고 안 되면 멈추고 노트북 시연으로 간다(시한은 주인이 정한다).
- 공개 전 위험(문서 9절): 접속 횟수 제한·인증은 없다. 동의 문구가 OpenAI·Anthropic 실제 전송과 어긋난다(발표 뒤로 미룸). 공개하지 않고 시연만 한다면 주소를 공유 범위에만 알린다.
- 대체: **노트북 시연**(2번 그대로). 태블릿·QR은 접는다.

## 7. 태블릿 APK 설치 (디버그 빌드)

6번(https 주소)이 열려야 한다. `deploy-aws.md` 13절. 릴리스 APK는 서명이 안 되어 설치가 막힐 수 있어 **디버그 빌드**로 한다.

```bash
cd android
export JAVA_HOME="C:/Program Files/Android/Android Studio/jbr"
export ANDROID_HOME="C:/Users/user/AppData/Local/Android/Sdk"
./gradlew assembleDebug -PmateUrl='https://도메인/travel.html?api=https://도메인'
adb devices                                                    # 태블릿이 device 로 보이는지
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb shell am start -n com.lgmate.travel.shell/.MainActivity
adb logcat -s MateShell                                        # 오류는 여기서
```

- 태블릿에서 USB 디버깅을 켠다(메뉴 이름은 기종마다 달라 확인 못 함). 첫 실행 때 마이크 권한을 허용한다.
- 시간: 첫 빌드는 길 수 있다(확인 못 함). 태블릿 기종이 정해지지 않아 실기기 동작은 **확인 못 함**.
- 대체: 태블릿 대신 노트북 브라우저(2·3번)로 시연한다. 태블릿 브라우저로 6번의 https 주소를 열어도 된다(마이크는 https에서만 된다).

## 8. 발표 직전 한 번 더

- [ ] 서버 창 하나, 탭은 장면별 하나. 서버 창을 닫지 않는다(서버를 다시 켜면 여행·세션이 사라진다).
- [ ] 키가 화면 공유에 보이지 않게 한다. 서버 창을 공유하지 않는다.
- [ ] 발표 끝나면 `stop-demo.bat`, AWS를 켰다면 서버를 끈다(`deploy-aws.md` 10절), 사용한 키는 각 콘솔에서 폐기·교체한다.

## 요약표

| 순서 | 할 일 | 시간 | 안 되면 |
|---|---|---|---|
| 0 | main 최신, 기존 창 닫기 | 확인 못 함 | — |
| 1 | 소리 미리 만들기(시연 경로 먼저, 3,172문장은 선택, 약 $2.09) | 확인 못 함 | 즉석 생성·브라우저 목소리 |
| 2 | `start-demo-llm-unified.bat` | 응답 최대 60초 대기 | `start-demo-unified.bat` / `both` |
| 3 | 두 탭 눈 확인 | 확인 못 함 | 탭 새로고침 |
| 4 | LLM 리허설 | 확인 못 함 | LLM 끄고 규칙만 |
| 5 | 호출어 점검표 6항목 | 어림 항목당 1~2분 | 글·버튼으로 진행 |
| 6 | AWS 배포 | 확인 못 함 | 노트북 시연 |
| 7 | 태블릿 APK(디버그) | 확인 못 함 | 노트북 시연 |
