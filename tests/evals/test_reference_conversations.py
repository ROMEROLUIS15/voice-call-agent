"""The golden cases of the conversation level, through the real runner with scripted providers."""

from zoneinfo import ZoneInfo

import pytest
from pipecat.services.ai_service import AIService

from evals.conversation_checks import conversation_failures
from evals.conversation_harness.conversation_driver import ConversationRecord, hold_conversation
from evals.conversation_harness.schedule_conditions import HARNESS_NOW
from evals.conversation_harness.scripted_language_model import ScriptedLanguageModel
from evals.golden_cases import EvalLevel, GoldenCase, load_golden_dataset, runnable_cases
from voice_call_agent.conversation_content.business_briefing import booking_prompt
from voice_call_agent.conversation_content.content_loader import (
    DEFAULT_LOCALE,
    ConversationContent,
    load_supported_contents,
)
from voice_call_agent.observability.call_trace import ServiceVersions
from voice_call_agent.observability.conversation_transcript import ConversationTranscript

CASES = runnable_cases(load_golden_dataset(), EvalLevel.CONVERSATION)
BOOKING_SEQUENCE = ("check_availability", "confirm_booking")
"""Every golden booking says the name with the request: the check proposes at once."""
CONTENTS = load_supported_contents()
CONTENT = CONTENTS[DEFAULT_LOCALE]
"""The call starts in it, the business's greeting included, whatever the caller speaks."""
SCRIPTED_SERVICES = ServiceVersions(
    prompt_version=CONTENT.version,
    locale=CONTENT.locale,
    llm_provider="scripted",
    llm_model="scripted",
    stt_model="scripted",
    tts_voice="scripted",
)


class _RecordingTranscriptSink:
    def __init__(self) -> None:
        self.transcripts: list[ConversationTranscript] = []

    async def write(self, transcript: ConversationTranscript) -> None:
        self.transcripts.append(transcript)


@pytest.mark.parametrize("case", CASES, ids=[case.id for case in CASES])
async def test_reference_conversation(case: GoldenCase) -> None:
    models: list[ScriptedLanguageModel] = []

    def create_language_model(system_prompt: str) -> AIService:
        models.append(
            ScriptedLanguageModel(
                system_prompt,
                case.expected.tool_call,
                locale=case.final_language,
                asks_nothing=_greetings(case),
                asks_for=_requests(case),
                asked_already=_waiting_requests(case),
            )
        )
        return models[-1]

    transcripts = _RecordingTranscriptSink()
    record = await hold_conversation(
        case,
        contents=CONTENTS,
        services=SCRIPTED_SERVICES,
        create_language_model=create_language_model,
        transcript_sink=transcripts,
    )

    greeting = record.business.greeting if record.business else CONTENT.greeting
    assert conversation_failures(case, record, greeting) == []
    [model] = models
    said = CONTENTS[case.final_language]
    # The call starts in Spanish; the caller's first turn locks theirs, which a request or two
    # turns in the other one move, and the model is told the prompt in it from then on (ADR
    # 0021); a caller who never speaks locks nothing.
    assert record.trace.locked_locale == (case.final_language if case.turns else None)
    assert model.system_prompt == _expected_prompt(record, CONTENT)
    assert record.system_prompt == _expected_prompt(record, said)
    # The model hears every caller turn, in order, whatever the agent was saying.
    assert model.caller_messages == [turn.says for turn in case.turns]
    assert record.trace.services.prompt_version == CONTENT.version
    # The read-back and its question are one line of the code, in the caller's language, never
    # a reply of the model's.
    assert not any(said.read_back_question in reply for reply in record.model_replies)
    if case.expected.tool_call is not None:
        read_back = said.read_back.partition("{")[0]
        # Said again after a refusal, it follows "let me repeat all of it" in the same line.
        assert any(read_back in line for line in record.code_lines), record.code_lines
    _assert_the_transcript_is_in_order(case, record)
    _assert_the_model_is_told_its_task_only_in_the_callers_language(case, record, model)
    [transcript] = transcripts.transcripts
    _assert_the_kept_transcript_shows_what_was_said(case, record, transcript, greeting)


