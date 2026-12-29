"""A caller who asks to speak another language gets it in the same call (ADR 0021).

The model only says that the caller asked, and for which language, through `change_language`, a
function every step has (a Flows global function, as in Pipecat's bilingual example). The code
decides: a language the agent speaks moves the call to it, and the call goes on from the step it
is on, with everything chosen kept: at the request step the model answers at once from the
conversation, so what the caller already said is not asked again; at every other step the code
says that step's line in the new language. Any other language is answered with a fixed line and
the call stays where it is. Nothing is written by the change: a proposal is
read back again and waits for a new yes, and a booking already made is not said again.
"""

from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Protocol

from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.flows import NO_RESPONSE, FlowArgs, FlowManager, FlowsFunctionSchema, NodeConfig
from pipecat.frames.frames import FunctionCallResultProperties, TTSSpeakFrame
from pipecat.services.llm_service import FunctionCallParams

from voice_call_agent.booking_flow.flow_arguments import ChangeLanguageArguments
from voice_call_agent.booking_flow.function_schemas import (
    FUNCTION_DESCRIPTIONS,
    properties,
    required,
)
from voice_call_agent.booking_flow.node_functions import NextNode
from voice_call_agent.booking_flow.spoken_lines import say
from voice_call_agent.booking_flow.step_outcomes import (
    JsonObject,
    Step,
    StepOutcome,
    validated_arguments,
)
from voice_call_agent.conversation_content.content_loader import ConversationContent

CHANGE_LANGUAGE = "change_language"


class LanguageAnswer(StrEnum):
    """What the call did with the language asked for."""

    MOVED = "language_changed"
    SAME = "already_in_that_language"
    UNSUPPORTED = "unsupported_language"


ChangeLanguage = Callable[[str], Awaitable[LanguageAnswer]]
"""Moves the call to the language asked for, if the agent speaks it."""


class ResumableFlow(Protocol):
    """A booking conversation that can go on from its step in another language."""

    @property
    def content(self) -> ConversationContent: ...

    def resumed(self) -> NodeConfig: ...


def language_function(change: ChangeLanguage, flow: ResumableFlow) -> FlowsFunctionSchema:
    """The function of every step of a booking call. Its outcome is not counted by the way out:
    asking for a language is neither a stall nor progress."""

    async def run(args: FlowArgs, flow_manager: FlowManager) -> tuple[JsonObject, NextNode]:
        call = validated_arguments(ChangeLanguageArguments, args)
        if isinstance(call, StepOutcome):
            return call.result, None
        answer = await change(call.language)
        result = {"status": answer.value}
        if answer is LanguageAnswer.SAME:
            return result, None
        if answer is LanguageAnswer.UNSUPPORTED:
            unsupported = TTSSpeakFrame(text=flow.content.language_unsupported)
            await flow_manager.worker.queue_frame(unsupported)
            return result, NO_RESPONSE
        return result, flow.resumed()

    return FlowsFunctionSchema(
        name=CHANGE_LANGUAGE,
        description=FUNCTION_DESCRIPTIONS[CHANGE_LANGUAGE],
        properties=properties(ChangeLanguageArguments),
        required=sorted(required(CHANGE_LANGUAGE)),
        handler=run,
    )


def spoken_language_function(
    change: ChangeLanguage, unsupported: Callable[[], str]
) -> FunctionSchema:
    """The same function for a call without a booking flow: there is no step to go on from, so
    the model answers in the new language. It keeps Pipecat's default, cancelled by an
    interruption: an asynchronous tool adds its own instructions to the system prompt."""

    async def run(params: FunctionCallParams) -> None:
        call = validated_arguments(ChangeLanguageArguments, params.arguments)
        if isinstance(call, StepOutcome):
            await params.result_callback(call.result)
            return
        answer = await change(call.language)
        properties_of_result = None
        if answer is LanguageAnswer.UNSUPPORTED:
            await params.pipeline_worker.queue_frames([TTSSpeakFrame(text=unsupported())])
            properties_of_result = FunctionCallResultProperties(run_llm=False)
        await params.result_callback({"status": answer.value}, properties=properties_of_result)

    return FunctionSchema(
        name=CHANGE_LANGUAGE,
        description=FUNCTION_DESCRIPTIONS[CHANGE_LANGUAGE],
        properties=properties(ChangeLanguageArguments),
        required=sorted(required(CHANGE_LANGUAGE)),
        handler=run,
    )


def resumed_node(
    node_of: Callable[[Step], NodeConfig],
    current: Step,
    *,
    booked: bool,
    content: ConversationContent,
    before_read_back: Callable[[], None],
) -> NodeConfig:
    """The node of the step the call is on, in `content`'s language: at the request step the model
    answers at once; at every other one the code says the step's line and waits.

    A goodbye spoken over is not said again: the call goes back to what else is needed. After a
    booking the line only asks that, so the booking is never said or made twice. At the
    read-back, `before_read_back` runs at once, so a yes in the same response books nothing: the
    caller has not heard the new read-back.
    """
    step = current
    if step is Step.END:
        step = Step.BOOKED if booked else Step.REQUEST
    node = node_of(step)
    line = {
        Step.NOT_BOOKED: content.language_changed,
        Step.OFFER_WAY_OUT: content.offer_way_out,
        Step.BOOKED: content.anything_else,
    }.get(step)
    if line is not None:  # Every other step's node says its own line.
        others = [action for action in node.get("pre_actions", []) if action["type"] != "say"]
        node["pre_actions"] = [*others, say(line)]
        node["respond_immediately"] = False
    elif step is Step.REQUEST:  # What was asked is in the conversation: the model takes it up.
        node["respond_immediately"] = True
    if step is Step.CONFIRM:
        before_read_back()
    return node
