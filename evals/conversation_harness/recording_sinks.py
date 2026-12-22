"""Keeps what a golden case's conversation leaves behind: its call trace and its transcript."""

from voice_call_agent.observability.call_trace import CallTrace
from voice_call_agent.observability.conversation_transcript import (
    ConversationTranscript,
    ConversationTranscriptSink,
)


class TranscriptKeepingSink:
    """Keeps the call's transcript, which names the prompt the call ended with, and passes it
    on to the case's own sink."""

    def __init__(self, passed_to: ConversationTranscriptSink | None) -> None:
        self._passed_to = passed_to
        self.transcript: ConversationTranscript | None = None

    async def write(self, transcript: ConversationTranscript) -> None:
        self.transcript = transcript
        if self._passed_to is not None:
            await self._passed_to.write(transcript)


class RecordingTraceSink:
    def __init__(self) -> None:
        self.traces: list[CallTrace] = []

    async def write(self, trace: CallTrace) -> None:
        self.traces.append(trace)
