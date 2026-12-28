# Alerts

Alert rules of the Sentry project `voice-call-agent` (ADR 0009). They are built only on what the service emits: the `voice.call` transaction of each call (status `internal_error` when it had a real failure), the `voice.latency.*` distributions and the `voice.error` counter with its `error_code`, `error_kind` and `security_event` attributes.

| Monitor | Condition (Sentry query) | Window | Why |
|---|---|---|---|
| Real failures | `failure_rate()` of `span.op:voice.call` above 0.05: transactions with status `internal_error` | 15 min | Callers are being failed, whatever the cause |
| Turn latency | `p95(span.duration)` of `span.op:voice.turn` above 1,600 ms: each turn span lasts from end of speech to first audio, the value `voice.latency.total` records | 30 min | Manifest §6 p95 limit for end of speech → first audio |
| Provider errors | `sum(value,voice.error,counter,-)` with `error_code:[STT_EXCEPTION,LLM_EXCEPTION,TTS_EXCEPTION]` above 5 | 10 min | A provider is failing; the fallback (phase 4) or a provider change is needed |
| Security spike | `sum(value,voice.error,counter,-)` with `tags[security_event,boolean]:true` above 50 | 5 min | Invalid signatures, replays, stale events, refused handshakes or rate limits beyond normal noise |

The four monitors watch the `production` environment only: practice calls (`development`) show in Sentry's Explore without paging anyone. They share one alert that emails the maintainer at most every 30 minutes, so one ongoing problem does not page repeatedly; real failures also open issues, which the project's default alert emails for high priority. Thresholds are reviewed with the first real traffic (phase 0 calls).

`CALLER_VOICE_NOT_TRANSCRIBED` (a voice heard, no words: a real failure, so the call's transaction is `internal_error` and counts for **Real failures**) points at the speech-to-text, or at noise the VAD took for a voice; `CALLER_ASKED_AGAIN_AFTER_SILENCE` is an expected outcome. It is not part of the **Provider errors** monitor. The trace's `detected_languages` shows which languages the speech-to-text heard.

`TIME_NOT_SAID` is an expected outcome: the model passed a time the caller's words do not leave (`fields` is `request` or `choice`; never the words), so the free times are offered; at the choice it counts as a stall, as each which-day question does; many of them point at the model inventing times, or at a way of saying a time the locale does not list. `DAY_CORRECTED` is an expected outcome: the model passed a day the caller's later words replaced or ruled out (`fields` says which; never the words); many of them point at the model keeping an earlier day. `WEEK_UNCLEAR` is an expected outcome: the model's `next_week` and the caller's words disagreed, so the code asked which date (`flag_passed` says which side had it; never the words). `CALL_LANGUAGE_CHANGED` is an expected outcome: the call moved to the other language after its lock. Its `from_locale`, `to_locale` and `cause` (`asked`: the caller asked; `two_turns`: a lock corrected) are in the log record and the error event; many `two_turns` point at the speech-to-text detecting the wrong language on first turns. `CALLER_LANGUAGE_TAG_OVERRULED` is an expected outcome too: a turn's words were clearly in another language than its tag (`tagged_locale`, `words_locale`, never the words); many of them mean the speech-to-text tags turns wrongly. `CallTrace.locked_locale` is the language the call ended in.

## From an alert to the cause

1. The alert names the measure; the issue (real failures) or the metric breakdown (by `error_code`, `channel`, `llm_model`, `prompt_version`) narrows it down.
2. Each issue and transaction carries the `call_id`: the same id is in the structured logs and in the JSON line of the call trace (`CALL_TRACE_LOG_PATH`), which has the latency per segment, errors by code, versions and cost of that call.
3. A cause that the traces cannot show is first instrumented (a code, an attribute or a span, with its test), then fixed, and the failure gets its golden case (`docs/evals/golden-dataset.md`).

## Status

**Created on 2026-10-27**, in the same Sentry organization as the scheduling backend's web project, so that once the contract exists (phase 1) a trace can follow a call across both. Each query was checked against real events before its monitor was created: a practice call's `voice.call` transaction and turn spans, the `voice.latency.*` distributions and a test security event counted by `voice.error`. `SENTRY_DSN` lives only in `.env`.
