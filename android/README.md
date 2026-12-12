# Android 셸 (M1)

WebView로 화면(UI)을 띄우고 `window.mateBridge`를 붙이는 앱 골격이다. 계약은 `contracts/bridge.d.ts`, 사용법은 `contracts/BRIDGE.md`.
이번 범위는 연결 구조와 최소 기기 연결이다. 호출어, 반향 제거, STT·TTS 품질 튜닝, 영상 업로드는 아직 없다.

## 빌드와 실행

필요한 것: JDK 17, Android SDK(platform 33, build-tools 30.0.3). 외부 라이브러리는 `androidx.webkit` 하나다.
`android/` 폴더에서:

```bash
export JAVA_HOME="C:/Program Files/Android/Android Studio/jbr"   # JDK 17. 시스템 JAVA_HOME이 없는 폴더를 가리키면 이렇게 덮어쓴다
export ANDROID_HOME="C:/Users/user/AppData/Local/Android/Sdk"    # 또는 android/local.properties 에 sdk.dir=... (git에 안 들어감)
./gradlew assembleDebug                 # → app/build/outputs/apk/debug/app-debug.apk
adb install -r app/build/outputs/apk/debug/app-debug.apk
adb shell am start -n com.lgmate.travel.shell/.MainActivity
```

에뮬레이터는 `Nexus_5_API_33`으로 확인했다. 이 에뮬레이터는 마이크 입력이 없고 첫 부팅이 느리다.

## 화면 주소 설정

