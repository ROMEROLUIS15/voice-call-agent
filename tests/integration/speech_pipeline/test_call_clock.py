"""The date and time a call works with are the business's, from the runner's clock."""

import asyncio
from datetime import UTC, datetime

from evals.conversation_harness.loopback_transport import LoopbackTransport
from evals.conversation_harness.scripted_language_model import ScriptedLanguageModel
from evals.conversation_harness.scripted_speech import (
    RecordingTextToSpeech,
    ScriptedSpeechToText,
    scripted_factories,
)
from tests.call_trace_factory import SERVICES
from tests.integration.speech_pipeline.booking_call import until
from tests.practice_catalogs import barbershop_phone_call, schedule
from voice_call_agent.call_session.business_resolution import BusinessResolved
from voice_call_agent.conversation_content.content_loader import load_conversation_content
from voice_call_agent.observability.cost_estimation import load_price_table
from voice_call_agent.speech_pipeline.audio_format import AudioFormat
from voice_call_agent.speech_pipeline.conversation_runner import PipecatConversationRunner

_NEW_YEAR_IN_UTC = datetime(2027, 1, 1, 2, 5, tzinfo=UTC)
"""Still Thursday 31 December 2026, 22:05, in Caracas."""


async def test_the_prompt_gives_the_date_and_time_in_the_business_time_zone() -> None:
    prompts: list[str] = []

    def create(prompt: str) -> ScriptedLanguageModel:
        prompts.append(prompt)
        return ScriptedLanguageModel(prompt)

    practice = schedule()
    session = barbershop_phone_call("CA-clock")
    resolution = await practice.resolve_call_business(session)
    assert isinstance(resolution, BusinessResolved)
    transport = LoopbackTransport()
    runner = PipecatConversationRunner(
        factories=scripted_factories(ScriptedSpeechToText(), RecordingTextToSpeech(), create),
        contents={"es": load_conversation_content()},
        services=SERVICES,
        prices=load_price_table(),
        trace_sinks=[],
        scheduling_backend=practice,
        clock=lambda: _NEW_YEAR_IN_UTC,
    )
    resolved = session.resolve_business(resolution.business_id, resolution.context)
    audio = AudioFormat(input_sample_rate_hz=8000, output_sample_rate_hz=8000)
    task = asyncio.create_task(runner.run(transport, resolved, audio))
    await transport.wait_until_ready(timeout_s=10)
    await transport.connect()
    await until(lambda: bool(prompts))
    await transport.hang_up()
    await asyncio.wait_for(task, timeout=10)
    [prompt] = prompts
    assert "Hoy es jueves 31 de diciembre de 2026 (2026-12-31)." in prompt
    assert "La llamada empezó a las diez y cinco de la noche." in prompt
