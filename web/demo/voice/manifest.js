// 화면 문장 → 미리 만든 소리 파일(web/demo/voice/). server/scripts/screen_voice.py가 만든다. 손으로 고치지 않는다.
// 파일이 있는 글만 실린다. 없는 글은 화면이 기기 목소리로 읽는다.
(typeof window !== "undefined" ? window : globalThis).MateScreenVoice = {
  "다음 방문지가 일찍 문을 닫아요. 방문 시간을 다시 확인할게요.": "1e13ea332cfec87e.mp3",
  "비 예보가 있어요. 야외 일정에 영향이 있는지 살펴볼게요.": "c71477c7b5af4b11.mp3",
  "앞쪽 도로가 막혀 20분 정도 늦어질 것 같아요. 귀가 시간을 다시 계산할게요.": "72a2e28bfaa64acf.mp3",
  "잠시 쉬어 갈 만한 곳을 찾아볼게요.": "400a61f548db0df0.mp3",
  "찜한 장소에 들를 시간이 있는지 확인할게요.": "ef61c8c375d4d19a.mp3"
};
