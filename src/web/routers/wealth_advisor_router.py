"""Unified API Router for Agenda/Cards (T05), Wealth (T06), Lab (T07), Proactive Advisor (T08), and Inbox/Portability (T09-T11)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from src.controller.financial_action_service import FinancialActionError
from src.controller.agenda_card_service import AgendaCardService
from src.controller.wealth_service import WealthService
from src.controller.planning_lab_service import PlanningLabService
from src.controller.proactive_advisor_service import ProactiveAdvisorService
from src.controller.inbox_rules_service import InboxRulesService
from src.web.deps import get_financial_action_service

router = APIRouter(tags=["wealth_advisor"])


class ObligationCreateReq(BaseModel):
    entity_code: str
    kind: str = "PAYABLE"
    title: str
    amount: float
    due_date: str
    counterparty: str = ""
    account_id: Optional[str] = None
    currency: str = "BRL"
    annual_interest_rate: Optional[float] = None


class GoalCreateReq(BaseModel):
    entity_code: str = "HOUSEHOLD_OSMAR"
    name: str
    target_amount: float
    target_date: str
    reserved_amount: float = 0.0
    currency: str = "BRL"


class ScenarioRunReq(BaseModel):
    initial_cash: float
    monthly_income: float
    monthly_expenses: float
    monthly_debt_service: float = 0.0
    reserve_target_months: float = 6.0
    nominal_annual_return_pct: float = 11.25
    annual_inflation_pct: float = 4.5
    income_tax_pct: float = 15.0
    fee_pct: float = 0.2
    horizon_months: int = 12
    goal_target_amount: Optional[float] = None


class PolicyUpsertReq(BaseModel):
    entity_code: str = "HOUSEHOLD_OSMAR"
    reserve_target_months: float = 6.0
    working_capital_amount: float = 0.0
    horizon_years: int = 5
    planned_monthly_contribution: float = 0.0
    max_single_asset_pct: float = 25.0
    max_fx_exposure_pct: float = 40.0


class AndroidNotifReq(BaseModel):
    entity_code: str = "HOUSEHOLD_OSMAR"
    app_package: str
    notification_id: str
    title: str
    body: str


@router.get("/api/agenda")
async def get_agenda(entity_code: Optional[str] = None):
    svc = get_financial_action_service()
    return AgendaCardService(svc).list_agenda(entity_code)


@router.post("/api/agenda/obligations")
async def create_obligation(req: ObligationCreateReq):
    svc = get_financial_action_service()
    try:
        return AgendaCardService(svc).create_obligation(**req.model_dump())
    except FinancialActionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.post("/api/agenda/obligations/{obligation_id}/settle")
async def settle_obligation(obligation_id: str, paid_amount: Optional[float] = None):
    svc = get_financial_action_service()
    try:
        return AgendaCardService(svc).settle_obligation(obligation_id=obligation_id, paid_amount=paid_amount)
    except FinancialActionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/api/wealth/net-worth")
async def get_net_worth(entity_code: Optional[str] = None):
    svc = get_financial_action_service()
    return WealthService(svc).compute_net_worth(entity_code=entity_code)


@router.get("/api/planning/goals")
async def get_goals(entity_code: Optional[str] = None):
    svc = get_financial_action_service()
    return PlanningLabService(svc).list_goals_with_free_cash(entity_code)


@router.post("/api/planning/goals")
async def create_goal(req: GoalCreateReq):
    svc = get_financial_action_service()
    try:
        return PlanningLabService(svc).upsert_goal(**req.model_dump())
    except FinancialActionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.post("/api/planning/scenarios")
async def run_scenarios(req: ScenarioRunReq):
    svc = get_financial_action_service()
    return PlanningLabService(svc).run_scenarios(**req.model_dump())


@router.post("/api/advisor/policy")
async def upsert_policy(req: PolicyUpsertReq):
    svc = get_financial_action_service()
    try:
        return ProactiveAdvisorService(svc).upsert_policy(**req.model_dump())
    except FinancialActionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/api/advisor/diagnose")
async def diagnose_wealth(entity_code: str = "HOUSEHOLD_OSMAR", monthly_burn_brl: float = 5000.0):
    svc = get_financial_action_service()
    try:
        return ProactiveAdvisorService(svc).diagnose(entity_code=entity_code, monthly_burn_brl=monthly_burn_brl)
    except FinancialActionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/api/advisor/memory")
async def list_advisor_memory(entity_code: Optional[str] = None):
    svc = get_financial_action_service()
    return {"items": ProactiveAdvisorService(svc).list_memory(entity_code)}


@router.delete("/api/advisor/memory")
async def clear_advisor_memory(entity_code: Optional[str] = None):
    svc = get_financial_action_service()
    deleted = ProactiveAdvisorService(svc).clear_chat_memory(entity_code)
    return {"deleted": deleted}


@router.get("/api/export/snapshot")
async def export_snapshot(entity_code: Optional[str] = None):
    svc = get_financial_action_service()
    return InboxRulesService(svc).export_structured_snapshot(entity_code)


@router.post("/api/inbox/android-notification")
async def ingest_android_notification(req: AndroidNotifReq):
    svc = get_financial_action_service()
    try:
        return InboxRulesService(svc).ingest_android_notification(**req.model_dump())
    except FinancialActionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
