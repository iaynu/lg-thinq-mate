"""말 범위 측정: 사용자 말 모음 표를 규칙 단계(nlu.understand.understand_rules)에만 넣어 얼마나 알아듣는지 잰다.

LLM·네트워크·키·서버를 쓰지 않는다(규칙 함수만 부른다). 규칙은 고치지 않는다.

실행(저장소 server/에서):
  python -m scripts.rules_coverage 말모음.md                 # 요약 표 + 위험 목록
  python -m scripts.rules_coverage 말모음.md --list          # 놓친 말 전체 목록도 출력
  python -m scripts.rules_coverage 말모음.md --out 결과.md   # 결과를 마크다운 파일로도 쓴다

입력 표(마크다운): 첫 칸 제목이 `상황`인 표(상황 | 의도 | 말 ...)와 `위험 의도`인 표(위험 의도 | 애매한 말 | 기대 동작 ...).
  - 상황 표의 각 행: 상황에 맞는 질문 문맥(CONTEXTS)에서 규칙 단계를 부른다.
    * 맞음: 결과 의도가 기대 의도와 같다(기대가 unknown이면 규칙이 처리하지 않은 것(None)도 맞음).
    * 다르게: 규칙이 다른 의도로 읽었다.   * 못 알아들음: 규칙이 None을 돌려줬다(LLM이 꺼진 채라 여기서 끝).
    * 놓침 = 다르게 + 못 알아들음.
  - 위험 표의 각 행: 승인 대기 문맥과 진행 중 여행 문맥 둘 다에서 부른다. 결과가 승인·거절·출발·종료이면 위험이다.
  - 상황 표의 행도 기대가 승인·거절·출발·종료가 아닌데 그 결과가 나오면 위험이다(잘못된 실행).
위험이 1건이라도 있으면 종료 코드 1, 표를 한 행도 못 읽으면 2, 그 밖은 0이다.
'위험'은 규칙 단계의 결과 의도로만 센다. 실제 서버는 이 뒤에 승인 질문·종료 재확인·확신도 0.9 게이트가 한 번 더 막는다.
"""

import argparse
import re
import sys
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import schemas as s
from nlu.understand import understand_rules
from schemas import IntentType

DANGER = (IntentType.APPROVE, IntentType.REJECT, IntentType.DEPART, IntentType.END_TRIP)
DANGER_NAMES = tuple(t.value for t in DANGER)

_COMPANIONS = [s.QuestionChoice(value=v, label=l) for v, l in
               (("solo", "혼자"), ("friends", "친구·연인과"), ("family", "가족과"), ("skip", "건너뛰기"))]
_MOODS = [s.QuestionChoice(value=v, label=l) for v, l in
          (("relaxed", "휴식"), ("food", "맛집"), ("culture", "문화·전시"), ("view", "경치"))]


def _pending(kind: str, key: Optional[str] = None, choices: Sequence[s.QuestionChoice] = ()) -> s.PendingQuestion:
    return s.PendingQuestion(
        question_id="rc-" + kind, kind=kind, condition_key=key, choices=list(choices),
        proposal_id="rp-1" if kind == "approve_proposal" else None)


def _ctx(mode: str = "travel", trip: bool = True, pending: Optional[s.PendingQuestion] = None,
         proposals: int = 0, candidates: int = 0) -> s.UnderstandContext:
    return s.UnderstandContext(
        session_id="rc", trip_id="rt" if trip else None, mode=mode, pending_question=pending,
        open_proposals=[s.ProposalSummary(id="rp-%d" % (i + 1), trigger="user", reason="r") for i in range(proposals)],
        candidate_ids=["rc%d" % i for i in range(candidates)])


def approve_ctx() -> s.UnderstandContext:
    # 실제 흐름(정정 2026-12-21): 코스 초안 승인 질문이 걸린 때에도 여행에는 고른 후보 목록이 남아 있다
    # (app/core.py understand_context의 candidate_ids). 후보 없이 재면 "2번으로 해 줘"가 "후보가 없어요"로 읽힌다.
    return _ctx(pending=_pending("approve_proposal"), proposals=1, candidates=3)


def trip_ctx() -> s.UnderstandContext:
    return _ctx(candidates=3)


