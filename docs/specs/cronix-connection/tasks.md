# Tasks: connect the agent to Cronix

The steps from today's agent, which books against the practice schedule, to calls that book in
Cronix. Cronix is in production with real businesses: the agent adopts Cronix's data and rules as
they are, tries them in a local copy of Cronix, never in production, and adjusts each decision.

This file is temporary. It is deleted when Stage F ends; what stays true moves to the contract
(`docs/specs/cronix-phone-api-contract.md`), the manifest and the ADRs. A box is ticked in the pull
request that does it; a decision taken on the way goes under **Decisions** with its date.

## What Cronix does today

Read from the Cronix repository on 2026-10-28; each fact names where it lives there.

- **Opening hours** are the owner's, set in the dashboard's settings:
  `businesses.settings.workingHours`, one entry per weekday (`mon`…`sun`), `[open, close]` or
  `null` when closed (`lib/validations/settings.schema.ts`). One opening and one closing per day:
  no break. `workingHoursConfirmed` says whether the owner set them or they are the defaults seeded
  at signup.
- **Time zone** per business: `businesses.timezone` (nullable). The dashboard's voice agent uses
  the browser's time zone instead (`voice-worker/index.ts`).
- **Services**: `services` with `duration_min`, `price` (a number) and `is_active`. **No currency
  anywhere**: the reports format prices as USD (`lib/utils/report-pdf-generator.ts`).
- **Overlaps depend on the channel.** WhatsApp's functions check the whole business; the
  dashboard's voice agent checks only the assigned staff member when there is one; in the
  dashboard the owner may confirm an overlap (`appointments.is_dual_booking`). Production holds
  thousands of legitimate overlaps between staff members, so a database rule per business is not
  possible; a rule per staff member waits for Cronix's multi-employee work, with the meaning of
  `is_dual_booking` and of appointments without staff decided there (`modulo-voice-agent`).
- **Free starts** every 30 minutes, where the service ends by closing and overlaps no appointment.
  Three implementations, which differ:

  | | WhatsApp (`process-whatsapp/availability.ts`) | Database (`fn_get_available_slots`) | Booking (`fn_book_appointment_wa`) |
  |---|---|---|---|
  | Statuses that block | those it loaded | all but `cancelled` | all but `cancelled`, `no_show` |
  | Times already past | dropped | **kept** | not checked |
  | Hours never set | 09:00–18:00 | **no starts** | not checked |
  | Opening hours | checked | checked | **not checked** |

- **Booking**: `fn_book_appointment_wa(business, client_phone, client_name, service, start)`
  finds or creates the client **by phone** (a missing name becomes `Cliente` and the last four
  digits, replaced when a name arrives), checks the overlap, then inserts the appointment as
  `confirmed` with a note naming WhatsApp. A conflict comes back as free text (`Slot no
  disponible.`); an unknown service as `SERVICE_NOT_FOUND`.
- **The overlap check was not atomic**: it read, then inserted, with no lock, exclusion
  constraint or unique index on appointments, so two bookings at the same moment could both
  succeed (B3 closes it for the booking functions).
