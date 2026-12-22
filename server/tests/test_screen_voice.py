"""화면 문장 소리(scripts/screen_voice.py): 목록·ride.js·manifest·파일. 소리 파일 없이도 통과한다(외부 호출 없음)."""

import json

from scripts import screen_voice as S
from tts.pregen import file_name
from tts.sentences import split_sentences

JAM = "앞쪽 도로가 막혀 20분 정도 늦어질 것 같아요. 귀가 시간을 다시 계산할게요."


def test_the_list_is_the_ride_reaction_lines_plus_arrival_and_fixed_lines():
    texts = S.screen_texts()
    ride = S.ride_texts()
    assert set(ride) == {"delay", "rain", "hours", "rest", "nearby"}
    assert ride["delay"] == JAM and set(ride.values()) <= set(texts)
    extra = [t for t in texts if t not in set(ride.values())]
    assert extra and all(S.extra_ok(t) for t in extra)
    assert "지금은 버튼으로만 쓰고 있어요." in extra and "월정교에 도착했어요." in extra


def test_committed_manifest_matches_the_committed_files():
    assert S.problems(S.screen_texts(), S.ride_texts()) == []
    assert S.main(["--check"]) == 0


def fake_sources(tmp_path, texts):
    source = tmp_path / "src"
    source.mkdir()
    for text in texts:
        for sentence in split_sentences(text):
            (source / file_name(sentence)).write_bytes(("mp3:" + sentence).encode("utf-8"))
    return source


def test_copy_joins_sentence_audio_into_one_file_named_by_the_whole_text(tmp_path):
    texts = S.screen_texts()
    source = fake_sources(tmp_path, texts[:1])
    voice = tmp_path / "voice"
    result = S.copy(source, texts, voice)
    assert result["made"] == texts[:1] and result["missing"] == texts[1:]
    joined = (voice / file_name(texts[0])).read_bytes().decode("utf-8")
    assert joined == "".join("mp3:" + s for s in split_sentences(texts[0]))
    assert S.present(texts, voice) == {texts[0]: file_name(texts[0])}


def test_manifest_lists_only_present_files_and_a_changed_text_is_not_found(tmp_path):
    texts = S.screen_texts()
    voice = tmp_path / "voice"
    S.copy(fake_sources(tmp_path, texts), texts, voice)
    manifest = tmp_path / "manifest.js"
    manifest.write_text(S.render_manifest(S.present(texts, voice)), encoding="utf-8")
    listed = S.read_manifest(manifest)
    assert listed[JAM] == file_name(JAM) and len(listed) == len(texts)
    assert JAM.replace("20분", "35분") not in listed  # 글을 바꾸면 해시가 달라 화면은 기기 목소리로 읽는다
    assert S.problems(texts, S.ride_texts(), voice, manifest) == []


def test_check_reports_a_stale_manifest_an_orphan_file_and_a_changed_ride_line(tmp_path):
    texts = S.screen_texts()
    voice = tmp_path / "voice"
    voice.mkdir()
    manifest = tmp_path / "manifest.js"
    manifest.write_text(S.render_manifest({JAM: file_name(JAM)}), encoding="utf-8")  # 파일은 없다
    (voice / "0000000000000000.mp3").write_bytes(b"x")  # 옛 글의 소리
    changed = dict(S.ride_texts(), delay=JAM.replace("20분", "35분"))
    found = S.problems(texts, changed, voice, manifest)
    assert len(found) == 3


def test_manifest_file_is_plain_json_after_the_assignment():
    body = S.render_manifest({JAM: file_name(JAM)})
    assert json.loads(body.split("MateScreenVoice = ", 1)[1].rstrip().rstrip(";")) == {JAM: file_name(JAM)}


def test_open_valued_sentences_are_not_forced_into_the_list():
    texts = S.screen_texts()
    made = S.generated_texts()
    assert S.ESTIMATE_SAY in texts and set(made) <= set(texts) and len(made) == len(set(made))
    assert "앞쪽 도로가 막혀 5분 정도 늦어질 것 같아요. 귀가 시간을 다시 계산할게요." in texts
    assert "20분 늦어졌어요. 귀가 시각을 다시 계산했어요." in texts
    assert "비 예보도 있고 30분 늦어졌어요. 일정을 바꾸면 좋겠어요. 변경안을 확인해 주세요." in texts
    # 귀가 시각·장소 이름이 들어가는 문장은 값이 열려 있어 목록에 없다(소리 없으면 자막만)
    assert not [t for t in texts if "돌아올 수 있어요" in t or "넣었어요" in t or "대기가" in t]
    assert all(S.extra_ok(t) for t in made) and not S.extra_ok("20분 늦어졌어요. 그래도 오후 7시에 돌아올 수 있어요.")
