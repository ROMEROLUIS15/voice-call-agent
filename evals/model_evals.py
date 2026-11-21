"""Model evals against the baseline (`docs/evals/golden-dataset.md`, ADR 0010).

    uv run --env-file .env --group evals python -m evals.model_evals [options]

Runs every active model-level golden case with the configured language model, scores the
conversations (task metrics and the judge) and compares them with a baseline. Needs the key of
the model's provider and `OPENROUTER_API_KEY` for the judge. Exit code: 0 no regression,
1 regression, 2 the evals could not run (a missing key, or a provider that failed during the run).
With `--write-baseline --accept-drop REASON`, a drop of quality measures only is stored with its
reason: a change that adds harder cases is not blocked by its own cases. With `--only-if-changed`
(pull requests), nothing runs when the behaviour fingerprint equals the baseline's, or when the
branch already carries a baseline measured for its fingerprint (stored by `--write-baseline`,
which compared it then): a run costs provider credits. With `--only CASE_OR_TAG` (repeatable),
only the active model-level cases with that id or tag run, to check a change cheaply while it is
built; such a run compares a subset with the baseline of every case and never stores a baseline.
The judge scores every criterion of a conversation in one request; with `--compare-judges`, the
per-criterion judge scores the same conversations too and the report compares them, criterion by
criterion (the run keeps the one-request judge's scores).
"""

import argparse
import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path

