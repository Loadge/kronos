"""Where the year's freelance money goes: what came in, what is held for the tax office, what was
spent, and what is left. The Freelance page is this and nothing else.

* **In**: the lines of ``freelance.money_lines``: the payouts, and the estimate of the weeks that
  have none yet (marked as not paid).
* **Tax**: the share of the income set aside. In Spain it is cut into the 130 of each quarter that
  has begun and the year's return, which is the rest of it; elsewhere the return is all of it. A
  payment that was made counts for what was really paid, and once the return is paid the tax of the
  year is what was paid, not the share. The RETA is tax too (``fees``), on top of that share: the
  cuotas written down, and those due by today that nobody has (``expected``), one for every month
  since the alta without a RETA expense dated in it. Abroad it is the social security.
* **Spent**: the other expenses of the year, paid or not.
* **Left**: in, less tax, less spent.

What last year left unpaid (its fourth 130, its return, an expense) falls due in this one, so it
rides along as ``carried`` and counts in no total of this year.
"""

from __future__ import annotations

from calendar import month_name
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import FreelanceExpense, FreelanceTaxPayment
from app.services import tax
from app.services.tax import money

QUARTERS = (1, 2, 3, 4)


@dataclass(frozen=True)
class Cost:
    """An expense, saved (``id``) or a RETA cuota that is due and not written down (no id)."""

    id: int | None
    date: date
    category: str
    what: str
    amount: float
    paid_on: date | None
    deductible_share: float = 1.0
    spread: bool = False

    def out(self) -> dict:
        return {
            "id": self.id,
            "date": self.date,
            "category": self.category,
            "what": self.what,
            "amount": money(self.amount),
            "paid_on": self.paid_on,
            "deductible_share": self.deductible_share,
            "spread": self.spread,
            "expected": self.id is None,
        }


def cost_of(e: FreelanceExpense) -> Cost:
    return Cost(
        id=e.id,
        date=e.date,
        category=e.category,
        what=e.what,
        amount=e.amount,
        paid_on=e.paid_on,
        deductible_share=e.deductible_share,
        spread=bool(e.spread),
    )


def expenses_between(session: Session, start: date, end: date) -> list[FreelanceExpense]:
    return list(
        session.scalars(
            select(FreelanceExpense)
            .where(FreelanceExpense.date >= start, FreelanceExpense.date <= end)
            .order_by(FreelanceExpense.date, FreelanceExpense.id)
        )
    )


def quarter_ends(year: int) -> tuple[date, date, date, date]:
    return date(year, 3, 31), date(year, 6, 30), date(year, 9, 30), date(year, 12, 31)


def deductible_by(costs: Iterable[Cost], year: int, until: date, r: tax.Rules) -> float:
    """What of ``costs`` counts against the income of ``year`` from 1 January to ``until``. One that
    is spread counts by its days, those of a purchase of an earlier year included."""
    jan1 = date(year, 1, 1)
    total = 0.0
    for c in costs:
        if c.date > until:
            continue
        amount = c.amount * c.deductible_share
        if c.spread:
            before = tax.written_off(amount, c.date, jan1 - timedelta(days=1), r.write_off_rate)
            total += tax.written_off(amount, c.date, until, r.write_off_rate) - before
        elif c.date >= jan1:
            total += amount
    return total


