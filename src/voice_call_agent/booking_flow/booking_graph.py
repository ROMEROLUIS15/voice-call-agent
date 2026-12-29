"""The booking conversation as a Pipecat Flows graph (ADR 0019), built per call from its business.

Each node gives the model one task and only its functions. The code says the greeting, which day,
the free times, the name question, the read-back and the booking done, and routes on each
function's outcome (`booking_steps`), as Pipecat's Flows examples route on a result field.
Services and free starts are not enums in the schemas: a provider that validates them ends the
turn on a value outside one, and the agent falls silent (manifest §10). The code checks them.
"""

from collections.abc import Callable
from functools import partial
from typing import Any

from pipecat.flows import FlowManager, FlowsFunctionSchema, NodeConfig

from voice_call_agent.booking_flow.booking_state import renamed
from voice_call_agent.booking_flow.booking_steps import BookingSteps
from voice_call_agent.booking_flow.farewell import AFTER_BOOKING, Farewell
from voice_call_agent.booking_flow.flow_arguments import (
    CheckAvailabilityArguments,
    ProposeBookingArguments,
    SayFreeTimesArguments,
    SelectStartArguments,
)
from voice_call_agent.booking_flow.function_schemas import properties
from voice_call_agent.booking_flow.language_request import resumed_node
from voice_call_agent.booking_flow.node_functions import StepFunction, step_function, task_node
from voice_call_agent.booking_flow.spoken_free_times import (
    free_times_for_model,
    requested_for_model,
)
from voice_call_agent.booking_flow.spoken_lines import say
from voice_call_agent.booking_flow.step_outcomes import Step
from voice_call_agent.booking_flow.times_asked_again import choice_said
from voice_call_agent.booking_flow.way_out import WayOut
from voice_call_agent.conversation_content.content_loader import BookingTasks, ConversationContent
from voice_call_agent.conversation_content.spoken_moments import (
    booking_done,
    proposal_read_back,
    spoken_day,
    spoken_time,
    which_day_question,
    which_of_two_question,
)


