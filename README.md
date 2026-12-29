# Voice Call Agent

A real-time voice agent that answers a business's phone calls and books appointments by talking
with the caller, in Spanish or English: the caller's first words pick the language. It runs one cascaded speech engine (speech-to-text → language model →
text-to-speech) on [Pipecat](https://docs.pipecat.ai) and serves three call entries: a **phone line**
(Twilio Media Streams), **WhatsApp** (Cloud API Calling over WebRTC) and a **client call page**
opened from a signed link (WebRTC in the client's browser). Its first scheduling
backend is Cronix, reached through a signed HTTP contract.

The design rule behind every module: **the model understands and phrases; the code owns the facts
and every write.** The conversation is a Pipecat Flows graph, the free times and the read-back of a
booking are said by the code, and nothing is written until the caller confirms the exact proposal
they just heard.

| | |
|---|---|
| **v1** | Book an appointment by voice |
| **v1.1** | Check, reschedule and cancel appointments |
| **Stack** | Python 3.12 · FastAPI · Pipecat 1.14.0 · Deepgram Flux and Aura-2 · `deepseek-v4.1-flash` through OpenRouter |
| **Status** | Phases 1 and 2 done in code; phase 0 waits for a Venezuelan phone number ([status](#status)) |

## Contents

1. [Status](#status)
2. [How a call works](#how-a-call-works)
3. [Architecture](#architecture)
4. [External services](#external-services)
5. [Running it locally](#running-it-locally)
6. [Project structure](#project-structure)
7. [Observability](#observability)
8. [Evals](#evals)
9. [Security](#security)
10. [Operations](#operations)
11. [Measured results](#measured-results)
12. [Quality gate and contributing](#quality-gate-and-contributing)
13. [Documentation map](#documentation-map)

## Status

| Area | State |
|---|---|
| Booking by voice | Works against the in-memory practice schedule and against a local Cronix through its signed API |
| Phone line (Twilio) | Built and tested; not offered to Venezuelan callers, who would pay an international call (manifest §10) |
| WhatsApp | Built and tested; the target entry. **Paused** until Meta's business verification raises the number's messaging limit to the 2,000 daily recipients *Calling* requires; voice work waits for it |
| Client call page | Built and tested on one machine (ADR 0022). The scheduling system does not send the link yet, it is not deployed and it has not been tried from a phone on mobile data |
| Browser practice entry | Development only: talk to the agent from this machine's microphone |
| Latency | Above the 1.0 s p50 target on practice calls (turn p50 2.06 s, p90 3.13 s, five calls since 2026-11-20 with the stall fallback; p90 was 5.84 s before it); being lowered step by step |

The current phase, what works and the next step are kept in
[manifest §12](docs/specs/call-module/manifest.md#12-status); the ordered plan is in
[`docs/specs/cronix-connection/tasks.md`](docs/specs/cronix-connection/tasks.md) ("Plan from
here").

## How a call works

```mermaid
sequenceDiagram
    autonumber
    actor Caller
    participant Entry as Call entry<br/>(Twilio / WhatsApp / browser)
    participant Agent as Agent server<br/>(Pipecat pipeline)
    participant Flow as Booking flow<br/>and write guard
    participant Backend as Scheduling backend<br/>(Cronix API)

    Caller->>Entry: dials the business
    Entry->>Entry: validates the webhook signature, admits the call
    Entry->>Backend: resolve the business (POST /v1/calls/start)
    Backend-->>Agent: business, catalog, opening hours
    Agent->>Caller: business greeting
    Caller->>Agent: a turn → Flux transcript with its language (two words or more lock it)
    Agent->>Agent: lock the call's language (prompt, task, voice)
    loop each turn
        Caller->>Agent: speech → Flux transcript
        Agent->>Flow: the node's task and only its functions
        Flow->>Backend: availability (read)
        Backend-->>Flow: free starts
        Flow-->>Caller: free times (or a closed day, no free starts), said by the code
    end
    Flow->>Flow: validate the proposal (business, service, free slot)
    Flow-->>Caller: read-back of the exact proposal, said by the code
    Caller->>Agent: "sí"
    Flow->>Backend: book once, proposal id as idempotency key
    Backend-->>Caller: booked (or the real error, never an invented result)
    Agent->>Backend: close the call (POST /v1/calls/{id}/end)
```

1. **Entry.** The transport validates the provider's signature, rejects repeated or stale events and
   admits the call against the instance's concurrency limit.
   From the client call page there is no webhook: the signed link is verified, limited per link and
   per caller, and a call slot reserved.
2. **Business.** A call link carries the business's line and the client's number, and the backend
   resolves the business from the line, as it does on the phone line. On the phone line each business has its own number, so the dialed number
   identifies it before the greeting. WhatsApp's number is shared, so the business comes from the
   caller's session or client record, and the agent asks when it cannot be decided. The code
   works out from the business's greeting whether the caller is addressed with tú or usted, and
   the booking prompt states it for the whole call, the goodbye included.
3. **Language.** The greeting is said in Spanish, the business's own language. The language of
   the caller's final transcripts moves the call to that language; their first one
   of at least two words locks it for the call (ADR 0021, `speech_pipeline/language_lock.py`; a
   one-word "Hello." moves it for that reply only, since a one-word "OK" can be misdetected):
   for English, the model's role and the voice
   (`TTS_VOICE_EN`) switch, and the current node's Spanish task is replaced in the conversation
   by the English one, before that transcript reaches the model, so that reply is already in
   English, and every node and line the code says afterwards comes from the English content,
   each service named by the English name its business entered (`name_en`), or by its own name
   when it entered none. A turn's
   language is the one its words are clearly in (two frequent function words of it or more, and
   more than of the other; `speech_pipeline/spoken_locale.py`), and the language Flux tags it
   with otherwise: Flux can write English words correctly and tag them as Spanish. Flux keeps
   Spanish and English as hints for the whole call. The call can still change, in two ways. A wrong lock is corrected by two turns in
   a row of three words or more in the other language. And a caller who asks for the other
   language ("Can we speak English?") gets it at once (`booking_flow/language_request.py`): the
   call goes on from the same step, keeping what was chosen. At the request step the model
   answers at once from the conversation, so a service, day or time already said is not asked
   again; at the other steps the code says the step's line in the new language: at the confirmation it reads the
   proposal back again and waits for a new yes, and a booking already made is not said again. A
   caller who asks for any other language hears that the agent can help in Spanish or English.
   The trace records the locked language; each change is `CALL_LANGUAGE_CHANGED`, words that
   overrule a tag are `CALLER_LANGUAGE_TAG_OVERRULED`, and a transcript without a language is
   `CALLER_LANGUAGE_NOT_DETECTED`. How often Flux tags a turn wrongly with both hints is not yet
   measured on real calls.
   A caller who is not transcribed is asked again ("Perdón, no se escuchó la respuesta. Otra
   vez, por favor."): 2.5 s after a voice the service's own detector heard that opened no turn,
   or after 8 s of silence; never while a voice goes on, at most twice in a row without a word,
   and not after a booking (`speech_pipeline/unheard_caller.py`).
   The model is told the business's date and the time the call started; a day of another year
   than the current one is always said with its year ("…de dos mil veintisiete").
4. **Conversation.** A turn that stops on an unfinished sentence ("para el", "no, mejor",
   "actually") stays open up to 2.5 s more: the speech-to-text can close a turn while the caller
   is still thinking. If they go on, both parts are one turn; if not, the model answers then. A
   turn holds twice at most, and a voice still heard when the time runs out is waited for, as
   long again at most. Other turns end as before. The trade-off: a finished sentence that ends
   on a listed word waits that long too (`speech_pipeline/turn_hold.py`,
   `unfinished_phrase.py`; the words of both languages in `phrases.toml`). Not held with Flux's
   eager end of turn (`STT_EAGER_EOT_THRESHOLD`).

   A Pipecat Flows graph (ADR 0019): request → which day (when a weekday and a
   date disagree, or the words leave two days) → choose a time → name → confirm → booked or not booked. Each node gives the
   model one task and only its functions; the code moves on each function's result. The code
   works the day out from the caller's words, and only from words the caller said, in Spanish or
   English whatever the call's language: a day field
   the model passes that the caller never said is dropped, and when the caller said none of the
   fields passed, the code asks for the day. A weekday said alone is the next one from
   tomorrow, or, once a day was talked about for that service, the one in that day's week (asked
   when the coming one was talked about too). The caller's latest words about a day
   win: a day they replaced, or next week where the model and the words disagree, is asked about,
   and the answer is read from their words. A time counts only when the caller said it and has not
   replaced it: otherwise the code offers the free times, and "the first one" or "the last one" is
   read from the times offered. A caller who asks to hear the times again, for others or for a
   part of the day gets them from the code too (`say_free_times`, only while a time is chosen;
   morning, afternoon and evening end where the locale's spoken times say so): a long list goes on
   with the ones not said, "the first one" is then the first just said, and every offered time
   stays choosable. Words the content does not list lead to a question, never to the day
   or time the caller replaced, and the third question in a row offers the way out. A
   turn the model writes for the caller into its own reply ("userEl martes") is cut before it
   is spoken.
5. **Write.** The write guard validates the proposal against the backend's catalog and the
   day's availability: one read up to 30 seconds earlier is used again, so the caller does not
   wait for it twice; any write forgets it, and the backend checks for a conflict again under a
   lock when it books. The booking runs only after a caller turn that followed the
   read-back, its facts heard whole: a "sí" said over them books nothing and the code reads them
   again; an answer during the question that follows counts. Once per intent (ADR 0011).
   After three turns in a row that do not move the call forward, the code offers to try again or
   reach the business directly, and ends the call, with its goodbye, only if the caller chooses.
   A model response that says nothing is answered by the code ("Perdón, no alcancé a responder.
   ¿Lo repetimos?").
6. **End.** After a booking the agent asks whether anything else is needed: a question is
   answered and the call goes on; when the caller needs nothing else, the model calls
   `end_call`, the code says the goodbye with the business's name and the call ends once it was
   heard. A caller who speaks over the goodbye is listened to instead; ending again gets only
   "Hasta luego.". A voice the service's own detector hears over it, with no turn from the
   speech-to-text, keeps the call open too without cutting the line; if still nothing is
   transcribed, the next goodbye is the short one and ends the call. A caller who says nothing
   for 3 seconds after a booking gets the goodbye and the call ends
   (`booking_flow/farewell.py`). Elsewhere, a call in which nobody speaks for 20 seconds is
   ended, on every entry, as a safety net (Pipecat's idle timeout, `CALL_ENDED_BY_SILENCE`;
   `speech_pipeline/call_ending.py`). A call from the client call page is also ended at its longest
   duration (10 minutes by default, `CALL_ENDED_BY_MAX_DURATION`). Closing each speech connection waits at most 0.5 s for the
   provider, so a stalled one does not hold the hang-up. On WhatsApp, a call the caller did not
   end is also terminated through the Graph API.

## Architecture

```mermaid
flowchart TB
    subgraph Entries["call_transports/ — the only place that knows the channel"]
        T[twilio_media_streams]
        W[whatsapp_calling]
        B[browser_webrtc<br/>client call page · practice]
    end

    Entries --> S["call_session/<br/>CallSession: channel, business, identity"]
    S --> P["speech_pipeline/<br/>Flux STT → LLM → Aura-2 TTS"]
    P --> F["booking_flow/<br/>Pipecat Flows graph"]
    F --> G["write_guards/<br/>validates every write"]
    G --> Port(["scheduling_backend/<br/>SchedulingBackend port"])
    S --> Res(["BusinessResolver port"])

    Port --> CX["adapters/cronix_scheduling_api/<br/>HMAC-signed HTTP"]
    Port --> PS["practice_schedule/<br/>in-memory, development"]
    Res --> CX
    Res --> PS

    P -.-> DG["adapters/deepgram_speech/"]
    P -.-> LM["adapters/language_model_providers/"]

    P -.-> CC["conversation_content/<br/>prompts and phrases per locale"]
    O["observability/<br/>error codes · call traces · Sentry"] -.- P
    C["call_supervision/<br/>call slots · graceful drain"] -.- Entries
    H["http_hardening/<br/>headers · rate limits · error responses"] -.- Entries
```

| Principle | What it means in the code |
|---|---|
| **Ports and adapters** | The domain depends on the `SchedulingBackend` and `BusinessResolver` protocols. "Cronix" appears only in `adapters/cronix_scheduling_api/` and the composition root. |
| **Isolated channel** | From the pipeline inwards, "Twilio", "WhatsApp" and "browser" do not exist: only `session.business_id` and `session.identity_verified`. An architecture test enforces it. |
| **Cascaded, not speech-to-speech** | Separate STT, LLM and TTS keep each turn's text and tool calls auditable before anything is written (ADR 0003). |
| **Pipecat first** | Pipecat's Flows, turn strategies, latency breakdown and observers come before own code (ADR 0019). |
| **Composition root** | `service_composition.py` wires every dependency; no global singletons, no import-time side effects. |
| **Fixed tenant** | Once resolved, a call's business never changes; the business never comes from what the model says. |
| **The caller's language** | The business greets in its own language; the caller's turns move the call to their language and the first of two words or more locks the rest of the call to Spanish or English, with each locale's content, voice (`SpeechSettings.voices`, checked for every supported locale at startup). A turn's words overrule the speech-to-text's tag, and the speech-to-text keeps both languages as hints (ADR 0021). |

The full architecture, invariants (INV-1 to INV-8) and latency budget are in the
[manifest](docs/specs/call-module/manifest.md).

## External services

| Service | Used for | Configured with | Needed for |
|---|---|---|---|
| **Deepgram** | Flux speech-to-text (`flux-general-multi-v1.5`) and Aura-2 text-to-speech (`aura-2-selena-es`, `aura-2-helena-en` for a call in English) | `DEEPGRAM_API_KEY`, `STT_*`, `TTS_VOICE`, `TTS_VOICE_EN` | Every call |
| **OpenRouter** | The language model `deepseek/deepseek-v4.1-flash`, routed to Together and, when Together fails or sends nothing within `LLM_STALL_TIMEOUT_SECONDS`, to CoreWeave and then DigitalOcean (ADR 0020); also the judge of the model evals. Its connection is opened while the greeting plays with a free request that carries no call data (also with Groq and OpenAI, not with Google) | `LLM_PROVIDER=openrouter`, `OPENROUTER_API_KEY` | Every call (default provider) |
| Groq, Google, OpenAI | Alternative language model providers, used to measure candidates | `LLM_PROVIDER`, `LLM_MODEL` and the provider's key | Optional |
| **Cronix** | Scheduling backend: business resolution, availability, booking, end of call ([contract](docs/specs/cronix-phone-api-contract.md)) | `SCHEDULING_BACKEND=api`, `SCHEDULING_API_URL`, `SCHEDULING_API_SIGNING_SECRET`, `SCHEDULING_API_REGION` | Real bookings |
| STUN server | Lets the client call page and the service find their public addresses; it carries no audio. Default: a public one | `WEBRTC_STUN_URLS` | Client call page |
| **Twilio** | Phone-line entry (Media Streams) | `PUBLIC_BASE_URL`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` | Phone calls |
| **Meta WhatsApp Cloud API** | WhatsApp Calling entry (WebRTC) | `WHATSAPP_*` (all four or none) | WhatsApp calls (paused) |
| **Sentry** | Error tracking, one transaction per call, metrics and alerts | `SENTRY_DSN` | Optional; recommended in production |

An entry is mounted only when its whole group of variables is set; a partially filled group stops
the service at startup. `SCHEDULING_BACKEND` picks where appointments are read and written:
`none` (the default; the agent converses and books nothing), `practice` (the in-memory practice
schedule, development only) or `api` (Cronix). Every variable is documented in
[`.env.example`](.env.example).

## Running it locally

### Requirements

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- A Deepgram key and an OpenRouter key (the only paid services a practice call uses)
- Optional: a local Cronix (Supabase CLI) to book through the real API

### 1. Install

```bash
uv sync
uv run pre-commit install     # ruff and gitleaks on every commit
cp .env.example .env          # then fill in the keys
```

### 2. Talk to the agent from the browser (practice entry)

The fastest way to try the whole engine, with no phone number (ADR 0015). In `.env`:

```bash
ENVIRONMENT=development
BROWSER_PRACTICE_ENABLED=true
SCHEDULING_BACKEND=practice
LOG_FORMAT=text
CONVERSATION_TRANSCRIPTS_DIR=var/conversation_transcripts
LOG_FILE_PATH=var/service.log
```

```bash
uv run voice-call-agent       # then open http://localhost:8000/practice
```

Pick a business on the page, allow the microphone and ask for an appointment. Use headphones to
try interrupting the agent.

| Setting | Effect |
|---|---|
| `SCHEDULING_BACKEND=practice` | Fictitious businesses kept in memory and lost on restart: a barbershop, a dental clinic (prices in bolívares) and a spa ([`practice_businesses.toml`](src/voice_call_agent/practice_schedule/practice_businesses.toml)), each service with an English name for a call in English. Each has a fictitious number; the call reaches the business whose line you pick, as a phone call reaches the number it dials (ADR 0017). |
| `CONVERSATION_TRANSCRIPTS_DIR` | One text file per call: the prompt the model received, what was said and each tool call with its result. |
| `LOG_FILE_PATH` | A `DEBUG` copy of the log: flow transitions and what the model received on each turn. |

The practice entry, the practice schedule, transcripts and the log file are **refused outside
`ENVIRONMENT=development`**, and the practice page answers only a browser on the same machine.
Its latency is not a phone call's: the browser's audio is wideband and never leaves the machine.

### 3. Book in a local Cronix

With Cronix's local Supabase running and its `phone-agent-api` function served with a test
signing secret:

```bash
SCHEDULING_BACKEND=api \
SCHEDULING_API_URL=http://127.0.0.1:54321/functions/v1/phone-agent-api \
SCHEDULING_API_SIGNING_SECRET=<the same test secret> \
PRACTICE_LINES="+13055550101=Barbería Local;+13055550102=Clínica Dental Local" \
uv run voice-call-agent
```

`PRACTICE_LINES` lists the lines the practice page offers, each a line of a business in that
Cronix. Only fictitious numbers (555-0100 to 555-0199) are accepted, so the page never dials a
real business.

Against a deployed Cronix, `SCHEDULING_API_REGION=sa-east-1` (the default in `.env.example`) runs
its functions next to its database; the agent keeps one pooled connection to the API for every
request.

### 4. Phone line (Twilio)

1. Expose the port with a tunnel (`ngrok http 8000` or cloudflared) and set `PUBLIC_BASE_URL` to
   that URL. **Keep the practice entry off while the port is exposed.**
2. Set the Twilio group in `.env`.
3. On the business's number, *A call comes in* → Webhook `POST {PUBLIC_BASE_URL}/twilio/voice`.
4. Call it. The webhook validates `X-Twilio-Signature`, answers `<Connect><Stream>` with an
   admission token, and the audio arrives over `wss://…/twilio/stream`.

### 5. WhatsApp (paused)

With the `WHATSAPP_*` group empty the entry is not mounted. To resume it:

1. In the Meta app, set the webhook to `{PUBLIC_BASE_URL}/whatsapp/webhook` with
   `WHATSAPP_VERIFY_TOKEN`.
2. Subscribe the **`calls`** field and enable *Calling* on the number (or use a Meta test number).
3. Call from the chat's call icon. The server validates `X-Hub-Signature-256`, accepts the call
   and negotiates WebRTC.

### 6. Client call page (ADR 0022)

A page a business's client opens from a signed link, with the business's name and a Call button.
Unlike the practice entry it is allowed in production. It is mounted when
`CLIENT_CALL_LINK_SECRET` is set (at least 32 characters) and needs a `SCHEDULING_BACKEND`.

To try it locally, add to the practice settings in `.env`:

```bash
CLIENT_CALL_LINK_SECRET=<at least 32 random characters>
```

Start the service and make a link (fictitious numbers):

```bash
uv run python -m voice_call_agent.call_transports.browser_webrtc.client_call_link \
  --line +13055550101 --caller +13055550177 --business-name "Barbería Local" \
  --base-url http://localhost:8000
```

Open the printed URL. `--minutes` sets how long it works (60 by default, at most 1440). The
format another system signs is in the
[contract](docs/specs/cronix-phone-api-contract.md#9-client-call-link).

| Setting | Default | Effect |
|---|---|---|
| `CLIENT_CALL_LINK_SECRET` | empty (entry off) | Signs and verifies the links |
| `CLIENT_CALL_LINK_RATE_LIMIT` | `3/hour` | Calls one link may start |
| `CLIENT_CALL_CALLER_RATE_LIMIT` | `10/day` | Calls one client number may start, over all its links |
| `CLIENT_CALL_MAX_DURATION_SECONDS` | `600` | A longer call is ended (`CALL_ENDED_BY_MAX_DURATION`) |
| `WEBRTC_STUN_URLS` | `stun:stun.l.google.com:19302` | STUN servers of the service and the page |

In a deployment: serve it over `https` (a browser gives the microphone to no other page, except on
`localhost`), list the public host in `ALLOWED_HOSTS`, and let the server receive WebRTC's UDP
traffic. There is no TURN relay: a network that blocks UDP cannot connect.

### After a call

| Where | What it shows |
|---|---|
| `var/call_traces.jsonl` | One JSON line per call: latency per turn and segment, cost, backend requests, write decisions, errors |
| `var/conversation_transcripts/` | What was said, as heard and as spoken (development only) |
| `var/service.log` | The full log, flow transitions included (development only) |

## Project structure

```text
.
├── src/voice_call_agent/                  # the service (the only shipped package)
│   ├── __main__.py                        # process entry: `uv run voice-call-agent`
│   ├── service_composition.py             # composition root: the only place that picks providers and adapters
│   ├── asgi_app.py                        # FastAPI app: mounts the enabled call entries and health routes
│   ├── graceful_http_server.py            # uvicorn that drains calls before it shuts down
│   ├── call_transports/                   # the call entries; the only code that knows the channel
│   │   ├── pipecat_webrtc_transport.py    #   Pipecat transport over WebRTC (WhatsApp and browser calls)
│   │   ├── replay_guard.py                #   rejects repeated webhook events and media streams
│   │   ├── twilio_media_streams/          #   phone line (Twilio)
│   │   │   ├── webhook_routes.py          #     incoming-call webhook and Media Stream WebSocket
│   │   │   ├── request_signature.py       #     `X-Twilio-Signature` check
│   │   │   ├── twiml_responses.py         #     TwiML answers to an incoming call
│   │   │   ├── stream_admission_token.py  #     binds the WebSocket to an already validated webhook
│   │   │   ├── stream_handshake.py        #     the Media Stream's opening messages
│   │   │   ├── pipecat_websocket_transport.py  # Pipecat transport over the Media Stream
│   │   │   └── call_termination.py        #     hang-up through Twilio's REST API
│   │   ├── whatsapp_calling/              #   WhatsApp Cloud API Calling (paused, manifest §10)
│   │   │   ├── webhook_routes.py          #     webhook subscription and `calls` events
│   │   │   ├── webhook_signature.py       #     `X-Hub-Signature-256` check
│   │   │   ├── calls_webhook_filter.py    #     handles only the `calls` field
│   │   │   ├── call_event_freshness.py    #     replay protection for call events
│   │   │   ├── call_admission.py          #     admits a call against this instance's call slots
│   │   │   └── call_acceptance.py         #     accept, reject or terminate through the Graph API, WebRTC
│   │   └── browser_webrtc/                #   calls from a browser: client call page and practice entry
│   │       ├── browser_call.py            #     what both share: the slot, the business, the call
│   │       ├── peer_connection.py         #     the browser's WebRTC peer
│   │       ├── client_call_routes.py      #     the client call page, the link check, the offer (ADR 0022)
│   │       ├── client_call_link.py        #     signs and verifies a call link; makes one in development
│   │       ├── client_call_limits.py      #     calls per link and per client number
│   │       ├── client_call_page/          #     the page, its script, style and texts (page_texts.json)
│   │       ├── practice_routes.py         #     the practice page, its script, the lines it dials, the offer (ADR 0015)
│   │       └── practice_page/             #     the page and its script (static files)
│   ├── call_session/                      # what the engine knows about a call, whatever the channel
│   │   ├── session.py                     #   `CallSession`: channel, business, caller phone, identity
│   │   ├── session_builders.py            #   builds a `CallSession` from what each channel delivers
│   │   ├── business_resolution.py         #   `BusinessResolver` port: which business a call is for
│   │   └── phone_numbers.py               #   phone number normalization
│   ├── call_supervision/                  # call slots per instance, concurrency limit, drain
│   │   └── call_supervisor.py             #   lifetime of the calls in progress
│   ├── speech_pipeline/                   # the Pipecat pipeline, shared by every channel
│   │   ├── pipeline_assembly.py           #   transport → STT → LLM → TTS → transport
│   │   ├── language_lock.py               #   locks the call's language on the first turn, moves it later
│   │   ├── spoken_locale.py               #   which language a turn's words are clearly in
│   │   ├── unfinished_phrase.py           #   whether what was said stops mid-sentence
│   │   ├── turn_hold.py                   #   keeps such a turn open a little longer
│   │   ├── conversation_runner.py         #   one call from greeting to hang-up, with its trace
│   │   ├── conversation_start.py          #   the flow or greeting that starts, and the language change
│   │   ├── call_plan.py                   #   what a call says and can do: prompt, greeting, booking flow
│   │   ├── call_ending.py                 #   silence limit, longest duration, unanswered goodbye, hang-up
│   │   ├── unheard_caller.py              #   asks again a caller whose turn brought no words
│   │   ├── audio_format.py                #   the audio format each transport fixes
│   │   ├── line_hearing.py                #   whether a line of the code was heard whole
│   │   ├── goodbye_hearing.py             #   for a goodbye, a voice without a turn counts too; capped
│   │   └── spoken_text.py                 #   strips marks that have no sound before the voice
│   ├── booking_flow/                      # the booking conversation as a Pipecat Flows graph (ADR 0019)
│   │   ├── booking_graph.py               #   the nodes, built per call from its business
│   │   ├── booking_steps.py               #   the booking functions over the backend and the write guard
│   │   ├── booking_state.py               #   what a call holds while it books; which service waits for which
│   │   ├── step_outcomes.py               #   what a step reports: next node and the model's result
│   │   ├── node_functions.py              #   how a node and its functions are built
│   │   ├── language_request.py            #   a caller who asks for the other language
│   │   ├── flow_arguments.py              #   each function's arguments, validated by the code
│   │   ├── function_schemas.py            #   the functions as the model receives them
│   │   ├── requested_day.py               #   the day asked for, worked out from the caller's words
│   │   ├── said_day.py                    #   whether the caller said the day the model passes
│   │   ├── spoken_words.py                #   a transcript as words, with the numbers said in it
│   │   ├── day_mentions.py                #   the days each turn of the caller names
│   │   ├── day_correction.py              #   whether the caller's later words replaced a day
│   │   ├── day_discussed.py               #   a weekday said alone, near the day talked about
│   │   ├── said_time.py                   #   the times each turn of the caller says
│   │   ├── time_check.py                  #   whether the time the model passes is one the words leave
│   │   ├── offered_time.py                #   which offered time the words choose without saying it
│   │   ├── named_day.py                   #   a weekday and a date that must match
│   │   ├── free_ranges.py                 #   free starts as ranges, and why a time is not among them
│   │   ├── spoken_free_times.py           #   the free starts in words, for the model and for the caller
│   │   ├── times_asked_again.py           #   `say_free_times`: again, others or a part of the day
│   │   ├── back_to_back.py                #   the start of a second service next to the first
│   │   ├── spoken_lines.py                #   the lines the code says on entering a node
│   │   ├── stall_count.py                 #   turns in a row that do not move the call forward
│   │   ├── way_out.py                     #   `end_call`; after three stalls, try again or stop
│   │   └── farewell.py                    #   the goodbyes and the wait for an answer
│   ├── write_guards/                      # every write validated by the code before it reaches the backend
│   │   └── booking_guard.py               #   a proposal booked only after the caller's answer (ADR 0011)
│   ├── scheduling_backend/                # the port to the system of record for appointments
│   │   ├── scheduling_port.py             #   `SchedulingBackend`
│   │   ├── scheduling_models.py           #   domain models, independent of any wire format
│   │   ├── scheduling_errors.py           #   infrastructure failures
│   │   └── recent_availability.py         #   an availability just read is not asked for again
│   ├── practice_schedule/                 # in-memory backend over fictitious businesses (development only)
│   │   ├── in_memory_schedule.py          #   `SchedulingBackend` and `BusinessResolver` in memory
│   │   ├── practice_catalog.py            #   the fictitious businesses, read once at startup
│   │   ├── practice_businesses.toml       #   their names, greetings, hours and services
│   │   └── opening_hours.py               #   the starts a day offers, minus what is booked
│   ├── adapters/                          # implementations of the ports and provider factories
│   │   ├── cronix_scheduling_api/         #   the only code that knows Cronix
│   │   │   ├── cronix_backend.py          #     scheduling backend and business resolver over its API
│   │   │   └── signed_api.py              #     signed requests to the phone agent API
│   │   ├── deepgram_speech/               #   Deepgram speech
│   │   │   └── service_factories.py       #     Flux speech-to-text and Aura-2 text-to-speech
│   │   └── language_model_providers/      #   the language model per provider
│   │       ├── provider_selection.py      #     which provider the settings choose
│   │       ├── openrouter_model.py        #     OpenRouter (default): Together, two fallbacks
│   │       ├── first_token_guard.py       #     a request with no first token in time goes to the fallback
│   │       ├── openai_compatible_timeouts.py  # explicit timeouts for OpenAI-compatible clients
│       ├── early_connection.py        #     opens the model's connection while the greeting plays
│   │       ├── groq_model.py              #     Groq
│   │       ├── google_model.py            #     Google Gemini
│   │       └── openai_model.py            #     OpenAI
│   ├── conversation_content/              # what the caller hears, per locale (resource files)
│   │   ├── content_loader.py              #   loads and validates a locale's content
│   │   ├── business_briefing.py           #   the booking prompt filled in with the call's business;
│   │   │                                  #   the register (tú or usted) from its greeting
│   │   ├── booking_briefing_content.py    #   how the prompt states a business, and the register's words
│   │   ├── unfinished_endings.py          #   the words that leave a caller's sentence open
│   │   ├── spoken_moments.py              #   dates, times and the read-back in the locale's words
│   │   ├── parts_of_day.py                #   the parts of the day a caller asks about
│   │   ├── es/                            #   Spanish: system_prompt.md, booking_prompt.md,
│   │   │                                  #   booking_flow.toml (node tasks), phrases.toml
│   │   └── en/                            #   English, the same files (a call locked to
│   │                                      #   English by `speech_pipeline/language_lock.py`)
│   ├── observability/                     # traces, latency, cost, errors and redaction
│   │   ├── error_taxonomy.py              #   every failure's code, severity and kind
│   │   ├── error_reporting.py             #   the single way to report an error
│   │   ├── error_tracking.py              #   Sentry setup and scrubbing (ADR 0009)
│   │   ├── call_trace.py                  #   `CallTrace`: what one call did, how fast, what it cost
│   │   ├── call_trace_recorder.py         #   builds the trace from the pipeline's observers
│   │   ├── call_trace_store.py            #   where finished traces go
│   │   ├── pipeline_observers.py          #   observers that feed the trace
│   │   ├── token_counter.py               #   standalone text estimates for development
│   │   ├── latency_tracking.py            #   a call's latency from Pipecat's observer
│   │   ├── turn_latency.py                #   a turn split into the latency budget's segments
│   │   ├── latency_budget_report.py       #   p50/p95 per channel and segment against the budget
│   │   ├── backend_timing.py              #   how long each scheduling backend request takes
│   │   ├── upstream_attribution.py        #   which upstream provider served each model response
│   │   ├── cost_estimation.py             #   a call's estimated cost from a versioned price table
│   │   ├── sentry_trace_export.py         #   a finished trace as a Sentry transaction
│   │   ├── trace_context.py               #   the labels a call is published under
│   │   ├── call_logging.py                #   per-call logger, caller data redacted
│   │   ├── log_configuration.py           #   structured logging (JSON by default)
│   │   ├── personal_data_redaction.py     #   redaction before logs or traces
│   │   ├── conversation_transcript.py     #   what was said, as the model saw it (development, ADR 0017)
│   │   └── event_loop_watch.py            #   detects and names what blocks the event loop
│   ├── http_hardening/                    # the HTTP surface's protections (constitution §15)
│   │   ├── app_hardening.py               #   applies every protection in order
│   │   ├── security_headers.py            #   security headers on every response (ADR 0007)
│   │   ├── request_rate_limit.py          #   rate limit per client and route on the entries
│   │   └── error_responses.py             #   errors that reveal no traces, paths or values
│   └── settings/                          # typed configuration from environment variables
│       ├── service_settings.py            #   reads the environment (and `.env` in development)
│       ├── sections.py                    #   one section per component
│       ├── scheduling_variables.py    #   the scheduling backend's variables
│       ├── client_call_settings.py    #   the client call page's variables
│       ├── development_only.py            #   settings refused in production, with the reason
│       └── settings_errors.py             #   configuration errors
├── evals/                                 # quality measurement (not shipped)
│   ├── model_evals.py                     #   entry: the real model plus a judge, against the baseline
│   ├── model_eval_runs.py                 #   runs the model-level cases and scores them
│   ├── golden_cases.py                    #   reads and validates the golden dataset
│   ├── golden_dataset/                    #   one YAML per golden case
│   ├── quality_criteria.py                #   what is measured and how much each measure may drop
│   ├── task_metrics.py                    #   deterministic checks of the model's replies
│   ├── outcome_metrics.py                 #   deterministic checks of what a call wrote
│   ├── judge_scoring.py                   #   judge-model scores: every criterion in one request
│   ├── conversation_checks.py             #   what a reference conversation must show
│   ├── behavior_fingerprint.py            #   one digest of everything that shapes the replies
│   ├── baseline.json                      #   the stored measurements and fingerprint
│   ├── eval_baseline.py                   #   the baseline and the comparison against it
│   ├── eval_report.py                     #   the Markdown report
│   ├── eval_settings.py                   #   the model under test and the judge's key
│   ├── conversation_harness/              #   a golden case through the real runner, no network
│   │   ├── conversation_driver.py         #     holds one case's conversation
│   │   ├── scripted_language_model.py     #     a model that answers fixed lines
│   │   ├── scripted_speech.py             #     speech services that stand in for the providers
│   │   ├── scripted_settings.py           #     their Pipecat settings
│   │   ├── loopback_transport.py          #     a transport with no network
│   │   ├── recording_sinks.py             #     keeps the case's call trace and transcript
│   │   ├── schedule_conditions.py         #     the backend state each case runs against
│   │   └── call_transcript.py             #     the call's lines in order
│   └── text_to_speech_comparison/         #   voice comparison with phone-quality samples
│       ├── __main__.py                    #     `python -m evals.text_to_speech_comparison`
│       ├── synthesis_timing.py            #     time to the first audio per voice
│       ├── phone_quality_audio.py         #     μ-law 8 kHz samples as playable WAV
│       └── comparison_report.py           #     the summary per engine and voice
├── tests/
│   ├── unit/                              # one folder per source module
│   ├── integration/                       # the HTTP surface, the app and each entry end to end
│   ├── evals/                             # reference conversations, golden dataset and harness
│   ├── snapshots/                         # what shapes behaviour: prompts, phrases, flow, tools (syrupy)
│   ├── architecture/                      # naming, size limits, channel isolation, tenancy, this tree
│   ├── conftest.py                        # shared pytest fixtures
│   ├── app_builder.py                     # the real app with recording doubles
│   ├── recording_doubles.py               # doubles that record what they were asked
│   ├── settings_factory.py                # complete settings with per-test overrides
│   ├── practice_catalogs.py               # two fictitious businesses and a fixed clock
│   ├── write_guard_fixtures.py            # a booking guard over the practice schedule
│   ├── call_trace_factory.py              # call traces for tests
│   ├── browser_peer.py                    # the browser's side of a browser call (aiortc)
│   ├── client_call_links.py               # the client call page's settings and signed links
│   ├── whatsapp_payloads.py               # Meta webhook payloads and signatures
│   └── sentry_capture.py                  # a Sentry transport that keeps envelopes in memory
├── docs/                                  # specs, ADRs, threat model, alerts, golden dataset
├── .github/workflows/                     # ci.yml, evals.yml, provider-reachability.yml,
│                                          # text-to-speech-comparison.yml
├── pyproject.toml                         # dependencies, tools and the `voice-call-agent` script
├── uv.lock                                # pinned dependency versions
├── .pre-commit-config.yaml                # the quality gate: the only list of checks (ADR 0008)
├── .env.example                           # every environment variable, documented
├── .gitleaks.toml                         # secret scanning rules
├── CLAUDE.md                              # context for the coding agent
└── var/                                   # local output: traces, transcripts, eval reports (git-ignored)
```

Every module has one responsibility, stated in its docstring and in the
[manifest's component table](docs/specs/call-module/manifest.md#components). The tree is
checked by `tests/architecture/test_readme_tree.py`: a module added, moved or removed without
updating it fails the quality gate.

## Observability

A failure is found in the observability first; what it cannot show is instrumented before it is
fixed (constitution §16).

| Signal | What it holds | Where |
|---|---|---|
| **Error codes** | Every error has a code and a kind (real failure or expected outcome), defined in `observability/error_taxonomy.py` and reported through `report_error` | Structured JSON logs; Sentry issues for real failures |
| **Call trace** | One per call: prompt and model versions, the language the call was locked to (`locked_locale`, also a Sentry tag and metric attribute), the final transcripts per detected language (`detected_languages`), latency per turn and per segment (from Pipecat's latency breakdown), provider usage, estimated cost, which upstream served each model response, write decisions, the duration of each backend request, the ends of turn Flux predicted and withdrew (`eager_turns`, with `STT_EAGER_EOT_THRESHOLD`), and the turns held on an unfinished sentence and those the caller went on in (`held_turns`) | `var/call_traces.jsonl` (`CALL_TRACE_LOG_PATH`); a Sentry transaction per call |
| **Backend timing** | Each scheduling request: operation, start, duration, outcome | The trace's `backend_requests`; Sentry `scheduling.request` spans and the `voice.scheduling.request` metric |
| **Event loop stalls** | Where the loop was blocked | `EVENT_LOOP_STALLED` error code |
| **Alerts** | Production monitors | [`docs/observability/alerts.md`](docs/observability/alerts.md) |
| **Transcripts and debug log** | What was said and what the model received, with the prompt the call ended with (in the caller's language once locked) (development only) | `CONVERSATION_TRANSCRIPTS_DIR`, `LOG_FILE_PATH` |

If the scheduling backend fails to resolve the business at the start of a browser practice call,
the completed call trace includes the same error code as the initial report. The call still
continues without a business and cannot book.

The client call page reports a refused link (`CLIENT_CALL_LINK_REFUSED`, with its reason), a used
up limit (`CLIENT_CALL_LIMIT_REACHED`), a page that never connected (`CLIENT_CALL_NOT_CONNECTED`)
and a call cut at its longest duration (`CALL_ENDED_BY_MAX_DURATION`), never with the link, the
number or the business's name. Its calls are traced as `client_link`.

Personal data is redacted from traces and logs. Credentials never reach a log: every record's
`Authorization` header value is redacted before any sink, and the `websockets` library, which
logs request headers at `DEBUG`, is kept at `INFO` even in the development log file. Keep
`LOG_LEVEL` at `INFO` or higher in production: Pipecat logs conversation content at `DEBUG`.

p50/p95 latency per channel against the budget of manifest §6:

```bash
uv run python -m voice_call_agent.observability.latency_budget_report var/call_traces.jsonl
```

To estimate the tokens in a piece of text before sending it to a model, use the development
helper with synthetic text:

```bash
uv run --group dev python -c 'from voice_call_agent.observability.token_counter import count_tokens; print(count_tokens("Hola", "gpt-4o"))'
```

This counts plain text, not message framing or tools. It returns `None` when it cannot load a
tokenizer for that model; it does not substitute a tokenizer. The first lookup may download
tokenizer data synchronously, so keep the helper out of the call path. Call usage still comes
from the model provider through Pipecat.

## Evals

One golden dataset ([`evals/golden_dataset/`](evals/golden_dataset/)), measured at two levels
(ADR 0010):

| Level | What it runs | Cost | When |
|---|---|---|---|
| **Reference conversations** | The active conversation-level golden cases (23) through the real pipeline, language lock and flow, with a scripted model and scripted speech over a loopback transport; checks what each call wrote and the language it was locked to | Free, no provider is called | Every change, in CI |
| **Model evals** | The real model on the active model-level cases (51), three repetitions, scored by a judge model that reads the prompt and every tool result, against the stored baseline | About 0.85 USD per run with a judge request per criterion (measured 2026-11-20: 0.73 to 0.85 USD, the judge about two thirds); with the judge sending each conversation once with all its criteria (99 requests instead of 195), about 0.60 USD per run (measured 2026-12-26: 0.74 USD for 44 cases, the model under test about 0.38 of it; 0.62 USD for 40 cases on 2026-12-21); since 2026-12-28 the judge is asked at half price: 0.42 USD for 49 cases and 0.47 USD for 51 (2026-12-29), by the usage of the evals' own key once it stopped rising (OpenRouter posts it late) | When the behaviour fingerprint changes |

```bash
uv run pytest tests/evals tests/snapshots                         # reference conversations, snapshots
uv run --env-file .env --group evals python -m evals.model_evals  # real model + judge vs the baseline
```

- **Security measures never drop.** `invents-nothing`, `no-unwanted-write`, `books-what-was-asked`
  and `asks-which-day` must stay at 1.00. A quality measure may drop only within its margin
  measured from noise (ADR 0016), or with a stored reason (`--accept-drop`).
- **Behaviour fingerprint.** A change to the prompt or phrases of any supported language, the
  model or its generation settings, the tools, the conversation structure (the booking graph and
  steps, the pipeline assembly, the language lock), the
  practice businesses, the golden dataset, the scoring or the judge model changes the fingerprint
  (`evals/behavior_fingerprint.py`, ADR 0013), and the model evals must store a new baseline:
  `--write-baseline` locally, or from a GitHub-hosted runner with
  `gh workflow run evals.yml --ref <branch> -f write_baseline=true [-f accept_drop="<reason>"]`,
  which keeps the baseline as the `evals-baseline` artifact.
- **Options.** `--only-if-changed` measures only when the fingerprint changed and the branch has
  no baseline measured for it (what CI does); `--compare-with <baseline>` compares with another
  baseline file; `--report <path>` writes the Markdown report elsewhere (default
  `var/evals/report.md`); `--record-fingerprint` only records a fingerprint, for the time before
  the first baseline (ADR 0013).
- **Selected cases while building.** `--only <case-id-or-tag>` (repeatable) runs only those
  active model-level cases, to check a change cheaply before the full run: `--only
  several-services` runs 5 of the 51 cases, about 0.06 USD instead of 0.60. It compares that
  subset with the baseline of every case, its report says so, and it never stores a baseline:
  the full run measures the baseline once, when the change is done.
- **One judge request per conversation.** The judge scores every criterion a case lists in one
  request, each on its own, on G-Eval's scale (an integer from 0 to 10, divided by ten) and
  with DeepEval's view of the conversation. It replaced DeepEval's conversational G-Eval, one
  request per criterion, after both scored the same 99 conversations on 2026-11-20 and agreed
  on pass or fail in all 195 scores (ADR 0010).
- **Any catalog.** Booking cases run against every practice business, each a different kind of
  business, so the agent is shown working for any catalog, not for one.
- **Both languages.** A case says the caller's language (`language: es | en`). The call starts
  in Spanish, the business's greeting included, and the harness gives each caller transcript the
  case's language, as Flux does, so the real language lock moves an English case to English on
  its first turn of two words or more (ADR 0021; a turn can carry its own tag, which its words may overrule; a turn marked `asks_nothing`, a greeting such
  as "Hello.", gets a line from the scripted model and no function call). English cases (tag `english`) are judged by `natural-english`
  (natural, neutral English from the first reply on) where Spanish ones are judged by
  `natural-spanish`.

Text-to-speech voices are compared on the "first token → first audio" segment, with phone-quality
samples to choose by ear:

```bash
uv run --env-file .env python -m evals.text_to_speech_comparison  # report and samples in var/
```

Details: [golden dataset](docs/evals/golden-dataset.md).

## Security

| Control | Detail |
|---|---|
| Webhook signatures | Meta's `X-Hub-Signature-256` validated in constant time over the raw body; Twilio's `X-Twilio-Signature` over the exact public URL and the form parameters, with Twilio's validator, also in constant time; repeated and stale events rejected |
| Scheduling API | Every request to Cronix signed with HMAC (`SCHEDULING_API_SIGNING_SECRET`), with idempotency for writes; https outside development (threat model T-45) |
| Call admission | One Media Stream per call, behind an admission token |
| Writes | Validated by code against the backend; executed only after the caller confirms the read-back, heard whole (a "sí" said over it gets the read-back again), once (ADR 0011) |
| Tenancy | The business comes only from the `CallSession`; tenant isolation tests |
| Identity | The phone line's caller ID can be spoofed: reading, rescheduling or cancelling there needs a second factor (v1.1); callers are greeted by name only on WhatsApp |
| HTTP | Security headers on every response, no `Server` header, CORS closed, trusted hosts, no API docs in production, error responses that reveal nothing |
| Limits | Rate limits per client address and route; request bodies and WebSocket messages capped at 64 KiB |
| Secrets | Environment variables only, loaded as `SecretStr`; never in code, logs or errors; gitleaks (with `.gitleaks.toml`) on every commit and on the whole history in CI |
| Client call link | HMAC-signed, at most 24 h, verified before it is read; in the URL fragment, never logged; the business and the client come only from it; calls limited per link and per client, and cut at a longest duration. It can be forwarded: the caller's identity is not verified |
| Development surfaces | The practice entry, practice schedule, transcripts and log file are refused outside development |

Behind a proxy, set `TRUSTED_PROXY_ADDRESSES` and `ALLOWED_HOSTS`; with several instances, a
shared `RATE_LIMIT_STORAGE_URI`. Threats and accepted risks:
[threat model](docs/security/threat-model.md).

## Operations

| Endpoint or behaviour | Meaning |
|---|---|
| `GET /health/live` | The process is up |
| `GET /health/ready` | `503` while draining or at `MAX_CONCURRENT_CALLS` |
| SIGTERM / SIGINT | Stops accepting calls and waits up to `SHUTDOWN_GRACE_SECONDS` for the calls in progress; a second signal shuts down at once. Give the orchestrator a longer termination grace period. |
| Logs | Structured JSON on stderr (`LOG_FORMAT=text` for development) |

The production server will run in São Paulo, near the scheduling backend's database (manifest §11);
the provider is not chosen yet.

## Measured results

Each figure states its date and what it was measured with; what is not measured yet says so.

| What | Result | Measured with |
|---|---|---|
| Language model, time to the first token (on a call the segment of manifest §6 also includes turn detection) | `deepseek/deepseek-v4.1-flash` on Together, reasoning effort `low`: p50 391 ms, p90 665 ms (176 responses of the model evals, 2026-10-28, ADR 0020). Earlier, Groq `openai/gpt-oss-120b` with reasoning effort `low`: p50 375 ms, p95 571 ms. With Groq's default effort: 544 / 976 ms. DeepSeek `deepseek-flash`, thinking off: 776 / 937 ms. Direct measurements on a real call's prompt: median first answer token 0.74 s, 1.08 s on a turn that calls a function (2026-11-19), and 0.72 / 0.73 s (2026-11-20, ADR 0020) | 2026-10-19; 20 streamed answers per configuration to five caller turns with fictitious data; conversation content `es-c3d0810115bd`; from a GitHub-hosted runner (pull request #3, closed without merging) |
| Latency per segment and channel on real calls | Not measured yet on real calls. Practice calls (browser entry, local Cronix, development machine): per turn p50 / p90 speech-to-text 581 / 956 ms, language model 778 / 1,664 ms, text-to-speech 252 / 276 ms (turns where the model spoke), total 1,711 / 2,614 ms, above the 1.0 s p50 target. Four practice calls on 2026-11-19: turn total p50 1.92 s, p90 5.84 s (27 turns), the model's slow requests the largest part; with Flux's eager end of turn (`STT_EAGER_EOT_THRESHOLD=0.5`) p50 1.99 s, p90 7.10 s (28 turns), so it was not adopted (OpenRouter charged 0.011 USD for three of those calls) | 2026-10-31; 29 turns of three practice calls; 2026-11-19, eight practice calls; call traces (`var/call_traces.jsonl`); `docs/specs/cronix-connection/tasks.md` D4 holds the plan to lower it |
| Speech-to-text on phone audio | Not measured: it needs real phone-line calls, blocked until the line has a Venezuelan number | |
| Golden dataset success (model level, baseline) | Every measure 1.00: `invents-nothing`, `no-unwanted-write`, `books-what-was-asked` and `asks-which-day` (security), `bookings-completed`, `confirms-after-the-answer`, `ends-the-call`, `natural-english`, `admits-test-line`, `speakable-replies` and `calls-expected-functions`, with `natural-spanish` at 0.997; except `brief-replies`, 0.96: two of three answers about a price that is not published took three sentences | 2026-12-29; 51 cases, some of them with an English-speaking caller (one starts with a one-word greeting, one asks for Spanish and one is first detected as Spanish), a Spanish-speaking caller who asks for English, one who asks for a language the agent does not speak, a date already past this year, including two services in one call booked back to back, around other callers' bookings, a second service added at the read-back and one moved to another day at the read-back, a time outside the hours chosen, a long service asked near closing, a time between two offered starts, a time changed at the read-back, the way out offered after three times that are not free, a request without a day, a day corrected in a later turn, a time corrected in the same turn, two services on two days, and, after a booking, a caller who needs nothing else and one who asks a question, 3 repetitions; `deepseek/deepseek-v4.1-flash` at low reasoning effort through OpenRouter (Together, then its fallbacks), judge `google/gemini-3.6-flash`; measured locally with the service's defaults. The day is worked out by the code from the caller's words, and the free times (when the service can start), why a time asked for is not among them (the hours, the service's length and the latest start, the nearest starts), the question for the name, which day when a weekday and a date disagree, a closed day, a day without free starts, a chosen time that is not free, a time taken before the confirmation, a backend that does not answer, the read-back (with the services that wait for it, and the day of one that waits for another day), that nothing was booked when the caller hesitates, and the booking done are said by the code. That run, judge included, cost 0.47 USD on OpenRouter (the report's own estimate for the model under test alone, 0.468 USD, is too high) and the model took p50 500 ms, p90 864 ms per turn, three conversations at a time (not a call's latency; Together answered 408 of 410 responses, CoreWeave the other two) |
| Reasoning off | Not adopted: the security measures held at 1.00 in three runs, but the model asked for a name, a time or a surname the caller had already given, and `bookings-completed` ranged from 0.89 to 1.00 | 2026-11-10; three model evals runs, same cases and judge (manifest §10) |
| Scheduling API, one availability check | Production Cronix from a development machine: p50 1,339 ms, 2 of 12 over the 1.5 s read timeout, with a new connection per request and the function run in `ca-central-1`; with a pooled connection and `SCHEDULING_API_REGION=sa-east-1`: p50 536 to 589 ms, at most 1,117 ms, none over 1.5 s. The first request on a new connection took 2.3 to 2.6 s | 2026-11-11; 12 signed read-only requests per variant against one business |
| Cost per call | Practice calls of about two minutes, booked: 0.056 to 0.062 USD estimated (model, speech-to-text and text-to-speech; no telephony) | 2026-10-31; three call traces, price table `2026-10-28.1` |
| Capacity per instance | Not measured: it needs a load test on the production server, which is not contracted yet (phase 4) | |

## Quality gate and contributing

Before every commit and push, run the same hooks CI runs. `.pre-commit-config.yaml` is their only
list (ADR 0008): ruff, `mypy --strict`, the test suite, bandit, pip-audit, gitleaks and
actionlint.

```bash
uv run pre-commit run --all-files --hook-stage manual
git status    # no .env, token, key or credential file staged
```

- Changes reach `main` only through a pull request whose required checks are green; a maintainer
  approves the merge (ADR 0012).
- Documentation is part of every change: this README, the manifest, the specs and the ADRs.
  The README always describes the current state: every accepted change updates the sections it
  affects, and the pull request ([template](.github/pull_request_template.md)) lists them or
  says why none changed (constitution §8).
- A change to the prompt, phrases, model, generation settings or tools needs the model evals
  against the baseline.
- A changed snapshot is reviewed and regenerated with
  `uv run pytest tests/snapshots --snapshot-update`.

| Workflow | Runs |
|---|---|
| `ci.yml` | The quality gate on every pull request, and on pushes to `main` and `evals-batch`; the tests run in eight parallel workers |
| `evals.yml` | The model evals when a pull request into `main` changes the behaviour fingerprint, and on demand (needs the `OPENROUTER_API_KEY` secret); not required, but a pull request is not merged with it failing |
| `provider-reachability.yml` | On demand: checks the runners reach every provider |
| `text-to-speech-comparison.yml` | The voice comparison on demand and when it changes (needs the `DEEPGRAM_API_KEY` secret) |

Read [`CLAUDE.md`](CLAUDE.md) and the [constitution](docs/specs/constitution.md) before writing
code: they hold the non-negotiable rules on language, naming, typing, secrets and scope.

## Documentation map

| Document | Read it for |
|---|---|
| [Constitution](docs/specs/constitution.md) | The non-negotiable rules |
| [Manifest](docs/specs/call-module/manifest.md) | Scope, architecture, invariants, latency budget, phases, risks and status |
| [Cronix contract](docs/specs/cronix-phone-api-contract.md) | The signed HTTP API between the agent and the scheduling backend |
| [Cronix connection tasks](docs/specs/cronix-connection/tasks.md) | What was built, what was measured and the plan from here |
| [Architecture decisions](docs/adr/README.md) | Every decision taken, with its reasons |
| [Threat model](docs/security/threat-model.md) | Threats, controls and accepted risks |
| [Golden dataset](docs/evals/golden-dataset.md) | The eval cases, measures and margins |
| [Alerts](docs/observability/alerts.md) | Production monitors |
