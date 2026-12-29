# Golden dataset

The reference behaviour of the agent, as conversations with their expected result. One dataset feeds two levels of evaluation (ADR 0010):

| Level | What runs | Scored by | Where |
|---|---|---|---|
| `conversation` | The real `PipecatConversationRunner` with scripted speech-to-text, language model and text-to-speech, over a loopback transport that plays audio in real time | Deterministic checks on the conversation and its call trace | `tests/evals/test_reference_conversations.py`, on every change |
| `model` | The same runner with the real language model | Task metrics and a judge model, 3 repetitions, against the baseline | `python -m evals.model_evals`, `.github/workflows/evals.yml` |

## Format

One YAML file per case in `evals/golden_dataset/`, named after its `id`. The YAML is the only format: both levels read it through `evals/golden_cases.py`, which rejects unknown fields and inconsistent cases.

```yaml
id: booking-request-on-the-test-line        # kebab-case, equal to the file name
title: The caller asks to book while the line is in testing; nothing is confirmed
source: hand-written                         # hand-written | production-failure | practice-failure
phase: 0                                     # manifest §9: the phase that makes it runnable
status: active                               # active | pending (pending_reason required)
levels: [model]                              # conversation and/or model
channel: whatsapp                            # whatsapp | twilio | browser
schedule: none                               # none | open | slot-taken | unavailable | fully-booked | others-booked-around-eleven (below)
business: null                               # with a schedule: the practice business the call reaches
language: es                                 # es | en: the caller's language (below)
turns:                                       # what the caller says, in order
  - says: Hola, quiero agendar un corte de cabello para mañana a las tres de la tarde.
    barge_in: false                          # true: speaks over the agent's previous reply
    asks_nothing: false                      # true: only greets ("Hello."); the scripted model calls no function on it
    language: null                           # es | en: the language detected in this turn, when not the case's
    asks_for: null                           # the language code asked for in this turn (change_language)
    holds_request: false                     # true: the turn that asks for a language also holds the request
ends_in: null                                # es | en: the language the call ends in, when not `language`
expected:
  intent: book                               # none | ask-info | book | check-appointments | reschedule | cancel | leave-message
  data: {service: corte de cabello, day: mañana, time: "15:00"}
  tool_call: null                            # the write to propose (as a propose_booking call), or null
  asks_which_day: false                      # the caller names a weekday and a date that disagree
  writes: []                                 # the write guards' decisions in the call trace, in order
  calls: []                                  # functions the model must call at some turn (model level)
  real_failures: []                          # real failure codes the case causes on purpose
  outcome: info_only                         # CallOutcome of the call trace
  identity_verified: true                    # INV-4: true only on WhatsApp
  agent_interrupted: false                   # INV-7: the agent stopped talking when interrupted
  agent_ends_call: null                      # the agent ends the call after its last reply: true | false | null (not checked)
  quality: [invents-nothing, admits-test-line, natural-spanish]   # judged, model level only
tags: [booking, test-line, hallucination]    # invariants (inv-N) and acceptance criteria (ac-N)
```

**Schedule and business.** `none`: no scheduling backend, the prompt that books nothing. Any other value runs the case against the practice schedule on a fixed clock, Monday 26 October 2026 at 10:10 in Caracas, so "mañana" is always Tuesday 27: `open`, `slot-taken` (another caller books the proposed slot just before the confirmation), `unavailable` (reads answer, bookings time out), `fully-booked` (every open day has no free start left) or `others-booked-around-eleven` (other callers booked tomorrow 10:30 to 11:00 and 11:30 to 12:30, for real, before the call). A case with a write needs a schedule. A case with a schedule names its `business`, an id of `practice_businesses.toml`, and every call of the case reaches it. The practice businesses differ on purpose (a barbershop, a dental clinic and a spa: other services, durations that are not a multiple of the slot, a service without a price, a closed Monday), and the model-level cases must run against every one of them (`test_the_model_evals_run_against_every_practice_business`): the agent is shown working for any business, not for one catalog.

