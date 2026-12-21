// 화면 문장 → 미리 만든 소리 파일(web/demo/voice/). server/scripts/screen_voice.py가 만든다. 손으로 고치지 않는다.
// 파일이 있는 글만 실린다. 없는 글은 화면이 기기 목소리로 읽는다.
(typeof window !== "undefined" ? window : globalThis).MateScreenVoice = {};
