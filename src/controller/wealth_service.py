"""Wealth, Multi-Asset Portfolio & Data Quality Service (T06)."""
from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any, Dict, List, Optional

from src.core.clock import from_cents, format_money_ptbr, now_utc_iso, today_sp, to_cents
from src.controller.financial_action_service import FinancialActionError, FinancialActionService
from src.database.db import DatabaseManager

VALID_ASSET_CLASSES = {"CASH", "B3_EQUITY", "FIXED_INCOME", "US_EQUITY", "CRYPTO", "REAL_ASSET", "LIABILITY"}
VALID_QUALITY = {"OBSERVED", "RECONCILED", "ESTIMATED", "STALE", "UNAVAILABLE"}


class WealthService:
    """Computes consolidated and per-entity net worth without double-counting or fake FX fallbacks."""

    def __init__(self, action_service: FinancialActionService):
        self.svc = action_service
        self.db: DatabaseManager = action_service.db

    def upsert_position(
        self,
        *,
        entity_code: str,
        asset_class: str,
        name: str,
        market_value: Decimal | float | int | str,
        currency: str = "BRL",
        symbol: Optional[str] = None,
        broker_or_custodian: Optional[str] = None,
        quantity: float = 1.0,
        cost_basis: Decimal | float | int | str = 0,
        funded_by_account_id: Optional[str] = None,
        liquidity_days: int = 1,
        quality_status: str = "OBSERVED",
        source: str = "manual",
        reference_date: Optional[str] = None,
        position_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        ent = self.svc.validate_write_entity(entity_code)
        ac = asset_class.upper()
        if ac not in VALID_ASSET_CLASSES:
            raise FinancialActionError("INVALID_ASSET_CLASS", f"Classe de ativo inválida: {asset_class}")
        qs = quality_status.upper() if quality_status.upper() in VALID_QUALITY else "OBSERVED"

        pid = position_id or f"POS-{uuid.uuid4().hex[:10].upper()}"
        ref_date = reference_date or today_sp().isoformat()
        ts = now_utc_iso()

        self.db.execute(
            """
            INSERT INTO wealth_positions (
                id, entity_code, asset_class, symbol, name, broker_or_custodian,
                currency, quantity, cost_basis_cents, market_value_cents,
                funded_by_account_id, liquidity_days, quality_status, source,
                reference_date, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                market_value_cents = excluded.market_value_cents,
                quantity = excluded.quantity,
                cost_basis_cents = excluded.cost_basis_cents,
                quality_status = excluded.quality_status,
                source = excluded.source,
                reference_date = excluded.reference_date,
                updated_at = excluded.updated_at
            """,
            (
                pid,
                ent,
                ac,
                symbol,
                name,
                broker_or_custodian,
                currency.upper(),
                float(quantity),
                to_cents(cost_basis),
                abs(to_cents(market_value)),
                funded_by_account_id,
                int(liquidity_days),
                qs,
                source,
                ref_date,
                ts,
                ts,
            ),
        )
        return self.db.fetchone("SELECT * FROM wealth_positions WHERE id = ?", (pid,))

    def compute_net_worth(
        self,
        *,
        entity_code: Optional[str] = None,
        fx_rates: Optional[Dict[str, Optional[Decimal | float]]] = None,
    ) -> Dict[str, Any]:
        """Computes net worth = valid assets - liabilities, deduplicating funded positions and flagging missing FX."""
        fx = fx_rates if fx_rates is not None else {"BRL": Decimal("1.0")}
        accounts = self.svc.list_accounts(entity_code)

        if entity_code and entity_code.upper() not in ("CONSOLIDADO", "ALL"):
            ent = entity_code.upper()
            positions = self.db.fetchall("SELECT * FROM wealth_positions WHERE entity_code = ?", (ent,))
            debts = self.db.fetchall(
                "SELECT * FROM obligations WHERE entity_code = ? AND kind = 'DEBT' AND status != 'PAID'", (ent,)
            )
        else:
            positions = self.db.fetchall("SELECT * FROM wealth_positions")
            debts = self.db.fetchall("SELECT * FROM obligations WHERE kind = 'DEBT' AND status != 'PAID'")

        # Deduplicate: if a position is funded by an account in the same scope, subtract its cost/value from free cash
        funded_deductions_cents: Dict[str, int] = {}
        for p in positions:
            f_acct = p.get("funded_by_account_id")
            if f_acct and p["asset_class"] != "LIABILITY":
                funded_deductions_cents[f_acct] = funded_deductions_cents.get(f_acct, 0) + int(p["market_value_cents"])

        total_assets_brl_cents = 0
        total_liabilities_brl_cents = 0
        total_items = 0
        covered_items = 0
        unconverted_by_currency: Dict[str, int] = {}
        breakdown: List[Dict[str, Any]] = []

        def _convert_to_brl(cents: int, currency: str) -> Optional[int]:
            cur = (currency or "BRL").upper()
            if cur == "BRL":
                return cents
            rate = fx.get(cur)
            if rate is None or float(rate) <= 0:
                return None
            return int((Decimal(cents) * Decimal(str(rate))).quantize(Decimal("1")))

        for a in accounts:
            eff_cents = int(a["balance_cents"]) - funded_deductions_cents.get(a["id"], 0)
            eff_cents = max(0, eff_cents)
            cur = (a.get("currency") or "BRL").upper()
            total_items += 1
            brl_c = _convert_to_brl(eff_cents, cur)
            if brl_c is not None:
                covered_items += 1
                total_assets_brl_cents += brl_c
            else:
                unconverted_by_currency[cur] = unconverted_by_currency.get(cur, 0) + eff_cents
            breakdown.append({
                "type": "CASH_ACCOUNT",
                "id": a["id"],
                "name": a["name"],
                "entity_code": a["entity_code"],
                "currency": cur,
                "native_cents": eff_cents,
                "brl_cents": brl_c,
                "quality_status": "OBSERVED",
            })

        for p in positions:
            cur = (p.get("currency") or "BRL").upper()
            val_c = int(p["market_value_cents"])
            total_items += 1
            brl_c = _convert_to_brl(val_c, cur)
            is_liab = p["asset_class"] == "LIABILITY"
            if brl_c is not None:
                covered_items += 1
                if is_liab:
                    total_liabilities_brl_cents += brl_c
                else:
                    total_assets_brl_cents += brl_c
            else:
                if not is_liab:
                    unconverted_by_currency[cur] = unconverted_by_currency.get(cur, 0) + val_c
            breakdown.append({
                "type": p["asset_class"],
                "id": p["id"],
                "name": p["name"],
                "entity_code": p["entity_code"],
                "currency": cur,
                "native_cents": val_c,
                "brl_cents": brl_c,
                "quality_status": p["quality_status"],
                "reference_date": p["reference_date"],
            })

        for d in debts:
            rem_c = max(0, int(d["total_cents"]) - int(d["paid_cents"]))
            cur = (d.get("currency") or "BRL").upper()
            total_items += 1
            brl_c = _convert_to_brl(rem_c, cur)
            if brl_c is not None:
                covered_items += 1
                total_liabilities_brl_cents += brl_c
            breakdown.append({
                "type": "DEBT_OBLIGATION",
                "id": d["id"],
                "name": d["title"],
                "entity_code": d["entity_code"],
                "currency": cur,
                "native_cents": rem_c,
                "brl_cents": brl_c,
                "quality_status": "OBSERVED",
            })

        coverage_pct = round((covered_items / total_items) * 100.0, 1) if total_items > 0 else 100.0
        net_worth_cents = total_assets_brl_cents - total_liabilities_brl_cents

        return {
            "entity_code": entity_code or "CONSOLIDADO",
            "total_assets_brl": float(from_cents(total_assets_brl_cents)),
            "total_liabilities_brl": float(from_cents(total_liabilities_brl_cents)),
            "net_worth_brl": float(from_cents(net_worth_cents)),
            "net_worth_brl_cents": net_worth_cents,
            "formatted_net_worth_brl": format_money_ptbr(net_worth_cents, "BRL"),
            "coverage_pct": coverage_pct,
            "is_partial_coverage": len(unconverted_by_currency) > 0,
            "unconverted_positions": {
                cur: {"cents": c, "formatted": format_money_ptbr(c, cur)}
                for cur, c in unconverted_by_currency.items()
            },
            "breakdown": breakdown,
            "as_of": today_sp().isoformat(),
        }