class BookingGraph:
    """The nodes of one call's booking conversation."""

    def __init__(
        self,
        *,
        steps: BookingSteps,
        content: ConversationContent,
        role: str,
        greeting: str,
        farewell: Farewell,
        on_read_back: Callable[[], None] = lambda: None,
    ) -> None:
        """`role` is the booking prompt; `on_read_back` runs as each read-back is queued."""
        self._steps = steps
        self._content = content
        self._role = role
        self._greeting = greeting
        self._on_read_back = on_read_back
        self._way_out = WayOut(content)
        self._farewell = farewell
        self._current = Step.REQUEST
        self._given: set[str] = set()

    def use_content(self, content: ConversationContent, role: str) -> None:
        """Every node and line from now on comes from `content`; `role` is its booking prompt."""
        self._content = content
        self._role = role
        self._steps.content = self._way_out.content = self._farewell.content = content
        self._steps.proposal = renamed(self._steps.proposal, self._steps.slot, content.locale)

    @property
    def content(self) -> ConversationContent:
        """What the call speaks now."""
        return self._content

    def resumed(self) -> NodeConfig:
        """The current step's node, saying its line, for a caller who changed the language."""
        return resumed_node(
            self.node,
            self._current,
            booked=self._steps.booked is not None,
            content=self._content,
            before_read_back=self._on_read_back,
        )

    def current_task(self) -> str:
        """The task of the node the call is on, in the graph's current content."""
        [task] = self.node(self._current).get("task_messages", [])
        return str(task["content"])

    def given_tasks(self) -> frozenset[str]:
        """Every task of the nodes built so far: what the model may have been told to do."""
        return frozenset(self._given)

    async def model_replied(self, flow_manager: FlowManager, *, said_something: bool) -> None:
        offer = partial(self.node, Step.OFFER_WAY_OUT)
        await self._way_out.model_replied(flow_manager, offer, said_something=said_something)

    async def unanswered(self, flow_manager: FlowManager) -> None:
        """The caller's silence outlasted the wait: the code says goodbye."""
        if self._current not in AFTER_BOOKING:
            return
        node = self.node(Step.END)
        node["pre_actions"][-1] = self._farewell.unanswered()
        await flow_manager.set_node_from_config(node)

    def initial_node(self) -> NodeConfig:
        """The request, after the business's greeting, waiting for the caller to speak."""
        node = self.node(Step.REQUEST)
        node["role_message"] = self._role
        node["pre_actions"] = [say(self._greeting)]
        node["respond_immediately"] = False
        return node

    def node(self, step: Step) -> NodeConfig:
        """The node of `step`; the call moves to it (each node is built as the call enters it)."""
        waiting = self._farewell.moving(self._current, step)
        self._current = step
        builders: dict[Step, Callable[[], NodeConfig]] = {
            Step.REQUEST: self._request,
            Step.WHICH_DAY: self._which_day,
            Step.CHOOSE_TIME: self._choose_time,
            Step.NAME: self._name,
            Step.CONFIRM: self._confirm,
            Step.BOOKED: self._booked,
            Step.NOT_BOOKED: self._not_booked,
            Step.OFFER_WAY_OUT: self._offer_way_out,
            Step.END: self._end,
        }
        node = builders[step]()
        if waiting:  # The wait for an answer is armed or disarmed first.
            node["pre_actions"] = waiting + node.get("pre_actions", [])
        self._given.update(str(task["content"]) for task in node.get("task_messages", []))
        return node

    def _request(self) -> NodeConfig:
        return task_node(Step.REQUEST, self._tasks.request, [self._check_availability()])

    def _which_day(self) -> NodeConfig:
        """The code asks which of the two days, and the model waits for the answer."""
        question = self._steps.day_question
        if question is None:  # Only reached after check_availability set it.
            return self._request()
        said, other, today = question.said_date, question.weekday_date, self._steps.today()
        task = self._tasks.which_day.format(
            said_day=spoken_day(self._content, said, today),
            said_date=said.isoformat(),
            weekday_day=spoken_day(self._content, other, today),
            weekday_date=other.isoformat(),
        )
        node = task_node(Step.WHICH_DAY, task, [self._check_availability()])
        mismatch = question.reason == "weekday_mismatch"
        ask = which_day_question if mismatch else which_of_two_question
        node["pre_actions"] = [say(ask(self._content, said, other, today))]
        node["respond_immediately"] = False
        return node

    def _check_availability(self) -> FlowsFunctionSchema:
        schema = properties(CheckAvailabilityArguments)
        return self._function("check_availability", schema, self._steps.check_availability)

    def _end_call(self) -> FlowsFunctionSchema:
        return self._function("end_call", {}, self._way_out.end_call)

    def _choose_time(self) -> NodeConfig:
        """The code says the free times, and the model waits for the caller to choose."""
        choice = self._steps.choice
        if choice is None:  # Only reached after check_availability set it.
            return self._request()
        task = self._tasks.choose_time.format(
            service_name=choice.service.name_in(self._content.locale),
            day=spoken_day(self._content, choice.day, self._steps.today()),
            free_times=free_times_for_model(self._content, choice),
            requested=requested_for_model(self._content, choice),
        )
        select = self._function(
            "select_start", properties(SelectStartArguments), self._steps.select_start
        )
        schema = properties(SayFreeTimesArguments)
        again = self._function("say_free_times", schema, self._steps.say_free_times)
        node = task_node(Step.CHOOSE_TIME, task, [select, again, self._check_availability()])
        node["pre_actions"] = [say(choice_said(self._content, choice, self._steps.today()))]
        node["respond_immediately"] = False
        return node

    def _name(self) -> NodeConfig:
        """The code asks for the name, and the model waits for the caller's answer."""
        slot = self._steps.slot
        if slot is None:  # Only reached once a start was chosen.
            return self._request()
        task = self._tasks.name.format(
            service_name=slot.service.name_in(self._content.locale),
            day=spoken_day(self._content, slot.day, self._steps.today()),
            time=spoken_time(self._content, slot.start),
        )
        propose = self._function(
            "propose_booking", properties(ProposeBookingArguments), self._steps.propose_booking
        )
        node = task_node(Step.NAME, task, [propose, self._check_availability()])
        node["pre_actions"] = [say(self._content.name_ask)]
        node["respond_immediately"] = False
        return node

    def _confirm(self) -> NodeConfig:
        """The code reads the proposal back, and the model waits for the caller's answer."""
        proposal = self._steps.proposal
        if proposal is None:  # Only reached once a proposal was validated.
            return self._request()
        read_back = proposal_read_back(
            self._content,
            proposal.service_name,
            proposal.day,
            proposal.start,
            proposal.client_name,
            self._steps.today(),
            [(w.service.name_in(self._content.locale), w.day) for w in self._steps.pending],
        )
        node = task_node(
            Step.CONFIRM,
            self._tasks.confirm,
            [
                self._function("confirm_booking", {}, self._steps.confirm_booking),
                self._function("change_request", {}, self._steps.change_request),
                self._check_availability(),  # Another service besides it: read back with it.
            ],
        )
        question = say(self._content.read_back_question)  # A line of its own, after the facts.
        node["pre_actions"] = [say(read_back, before=self._on_read_back), question]
        node["respond_immediately"] = False
        return node

    def _booked(self) -> NodeConfig:
        """The code says the booking is done; the model waits for the caller."""
        new = self._function("new_request", {}, self._steps.change_request)
        node = task_node(Step.BOOKED, self._tasks.booked, [new, self._end_call()])
        booked = self._steps.booked
        if booked is not None:  # Always set on reaching this node; the guard keeps mypy honest.
            said = booking_done(self._content, booked.day, booked.start, self._steps.today())
            node["pre_actions"] = [say(said)]
            node["respond_immediately"] = False
        return node

    def _not_booked(self) -> NodeConfig:
        return task_node(Step.NOT_BOOKED, self._tasks.not_booked, [])

    def _offer_way_out(self) -> NodeConfig:
        """The code offered to try again or reach the business; the model waits for the answer."""
        keep = self._function("keep_trying", {}, self._way_out.keep_trying)
        node = task_node(Step.OFFER_WAY_OUT, self._tasks.offer_way_out, [keep, self._end_call()])
        node["respond_immediately"] = False
        return node

    def _end(self) -> NodeConfig:
        """Spoken over, the call goes on."""
        new = self._function("new_request", {}, self._steps.change_request)
        node = task_node(Step.END, self._tasks.end, [new, self._end_call()])
        node["pre_actions"], node["respond_immediately"] = [self._farewell.goodbye()], False
        return node

    @property
    def _tasks(self) -> BookingTasks:
        return self._content.booking_flow.tasks

    def _function(
        self, name: str, properties: dict[str, Any], step: StepFunction
    ) -> FlowsFunctionSchema:
        return step_function(name, properties, step, tally=self._way_out.tally, node_of=self.node)