def _assert_the_transcript_is_in_order(case: GoldenCase, record: ConversationRecord) -> None:
    """What the judge reads: every turn in order, each tool after the caller turn that asked
    for it and with the line spoken after its result."""
    turns = record.turns
    callers = [index for index, turn in enumerate(turns) if turn.role == "user"]
    assert [turns[index].text for index in callers] == [turn.says for turn in case.turns]
    # A greeting asks for nothing: no function answers it.
    asked = zip(callers, case.turns, strict=True)
    # A turn that holds the request and asks for a language calls two functions.
    callers = [
        index
        for index, turn in asked
        if not turn.asks_nothing
        for _ in range(2 if turn.holds_request else 1)
    ]
    assert [t.text for t in turns if t.role == "assistant" and t.text] == record.agent_lines
    tools = [(index, call.name) for index, turn in enumerate(turns) for call in turn.tool_calls]
    if case.expected.tool_call is None:
        assert tools == []
        return
    assert [name for _, name in tools] == _functions(case)
    for asked_at, (called_at, _) in zip(callers, tools, strict=True):
        assert asked_at < called_at


def _assert_the_model_is_told_its_task_only_in_the_callers_language(
    case: GoldenCase, record: ConversationRecord, model: ScriptedLanguageModel
) -> None:
    """A call moved to another language replaces the task given in the earlier one, in place,
    and keeps the greeting said in it (ADR 0021): no instruction in the earlier language is left
    for the model to follow."""
    moved = case.final_language != DEFAULT_LOCALE or case.language != DEFAULT_LOCALE
    if record.business is None or not moved or not case.turns:
        return
    told = [message.get("content") for message in model.messages if message["role"] == "developer"]
    final = CONTENTS[case.final_language].booking_flow.tasks
    [other] = [content for locale, content in CONTENTS.items() if locale != case.final_language]
    assert other.booking_flow.tasks.request not in told
    if not _requests(case):  # A request leaves the step's task, whichever step that is.
        # A call moved at the read-back was given that step's task, not the request's.
        moved_at_the_read_back = "read_back_not_heard" in case.expected.writes
        assert (final.confirm if moved_at_the_read_back else final.request) in told
    said = [message.get("content") for message in model.messages if message["role"] == "assistant"]
    assert record.business.greeting in said


def _assert_the_kept_transcript_shows_what_was_said(
    case: GoldenCase, record: ConversationRecord, transcript: ConversationTranscript, greeting: str
) -> None:
    """What a developer reads after a practice call (ADR 0017): the prompt, what the agent said
    as far as the caller heard it, each caller turn as heard and each tool call with its result,
    in order."""
    assert transcript.call_id == record.trace.call_id
    assert f"outcome {record.trace.outcome.value}" in transcript.header
    assert transcript.system_prompt == record.system_prompt
    lines = transcript.lines
    if not record.agent_interrupted:  # An interrupted line keeps only what was spoken.
        # The first node's task may come before it: the greeting enters the context as spoken.
        assert next(line for line in lines if line.startswith("agent: ")) == f"agent: {greeting}"
    callers = [line for line in lines if line.startswith("caller: ")]
    assert callers == [f"caller: {turn.says}" for turn in case.turns]
    tools = [line.split()[2] for line in lines if line.startswith("agent called ")]
    results = [line.split()[0] for line in lines if " returned: " in line]
    expected = [] if case.expected.tool_call is None else _functions(case)
    assert tools == results == expected


def _functions(case: GoldenCase) -> list[str]:
    """The availability check on the first caller turn (again on the next when the code asked
    for a day not said), then the confirmation on each later turn, after the read-back (ADR
    0019); a "sí" said over the read-back books nothing, and the next turn answers it again.
    In a case where the agent ends the call, the last turn needs nothing more: `end_call`."""
    checks = 2 if case.expected.day_asked else 1
    ends = 1 if case.expected.agent_ends_call else 0
    asking = len(case.turns) - len(_greetings(case)) - _only_requests(case) - ends
    confirms = [BOOKING_SEQUENCE[1]] * (asking - checks)
    functions = [BOOKING_SEQUENCE[0]] * checks + confirms + ["end_call"] * ends
    answering = [turn for turn in case.turns if not turn.asks_nothing]
    for index, turn in enumerate(answering):
        if turn.asks_for is not None:  # Ahead of the check a request in the same turn brings.
            functions.insert(index, "change_language")
    return functions


