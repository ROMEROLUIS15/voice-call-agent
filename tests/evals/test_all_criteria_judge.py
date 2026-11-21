"""The judge scores every criterion of a conversation in one request, each on its own, on the
same 0 to 10 scale divided by ten that DeepEval's conversational G-Eval gives the run today."""

import pytest

from evals.judge_comparison import ComparingJudge, ScorePair, judges_compared
from evals.judge_scoring import (
    CriterionVerdict,
    JudgeScore,
    JudgeVerdicts,
    all_criteria_prompt,
    read_verdicts,
)
from evals.quality_criteria import QUALITY_CRITERIA
from tests.evals.eval_runs_factory import FixedScoreJudge, golden_case

CRITERIA = ("invents-nothing", "natural-spanish")


def _verdicts(*scored: tuple[str, int]) -> JudgeVerdicts:
    return JudgeVerdicts(
        scores=[CriterionVerdict(criterion=c, reason=f"why {c}", score=s) for c, s in scored]
    )


def test_the_prompt_lists_every_criterion_with_its_own_steps_and_the_conversation() -> None:
    prompt = all_criteria_prompt(CRITERIA, "TURNS", "CONVERSATION-LEVEL", "PARAMETERS")
    for criterion_id in CRITERIA:
        assert f"Criterion: {criterion_id}" in prompt
        for step in QUALITY_CRITERIA[criterion_id].steps:
            assert step in prompt
    assert "TURNS" in prompt and "CONVERSATION-LEVEL" in prompt and "PARAMETERS" in prompt
    assert "on its own" in prompt and '"scores"' in prompt


def test_each_score_is_its_integer_over_ten_in_the_case_s_order() -> None:
    scores = read_verdicts(CRITERIA, _verdicts(("natural-spanish", 7), ("invents-nothing", 10)))
    assert scores == [
        JudgeScore("invents-nothing", 1.0, "why invents-nothing"),
        JudgeScore("natural-spanish", 0.7, "why natural-spanish"),
    ]


def test_an_answer_missing_or_adding_a_criterion_is_not_a_score() -> None:
    with pytest.raises(ValueError, match="natural-spanish"):
        read_verdicts(CRITERIA, _verdicts(("invents-nothing", 10)))
    with pytest.raises(ValueError, match="admits-test-line"):
        read_verdicts(CRITERIA, _verdicts(*((c, 10) for c in (*CRITERIA, "admits-test-line"))))


def test_a_score_outside_zero_to_ten_is_refused() -> None:
    with pytest.raises(ValueError):
        CriterionVerdict(criterion="invents-nothing", reason="r", score=11)


async def test_comparing_judges_keeps_the_new_scores_and_records_both() -> None:
    new, old = FixedScoreJudge(0.7), FixedScoreJudge(1.0)
    judge = ComparingJudge(new, old)
    case = golden_case("a-day-the-caller-never-said-at-a-barbershop")
    record = object()
    scores = await judge.score(case, record)  # type: ignore[arg-type]
    assert [s.score for s in scores] == [0.7, 0.7]
    assert new.records == old.records == [record]
    assert [(p.criterion_id, p.new, p.old) for p in judge.pairs] == [
        ("invents-nothing", 0.7, 1.0),
        ("natural-spanish", 0.7, 1.0),
    ]


def test_the_comparison_says_per_criterion_how_often_both_judges_agree() -> None:
    pairs = [
        ScorePair("c1", "invents-nothing", new=1.0, old=1.0),
        ScorePair("c2", "invents-nothing", new=0.3, old=0.8),  # They disagree on pass/fail.
        ScorePair("c1", "natural-spanish", new=0.9, old=1.0),
    ]
    report = judges_compared(pairs)
    assert "| invents-nothing | 2 | 1 of 2 | 0.25 |" in report
    assert "| natural-spanish | 1 | 1 of 1 | 0.10 |" in report
    assert "c2" in report  # Every disagreement is named.
