"""골든셋(fixtures/utterances/golden_v0.json) 항목의 context를 서버가 쓰는 UnderstandContext로 바꾼다.

tests/test_nlu.py와 평가 스크립트(scripts/eval_llm.py)가 같이 쓴다. question_id는 합성한다(LLM에는 보내지 않는다).
걸린 질문의 보기: context.pending_question.choices(값·라벨 또는 글자 목록)가 있으면 그것을, 없으면 options를 쓴다.
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import schemas as s

GOLDEN_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "utterances" / "golden_v0.json"


def load_golden(path: Optional[str] = None) -> List[Dict[str, Any]]:
    return json.loads(Path(path or GOLDEN_PATH).read_text(encoding="utf-8"))


def _choices(question: Dict[str, Any]) -> List[s.QuestionChoice]:
    raw = question.get("choices")
    if raw:
        return [s.QuestionChoice(value=c, label=c) if isinstance(c, str)
                else s.QuestionChoice(value=c["value"], label=c.get("label", c["value"])) for c in raw]
    return [s.QuestionChoice(value=o, label=o) for o in question.get("options") or []]


def golden_ctx(item: Dict[str, Any]) -> s.UnderstandContext:
    """골든셋 항목의 context(모드, 걸린 질문, 여행 유무, 열린 변경안 수, 후보 수, 변경안 종류 proposal_kind)로 UnderstandContext를 만든다."""
    c = item["context"]
    pending = None
    if c["pending_question"]:
        q = c["pending_question"]
        pending = s.PendingQuestion(
            question_id="gq-" + item["id"], kind=q["kind"], options=list(q.get("options") or []),
            choices=_choices(q), condition_key=q.get("condition_key"),
            proposal_id="gp-1" if q["kind"] == "approve_proposal" else None)
    return s.UnderstandContext(
        session_id="g", trip_id="gt" if c["trip_active"] else None, mode=c["mode"], pending_question=pending,
        open_proposals=[s.ProposalSummary(id="gp-%d" % (i + 1), trigger=c.get("proposal_kind", "user"), reason="r")
                        for i in range(c["open_proposal_count"])],
        candidate_ids=["gc%d" % i for i in range(c.get("candidate_count", 0))],
        tts_active=bool(c.get("tts_active", False)))
