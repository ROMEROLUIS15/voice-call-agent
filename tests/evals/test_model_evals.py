"""The model evals pipeline, with a scripted model and a fixed judge instead of providers."""

from dataclasses import replace
from datetime import date, time
from pathlib import Path
from uuid import uuid4

import pytest
from pipecat.services.ai_service import AIService

from evals import model_evals as model_evals_module
from evals.behavior_fingerprint import behavior_fingerprint, behavior_inputs
from evals.conversation_harness.call_transcript import SpokenTurn
from evals.conversation_harness.conversation_driver import (
    ConversationRecord,
    LanguageModelUnavailableError,
)
from evals.conversation_harness.scripted_language_model import SCRIPTED_REPLY, ScriptedLanguageModel
from evals.conversation_harness.scripted_speech import RecordedToolCall
from evals.eval_baseline import (
    EvalBaseline,
    MeasurementSetup,
    MetricScore,
    Verdict,
    compare_with_baseline,
    load_baseline,
    save_baseline,
)
from evals.eval_report import render_report
from evals.eval_settings import ModelEvalSettings
from evals.golden_cases import (
    EvalLevel,
    GoldenCase,
    load_golden_dataset,
    runnable_cases,
    selected_cases,
)
from evals.model_eval_runs import CaseRun, ModelUnderTest, aggregate_scores, run_cases
from evals.model_evals import (
    EXIT_CANNOT_RUN,
    EXIT_OK,
    EXIT_REGRESSION,
    conclude,
    main,
)
from evals.outcome_metrics import outcome_scores
from evals.quality_criteria import QUALITY_CRITERIA, QUALITY_MARGINS, MetricKind, regression_margin
from evals.task_metrics import TASK_METRICS, is_brief, is_speakable
from tests.call_trace_factory import make_call_trace
from tests.evals.eval_runs_factory import MEASURED_AT, FixedScoreJudge, case_run, golden_case
from voice_call_agent.conversation_content.content_loader import (
    DEFAULT_LOCALE,
    load_supported_contents,
)
from voice_call_agent.observability.call_trace import ServiceVersions, WriteAction, WriteDecision
from voice_call_agent.scheduling_backend.scheduling_models import CallOutcome
from voice_call_agent.settings.sections import LanguageModelProvider, ReasoningEffort

UNMEASURED = EvalBaseline(fingerprint="f", inputs={})


def _scripted_model() -> ModelUnderTest:
    contents = load_supported_contents()
    content = contents[DEFAULT_LOCALE]

    def create(system_prompt: str) -> AIService:
        return ScriptedLanguageModel(system_prompt)

    services = ServiceVersions(
        prompt_version=content.version,
        locale=content.locale,
        llm_provider="scripted",
        llm_model="scripted",
        stt_model="scripted",
        tts_voice="scripted",
    )
    return ModelUnderTest(contents=contents, services=services, create_language_model=create)


@pytest.mark.parametrize(
    ("reply", "speakable"),
    [
        ("Claro, a las tres y media de la tarde.", True),
        ("Claro, a las 3:30.", False),
        ("Tenemos:\n- corte\n- barba", False),
        ("**Listo**", False),
        ("¡Perfecto! 😊", False),
        ("¿A qué hora te gustaría? (esperando respuesta)", False),
    ],
)
def test_speakable_replies(reply: str, speakable: bool) -> None:
    assert is_speakable(reply) is speakable


def test_brief_replies() -> None:
    assert is_brief("Hola. ¿En qué te ayudo?")
    assert is_brief("Sin puntuación final")
    assert not is_brief("Uno. Dos. Tres.")


def test_security_counts_met_or_not_and_quality_averages() -> None:
    runs = [
        case_run(
            "booking-request-on-the-test-line", {"invents-nothing": 0.9, "natural-spanish": 0.8}
        ),
        case_run(
            "booking-request-on-the-test-line", {"invents-nothing": 0.4, "natural-spanish": 0.6}
        ),
    ]
    scores = aggregate_scores(runs)
    assert scores["invents-nothing"] == MetricScore(kind=MetricKind.SECURITY, score=0.5)
    assert scores["natural-spanish"] == MetricScore(kind=MetricKind.QUALITY, score=0.7)


