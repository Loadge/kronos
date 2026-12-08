"""The history of changes (Settings → General → History), and undo.

    GET  /api/history?limit&before        the change sets, newest first (``before``: an id)
    GET  /api/history/{id}                one, with every row it changed
    POST /api/history/{id}/undo[?dry_run] undo it (an undo's undo is a redo); 409 with
                                          ``conflicts`` when it cannot be, as things stand

Reading the history is reading the data, so a read-only CLI token may; an undo is a write, so
it may not (the gate refuses it, as any other write). See services/history.py for what is
recorded and when an undo is refused.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_session
from app.models import ChangeRow, ChangeSet
from app.services import history

router = APIRouter(prefix="/api/history", tags=["history"])


@router.get("")
def list_changes(
    limit: int = Query(30, ge=1, le=200),
    before: int | None = Query(None, ge=1),
    session: Session = Depends(get_session),
) -> list[dict]:
    stmt = select(ChangeSet).order_by(ChangeSet.id.desc()).limit(limit)
    if before is not None:
        stmt = stmt.where(ChangeSet.id < before)
    out = []
    for cs in session.scalars(stmt).all():
        rows = session.scalars(
            select(ChangeRow).where(ChangeRow.set_id == cs.id).order_by(ChangeRow.id).limit(7)
        ).all()
        item = history.to_dict(cs, rows, steps=history.origin(session, cs)[1])
        item["more"] = max(cs.rows - len(item["changes"]), 0)
        out.append(item)
    return out


@router.get("/{set_id}")
def get_change(set_id: int, session: Session = Depends(get_session)) -> dict:
    cs = session.get(ChangeSet, set_id)
    if cs is None:
        raise HTTPException(404, "No such change.")
    rows = session.scalars(
        select(ChangeRow).where(ChangeRow.set_id == set_id).order_by(ChangeRow.id).limit(500)
    ).all()
    item = history.to_dict(cs, rows, limit=500, steps=history.origin(session, cs)[1])
    item["more"] = max(cs.rows - len(item["changes"]), 0)
    return item


@router.post("/{set_id}/undo")
def undo_change(set_id: int, dry_run: bool = False, session: Session = Depends(get_session)):
    try:
        return history.undo(session, set_id, history.current.get(), dry_run=dry_run)
    except history.UndoRefused as exc:
        return JSONResponse(
            {"detail": str(exc), "conflicts": exc.conflicts}, status_code=exc.status
        )