def expected_reta(
    recorded: list[Cost],
    *,
    older: Iterable[Cost] = (),
    start: date | None,
    flat: bool,
    gross: float,
    year: int,
    today: date,
    r: tax.Rules,
) -> list[Cost]:
    """The cuotas due by the end of this month without a RETA expense dated in theirs. Outside the
    tarifa plana the tramo is the one of the year's yield so far, by month. ``older`` are the
    purchases of earlier years that this one still writes off."""
    if today < date(year, 1, 1):
        return []
    last = 12 if today.year > year else today.month
    charges = {m: c for m, c in tax.reta_charges(start, year, r).items() if m <= last}
    written = {c.date.month for c in recorded if c.category == "reta"}
    others = [*(c for c in recorded if c.category != "reta"), *older]
    until = min(today, date(year, 12, 31))
    yield_ = (gross - deductible_by(others, year, until, r)) * (1 - r.reta_generic_expenses)
    monthly = yield_ / len(charges) if charges else 0.0
    out = []
    for m, (cuotas, first_year) in charges.items():
        if m in written:
            continue
        day = date(year + m // 12, m % 12 + 1, 1) - timedelta(days=1)
        amount = money(cuotas * tax.reta_cuota(monthly, flat and first_year, r))
        out.append(Cost(None, day, "reta", month_name[m], amount, None))
    return out


def _tax_status(paid_on: date | None, opens: date, deadline: date | None, today: date) -> str:
    """paid; running (its time is not over: nothing to pay yet); due; late (past the deadline)."""
    if paid_on is not None:
        return "paid"
    if today < opens:
        return "running"
    return "late" if deadline is not None and today > deadline else "due"


@dataclass(frozen=True)
class YearMoney:
    """The tax and the expenses of one year, before anything is carried into it."""

    tax_total: float
    tax_paid: float
    tax_items: list[dict]
    costs: list[Cost]
    quarters: list[dict]


def year_money(session: Session, year: int, today: date, inputs, lines, spain: bool) -> YearMoney:
    """``inputs`` are the year's ``TaxYearInputs`` and ``lines`` its money lines."""
    jan1, dec31 = date(year, 1, 1), date(year, 12, 31)
    r = tax.rules_for(year)
    gross_q = dict.fromkeys(QUARTERS, 0.0)
    minutes_q = dict.fromkeys(QUARTERS, 0)
    for ln in lines:
        q = (ln.date.month - 1) // 3 + 1
        gross_q[q] += 0.0 if ln.eur is None else money(ln.eur)
        minutes_q[q] += ln.minutes
    gross = sum(gross_q.values())
    costs = [cost_of(e) for e in expenses_between(session, jan1, dec31)]
    paid = {
        p.period: p
        for p in session.scalars(
            select(FreelanceTaxPayment).where(FreelanceTaxPayment.year == year)
        )
    }

    items: list[dict] = []
    quarters: list[dict] = []
    if spain:
        older = [
            cost_of(e)
            for e in session.scalars(
                select(FreelanceExpense).where(
                    FreelanceExpense.date < jan1, FreelanceExpense.spread.is_(True)
                )
            )
        ]
        costs += expected_reta(
            costs,
            older=older,
            start=inputs.start_date,
            flat=inputs.tarifa_plana,
            gross=gross,
            year=year,
            today=today,
            r=r,
        )
        ends = quarter_ends(year)
        payments = tax.quarter_payments(
            tuple(gross_q[q] for q in QUARTERS),
            tuple(deductible_by(costs + older, year, end, r) for end in ends),
            year,
            tuple(paid[f"Q{q}"].amount if f"Q{q}" in paid else None for q in QUARTERS),
        )
        begins = jan1
        for qp, end in zip(payments, ends, strict=True):
            period = f"Q{qp.quarter}"
            row = paid.get(period)
            opens = end + timedelta(days=1)
            status = _tax_status(row and row.paid_on, opens, qp.deadline, today)
            if status == "running" and today < begins:
                status = "future"
            quarters.append(
                {
                    "quarter": qp.quarter,
                    "label": period,
                    "from": begins,
                    "to": end,
                    "hours": round(minutes_q[qp.quarter] / 60, 2),
                    "gross_eur": money(gross_q[qp.quarter]),
                    "gross_ytd": money(qp.gross_ytd),
                    "costs_ytd": money(qp.costs_ytd),
                    "yield_ytd": money(qp.yield_ytd),
                    "cumulative": money(qp.cumulative),
                    "payment": money(qp.payment),
                    "deadline": qp.deadline,
                    "status": status,
                }
            )
            # a quarter is on the page once it has begun, if there is anything to declare in it
            active = inputs.start_date is not None and inputs.start_date <= end
            if row or (
                begins <= today and (active or minutes_q[qp.quarter] or gross_q[qp.quarter])
            ):
                items.append(_tax_item(year, period, qp.payment, row, opens, qp.deadline, today))
            begins = opens

    held = money(gross * inputs.set_aside_share)
    in_quarters = money(sum(i["amount"] for i in items))
    returned = paid.get("year")
    rest = max(0.0, money(held - in_quarters))
    if rest or returned:
        month, day = r.renta_deadline
        deadline = tax.working_day(date(year + 1, month, day)) if spain else None
        items.append(_tax_item(year, "year", rest, returned, date(year + 1, 1, 1), deadline, today))
    return YearMoney(
        tax_total=money(sum(i["amount"] for i in items)),
        tax_paid=money(sum(i["amount"] for i in items if i["paid_on"] is not None)),
        tax_items=items,
        costs=costs,
        quarters=quarters,
    )


def _tax_item(
    year: int,
    period: str,
    estimate: float,
    row: FreelanceTaxPayment | None,
    opens: date,
    deadline: date | None,
    today: date,
) -> dict:
    paid_on = row.paid_on if row else None
    return {
        "year": year,
        "period": period,
        "amount": money(row.amount if row else estimate),
        "estimate": money(estimate),
        "paid_on": paid_on,
        "opens": opens,  # the first day it can be paid
        "deadline": deadline,
        "status": _tax_status(paid_on, opens, deadline, today),
    }


def weeks_in(lines, names: dict[int, str], today: date) -> list[dict]:
    """The income by week and source, the latest first."""
    groups: dict[tuple[date, int], list] = defaultdict(list)
    for ln in lines:
        groups[(ln.date - timedelta(days=ln.date.weekday()), ln.source_id)].append(ln)
    out = []
    for (monday, sid), group in groups.items():
        out.append(
            {
                "week_start": monday,
                "week": monday.isocalendar().week,
                "source_id": sid,
                "source": names.get(sid, ""),
                "amount_eur": money(sum(0.0 if ln.eur is None else money(ln.eur) for ln in group)),
                "paid": all(ln.paid for ln in group),
                "over": monday + timedelta(days=6) < today,
            }
        )
    out.sort(key=lambda w: (-w["week_start"].toordinal(), w["source"], w["source_id"]))
    return out


def split_fees(costs: Iterable[Cost]) -> tuple[list[Cost], list[Cost]]:
    """What goes to the state (the RETA) and what the work cost."""
    fees, rest = [], []
    for c in costs:
        (fees if c.category == "reta" else rest).append(c)
    return fees, rest


def total_of(costs: Iterable[Cost]) -> float:
    return money(sum(money(c.amount) for c in costs))


def year_flow(
    session: Session,
    year: int,
    today: date,
    *,
    lines_of: Callable[[int], list],
    inputs_of: Callable[[int], object],
    names: dict[int, str],
    spain: bool,
) -> tuple[dict, list[dict]]:
    """The page's picture of ``year`` and the detail of its four quarters (none outside Spain)."""
    lines = lines_of(year)
    y = year_money(session, year, today, inputs_of(year), lines, spain)
    income = money(sum(0.0 if ln.eur is None else money(ln.eur) for ln in lines))
    landed = money(sum(money(ln.eur) for ln in lines if ln.paid and ln.eur is not None))
    minutes = sum(ln.minutes for ln in lines)
    fees, costs = split_fees(y.costs)
    held = money(y.tax_total + total_of(fees))
    spent = total_of(costs)
    left = money(income - held - spent)

    carried_tax: list[dict] = []
    carried_costs: list[Cost] = []
    if today >= date(year, 1, 1):
        last = year_money(session, year - 1, today, inputs_of(year - 1), lines_of(year - 1), spain)
        carried_tax = [
            i
            for i in last.tax_items
            if i["paid_on"] is None and i["amount"] > 0 and i["period"] in ("Q4", "year")
        ]
        carried_costs = [c for c in last.costs if c.paid_on is None]
    carried_fees, carried_costs = split_fees(carried_costs)
    return {
        "in_eur": income,
        "landed_eur": landed,
        "weeks": weeks_in(lines, names, today),
        "tax": {
            "total": held,
            "paid": money(y.tax_paid + total_of(c for c in fees if c.paid_on is not None)),
            "items": y.tax_items,
            "carried": carried_tax,
            "fees": [c.out() for c in fees],
            "fees_carried": [c.out() for c in carried_fees],
        },
        "spent": {
            "total": spent,
            "paid": total_of(c for c in costs if c.paid_on is not None),
            "items": [c.out() for c in costs],
            "carried": [c.out() for c in carried_costs],
        },
        "left_eur": left,
        "left_share": round(left / income, 4) if income > 0 else 0.0,
        "left_per_hour": money(left / (minutes / 60)) if minutes else 0.0,
    }, y.quarters
