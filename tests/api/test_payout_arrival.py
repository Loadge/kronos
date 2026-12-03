"""The day a payout arrived: its rate is the one of that day, not of the week's Sunday.

The rate lookup is stubbed, USD at 1.10 per EUR on Sunday 2026-03-08 and 1.25 on 2026-03-12, and
nothing else has a rate, so a request that read any other day would come back with none.
"""

from __future__ import annotations

import app.services.currencies as currencies
import pytest

from tests.api.payout_setup import body as payout_body

MON = "2026-03-02"
SUNDAY = "2026-03-08"
ARRIVED = "2026-03-12"
RATES = {SUNDAY: 1.10, ARRIVED: 1.25}


@pytest.fixture(autouse=True)
def _rates(monkeypatch):
    asked: list[str] = []

    def rate_for(currency, on):
        asked.append(on.isoformat())
        if currency == "EUR":
            return {"available": True, "per_eur": 1.0, "source": None, "date": on.isoformat()}
        if on.isoformat() not in RATES:
            return {"available": False, "per_eur": None, "error": "no rate that day"}
        return {
            "available": True,
            "per_eur": RATES[on.isoformat()],
            "source": "ECB",
            "date": on.isoformat(),
            "stale": False,
            "error": None,
        }

    monkeypatch.setattr(currencies, "rate_for", rate_for)
    return asked


@pytest.fixture
def usd(client):
    r = client.post(
        "/api/freelance/sources", json={"name": "Studio", "hourly_rate": 95, "currency": "USD"}
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _body(client, source_id, **extra):
    return payout_body(client, source_id, MON, 550.0, **extra)


def _create(client, source_id, **extra) -> dict:
    r = client.post("/api/freelance/payouts", json=_body(client, source_id, **extra))
    assert r.status_code == 201, r.text
    return r.json()


def _update(client, payout_id, source_id, **extra) -> dict:
    r = client.put(f"/api/freelance/payouts/{payout_id}", json=_body(client, source_id, **extra))
    assert r.status_code == 200, r.text
    return r.json()


def _figures(p) -> tuple:
    return p["fx_rate"], p["amount_eur"], p["rate_date"], p["arrived_on"]


class TestAnchorE:
    def test_without_arrived_on_the_sundays_rate_is_used(self, client, usd):
        p = _create(client, usd)
        assert _figures(p) == (1.10, 500.0, SUNDAY, None)

    def test_with_arrived_on_that_days_rate_is_used_and_answered(self, client, usd):
        p = _create(client, usd, arrived_on=ARRIVED)
        assert _figures(p) == (1.25, 440.0, ARRIVED, ARRIVED)
        assert _figures(client.get(f"/api/freelance/payouts/{p['id']}").json()) == _figures(p)

    def test_an_update_that_leaves_it_out_keeps_all_four(self, client, usd):
        p = _create(client, usd, arrived_on=ARRIVED)
        kept = _update(client, p["id"], usd, note="touched")
        assert _figures(kept) == (1.25, 440.0, ARRIVED, ARRIVED)

    def test_an_update_with_null_goes_back_to_the_default_day(self, client, usd):
        p = _create(client, usd, arrived_on=ARRIVED)
        back = _update(client, p["id"], usd, arrived_on=None)
        assert _figures(back) == (1.10, 500.0, SUNDAY, None)

    def test_an_update_with_another_day_reads_the_rate_again(self, client, usd):
        p = _create(client, usd)
        later = _update(client, p["id"], usd, arrived_on=ARRIVED)
        assert _figures(later) == (1.25, 440.0, ARRIVED, ARRIVED)

    def test_the_same_day_again_asks_nobody(self, client, usd, _rates):
        p = _create(client, usd, arrived_on=ARRIVED)
        _rates.clear()
        _update(client, p["id"], usd, arrived_on=ARRIVED)
        assert ARRIVED not in _rates

    def test_a_typed_euro_amount_beats_the_rate_of_any_day(self, client, usd):
        p = _create(client, usd, arrived_on=ARRIVED)
        typed = _update(client, p["id"], usd, arrived_on="2026-03-09", eur_amount=400.0)
        assert (typed["amount_eur"], typed["rate_source"], typed["rate_date"]) == (
            400.0,
            "manual",
            "2026-03-09",
        )
        assert typed["arrived_on"] == "2026-03-09"

    def test_arrived_on_wins_over_paid_on_and_paid_on_alone_still_works(self, client, usd):
        both = _create(client, usd, paid_on=SUNDAY, arrived_on=ARRIVED)
        assert _figures(both) == (1.25, 440.0, ARRIVED, ARRIVED)
        alone = _update(client, both["id"], usd, paid_on=ARRIVED)
        assert _figures(alone) == (1.25, 440.0, ARRIVED, ARRIVED)  # arrived_on still stored, wins
        cleared = _update(client, both["id"], usd, paid_on=SUNDAY, arrived_on=None)
        assert _figures(cleared) == (1.10, 500.0, SUNDAY, None)  # paid_on is never stored

    def test_the_preview_reads_the_same_day_as_the_save(self, client, usd):
        shown = client.post(
            "/api/freelance/payouts/preview", json=_body(client, usd, arrived_on=ARRIVED)
        ).json()
        assert _figures(shown) == (1.25, 440.0, ARRIVED, ARRIVED)
        saved = _create(client, usd, arrived_on=ARRIVED)
        again = client.post(
            "/api/freelance/payouts/preview",
            json=_body(client, usd, payout_id=saved["id"]),
        ).json()
        assert _figures(again) == _figures(saved)  # left out: the stored day, as a save would
        gone = client.post(
            "/api/freelance/payouts/preview",
            json=_body(client, usd, payout_id=saved["id"], arrived_on=None),
        ).json()
        assert _figures(gone) == (1.10, 500.0, SUNDAY, None)
        assert _figures(client.get(f"/api/freelance/payouts/{saved['id']}").json())[3] == ARRIVED

    def test_nothing_else_moves(self, client, usd):
        """The week, the lines and the blocks still follow the blocks' dates."""
        block = {"date": "2026-03-03", "source_id": usd, "hours": 1, "fx_rate": 1.25}
        assert client.post("/api/freelance/blocks", json=block).status_code == 201
        p = _create(client, usd, arrived_on=ARRIVED)
        assert (p["week_start"], p["week_end"], p["blocks"]) == (MON, SUNDAY, 1)
        line = client.get("/api/freelance/blocks").json()[0]
        assert (line["date"], line["payout_id"], line["effective_eur"]) == (
            "2026-03-03",
            p["id"],
            440.0,
        )