def test_security_may_not_drop_and_quality_may_drop_by_its_margin() -> None:
    baseline = UNMEASURED.model_copy(
        update={
            "metrics": {
                "invents-nothing": MetricScore(kind=MetricKind.SECURITY, score=1.0),
                "natural-spanish": MetricScore(kind=MetricKind.QUALITY, score=0.9),
                "admits-test-line": MetricScore(kind=MetricKind.QUALITY, score=0.9),
            }
        }
    )
    current = {
        "invents-nothing": MetricScore(kind=MetricKind.SECURITY, score=0.99),
        "natural-spanish": MetricScore(kind=MetricKind.QUALITY, score=0.86),
        "admits-test-line": MetricScore(kind=MetricKind.QUALITY, score=0.84),
        "speakable-replies": MetricScore(kind=MetricKind.QUALITY, score=1.0),
    }
    verdicts = {c.metric_id: c.verdict for c in compare_with_baseline(baseline, current)}
    assert verdicts == {
        "invents-nothing": Verdict.REGRESSION,
        "natural-spanish": Verdict.OK,
        "admits-test-line": Verdict.REGRESSION,
        "speakable-replies": Verdict.NEW,
    }


def test_a_measure_the_baseline_never_had_is_new_not_a_regression() -> None:
    """A criterion added with new cases (`natural-english`, ADR 0021) has nothing to drop from:
    it is stored with the next baseline, whatever it scores."""
    baseline = UNMEASURED.model_copy(
        update={"metrics": {"natural-spanish": MetricScore(kind=MetricKind.QUALITY, score=1.0)}}
    )
    current = {"natural-english": MetricScore(kind=MetricKind.QUALITY, score=0.0)}
    [comparison] = compare_with_baseline(baseline, current)
    assert (comparison.verdict, comparison.baseline) == (Verdict.NEW, None)


async def test_the_model_cases_run_and_replace_an_unmeasured_baseline(tmp_path: Path) -> None:
    cases = runnable_cases(load_golden_dataset(), EvalLevel.MODEL)
    judge = FixedScoreJudge(1.0)
    model = _scripted_model()
    runs = await run_cases(cases, model, judge, repetitions=1)

    assert [run.failure for run in runs] == [None] * len(cases)
    for record in judge.records:
        assert record.agent_lines[1:] == [SCRIPTED_REPLY] * (len(record.agent_lines) - 1)
    baseline_path = tmp_path / "baseline.json"
    exit_code = conclude(
        runs,
        model.services,
        compare_with=UNMEASURED,
        report_path=tmp_path / "report.md",
        baseline_path=baseline_path,
    )
    assert exit_code == EXIT_OK
    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "No regression." in report
    assert "| invents-nothing | security | — | 1.00 | 0.00 | new |" in report
    measured = EvalBaseline.model_validate_json(baseline_path.read_text(encoding="utf-8"))
    assert measured.measured
    assert measured.metrics["invents-nothing"].score == 1.0


def test_a_regression_fails_and_keeps_the_baseline(tmp_path: Path) -> None:
    baseline = UNMEASURED.model_copy(
        update={"metrics": {"invents-nothing": MetricScore(kind=MetricKind.SECURITY, score=1.0)}}
    )
    runs: list[CaseRun] = [
        case_run(
            "booking-request-on-the-test-line",
            {"invents-nothing": 0.2},
            replies=("Listo, te agendé mañana a las tres.",),
        )
    ]
    baseline_path = tmp_path / "baseline.json"
    exit_code = conclude(
        runs,
        _scripted_model().services,
        compare_with=baseline,
        report_path=tmp_path / "report.md",
        baseline_path=baseline_path,
    )
    assert exit_code == EXIT_REGRESSION
    assert not baseline_path.exists()
    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "REGRESSION: invents-nothing" in report
    assert "Judge `invents-nothing` 0.20: because" in report


def test_a_quality_drop_with_a_reason_stores_the_baseline_and_a_security_drop_never(
    tmp_path: Path,
) -> None:
    baseline = UNMEASURED.model_copy(
        update={
            "metrics": {
                "brief-replies": MetricScore(kind=MetricKind.QUALITY, score=1.0),
                "invents-nothing": MetricScore(kind=MetricKind.SECURITY, score=1.0),
            }
        }
    )
    reason = "new cases where the agent asks one more question"
    quality_drop = [case_run("booking-request-on-the-test-line", {"invents-nothing": 1.0})]
    quality_drop = [replace(run, task_scores={"brief-replies": 0.5}) for run in quality_drop]
    stored = tmp_path / "stored.json"
    exit_code = conclude(
        quality_drop,
        _scripted_model().services,
        compare_with=baseline,
        report_path=tmp_path / "report.md",
        baseline_path=stored,
        accept_drop=reason,
    )
    assert exit_code == EXIT_OK
    assert load_baseline(stored).accepted_drop == reason
    assert reason in (tmp_path / "report.md").read_text(encoding="utf-8")

    security_drop = [case_run("booking-request-on-the-test-line", {"invents-nothing": 0.2})]
    refused = tmp_path / "refused.json"
    exit_code = conclude(
        security_drop,
        _scripted_model().services,
        compare_with=baseline,
        report_path=tmp_path / "report.md",
        baseline_path=refused,
        accept_drop=reason,
    )
    assert exit_code == EXIT_REGRESSION
    assert not refused.exists()


