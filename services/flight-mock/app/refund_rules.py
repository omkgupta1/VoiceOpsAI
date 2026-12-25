"""
What a customer gets back if they cancel.

One function, used both to *tell* the customer (`get_booking`) and to *do* it
(`cancel_booking`), so the agent can never quote a refund the cancellation then
does not make.

The free-cancellation window follows India's DGCA rule for airline refunds (CAR
Section 3, Series M, Part II, Rev. 3, para 3(e), effective 26 March 2026): 48
hours after booking, unless the flight leaves within 7 days of booking
(domestic) or 15 days (international). The DGCA ties that exclusion to tickets
bought on the airline's own website; every booking here counts as one.

The numbers are also stated to customers in `policies/`, and
`tests/test_policies.py` fails if the two ever disagree.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

FREE_CANCELLATION_HOURS = 48
DOMESTIC_MIN_DAYS = 7
INTERNATIONAL_MIN_DAYS = 15

HOME_COUNTRY = "India"


@dataclass(frozen=True, slots=True)
class RefundDecision:
    full_refund: bool
    # REFUNDABLE_FARE | FREE_CANCELLATION_48H | NON_REFUNDABLE_FARE
    reason: str
    # When the 48-hour window closes; None unless it is what earns the refund.
    free_until: datetime | None = None


def is_domestic(origin_country: str | None, destination_country: str | None) -> bool:
    """An airport we have no country for is not assumed domestic: that has the looser rule."""
    return origin_country == HOME_COUNTRY and destination_country == HOME_COUNTRY


def refund_on_cancel(
    *, is_refundable: bool, booked_at: datetime, departure: datetime,
    domestic: bool, now: datetime,
) -> RefundDecision:
    if is_refundable:
        return RefundDecision(True, "REFUNDABLE_FARE")

    free_until = booked_at + timedelta(hours=FREE_CANCELLATION_HOURS)
    notice = timedelta(days=DOMESTIC_MIN_DAYS if domestic else INTERNATIONAL_MIN_DAYS)
    if now <= free_until and departure - booked_at >= notice:
        return RefundDecision(True, "FREE_CANCELLATION_48H", free_until)

    return RefundDecision(False, "NON_REFUNDABLE_FARE")