- **Business by phone**: `fn_get_business_by_phone` matches `businesses.phone_digits` (the
  business's own number) or `settings.wa_phone_number_id`. A phone line's dialed number is neither
  today.
- **Rules of the Cronix repository**: its SDD gate (`CLAUDE.md`, `docs/specs/INDEX.md`) asks to read
  the constitution and the module's manifest before any code, and to declare an area without a
  spec before coding it; migrations are immutable; every `SECURITY DEFINER` function reachable
  from outside asserts the business; Edge Functions are checked with `deno check` and `deno test`,
  and deployed from Windows with `supabase functions deploy <name> --use-api`; the local database
  runs with Docker (`npx supabase db reset` applies the migrations and the seed).

## Stage A: Cronix's rules in the agent, said by ranges (agent)

The practice schedule copies Cronix's rules, so what is tried in practice is what Cronix does.

- [x] **A1. The practice schedule follows Cronix**: starts every 30 minutes, the service ending
      by closing, overlaps checked for the whole business as WhatsApp's booking does, hours as
      `[open, close]` per weekday, past times dropped.
- [x] **A2. Free times by ranges.** Consecutive starts form a range that ends when the service
      would end after its last start; a lone start is said on its own
      (`booking_flow/free_ranges.py`). The time-choice task offers the ranges nearest to what the caller asked
      for (morning, afternoon, a time).
- [x] **A3. Why a time does not work**, from the starts and the service's duration: the service
      would not end before the next appointment or closing, the time is off the 30-minute
      interval, or it is taken; a closed day is answered by the availability itself.
- [x] **A4. Tests, golden cases with invented data, model evals and a practice call**; one pull
      request with README, manifest and golden dataset. The practice call said the free times by
      ranges, explained why a time before opening did not work, and booked after a change of
      service at the confirmation.

## Stage B: the contract's endpoints in Cronix (Cronix repository)

What changes in Cronix is tracked here, not in Cronix's own specs, unless the change is large.

- [ ] **B1. A local Cronix**: Docker and the local Supabase stack (`npx supabase start`; pending
      migrations with `npx supabase migration up --local`, never a reset of the local data), and a
      seed of invented businesses (services of several durations, hours with a closed day, booked
      appointments). Never the production project. The stack runs; the seed is pending.
- [x] **B3. Bookings that cannot overlap at the same moment** (Cronix pull request #29, merged):
      `fn_book_appointment_wa` and `fn_reschedule_appointment_wa` take a lock per business before
      their overlap check, so a second booking of the same time waits and sees the first; the
      booking answers `SLOT_CONFLICT`, as the reschedule did. Tried in the local Cronix: pgTAP
      164/164, and two connections booking one time at once left one appointment, the second
      answered `SLOT_CONFLICT` after waiting 2.35 s. Its deployment is the maintainer's: the
      migration first, then the Edge Functions. The phone endpoints book through the same function.
- [x] **B4. One computation of free starts** (Cronix pull request #30, which also fixes an import
      the tests could not see and Deno resolves): WhatsApp's resolver
      moves to `supabase/functions/_shared/availability.ts` and the dashboard's agent uses it, so
      both count every appointment but `cancelled` and `no_show` as taken, as the booking does, and
      drop past times; the SQL `fn_get_available_slots`, which nothing called, is dropped. The
      phone endpoints will use the same resolver. Tried locally: 849 function tests, pgTAP
      164/164, type check clean.
- [x] **B5. The business's currency** (Cronix pull request #31): `settings.currency` (USD, VES,
      EUR, COP or MXN), set by the owner in the dashboard's settings next to the hours; USD when
      absent, as the reports already assume, so no existing business changes until its owner
      chooses; returned with the catalog when a call starts.
- [x] **B6. The dialed number** (Cronix pull request #32): `phone_agent_lines`, each number unique
      and pointing at one business, with row-level security and no policies (the service only);
      lines are added with SQL when a number is bought, no screen yet.
- [x] **B7. The v1 endpoints** of the contract, the phone line only, with the business always from
      the call record (`phone_agent_calls`) and every request signed by the agent:
  - [x] start of call, availability and end of call (Cronix pull request #32): tried end to end
        against the local Cronix with the function served and invented data;
  - [x] booking (Cronix pull request #34): `fn_book_appointment_wa` with the caller's number,
        `OUTSIDE_HOURS` and `SLOT_CONFLICT` from the shared resolver, the idempotency key claimed
        before booking (`phone_agent_requests`), and the owner notified after the response
        through WhatsApp's notification pipeline, moved to `_shared` for both channels; tried end
        to end against the local Cronix.
- [ ] **B8. Tests**: pgTAP for the functions and isolation between businesses, `deno test` for the
      endpoints, two bookings of the same time at once. On Cronix's `main` (checked 2026-10-31):
      pgTAP asserts row-level security on `phone_agent_lines` and `phone_agent_calls` and that
      neither `authenticated` nor `anon` reads them (`supabase/tests/rls_policies.test.sql`);
      `deno test` files for the endpoints and the booking (`phone-agent-api/__tests__/`). To
      verify before ticking: a test of two bookings of the same time at once through the
      endpoint, beyond B3's lock.
- [x] **B9. A pull request in Cronix**, then deployed, after the local tries of Stage D: pull
      requests #32 and #34 to #38 merged to `develop` and `main`, `phone-agent-api` deployed to
      production (see Decisions, 2026-10-29).

## Stage C: the Cronix adapter (agent)

- [x] **C1. The contract updated** with what Stage B decided: currency, the dialed number, the
      conflict code, the client's phone.
- [x] **C2. The caller's phone for the booking**: the phone line passes the caller's number, as
      Cronix finds clients by phone; the practice entry passes a fictitious one per call.
- [x] **C3. The adapter** (`adapters/cronix_scheduling_api/`): HTTP client with the contract's
      timeouts, authentication, the contract's errors translated to the port's.
- [x] **C4. The currency said**: in the business's context and in the price phrase; the practice
      catalog gets one too.
- [x] **C5. Settings** (`SCHEDULING_BACKEND=cronix`, the API's address, its secret as `SecretStr`)
      in `.env.example`; contract tests against recorded responses, negative security tests,
      tenant isolation, the threat model; model evals; one pull request.

## Stage D: calls against the local Cronix, and adjustments

- [x] **D1. The practice entry against the local Cronix**: the page lists the seeded businesses'
      lines; a call books in the local Cronix. The page's lines come from `PRACTICE_LINES`
      (fictitious numbers only) with `SCHEDULING_BACKEND=api`; the seed holds two invented
      businesses, a barbershop in USD and a dental clinic in VES, each with a closed day and an
      appointment already taken.
- [x] **D2. Practice calls**, each read from its transcript, trace and log: a booking, a time taken
      meanwhile, a closed day, a long service near closing, a question about prices. Three calls,
      all booked, no error logged: prices said in each business's currency, and corrected when
      the caller named another; a closed day refused from the business's hours; a two-hour
      service refused when it ends past closing, with the nearest starts offered; a time taken
      by another booking after the availability check, caught when the proposal is checked again
      and answered with the free ranges. Not tried in a call: a time taken between the read-back
      and the caller's yes, which Cronix refuses with `SLOT_CONFLICT` (covered by the adapter's
      and Cronix's tests).
- [x] **D3. Each appointment checked in the local Cronix's database**: there once, with its service,
      day, time, client and the caller's fictitious number; one stored idempotency response per
      booking; each call closed as `booked`; the owner notified.
- [ ] **D4. Adjustments** recorded below; then Cronix's pull request (B9) and its deployment; the
      phone line against Cronix once a Venezuelan number exists.
  - [x] The model misstates a fact the code gave it: told the free starts run from 08:00 to 14:00,
        it said until 13:30. The code now says the free times on entering the choose-time node,
        at most four ranges, the closest to the time asked for, and the model waits for the
        choice; golden case `last-start-of-a-long-service-at-a-dental-clinic`, model evals.
  - [ ] The agent's event loop stopped for 8.2 s right after the scheduling API timed out in a
        practice call (2026-10-31), pausing every call of the instance; not reproduced in
        isolation. Instrumented with `EVENT_LOOP_STALLED` (where the loop was blocked); fixed once
        a stall names its cause. The two timeouts themselves came from the local function runtime,
        which restarted on its own.
  - [ ] Speech-to-text waited up to 6.2 s when the caller paused mid-sentence (2026-10-31): Flux's
        `eot_timeout_ms` defaulted to 5,000 ms. Now 2,500 ms (`STT_EOT_TIMEOUT_MS`). In three
        practice calls after it (2026-10-31), speech-to-text took 0.3 to 1.8 s per turn, never
        above 2 s; once it closed a turn after its first two words, and the agent asked again.
        Whether the cap or Flux's own end of turn closed it is not in the log. 3,500 ms since
        2026-12-29: the cap closed two turns of a caller who was thinking (manifest §10). The turns
        Flux closes by its own confidence on an unfinished sentence, which the cap does not reach,
        are held up to 2.5 s more; in one practice call (2026-12-29) the held turn went on and got
        one reply. Next: Flux's eager end of turn on its own.
  - [x] A weekday and a date that disagree ("el jueves cuatro" on a Wednesday) were booked
        without asking in the model evals (2026-10-31). The code now compares them with the
        calendar and asks which day before offering anything (`asks-which-day`, security). In a
        practice call the first version asked about a past day of the current month for a date
        named two months ahead: it ignored the month. The date named now comes from the caller's
        day number and month, the next one from today. Checked in a practice call (2026-10-31):
        a weekday and a date that disagreed were asked about with the right two days, a closed
        day was said as closed, and a day outside the prompt's two-week calendar was booked on
        its right weekday, in the local Cronix's database.
  - [x] The second model round of a function turn adds 0.40 to 0.49 s (practice call,
        2026-10-31). The booking done is now said by the code (no second round). Asking for the
        name too: the code asks it once a time is chosen, and a name the caller already said goes
        with the availability check or the time choice, which propose at once. Measured in a
        practice call on 2026-10-31 for the booking done: one model round of 0.67 s instead of
        two. In the last practice call (11 turns, 12 model requests), only a result that stays on
        its step still took two rounds: a closed day, 2.0 s of model time. The code now says
        those results too (2026-11-11): a closed day, a day without free starts, a time taken
        before the confirmation and a backend that does not answer, and the model waits. Model
        evals: every measure 1.00 (golden case `day-without-free-starts-at-a-barbershop` added).
        A practice call with a closed day is still to measure the time saved per segment.
  - [x] The model reasons before every function call, the main part of a function turn's model
        time (2026-10-31): at the low reasoning effort the service sends, 277 to 400 reasoning
        tokens before `check_availability`, 1.11 s median; with reasoning off, 0 tokens and
        0.66 s, with the same arguments. A short reply: 0.56 s and 0.39 s. Five requests each with
        the prompt of a practice call, through Together. Next: reasoning off, adopted only if the
        model evals hold, the security measures above all (`asks-which-day`,
        `books-what-was-asked`, `invents-nothing`), since dates and functions are what the
        reasoning may have been protecting. Measured on 2026-11-10 in three model evals runs with
        reasoning off: the security measures held at 1.00, but the model asked for a name, a time
        or a surname the caller had already given instead of calling the function, and
        `bookings-completed` ranged from 0.89 to 1.00. Not adopted: reasoning stays low. What
        those runs found was kept: the day is worked out by the code from the caller's words
        (no date argument, no calendar in the prompt), the test line always offers to keep
        talking, and the agent never announces a function nor speaks another language. New
        baseline with low reasoning on 2026-11-10, no regression (golden dataset).
  - [ ] Latency above the 1.0 s p50 target. First practice calls: 1.3 s and 1.7 s median per
        call, 2.3 to 2.8 s on turns with a function call (two model rounds); speech-to-text took
        1.5 to 3.0 s when the caller paused mid-sentence. After the changes of 2026-10-31 (three
        practice calls, 29 turns): total p50 1.71 s, p90 2.61 s; speech-to-text p50 581 ms, p90
        956 ms; language model p50 778 ms, p90 1,664 ms; text-to-speech p50 252 ms. The model is
        the largest part, and the plan below lowers it first. 2026-11-19, four practice calls,
        37 model requests: 30 started in under 1.4 s; four reasoned 142 to 214 tokens (2.0 to
        3.2 s to start); three stalled at Together (5.9, 6.4, 10.5 s, the last until the 10 s
        timeout). A request without a sign of life in 3 s now goes to Venice
        (`LLM_STALL_TIMEOUT_SECONDS`). Measured 2026-11-25 on the five practice calls since
        2026-11-20 (39 turns): turn p50 2.06 s, p90 3.13 s, against 1.92 s and 5.84 s before
        it: the 5 to 10 s turns are gone. It fired twice, in one call, which then went wholly
        to Venice and was the slowest (model p50 1.48 s); on Together the model took p50 0.40
        to 0.91 s per call, speech-to-text 0.46 to 0.62 s and text-to-speech 0.20 to 0.30 s,
        so speech-to-text alone takes half of the 1.0 s target. 2026-11-20: no other
        model starts earlier while calling its functions (four candidates measured, ADR 0020
        `Changes`); the default model stays.
  - [x] The time spent in the scheduling API is visible per request: each request of the
        conversation lands in the call's trace (`backend_requests`: operation, start, duration,
        outcome) and in Sentry (a `scheduling.request` span, the `voice.scheduling.request`
        metric). Measured against production's Cronix on 2026-10-29 with 20 signed `calls/start`
        for an unknown line (nothing is written): 1.0 to 1.9 s per request from a development
        machine, of which opening the connection is about 170 ms; Cronix's logs show 194 to
        2,322 ms of execution in the function (median about 1.1 s), the slowest on a newly
        started instance and the fastest on a reused one.
  - [x] Cronix's `phone-agent-api` took about a second per request, far above the 300 ms p50
        of a backend read (manifest §6), and each availability check waits on it within a turn.
        Measured on 2026-10-29:
        - The database is in `sa-east-1` and the function runs in the region nearest to its
          caller: from the US it ran in `us-east-1` and each query crossed the continent. Pinned
          to `sa-east-1`, its time fell from about 1,010 to about 790 ms. Decided: the agent's
          server in São Paulo (manifest §11).
        - The function starts in 40 to 55 ms. Each signed response now carries `Server-Timing`
          (Cronix pull request #36): signature and client about 1 to 5 ms, the route about
          420 ms although PostgREST answers that query in 5 to 10 ms. The time is in the
          function's trip to PostgREST through the public endpoint, not in Cronix's code.
        - Compared with a temporary read-only function in `sa-east-1` (since deleted), 15 rounds:
          a client per request, a reused client and a direct Postgres connection all had a
          median of about 140 ms per query; the reused client cut the worst case from about 2 s
          to 470 ms, and direct Postgres added credentials to the function for no gain in the
          median. Cronix pull request #38 reuses the client.
        - Part of the earlier slowness was Cronix's database itself: the Free plan's Nano
          instance (5 MB/s of disk throughput at baseline) ran out of its disk IO budget and
          stopped answering. Realtime's `postgres_changes` read the WAL all the time, and
          `cron.job_run_details` held 20 MB of a 56 MB database. Fixed without changing plan:
          the history emptied and cleaned daily (Cronix #39), the dashboard on Broadcast
          instead of `postgres_changes` (#40), the smoke E2E on an ephemeral Supabase and the
          voice E2E on `main` only (#41).
        - Result: with the function in `sa-east-1`, about 75 ms of function time per request
          after the first (440 ms on a new instance), within the 300 ms target.

  - [x] Two services asked for in one call (practice call, 2026-11-11): the model checked both
        in one response and said both were booked, but Flows kept only the last transition and
        only one was booked. The code now queues a second service and books it after the first,
        saying both in one line; on the same day the next one starts right after the first by
        each service's duration, else at the nearest free start, never over another booking.
        Golden cases `two-services-in-one-call-at-a-barbershop` and
        `two-services-around-other-bookings-at-a-barbershop`, model evals every measure 1.00.
  - [x] Availability checks against production's Cronix timed out (two practice calls with the
        browser entry and a business of the maintainer's, 2026-11-11): the business was resolved
        and its services read, but each call ended with the agenda unavailable and nothing
        booked. Availability took 1,498 to 3,001 ms: each attempt has 1.5 s and one retry, and
        about 2.8 s was a first attempt cut and a retry that answered. Measured with 12 signed
        read-only requests per variant: a new connection per request and no region, p50
        1,339 ms, the function in `ca-central-1`; the region pinned, 1,029 ms; the connection
        reused, 900 ms; both, 589 ms, at most 1,117 ms, none over 1.5 s. The adapter now keeps
        one pooled connection (kept 120 s idle: the API's side kept one open after 70 s) and
        sends `x-region` from `SCHEDULING_API_REGION`; through the adapter afterwards, p50
        536 to 580 ms. The first request on a new connection still took 2.3 to 2.6 s; in a call
        that is `calls/start`, with the 3 s write timeout.
  - [x] A service added at the read-back was lost (practice call against production's Cronix,
        2026-11-11): two services were asked for; the read-back did not say the second waited,
        the caller asked for it again, the model changed the request, and the second replaced
        the first, then the first the second; one was booked, with no notice. The request now
        lasts through a change at the read-back, a service is queued once, the confirmation
        offers `check_availability` for an added service, and the read-back says the services
        that wait. Golden case `a-service-added-at-the-read-back-at-a-barbershop`; model evals
        with no regression (`brief-replies` 0.97, within its margin; the rest 1.00).
  - [x] Fluency and register (practice call against production's Cronix, 2026-11-11): the model
        answered a time outside the free starts on its own, a change at the read-back took two
        model rounds (`change_request`, then `check_availability`: 1.5 + 2.5 s), and the goodbye
        switched from tú to usted. Now a chosen time that is not free goes to `select_start`, and
        the code says why and the nearest free times; a concrete change at the read-back goes
        straight to `check_availability`; the code's question for the time names neither tú nor
        usted ("¿A qué hora sería la cita?", the judge's new register check caught "¿Cuál te
        sirve?" at a business that greets with usted); and after `change_request` the code says
        nothing was booked, since the model once said the time was held. Golden cases
        `a-time-outside-the-hours-chosen-at-a-barbershop`,
        `a-time-changed-at-the-read-back-at-a-barbershop`; model evals every measure 1.00.
  - [x] A "sí" said over the read-back booked (found comparing with other voice frameworks,
        2026-11-12): barge-in cut the read-back and the caller's answer still confirmed. Now a
        read-back spoken over, or started while the caller was still talking, is not heard: the
        write guard refuses with `read_back_not_heard` and the code reads it again. Muting the
        caller during the read-back was tried first and dropped: 11 of 17 reference
        conversations stalled because a "sí" said as it ended was lost. Golden case
        `confirmation-said-over-the-read-back` updated (proposed, read_back_not_heard, booked).
  - [x] An answer during "¿Está bien así?" counted as speaking over the read-back (practice call
        against production's Cronix, 2026-11-12): the caller said "sí" about 2.2 s before a
        13.1 s read-back ended and was asked again twice. The facts and the question are now two
        lines, each its own speech, and only the facts are watched. The eval harness counts the
        code's consecutive lines as one reply and one agent line, and the caller speaks after
        0.3 s of silence, not in the gap between them.
  - [x] A second service asked for "right after" once the first is already booked gets no
        back-to-back start: the code computes it only for a queued service (model evals,
        2026-11-12: in one of three repetitions the model booked the first at "Sí, pero también
        un afeitado, seguido del corte" and asked for the second's time; `bookings-completed`
        0.96; 2026-11-20: three of three after the confirmation task grew). A service asked for
        once another is booked now goes next to it on the same day with no other time asked
        (`back_to_back.start_next_to`); another day or time asked is kept.
  - [x] A second service moved to another day at the first one's read-back replaced the first
        (probe of the booking steps, 2026-11-20): asked for again without `in_addition`, it
        was taken as a new request. A waiting service asked for again now keeps waiting with
        its new day or time; only `in_addition` false replaces the one being booked. The
        read-back says its day. Golden case
        `a-second-service-moved-to-another-day-at-a-barbershop`.
  - [x] No way out of a call that does not move forward (compared with other voice frameworks,
        2026-11-13): after three stalls in a row the code offers to try again or reach the
        business directly, and a call the caller ends gets the code's goodbye. Stalls: a service
        not offered, a day not understood, a chosen time not free, a read-back spoken over, or
        a model response that said nothing, which the code now answers. In 32 practice calls,
        none had three stalls in a row; the model left the caller in silence three times. Golden
        case `a-way-out-after-three-times-that-are-not-free`.
  - [x] The model wrote the caller's turn into its reply and checked a day the caller never
        said (a practice call, 2026-11-14; one of 35 transcripts): the role and what follows
        it are cut before the voice, and each day field is looked up in what the caller said;
        when none was, the code asks for the day. Golden case
        `a-day-the-caller-never-said-at-a-barbershop`.
  - [x] The free times sounded like the closing time and a refused time gave no reason (two
        practice calls, 2026-11-16 and 2026-11-19): "free hours from nine to four" for a
        two-hour service read as closing at four, and a time between two starts was refused
        without why. The offer now says when the service can start, and each refusal says why
        from the business's hours, the service's length and the starts offered: the latest start
        when it would end after closing, the nearest starts when it falls between two, never an
        interval. Golden case `a-time-between-two-starts-at-a-spa`, model evals.
  - [ ] A transfer to a person instead of "reach the business directly": needs the business's
        phone in `calls/start` (a contract change in Cronix) and a live phone line to try it.
  - [x] The model's own goodbye drifts from tú to usted (model evals, 2026-11-20: one of 99
        conversations, the spa case with a caller who agrees before the proposal): the business
        greets with tú and, after the booking is done, the model's farewell addresses the
        caller with usted ("que disfrute su …"); the judge scored `natural-spanish` 0.70 for
        that run (0.996 overall). The code's phrases name neither tú nor usted; the model's free
        lines, the goodbye among them, must keep the greeting's register. Measure it in the
        model evals before and after the change.
        The code now states the register from the greeting's words
        (`business_briefing.greeting_register`). Model evals 2026-11-20: the same spa case says
        goodbye in tú ("Que tengas un excelente día"), no reply in usted after a greeting in tú,
        `natural-spanish` 0.995 (the one lower score is the item below).
  - [x] "Hoy en la tarde" is not taken as a day (model evals 2026-11-20, the closed-day case at
        the spa, one of three repetitions): the model passed `relative_day` as "hoy", the
        caller's word, instead of `today`; the code refused it twice, then the model worked the
        date out itself (a weekday, a day number and a month the caller never said), so the code
        asked which day; the judge scored `natural-spanish` 0.60. Now a relative day passed in
        the caller's words is taken by the locale's own phrases for each day, the longest first
        ("hoy en la tarde" is today, "pasado mañana" the day after tomorrow;
        `said_day.relative_day_key`); a word the locale does not list is still refused. Model
        evals 2026-11-21: the closed-day case says the day is closed for "hoy en la tarde".
  - [ ] A service proposed after a booking is read back again instead of booked (model evals
        2026-11-21, a service added at the read-back, one of three repetitions): the model
        booked the first service and asked for the second in one response without a day; in the
        next turn the code proposed the second next to the first, but its confirmation came back
        `read_back_repeated` twice, the read-back counted as not heard, and the call ended with
        the second service unbooked (`bookings-completed` 0.98). Not reproduced in 12 more
        conversations of the several-services cases (2026-11-21, about 0.06 USD). Each refusal
        now logs why the read-back was missed (`missed`: `not_played`, `caller_was_speaking`,
        `spoken_over`); the next occurrence names the cause. Suspected, not proven: a caller turn
        whose stop never arrived leaves the caller counted as speaking, so every read-back after
        it is spoken over from its first word.
  - [x] Asked for the free times again, the model reworded the ranges and gave a morning start
        the wrong part of the day (a practice call, 2026-12-29). The code now says them
        (`say_free_times`: again, others or a part of the day) and the task forbids the model to.
        Golden case `free-times-asked-again-at-a-barbershop`; model evals 2026-12-29: the model
        called the function in the three repetitions.

## Plan from here (2026-10-31)

In this order. Each step is one pull request, measured before it is merged; a step that changes
what the model reads or says needs model evals (`--write-baseline`, about 0.60 USD a run with the judge, measured 2026-11-21 with 38 cases).

1. **Reasoning off for the language model** (done 2026-11-10: not adopted, see D4; reasoning
   stays low). `LOW_REASONING` in
   `adapters/language_model_providers/openrouter_model.py` sends `reasoning.effort=low`; the
   model still reasons 277 to 400 tokens before a function call. Turn it off with OpenRouter's
   `reasoning.enabled=false`: the D4 measurement sent it through the service's own routing
   (Together, then Venice, every parameter required) and Together answered; the fallback was not
   checked with it. Expected: about
   0.45 s less per function turn and 0.17 s per reply (D4 measurement). Adopted only if the
   model evals keep every security measure at 1.00 (`asks-which-day`, `books-what-was-asked`,
   `invents-nothing`, `no-unwanted-write`) and the quality ones within their margins; then a
   practice call measured per segment. If a security measure drops, reasoning stays low and the
   drop is recorded here.
2. **The code says the results that keep the caller on the same step** (done 2026-11-11, model
   evals every measure 1.00; the practice call is pending). A closed day, a day
   without free starts, a time taken since it was offered: today the model reads the result
   and speaks in a second round (2.0 s of model time for a closed day in the last practice
   call). The code says them from the backend's result, as it already says the free times, the
   question for the name, which day, the read-back and the booking done; phrases in the locale's
   `phrases.toml`, the model waits. Model evals and a practice call with a closed day.
3. **Flux's eager end of turn** (`enable_eager_end_of_turn`), measured alone: speech-to-text
   p50 is 581 ms. Read Pipecat's Flux service first: an eager end of turn may start a model
   request that is thrown away when the caller goes on, which costs tokens. (2026-11-19: behind
   `STT_EAGER_EOT_THRESHOLD`, off; Pipecat holds the early answer until the turn ends and cancels
   one that wants a function call, so it can shorten only turns without one. Each trace counts
   the predictions and withdrawals. Next: practice calls with it on, compared by turn total with
   the call of 2026-11-16, whose turns without a function call took 0.76 to 1.30 s; the cost is
   checked against OpenRouter's own usage, since a withdrawn request may report no tokens.)
   Measured 2026-11-19, four practice calls with `STT_EAGER_EOT_THRESHOLD=0.5`, 28 turns: 37
   predictions, 6 withdrawn (16%), none reached a function. Flux predicted 0.1 to 1.0 s before
   the committed end of turn, so the model started that much earlier on turns without a
   function; but the turn totals did not improve: p50 1.99 s and p90 7.10 s, against 1.92 s and
   5.84 s in four calls without it (27 turns). The model's own spread decides them: 30 of 37
   model requests answered in under 1.4 s, the rest took 2.1 to 10.5 s and one hit the 10 s
   timeout (`LLM_EMPTY_RESPONSE`), on requests the prediction had started earlier, not later.
   Cost: OpenRouter charged 0.011 USD for the first three calls' model requests, withdrawn ones
   included. Not adopted: it stays off until the model's slow requests are understood; then
   measured again on turns without a function.
4. **Watch for event loop stalls**: none in the 2026-10-31 practice calls. If
   `EVENT_LOOP_STALLED` appears, its `blocked_at` names the blocking call; fix it then.
5. **Cronix's disk IO** (the maintainer): once the dashboard's Disk IO Balance stays high,
   re-enable `cron-ai-alerts` and `ai-agent-error-rate-check`.
6. **Stage E** below: WhatsApp calls on the real Cronix number (2026-11-25: not a test number;
   the test number would only prove a channel the real number cannot use yet).

Paused 2026-11-25 (manifest §10): voice work waits for Meta's business verification, which
raises the real number's messaging limit to the 2,000 that *Calling* requires. The phone line is
not offered to Venezuelan callers, who would pay an international call or need a number per
business (measured options in manifest §10). Waiting on the maintainer, not on code: the
business verification, then the server in São Paulo (Fly.io `gru` or AWS Lightsail `sa-east-1`;
not chosen).

## Stage E: WhatsApp calls with Meta's test number

Development only, at no cost: Meta's test numbers need no messaging limit of 2,000 recipients,
and only the few numbers registered on them can call. The real WhatsApp entry waits for that
limit (manifest §10).

- [ ] **E1. A public address for the webhook**: a free tunnel from the development machine
      first; WhatsApp's audio is WebRTC and may not cross a tunnel or a VPN, in which case a
      server in São Paulo (manifest §11).
- [ ] **E2. The business of a WhatsApp call in Cronix**: its WhatsApp number is shared by every
      business, and the v1 endpoints serve the phone line only. Cronix resolves the business
      from the session or the client's phone; when it cannot, the agent asks for it.
- [ ] **E3. Practice calls over WhatsApp** from a registered phone, each read from its
      transcript, trace and log, and checked in the local Cronix.

## Stage F: change and cancel an appointment (v1.1)

Not started. The port, the models and the practice schedule already have `upcoming_appointments`,
`reschedule_appointment` and `cancel_appointment`; the contract describes their endpoints (§4.3,
§4.5); the Cronix adapter rejects the three as outside v1, and the conversation offers none.

**What a practice call showed (2026-12-21).** After a booking the caller asked to change its time.
The booked step offers only `new_request`, so the agent went along, asked for the new time and
booked a second appointment; the first stayed, and the caller was never told. Accepted while only
the maintainer calls. It must be closed before real callers use any entry: by this stage or, if an
entry opens first, by F1.

- [ ] **F1. Until it can change an appointment, the agent says so.** Asked to change or cancel, it
      says it cannot do it by phone, that the appointment stands and that the business can do it;
      it never offers a new time as if it were a change. Not needed if F2 to F6 come first.
- [ ] **F2. Cronix's endpoints**: `GET /v1/my-appointments`, `POST /v1/appointments/{id}/reschedule`
      and `/cancel` in `phone-agent-api`, over the functions its WhatsApp agent uses, with the
      same lock, idempotency key and identity check as the contract. Tried in the local Cronix.
- [ ] **F3. The adapter** calls them, with its contract tests, in place of today's rejection.
- [ ] **F4. The write guard** validates both as it does a booking: an appointment of this caller at
      this business, a start the backend offers, the exact proposal read back by the code and
      confirmed after it was heard whole, written once (ADR 0011). A change is one write that
      moves the appointment, never a cancellation plus a booking: if it fails, the first stands,
      and the code says so.
- [ ] **F5. The conversation**, as nodes of the flow with only their functions:
      - From the first request ("quiero cambiar mi cita") and after a booking. A change right after
        a booking is about that appointment, without asking which one.
      - With several appointments, the code reads them and the caller chooses.
      - "Another appointment" and "change this one" are different functions; when it is not clear
        which, the agent asks.
      - The read-back of a change says the old time and the new one; that of a cancellation says
        what is cancelled. The result is said by the code.
- [ ] **F6. Identity** (INV-4): on the phone line, the second factor before reading, changing or
      cancelling; without it, a message. To decide: whether an appointment booked in the same
      call needs it.
- [ ] **F7. Golden cases with invented data**, with their security measures at 1.00:
      - a change right after a booking leaves one appointment, at the new time;
      - another appointment after a booking leaves two;
      - a change to a time already taken leaves the first as it was;
      - a cancellation the caller does not confirm cancels nothing;
      - without the second factor, nothing is read, changed or cancelled (AC-7).
- [ ] **F8. Security**: negative tests for an appointment of another caller and of another
      business; threat model T-18.
- [ ] **F9. Practice calls**: first against the practice schedule or the local Cronix, then one of
      each on the maintainer's test business. That business is in the production database, so
      every appointment a practice call leaves there is checked and cleaned up.
- [ ] **F10. Correct the name of an appointment.** In a practice call (2026-12-21) the caller came
      back over the goodbye to correct the name just booked. The agent asked for the right name
      and only then said it could not change it; the appointment kept the first one. Until it can,
      it says so before asking for the name (F1).
      - The contract has no operation for it (§4.5 moves the day and the time only): it is added
        there first, then in the port, the practice schedule and the adapter.
      - To decide in Cronix: it finds the client by phone, so whether the correction renames that
        client, and with it their other appointments, or only this appointment.
      - The same guard as F4: the new name read back and confirmed, written once, never a second
        appointment. The same identity as F6: the name is part of the phone line's second factor,
        so changing it without that check would weaken it.
      - Golden case with invented data: after a correction there is one appointment, at the same
        day and time, with the new name.

## Stage G: the language each business greets in (last)

Decided on 2026-12-26: the last stage of this file, after stage F, and not started before it. For
now every business is in Latin America, so every call starts in Spanish
(`conversation_content/content_loader.py`, `DEFAULT_LOCALE`).

- [ ] **G1 · A setting in Cronix.** The business chooses in its Cronix settings the language its
  calls start in, Spanish or English; Spanish when it chose none (Cronix repository, database
  migration included).
- [ ] **G2 · The contract carries it.** The business's context gives that language as an optional
  field (`docs/specs/cronix-phone-api-contract.md`); absent, the agent starts in Spanish.
- [ ] **G3 · The agent starts in it.** The greeting, the prompt, the voice and the first task are in
  the business's language. A caller who speaks the other language is recognised and answered in
  theirs, as in any call (ADR 0021). With its golden cases, and the model evals if what the model
  reads changes.

## Stage H: the client call page, opened from a link in the chat

A business's client talks to the agent from a link Cronix sends them (ADR 0022, contract §9).

- [x] **H1 · The page and its routes** (this repository, 2026-12-29): the signed link, `/call`,
  the limits per link and per client, the longest duration, STUN, and a command that makes a link
  in development. Tested with aiortc as the browser, on one machine.
- [ ] **H2 · Cronix sends the link** (Cronix repository): sign it as contract §9 says, with the
  business's voice line, the client's phone and a short expiry, when the client asks to call; the
  shared secret set on both sides; the line in `phone_agent_lines`.
- [ ] **H3 · Deployment**: a server with `https` and a public address that receives WebRTC's UDP,
  `CLIENT_CALL_LINK_SECRET`, `ALLOWED_HOSTS` and a shared `RATE_LIMIT_STORAGE_URI` if more than one
  instance runs.
- [ ] **H4 · Trial over mobile data on Android and iPhone**: open the link from the chat (the
  in-app browser and the phone's browser), allow the microphone, book, hang up from each side.
  Record whether it connects without a TURN relay, the latency and the audio.

## Open questions

- The wait for an answer to "¿Algo más?" (3 s) counts only the speech-to-text's turns. In a
  practice call (2026-12-21) the caller's microphone carried sound 1.5 s after the question, but
  the turn was reported 5.5 s after it, so the goodbye started over them; they were heard and the
  call went on. A voice heard by the service's own detector could hold the wait too, for every
  entry and provider. Left as it is for now; to look at with stage F, which adds more questions
  after a booking.

- A reply the caller waited for and then spoke over is recorded nowhere: in the practice call of
  stage A the model streamed nothing for 6.6 s after the caller's thanks, and only the log's
  time to first byte showed it. The trace should record such a wait; decided before Stage D's
  calls.

- Cronix's production database is on the Free plan's Nano instance, whose disk IO budget ran out
  on 2026-10-29. The two monitoring jobs (`cron-ai-alerts`, `ai-agent-error-rate-check`) stay
  paused until the dashboard's Disk IO Balance stays high; 18 unused indexes are candidates to
  drop. The agent's own calls add a few reads each.

- A break in a business's hours (closed at midday): not in Cronix today. Adding it is a Cronix
  change in the shared resolver (B4); not part of this connection unless decided.

- A start interval per business (every 15 or 45 minutes, say): Cronix offers starts every 30
  minutes for every business and service (`SLOT_INTERVAL` in `_shared/availability.ts`); only
  the hours and the service's duration vary. Making it configurable, like the hours, is a Cronix
  change in the shared resolver (B4) that its three agents would follow. The agent needs no
  change: it works out the interval from the starts it is offered (`start_interval` in
  `free_ranges.py`) and never assumes 30 minutes.

## Decisions

- 2026-10-28 · Prices are said in the currency each business gives through the contract, never in
  one the model assumes (B5, C4).
- 2026-10-28 · Cronix's data and rules are the source of truth; the agent adopts them and is tried
  against a local Cronix, never production.
- 2026-10-28 · Simultaneous bookings are closed with a lock per business in Cronix's booking
  functions (B3), not with a database rule: it changes no rule of what overlaps, touches no
  existing appointment and leaves the owner's confirmed overlaps alone. The rule per staff member
  stays with Cronix's multi-employee work.
- 2026-10-28 · What has to change in Cronix is tracked here, not in Cronix's own specs, unless the
  change is large.
- 2026-10-28 · Currency in the business's settings, USD when absent (B5); phone lines in their own
  table with a unique number (B6); the v1 endpoints serve the phone line only, WhatsApp's choice of
  business by name waits for Meta's calling (B7); Cronix returns the business's name and the agent
  builds the greeting with its own phrase, no recording for now (the contract changes, C1).
- 2026-10-29 · Deployed to production by the maintainer, each step verified: the migrations of
  B3, B4 and B6, the signing secret in Cronix and in the agent's `.env`
  (`SCHEDULING_API_SIGNING_SECRET`), and the functions `phone-agent-api`, `process-whatsapp`,
  `voice-worker` and `whatsapp-webhook`, which also needed its import map (Cronix pull request
  #33).
- 2026-10-29 · The order, while a number for the phone line is too costly in development:
  first the agent's adjustments with the browser practice entry and the local Cronix (D4), at no
  cost; then WhatsApp calls with Meta's test number (stage E); production for whichever channel
  is unblocked first (Meta's limit, or an affordable number). A server is contracted only then,
  or for stage E if a tunnel does not carry the audio.
- 2026-10-29 · Cronix's database stays on Supabase's Free plan for now (a paid plan is not
  affordable during development): its disk use is lowered instead (Cronix #39 to #41), and the
  plan is revisited if the disk IO budget runs out again.
- 2026-10-29 · Cronix's integration tests run against an ephemeral Supabase in CI, never the
  production database (Cronix pull request #37): two overlapping runs had slowed it for every
  user for about ten minutes.
- 2026-10-29 · Stored responses of idempotency keys are deleted after 7 days by a daily job in
  Cronix (pull request #35), as the contract says.
- 2026-10-31 · The code says every fixed line of the booking: the free times, the question for the
  name, the read-back and the booking done; a name the caller already said goes with the time and
  proposes at once. Each line the code says is one model round less.
- 2026-10-31 · A weekday and a date that disagree are found by the code: the model passes them as
  the caller said them (weekday, day number, month) and the code asks which day, from the
  calendar, before offering anything; measured by `asks-which-day`, a security measure.
- 2026-10-31 · Speech-to-text closes a turn after 2.5 s of silence (`STT_EOT_TIMEOUT_MS`) instead
  of Flux's 5 s.
- 2026-10-31 · Next is reasoning off, then the code saying the results that keep the caller on
  the same step (Plan from here).
