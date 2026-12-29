# ADR 0022: A client call page opened from a signed link

*   **Status:** Accepted
*   **Date:** 2026-12-29

## Context
A business's client needs a way to talk to the agent. WhatsApp Calling is built, but Meta's calling permission needs a messaging limit of 2,000 recipients that the number does not have. The scheduling system already talks to each client in its chat, and knows the business and the client's phone. A link sent there needs no permission from Meta and carries both. The browser entry of ADR 0015 shows the engine works over WebRTC, but it is for development: loopback only and without authentication.

## Decision
A second browser entry, for clients, allowed in production (`call_transports/browser_webrtc/`): a page opened from a link signed by the system that sends it.

*   **The link** is `https://<host>/call#<token>`. The token is in the URL's fragment, which the browser does not send to any server, so it reaches no access log or referrer. It is `v1.<payload>.<mac>`: base64url JSON and its HMAC-SHA256 with a shared secret, verified in constant time before the payload is read. It states the link's id, the business's line, the client's number, the business's name (shown only) and an expiry at most 24 hours ahead ([contract §9](../specs/cronix-phone-api-contract.md#9-client-call-link)).
*   **The business and the client come only from the verified token.** No request body can state them. The backend resolves the business from the line, as for a phone-line call.
*   **The identity is not verified** (INV-4): a link can be forwarded. The contract's channel kind is the phone line's.
*   **Spending is bounded:** calls per link id (3 an hour) and per client number (10 a day, keyed by a keyed hash), a longest call of 10 minutes, the instance's call slots and the per-address rate limit.
*   **WebRTC from a phone:** the service and the page gather through STUN servers (`WEBRTC_STUN_URLS`); the page waits at most 3 s for its candidates and the service 45 s for the connection.
*   **The entry is off** unless `CLIENT_CALL_LINK_SECRET` is set, and needs a scheduling backend.

The practice entry is unchanged; both share how a call runs over its peer.

## Alternatives considered
*   **WhatsApp Calling.** Stays built; it is not available to the number today (above).
*   **A token in the query string or path.** Not chosen: it would reach access logs, proxies and history with the client's number in it.
*   **A token stored by the service (an opaque id looked up).** Not chosen: the service stores nothing of its own, and the two systems would need one more endpoint; a signed token lets any instance serve any link.
*   **A single-use link.** Not chosen: it needs shared state, and a client whose call dropped could not call again. The limits bound what a reused or forwarded link can do.
*   **A TURN relay.** Not included: it is one more server to run. Without it, a network that blocks UDP cannot connect.

## Consequences
*   Easier: a client reaches the agent with no phone number, no charge for the call and no permission from a third party.
*   Harder: one more tap than a call from the chat, and the browser asks for the microphone, which an in-app browser may refuse. Links can be forwarded, within the limits above, until they expire.
*   The signed payload is encoded, not encrypted: whoever holds the link can read the number and name in it.
*   Unproven: that clients use it, and that the audio holds on mobile data. A trial on Android and iPhone comes before clients get it (`docs/specs/cronix-connection/tasks.md`, stage H).
