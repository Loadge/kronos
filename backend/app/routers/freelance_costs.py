"""What the freelance activity costs and the tax payments that were made: the writes behind the
Freelance page. The figures that follow from them are in ``GET /api/freelance/summary`` (``flow``).
"""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_session
from app.models import FreelanceExpense, FreelanceTaxPayment
from app.schemas import (
    ExpenseIn,
    ExpenseOut,
    TaxPaymentIn,
    TaxPaymentOut,
    TaxPeriod,
)
from app.services import flow, tax
from app.services.clock import local_today
from app.services.settings import get_country
from app.services.tax import money

router = APIRouter(prefix="/api/freelance", tags=["freelance"])

LABELS = {
    "reta": "RETA",
    "equipment": "Equipment",
    "software": "Software",
    "gestoria": "Gestoría",
    "internet": "Internet",
    "other": "Other",
}
# the two that are Spanish words, as the page calls them in any other country
LABELS_ABROAD = LABELS | {"reta": "Social security", "gestoria": "Accountant"}


def _not_ahead(paid_on: date | None) -> None:
    """Paid means it happened. A day of grace: the phone may be in a time zone ahead."""
    if paid_on is not None and paid_on > local_today() + timedelta(days=1):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"paid_on {paid_on} has not come yet"
        )


# ---------- expenses ----------------------------------------------------------------


def _fill(session: Session, row: FreelanceExpense, body: ExpenseIn) -> None:
    _not_ahead(body.paid_on)
    row.date = body.date
    row.category = body.category
    labels = LABELS if get_country(session) == "ES" else LABELS_ABROAD
    row.what = body.what or labels[body.category]
    row.amount = money(body.amount)
    row.paid_on = body.paid_on
    row.deductible_share = body.deductible_share
    if body.spread is None:
        over = tax.rules_for(body.date.year).write_off_over
        row.spread = body.category == "equipment" and row.amount > over
    else:
        row.spread = body.spread


def _get(session: Session, expense_id: int) -> FreelanceExpense:
    row = session.get(FreelanceExpense, expense_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "expense not found")
    return row


@router.get("/expenses", response_model=list[ExpenseOut])
def list_expenses(
    year: int | None = Query(None, ge=2000, le=2100),
    session: Session = Depends(get_session),
) -> list[FreelanceExpense]:
    """The expenses written down, oldest first: a year's, or all of them."""
    first, last = (date(year, 1, 1), date(year, 12, 31)) if year else (date.min, date.max)
    return flow.expenses_between(session, first, last)


@router.post("/expenses", response_model=ExpenseOut, status_code=status.HTTP_201_CREATED)
def add_expense(body: ExpenseIn, session: Session = Depends(get_session)) -> FreelanceExpense:
    """Write an expense down. The same one twice (day, category, name and amount) is a 409, so a
    second tap or an import run again never counts it double."""
    row = FreelanceExpense()
    _fill(session, row, body)
    alike = session.scalars(
        select(FreelanceExpense.what).where(
            FreelanceExpense.date == row.date,
            FreelanceExpense.category == row.category,
            FreelanceExpense.amount == row.amount,
        )
    )
    # compared here: SQLite's lower() leaves the capitals with an accent as they are
    if row.what.casefold() in {what.casefold() for what in alike}:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{row.what} of {row.date} for {row.amount:.2f} is already there",
        )
    session.add(row)
    session.commit()
    return row


@router.put("/expenses/{expense_id}", response_model=ExpenseOut)
def change_expense(
    expense_id: int, body: ExpenseIn, session: Session = Depends(get_session)
) -> FreelanceExpense:
    """Replace an expense; marking it paid is a ``paid_on``, and not paid a null one."""
    row = _get(session, expense_id)
    _fill(session, row, body)
    session.commit()
    return row


@router.delete("/expenses/{expense_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_expense(expense_id: int, session: Session = Depends(get_session)) -> Response:
    session.delete(_get(session, expense_id))
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------- tax payments --------------------------------------------------------------


@router.get("/tax-payments", response_model=list[TaxPaymentOut])
def list_tax_payments(session: Session = Depends(get_session)) -> list[FreelanceTaxPayment]:
    """The 130s and the returns that were paid, oldest first."""
    return list(
        session.scalars(
            select(FreelanceTaxPayment).order_by(
                FreelanceTaxPayment.year, FreelanceTaxPayment.period
            )
        )
    )


@router.put("/tax-payments/{year}/{period}", response_model=TaxPaymentOut)
def pay_tax(
    year: int, period: TaxPeriod, body: TaxPaymentIn, session: Session = Depends(get_session)
) -> FreelanceTaxPayment:
    """Say a 130 (``Q1`` to ``Q4``) or the return of a year (``year``) is paid, and how much it was.
    Refused before its quarter, or its year, is over: until then there is nothing to pay."""
    if not 2000 <= year <= 2100:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "year out of range")
    _not_ahead(body.paid_on)
    end = date(year, 12, 31) if period == "year" else flow.quarter_ends(year)[int(period[1]) - 1]
    if body.paid_on <= end:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{year if period == 'year' else f'{period} {year}'} ends on {end}: "
            "it is paid after that day",
        )
    if period != "year" and body.amount < 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "a 130 is never negative")
    row = session.get(FreelanceTaxPayment, (year, period))
    if row is None:
        row = FreelanceTaxPayment(year=year, period=period)
        session.add(row)
    row.paid_on = body.paid_on
    row.amount = money(body.amount)
    session.commit()
    return row


@router.delete("/tax-payments/{year}/{period}", status_code=status.HTTP_204_NO_CONTENT)
def unpay_tax(year: int, period: TaxPeriod, session: Session = Depends(get_session)) -> Response:
    row = session.get(FreelanceTaxPayment, (year, period))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "that payment is not marked as paid")
    session.delete(row)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
