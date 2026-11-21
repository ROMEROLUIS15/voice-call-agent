# ADR 0021: The agent answers in the caller's language, locked on their first turn

*   **Status:** Accepted
*   **Date:** 2026-11-21

## Context

The agent spoke only Spanish: one locale's content loaded per process, one voice, the speech-to-text hinted with Spanish. A business's callers are not all Spanish speakers, and the agent is meant to be bilingual, Spanish and English. A call gives no reliable sign of the caller's language before they speak: the phone line identifies the business, not the caller's language, and WhatsApp's number is shared. Flux's multilingual model (`flux-general-multi`) reports the language it detected on each final transcript (`TranscriptionFrame.language`) and accepts language hints changed mid-stream with `STTUpdateSettingsFrame`, which Pipecat documents for a detect-then-lock flow. Pipecat Flows sends each node's role as the model's system instruction (`LLMUpdateSettingsFrame`), which persists until changed (`pipecat/flows/manager.py`, Pipecat 1.14), so the instruction can move to another language without re-setting the node.

## Decision

*   **The business greets in its own language** (Spanish for every business today), as it does now.
*   **The caller's first final transcript decides the language of the rest of the call**, once. Its detected language is mapped to a supported locale (`SUPPORTED_LOCALES`: `es`, `en`; `en-US` is `en`); an unsupported language keeps the business's locale. The call never switches again.
*   **Mechanism, all with Pipecat's own frames** (`speech_pipeline/language_lock.py`, manifest §4.2 step 2b):
    *   `LanguageLock`, a frame processor between the speech-to-text and the user aggregator, sees the first final transcript before the model does. For another locale it pushes ahead of that transcript the model's role in that locale (`LLMUpdateSettingsFrame`), the current node's task in that locale (`LLMMessagesAppendFrame`, without running the model) and that locale's voice (`TTSUpdateSettingsFrame`), so the reply to the first turn is already in the caller's language.
    *   **Content per locale:** every supported locale's prompt, flow texts and phrases are loaded once at startup (`conversation_content/<locale>/`, `load_supported_contents`); the booking graph, its steps and its way out switch to the caller's content (`BookingGraph.use_content`), so every node and line the code says afterwards is in that language, with the same facts in both.
    *   **Flux hints:** Spanish and English until the lock, then only the caller's language (`STTUpdateSettingsFrame` upstream; Flux applies it with a `Configure` message on the open connection).
    *   **An Aura-2 voice per locale** (`TTS_VOICE`, `TTS_VOICE_EN`), defined in one place (`SpeechSettings.voices`); a supported locale without a voice stops the service at startup, never a call at the switch.
*   The call trace records the locked locale (`CallTrace.locked_locale`, also a Sentry tag and metric attribute); a final transcript without a language is reported (`CALLER_LANGUAGE_NOT_DETECTED`) and the next one locks the call. The development transcript shows the prompt the call ended with.

## Alternatives considered

Decided by the maintainer on 2026-11-21.

*   **A bilingual greeting** ("Hola… / Hello…"). Rejected as not ideal: a longer greeting for every caller, most of them Spanish speakers.
*   **The greeting in the language of the caller's country code.** Left for later: a phone number's country does not say which language its owner speaks, and the phone line's caller ID can be spoofed.
*   **A language per business in Cronix, and each client's language remembered.** For when businesses have English-speaking clientele: it needs the scheduling backend to store both, and the first-turn lock still serves a caller the backend does not know.

## Consequences

*   Easier: an English-speaking caller is answered in English from the first reply, with no question about the language; adding a locale is its content folder, its voice and its entry in `SUPPORTED_LOCALES`, and startup refuses a locale without a voice.
*   Harder: a voice switch makes Pipecat 1.14's Aura-2 service close and reopen its WebSocket once per call (`DeepgramTTSService._update_settings` reconnects on any settings change), in the middle of the first reply's preparation; its added latency is measured with a practice call, not yet. The caller hears the greeting in Spanish before the agent switches.
*   The evals cover both languages: golden cases say the caller's language (`language: es | en`), the harness gives each transcript the case's language so the real lock runs, English cases are judged by `natural-english`, and the behaviour fingerprint digests every supported locale's content and the language lock (`evals/behavior_fingerprint.py`, ADR 0013).

## Changes

None since it was accepted.
