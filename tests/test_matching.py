from datetime import UTC, datetime

import pytest

from relay.service import eligible, pickup_code


NOON = int(datetime(2026, 1, 15, 12, tzinfo=UTC).timestamp())
DONATION = dict(starts_at=NOON, ends_at=NOON + 3600, area="central", category="bakery", units=8)


def candidate(account_id, **changes):
    return dict(dict(id=account_id, area="Central", categories="bakery,pantry", max_units=12,
                     available_from=0, available_until=1440, last_offer=None), **changes)


@pytest.mark.parametrize("changes", [
    {"categories": "pantry"}, {"max_units": 7},
    {"available_from": 721}, {"available_until": 779},
])
def test_excludes_ineligible_charities(changes):
    assert not eligible(DONATION, candidate("a", **changes), NOON)


def test_collections_can_start_after_original_opening_if_charity_still_covers_end():
    charity = candidate("a", available_from=750, available_until=780)
    assert eligible(DONATION, charity, NOON + 1800)


def test_pickup_code_binds_to_offer_and_secret():
    code = pickup_code("first-secret", "a")
    assert len(code) == 12 and code == pickup_code("first-secret", "a")
    assert code != pickup_code("other-secret", "a")
    assert code != pickup_code("first-secret", "b")


@pytest.mark.parametrize("opens, closes, expected", [
    (0, 1440, True),
    (720, 1440, False),
    (0, 720, False),
])
def test_pickup_crosses_midnight(opens, closes, expected):
    start = NOON + 11 * 3600 + 59 * 60
    donation = dict(DONATION, starts_at=start, ends_at=start + 120)
    charity = candidate("a", available_from=opens, available_until=closes)
    assert eligible(donation, charity, start) == expected
