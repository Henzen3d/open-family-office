"""Proactive Wealth Advisor & Editable Financial Memory Service (T08)."""
from __future__ import annotations

import hashlib
import json
import uuid
from decimal import Decimal
from typing import Any, Dict, List, Optional

from src.core.clock import from_cents, format_money_ptbr, now_utc_iso, today_sp, to_cents
from src.controller.financial_action_service import FinancialActionService
from src.controller.agenda_card_service import AgendaCardService
from src.controller.wealth_service import WealthService
from src.database.db import DatabaseManager


class ProactiveAdvisorService:
    """Deterministic wealth advisor with editable policy, memory, minimum threshold, and action ranking."""

    def __init__(self, action_service: FinancialActionService):
        self.svc = action_service
        self.db: DatabaseManager = action_service.db
        self.agenda = AgendaCardService(action_service)
        self.wealth = WealthService(action_service)

    # ── Wealth Policy ───────────────────────────────────────────────────────

    def get_policy(self, entity_code: str = "HOUSEHOLD_OSMAR") -> Optional[Dict[str, Any]]:
        row = self.db.fetchone(
            "SELECT * FROM wealth_policy WHERE entity_code = ? ORDER BY version DESC LIMIT 1",
            (entity_code.upper(),),
        )
        if row:
            row["school_weights"] = json.loads(row["school_weights_json"])
        return row

    def upsert_policy(
        self,
        *,
        entity_code: str = "HOUSEHOLD_OSMAR",
        reserve_target_months: float = 6.0,
        working_capital_amount: Decimal | float | int | str = 0,
        horizon_years: int = 5,
        planned_monthly_contribution: Decimal | float | int | str = 0,
        max_single_asset_pct: float = 25.0,
        max_fx_exposure_pct: float = 40.0,
        school_weights: Optional[Dict[str, float]] = None,
        source: str = "family_input",
    ) -> Dict[str, Any]:
        ent = self.svc.validate_write_entity(entity_code)
        current = self.get_policy(ent)
        new_ver = (int(current["version"]) + 1) if current else 1
        pid = f"POL-{ent}-{new_ver}"
        weights = school_weights or {"austrian": 0.35, "behavioral": 0.20, "monetarist": 0.15, "institutionalist": 0.15, "neoclassical": 0.15}
        self.db.execute(
            """
            INSERT INTO wealth_policy (
                id, entity_code, version, reserve_target_months, working_capital_cents,
                horizon_years, planned_monthly_contribution_cents, max_single_asset_pct,
                max_fx_exposure_pct, school_weights_json, source, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pid,
                ent,
                new_ver,
                float(reserve_target_months),
                abs(to_cents(working_capital_amount)),
                int(horizon_years),
                abs(to_cents(planned_monthly_contribution)),
                float(max_single_asset_pct),
                float(max_fx_exposure_pct),
                json.dumps(weights),
                source,
                now_utc_iso(),
            ),
        )
        return self.get_policy(ent)

    # ── Financial Memory (Editable, Exportable, Erasable) ───────────────────

    def save_memory(
        self,
        *,
        entity_code: str,
        memory_type: str,
        key: str,
        value: Any,
        source: str = "user",
        evidence_hash: Optional[str] = None,
    ) -> Dict[str, Any]:
        mid = f"MEM-{uuid.uuid4().hex[:10].upper()}"
        ts = now_utc_iso()
        self.db.execute(
            """
            INSERT INTO advisor_memory (id, entity_code, memory_type, key, value_json, evidence_hash, source, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (mid, entity_code.upper(), memory_type.upper(), key, json.dumps(value, ensure_ascii=False), evidence_hash, source, ts, ts),
        )
        return self.db.fetchone("SELECT * FROM advisor_memory WHERE id = ?", (mid,))

    def list_memory(self, entity_code: Optional[str] = None) -> List[Dict[str, Any]]:
        if entity_code:
            rows = self.db.fetchall("SELECT * FROM advisor_memory WHERE entity_code = ? ORDER BY updated_at DESC", (entity_code.upper(),))
        else:
            rows = self.db.fetchall("SELECT * FROM advisor_memory ORDER BY updated_at DESC")
        for r in rows:
            r["value"] = json.loads(r["value_json"])
        return rows

    def delete_memory(self, memory_id: str) -> bool:
        return self.db.execute("DELETE FROM advisor_memory WHERE id = ?", (memory_id,)) > 0

    def clear_chat_memory(self, entity_code: Optional[str] = None) -> int:
        if entity_code:
            return self.db.execute("DELETE FROM advisor_memory WHERE entity_code = ?", (entity_code.upper(),))
        return self.db.execute("DELETE FROM advisor_memory")

    # ── Proactive Diagnosis (100% deterministic offline) ────────────────────

    def diagnose(
        self,
        *,
        entity_code: str = "HOUSEHOLD_OSMAR",
        monthly_burn_brl: float = 5000.0,
        benchmark_net_annual_pct: float = 9.5,
        fx_rates: Optional[Dict[str, Optional[float]]] = None,
    ) -> Dict[str, Any]:
        """Generates up to 3 prioritized actions respecting T08 minimum data threshold and alert deduplication."""
        ent = self.svc.validate_write_entity(entity_code)
        accounts = self.svc.list_accounts(ent)
        policy = self.get_policy(ent)
        agenda = self.agenda.list_agenda(ent)
        goals = self.db.fetchall("SELECT * FROM goals WHERE entity_code = ? AND status = 'ACTIVE'", (ent,))

        # T08 Minimum Threshold Check:
        # 1) >= 1 account with observed balance
        # 2) reserve_target defined in wealth_policy
        # 3) >= 1 future obligation or active goal
        gaps: List[str] = []
        if not accounts:
            gaps.append("Nenhuma conta com saldo observado cadastrada para esta entidade.")
        if not policy or float(policy.get("reserve_target_months", 0)) <= 0:
            gaps.append("Reserva alvo não definida na política patrimonial.")
        if not agenda["items"] and not goals:
            gaps.append("Nenhum compromisso futuro (agenda) ou meta patrimonial cadastrada.")

        if gaps:
            return {
                "status": "INSUFFICIENT_DATA",
                "entity_code": ent,
                "gaps": gaps,
                "message": "Complete os dados mínimos abaixo antes que o consultor proponha ações:",
                "actions": [],
                "as_of": today_sp().isoformat(),
            }

        # Compute cash, upcoming due dates, debts, and net worth
        nw = self.wealth.compute_net_worth(entity_code=ent, fx_rates=fx_rates)
        cash_brl_cents = sum(int(a["balance_cents"]) for a in accounts if (a.get("currency") or "BRL") == "BRL")
        pending_payables_cents = sum(
            int(it["remaining_cents"]) for it in agenda["items"] if it["kind"] == "PAYABLE" and it["status_effective"] != "PAID"
        )
        debts = [it for it in agenda["items"] if it["kind"] == "DEBT" and it["status_effective"] != "PAID"]

        reserve_months = float(policy["reserve_target_months"])
        reserve_target_cents = to_cents(monthly_burn_brl * reserve_months)
        protected_cash_cents = reserve_target_cents + pending_payables_cents
        feasible_contribution_cents = max(0, cash_brl_cents - protected_cash_cents)

        actions: List[Dict[str, Any]] = []
        today_s = today_sp().isoformat()

        # Priority 1: Cash & Reserve Protection
        if cash_brl_cents < protected_cash_cents:
            shortfall_cents = protected_cash_cents - cash_brl_cents
            actions.append({
                "id": "ACT-RESERVE-PROTECT",
                "priority": 1,
                "title": "Recompor reserva de emergência e cobrir vencimentos",
                "reason": f"Caixa disponível ({format_money_ptbr(cash_brl_cents)}) está abaixo da reserva alvo ({reserve_months:g} meses = {format_money_ptbr(reserve_target_cents)}) somada aos vencimentos ({format_money_ptbr(pending_payables_cents)}).",
                "amount_brl": float(from_cents(shortfall_cents)),
                "formatted_amount": format_money_ptbr(shortfall_cents),
                "entity_code": ent,
                "horizon": "Imediato (0-3 meses)",
                "risk": "Baixo (liquidez diária)",
                "source": "Saldo observado + Política Patrimonial + Agenda",
                "reference_date": today_s,
                "alternative": "Direcionar 100% do excedente mensal para Tesouro Selic / CDB 100% CDI antes de novos aportes de risco.",
            })

        # Priority 2: High-cost Debt vs Net Return
        for d in sorted(debts, key=lambda x: float(x.get("annual_interest_rate") or 0), reverse=True):
            rate = float(d.get("annual_interest_rate") or 0)
            if rate > benchmark_net_annual_pct and feasible_contribution_cents > 0:
                pay_cents = min(feasible_contribution_cents, int(d["remaining_cents"]))
                actions.append({
                    "id": f"ACT-DEBT-{d['id']}",
                    "priority": 2,
                    "title": f"Amortizar dívida '{d['title']}' ({rate:.1f}% a.a.)",
                    "reason": f"Custo da dívida ({rate:.1f}% a.a.) supera o retorno líquido de referência ({benchmark_net_annual_pct:.1f}% a.a.).",
                    "amount_brl": float(from_cents(pay_cents)),
                    "formatted_amount": format_money_ptbr(pay_cents),
                    "entity_code": ent,
                    "horizon": "Curto prazo",
                    "risk": "Zero (redução garantida de passivo)",
                    "source": "Agenda de Passivos + Benchmark Selic Líquido",
                    "reference_date": today_s,
                    "alternative": "Manter parcela mínima e negociar portabilidade para taxa inferior ao CDI.",
                })
                break

        # Priority 3: Feasible Contribution Allocation
        if feasible_contribution_cents > 0:
            actions.append({
                "id": "ACT-CONTRIBUTE",
                "priority": 3,
                "title": "Aportar excedente após reserva e vencimentos",
                "reason": f"Após preservar {format_money_ptbr(reserve_target_cents)} de reserva e {format_money_ptbr(pending_payables_cents)} de vencimentos, restam {format_money_ptbr(feasible_contribution_cents)} elegíveis para aporte.",
                "amount_brl": float(from_cents(feasible_contribution_cents)),
                "formatted_amount": format_money_ptbr(feasible_contribution_cents),
                "entity_code": ent,
                "horizon": f"{policy['horizon_years']} anos",
                "risk": "Moderado (conforme alocação alvo)",
                "source": "Caixa Elegível + Política Patrimonial",
                "reference_date": today_s,
                "alternative": "Escalonar o aporte em 2 parcelas mensais caso a receita variável oscile.",
            })

        actions = actions[:3]

        # Deduplicate alerts against last briefing via evidence_hash
        evidence_payload = {
            "cash_brl_cents": cash_brl_cents,
            "pending_payables_cents": pending_payables_cents,
            "reserve_target_cents": reserve_target_cents,
            "debts": [(d["id"], d["remaining_cents"]) for d in debts],
            "coverage_pct": nw["coverage_pct"],
        }
        ev_hash = hashlib.sha256(json.dumps(evidence_payload, sort_keys=True).encode("utf-8")).hexdigest()[:16]
        last_brief = self.db.fetchone(
            "SELECT evidence_hash FROM advisor_briefings WHERE entity_code = ? ORDER BY created_at DESC LIMIT 1",
            (ent,),
        )
        is_duplicate_alert = bool(last_brief and last_brief["evidence_hash"] == ev_hash)

        if not is_duplicate_alert:
            self.db.execute(
                "INSERT INTO advisor_briefings (id, entity_code, evidence_hash, actions_json, summary_text, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (f"BRF-{uuid.uuid4().hex[:10]}", ent, ev_hash, json.dumps(actions, ensure_ascii=False), f"Diagnóstico {ent}", now_utc_iso()),
            )

        return {
            "status": "OK",
            "entity_code": ent,
            "cash_brl": float(from_cents(cash_brl_cents)),
            "reserve_target_brl": float(from_cents(reserve_target_cents)),
            "pending_payables_brl": float(from_cents(pending_payables_cents)),
            "feasible_contribution_brl": float(from_cents(feasible_contribution_cents)),
            "formatted_feasible_contribution": format_money_ptbr(feasible_contribution_cents),
            "net_worth": nw,
            "is_duplicate_alert": is_duplicate_alert,
            "evidence_hash": ev_hash,
            "actions": actions,
            "as_of": today_s,
        }