from evals.behavior_fingerprint import (
    behavior_fingerprint,
    behavior_inputs,
    default_language_model,
    model_configuration,
)
from evals.conversation_harness.conversation_driver import LanguageModelUnavailableError
from evals.eval_baseline import (
    BASELINE_PATH,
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
from evals.judge_comparison import ComparingJudge, judges_compared
from evals.judge_scoring import (
    JUDGE_MODEL,
    AllCriteriaJudge,
    ConversationJudge,
    JudgeUnavailableError,
)
from evals.model_eval_runs import (
    CaseRun,
    ModelUnderTest,
    aggregate_scores,
    run_cases,
)
from evals.quality_criteria import REPETITIONS, MetricKind
from voice_call_agent.adapters.language_model_providers.provider_selection import (
    LanguageModelChoice,
    select_language_model,
)
from voice_call_agent.conversation_content.content_loader import load_conversation_content
from voice_call_agent.observability.call_trace import ServiceVersions
from voice_call_agent.settings.sections import LanguageModelSettings

EXIT_OK, EXIT_REGRESSION, EXIT_CANNOT_RUN = 0, 1, 2
_DEFAULT_REPORT = Path("var/evals/report.md")


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m evals.model_evals")
    parser.add_argument("--compare-with", type=Path, default=BASELINE_PATH, metavar="BASELINE")
    parser.add_argument("--report", type=Path, default=_DEFAULT_REPORT)
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--write-baseline",
        action="store_true",
        help="measure and, without regression, store the scores as the new baseline",
    )
    action.add_argument(
        "--record-fingerprint",
        action="store_true",
        help="record the behaviour inputs without measuring; only while never measured",
    )
    parser.add_argument(
        "--accept-drop",
        metavar="REASON",
        help="with --write-baseline, store it although quality measures dropped, for this reason",
    )
    parser.add_argument(
        "--only-if-changed",
        action="store_true",
        help="run only when the behaviour fingerprint differs from the compared baseline's",
    )
    parser.add_argument(
        "--only",
        action="append",
        metavar="CASE_OR_TAG",
        help="run only the cases with this id or tag (repeatable); never stores a baseline",
    )
    parser.add_argument(
        "--compare-judges",
        action="store_true",
        help="also score with the per-criterion judge and compare (the run keeps the new scores)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    arguments = _arguments(argv)
    if arguments.record_fingerprint:
        return record_unmeasured_fingerprint(BASELINE_PATH)
    if arguments.only_if_changed and not behavior_changed(load_baseline(arguments.compare_with)):
        print("Nothing to measure: the behaviour fingerprint equals the baseline's.")
        return EXIT_OK
    if arguments.only_if_changed and measured_for_this_behavior(load_baseline(BASELINE_PATH)):
        print("Nothing to measure: this change carries a baseline measured for its behaviour.")
        return EXIT_OK
    cases = cases_to_run(arguments.only, writes_baseline=arguments.write_baseline)
    if not cases:
        return EXIT_CANNOT_RUN
    settings = ModelEvalSettings()
    model = settings.language_model()
    if model is None or settings.openrouter_api_key is None:
        print(
            "Cannot run: the model's provider key and OPENROUTER_API_KEY (the judge's) are needed."
        )
        return EXIT_CANNOT_RUN
    if arguments.write_baseline and _differs_from_default(model):
        print("Cannot write the baseline: it is measured with the default model only.")
        return EXIT_CANNOT_RUN
    if arguments.accept_drop and not arguments.write_baseline:
        print("--accept-drop only applies to --write-baseline.")
        return EXIT_CANNOT_RUN
    under_test = model_under_test(select_language_model(model))
    judge = conversation_judge(
        settings.openrouter_api_key.get_secret_value(), compare=arguments.compare_judges
    )
    try:
        runs = asyncio.run(run_cases(cases, under_test, judge))
    except (LanguageModelUnavailableError, JudgeUnavailableError) as error:
        # Scoring these conversations would measure the provider, not the agent.
        print(f"Cannot run: {error}. Nothing was scored or stored; run the evals again.")
        return EXIT_CANNOT_RUN
    return conclude(
        runs,
        under_test.services,
        compare_with=load_baseline(arguments.compare_with),
        report_path=arguments.report,
        baseline_path=BASELINE_PATH if arguments.write_baseline else None,
        accept_drop=arguments.accept_drop,
        selected=tuple(arguments.only or ()),
        appendix=judges_compared(judge.pairs) if isinstance(judge, ComparingJudge) else "",
    )


def conversation_judge(api_key: str, *, compare: bool) -> AllCriteriaJudge | ComparingJudge:
    """The one-request judge, or both judges on the same conversations when comparing."""
    if compare:
        return ComparingJudge(AllCriteriaJudge(api_key), ConversationJudge(api_key))
    return AllCriteriaJudge(api_key)


def cases_to_run(only: list[str] | None, *, writes_baseline: bool) -> list[GoldenCase]:
    """Every active model-level case, or those `only` names by id or tag; none, with the reason
    printed, when a selection would store a baseline or names no case."""
    cases = runnable_cases(load_golden_dataset(), EvalLevel.MODEL)
    if not only:
        return cases
    if writes_baseline:
        print("Cannot write the baseline from selected cases: it is measured on every case.")
        return []
    chosen = selected_cases(cases, only)
    if not chosen:
        print(f"No active model-level case has this id or tag: {', '.join(only)}.")
    return chosen


def behavior_changed(baseline: EvalBaseline) -> bool:
    """Whether what shapes the agent's replies differs from what the baseline was measured with."""
    return behavior_fingerprint(behavior_inputs()) != baseline.fingerprint


def measured_for_this_behavior(baseline: EvalBaseline) -> bool:
    """Whether the baseline was measured, not only recorded, for the current behaviour."""
    return baseline.measured and not behavior_changed(baseline)


def model_under_test(choice: LanguageModelChoice) -> ModelUnderTest:
    content = load_conversation_content()
    return ModelUnderTest(
        content=content,
        services=ServiceVersions(
            prompt_version=content.version,
            locale=content.locale,
            llm_provider=choice.provider,
            llm_model=choice.model,
            stt_model="scripted",
            tts_voice="scripted",
        ),
        create_language_model=choice.create,
    )


def conclude(
    runs: list[CaseRun],
    services: ServiceVersions,
    *,
    compare_with: EvalBaseline,
    report_path: Path,
    baseline_path: Path | None,
    accept_drop: str | None = None,
    selected: tuple[str, ...] = (),
    appendix: str = "",
) -> int:
    """Score, compare and report; store the new baseline in `baseline_path` if given.
    `selected`: the ids or tags a run of selected cases was limited to; `appendix`: a section
    added at the end of the report (the judges compared).

    A regression keeps the old baseline, unless only quality measures dropped and `accept_drop`
    says why: a security measure may never drop (constitution §16).
    """
    scores = aggregate_scores(runs)
    comparisons = compare_with_baseline(compare_with, scores)
    regressions = [c for c in comparisons if c.verdict is Verdict.REGRESSION]
    accepted = bool(regressions) and accept_drop is not None and baseline_path is not None
    accepted = accepted and all(c.kind is MetricKind.QUALITY for c in regressions)
    report = render_report(
        model_label=f"{services.llm_provider} {services.llm_model}",
        judge_model=JUDGE_MODEL,
        baseline=compare_with,
        comparisons=comparisons,
        runs=runs,
        accepted_drop=accept_drop if accepted else None,
        selected=selected,
    )
    report += f"\n{appendix}" if appendix else ""
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")
    print(report)
    if regressions and not accepted:
        return EXIT_REGRESSION
    if baseline_path is not None:
        baseline = measured_baseline(
            scores,
            services.llm_provider,
            services.llm_model,
            accept_drop if accepted else None,
        )
        save_baseline(baseline, baseline_path)
    return EXIT_OK


def measured_baseline(
    scores: dict[str, MetricScore],
    provider: str,
    model: str,
    accepted_drop: str | None = None,
) -> EvalBaseline:
    inputs = behavior_inputs()
    return EvalBaseline(
        fingerprint=behavior_fingerprint(inputs),
        inputs=inputs,
        measured_with=MeasurementSetup(
            llm_provider=provider,
            llm_model=model,
            judge_model=JUDGE_MODEL,
            repetitions=REPETITIONS,
            measured_at=datetime.now(UTC),
        ),
        metrics=scores,
        accepted_drop=accepted_drop,
    )


def record_unmeasured_fingerprint(path: Path) -> int:
    """Bootstrap only: once a baseline is measured, new inputs need new measurements."""
    if path.exists() and load_baseline(path).measured:
        print("The baseline is measured: run the evals with --write-baseline instead.")
        return EXIT_CANNOT_RUN
    inputs = behavior_inputs()
    save_baseline(EvalBaseline(fingerprint=behavior_fingerprint(inputs), inputs=inputs), path)
    return EXIT_OK


def _differs_from_default(model: LanguageModelSettings) -> bool:
    return model_configuration(model) != model_configuration(default_language_model())


if __name__ == "__main__":
    sys.exit(main())