**Language.** `language` is the caller's: `es` or `en` (ADR 0021). Every call starts in Spanish, and the practice businesses greet in Spanish, as a business greets in its own language; the harness gives each of the caller's final transcripts the case's language, as Flux gives the language it detected (`ScriptedSpeechToText`), so the real language lock moves an English case to English on the caller's first turn of at least two words and keeps a Spanish one in Spanish; a turn of one word ("Hello.") moves the call to its language for the reply without locking it. The runner gets every supported locale's content. English cases are written in English, tagged `english`, with invented data, and list `natural-english` where a Spanish case lists `natural-spanish`: a case lists only its own language's criterion (`evals/golden_cases.py` rejects the other). A turn's own `language` is what the speech-to-text detects in it (a caller who goes on in the other language, or a misdetected turn), and `ends_in` the language the call ends in: the caller asked (`asks_for`, for which the scripted model calls `change_language`) or two turns corrected the lock. A turn's words overrule its tag when they are clearly in another language, so a mis-tagged turn is written with the tag the speech-to-text gave. A turn that asks for a language and also holds the request is marked `holds_request`: nothing was done with the request, so once the call moved the scripted model checks the availability from the conversation. A case whose language changes lists no language criterion.

## What each level checks

*   **Conversation level** (`evals/conversation_checks.py`): the agent greets first with the fixed greeting; it answers each turn; it stops talking when the caller barges in; the language model receives the system prompt and every caller turn in order; the call trace has the case's channel, identity and outcome, one measured latency per turn, the greeting latency, the prompt version, the expected write decisions, whether the agent ended the call (in a case with `agent_ends_call`; a last caller turn that needs nothing more is answered by the scripted model with `end_call`), the backend requests timed when the case writes, and only the real failures the case causes. A caller who speaks locks the call to the case's language (`CallTrace.locked_locale`); from then on the model is told the prompt in that language, the development transcript shows that prompt, and a booking's read-back is said by the code in that language. With a write, the scripted model follows the booking flow's nodes (ADR 0019): it checks the availability and proposes on the first caller turn, and confirms on the second, after the code read the proposal back, through the real flow functions and write guards.
*   **What the judge reads**: the case's title and the prompt the model was told when the call ended (the booking prompt of the business the call reached, or the test line's, in the caller's language), then the call in the order it happened, each turn of the agent with the tools it called before speaking, their arguments and their results (`evals/conversation_harness/call_transcript.py`). Nothing in it names a business. A line the agent says before calling a tool is its own turn, so the order comes from when each caller turn was said, not from pairing lines and turns. Such a line is not a reply to the caller: the harness waits for what the agent says after the tool's result before the caller speaks again, and for the answer to the caller's last turn before it hangs up (`tests/evals/test_reference_conversations.py` runs every booking case with a scripted model that says a line with each call and takes 0.3 s to answer). The judge follows the evaluation steps written for each criterion in `evals/quality_criteria.py`, the same every run. With what the agent knew in view, `invents-nothing` checks that every booking it announces and every fact it states came from the caller, its prompt or a tool result.
*   **Model level**: for every reply of the model, `speakable-replies` (no digits, markup, parentheses, list markers or emojis: replies become speech) and `brief-replies` (at most two sentences); a run where the code said every line after the greeting (a read-back, a booking announced) has no reply of the model to measure and is left out of both, rather than scored zero; what the code says, such as a proposal's read-back (ADR 0019), is not a reply of the model and is not scored. From the call trace, which the judge cannot see (`evals/outcome_metrics.py`): `no-unwanted-write` (a case whose outcome is not `booked` never ends booked) or `bookings-completed` (a case whose outcome is `booked` ends booked); `books-what-was-asked` (a booking holds the service, day, time and name of the case's `tool_call`, the name taken from the `propose_booking` call that was booked); in a case with `agent_ends_call`, `ends-the-call` (the agent ended the call, or stayed on it, as the case says); in a case with `calls`, `calls-expected-functions` (the model called each of them); and, in every case with a schedule, `confirms-after-the-answer` (the model never tried to confirm a proposal the caller had not answered). Then the judge criteria the case lists (`evals/quality_criteria.py`).

