"""Agenda, Obligations, Credit Cards, Installments, Recurrences & Liabilities Service (T05)."""
from __future__ import annotations

import calendar
import uuid
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional

from src.core.clock import from_cents, format_money_ptbr, now_utc_iso, today_sp, to_cents
from src.controller.financial_action_service import FinancialActionError, FinancialActionService
from src.database.db import DatabaseManager


def _add_months_clamped(base: date, months: int, target_day: Optional[int] = None) -> date:
    """Adds months to a date, clamping day to the last day of the target month (short-month safe)."""
    month_idx = (base.month - 1) + months
    year = base.year + month_idx // 12
    month = (month_idx % 12) + 1
    last_day = calendar.monthrange(year, month)[1]
    day = min(target_day or base.day, last_day)
    return date(year, month, day)


class AgendaCardService:
    """Manages payables, receivables, debts, credit card installments, and recurrences."""

    def __init__(self, action_service: FinancialActionService):
        self.svc = action_service
        self.db: DatabaseManager = action_service.db

    # ── Obligations (Payables / Receivables / Debts) ────────────────────────

    def create_obligation(
        self,
        *,
        entity_code: str,
        kind: str,
        title: str,
        amount: Decimal | float | int | str,
        due_date: str,
        counterparty: str = "",
        account_id: Optional[str] = None,
        currency: str = "BRL",
        principal_amount: Optional[Decimal | float | int | str] = None,
        annual_interest_rate: Optional[float] = None,
        source: str = "manual",
        recurrence_id: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Dict[str, Any]:
        ent = self.svc.validate_write_entity(entity_code)
        k = kind.upper()
        if k not in ("PAYABLE", "RECEIVABLE", "DEBT"):
            raise FinancialActionError("INVALID_KIND", f"Tipo de obrigação inválido: {kind}")

        total_cents = abs(to_cents(amount))
        prin_cents = abs(to_cents(principal_amount)) if principal_amount is not None else total_cents
        ob_id = f"OBL-{uuid.uuid4().hex[:10].upper()}"
        ts = now_utc_iso()

        self.db.execute(
            """
            INSERT INTO obligations (
                id, entity_code, kind, title, counterparty, account_id, currency,
                total_cents, paid_cents, principal_cents, annual_interest_rate,
                due_date, competence_period, status, source, recurrence_id, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, 'PENDING', ?, ?, ?, ?, ?)
            """,
            (
                ob_id,
                ent,
                k,
                title,
                counterparty,
                account_id,
                currency.upper(),
                total_cents,
                prin_cents,
                annual_interest_rate,
                due_date,
                due_date[:7],
                source,
                recurrence_id,
                notes,
                ts,
                ts,
            ),
        )
        return self.get_obligation(ob_id)

    def get_obligation(self, obligation_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM obligations WHERE id = ?", (obligation_id,))
        if not row:
            raise FinancialActionError("OBLIGATION_NOT_FOUND", f"Obrigação '{obligation_id}' não encontrada.", 404)
        row["total_amount"] = float(from_cents(row["total_cents"]))
        row["paid_amount"] = float(from_cents(row["paid_cents"]))
        row["remaining_cents"] = max(0, row["total_cents"] - row["paid_cents"])
        row["remaining_amount"] = float(from_cents(row["remaining_cents"]))
        row["formatted_total"] = format_money_ptbr(row["total_cents"], row["currency"])
        return row

    def settle_obligation(
        self,
        *,
        obligation_id: str,
        paid_amount: Optional[Decimal | float | int | str] = None,
        account_id: Optional[str] = None,
        payment_date: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Records partial or full settlement and posts the corresponding ledger transaction."""
        ob = self.get_obligation(obligation_id)
        remaining_cents = ob["remaining_cents"]
        if remaining_cents <= 0:
            raise FinancialActionError("ALREADY_SETTLED", "Obrigação já quitada.")

        pay_cents = abs(to_cents(paid_amount)) if paid_amount is not None else remaining_cents
        pay_cents = min(pay_cents, remaining_cents)
        eff_date = payment_date or today_sp().isoformat()

        is_inflow = ob["kind"] == "RECEIVABLE"
        signed_amt = from_cents(pay_cents) if is_inflow else -from_cents(pay_cents)

        tx_res = self.svc.record_transaction(
            entity_code=ob["entity_code"],
            account_id=account_id or ob.get("account_id"),
            tx_date=eff_date,
            amount=signed_amt,
            currency=ob["currency"],
            clean_description=f"Baixa: {ob['title']}",
            category_code="Recebimentos" if is_inflow else "Contas a Pagar",
            counterparty=ob.get("counterparty") or ob["title"],
            reconciliation_status="CONFIRMED",
            origin="agenda_settlement",
            request_id=request_id or f"settle-{obligation_id}-{pay_cents}",
        )

        new_paid = ob["paid_cents"] + pay_cents
        new_status = "PAID" if new_paid >= ob["total_cents"] else "PARTIAL"
        self.db.execute(
            "UPDATE obligations SET paid_cents = ?, status = ?, settled_tx_id = ?, updated_at = ? WHERE id = ?",
            (new_paid, new_status, tx_res["transaction_id"], now_utc_iso(), obligation_id),
        )
        return {"obligation": self.get_obligation(obligation_id), "transaction": tx_res["transaction"]}

    def list_agenda(self, entity_code: Optional[str] = None, today_str: Optional[str] = None) -> Dict[str, Any]:
        today_s = today_str or today_sp().isoformat()
        if entity_code and entity_code.upper() not in ("CONSOLIDADO", "ALL"):
            rows = self.db.fetchall("SELECT * FROM obligations WHERE entity_code = ? ORDER BY due_date ASC", (entity_code.upper(),))
        else:
            rows = self.db.fetchall("SELECT * FROM obligations ORDER BY due_date ASC")

        items = []
        for r in rows:
            rem = max(0, r["total_cents"] - r["paid_cents"])
            st = r["status"]
            if st in ("PENDING", "PARTIAL") and r["due_date"] < today_s:
                st = "OVERDUE"
            r["status_effective"] = st
            r["remaining_cents"] = rem
            r["remaining_amount"] = float(from_cents(rem))
            r["formatted_remaining"] = format_money_ptbr(rem, r["currency"])
            items.append(r)
        return {"items": items, "count": len(items), "as_of": today_s}

    # ── Credit Cards & Installments ─────────────────────────────────────────

    def create_card(
        self,
        *,
        entity_code: str,
        name: str,
        last_four: str = "",
        closing_day: int = 1,
        due_day: int = 10,
        limit_amount: Decimal | float | int | str = 0,
        account_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        ent = self.svc.validate_write_entity(entity_code)
        card_id = f"CARD-{uuid.uuid4().hex[:8].upper()}"
        ts = now_utc_iso()
        self.db.execute(
            """
            INSERT INTO credit_cards (id, entity_code, name, last_four, closing_day, due_day, limit_cents, currency, account_id, active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'BRL', ?, 1, ?)
            """,
            (card_id, ent, name, last_four, closing_day, due_day, to_cents(limit_amount), account_id, ts),
        )
        return self.db.fetchone("SELECT * FROM credit_cards WHERE id = ?", (card_id,))

    def record_card_purchase(
        self,
        *,
        card_id: str,
        description: str,
        total_amount: Decimal | float | int | str,
        installments: int = 1,
        purchase_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Splits a card purchase into N installments across future invoices without double-counting."""
        card = self.db.fetchone("SELECT * FROM credit_cards WHERE id = ?", (card_id,))
        if not card:
            raise FinancialActionError("CARD_NOT_FOUND", f"Cartão '{card_id}' não encontrado.", 404)

        p_date = date.fromisoformat(purchase_date) if purchase_date else today_sp()
        total_cents = abs(to_cents(total_amount))
        n = max(1, int(installments))
        base_cents = total_cents // n
        rem_cents = total_cents % n

        group_id = f"PUR-{uuid.uuid4().hex[:8].upper()}"
        ts = now_utc_iso()
        start_month_offset = 1 if p_date.day >= card["closing_day"] else 0

        created: List[Dict[str, Any]] = []
        with self.db.transaction() as conn:
            for i in range(n):
                inst_cents = base_cents + (1 if i < rem_cents else 0)
                due_dt = _add_months_clamped(p_date, start_month_offset + i, target_day=card["due_day"])
                inv_month = due_dt.strftime("%Y-%m")
                inst_id = f"{group_id}-{i+1:02d}"
                conn.execute(
                    """
                    INSERT INTO card_installments (
                        id, card_id, entity_code, purchase_group_id, description,
                        installment_number, total_installments, amount_cents,
                        invoice_month, due_date, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)
                    """,
                    (
                        inst_id,
                        card_id,
                        card["entity_code"],
                        group_id,
                        f"{description} ({i+1}/{n})" if n > 1 else description,
                        i + 1,
                        n,
                        inst_cents,
                        inv_month,
                        due_dt.isoformat(),
                        ts,
                    ),
                )
                created.append({"id": inst_id, "invoice_month": inv_month, "due_date": due_dt.isoformat(), "amount_cents": inst_cents})

        return {"purchase_group_id": group_id, "installments": created, "total_cents": total_cents}

    def settle_card_invoice(
        self,
        *,
        card_id: str,
        invoice_month: str,
        account_id: Optional[str] = None,
        payment_date: Optional[str] = None,
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Settles an open card invoice as a neutral transfer/invoice settlement (no duplicate consumption)."""
        card = self.db.fetchone("SELECT * FROM credit_cards WHERE id = ?", (card_id,))
        if not card:
            raise FinancialActionError("CARD_NOT_FOUND", f"Cartão '{card_id}' não encontrado.", 404)

        rows = self.db.fetchall(
            "SELECT * FROM card_installments WHERE card_id = ? AND invoice_month = ? AND status = 'OPEN'",
            (card_id, invoice_month),
        )
        if not rows:
            raise FinancialActionError("NO_OPEN_INVOICE", f"Nenhuma parcela aberta para {invoice_month}.")

        total_cents = sum(int(r["amount_cents"]) for r in rows)
        tx_res = self.svc.record_transaction(
            entity_code=card["entity_code"],
            account_id=account_id or card.get("account_id"),
            tx_date=payment_date or today_sp().isoformat(),
            amount=-from_cents(total_cents),
            currency=card["currency"],
            clean_description=f"Pagamento Fatura {card['name']} ({invoice_month})",
            category_code="Pagamento de Fatura",
            counterparty=card["name"],
            is_transfer=True, # Neutralizes double-counting with underlying purchase consumption
            reconciliation_status="CONFIRMED",
            origin="card_invoice_settlement",
            request_id=request_id or f"inv-{card_id}-{invoice_month}",
        )
        self.db.execute(
            "UPDATE card_installments SET status = 'PAID', settled_tx_id = ? WHERE card_id = ? AND invoice_month = ? AND status = 'OPEN'",
            (tx_res["transaction_id"], card_id, invoice_month),
        )
        return {"card_id": card_id, "invoice_month": invoice_month, "settled_cents": total_cents, "transaction": tx_res["transaction"]}

    # ── Recurrences ─────────────────────────────────────────────────────────

    def create_recurrence(
        self,
        *,
        entity_code: str,
        kind: str,
        title: str,
        amount: Decimal | float | int | str,
        day_of_month: int,
        account_id: Optional[str] = None,
        currency: str = "BRL",
    ) -> Dict[str, Any]:
        ent = self.svc.validate_write_entity(entity_code)
        rec_id = f"REC-{uuid.uuid4().hex[:8].upper()}"
        self.db.execute(
            """
            INSERT INTO recurrences (id, entity_code, kind, title, account_id, currency, amount_cents, day_of_month, frequency, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'MONTHLY', 'ACTIVE', ?)
            """,
            (rec_id, ent, kind.upper(), title, account_id, currency.upper(), abs(to_cents(amount)), int(day_of_month), now_utc_iso()),
        )
        return self.db.fetchone("SELECT * FROM recurrences WHERE id = ?", (rec_id,))

    def generate_recurrence_for_period(self, recurrence_id: str, period: str) -> Optional[Dict[str, Any]]:
        """Idempotently generates an obligation for a YYYY-MM period with short-month clamping."""
        rec = self.db.fetchone("SELECT * FROM recurrences WHERE id = ?", (recurrence_id,))
        if not rec or rec["status"] != "ACTIVE":
            return None

        existing = self.db.fetchone(
            "SELECT id FROM obligations WHERE recurrence_id = ? AND competence_period = ?",
            (recurrence_id, period),
        )
        if existing:
            return self.get_obligation(existing["id"])

        y, m = int(period[:4]), int(period[5:7])
        last_day = calendar.monthrange(y, m)[1]
        due = date(y, m, min(int(rec["day_of_month"]), last_day)).isoformat()
        ob = self.create_obligation(
            entity_code=rec["entity_code"],
            kind=rec["kind"],
            title=rec["title"],
            amount=from_cents(rec["amount_cents"]),
            due_date=due,
            account_id=rec.get("account_id"),
            currency=rec["currency"],
            source="recurrence",
            recurrence_id=recurrence_id,
        )
        self.db.execute("UPDATE recurrences SET last_generated_period = ? WHERE id = ?", (period, recurrence_id))
        return ob
