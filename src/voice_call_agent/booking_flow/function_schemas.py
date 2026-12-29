"""The booking functions as the model receives them: what each is for and its arguments, the same
in every call; what the behaviour fingerprint and the snapshots follow."""

from typing import Any

from pydantic import BaseModel

from voice_call_agent.booking_flow.flow_arguments import (
    ChangeLanguageArguments,
    CheckAvailabilityArguments,
    ProposeBookingArguments,
    SayFreeTimesArguments,
    SelectStartArguments,
)

FUNCTION_DESCRIPTIONS = {
    "check_availability": (
        "Free start times of one day for one service, and whether the time the caller asked for "
        "is free. Call it as soon as the service and the day are known."
    ),
    "select_start": "Record the start time the caller chose, one of the free times offered.",
    "say_free_times": (
        "The caller asks to hear the free times again, which times or other times there are, or "
        "whether there is anything in a part of the day. The system says them, you never do. For "
        "one specific time use select_start; for another day use check_availability."
    ),
    "propose_booking": (
        "Propose the booking of the chosen service, day and time under the name of the person "
        "it is for. The system then reads it to the caller and asks whether it is right."
    ),
    "confirm_booking": "Book the proposal the caller just heard, only if they accept it unchanged.",
    "change_request": "The caller wants to change something, hesitates or says no.",
    "new_request": "The caller wants another appointment.",
    "keep_trying": "After the way out was offered, the caller wants to try again.",
    "end_call": (
        "End the call: the caller needs nothing more after a booking, or prefers to stop after "
        "the way out was offered. The system says goodbye."
    ),
    "change_language": (
        "The caller asks, in so many words, to speak another language. Call it only for such a "
        "request: never because of a name, a word in another language or mixed speech. The "
        "system then goes on in that language."
    ),
}
"""What each function is for, as the model reads it; the same in every call."""


def properties(arguments: type[BaseModel]) -> dict[str, Any]:
    """The JSON Schema properties of an arguments model."""
    schema = arguments.model_json_schema()
    return {
        field: {key: value for key, value in spec.items() if key != "title"}
        for field, spec in schema["properties"].items()
    }


_ARGUMENTS: dict[str, type[BaseModel]] = {
    "check_availability": CheckAvailabilityArguments,
    "select_start": SelectStartArguments,
    "say_free_times": SayFreeTimesArguments,
    "propose_booking": ProposeBookingArguments,
    "change_language": ChangeLanguageArguments,
}


def required(name: str) -> set[str]:
    model = _ARGUMENTS.get(name)
    return set(model.model_json_schema().get("required", [])) if model else set()


def booking_functions() -> dict[str, dict[str, Any]]:
    """Each booking function as the model receives it, the same in every call: what the
    behaviour fingerprint and the snapshots follow."""
    return {
        name: {
            "description": description,
            "properties": properties(model) if (model := _ARGUMENTS.get(name)) else {},
            "required": sorted(required(name)),
        }
        for name, description in FUNCTION_DESCRIPTIONS.items()
    }