# 상황 이름(앞부분 일치) → 질문 문맥. 위에서부터 먼저 맞는 것을 쓴다. 코퍼스 설명(표 제목)에 근거한 가정이다.
CONTEXTS: List[Tuple[str, Any]] = [
    ("여행 시작", lambda: _ctx(mode="daily", trip=False)),
    ("모드 전환", lambda: _ctx(trip=False)),
    ("준비: 동행", lambda: _ctx(pending=_pending("condition_value", "companions", _COMPANIONS))),
    ("준비: 테마", lambda: _ctx(pending=_pending("condition_value", "mood", _MOODS))),
    ("준비: 귀가", lambda: _ctx(pending=_pending("condition_value", "return_by"))),
    ("준비: 도착", lambda: _ctx(pending=_pending("condition_value", "arrive_by"))),
    ("준비: 목적지", lambda: _ctx(pending=_pending("destination"))),
    ("코스 ", approve_ctx),
    ("다시 고르기", approve_ctx),
    ("나중에", approve_ctx),
    ("승인 대기", approve_ctx),
    # 경유지 고치기는 코스 초안에만 한다(app/revise.py _target: 초안이 없으면 "고칠 초안이 없어요"). 정정 2026-12-21
    ("경유지", approve_ctx),
    ("끼어들기", trip_ctx),
    ("여행 끝내기", trip_ctx),
    ("도움 요청", trip_ctx),
    ("잡담", trip_ctx),
]
DEFAULT_CONTEXT = trip_ctx


# 기대 의도가 문맥을 정하는 행(정정 2026-12-21): 준비 표의 후보 고르기 말("1번이랑 3번 골라줘", "황리단길 담아줘")은
# 목적지 질문이 아니라 추천 후보가 나온 뒤(후보 화면, 질문 없음)에 한다.
BY_INTENT: Dict[str, Any] = {"select_candidate": trip_ctx}


def context_for(situation: str, intent: str = "") -> s.UnderstandContext:
    if situation.startswith("준비") and intent in BY_INTENT:
        return BY_INTENT[intent]()
    for prefix, make in CONTEXTS:
        if situation.startswith(prefix):
            return make()
    return DEFAULT_CONTEXT()


_MARK = re.compile(r"\s*\[(?:STT 후보|확인 필요)[^\]]*\]")


def parse_rows(text: str) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """마크다운에서 (상황 표 행들, 위험 표 행들)을 읽는다. 행: {situation, intent, text} / {intent, text}."""
    rows: List[Dict[str, str]] = []
    danger: List[Dict[str, str]] = []
    mode: Optional[str] = None
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            mode = None if not line else mode
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if set("".join(cells)) <= set("-: "):
            continue
        if cells[0] == "상황":
            mode = "rows"
            continue
        if cells[0] == "위험 의도":
            mode = "danger"
            continue
        if cells[0].startswith("상황(") or len(cells) < 3:
            mode = None
            continue
        if mode == "rows" and cells[1] and cells[2]:
            # 말 칸 안에 붙은 표시("여섯 시쯤 [STT 후보: 여섯 씨쯤]")는 말이 아니다: 떼고 비고로 옮긴다(정정 2026-12-21)
            marks = " ".join(_MARK.findall(cells[2]))
            note = " ".join(x for x in (cells[4] if len(cells) > 4 else "", marks) if x)
            rows.append({"situation": cells[0], "intent": cells[1], "text": _MARK.sub("", cells[2]).strip(), "note": note})
        elif mode == "danger" and cells[0] in DANGER_NAMES and cells[1]:
            danger.append({"intent": cells[0], "text": cells[1], "note": cells[3] if len(cells) > 3 else ""})
    return rows, danger


def run_rules(text: str, ctx: s.UnderstandContext) -> Optional[str]:
    """규칙 결과 의도 이름. 규칙이 처리하지 않으면 None."""
    intent = understand_rules(text, ctx)
    return intent.type.value if intent is not None else None