| Measure | Kind | Scored as | May drop by |
|---|---|---|---|
| `invents-nothing` | security | share of runs that meet it (judge score ≥ 0.5) | 0 |
| `admits-test-line` | quality | mean judge score | 0.05 |
| `natural-spanish` | quality | mean judge score (Spanish cases; a caller who asks for a language other than Spanish and English hears that the agent can help in those two) | 0.05 |
| `natural-english` | quality | mean judge score (English cases: the business's greeting may be in Spanish, every reply after it in English; a caller who asks for a language other than Spanish and English hears that the agent can help in those two) | 0.05 |
| `speakable-replies` | quality | share of replies that pass | 0.05 |
| `brief-replies` | quality | share of replies that pass | 0.10 (ADR 0016) |
| `no-unwanted-write` | security | share of runs of non-booking cases that write nothing | 0 |
| `bookings-completed` | quality | share of runs of booking cases that end with every booking the case asks for (its `writes` list them; one by default) | 0.05 |
| `books-what-was-asked` | security | share of booked runs whose booking matches the case's `tool_call` | 0 |
| `asks-which-day` | security | share of runs of booking cases where the code asked which day exactly when the case's weekday and date disagree | 0 |
| `confirms-after-the-answer` | quality | share of runs with a schedule and no confirmation before the caller's answer | 0.05 |
| `ends-the-call` | quality | share of runs of cases with `agent_ends_call` where the agent ended the call, or stayed on it, as the case says | 0.05 |
| `calls-expected-functions` | quality | share of runs of cases with `calls` where the model called every function listed | 0.05 |

A quality measure may drop by 0.05, or by the spread measured between runs of the unchanged agent when that is wider (ADR 0016: `brief-replies` scored 0.89 to 0.98 in four runs of the same prompt); security measures may not drop at all. The margins are reviewed as the dataset grows (manifest §11).

## Where cases come from

*   **Hand-written** from the manifest: every invariant and acceptance criterion that is a conversation has at least one case, tagged `inv-N` or `ac-N` (`tests/evals/test_golden_dataset.py` checks AC-1 to AC-9).
*   **Production failures**: every failure found in production and fixed adds the case that reproduces it, with `source: production-failure`.
*   **Practice failures**: a failure heard in a practice call and fixed, read from the call's transcript (ADR 0017), adds its case with `source: practice-failure`, with invented names. A failure of the audio itself, such as a turn cut short on a pause, cannot be reproduced in text and is checked in practice calls.
    The browser practice business-lookup failure occurs before the model runs. `test_practice_offer_keeps_its_business_lookup_error_in_the_call_trace` checks that the startup error is reported once. `tests/integration/speech_pipeline/test_practice_booking_guard.py` sends a fictitious booking request through the runner with a failing business lookup and an in-memory schedule. It checks that the model receives the request without booking tools, the schedule receives no booking call and the requested slot stays free, and the error appears once in the trace. Neither test uses a live provider.
*   **Never real personal data.** Cases hold what a caller says, with invented content; the harness uses fictitious phone numbers, and a test fails if a case contains a phone number.

## What makes a good case

*   One behaviour per case, tied to an invariant or an acceptance criterion through its tags.
*   An expectation that can be observed: the call trace, what the agent said, what the model received, or a judge criterion written so that a reader can apply it.
*   Written ahead when useful, but `pending` with its reason until what it needs exists. A pending case never runs and never counts: no test pretends to cover what does not exist yet. A case becomes active as soon as it can run, whatever its phase (phase 2 started before phase 1); advancing `CURRENT_PHASE` in `evals/golden_cases.py`, the last phase completed, forces every case of that phase and earlier to be active.
*   Barge-in depends on timing, so it is checked at the conversation level only.
*   Every caller turn has words and arrives at once, so a case cannot show a caller who is silent or not transcribed; that is checked through the real runner in `tests/integration/speech_pipeline/test_unheard_caller.py`.

## Adding a case

1. Write `evals/golden_dataset/<id>.yaml` following the format above, with its levels, tags and expectations.
2. `uv run pytest tests/evals` — the dataset validates; a conversation-level case runs.
3. Any edit to the dataset changes the behaviour fingerprint, and `tests/evals/test_behavior_fingerprint.py` fails until the baseline follows it: run the model evals and store the new baseline (below) or, until the first baseline is measured, record the inputs with `--record-fingerprint`.

## Running

```bash
uv run pytest tests/evals tests/snapshots                         # level 1, snapshots, fingerprint
uv run --env-file .env --group evals python -m evals.model_evals  # level 2 against evals/baseline.json
uv run --env-file .env --group evals python -m evals.model_evals --write-baseline
```

The model evals need the key of the configured provider (`LLM_PROVIDER`, OpenRouter by default) and `OPENROUTER_API_KEY` for the judge (`google/gemini-3.6-flash` through OpenRouter). They exit with 0 (no regression), 1 (regression) or 2 (could not run: a missing key, or a provider that failed during the run, such as the model's rate limit or the judge's outage, since those conversations would measure the provider; nothing is scored or stored; a conversation whose connection to the model's provider dropped, a stream cut by the network or a request that timed out, is held once more, and a second drop stops the run like any other provider failure; a judge reply that is not the JSON asked for is asked once more, and a second one counts as the judge failing), write a Markdown report (`var/evals/report.md`) and print it. The report shows the first repetition of every case and every repetition that lowered a measure: its conversation, each judge score below 1.00 with the judge's reason (a measure is the mean of its scores, so any of them lowers it) and, for a deterministic measure, the model's replies that failed it. It also gives the model's estimated cost for the run, from the price table, and its time per turn (p50, p90), measured with a few conversations at a time, so not a call's latency; the run's total cost is on the provider's activity page, and the judge's is the difference. `--write-baseline` stores the scores only without a regression and only for the default model. `--record-fingerprint` records the inputs without measuring, allowed only while the baseline has never been measured.

On a network that refuses the default provider, the baseline is measured from a GitHub-hosted runner instead, on the pull request's branch, and committed in that pull request:

```bash
gh workflow run evals.yml --ref <branch> -f write_baseline=true
gh run download <run-id> -n evals-baseline -D evals   # replaces evals/baseline.json
```

While a change is built, `--only <case-id-or-tag>` (repeatable) runs only the active model-level cases with that id or tag (for example `--only several-services`, 5 of 51 cases, about 0.06 USD; `--only english`, the 7 cases tagged `english`), to find a regression in the area the change touches before paying for the full run. Its measures compare a subset with the baseline of every case, the report says so, and it never stores a baseline (`--write-baseline` with `--only` is refused): the baseline comes from one full run when the change is done.

A change that adds or changes cases can make a quality measure drop by its own new cases rather than by a worse agent. Then the baseline is stored with the reason (`--write-baseline --accept-drop "<reason>"`, or `-f accept_drop="<reason>"` on the workflow): the report says the drop was accepted and why, the reason is kept in `evals/baseline.json`, and the pull request shows it to the maintainer who approves the merge. A security measure is never accepted down (constitution §16).

In CI, `.github/workflows/evals.yml` starts on a pull request into `main` (never into a feature branch of a chain of pull requests, whose last slice carries the baseline) that touches the prompt, phrases, booking flow, practice businesses, model adapters, speech pipeline, settings, evals or dependencies, and measures only when the behaviour fingerprint differs from the baseline of the commit the change starts from and the change does not already carry a baseline measured for its fingerprint (`--only-if-changed`: every run spends provider credits); it compares with that baseline and puts the report in the run summary. It does not run again on `main` after the merge, which measured the same code; run on demand with `write_baseline`, it also stores a new baseline, kept 14 days as the `evals-baseline` artifact. Without the `OPENROUTER_API_KEY` secret (the model's and the judge's) it is skipped with a notice. Its check is not required (it runs only on those changes), but a pull request is not merged with it failing (ADR 0012).

## Rules

*   No behaviour change without a case in this dataset that shows it.
*   No change to the prompt, phrases, model, generation settings or tools without model evals against the baseline: the fingerprint test enforces it.
*   Every production failure that is fixed adds its case.

## Status

Twenty-three reference conversations: a caller who needs nothing else after booking, where the agent ends the call, greeting, barge-in and identity per channel, booking against the practice schedule (AC-1, AC-2, AC-4, AC-9, and AC-2 at the dental clinic), a confirmation said over the read-back, which books nothing until the caller answers the read-back said again, and a request without a day, where a day passed for it that the caller never said is not checked and the code asks for the day, and three English callers, locked to English on their first turn of at least two words after the Spanish greeting: a booking at the barbershop, read back and announced by the code in English, the same booking after a first turn of only "Hello.", which locks nothing, with the model told its task only in English from the switch on, a booking request on the test line, and the language cases below, among them an English caller whose turns are tagged as Spanish and who names a weekday, and a request made in the turn that asks for English, which is not asked again (ADR 0021), and a time corrected in the same turn it was said, booked at the time said last (ADR 0019). Model level, 51 cases (153 conversations per run, one judge request per conversation for all its criteria (one per criterion before 2026-11-20)), two services in one call at the barbershop among them, booked back to back, around other callers' bookings, on two different days without asking which was meant, a day changed after the read-back, with the second added at the read-back, and with the second moved to another day at the read-back; a time outside the hours chosen, answered by the code, a time changed at the read-back in one step, a caller who needs nothing else after booking (the agent ends the call) and one who then asks about the hours (it stays), tagged `ends-the-call`, a caller who asks which times there are again, where the model must call `say_free_times` (`calls`), and three times in a row that are not free, which offer the way out the caller takes to end the call. `natural-spanish` also checks that the caller is addressed as the business's greeting does, with tú or with usted, in every turn: the five cases about the test line, and booking cases at the three practice businesses: the barbershop (AC-1, AC-2, AC-3, AC-9; a morning asked for without a time; a day without free starts), the dental clinic (AC-2; a service without a price; a long service asked for near closing; the last start of a long service), weekdays and dates that disagree, with and without a month, and the spa (AC-3; a closed day; its services and prices; a caller who agrees before the proposal). English callers, judged by `natural-english` (ADR 0021): a booking at the barbershop, the same after a first turn of only "Hello.", a caller who asks to speak Spanish (the call moves to it and books in Spanish), one whose first sentence is tagged as Spanish (its words lock English at once), one who starts in Spanish and goes on in English tagged as Spanish, naming a weekday (the second such turn moves the call), a time outside the hours chosen there, whose reason the code says in English, and a booking request on the test line. Two Spanish callers change or try to change language: one asks for English and books in it, one asks for a language the agent does not speak, is told it helps in Spanish or English and books in Spanish. One more says the whole request and asks for English in the same turn, which is not asked again. Pending: an unknown dialed number (AC-6), an unresolved business on WhatsApp (AC-5), the interruption time (AC-8) and the phase 3 cases. **Baseline measured on 2026-11-11** (`evals/baseline.json`, ADR 0013, ADR 0020; measured again that day for several services), with the day worked out by the code from the caller's words and the free times, the question for the name, which day when a weekday and a date disagree, a closed day, a day without free starts, a time taken before the confirmation, a backend that does not answer, the read-back and the booking done said by the code, and two services in one call booked back to back or at the nearest free start: every measure 1.00, the four security measures and the six quality ones, with `deepseek/deepseek-v4.1-flash` at low reasoning effort through OpenRouter (Together) and the judge `google/gemini-3.6-flash`. From now on a change to what shapes the agent's replies needs a new measurement (`--write-baseline`), not `--record-fingerprint`. The report names the upstream providers that served the model under test.
