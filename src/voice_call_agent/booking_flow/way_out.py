"""The way out of a call that does not move forward: after three stalls in a row the code offers
to try again or to reach the business directly, and the call ends only after a goodbye; nothing
is booked on the way out."""

from collections.abc import Callable, Mapping
from typing import Any

from pipecat.flows import FlowManager, NodeConfig
from pipecat.frames.frames import TTSSpeakFrame

from voice_call_agent.booking_flow.spoken_lines import joined
from voice_call_agent.booking_flow.stall_count import StallCount
from voice_call_agent.booking_flow.step_outcomes import Step, StepOutcome
from voice_call_agent.conversation_content.content_loader import ConversationContent


class WayOut:
    """The stalls of one call and the functions of its way out."""

    def __init__(self, content: ConversationContent) -> None:
        self.content = content  # The graph swaps it once the caller's language is locked.
        self.stalls = StallCount()

    def tally(self, outcome: StepOutcome) -> StepOutcome:
        """The outcome, or the way out when it is the third stall in a row."""
        if not self.stalls.tally(outcome.result):
            return outcome
        return StepOutcome(outcome.result, Step.OFFER_WAY_OUT, self.content.offer_way_out)

    async def model_replied(
        self,
        flow_manager: FlowManager,
        offer_node: Callable[[], NodeConfig],
        *,
        said_something: bool,
    ) -> None:
        """A response of the model ended: one that said nothing is a stall, which the code
        answers instead of leaving the caller in silence; the third in a row offers the way out."""
        if said_something:
            self.stalls.moved_on()
        elif self.stalls.stalled():
            node = offer_node()
            node["pre_actions"] = joined(self.content.offer_way_out, node.get("pre_actions", []))
            await flow_manager.set_node_from_config(node)
        else:
            await flow_manager.worker.queue_frame(TTSSpeakFrame(text=self.content.model_silent))

    async def keep_trying(self, _arguments: Mapping[str, Any]) -> StepOutcome:
        """The caller wants to try again: back to the request, counting from zero."""
        self.stalls.moved_on()
        return StepOutcome({"status": "trying_again"}, Step.REQUEST)

    async def end_call(self, _arguments: Mapping[str, Any]) -> StepOutcome:
        """The caller prefers to stop, or needs nothing more after a booking: the code says
        goodbye and the call ends."""
        return StepOutcome({"status": "ending"}, Step.END)
