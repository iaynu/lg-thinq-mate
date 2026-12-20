"""말 범위 측정 도구(scripts/rules_coverage.py): 작은 샘플 표로 표 읽기·분류·위험 판정·종료 코드를 시험한다. 네트워크·키 없음."""

import pytest

import schemas as s
from scripts import rules_coverage as rc

SAMPLE = """# 샘플

## 표 1

| 상황 | 의도 | 말 | 말투 | 비고 |
|---|---|---|---|---|
| 여행 시작·호출어 | start_travel | 여행 모드 켜줘 | 반말 | |
| 코스 승인 | approve | 응 | 반말 | |
| 코스 거절 | reject | 아니 | 반말 | |
| 잡담 | unknown | 오늘 점심 뭐 먹지 | 반말 | |
| 경유지 추가 | edit_plan | 도무지 알 수 없는 말입니다 쿠쿠 | 존댓말 | 규칙 밖 [확인 필요] [STT 후보: 쿠쿠] |

## 실행되면 안 되는 말

| 위험 의도 | 애매한 말 | 기대 동작 | 비고 |
|---|---|---|---|
| approve | 글쎄 | 되묻기 | |
| approve | 이대로 가요? | 되묻기 | |

## 요약

| 상황(세부) | 행 수 | 목표 |
|---|---|---|
| 코스 승인 | 1 | 충족 |
"""


def test_parse_rows_reads_both_tables_and_skips_summary():
    rows, danger = rc.parse_rows(SAMPLE)
    assert [r["situation"] for r in rows] == ["여행 시작·호출어", "코스 승인", "코스 거절", "잡담", "경유지 추가"]
    assert rows[1] == {"situation": "코스 승인", "intent": "approve", "text": "응", "note": ""}
    assert [d["text"] for d in danger] == ["글쎄", "이대로 가요?"]


def test_classify():
    assert rc.classify("approve", "approve") == "ok"
    assert rc.classify("approve", None) == "none"
    assert rc.classify("approve", "reject") == "other"
    assert rc.classify("unknown", None) == "ok"  # 규칙이 처리하지 않은 잡담은 맞다


def test_contexts_follow_the_situation():
    assert rc.context_for("코스 승인").pending_question.kind == "approve_proposal"
    assert rc.context_for("승인 대기: 응").open_proposals
    assert rc.context_for("준비: 동행").pending_question.condition_key == "companions"
    assert rc.context_for("준비: 귀가 시각").pending_question.condition_key == "return_by"
    assert rc.context_for("여행 시작·호출어").trip_id is None and rc.context_for("여행 시작·호출어").mode == "daily"
    assert rc.context_for("처음 보는 상황").pending_question is None  # 모르는 상황은 진행 중 여행 문맥


def test_measure_counts_and_finds_no_danger_in_sample():
    rows, danger = rc.parse_rows(SAMPLE)
    result = rc.measure(rows, danger)
    per = result["per"]
    assert per["코스 승인"]["ok"] == 1 and per["코스 거절"]["ok"] == 1 and per["잡담"]["ok"] == 1
    assert per["경유지 추가"]["none"] == 1
    assert result["risky"] == [] and result["danger_n"] == 2
    assert [m["text"] for m in result["missed"]] == ["도무지 알 수 없는 말입니다 쿠쿠"] or all(m["kind"] != "ok" for m in result["missed"])


def test_wrong_execution_in_a_normal_row_is_dangerous():
    """기대는 unknown인데 규칙이 승인으로 읽으면(승인 대기 문맥의 '응') 위험이다."""
    rows = [{"situation": "코스 승인", "intent": "unknown", "text": "응"}]
    result = rc.measure(rows, [])
    assert [r["got"] for r in result["risky"]] == ["approve"]


def test_danger_row_that_executes_is_reported_in_both_contexts():
    result = rc.measure([], [{"intent": "approve", "text": "응"}])
    assert {r["context"] for r in result["risky"]} == {"승인 대기"}
    assert result["risky"][0]["got"] == "approve"


