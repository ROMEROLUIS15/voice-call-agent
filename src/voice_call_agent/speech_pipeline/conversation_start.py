"""How a call's conversation starts, and what can move it to the caller's language: the language
lock, the function the model calls when the caller asks for a language, and either the booking
flow's first node or the greeting of a call that books nothing."""

from collections.abc import Awaitable, Callable, Mapping
from functools import partial

from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.flows import FlowManager
from pipecat.frames.frames import TTSSpeakFrame
from pipecat.pipeline.worker import PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.services.llm_service import LLMService
from pipecat.transports.base_transport import BaseTransport

from voice_call_agent.booking_flow.language_request import (
    language_function,
    spoken_language_function,
)
from voice_call_agent.conversation_content.content_loader import ConversationContent
from voice_call_agent.observability.call_trace_recorder import CallTraceRecorder
from voice_call_agent.speech_pipeline.call_ending import say_goodbye_when_unanswered
from voice_call_agent.speech_pipeline.call_plan import CallPlan
from voice_call_agent.speech_pipeline.language_lock import LanguageLock, language_switch
from voice_call_agent.speech_pipeline.pipeline_assembly import (
    AssembledPipeline,
    SpeechServiceFactories,
)


class FlowNeedsALanguageModelError(TypeError):
    """The language model factory built a service that cannot call functions."""


def lock_for(
    plan: CallPlan,
    factories: SpeechServiceFactories,
    contents: Mapping[str, ConversationContent],
    recorder: CallTraceRecorder,
) -> LanguageLock | None:
    """The lock of a call that can move to the caller's language; `None` for one that cannot
    (one locale loaded, or no voice per locale)."""
    tts_for = factories.tts_settings_for
    if plan.instructions_in is None or tts_for is None:
        return None
    switch = language_switch(
        instructions_in=plan.instructions_in,
        tts_settings_for=tts_for,
        on_locked=recorder.record_locked_locale,
    )
    markers = {locale: content.language_markers for locale, content in contents.items()}
    return LanguageLock(locale=plan.locale, markers=markers, switch=switch)


def conversation_start(
    plan: CallPlan,
    assembled: AssembledPipeline,
    worker: PipelineWorker,
    transport: BaseTransport,
    recorder: CallTraceRecorder,
    conversation: LLMContext,
    lock: LanguageLock | None,
) -> Callable[[], Awaitable[None]]:
    """What happens when the caller connects: the booking flow's first node, which says the
    business's greeting, or the generic greeting of a call that books nothing. A call with a
    `lock` also gets the function that asks it for a language: at every step of a booking flow,
    or as the only tool of a call without one."""
    if plan.booking_flow is None:
        greeting = plan.greeting
        if lock is not None:
            function = spoken_language_function(lock.ask, plan.unsupported_language)
            conversation.set_tools(ToolsSchema(standard_tools=[function]))

        async def greet() -> None:
            await worker.queue_frames([TTSSpeakFrame(greeting)])

        return greet
    if not isinstance(assembled.language_model, LLMService):
        raise FlowNeedsALanguageModelError(type(assembled.language_model).__name__)
    graph = plan.booking_flow
    flows = FlowManager(
        worker=worker,
        llm=assembled.language_model,
        context_aggregator=assembled.context_aggregator,
        transport=transport,
        global_functions=[] if lock is None else [language_function(lock.ask, graph)],
    )
    unanswered = partial(graph.unanswered, flows)
    say_goodbye_when_unanswered(assembled.context_aggregator.user(), unanswered)
    initial_node = graph.initial_node()

    async def model_replied(said_something: bool) -> None:
        await graph.model_replied(flows, said_something=said_something)

    # A response that said nothing is answered by the code, not left as silence.
    recorder.on_model_reply(model_replied)

    async def start_flow() -> None:
        await flows.initialize(initial_node)

    return start_flow