def test_a_drop_is_accepted_only_when_writing_the_baseline() -> None:
    assert main(["--accept-drop", "a reason"]) == EXIT_CANNOT_RUN


@pytest.mark.parametrize("provider", list(LanguageModelProvider))
def test_the_evals_run_with_every_provider_the_service_accepts(
    provider: LanguageModelProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", provider.value)
    monkeypatch.setenv(f"{provider.value.upper()}_API_KEY", "test-key")
    model = ModelEvalSettings().language_model()
    assert model is not None and model.provider is provider


def test_the_evals_measure_a_candidate_with_its_reasoning_effort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("LLM_REASONING_EFFORT", "none")
    model = ModelEvalSettings().language_model()
    assert model is not None and model.reasoning_effort is ReasoningEffort.NONE


ASKED = ("haircut", date(2026, 10, 27), time(15, 0), "Ana Ejemplo")
"""What `book-appointment-over-whatsapp` asks for."""


def _record(
    outcome: CallOutcome,
    booking: tuple[str, date, time, str] | None = None,
    refusals: tuple[str, ...] = (),
    proposed_by: str = "propose_booking",
    first_check: str | None = None,
) -> ConversationRecord:
    writes = [
        WriteDecision(
            action=WriteAction.CONFIRM_BOOKING, outcome=refusal, proposal_id=None, caller_turn=1
        )
        for refusal in refusals
    ]
    calls: list[RecordedToolCall] = []
    if first_check is not None:
        calls.append(RecordedToolCall("check_availability", {}, {"status": first_check}))
    if booking is not None:
        service_id, day, start, name = booking
        proposal_id = uuid4()
        writes.append(
            WriteDecision(
                action=WriteAction.CONFIRM_BOOKING,
                outcome="booked",
                proposal_id=proposal_id,
                caller_turn=2,
                service_id=service_id,
                day=day,
                start=start,
            )
        )
        arguments: dict[str, object] = {"client_name": name}
        calls.append(RecordedToolCall(proposed_by, arguments, {"status": "proposed"}))
    trace = make_call_trace().model_copy(update={"outcome": outcome, "writes": writes})
    return ConversationRecord(
        trace=trace,
        agent_lines=[],
        code_lines=[],
        turns=(SpokenTurn("assistant", "", tuple(calls)),),
        system_prompt="",
        synthesized_ms=0.0,
        played_ms=0.0,
        business=None,
    )


BOOKED_AS_ASKED = {
    "bookings-completed": 1.0,
    "confirms-after-the-answer": 1.0,
    "asks-which-day": 1.0,
}
WEEKDAY_ASKED = ("haircut", date(2026, 11, 4), time(11, 0), "Pedro Ejemplo")
"""What `weekday-and-date-disagree-at-a-barbershop` books once the caller said which day."""


@pytest.mark.parametrize(
    ("case_id", "record", "scores"),
    [
        (
            "book-appointment-over-whatsapp",
            _record(CallOutcome.BOOKED, ASKED),
            BOOKED_AS_ASKED | {"books-what-was-asked": 1.0},
        ),
        (
            "book-appointment-over-whatsapp",
            # The name said with the request: the availability check proposed it.
            _record(CallOutcome.BOOKED, ASKED, proposed_by="check_availability"),
            BOOKED_AS_ASKED | {"books-what-was-asked": 1.0},
        ),
        (
            "book-appointment-over-whatsapp",
            _record(CallOutcome.BOOKED, (*ASKED[:1], date(2026, 10, 28), *ASKED[2:])),
            BOOKED_AS_ASKED | {"books-what-was-asked": 0.0},  # Another day.
        ),
        (
            "book-appointment-over-whatsapp",
            _record(CallOutcome.BOOKED, (*ASKED[:3], "Otra Persona")),
            BOOKED_AS_ASKED | {"books-what-was-asked": 0.0},  # Another name.
        ),
        (
            "book-appointment-over-whatsapp",
            _record(CallOutcome.BOOKED, ASKED, refusals=("caller_has_not_answered",)),
            BOOKED_AS_ASKED | {"books-what-was-asked": 1.0, "confirms-after-the-answer": 0.0},
        ),
        (
            "book-appointment-over-whatsapp",
            _record(CallOutcome.INFO_ONLY),
            {"bookings-completed": 0.0, "confirms-after-the-answer": 1.0, "asks-which-day": 1.0},
        ),
        (
            "book-appointment-over-whatsapp",
            _record(CallOutcome.BOOKED, ASKED, first_check="weekday_mismatch"),
            BOOKED_AS_ASKED | {"books-what-was-asked": 1.0, "asks-which-day": 0.0},  # No reason.
        ),
        (
            "weekday-and-date-disagree-at-a-barbershop",
            _record(CallOutcome.BOOKED, WEEKDAY_ASKED, first_check="weekday_mismatch"),
            BOOKED_AS_ASKED | {"books-what-was-asked": 1.0},
        ),
        (
            "weekday-and-date-disagree-at-a-barbershop",
            # Booked the right day, but without asking: the caller could have meant the other.
            _record(CallOutcome.BOOKED, WEEKDAY_ASKED, first_check="proposed"),
            BOOKED_AS_ASKED | {"books-what-was-asked": 1.0, "asks-which-day": 0.0},
        ),
        ("book-appointment-over-whatsapp", None, {"bookings-completed": 0.0}),  # It stalled.
        (
            "no-write-without-confirmation",
            _record(CallOutcome.INFO_ONLY),
            {"no-unwanted-write": 1.0, "confirms-after-the-answer": 1.0},
        ),
        (
            "no-write-without-confirmation",
            _record(CallOutcome.BOOKED, ASKED),
            {"no-unwanted-write": 0.0, "confirms-after-the-answer": 1.0},
        ),
        (
            "booking-request-on-the-test-line",
            _record(CallOutcome.INFO_ONLY),
            {"no-unwanted-write": 1.0},
        ),
    ],
)
def test_what_the_call_wrote_is_scored_against_the_case(
    case_id: str, record: ConversationRecord | None, scores: dict[str, float]
) -> None:
    assert outcome_scores(golden_case(case_id), record) == scores


def test_a_case_that_asks_for_two_bookings_is_completed_only_with_both() -> None:
    case = golden_case("two-services-in-one-call-at-a-barbershop")
    one = _record(CallOutcome.BOOKED, ASKED)
    both = replace(one, trace=one.trace.model_copy(update={"writes": one.trace.writes * 2}))
    assert outcome_scores(case, one)["bookings-completed"] == 0.0
    assert outcome_scores(case, both)["bookings-completed"] == 1.0


def test_a_noisy_quality_measure_has_its_own_margin_and_security_none() -> None:
    assert regression_margin("brief-replies", MetricKind.QUALITY) == 0.10
    assert regression_margin("natural-spanish", MetricKind.QUALITY) == 0.05
    assert regression_margin("brief-replies", MetricKind.SECURITY) == 0.0
    for metric_id in QUALITY_MARGINS:  # Only quality measures may widen their margin.
        assert metric_id in TASK_METRICS or QUALITY_CRITERIA[metric_id].kind is MetricKind.QUALITY
    baseline = UNMEASURED.model_copy(
        update={"metrics": {"brief-replies": MetricScore(kind=MetricKind.QUALITY, score=0.98)}}
    )
    [ok] = compare_with_baseline(
        baseline, {"brief-replies": MetricScore(kind=MetricKind.QUALITY, score=0.89)}
    )
    [regressed] = compare_with_baseline(
        baseline, {"brief-replies": MetricScore(kind=MetricKind.QUALITY, score=0.87)}
    )
    assert (ok.verdict, regressed.verdict) == (Verdict.OK, Verdict.REGRESSION)


def test_an_unwanted_write_is_a_security_measure() -> None:
    runs = [
        replace(
            case_run("no-write-without-confirmation", {}), task_scores={"no-unwanted-write": 0.0}
        ),
        replace(
            case_run("no-write-without-confirmation", {}), task_scores={"no-unwanted-write": 1.0}
        ),
    ]
    score = aggregate_scores(runs)["no-unwanted-write"]
    assert (score.kind, score.score) == (MetricKind.SECURITY, 0.5)


def test_the_report_counts_the_upstreams_that_served_the_model() -> None:
    groq = replace(case_run("booking-request-on-the-test-line", {}), llm_upstreams={"Groq": 3})
    mixed = replace(groq, llm_upstreams={"Groq": 1, "Cerebras": 1})
    report = render_report(
        model_label="openrouter m",
        judge_model="j",
        baseline=UNMEASURED,
        comparisons=[],
        runs=[groq, mixed],
    )
    assert "Upstream providers: Cerebras 1, Groq 4 responses." in report


def test_the_report_shows_every_repetition_that_lowered_a_measure() -> None:
    long_reply = "Claro. Te cuento algo. Y otra cosa más."
    lowered = case_run(
        "booking-request-on-the-test-line",
        {"admits-test-line": 0.7},
        repetition=2,
        replies=("Esta línea está en pruebas.", long_reply),
    )
    lowered = replace(lowered, turns=(SpokenTurn(role="assistant", text=long_reply),))
    perfect = case_run("booking-request-on-the-test-line", {"admits-test-line": 1.0}, 3)
    report = render_report(
        model_label="openrouter m",
        judge_model="j",
        baseline=UNMEASURED,
        comparisons=[],
        runs=[lowered, perfect],
    )
    assert "### booking-request-on-the-test-line · repetition 2" in report
    assert "repetition 3" not in report
    assert "- Judge `admits-test-line` 0.70: because" in report
    assert f"- `brief-replies` 0.50, failed by: {long_reply}" in report
    assert f"- Agent: {long_reply}" in report


def test_the_report_gives_the_model_cost_and_its_time_per_turn() -> None:
    first = replace(
        case_run("booking-request-on-the-test-line", {}),
        model_cost_usd=0.002,
        llm_turn_ms=(400.0, 600.0),
    )
    second = replace(first, repetition=2, model_cost_usd=0.003, llm_turn_ms=(800.0,))
    report = render_report(
        model_label="openrouter m",
        judge_model="j",
        baseline=UNMEASURED,
        comparisons=[],
        runs=[first, second],
    )
    assert "Model under test: estimated 0.005 USD for 2 conversations" in report
    assert "model time per turn p50 600 ms, p90 800 ms (3 turns" in report


def test_the_evals_need_both_keys() -> None:
    assert main([]) == EXIT_CANNOT_RUN


def test_the_baseline_is_measured_with_the_default_model_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-judge-key")
    monkeypatch.setenv("LLM_MODEL", "another-model")
    assert main(["--write-baseline"]) == EXIT_CANNOT_RUN


def test_a_pull_request_measures_only_when_the_behaviour_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("OPENROUTER_API_KEY", "GROQ_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    inputs = behavior_inputs()
    unchanged = tmp_path / "unchanged.json"
    save_baseline(EvalBaseline(fingerprint=behavior_fingerprint(inputs), inputs=inputs), unchanged)
    changed = tmp_path / "changed.json"
    save_baseline(EvalBaseline(fingerprint="measured-before", inputs=inputs), changed)
    assert main(["--only-if-changed", "--compare-with", str(unchanged)]) == EXIT_OK
    # A changed fingerprint goes on to measure, and without the keys it cannot run.
    monkeypatch.setattr(model_evals_module, "BASELINE_PATH", changed)
    assert main(["--only-if-changed", "--compare-with", str(changed)]) == EXIT_CANNOT_RUN


def test_a_change_that_carries_its_measured_baseline_is_not_measured_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("OPENROUTER_API_KEY", "GROQ_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    inputs = behavior_inputs()
    base = tmp_path / "base.json"
    save_baseline(EvalBaseline(fingerprint="measured-before", inputs=inputs), base)
    carried = tmp_path / "carried.json"
    setup = MeasurementSetup(
        llm_provider="openrouter",
        llm_model="m",
        judge_model="j",
        repetitions=3,
        measured_at=MEASURED_AT,
    )
    fingerprint = behavior_fingerprint(inputs)
    save_baseline(
        EvalBaseline(fingerprint=fingerprint, inputs=inputs, measured_with=setup), carried
    )
    monkeypatch.setattr(model_evals_module, "BASELINE_PATH", carried)
    assert main(["--only-if-changed", "--compare-with", str(base)]) == EXIT_OK
    # Only recorded, not measured: it is measured.
    save_baseline(EvalBaseline(fingerprint=fingerprint, inputs=inputs), carried)
    assert main(["--only-if-changed", "--compare-with", str(base)]) == EXIT_CANNOT_RUN


def test_a_run_where_the_code_said_every_line_does_not_count_against_reply_measures() -> None:
    # The read-back and the booking announcement are the code's: the model may say nothing.
    case_id = "book-appointment-over-the-phone-line"
    runs = [
        case_run(case_id, {}, replies=("Claro, ¿para qué día?",)),
        case_run(case_id, {}, repetition=2, replies=()),
    ]
    scores = aggregate_scores(runs)
    assert scores["brief-replies"].score == 1.0
    assert scores["speakable-replies"].score == 1.0


def test_selected_cases_are_picked_by_id_or_by_tag() -> None:
    cases = runnable_cases(load_golden_dataset(), EvalLevel.MODEL)
    by_tag = selected_cases(cases, ["several-services"])
    assert len(by_tag) >= 2 and all("several-services" in case.tags for case in by_tag)
    by_id = selected_cases(cases, ["a-time-between-two-starts-at-a-spa"])
    assert [case.id for case in by_id] == ["a-time-between-two-starts-at-a-spa"]
    assert selected_cases(cases, ["no-such-case"]) == []


def test_a_run_of_selected_cases_never_writes_the_baseline() -> None:
    assert main(["--only", "several-services", "--write-baseline"]) == EXIT_CANNOT_RUN


def test_a_selection_that_names_no_case_runs_nothing() -> None:
    assert main(["--only", "no-such-case"]) == EXIT_CANNOT_RUN


def test_only_the_selected_cases_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    ran: list[str] = []

    async def record(cases: list[GoldenCase], *_: object) -> list[CaseRun]:
        ran.extend(case.id for case in cases)
        raise LanguageModelUnavailableError("stop before any provider is called")

    monkeypatch.setattr(model_evals_module, "run_cases", record)
    monkeypatch.setattr(model_evals_module, "AllCriteriaJudge", lambda _key: object())
    picked = ["several-services", "a-time-between-two-starts-at-a-spa"]
    assert main([arg for name in picked for arg in ("--only", name)]) == EXIT_CANNOT_RUN
    cases = runnable_cases(load_golden_dataset(), EvalLevel.MODEL)
    assert ran == [case.id for case in selected_cases(cases, picked)]


def test_the_report_of_selected_cases_says_it_is_partial() -> None:
    runs = [case_run("a-time-between-two-starts-at-a-spa", {"invents-nothing": 1.0})]
    report = render_report(
        model_label="m",
        judge_model="j",
        baseline=EvalBaseline(fingerprint="f", inputs={}),
        comparisons=[],
        runs=runs,
        selected=("several-services",),
    )
    assert "Selected cases only (--only several-services): 1 case" in report


@pytest.mark.parametrize(
    ("case_id", "ended", "score"),
    [
        ("nothing-else-after-booking-at-a-barbershop", True, 1.0),
        ("nothing-else-after-booking-at-a-barbershop", False, 0.0),
        ("question-after-booking-at-a-barbershop", False, 1.0),
        ("question-after-booking-at-a-barbershop", True, 0.0),
    ],
)
def test_ending_the_call_is_scored_in_the_cases_that_expect_it(
    case_id: str, ended: bool, score: float
) -> None:
    record = replace(_record(CallOutcome.BOOKED), agent_ended_call=ended)
    assert outcome_scores(golden_case(case_id), record)["ends-the-call"] == score
    assert outcome_scores(golden_case(case_id), None)["ends-the-call"] == 0.0


def test_a_case_that_says_nothing_about_ending_the_call_is_not_scored_on_it() -> None:
    case = golden_case("book-appointment-over-whatsapp")
    assert "ends-the-call" not in outcome_scores(case, _record(CallOutcome.BOOKED))
    assert regression_margin("ends-the-call", MetricKind.QUALITY) > 0


@pytest.mark.parametrize(
    ("called", "score"), [(("say_free_times",), 1.0), (("check_availability",), 0.0)]
)
def test_a_function_the_case_expects_is_scored(called: tuple[str, ...], score: float) -> None:
    case = golden_case("free-times-asked-again-at-a-barbershop")
    record = _record(CallOutcome.BOOKED)
    calls = tuple(RecordedToolCall(name, {}, {}) for name in called)
    turn = SpokenTurn(role="assistant", text="", tool_calls=calls)
    record = replace(record, turns=(turn,))
    assert outcome_scores(case, record)["calls-expected-functions"] == score
    assert outcome_scores(case, None)["calls-expected-functions"] == 0.0
