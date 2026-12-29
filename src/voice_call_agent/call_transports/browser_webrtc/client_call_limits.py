"""How many calls a link and a client number may start: every call spends on providers."""

import hashlib
import hmac

from limits import parse
from limits.aio.strategies import MovingWindowRateLimiter

from voice_call_agent.call_transports.browser_webrtc.client_call_link import ClientCallLink
from voice_call_agent.settings.sections import ClientCallSettings


class CallLimitReachedError(Exception):
    """The link or the client's number has no calls left."""


class ClientCallLimits:
    """Counted in the service's limiter, per link id and per caller number."""

    def __init__(self, limiter: MovingWindowRateLimiter, settings: ClientCallSettings) -> None:
        self._limiter = limiter
        self._per_link = parse(settings.link_rate_limit)
        self._per_caller = parse(settings.caller_rate_limit)
        self._key = settings.link_secret.get_secret_value().encode()

    async def allows(self, link: ClientCallLink) -> bool:
        """Count one call of this link; `False` when either limit is used up."""
        if not await self._limiter.hit(self._per_link, "client-call-link", link.id):
            return False
        # Keyed, so a shared store never holds the number nor something to guess it from.
        caller = hmac.new(self._key, link.caller.encode(), hashlib.sha256).hexdigest()
        return await self._limiter.hit(self._per_caller, "client-call-caller", caller)