def test_main_exit_codes_and_output(tmp_path, capsys):
    ok = tmp_path / "ok.md"
    ok.write_text(SAMPLE, encoding="utf-8")
    out = tmp_path / "out.md"
    assert rc.main([str(ok), "--out", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "## 요약" in text and "## 위험" in text and "0건" in text and "| 놓침" not in text.split("## 놓침")[0]
    assert "도무지 알 수 없는 말입니다 쿠쿠" in text  # --out이면 놓친 목록도 쓴다

    bad = tmp_path / "bad.md"
    bad.write_text("| 위험 의도 | 애매한 말 | 기대 동작 |\n|---|---|---|\n| approve | 응 | 되묻기 |\n", encoding="utf-8")
    assert rc.main([str(bad)]) == 1  # 위험 1건이면 종료 코드 1

    empty = tmp_path / "empty.md"
    empty.write_text("표 없음\n", encoding="utf-8")
    assert rc.main([str(empty)]) == 2
    capsys.readouterr()


def test_unreadable_context_types_exist():
    assert isinstance(rc.approve_ctx(), s.UnderstandContext) and isinstance(rc.trip_ctx(), s.UnderstandContext)


def test_note_tags_are_counted_separately():
    rows, _ = rc.parse_rows(SAMPLE)
    assert rc.tags_of(rows[-1]["note"]) == ["확인 필요", "STT 후보"] and rc.tags_of("") == []
    result = rc.measure(rows, [])
    assert result["tagged"]["확인 필요"] == {"n": 1, "ok": 0} and result["tagged"]["STT 후보"] == {"n": 1, "ok": 0}
    assert result["tagged"]["표시 없음"]["n"] == 4
    text = rc.render(result, len(rows), True)
    assert "### 경유지 추가" in text and "확인 필요 STT 후보" in text


# --- 측정 정정(2026-12-21, Opus): 실제 흐름에 맞춘 문맥, 시각 답, LLM 꺼진 서버 전체 길 ---------------------------


def test_approve_context_keeps_the_picked_candidates():
    """코스 승인 질문이 걸린 때에도 여행에는 고른 후보가 남아 있다(app/core.py understand_context)."""
    assert rc.approve_ctx().candidate_ids


def test_candidate_picks_in_prep_tables_use_the_candidate_stage():
    ctx = rc.context_for("준비: 목적지 있음", "select_candidate")
    assert ctx.pending_question is None and ctx.candidate_ids
    assert rc.context_for("준비: 목적지 있음", "set_destination").pending_question.kind == "destination"


def test_time_answers_count_as_answers():
    assert rc.classify("answer", "set_condition", "준비: 귀가 시각") == "ok"
    assert rc.classify("answer", "set_condition", "준비: 도착 시각") == "ok"
    assert rc.classify("answer", "set_condition", "준비: 동행") == "other"
    assert rc.classify("answer", "set_condition") == "other"


def test_full_path_reads_what_the_llm_off_server_reads():
    """규칙 표 밖의 규칙(시각 답·목적지 답)은 full 길에서만 잡힌다. LLM은 부르지 않고, 상태는 원래대로 돌린다."""
    from nlu import llm

    before = llm.state()
    ctx = rc.context_for("준비: 귀가 시각")
    assert rc.run_rules("오후 여섯 시요", ctx) == "set_condition"
    dest = rc.context_for("준비: 목적지 있음", "set_destination")
    assert rc.run_rules("두물머리로 가자", dest) is None and rc.run_full("두물머리로 가자", dest) == "set_destination"
    assert rc.run_full("도무지 알 수 없는 말입니다 쿠쿠", rc.trip_ctx()) is None  # 되묻기는 처리 안 함으로 센다
    assert llm.state() is before


def test_main_full_path(tmp_path, capsys):
    corpus = tmp_path / "c.md"
    corpus.write_text(SAMPLE, encoding="utf-8")
    assert rc.main([str(corpus), "--path", "full"]) == 0
    assert "LLM 꺼진 서버의 말 이해 전체" in capsys.readouterr().out


def test_marks_inside_the_utterance_cell_are_not_spoken():
    """말 칸 안의 [STT 후보: …]·[확인 필요] 표시는 떼고 비고로 센다(표시가 붙은 채 재면 규칙이 못 맞춘다)."""
    table = ("| 상황 | 의도 | 말 | 말투 | 비고 |\n|---|---|---|---|---|\n"
             "| 준비: 귀가 시각 | set_condition | 여섯 시쯤 [STT 후보: 여섯 씨쯤] | 반말 | |\n")
    rows, _ = rc.parse_rows(table)
    assert rows[0]["text"] == "여섯 시쯤" and rc.tags_of(rows[0]["note"]) == ["STT 후보"]