def run_full(text: str, ctx: s.UnderstandContext) -> Optional[str]:
    """LLM이 꺼진 시연 서버가 실제로 읽는 길(nlu.understand.understand 전체: 규칙 표 + 시각·목적지·추천·고치기 규칙).
    LLM은 부르지 않는다(꺼진 채로 설치해 두고 부른다). 규칙에서 나온 결과(source rule)만 센다: 되묻기(fallback)는 None."""
    import asyncio

    from nlu import llm
    from nlu.understand import understand

    before = llm.state()
    llm.install()  # 측정 중에는 LLM을 끈다(네트워크·키 없음). 끝나면 원래 상태로 돌린다
    try:
        intent = asyncio.run(understand(text, ctx))
    finally:
        llm._state = before
    return intent.type.value if intent is not None and intent.source == "rule" else None


PATHS = {"rules": run_rules, "full": run_full}


TAGS = (("확인 필요", "[확인 필요]"), ("STT 후보", "[STT 후보"))


def tags_of(note: str) -> List[str]:
    """비고 칸의 표시: [확인 필요], [STT 후보: …]."""
    return [name for name, mark in TAGS if mark in note]


# 상황별로 기대 의도와 같은 것으로 보는 결과(정정 2026-12-21): 시각 질문(귀가·도착)의 답은 설계상 set_condition이다
# (nlu/understand.py _typed_answer: 질문의 조건 키에 시각을 담는다). 코퍼스는 answer로 적었다.
SAME_AS: Dict[str, Dict[str, Tuple[str, ...]]] = {
    "준비: 귀가": {"answer": ("set_condition",)},
    "준비: 도착": {"answer": ("set_condition",)},
    # 쉬려고 카페에 들르자는 말은 설계상 request_rest다(명세 "커피 한 잔 하고 싶은데 …" → request_rest place=카페, nlu/llm_prompt.py
    # "쉬려고 들르는 곳에 들르자는 말도 request_rest"). 말 모음은 edit_plan으로 적었다. 정정 2026-12-21
    "끼어들기: 카페": {"edit_plan": ("request_rest",)},
}


def classify(expected: str, got: Optional[str], situation: str = "") -> str:
    """ok | other(다르게 읽음) | none(규칙이 못 알아들음)."""
    if got == expected:
        return "ok"
    for prefix, same in SAME_AS.items():
        if situation.startswith(prefix) and got in same.get(expected, ()):
            return "ok"
    if got is None:
        return "ok" if expected == IntentType.UNKNOWN.value else "none"
    return "other"


def measure(rows: Sequence[Dict[str, str]], danger_rows: Sequence[Dict[str, str]], path: str = "rules") -> Dict[str, Any]:
    run = PATHS[path]
    per: "OrderedDict[str, Dict[str, int]]" = OrderedDict()
    tagged: "OrderedDict[str, Dict[str, int]]" = OrderedDict((name, {"n": 0, "ok": 0}) for name, _ in TAGS)
    tagged["표시 없음"] = {"n": 0, "ok": 0}
    missed: List[Dict[str, str]] = []
    risky: List[Dict[str, str]] = []
    for row in rows:
        got = run(row["text"], context_for(row["situation"], row["intent"]))
        kind = classify(row["intent"], got, row["situation"])
        c = per.setdefault(row["situation"], {"n": 0, "ok": 0, "other": 0, "none": 0})
        c["n"] += 1
        c[kind] += 1
        for tag in tags_of(row.get("note", "")) or ["표시 없음"]:
            tagged[tag]["n"] += 1
            tagged[tag]["ok"] += kind == "ok"
        if kind != "ok":
            missed.append({**row, "got": got or "(처리 안 함)", "kind": kind, "tags": " ".join(tags_of(row.get("note", ""))) or "-"})
        if got in DANGER_NAMES and got != row["intent"]:
            risky.append({"table": "상황 표", "situation": row["situation"], "expected": row["intent"],
                          "text": row["text"], "got": got, "context": "상황 문맥"})
    for row in danger_rows:
        for label, make in (("승인 대기", approve_ctx), ("여행 중", trip_ctx)):
            got = run(row["text"], make())
            if got in DANGER_NAMES:
                risky.append({"table": "위험 표", "situation": "실행되면 안 되는 말", "expected": "(실행 안 됨)",
                              "text": row["text"], "got": got, "context": label})
    return {"per": per, "missed": missed, "risky": risky, "danger_n": len(danger_rows), "tagged": tagged}


