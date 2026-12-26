"""The end of the call: the goodbye the code says, and how long it waits for an answer before
saying it on its own.

The goodbye ends the call only once the caller heard it whole (`watch`): one who speaks over it is
listened to instead. Flows' `end_conversation` action cannot do that, since the `EndFrame` it
queues behind the line survives an interruption.
"""

from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, cast

from loguru import logger
from pipecat.flows import ActionConfig, FlowManager
from pipecat.frames.frames import EndFrame, TTSSpeakFrame, UserIdleTimeoutUpdateFrame

from voice_call_agent.booking_flow.step_outcomes import Step
from voice_call_agent.conversation_content.content_loader import ConversationContent

ANSWER_WAIT_SECS = 3.0
"""The caller's silence after "¿Algo más en lo que pueda ayudar?" before the code says goodbye.
Measured 2026-12-21 on the practice calls' logs: callers answered that question in 0.5 to 1.5 s
(8 calls, a small sample from practice calls only)."""
AFTER_BOOKING = frozenset({Step.BOOKED, Step.END})
"""The steps where a silent caller gets the goodbye; elsewhere only the call's silence limit."""

EndTheCall = Callable[[], Awaitable[None]]
WatchGoodbye = Callable[[EndTheCall], None]
"""Takes what ends the call, to run it once the line queued next was heard whole."""


class Farewell:
    """The goodbyes of one call."""

    def __init__(
        self,
        *,
        content: ConversationContent,
        business_name: str,
        call_id: str,
        watch: WatchGoodbye,
        answer_wait_secs: float,
        voice_unanswered: Callable[[], bool] = lambda: False,
    ) -> None:
        self.content = content  # The graph swaps it once the caller's language is locked.
        self._business_name = business_name
        self._call_id = call_id
        self._watch = watch
        self._answer_wait_secs = answer_wait_secs
        self._voice_unanswered = voice_unanswered
        self._waiting = False
        self._agreed = False
        self._said = False

    @property
    def after_booking(self) -> bool:
        """The call is on a step of `AFTER_BOOKING`: the wait for an answer is the goodbye's."""
        return self._waiting

    def moving(self, current: Step, following: Step) -> list[ActionConfig]:
        """What entering `following` does to the wait for an answer, as the node's first actions."""
        if following is not Step.END:
            self._said = False
        elif current is not Step.END:
            self._agreed = current is Step.BOOKED  # "Perfecto" answers the caller's "no".
        was_waiting, self._waiting = self._waiting, following in AFTER_BOOKING
        if self._waiting:
            return [_wait(self._answer_wait_secs)]
        return [_wait(0)] if was_waiting else []

    def goodbye(self) -> ActionConfig:
        """The goodbye for a caller who ends the call: once one was said and spoken over, only a
        short last line, so thanks said over it do not repeat it."""
        return self._goodbye(short=self._said)

    def unanswered(self) -> ActionConfig:
        """The goodbye for a caller who said nothing: a normal end, told apart in the log."""
        logger.bind(call_id=self._call_id).info("saying goodbye: nobody answered")
        self._agreed = False  # "Perfecto" would answer nothing.
        return self._goodbye(short=False)

    def _goodbye(self, *, short: bool) -> ActionConfig:
        # Short too after a voice that brought no words: a television must not repeat it whole.
        if short or self._voice_unanswered():
            return self._line(self.content.last_goodbye)
        phrase = self.content.goodbye_agreed if self._agreed else self.content.goodbye
        return self._line(phrase.format(business_name=self._business_name))

    def _line(self, text: str) -> ActionConfig:
        action = {"type": "goodbye", "handler": _say_goodbye, "text": text, "farewell": self}
        return cast(ActionConfig, action)

    def watch(self, end_the_call: EndTheCall) -> None:
        """A goodbye is queued."""
        self._said = True
        self._watch(end_the_call)


async def _say_goodbye(action: dict[str, Any], flow_manager: FlowManager) -> None:
    action["farewell"].watch(partial(flow_manager.worker.queue_frame, EndFrame()))
    await flow_manager.worker.queue_frame(TTSSpeakFrame(text=action["text"]))


def _wait(seconds: float) -> ActionConfig:
    """Arms Pipecat's user idle detection with `seconds`; zero disables it."""
    action = {"type": "answer_wait", "handler": _set_wait, "seconds": seconds}
    return cast(ActionConfig, action)


async def _set_wait(action: dict[str, Any], flow_manager: FlowManager) -> None:
    await flow_manager.worker.queue_frame(UserIdleTimeoutUpdateFrame(timeout=action["seconds"]))
