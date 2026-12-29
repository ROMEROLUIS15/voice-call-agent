"""Typed error taxonomy: every failure has a code, a severity and a kind.

A *real failure* means this service or a provider failed and someone may need to act. An
*expected outcome* is a normal result of the domain or of a protection doing its job
(a slot already taken, a forged webhook refused); it is counted, not alerted on as a failure.
"""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class ErrorKind(StrEnum):
    REAL_FAILURE = "real_failure"
    EXPECTED_OUTCOME = "expected_outcome"


class ErrorSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class ErrorCode(StrEnum):
    # Providers and the pipeline.
    STT_EXCEPTION = "STT_EXCEPTION"
    LLM_EXCEPTION = "LLM_EXCEPTION"
    LLM_EMPTY_RESPONSE = "LLM_EMPTY_RESPONSE"
    LLM_STALLED = "LLM_STALLED"
    MODEL_LEAKED_TURN = "MODEL_LEAKED_TURN"
    TTS_EXCEPTION = "TTS_EXCEPTION"
    CALLER_LANGUAGE_NOT_DETECTED = "CALLER_LANGUAGE_NOT_DETECTED"
    CALL_LANGUAGE_CHANGED = "CALL_LANGUAGE_CHANGED"
    CALLER_LANGUAGE_TAG_OVERRULED = "CALLER_LANGUAGE_TAG_OVERRULED"
    PIPELINE_EXCEPTION = "PIPELINE_EXCEPTION"
    CALL_TASK_FAILED = "CALL_TASK_FAILED"
    CALLS_CUT_AT_SHUTDOWN = "CALLS_CUT_AT_SHUTDOWN"
    # Call entries and their external APIs.
    CALL_ADMISSION_FAILED = "CALL_ADMISSION_FAILED"
    GRAPH_API_REJECT_FAILED = "GRAPH_API_REJECT_FAILED"
    GRAPH_API_TERMINATE_FAILED = "GRAPH_API_TERMINATE_FAILED"
    TWILIO_HANGUP_FAILED = "TWILIO_HANGUP_FAILED"
    UNHANDLED_REQUEST_ERROR = "UNHANDLED_REQUEST_ERROR"
    TRACE_EXPORT_FAILED = "TRACE_EXPORT_FAILED"
    TRANSCRIPT_WRITE_FAILED = "TRANSCRIPT_WRITE_FAILED"
    EVENT_LOOP_STALLED = "EVENT_LOOP_STALLED"
    # Scheduling backend (phase 1 on).
    SCHEDULING_BACKEND_UNAVAILABLE = "SCHEDULING_BACKEND_UNAVAILABLE"
    SCHEDULING_BACKEND_REJECTED = "SCHEDULING_BACKEND_REJECTED"
    IDEMPOTENCY_KEY_REUSED = "IDEMPOTENCY_KEY_REUSED"
    # Domain outcomes, mirrored from `WriteRejectionReason`.
    SLOT_CONFLICT = "SLOT_CONFLICT"
    OUTSIDE_HOURS = "OUTSIDE_HOURS"
    INVALID_ARGS = "INVALID_ARGS"
    NOT_FOUND = "NOT_FOUND"
    IDENTITY_REQUIRED = "IDENTITY_REQUIRED"
    IDENTITY_MISMATCH = "IDENTITY_MISMATCH"
    # The agent's tools and the write guards.
    TOOL_ARGUMENTS_INVALID = "TOOL_ARGUMENTS_INVALID"
    DAY_NOT_SAID = "DAY_NOT_SAID"
    WEEK_UNCLEAR = "WEEK_UNCLEAR"
    DAY_CORRECTED = "DAY_CORRECTED"
    TIME_NOT_SAID = "TIME_NOT_SAID"
    WRITE_PROPOSAL_REFUSED = "WRITE_PROPOSAL_REFUSED"
    WRITE_CONFIRMATION_REFUSED = "WRITE_CONFIRMATION_REFUSED"
    # A caller asked again (`speech_pipeline/unheard_caller.py`).
    CALLER_VOICE_NOT_TRANSCRIBED = "CALLER_VOICE_NOT_TRANSCRIBED"
    CALLER_ASKED_AGAIN_AFTER_SILENCE = "CALLER_ASKED_AGAIN_AFTER_SILENCE"
    # The end of a call.
    CALL_ENDED_BY_SILENCE = "CALL_ENDED_BY_SILENCE"
    CALL_ENDED_BY_MAX_DURATION = "CALL_ENDED_BY_MAX_DURATION"
    # Capacity.
    CALL_REJECTED_NO_SLOT = "CALL_REJECTED_NO_SLOT"
    # Browser practice entry (development only).
    PRACTICE_CALL_NOT_CONNECTED = "PRACTICE_CALL_NOT_CONNECTED"
    PRACTICE_CLIENT_NOT_LOCAL = "PRACTICE_CLIENT_NOT_LOCAL"
    WEBRTC_CLOSE_TIMED_OUT = "WEBRTC_CLOSE_TIMED_OUT"
    # Client call page.
    CLIENT_CALL_LINK_REFUSED = "CLIENT_CALL_LINK_REFUSED"
    CLIENT_CALL_LIMIT_REACHED = "CLIENT_CALL_LIMIT_REACHED"
    CLIENT_CALL_NOT_CONNECTED = "CLIENT_CALL_NOT_CONNECTED"
    # Protections doing their job.
    WEBHOOK_SIGNATURE_INVALID = "WEBHOOK_SIGNATURE_INVALID"
    WEBHOOK_REPLAY_REJECTED = "WEBHOOK_REPLAY_REJECTED"
    WEBHOOK_EVENT_STALE = "WEBHOOK_EVENT_STALE"
    WEBHOOK_PAYLOAD_IGNORED = "WEBHOOK_PAYLOAD_IGNORED"
    STREAM_HANDSHAKE_REJECTED = "STREAM_HANDSHAKE_REJECTED"
    # An error code, not a secret (ruff S105 and bandit B105 match the word TOKEN).
    STREAM_TOKEN_INVALID = "STREAM_TOKEN_INVALID"  # noqa: S105  # nosec B105
    STREAM_REPLAY_REJECTED = "STREAM_REPLAY_REJECTED"
    RATE_LIMITED = "RATE_LIMITED"
    REQUEST_INVALID = "REQUEST_INVALID"


class ErrorSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: ErrorCode
    kind: ErrorKind
    severity: ErrorSeverity
    security_event: bool = False
    """Counted for the security-rejection alert (a spike may be an attack or a misconfiguration)."""
    description: str


def _failure(code: ErrorCode, severity: ErrorSeverity, description: str) -> ErrorSpec:
    return ErrorSpec(
        code=code, kind=ErrorKind.REAL_FAILURE, severity=severity, description=description
    )


def _outcome(
    code: ErrorCode, description: str, *, security_event: bool = False, warning: bool = False
) -> ErrorSpec:
    return ErrorSpec(
        code=code,
        kind=ErrorKind.EXPECTED_OUTCOME,
        severity=ErrorSeverity.WARNING if warning else ErrorSeverity.INFO,
        security_event=security_event,
        description=description,
    )


_E, _W, _C = ErrorSeverity.ERROR, ErrorSeverity.WARNING, ErrorSeverity.CRITICAL

ERROR_CATALOG: dict[ErrorCode, ErrorSpec] = {
    spec.code: spec
    for spec in (
        _failure(ErrorCode.STT_EXCEPTION, _E, "speech-to-text service failed"),
        _failure(ErrorCode.LLM_EXCEPTION, _E, "language model service failed"),
        _failure(ErrorCode.LLM_EMPTY_RESPONSE, _E, "the language model answered nothing"),
        _failure(ErrorCode.LLM_STALLED, _W, "the model sent nothing in time; sent to the fallback"),
        _failure(ErrorCode.MODEL_LEAKED_TURN, _E, "the model wrote a turn into its reply; dropped"),
        _failure(ErrorCode.TTS_EXCEPTION, _E, "text-to-speech service failed"),
        _failure(
            ErrorCode.CALLER_VOICE_NOT_TRANSCRIBED,
            _W,
            "a voice was heard and no words came; the caller was asked again",
        ),
        _failure(ErrorCode.PIPELINE_EXCEPTION, _E, "pipeline processor failed"),
        _failure(ErrorCode.CALL_TASK_FAILED, _E, "call ended with an unhandled error"),
        _failure(ErrorCode.CALLS_CUT_AT_SHUTDOWN, _W, "shutdown grace exceeded; calls cut"),
        _failure(ErrorCode.CALL_ADMISSION_FAILED, _E, "could not admit the WhatsApp call"),
        _failure(ErrorCode.GRAPH_API_REJECT_FAILED, _W, "rejecting the WhatsApp call failed"),
        _failure(ErrorCode.GRAPH_API_TERMINATE_FAILED, _W, "ending the WhatsApp call failed"),
        _failure(ErrorCode.TWILIO_HANGUP_FAILED, _W, "ending the call through Twilio failed"),
        _failure(ErrorCode.UNHANDLED_REQUEST_ERROR, _E, "unhandled error serving a request"),
        _failure(ErrorCode.TRACE_EXPORT_FAILED, _W, "a call trace could not be exported"),
        _failure(ErrorCode.TRANSCRIPT_WRITE_FAILED, _W, "a call transcript could not be written"),
        _failure(ErrorCode.EVENT_LOOP_STALLED, _E, "the event loop was blocked; every call paused"),
        _failure(ErrorCode.WEBRTC_CLOSE_TIMED_OUT, _W, "closing a WebRTC peer did not finish"),
        _failure(ErrorCode.SCHEDULING_BACKEND_UNAVAILABLE, _E, "scheduling backend unavailable"),
        _failure(ErrorCode.SCHEDULING_BACKEND_REJECTED, _C, "scheduling backend refused a request"),
        _failure(ErrorCode.IDEMPOTENCY_KEY_REUSED, _C, "idempotency key reused with another body"),
        _outcome(ErrorCode.SLOT_CONFLICT, "slot no longer available"),
        _outcome(ErrorCode.OUTSIDE_HOURS, "requested time outside opening hours"),
        _outcome(ErrorCode.INVALID_ARGS, "backend rejected the arguments"),
        _outcome(ErrorCode.NOT_FOUND, "appointment not found for this caller"),
        _outcome(ErrorCode.IDENTITY_REQUIRED, "second factor required on the phone line"),
        _outcome(ErrorCode.IDENTITY_MISMATCH, "second factor did not match"),
        _outcome(
            ErrorCode.TOOL_ARGUMENTS_INVALID, "the model called a tool with invalid arguments"
        ),
        _outcome(
            ErrorCode.CALLER_LANGUAGE_NOT_DETECTED,
            "a final transcript came without a language; its words decided it, or nothing did",
        ),
        _outcome(
            ErrorCode.CALLER_LANGUAGE_TAG_OVERRULED,
            "a transcript's words were clearly in another language than its tag; they counted",
        ),
        _outcome(
            ErrorCode.CALL_LANGUAGE_CHANGED,
            "the call moved to the other language: the caller asked, or spoke it in two turns",
        ),
        _outcome(ErrorCode.DAY_NOT_SAID, "the model asked for a day the caller never said"),
        _outcome(
            ErrorCode.TIME_NOT_SAID,
            "the model passed a time the caller's words do not leave; the free times are offered",
        ),
        _outcome(
            ErrorCode.DAY_CORRECTED,
            "the model passed a day the caller's later words replaced or ruled out",
        ),
        _outcome(
            ErrorCode.WEEK_UNCLEAR,
            "the model and the caller's words disagreed on next week; the caller was asked",
        ),
        _outcome(ErrorCode.WRITE_PROPOSAL_REFUSED, "a write proposal did not pass validation"),
        _outcome(
            ErrorCode.WRITE_CONFIRMATION_REFUSED,
            "a confirmation was refused by the write guards",
            security_event=True,
            warning=True,
        ),
        _outcome(
            ErrorCode.CALLER_ASKED_AGAIN_AFTER_SILENCE,
            "nobody answered; the caller was asked again",
        ),
        _outcome(ErrorCode.CALL_ENDED_BY_SILENCE, "nobody spoke; the agent ended the call"),
        _outcome(
            ErrorCode.CALL_ENDED_BY_MAX_DURATION,
            "the call reached its longest duration; the agent ended it",
            warning=True,
        ),
        _outcome(
            ErrorCode.CLIENT_CALL_LINK_REFUSED,
            "a call link that is not valid or has expired was refused",
            security_event=True,
            warning=True,
        ),
        _outcome(
            ErrorCode.CLIENT_CALL_LIMIT_REACHED,
            "too many calls from one link or one client; call refused",
            security_event=True,
            warning=True,
        ),
        _outcome(
            ErrorCode.CLIENT_CALL_NOT_CONNECTED,
            "a client's page never connected; call ended",
            warning=True,
        ),
        _outcome(ErrorCode.CALL_REJECTED_NO_SLOT, "no call slot free; call rejected", warning=True),
        _outcome(
            ErrorCode.PRACTICE_CALL_NOT_CONNECTED,
            "practice browser never connected; call ended",
            warning=True,
        ),
        _outcome(
            ErrorCode.PRACTICE_CLIENT_NOT_LOCAL,
            "practice call from another machine refused",
            security_event=True,
            warning=True,
        ),
        _outcome(
            ErrorCode.WEBHOOK_SIGNATURE_INVALID,
            "webhook with a missing or invalid signature",
            security_event=True,
            warning=True,
        ),
        _outcome(
            ErrorCode.WEBHOOK_REPLAY_REJECTED, "repeated webhook delivery", security_event=True
        ),
        _outcome(ErrorCode.WEBHOOK_EVENT_STALE, "stale webhook event", security_event=True),
        _outcome(ErrorCode.WEBHOOK_PAYLOAD_IGNORED, "webhook without call events; ignored"),
        _outcome(
            ErrorCode.STREAM_HANDSHAKE_REJECTED,
            "media stream handshake failed",
            security_event=True,
        ),
        _outcome(
            ErrorCode.STREAM_TOKEN_INVALID,
            "media stream with an invalid admission token",
            security_event=True,
            warning=True,
        ),
        _outcome(
            ErrorCode.STREAM_REPLAY_REJECTED,
            "second media stream for the same call",
            security_event=True,
            warning=True,
        ),
        _outcome(ErrorCode.RATE_LIMITED, "rate limit exceeded", security_event=True),
        _outcome(ErrorCode.REQUEST_INVALID, "malformed request"),
    )
}
