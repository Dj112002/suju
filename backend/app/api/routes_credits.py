"""Credit entries (Architecture.md sections 3.3 / 3.5): "I added $10".

    GET    /api/credits          list (newest first), optional ?provider=
    POST   /api/credits          add one          -> 201
    PUT    /api/credits/{id}     change one
    DELETE /api/credits/{id}     remove one       -> 204
    POST   /api/credits/balance  "my balance is $X": adds one adjustment entry so $ left = X

Changing requests need the X-CSRF-Token header (see app/auth/deps.py).
"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.api.deps import DbSession
from app.api.schemas import BalanceIn, BalanceOut, CreditIn, CreditOut, Provider
from app.auth.deps import require_api_user
from app.budget.credits import list_credits, save_credit, set_balance
from app.db.models import Credit

router = APIRouter(
    prefix="/api/credits", tags=["credits"], dependencies=[Depends(require_api_user)]
)


def _save(db: DbSession, credit: Credit | None, body: CreditIn) -> Credit:
    try:
        return save_credit(
            db,
            credit,
            provider=body.provider,
            amount_usd=body.amount_usd,
            paid_total_usd=body.paid_total_usd,
            added_on=body.added_on or datetime.now().astimezone().date(),  # your local today
            note=body.note,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


def _get_or_404(db: DbSession, credit_id: int) -> Credit:
    credit = db.get(Credit, credit_id)
    if credit is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such credit entry")
    return credit


@router.get("", response_model=list[CreditOut])
def get_credits(db: DbSession, provider: Provider | None = None) -> list[Credit]:
    return list(list_credits(db, provider))


@router.post("", response_model=CreditOut, status_code=status.HTTP_201_CREATED)
def add_credit(body: CreditIn, db: DbSession) -> Credit:
    return _save(db, None, body)


@router.post("/balance", response_model=BalanceOut)
def post_balance(body: BalanceIn, db: DbSession) -> BalanceOut:
    today = datetime.now().astimezone().date()  # your local today
    entry, left = set_balance(db, body.provider, body.balance_usd, today)
    return BalanceOut(adjustment=CreditOut.model_validate(entry) if entry else None, usd_left=left)


@router.put("/{credit_id}", response_model=CreditOut)
def update_credit(credit_id: int, body: CreditIn, db: DbSession) -> Credit:
    return _save(db, _get_or_404(db, credit_id), body)


@router.delete("/{credit_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_credit(credit_id: int, db: DbSession) -> Response:
    db.delete(_get_or_404(db, credit_id))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
