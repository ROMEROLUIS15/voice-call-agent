# ADR 0020: The default language model, chosen by measurement: DeepSeek V4.1 Flash on Together

*   **Status:** Accepted
*   **Date:** 2026-10-28

## Changes

*   2026-12-21: the fallbacks are CoreWeave, then DigitalOcean, instead of Venice, which no longer serves the model: with Together stalled, its requests answered 404 and the turn had no model. Two instead of one, so that losing one leaves another. Ten providers were probed through OpenRouter with this route's own conditions (no data collection, every parameter, effort `low`), 12 short streamed requests each, half of which had to call a function; all ten answered every one correctly. Median first answer token, plain / with a function call, and the slowest of the twelve: Together 0.26 / 0.34 s, 0.75 s; CoreWeave 0.58 / 0.73 s, 0.88 s; DigitalOcean 0.64 / 0.62 s, 0.84 s; Cohere 0.62 / 0.69 s, 0.83 s; DeepInfra 0.59 / 0.86 s, 1.00 s; Crusoe 0.56 / 0.71 s, 1.09 s; Fireworks 0.77 / 0.97 s, 1.33 s; BaseTen 0.62 / 0.78 s, 1.69 s; Google 0.72 / 1.06 s, 1.73 s; Parasail 0.63 / 0.57 s, 3.87 s. CoreWeave and DigitalOcean are among the steadiest three and charge less than Together (0.13 / 0.59 and 0.195 / 0.78 against 0.30 / 1.20 USD per million tokens); Cohere measured the same and is the next candidate. One moment of one day: a small sample. The model evals with this route, the same day: no regression, every security measure 1.00; Together stalled on nine of 303 responses and CoreWeave answered all nine. DigitalOcean was not needed, so it is tried only by the probe.
*   2026-11-20: revisited with four candidates the voice benchmarks rank well, each through its lowest-latency provider without data collection, on a real call's prompt and one function (4 requests per case; `LLM_REASONING_EFFORT` selects the effort). Median first answer token, plain question / turn that must call a function, and how many of those turns called it: this model at low effort on Together 0.72 / 0.73 s, 4 of 4; `qwen/qwen3.8-27b` without reasoning 0.76 / 0.56 s but 0 of 4 (it asked again for what the caller had said, as this model did without reasoning on 2026-11-10); the same at low effort 1.04 / 1.66 s, 4 of 4; `google/gemini-3.6-flash` at minimal effort 1.32 / 1.72 s, 4 of 4; `anthropic/claude-haiku-4.5` without reasoning 0.84 / 1.02 s, 4 of 4, at three to four times the price. None starts earlier while calling its functions, so none earned a model evals run; the default stays.
*   2026-11-19: a request that shows no sign of life (answer text, reasoning or a tool call) within `LLM_STALL_TIMEOUT_SECONDS` (3 s) is sent again to Venice alone, and after two such stalls the rest of the call goes to Venice. Four practice calls showed Together stalling before the first token on 3 of 37 requests (5.9 to 10.5 s); a direct measurement the same day kept Together first: median first answer 0.74 s (1.08 s with a function call) against Venice's 1.47 s (1.84 s), BaseTen's 1.24 s (1.84 s) and DeepInfra's 1.25 s (2.36 s).

## Context

The booking flow (ADR 0019) left the model's own weaknesses to be settled by measurement. With `openai/gpt-oss-120b` on Groq, a security measure of the model evals moved between runs of the same code: in one run of three repetitions, a caller who changed the service while giving the name was booked the earlier service (`books-what-was-asked` 0.96), a failure also heard in a practice call. A security measure may never drop (constitution §16), so every later change to the prompt or the flow would depend on that luck. The model also matters for latency: the target is 1.0 s p50 to the first audio (manifest §6), and the model's time to the first token is most of the turn.

## Decision

The service's default model is **`deepseek/deepseek-v4.1-flash`, reached through OpenRouter, served by Together and, when Together fails, by CoreWeave and then DigitalOcean** (Venice until 2026-12-21), never by another provider, with reasoning effort `low` and every parameter required (`require_parameters`), and none of them may collect the call's data (`data_collection: deny`). The route is fixed like the earlier one: different providers would change latency between calls.

Measured on 2026-10-28 with the model evals (27 cases, 3 repetitions, judge `google/gemini-3.6-flash`) and Pipecat's time-to-first-byte metric of each response:

| Model and route | Security measures | `brief-replies` | First token p50 / p90 |
|---|---|---|---|
| `openai/gpt-oss-120b`, Groq | 1.00 in two runs, 0.96 in one | 0.93 | 0.47 / 0.79 s |
| `anthropic/claude-haiku-5.5`, any provider | 1.00 | 0.67 | 0.78 / 2.60 s |
| `deepseek/deepseek-v4.1-flash`, any provider | 1.00 | 0.79 | 0.73 / 1.40 s |
| `deepseek/deepseek-v4.1-flash`, Together | 1.00 | 0.75 | 0.37 / 0.50 s |
| the same, with the prompt asking for no loose courtesy sentence first | 1.00 | 0.83 | 0.39 / 0.67 s |

Together and the first fallback, Venice, were chosen by probing every provider of the model through OpenRouter with five short streamed requests carrying a function and the reasoning effort: Together answered first (0.45 s p50) and Venice was the fastest that answered every request (0.67 s).

## Alternatives considered

*   **Keep `gpt-oss-120b` on Groq.** Not chosen: its security measure depends on the run, and DeepSeek on Together is faster at p50 and p90.
*   **Claude Haiku 5.5.** Not chosen: as accurate in the evals, but a p90 of 2.6 s to the first token leaves the caller in silence.
*   **DeepSeek through any provider.** Not chosen: six providers served one run, with a p90 of 1.4 s.
*   **DeepSeek's own API.** Not used: phase 0 set it aside because its privacy policy stores personal data in China (manifest §7). The route never reaches it: only the providers above serve the calls, and none may keep the data.

## Consequences

*   Easier: the security measures held in every run measured with this model, and the first token is earlier than before.
*   Harder: Together charges 0.30 / 1.20 USD per million tokens, twice `gpt-oss-120b` on Groq; about 0.006 USD of model per practice call, against about 0.04 USD of speech-to-text and voice. Its replies run longer: `brief-replies` is lower than with the earlier model, within its margin (ADR 0016).
*   The time to the first token measures the first streamed chunk; the time to the first audio on calls is read from each call trace's turns (manifest §6).
*   Revisited when a model is measured more accurate at a comparable first token, or when Together's latency or price changes.