**디버그 빌드**: 실행 인텐트 `url` > 앱에 저장된 값 > 빌드 기본값. 기본값은 앱에 든 개발용 페이지 `file:///android_asset/dev.html`이다.
**릴리스 빌드**: 인텐트 `url`, 저장값, `URL` 버튼을 모두 무시하고 빌드 기본값(`-PmateUrl`로 정한 고정 주소)만 쓴다. 시작할 때 저장값을 지워, 디버그 빌드가 남긴 값이 릴리스에서 쓰이지 않는다.
이유: `MainActivity`는 런처 때문에 `exported`라서 다른 앱이 `url`로 임의 페이지를 열게 하면 그 페이지가 마이크를 쓰는 브리지를 얻는다(PR #6 Codex 지적). 인텐트 입력 `url`·`sample`은 둘 다 디버그에서만 처리한다.

아래 표에서 "빌드 기본값 바꾸기"만 릴리스에도 적용된다. 나머지는 디버그 빌드 전용이다.

| 방법 | 명령 |
|---|---|
| 빌드 기본값 바꾸기 | `./gradlew assembleDebug -PmateUrl=http://10.0.2.2:5173/` |
| 실행 때 바꾸기(저장됨) | `adb shell am start -n com.lgmate.travel.shell/.MainActivity --es url http://10.0.2.2:5173/` |
| 저장값 지우기(기본값으로) | 같은 명령에 `--es url default` |
| 앱 안에서 | 디버그 줄의 `URL` 버튼 (비우고 저장하면 기본값) |

- 에뮬레이터에서 PC의 서버는 `10.0.2.2`다(`127.0.0.1`이 아니다). 실기기는 PC의 LAN 주소를 쓴다.
- http도 열린다(개발용 `usesCleartextTraffic`). 배포 빌드에서는 막을 것.
- 브리지는 설정한 주소와 **같은 출처**의 페이지에서만 동작한다. 다른 출처 링크는 기본 브라우저로 넘긴다.

## 연결 구조

```
화면 JS  window.mateBridge.speak(...)
   └ assets/mate-shim.js  (페이지의 첫 스크립트보다 먼저 주입)
        └ MateNative.speak(...)           MateBridge.java  (@JavascriptInterface, 출처 확인)
             └ 메인 스레드 → TtsController / SttController / 파일 선택기
기기 이벤트 → BridgeEvents(JSON 생성, t_device=단말 epoch ms)
        └ MateBridge.emit → evaluateJavascript → window "mate:bridge" CustomEvent(detail = BridgeEvent)
```

| 파일 | 역할 |
|---|---|
| `MainActivity.java` | WebView, 화면 주소 설정, 권한·선택 결과 전달, 디버그 줄 |
| `MateBridge.java` | 함수 5개 수신, 이벤트 송신, `pickVideo` 결과 전달 |
| `BridgeEvents.java` | `bridge.d.ts`의 이벤트 7종을 만드는 곳 (필드는 d.ts와 같다) |
| `SttController.java` | `SpeechRecognizer`(ko-KR, 부분 결과). 끝나면 다시 듣는다 |
| `TtsController.java` | `TextToSpeech`(한국어). 발화마다 순번 ID를 써서 멈춘 발화의 늦은 콜백을 버린다 |
| `assets/mate-shim.js` | `window.mateBridge` 정의. `pickVideo`는 Promise |
| `assets/dev.html` | 개발용 기본 화면. 함수 호출 버튼과 이벤트 로그 |

동작 규칙(계약 기준):
- 발화 시작을 감지하면 서버를 기다리지 않고 TTS를 멈추고(`tts_stopped`) 그 뒤에 `speech_start`를 보낸다(K-03). 같은 순서가 샘플 발화에도 적용된다.
- `speak()`는 재생 중이면 이전 것을 `tts_stopped`로 멈추고 새로 읽는다. `cancelSpeech()`는 재생 중이 아니면 아무 일도 없다.
- `pickVideo()`는 시스템 파일 선택기(video/*)를 연다. 결과는 `{file_ref: content:// URI, title}`이고 취소하면 `null`. `file_ref` 형식과 업로드는 계약의 [확인 필요]가 풀리면 정한다.
- `startListening()`은 마이크 권한이 없으면 요청하고, 거부되면 `error` `MIC_DENIED`를 보낸다.
- `error_code`(목록은 계약에서 미정이라 임시 값): `MIC_DENIED`, `STT_UNAVAILABLE`, `STT_ERROR_<안드로이드 코드>`, `TTS_INIT_FAILED`, `TTS_ERROR`, `PICK_FAILED`. 디버그 샘플은 `SAMPLE_ERROR`.
- 시각은 모두 단말 `System.currentTimeMillis()`다. `mate:wake`는 호출어 감지가 없어 샘플로만 나온다.

## 개발 중 확인 (디버그 빌드만)

화면 아래 버튼 줄: `URL`, `새로고침`, `wake`, `발화`(speech_start → stt_partial → stt_final), `TTS`(진짜 TTS로 읽기. 읽는 중에 `발화`를 누르면 끼어들기 순서를 볼 수 있다), `tts_done`, `tts_stopped`, `error`.
인텐트로도 낼 수 있다: `adb shell am start -n com.lgmate.travel.shell/.MainActivity --es sample <이름>` (이름: `wake`, `utterance`, `tts`, `tts_done`, `tts_stopped`, `error`, `all`).
이벤트와 페이지 콘솔은 `adb logcat -s MateShell`로 본다. `chrome://inspect`로 WebView 디버깅도 된다.

## 알려진 한계

- 이 에뮬레이터에서는 마이크 음성으로 STT를 확인하지 못했다(마이크 입력 없음). 실기기 확인이 필요하다.
- 스피커 소리가 마이크로 들어가는 것(반향)은 처리하지 않는다. TTS 중 STT를 켜 두면 자기 목소리를 들을 수 있다.
- `SpeechRecognizer`는 기기의 음성 서비스에 달려 있어 한 번 끝날 때마다 다시 시작한다. 끊기는 틈과 지연은 실기기에서 재야 한다.
- 문서 시작 시점 주입은 `androidx.webkit`의 `DOCUMENT_START_SCRIPT`가 있어야 한다. 없는 WebView에서는 `onPageStarted` 주입으로 대체되어 첫 스크립트가 `window.mateBridge`를 못 볼 수 있다(화면은 `DOMContentLoaded` 뒤에 쓰면 안전하다).
- 서명·릴리스 배포와 cleartext 제한은 아직 없다. `assembleRelease`는 서명 안 된 APK를 만든다.
