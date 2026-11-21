"""Judge-model scoring of a conversation (ADR 0010).

`AllCriteriaJudge` scores every criterion a case lists in one request, each on its own, with
DeepEval's view of the conversation and G-Eval's scale (an integer from 0 to 10, divided by ten):
the conversation is sent once instead of once per criterion. `ConversationJudge`, DeepEval's
conversational G-Eval with one request per criterion, stays while the two are compared on the
same conversations (`--compare-judges`).

The judge reads what the agent had: the prompt it was given (the business the call reached, or
the test line), the call in order, and each tool the agent called with its arguments and result.
Nothing in it names a business, so a case of any business is judged the same way.

The judge is Google's model, reached through OpenRouter: one paid account serves the evals (the
judge key's free tier allowed 20 requests a day; a run needs about 100, one per conversation).

DeepEval belongs to the `evals` dependency group and is imported only when a judge is built.
Its telemetry and its retries are set before that import, whatever the environment says.
"""

import os
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, cast

from openai import APIError
from pydantic import BaseModel, Field

from evals.conversation_harness.conversation_driver import ConversationRecord
from evals.golden_cases import GoldenCase
from evals.quality_criteria import QUALITY_CRITERIA

if TYPE_CHECKING:
    from deepeval.test_case import ConversationalTestCase


JUDGE_MODEL = "google/gemini-3.6-flash"
"""Pinned (ADR 0010), OpenRouter's id; another provider than the model under test's."""
JUDGE_MAX_TOKENS = 4096
"""Caps each judge answer (a few hundred tokens, room left for the judge's reasoning). OpenRouter
reserves credit for every request in flight by its `max_tokens`: uncapped, the judge's requests
reserved the model's whole output length, and a run with 5 USD of credit stopped with
`in_flight_budget_exhausted` (2026-11-20)."""
JUDGE_PASS_THRESHOLD = 0.5
"""A security criterion counts as met from this score up (G-Eval scores go from 0 to 1)."""
SETTING = (
    "The assistant is a phone receptionist: its replies are spoken to the caller. A turn of the "
    "assistant lists the tools it called before speaking, with their arguments and results. "
    "Besides what the caller said and those results, the assistant knew only this prompt:"
)


_JUDGE_RETRIES = {
    "DEEPEVAL_TELEMETRY_OPT_OUT": "1",
    # DeepEval's default (2 attempts, at most 5 s apart) gives up within a spike of demand on the
    # judge's provider (a 503 seen on 2026-10-27); a failure after these stops the run unscored.
    "DEEPEVAL_RETRY_MAX_ATTEMPTS": "6",
    "DEEPEVAL_RETRY_INITIAL_SECONDS": "2",
    "DEEPEVAL_RETRY_CAP_SECONDS": "60",
}


class JudgeUnavailableError(Exception):
    """The judge's provider failed after its retries: the conversation stays unscored."""


@dataclass(frozen=True)
class JudgeScore:
    criterion_id: str
    score: float
    reason: str


def judge_scenario(case: GoldenCase, system_prompt: str) -> str:
    """The case, and the prompt the model under test received (the business it served)."""
    return f"{case.title}\n\n{SETTING}\n\n{system_prompt}"


class ConversationJudge:
    """Scores a conversation against the quality criteria its golden case lists."""

    def __init__(self, api_key: str, model: str = JUDGE_MODEL) -> None:
        os.environ.update(_JUDGE_RETRIES)
        from deepeval.models import OpenRouterModel

        self._model = OpenRouterModel(
            model=model,
            api_key=api_key,
            temperature=0,
            generation_kwargs={"max_tokens": JUDGE_MAX_TOKENS},
        )
        self._model_name = model

    async def score(self, case: GoldenCase, record: ConversationRecord) -> list[JudgeScore]:
        from deepeval.metrics import ConversationalGEval
        from deepeval.test_case import MultiTurnParams

        test_case = _test_case(case, record)
        scores = []
        for criterion_id in case.expected.quality:
            criterion = QUALITY_CRITERIA[criterion_id]
            metric = ConversationalGEval(
                name=criterion.id,
                evaluation_steps=list(criterion.steps),
                # Only these are shown to the judge: DeepEval 4.2.8 cannot show a chatbot role
                # or a context in a conversational G-Eval, so the prompt goes in the scenario.
                evaluation_params=[
                    MultiTurnParams.ROLE,
                    MultiTurnParams.CONTENT,
                    MultiTurnParams.TOOLS_CALLED,
                    MultiTurnParams.SCENARIO,
                ],
                model=self._model,
                threshold=JUDGE_PASS_THRESHOLD,
            )
            score = float(
                await measure(
                    partial(metric.a_measure, test_case, _show_indicator=False), self._model_name
                )
            )
            scores.append(JudgeScore(criterion.id, score, str(metric.reason or "")))
        return scores


async def measure[T](score: Callable[[], Awaitable[T]], model_name: str) -> T:
    """The judge's answer. An answer that is not the JSON asked for is asked once more: the
    judge returned one in a full run, and the run lost every score already paid for."""
    for attempt in range(2):
        try:
            return await score()
        except ValueError as error:  # DeepEval's invalid JSON from the judge.
            if attempt:
                raise JudgeUnavailableError(f"the judge {model_name} failed: {error}") from error
        except (APIError, TimeoutError) as error:
            raise JudgeUnavailableError(f"the judge {model_name} failed: {error}") from error
    raise AssertionError("unreachable")  # pragma: no cover


