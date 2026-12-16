# 이어 붙인 소리 청취 샘플 (2026-12-17)

서버는 응답을 문장 단위로 잘라 문장마다 소리를 만들고, 내줄 때 이어 붙인다(`docs/iaynu/tts-server-design.md` 1절). 이 샘플은 그렇게 이어 붙인 소리가 자연스러운지 귀로 확인하는 용도다. 응답 10개, 문장 24개, 비용 어림 약 0.013달러다.

- 응답 목록: `server/tts/pregen_texts_splice_sample.txt` (한 줄이 응답 하나, 템플릿에 시연 값을 넣은 글)
- 문장 소리 만들기: `scripts/pregen_tts.py --texts-only` (실제 OpenAI 호출, 주인이 실행)
- 이어 붙이기: `scripts/tts_splice_demo.py` (호출 없음, 서버와 같은 `split_sentences`·`mp3.join`)

## 순서 (PowerShell)

```powershell
cd C:\Users\user\orca\workspaces\lg-thinq-mate\tts-sentence\server
.\.venv\Scripts\Activate.ps1

# 0) 목소리 설정이 시연 기본값(cedar, 지시문 v3)인지 확인한다. 아래 두 줄이 아무것도 출력하지 않으면 기본값이다.
$env:TTS_OPENAI_VOICE
$env:TTS_OPENAI_INSTRUCTIONS

# 1) 어림만 본다(호출 없음). "대상 24문장"과 비용 어림이 나온다.
python -m scripts.pregen_tts --texts-only --texts tts/pregen_texts_splice_sample.txt --out tts_pregen/splice_sample

# 2) 실제로 만든다(OPENAI_API_KEY가 이 셸에 있어야 한다). 약 1~2분.
python -m scripts.pregen_tts --run --texts-only --texts tts/pregen_texts_splice_sample.txt --out tts_pregen/splice_sample

# 3) 이어 붙인다(호출 없음). tts_splice_out\ 에 sample_01.mp3 … sample_10.mp3와 samples.txt가 생긴다.
python -m scripts.tts_splice_demo

# 4) 듣는다. Chrome(또는 Edge)에서 먼저 듣는다: 화면의 소리 재생이 이 디코더를 쓴다.
Start-Process chrome (Resolve-Path tts_splice_out\sample_01.mp3)
# Chrome이 안 열리면: Start-Process msedge (Resolve-Path tts_splice_out\sample_01.mp3)
# 기본 플레이어로: Invoke-Item tts_splice_out\sample_01.mp3
```

- `samples.txt`에 샘플 번호, 문장 수, 길이(초), 응답 글이 있다. 들으면서 글과 맞춰 본다.
- `sample_NN_info.mp3`는 비교용이다. 첫 문장 조각의 LAME 정보 프레임을 남긴 것(처음 설계)이고, 서버 기본은 `sample_NN.mp3`(모든 조각에서 뺌)다.
- 2)에서 실패가 나오면 실패 이유 코드만 출력된다. 다시 실행하면 이미 만든 파일은 건너뛴다.

## 청취 체크리스트

샘플마다 Chrome에서 끝까지 듣고 표시한다.

- [ ] **끝까지 나오는가**: 마지막 문장까지 들린다. 첫 문장 뒤에서 끊기지 않는다. 재생 막대의 길이가 `samples.txt`의 길이와 비슷하다.
- [ ] **문장 사이 쉼**: 문장과 문장 사이가 자연스럽다. 너무 붙거나(숨 쉴 틈이 없다) 너무 벌어지지(0.5초 넘게 멈춘다) 않는다.
- [ ] **이음매 잡음**: 문장이 바뀌는 곳에 딸깍·뚝 소리가 없다.
- [ ] **목소리가 한 사람 같은가**: 문장마다 음색·높이·빠르기·감정이 달라지지 않는다. 앞 문장은 밝고 뒤 문장은 가라앉는 식으로 튀지 않는다.
- [ ] **끝 억양**: 질문 문장("…할까요?", "…가세요?")이 질문처럼 올라가고, 평서문은 내려간다.
- [ ] **읽기**: "오후 6시 30분", "오후 2시 40분", "양평", "가상 소금빵 빵집"이 바르게 읽힌다.
- [ ] **비교(`_info`)**: `sample_NN_info.mp3`가 `sample_NN.mp3`보다 낫게 들리는 곳이 있는가. 특히 `_info` 쪽이 첫 문장 뒤에서 끊기면 서버 기본(모두 뺌)을 유지한다.

## 결과에 따라

- 문장 사이 쉼이 거슬리고 `_info` 쪽이 끊김 없이 더 낫다면: `server/tts/mp3.py`의 `KEEP_FIRST_INFO = False`를 `True`로 바꾸면 서버가 첫 조각의 정보 프레임을 남긴다(한 줄).
- 목소리가 문장마다 크게 달라지면: 문장 단위 캐시의 전제가 흔들린다. 어느 샘플의 몇 번째 문장인지 적어 PM에게 알린다.
- Android 셸에서의 재생은 2단계(턴이 소리를 기다리지 않기) 뒤 서버를 띄워 확인한다.
