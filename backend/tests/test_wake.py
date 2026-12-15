import base64

import pytest

from app.wake import WakeDetector, wake_command, wake_pattern


@pytest.mark.parametrize(
    ("transcript", "command"),
    [
        ("자비스", ""),
        ("자 비스야", ""),
        ("자비스, 오늘 일정 알려줘", "오늘 일정 알려줘"),
        ("자비스야 내일 날씨 알려줘", "내일 날씨 알려줘"),
        ("자 비 스 오늘 일정", "오늘 일정"),
        ("자비스의 일정", None),
        ("오늘은 자비스에 대해 이야기해", None),
        ("오늘 일정 알려줘", None),
    ],
)
def test_only_wakes_for_prefix_with_word_boundary(transcript, command):
    assert wake_command(transcript, wake_pattern("자비스")) == command


def test_custom_wake_phrase_accepts_asr_spacing():
    assert wake_command("헤이 자 비스 길 안내", wake_pattern("헤이 자비스")) == "길 안내"


@pytest.mark.parametrize(
    ("text", "is_wake", "has_replay"),
    [("자비스", True, False), ("자비스 오늘 일정", True, True), ("오늘 일정", False, False)],
)
def test_silence_finalizes_short_wake_and_only_replays_matching_commands(text, is_wake, has_replay):
    class Recognizer:
        def AcceptWaveform(self, _chunk):
            return False

        def FinalResult(self):
            return '{"text":"' + text + '"}'

        def Reset(self):
            pass

    detector = WakeDetector(Recognizer(), wake_pattern("자비스"))
    voice = b"\x00\x10" * 640
    silence = bytes(len(voice))
    assert detector.accept(silence) is None
    assert detector.accept(voice) is None
    results = [detector.accept(silence) for _ in range(20)]
    detected = [audio for audio in results if audio is not None]
    assert bool(detected) is is_wake
    if has_replay:
        assert base64.b64decode(detected[0]).startswith(silence + voice)
    elif is_wake:
        assert detected == [""]