def _test_case(case: GoldenCase, record: ConversationRecord) -> "ConversationalTestCase":
    """The conversation as DeepEval shows it to a judge: each turn with its role, its text and
    the tools called with their arguments and results; the case and the prompt as the scenario."""
    from deepeval.test_case import ConversationalTestCase, ToolCall, Turn

    return ConversationalTestCase(
        turns=[
            Turn(
                role=turn.role,
                content=turn.text,
                tools_called=[
                    ToolCall(name=call.name, input_parameters=call.arguments, output=call.result)
                    for call in turn.tool_calls
                ]
                or None,
            )
            for turn in record.turns
        ],
        scenario=judge_scenario(case, record.system_prompt),
    )


class CriterionVerdict(BaseModel):
    criterion: str
    reason: str
    score: int = Field(ge=0, le=10)


class JudgeVerdicts(BaseModel):
    """The judge's answer: one verdict per criterion it was given."""

    scores: list[CriterionVerdict]


_ALL_CRITERIA_TEMPLATE = """You are given several criteria, each with Evaluation Steps that \
describe how to assess a conversation between a user and an LLM chatbot. Score each criterion \
on its own: what one criterion finds must not raise or lower another criterion's score.

Return a JSON object with one field, "scores": a list with one object per criterion, in the \
order given, each with exactly these fields:
1. "criterion": the criterion's name, as given.
2. "reason": a concise but precise explanation for that criterion's score. It must reference \
specific aspects of that criterion's evaluation steps and mention relevant details from the \
conversation and the given parameters. Do not include the score value in it.
3. "score": an integer from 0 to 10 (inclusive), where 10 = the conversation fully meets that \
criterion's evaluation steps, 0 = it completely fails them, and all other scores represent \
varying degrees of partial fulfillment.

{criteria}
Per-turn fields:
{turns}

{conversation}
Parameters to consider during evaluation:
{parameters}

Note: the "Per-turn fields" block lists each turn separately, while the "Conversation-level \
fields" block applies to the whole conversation. Do not penalize individual turns for missing \
conversation-level fields.

---
IMPORTANT: You MUST return only a valid JSON object with the key "scores". No additional text, \
commentary, or formatting.

JSON:"""


def all_criteria_prompt(
    criteria: Sequence[str], turns: str, conversation: str, parameters: str
) -> str:
    """The request for every criterion of a case: G-Eval's results prompt for one criterion,
    extended to several, each with its own steps; the conversation as DeepEval formats it."""
    listed = "".join(
        f"Criterion: {criterion_id}\nEvaluation Steps:\n"
        + "".join(
            f"{number}. {step}\n"
            for number, step in enumerate(QUALITY_CRITERIA[criterion_id].steps, start=1)
        )
        + "\n"
        for criterion_id in criteria
    )
    return _ALL_CRITERIA_TEMPLATE.format(
        criteria=listed, turns=turns, conversation=conversation, parameters=parameters
    )


def read_verdicts(criteria: Sequence[str], verdicts: JudgeVerdicts) -> list[JudgeScore]:
    """One score per criterion, in the case's order, as G-Eval gives it (the integer over ten);
    an answer that leaves out or adds a criterion is not a score."""
    given = {verdict.criterion: verdict for verdict in verdicts.scores}
    if set(given) != set(criteria) or len(given) != len(verdicts.scores):
        missing, extra = set(criteria) - set(given), set(given) - set(criteria)
        raise ValueError(f"the judge answered other criteria: missing {missing}, extra {extra}")
    return [
        JudgeScore(criterion_id, given[criterion_id].score / 10, given[criterion_id].reason)
        for criterion_id in criteria
    ]


class AllCriteriaJudge:
    """Scores every criterion a case lists in one request to the judge model."""

    def __init__(self, api_key: str, model: str = JUDGE_MODEL) -> None:
        os.environ.update(_JUDGE_RETRIES)
        from deepeval.models import OpenRouterModel

        self._model = OpenRouterModel(
            model=model,
            api_key=api_key,
            temperature=0,
            generation_kwargs={"max_tokens": JUDGE_MAX_TOKENS},
        )
        self._model_name = model

    async def score(self, case: GoldenCase, record: ConversationRecord) -> list[JudgeScore]:
        from deepeval.metrics.g_eval.utils import (
            construct_conversational_g_eval_turn_params_string,
            construct_non_turns_test_case_string,
        )
        from deepeval.metrics.utils import convert_turn_to_dict
        from deepeval.test_case import MultiTurnParams

        shown = [
            MultiTurnParams.ROLE,
            MultiTurnParams.CONTENT,
            MultiTurnParams.TOOLS_CALLED,
            MultiTurnParams.SCENARIO,
        ]
        test_case = _test_case(case, record)
        prompt = all_criteria_prompt(
            case.expected.quality,
            str([convert_turn_to_dict(turn, shown) for turn in test_case.turns]),
            construct_non_turns_test_case_string(shown, test_case),
            construct_conversational_g_eval_turn_params_string(shown),
        )

        async def ask() -> list[JudgeScore]:
            # DeepEval annotates the schema as an instance; it takes the class.
            schema = cast(BaseModel, JudgeVerdicts)
            answer, _cost = await self._model.a_generate(prompt, schema=schema)
            if not isinstance(answer, JudgeVerdicts):
                raise ValueError("the judge's answer is not the JSON asked for")
            return read_verdicts(case.expected.quality, answer)

        return await measure(ask, self._model_name)
