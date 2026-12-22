"""Audio format the pipeline runs at, fixed by each transport."""

from pydantic import BaseModel, ConfigDict

END_SILENCE_SECS = 1
"""Silence a transport sends after the last line before it hangs up, so the goodbye's tail is
played out; Pipecat's default of 2 s kept the caller on the line after it."""


class AudioFormat(BaseModel):
    """Sample rates of the pipeline's input and output audio."""

    model_config = ConfigDict(frozen=True)

    input_sample_rate_hz: int
    output_sample_rate_hz: int
