"""확정 시연 대본(01~07)과 서버의 정합(docs/iaynu/script-align.md).

지역 파일 demo16.json(찜: 월정교·여미온 황리단길점·대왕암공원), 시연 시계 2026-12-19 10:30, 실제 말 이해 규칙과 엔진
(STUB_MODE=m3,m7), 시연 전용 경유 규칙(TRAVEL_DEMO_VIA=saved_end). LLM·STT·TTS는 부르지 않는다.
시각은 대본 숫자가 아니라 서버 계산값이다(주인 결정 2026-12-17): 테스트도 숫자를 적지 않고 계산값을 말 모양으로 바꿔 비교한다.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import schemas as s
from app import course_speech, main
from app.times import label
from nlu import render, understand
from nlu.templates import particle
from nlu.understand import understand_rules
from planner import demo_via
from test_destination_voice import Voice
from test_mvp_flow import itinerary_version, open_proposals
from travel import context as travel_context
from tts import pregen
from tts.sentences import split_sentences

SERVER = Path(__file__).resolve().parents[1]
KST = timezone(timedelta(hours=9))
START = datetime(2026, 12, 19, 10, 30, tzinfo=KST)  # 대본: 울산 태화강역 10:30 출발
WOLJEONGGYO, YEOMION, DAEWANGAM = "tour-2603509", "tour-2904241", "tour-127515"


def at(value):
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)


def spoken_time(value):
    """서버 계산값 → 말 모양("오후 3시 37분"). 문장과 같은 길(분 아래는 버림)."""
    return label(at(value).strftime("%H:%M"))


# --- 1. 값 만들기(순수 함수) ------------------------------------------------------------------------


@pytest.mark.parametrize("word,spec,expected", [
    ("여미온", "을", "여미온을"), ("월정교", "을", "월정교를"), ("대왕암공원", "을", "대왕암공원을"),
    ("월정교", "와", "월정교와"), ("여미온", "와", "여미온과"),
    ("월정교", "으로", "월정교로"), ("국립경주박물관", "으로", "국립경주박물관으로"), ("보문호", "으로", "보문호로"),
    ("간절곶", "으로", "간절곶으로"), ("대릉원", "으로", "대릉원으로"), ("서울", "으로", "서울로"),  # ㄹ 받침은 "로"
    ("오후 2시 45분", "이에요", "오후 2시 45분이에요"), ("자정", "이에요", "자정이에요"), ("정오", "이에요", "정오예요"),
])
def test_particle_follows_the_last_syllable(word, spec, expected):
    assert particle(word, spec) == expected


@pytest.mark.parametrize("name,spoken", [
    ("여미온 황리단길점", "여미온"), ("월정교", "월정교"), ("국립경주박물관", "국립경주박물관"),
    ("장생포 고래박물관", "장생포 고래박물관"), ("가게 점", "가게 점"),  # 한 글자 "점"은 지점 이름이 아니다
])
def test_spoken_name_drops_only_a_branch_word(name, spoken):
    assert course_speech.spoken_place_name(name) == spoken


def test_names_are_joined_with_the_right_particle():
    assert course_speech.join_names(["월정교", "여미온"]) == "월정교와 여미온"
    assert course_speech.join_names(["여미온", "월정교"]) == "여미온과 월정교"
    assert course_speech.join_names(["월정교", "여미온", "대왕암공원"]) == "월정교, 여미온과 대왕암공원"
    assert course_speech.join_names(["월정교"]) == "월정교"


def _proposal(stops, return_eta, via=None):
    place = lambda pid, name: SimpleNamespace(place_id=pid, visited=False, place=SimpleNamespace(name=name))
    return SimpleNamespace(proposed=SimpleNamespace(stops=[place(*x) for x in stops], return_eta=return_eta),
                           via_options=via)


def test_preview_parts_follow_what_the_draft_has():
    home, later = START.replace(hour=15, minute=37, second=40), START.replace(hour=17, minute=21)
    via = [s.ViaOption(place_id=DAEWANGAM, name="대왕암공원", extra_drive_min=34, return_eta=later)]
    full = _proposal([(WOLJEONGGYO, "월정교"), (YEOMION, "여미온 황리단길점")], home, via)
    template_id, values = course_speech.preview(full, {WOLJEONGGYO, YEOMION, DAEWANGAM})
    assert template_id == "course.preview.saved.home.via_saved"
    assert render(template_id, values) == (
        "찜해 두셨던 월정교와 여미온을 넣었어요. 지금 코스로는 오후 3시 37분에 돌아와요. "
        "찜해 두신 대왕암공원에 들르면 오후 5시 21분에 돌아올 예정이에요.")
    # 찜이 아닌 경유 후보, 찜이 없는 코스, 경유 후보가 없는 코스
    assert course_speech.preview(full, {WOLJEONGGYO})[0] == "course.preview.saved.home.via"
    assert course_speech.preview(full, set())[0] == "course.preview.home.via"
    assert course_speech.preview(_proposal([(WOLJEONGGYO, "월정교")], home), set())[0] == "course.preview.home"
    assert course_speech.preview(_proposal([(WOLJEONGGYO, "월정교")], None), set()) is None


# --- 2. 대본 흐름 01~07 -----------------------------------------------------------------------------


@pytest.fixture
def script_server(monkeypatch):
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_FIXTURE", "demo16.json")
    monkeypatch.setenv("TRAVEL_SIM_START", START.isoformat())
    monkeypatch.setenv(demo_via.ENV, demo_via.SAVED_END)
    main.state.clear()
    with TestClient(main.app) as http:
        yield http


def announced(voice):
    return [e.data.announce for e in main.core.bus.history(voice.session) if e.type == "proposal.open"]


def to_course_preview(http, return_said):
    """01~04는 말, 05는 화면(월정교 → 여미온 황리단길점을 누르고 코스 미리보기)."""
    voice = Voice(http)
    reply = voice.say("여행 모드 시작해")
    voice.trip_id = main.core.get_session(voice.session).active_trip_id
    assert (reply.template_id, reply.text) == ("ack.start_travel", "누구와 함께 가세요?")
    reply = voice.say("친구와 함께 갈래")
    assert (reply.template_id, reply.text) == ("prep.set.ask_mood", "오늘은 어떤 여행이 끌리세요?")
    reply = voice.say("문화와 산책을 즐기고 싶어")
    assert (reply.template_id, reply.text) == ("prep.set.ask_return_by", "언제까지 집에 돌아오면 될까요?")
    reply = voice.say(return_said)
    assert (reply.template_id, reply.text, reply.pending_question) == ("rec.theme", "당일치기 여행으로 경주는 어때요?", None)
    stored = {c["key"]: c["value"] for c in voice.ledger()["conditions"]}
    assert stored == {"companions": "friends", "mood": "culture", "return_by": "18:00"}

    listed = voice.post("/v1/trips/%s/recommend" % voice.trip_id, base_version=voice.ledger()["version"])
    first = min(listed["candidates"], key=lambda c: c["rank"])
    assert (first["place_id"], first["origin"], first["theme"]) == (WOLJEONGGYO, "saved_exact", "당일치기 여행으로 경주는 어때요?")
    ids = {c["place_id"]: c["id"] for c in listed["candidates"]}
    draft = voice.draft([ids[WOLJEONGGYO], ids[YEOMION]], listed["list_version"])
    return voice, draft


@pytest.mark.pipeline
@pytest.mark.parametrize("return_said", ["오후 여섯 시까지 돌아올래", "오후 6시까지 돌아올래"])
def test_script_flow_from_start_to_departure(script_server, return_said):
    voice, draft = to_course_preview(script_server, return_said)
    assert [x["place_id"] for x in draft["proposed"]["stops"]] == [WOLJEONGGYO, YEOMION]
    assert at(draft["proposed"]["stops"][0]["arrive"]) > START

    # 05: 첫 경유 후보는 코스에 없는 찜(대왕암공원)이고, 화면 미리보기에 읽어 주는 한 줄이 실린다(서버 계산 시각)
    via = draft["via_options"][0]
    assert (via["place_id"], via["name"]) == (DAEWANGAM, "대왕암공원")
    [said] = announced(voice)
    assert said.template_id == "course.preview.saved.home.via_saved"
    assert said.text == ("찜해 두셨던 월정교와 여미온을 넣었어요. 지금 코스로는 %s에 돌아와요. "
                         "찜해 두신 대왕암공원에 들르면 %s에 돌아올 예정이에요."
                         % (spoken_time(draft["proposed"]["return_eta"]), spoken_time(via["return_eta"])))
    assert itinerary_version(voice) == 0

    # 06: 첫 경유 후보를 끝(귀가 길)에 넣은 새 초안, 승인 대기 유지
    reply = voice.say("가는 길에 한 곳 들르자", proposal_id=draft["id"])
    [new] = open_proposals(voice)
    assert [x.place_id for x in new.proposed.stops] == [WOLJEONGGYO, YEOMION, DAEWANGAM]
    assert abs((new.proposed.return_eta - at(via["return_eta"])).total_seconds()) < 60
    assert (reply.template_id, reply.pending_question.proposal_id) == ("revise.added.first", new.id)
    assert reply.text == ("첫 번째 추천인 대왕암공원을 경유지로 추가했어요. 예상 귀가 시각은 %s이에요. 이 코스로 출발할까요?"
                          % spoken_time(new.proposed.return_eta))
    assert itinerary_version(voice) == 0

    # 07: 한 번에 확정, 첫 목적지 안내
    reply = voice.say("이 코스로 출발해줘", proposal_id=new.id)
    assert (reply.template_id, reply.text) == ("ack.approved.course", "코스를 확정했어요. 첫 목적지인 월정교로 안내할게요.")
    assert voice.proposal_status(new.id) == "approved" and itinerary_version(voice) == 1


@pytest.mark.pipeline
def test_late_go_phrase_for_the_replaced_draft_approves_nothing(script_server):
    """06으로 바뀐 옛 초안을 가리키는 늦은 "이 코스로 출발해줘"는 승인이 아니다. 같은 말을 두 번 해도 한 번만 확정한다."""
    voice, draft = to_course_preview(script_server, "오후 6시까지 돌아올래")
    voice.say("가는 길에 한 곳 들르자", proposal_id=draft["id"])
    [new] = open_proposals(voice)
    late = voice.say("이 코스로 출발해줘", proposal_id=draft["id"])  # 화면은 아직 옛 초안을 보고 있었다
    assert late.template_id != "ack.approved.course"
    assert voice.proposal_status(draft["id"]) == "stale" and voice.proposal_status(new.id) == "open"
    assert itinerary_version(voice) == 0
    assert voice.say("이 코스로 출발해줘", proposal_id=new.id).template_id == "ack.approved.course"
    again = voice.say("이 코스로 출발해줘", proposal_id=new.id)
    assert again.template_id != "ack.approved.course" and itinerary_version(voice) == 1


@pytest.mark.pipeline
def test_frozen_clock_sentences_are_in_the_pregen_list(monkeypatch, script_server):
    """시연 시계를 10:30에 멈추면(TRAVEL_SIM_FREEZE=1, PR #106) 05·06 문장이 미리 만든 목록(PR #102) 또는 고정 문장에 그대로 있다.
    목록의 귀가 시각(@home 15:37, @home_via 17:21)은 서버 계산값이다(3·5절). 엔진·지역 파일이 바뀌면 이 테스트가 알린다."""
    monkeypatch.setenv(travel_context.SIM_FREEZE_ENV, "1")
    listed = {text for _, text in pregen.sentences(pregen.read_texts(SERVER / "tts" / "pregen_texts_script.txt"))}  # 고정 문장 + 목록
    voice, draft = to_course_preview(script_server, "오후 6시까지 돌아올래")
    assert (at(draft["proposed"]["return_eta"]).strftime("%H:%M"), at(draft["via_options"][0]["return_eta"]).strftime("%H:%M"))         == ("15:37", "17:21")
    [said] = announced(voice)
    reply = voice.say("가는 길에 한 곳 들르자", proposal_id=draft["id"])
    spoken = split_sentences(said.text) + split_sentences(reply.text)
    assert len(spoken) == 6 and set(spoken) <= listed, sorted(set(spoken) - listed)


# --- 3. 시연 전용 경유 규칙은 꺼져 있으면 아무것도 바꾸지 않는다 --------------------------------------------------


@pytest.mark.pipeline
@pytest.mark.parametrize("setting", [None, "", "corridor", "SAVED"])
def test_demo_via_off_keeps_the_regular_rule(monkeypatch, script_server, setting):
    if setting is None:
        monkeypatch.delenv(demo_via.ENV, raising=False)
    else:
        monkeypatch.setenv(demo_via.ENV, setting)

    def never(*_args, **_kwargs):
        raise AssertionError("꺼져 있으면 부르지 않는다")
    monkeypatch.setattr(demo_via, "saved_options", never)
    monkeypatch.setattr(demo_via, "add_at_end", never)
    voice, draft = to_course_preview(script_server, "오후 6시까지 돌아올래")
    regular = draft["via_options"]
    assert DAEWANGAM not in {o["place_id"] for o in regular} and regular  # 정식 규칙: 다음 방문지로 가는 길 주변
    said = announced(voice)[0]
    assert said.template_id == "course.preview.saved.home.via"  # 찜이 아닌 경유 후보는 "가는 길에 …"
    reply = voice.say("가는 길에 한 곳 들르자", proposal_id=draft["id"])
    [new] = open_proposals(voice)
    assert new.proposed.stops[0].place_id == regular[0]["place_id"]  # 정식 규칙: 다음 방문 앞에 넣는다
    assert reply.pending_question.proposal_id == new.id


def test_demo_via_reads_only_its_own_value(monkeypatch):
    for value, on in ((None, False), ("", False), ("saved_end", True), (" Saved_End ", True), ("saved", False)):
        if value is None:
            monkeypatch.delenv(demo_via.ENV, raising=False)
        else:
            monkeypatch.setenv(demo_via.ENV, value)
        assert demo_via.enabled() is on, value


def test_merge_puts_saved_first_without_duplicates():
    saved = [{"place_id": "a"}, {"place_id": "b"}, {"place_id": "c"}]
    assert demo_via.merge(saved, [{"place_id": "x"}], 2) == [{"place_id": "a"}, {"place_id": "b"}]
    assert demo_via.merge([{"place_id": "a"}], [{"place_id": "a"}, {"place_id": "x"}], 2) == [
        {"place_id": "a"}, {"place_id": "x"}]
    assert demo_via.merge([], [{"place_id": "x"}], 2) == [{"place_id": "x"}]


# --- 4. 07 승인 문구: 걸린 승인 질문에만, 부정·물음은 승인이 아니다 ----------------------------------------------


APPROVE_Q = s.PendingQuestion(question_id="ask.confirm_course", kind="approve_proposal", proposal_id="pr-1")
MODE_Q = s.PendingQuestion(question_id="leave:t", kind="mode_switch", target_id="t")


def context(pending=None):
    return s.UnderstandContext(session_id="s1", pending_question=pending)


COURSE_GO = ["이 코스로 출발해줘", "이 코스로 출발해", "이 코스로 출발하자", "이 코스로 출발할게", "이 코스로 가줘",
             "이 코스로 안내해줘", "이 코스로 안내해"]  # nlu/rules.py APPROVE_COURSE 전부
AS_IS_GO = ["이대로 출발해줘", "이대로 출발하자"]  # "이대로"는 지금 일정일 수 있다: 승인이 아니라 되묻기


@pytest.mark.parametrize("text", COURSE_GO + ["이 코스로 출발해 줘."])
def test_go_with_this_course_approves_the_asked_draft(text):
    intent = understand_rules(text, context(APPROVE_Q))
    assert (intent.type, intent.slots, intent.confidence, intent.source) == (
        s.IntentType.APPROVE, {"proposal_id": "pr-1"}, 1.0, "rule")


def test_this_course_lets_go_stays_an_approval_from_the_reply_pieces():
    """"이 코스로 가자"는 APPROVE_COURSE가 아니라 replies.py의 긍정 조각이 승인으로 읽는다(main과 같다)."""
    intent = asyncio.run(understand("이 코스로 가자", context(APPROVE_Q)))
    assert (intent.type, intent.slots) == (s.IntentType.APPROVE, {"proposal_id": "pr-1"})


@pytest.mark.parametrize("text", AS_IS_GO)
def test_as_is_go_asks_again_instead_of_approving(text):
    """"이대로 출발하자"는 새 안과 지금 일정 가운데 어느 쪽인지 갈린다(replies.py 머리말의 "이대로 가자"): 되묻는다."""
    for intent in (understand_rules(text, context(APPROVE_Q)), asyncio.run(understand(text, context(APPROVE_Q)))):
        assert (intent.type, intent.clarify_question_id) == (s.IntentType.UNKNOWN, "clarify.decision"), text


@pytest.mark.pipeline
@pytest.mark.parametrize("text", AS_IS_GO)
def test_as_is_go_on_the_script_draft_asks_again(script_server, text):
    """대본 06의 질문("이 코스로 출발할까요?")에 "이대로 출발하자"는 되묻고 질문은 남는다. 그 뒤 07 말은 확정한다."""
    voice, draft = to_course_preview(script_server, "오후 6시까지 돌아올래")
    voice.say("가는 길에 한 곳 들르자", proposal_id=draft["id"])
    [new] = open_proposals(voice)
    reply = voice.say(text, proposal_id=new.id)
    assert (reply.template_id, reply.pending_question.proposal_id) == ("clarify.decision", new.id)
    assert voice.proposal_status(new.id) == "open" and itinerary_version(voice) == 0
    assert voice.say("이 코스로 출발해줘", proposal_id=new.id).template_id == "ack.approved.course"
    assert itinerary_version(voice) == 1


# --- 5. 확정본이 있는 여행의 비 변경안 승인 질문: 07 말은 승인이 아니다(확정본 v1이 그대로) -----------------------


@pytest.fixture
def demo_http(monkeypatch):
    """test_demo_scenario의 시연 환경(확정 코스에 야외 장소가 있어 비 변경안이 생긴다)."""
    from test_mvp_demo import MORNING
    monkeypatch.setenv("STUB_MODE", "m3,m7")
    monkeypatch.setenv("TRAVEL_SIM_START", MORNING.isoformat())
    monkeypatch.delenv(demo_via.ENV, raising=False)
    main.state.clear()
    with TestClient(main.app) as http:
        yield http


def rain_asked(http):
    """확정본 v1 → 출발 → 비 주입 → 비 변경안, "응"으로 그 승인 질문이 걸린 상태."""
    from test_demo_scenario import confirmed
    from test_mvp_flow import inject
    voice, _ = confirmed(http)
    voice.say("다음 목적지로 가자")
    assert inject(voice).status_code == 200
    [rain] = open_proposals(voice)
    asked = voice.say("응", proposal_id=rain.id)
    assert rain.trigger == "rain" and asked.pending_question.proposal_id == rain.id
    assert itinerary_version(voice) == 1
    return voice, rain


@pytest.mark.pipeline
@pytest.mark.parametrize("text", COURSE_GO + AS_IS_GO)
def test_go_phrase_does_not_approve_the_rain_proposal_on_a_confirmed_trip(demo_http, text):
    voice, rain = rain_asked(demo_http)
    reply = voice.say(text, proposal_id=rain.id)
    assert (reply.template_id, reply.pending_question.proposal_id) == ("clarify.decision", rain.id), text
    assert voice.proposal_status(rain.id) == "open" and itinerary_version(voice) == 1
    assert voice.say("응", proposal_id=rain.id).template_id == "ack.approved"  # 질문은 남아 있어 분명한 "응"은 승인된다
    assert itinerary_version(voice) == 2


@pytest.mark.parametrize("text", ["이 코스로 출발할까?", "이 코스로 출발해줘?", "출발하지 마", "이 코스로 출발하지 마",
                                  "이 코스로 출발하지 말자", "이 코스로 출발해도 돼?", "이 코스 말고 다른 데로 가자",
                                  "이 코스로 출발할까", "출발할까?"])
def test_negation_or_question_is_never_an_approval(text):
    intent = understand_rules(text, context(APPROVE_Q))
    assert intent is None or intent.type != s.IntentType.APPROVE, text
    full = asyncio.run(understand(text, context(APPROVE_Q)))  # LLM이 꺼져 있으면 되묻기다
    assert full.type != s.IntentType.APPROVE, text


@pytest.mark.parametrize("pending", [None, MODE_Q])
def test_go_with_this_course_is_not_a_rule_without_the_approval_question(pending):
    intent = understand_rules("이 코스로 출발해줘", context(pending))
    assert intent is None or intent.type not in (s.IntentType.APPROVE, s.IntentType.ANSWER)
