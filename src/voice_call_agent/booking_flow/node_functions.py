"""How a node of the booking graph and its functions are built: one task, and functions that run
a booking step and move the call to the node its outcome names."""

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from pipecat.flows import (
    NO_RESPONSE,
    FlowArgs,
    FlowManager,
    FlowsDirectFunction,
    FlowsFunctionSchema,
    NodeConfig,
)

# Flows does not export `_NoResponse`, the type of its `NO_RESPONSE` sentinel.
from pipecat.flows.types import _NoResponse

from voice_call_agent.booking_flow.function_schemas import FUNCTION_DESCRIPTIONS, required
from voice_call_agent.booking_flow.spoken_lines import joined
from voice_call_agent.booking_flow.step_outcomes import JsonObject, Step, StepOutcome

StepFunction = Callable[[Mapping[str, Any]], Awaitable[StepOutcome]]

NextNode = NodeConfig | _NoResponse | None
"""Where a function sends the call: a node, staying silent on the current one, or staying."""


def task_node(
    step: Step, task: str, functions: list[FlowsFunctionSchema | FlowsDirectFunction]
) -> NodeConfig:
    return NodeConfig(
        name=step.value,
        task_messages=[{"role": "developer", "content": task}],
        functions=functions,
    )


def step_function(
    name: str,
    properties: dict[str, Any],
    step: StepFunction,
    *,
    tally: Callable[[StepOutcome], StepOutcome],
    node_of: Callable[[Step], NodeConfig],
) -> FlowsFunctionSchema:
    """A function of a node: it runs its step and moves to the node its outcome names. `tally`
    counts the outcome towards the way out, which may take its place."""

    async def run(args: FlowArgs, flow_manager: FlowManager) -> tuple[JsonObject, NextNode]:
        outcome = tally(await step(args))
        if outcome.silent:
            return outcome.result, NO_RESPONSE
        if outcome.next_step is None:
            return outcome.result, None
        node = node_of(outcome.next_step)
        if outcome.said is not None:  # The code says the result; the model waits.
            node["pre_actions"] = joined(outcome.said, node.get("pre_actions", []))
            node["respond_immediately"] = False
        return outcome.result, node

    return FlowsFunctionSchema(
        name=name,
        description=FUNCTION_DESCRIPTIONS[name],
        properties=properties,
        required=[key for key in properties if key in required(name)],
        handler=run,
    )