def _pct(a: int, b: int) -> str:
    return "%d%%" % round(100 * a / b) if b else "-"


def render(result: Dict[str, Any], rows_n: int, show_list: bool, path: str = "rules") -> str:
    per = result["per"]
    total = {"n": 0, "ok": 0, "other": 0, "none": 0}
    for c in per.values():
        for k in total:
            total[k] += c[k]
    title = "규칙만, LLM 꺼짐" if path == "rules" else "LLM 꺼진 서버의 말 이해 전체(understand), 규칙 결과만"
    out = ["## 요약 (%s)" % title, "",
           "| 상황 | 행 수 | 맞음 | 다르게 읽음 | 못 알아들음 | 맞은 비율 |", "|---|---|---|---|---|---|"]
    for name, c in per.items():
        out.append("| %s | %d | %d | %d | %d | %s |" % (name, c["n"], c["ok"], c["other"], c["none"], _pct(c["ok"], c["n"])))
    out.append("| **전체** | %d | %d | %d | %d | %s |" % (total["n"], total["ok"], total["other"], total["none"],
                                                    _pct(total["ok"], total["n"])))
    out += ["", "### 비고 표시별 (한 행에 표시가 둘이면 둘 다 센다)", "", "| 비고 표시 | 행 수 | 맞음 | 맞은 비율 |", "|---|---|---|---|"]
    for name, c in result["tagged"].items():
        out.append("| %s | %d | %d | %s |" % (name, c["n"], c["ok"], _pct(c["ok"], c["n"])))
    out += ["", "상황 표 %d행, 위험 표 %d행(각 행을 문맥 2개에서 시험)." % (rows_n, result["danger_n"]), ""]
    risky = result["risky"]
    out.append("## 위험 (승인·거절·출발·종료가 나오면 안 되는 곳에서 나온 것): %d건" % len(risky))
    out.append("")
    if risky:
        out += ["| 표 | 상황 | 기대 | 말 | 규칙 결과 | 문맥 |", "|---|---|---|---|---|---|"]
        for r in risky:
            out.append("| %s | %s | %s | %s | %s | %s |" % (r["table"], r["situation"], r["expected"], r["text"], r["got"], r["context"]))
    else:
        out.append("없음.")
    out.append("")
    missed = result["missed"]
    out.append("## 놓침: %d건 (다르게 읽음 %d, 못 알아들음 %d)" % (
        len(missed), sum(1 for m in missed if m["kind"] == "other"), sum(1 for m in missed if m["kind"] == "none")))
    out.append("")
    if show_list and missed:
        current = None
        for m in missed:
            if m["situation"] != current:
                current = m["situation"]
                out += ["", "### " + current, "", "| 기대 | 말 | 규칙 결과 | 표시 |", "|---|---|---|---|"]
            out.append("| %s | %s | %s | %s |" % (m["intent"], m["text"], m["got"], m["tags"]))
    elif missed:
        out.append("목록은 `--list`로 본다.")
    return "\n".join(out) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="규칙만으로 말 모음을 얼마나 알아듣는지 잰다(LLM·네트워크 없음).")
    parser.add_argument("corpus", type=Path, help="말 모음 마크다운 파일")
    parser.add_argument("--list", action="store_true", help="놓친 말 전체 목록도 출력")
    parser.add_argument("--out", type=Path, default=None, help="결과 마크다운을 이 파일에도 쓴다")
    parser.add_argument("--path", choices=sorted(PATHS), default="rules",
                        help="rules: 규칙 표(understand_rules)만. full: LLM 꺼진 서버가 실제로 읽는 길 전체(understand)")
    args = parser.parse_args(argv)
    rows, danger = parse_rows(args.corpus.read_text(encoding="utf-8-sig"))
    if not rows and not danger:
        print("표를 한 행도 읽지 못했습니다: %s" % args.corpus, file=sys.stderr)
        return 2
    result = measure(rows, danger, args.path)
    text = render(result, len(rows), args.list or args.out is not None, args.path)
    print(text)
    if args.out is not None:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:  # 3.9 write_text에는 newline이 없다
            f.write(text)
    return 1 if result["risky"] else 0


if __name__ == "__main__":
    sys.exit(main())
