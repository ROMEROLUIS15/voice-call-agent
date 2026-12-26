"""The booking prompt of one call: the locale's template filled in with the call's business."""

import re
from datetime import date, time

from voice_call_agent.conversation_content.booking_briefing_content import (
    BookingBriefing,
    Register,
)
from voice_call_agent.conversation_content.content_loader import ConversationContent
from voice_call_agent.conversation_content.spoken_moments import spoken_time
from voice_call_agent.scheduling_backend.scheduling_models import (
    BusinessContext,
    OpeningHours,
    ServiceOffering,
)

_WEEKDAY_FIELDS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def booking_prompt(
    content: ConversationContent, business: BusinessContext, today: date, started_at: time
) -> str:
    """The booking prompt with the business's name, today's date, the time the call started,
    its hours and its services,
    and the register the model keeps, worked out from the business's greeting.

    `today` and `started_at` are in the business's time zone, so "mañana" means the business's
    tomorrow and "en dos horas" counts from its clock.
    """
    briefing = content.booking_briefing
    return content.booking_prompt.format(
        business_name=business.name,
        address=briefing.address.said(greeting_register(briefing, business.greeting)),
        today=_today(briefing, today),
        time=spoken_time(content, started_at),
        opening_hours="; ".join(_opening_hours(briefing, business)),
        services="\n".join(
            f"- {_service(content, service, business.currency)}" for service in business.services
        ),
    )


def greeting_register(briefing: BookingBriefing, greeting: str) -> Register | None:
    """The register the greeting addresses the caller in, when its words show exactly one."""
    words = set(re.findall(r"\w+", greeting.lower()))
    found = [kind for kind, marks in briefing.register_words.items() if words & set(marks)]
    return found[0] if len(found) == 1 else None


def _today(briefing: BookingBriefing, today: date) -> str:
    return briefing.today.format(
        weekday=briefing.weekdays[today.weekday()],
        day=today.day,
        month=briefing.months[today.month - 1],
        year=today.year,
        iso_date=today.isoformat(),
    )


def _opening_hours(briefing: BookingBriefing, business: BusinessContext) -> list[str]:
    lines = []
    for weekday, field in zip(briefing.weekdays, _WEEKDAY_FIELDS, strict=True):
        hours: OpeningHours | None = getattr(business.weekly_hours, field)
        if hours is None:
            lines.append(briefing.closed_day.format(weekday=weekday))
        else:
            lines.append(
                briefing.open_day.format(
                    weekday=weekday, opens=_clock(hours.opens), closes=_clock(hours.closes)
                )
            )
    return lines


def _service(content: ConversationContent, service: ServiceOffering, currency: str) -> str:
    """A service as the prompt lists it, named in the call's language when the business gave
    that name; the id the model passes stays the same in every language."""
    briefing = content.booking_briefing
    name = service.name_in(content.locale)
    line = briefing.service.format(name=name, id=service.id, minutes=service.duration_min)
    # Said, not left out: a service listed without a price reads as a free one (manifest §10).
    if service.price is None:
        line += briefing.no_price
    else:
        # In the business's own currency: a price said in an assumed one is invented.
        said = briefing.currencies.get(currency, currency)
        line += briefing.price.format(price=service.price, currency=said)
    return line


def _clock(moment: time) -> str:
    return moment.strftime("%H:%M")
