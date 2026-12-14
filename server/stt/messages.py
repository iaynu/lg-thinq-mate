"""STT 안내 문장(SttResult.say). 화면이 보이거나 읽는다. nlu/templates.py와 따로 둔다."""

EMPTY_SAY = "다시 말씀해 주세요."  # 세션에서 처음 empty
USE_TOUCH_SAY = "화면으로 눌러 주세요."  # 연속 두 번째 empty부터
NOISY_SAY = "주변이 시끄러워요, 화면으로 눌러 주세요."
FAILED_SAY = "음성 인식이 안 됐어요. 화면으로 눌러 주세요."  # 엔진 실패·시간 초과·한도·빈도 초과
