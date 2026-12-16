"""서버 TTS(1.5.2): 응답 문장을 소리로 만들어 메모리에 캐시하고 GET /v1/speech/{speech_id}로 내준다.
docs/iaynu/tts-server-design.md. 엔진은 가짜(fake)와 OpenAI(openai). 미리 만든 고정 소리는 시작 때 pregen.py가 올린다."""