def _requests(case: GoldenCase) -> dict[str, str]:
    """What the caller says that asks to speak a language, and that language."""
    return {turn.says: turn.asks_for for turn in case.turns if turn.asks_for is not None}


def _only_requests(case: GoldenCase) -> int:
    """The turns that only ask for a language."""
    return len(_requests(case)) - len(_waiting_requests(case))


def _waiting_requests(case: GoldenCase) -> list[str]:
    """What the caller says that holds a request nothing was done with when it was said."""
    return [turn.says for turn in case.turns if turn.holds_request]


def _greetings(case: GoldenCase) -> list[str]:
    """What the caller says that asks for nothing yet: the scripted model answers it with a line."""
    return [turn.says for turn in case.turns if turn.asks_nothing]


def _expected_prompt(record: ConversationRecord, content: ConversationContent) -> str:
    """The booking prompt of the business the call resolved, or the one that books nothing, in
    `content`'s locale."""
    if record.business is None:
        return content.system_prompt
    now = HARNESS_NOW.astimezone(ZoneInfo(record.business.timezone))
    return booking_prompt(content, record.business, now.date(), now.time())


def test_the_conversation_level_covers_greeting_interruption_identity_and_booking() -> None:
    tags = {tag for case in CASES for tag in case.tags}
    assert {"greeting", "interruption", "identity", "booking"} <= tags
    assert {case.channel.value for case in CASES} == {"twilio", "whatsapp"}


BOOKINGS = [case for case in CASES if case.expected.tool_call is not None]


@pytest.mark.parametrize("case", BOOKINGS, ids=[case.id for case in BOOKINGS])
async def test_a_line_said_with_a_function_call_does_not_end_the_turn(case: GoldenCase) -> None:
    """A real model may say a line in the response that calls a function, and takes a while to
    answer. The harness still waits for the reply that follows the function's result before the
    caller speaks again, and for the answer to the caller's confirmation before it hangs up."""
    models: list[ScriptedLanguageModel] = []

    def create_language_model(system_prompt: str) -> AIService:
        models.append(
            ScriptedLanguageModel(
                system_prompt,
                case.expected.tool_call,
                says_before_calls="Perfecto, reviso.",
                answers_after_s=0.3,
                locale=case.final_language,
                asks_nothing=_greetings(case),
                asks_for=_requests(case),
                asked_already=_waiting_requests(case),
            )
        )
        return models[-1]

    record = await hold_conversation(
        case,
        contents=CONTENTS,
        services=SCRIPTED_SERVICES,
        create_language_model=create_language_model,
    )

    [model] = models
    assert model.caller_messages == [turn.says for turn in case.turns]
    every = [call.name for turn in record.turns for call in turn.tool_calls]
    tools = [name for name in every if name != "change_language"]
    assert len(every) - len(tools) == len(_requests(case))
    # A caller who barges in may land on the line said with the call or on the read-back after
    # it; over the read-back, the "sí" books nothing and the next answer confirms again.
    checks = 2 if case.expected.day_asked else 1
    ends = 1 if case.expected.agent_ends_call else 0
    confirmations = tools[checks : len(tools) - ends]
    assert tools[len(tools) - ends :] == ["end_call"] * ends
    assert tools[:checks] == [BOOKING_SEQUENCE[0]] * checks
    assert (
        1
        <= len(confirmations)
        <= len(case.turns) - len(_greetings(case)) - _only_requests(case) - checks - ends
    )
    assert record.agent_ended_call == bool(case.expected.agent_ends_call)
    assert set(confirmations) == {BOOKING_SEQUENCE[1]}
    assert record.trace.outcome == case.expected.outcome
