"""A call with a longest duration is ended by the agent's side when it reaches it."""

import asyncio

from evals.conversation_harness.loopback_transport import LoopbackTransport
from tests.browser_peer import reported_error_codes
from tests.call_trace_factory import SERVICES
from tests.integration.speech_pipeline.test_conversation_runner import (
    RecordingTraceSink,
    _pass_through_factories,
)
from voice_call_agent.call_session.session_builders import build_client_link_session
from voice_call_agent.conversation_content.content_loader import load_conversation_content
from voice_call_agent.observability.cost_estimation import load_price_table
from voice_call_agent.speech_pipeline.audio_format import AudioFormat
from voice_call_agent.speech_pipeline.conversation_runner import PipecatConversationRunner


async def test_a_call_ends_at_its_longest_duration_and_its_trace_says_so() -> None:
    sink = RecordingTraceSink()
    runner = PipecatConversationRunner(
        factories=_pass_through_factories(),
        contents={"es": load_conversation_content()},
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[sink],
        silence_limit_secs=5,  # Without the cap the call ends so, and the test fails.
    )
    transport = LoopbackTransport()
    session = build_client_link_session("link-1", "+13055550177", "+13055550101", 0.5)
    audio = AudioFormat(input_sample_rate_hz=16000, output_sample_rate_hz=24000)

    with reported_error_codes() as codes:
        conversation = asyncio.create_task(runner.run(transport, session, audio))
        await transport.wait_until_ready(timeout_s=10)
        await transport.connect()
        await asyncio.wait_for(conversation, timeout=10)  # Nobody hangs up.

    [trace] = sink.records
    assert [error.code for error in trace.errors] == ["CALL_ENDED_BY_MAX_DURATION"]
    assert codes == ["CALL_ENDED_BY_MAX_DURATION"]
    assert trace.cost.complete  # The entry's telephony price is known: nothing.
