"""Budgets, Goals & 3/6/12-Month Scenario Laboratory Service (T07)."""
from __future__ import annotations

import json
import uuid
from decimal import Decimal
from typing import Any, Dict, List, Optional

from src.core.clock import from_cents, format_money_ptbr, now_utc_iso, today_sp, to_cents
from src.controller.financial_action_service import FinancialActionService
from src.database.db import DatabaseManager


class PlanningLabService:
    """Manages budgets, goals (with single-counted segregated cash), and read-only scenario projections."""

    def __init__(self, action_service: FinancialActionService):
        self.svc = action_service
        self.db: DatabaseManager = action_service.db

    def upsert_budget(
        self,
        *,
        entity_code: str,
        period: str,
        category_code: str,
        limit_amount: Decimal | float | int | str,
        currency: str = "BRL",
    ) -> Dict[str, Any]:
        ent = self.svc.validate_write_entity(entity_code)
        bid = f"BDG-{uuid.uuid4().hex[:8].upper()}"
        self.db.execute(
            """
            INSERT INTO budgets (id, entity_code, period, category_code, limit_cents, currency, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(entity_code, period, category_code) DO UPDATE SET limit_cents = excluded.limit_cents
            """,
            (bid, ent, period, category_code, abs(to_cents(limit_amount)), currency.upper(), now_utc_iso()),
        )
        return self.get_budget_status(ent, period)

    def get_budget_status(self, entity_code: str, period: str) -> Dict[str, Any]:
        ent = self.svc.validate_write_entity(entity_code)
        budgets = self.db.fetchall("SELECT * FROM budgets WHERE entity_code = ? AND period = ?", (ent, period))
        txs = self.db.fetchall(
            "SELECT category_code, amount_cents FROM transactions WHERE entity_code = ? AND substr(date, 1, 7) = ? AND amount_cents < 0 AND is_transfer = 0",
            (ent, period),
        )
        spent_by_cat: Dict[str, int] = {}
        for t in txs:
            cat = t.get("category_code") or "A classificar"
            spent_by_cat[cat] = spent_by_cat.get(cat, 0) + abs(int(t["amount_cents"]))

        items = []
        for b in budgets:
            cat = b["category_code"]
            lim = int(b["limit_cents"])
            cons = spent_by_cat.get(cat, 0)
            avail = lim - cons
            items.append({
                "category_code": cat,
                "limit": float(from_cents(lim)),
                "consumed": float(from_cents(cons)),
                "available": float(from_cents(avail)),
                "pct_used": round((cons / lim) * 100.0, 1) if lim > 0 else 0.0,
            })
        return {"entity_code": ent, "period": period, "items": items}

    def upsert_goal(
        self,
        *,
        entity_code: str,
        name: str,
        target_amount: Decimal | float | int | str,
        target_date: str,
        reserved_amount: Decimal | float | int | str = 0,
        currency: str = "BRL",
        linked_account_id: Optional[str] = None,
        priority: int = 1,
        goal_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        ent = self.svc.validate_write_entity(entity_code)
        gid = goal_id or f"GOAL-{uuid.uuid4().hex[:8].upper()}"
        ts = now_utc_iso()
        self.db.execute(
            """
            INSERT INTO goals (id, entity_code, name, target_cents, reserved_cents, currency, target_date, linked_account_id, priority, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                target_cents = excluded.target_cents,
                reserved_cents = excluded.reserved_cents,
                target_date = excluded.target_date,
                priority = excluded.priority,
                updated_at = excluded.updated_at
            """,
            (gid, ent, name, abs(to_cents(target_amount)), abs(to_cents(reserved_amount)), currency.upper(), target_date, linked_account_id, int(priority), ts, ts),
        )
        return self.db.fetchone("SELECT * FROM goals WHERE id = ?", (gid,))

    def list_goals_with_free_cash(self, entity_code: Optional[str] = None) -> Dict[str, Any]:
        """Lists goals and computes free cash deducting goal-reserved cash once."""
        accounts = self.svc.list_accounts(entity_code)
        total_cash_cents = sum(int(a["balance_cents"]) for a in accounts if (a.get("currency") or "BRL") == "BRL")
        if entity_code and entity_code.upper() not in ("CONSOLIDADO", "ALL"):
            goals = self.db.fetchall("SELECT * FROM goals WHERE entity_code = ? AND status = 'ACTIVE' ORDER BY priority ASC", (entity_code.upper(),))
        else:
            goals = self.db.fetchall("SELECT * FROM goals WHERE status = 'ACTIVE' ORDER BY priority ASC")

        total_reserved_cents = sum(int(g["reserved_cents"]) for g in goals if (g.get("currency") or "BRL") == "BRL")
        free_cash_cents = max(0, total_cash_cents - total_reserved_cents)
        return {
            "total_cash_brl": float(from_cents(total_cash_cents)),
            "reserved_for_goals_brl": float(from_cents(total_reserved_cents)),
            "free_cash_brl": float(from_cents(free_cash_cents)),
            "goals": [
                {
                    **g,
                    "progress_pct": round((g["reserved_cents"] / g["target_cents"]) * 100.0, 1) if g["target_cents"] > 0 else 0.0,
                }
                for g in goals
            ],
        }

    def run_scenarios(
        self,
        *,
        initial_cash: float,
        monthly_income: float,
        monthly_expenses: float,
        monthly_debt_service: float = 0.0,
        reserve_target_months: float = 6.0,
        nominal_annual_return_pct: float = 11.25,
        annual_inflation_pct: float = 4.5,
        income_tax_pct: float = 15.0,
        fee_pct: float = 0.2,
        horizon_months: int = 12,
        goal_target_amount: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Pure read-only 3/6/12-month projection with Base + Conservative + Accelerated scenarios."""
        # Net real annual return (Fisher equation with tax and fee)
        net_nominal = (nominal_annual_return_pct - fee_pct) * (1.0 - income_tax_pct / 100.0)
        real_annual = ((1.0 + net_nominal / 100.0) / (1.0 + annual_inflation_pct / 100.0) - 1.0) * 100.0
        monthly_real_rate = (1.0 + real_annual / 100.0) ** (1.0 / 12.0) - 1.0

        reserve_target_brl = monthly_expenses * reserve_target_months

        def _simulate(name: str, inc_mult: float, exp_mult: float, extra_contrib: float) -> Dict[str, Any]:
            inc = monthly_income * inc_mult
            exp = monthly_expenses * exp_mult
            net_monthly_surplus = inc - exp - monthly_debt_service + extra_contrib
            bal = initial_cash
            checkpoints: Dict[int, float] = {}
            for m in range(1, max(12, horizon_months) + 1):
                bal = bal * (1.0 + monthly_real_rate) + net_monthly_surplus
                if m in (3, 6, 12, horizon_months):
                    checkpoints[m] = round(bal, 2)

            months_to_goal = None
            if goal_target_amount and goal_target_amount > 0:
                if initial_cash >= goal_target_amount:
                    months_to_goal = 0
                elif net_monthly_surplus > 0:
                    b = initial_cash
                    for m in range(1, 361):
                        b = b * (1.0 + monthly_real_rate) + net_monthly_surplus
                        if b >= goal_target_amount:
                            months_to_goal = m
                            break

            return {
                "scenario": name,
                "monthly_surplus": round(net_monthly_surplus, 2),
                "runway_months": round(bal / exp, 1) if exp > 0 else 0.0,
                "checkpoints": checkpoints,
                "months_to_goal": months_to_goal,
            }

        return {
            "read_only": True,
            "assumptions": {
                "nominal_annual_return_pct": nominal_annual_return_pct,
                "annual_inflation_pct": annual_inflation_pct,
                "income_tax_pct": income_tax_pct,
                "fee_pct": fee_pct,
                "net_real_annual_return_pct": round(real_annual, 2),
                "reserve_target_brl": round(reserve_target_brl, 2),
            },
            "scenarios": [
                _simulate("Base", 1.0, 1.0, 0.0),
                _simulate("Conservador", 0.90, 1.10, 0.0),
                _simulate("Aporte Acelerado", 1.05, 0.92, max(0.0, (monthly_income - monthly_expenses) * 0.15)),
            ],
        }
