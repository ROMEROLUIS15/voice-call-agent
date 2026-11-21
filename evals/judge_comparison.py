"""Two judges on the same conversations, to adopt the one-request judge only if it scores as the
per-criterion one does (`--compare-judges`): the run keeps the new judge's scores, and the report
says, per criterion, how often both agree on pass or fail and how far apart their scores are.
Removed once the one-request judge is adopted."""

import asyncio
from collections import defaultdict
from dataclasses import dataclass

from evals.conversation_harness.conversation_driver import ConversationRecord
from evals.golden_cases import GoldenCase
from evals.judge_scoring import JUDGE_PASS_THRESHOLD, JudgeScore
from evals.model_eval_runs import ConversationScorer


@dataclass(frozen=True)
class ScorePair:
    conversation: str
    criterion_id: str
    new: float
    old: float

    @property
    def agree(self) -> bool:
        return (self.new >= JUDGE_PASS_THRESHOLD) == (self.old >= JUDGE_PASS_THRESHOLD)


class ComparingJudge:
    """Scores with both judges; the run keeps the new judge's scores."""

    def __init__(self, new: ConversationScorer, old: ConversationScorer) -> None:
        self._new, self._old = new, old
        self.pairs: list[ScorePair] = []
        self._held: defaultdict[str, int] = defaultdict(int)

    async def score(self, case: GoldenCase, record: ConversationRecord) -> list[JudgeScore]:
        new, old = await asyncio.gather(
            self._new.score(case, record), self._old.score(case, record)
        )
        self._held[case.id] += 1
        conversation = f"{case.id} #{self._held[case.id]}"
        by_criterion = {score.criterion_id: score.score for score in old}
        self.pairs.extend(
            ScorePair(conversation, s.criterion_id, s.score, by_criterion[s.criterion_id])
            for s in new
        )
        return new


def judges_compared(pairs: list[ScorePair]) -> str:
    """The comparison as a Markdown section for the run's report."""
    lines = [
        "## Judges compared on the same conversations (new: one request; old: one per criterion)",
        "",
        "| Criterion | Conversations | Same pass/fail | Mean difference |",
        "|---|---|---|---|",
    ]
    by_criterion: defaultdict[str, list[ScorePair]] = defaultdict(list)
    for pair in pairs:
        by_criterion[pair.criterion_id].append(pair)
    for criterion_id, scored in sorted(by_criterion.items()):
        agreed = sum(pair.agree for pair in scored)
        gap = sum(abs(pair.new - pair.old) for pair in scored) / len(scored)
        lines.append(f"| {criterion_id} | {len(scored)} | {agreed} of {len(scored)} | {gap:.2f} |")
    disagreements = [pair for pair in pairs if not pair.agree]
    lines += ["", f"Disagreements on pass/fail: {len(disagreements)}."]
    lines += [
        f"- {p.conversation} {p.criterion_id}: new {p.new:.2f}, old {p.old:.2f}"
        for p in disagreements
    ]
    return "\n".join(lines) + "\n"
