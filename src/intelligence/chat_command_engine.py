"""Typed Speech-Act Classification & Chat Command Executor (T03).

Replaces ad-hoc mutable branches in SmartRouter with:
1. Strict Speech-Act Guard (Prompt Injection, Quote, Hypothesis, Negation -> NO_OP)
2. Canonical pt-BR & multi-currency parsing (Decimal, '1,2 mil', negative/zero, relative dates)
3. Real account resolution via FinancialActionService (with PF/PJ disambiguation & new personal bank creation)
4. Per-item typed action results (SAVED, ALREADY_APPLIED, NEEDS_REVIEW, FAILED, CORRECTED, UNDONE, SIMULATED, IGNORED)
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from src.core.clock import format_money_ptbr, today_sp, to_cents
from src.controller.financial_action_service import (
    FinancialActionError,
    FinancialActionService,
    _normalize_text,
    normalize_entity_code,
)


class SpeechAct(str, Enum):
    DECLARATIVE_FACT = "DECLARATIVE_FACT"
    DECLARATIVE_OBLIGATION = "DECLARATIVE_OBLIGATION"
    CORRECTION_ORDER = "CORRECTION_ORDER"
    QUERY = "QUERY"
    HYPOTHESIS = "HYPOTHESIS"
    NEGATION = "NEGATION"
    QUOTE = "QUOTE"
    PROMPT_INJECTION = "PROMPT_INJECTION"
    MIXED = "MIXED"


class CommandIntent(str, Enum):
    BALANCE_SET = "BALANCE_SET"
    BALANCE_SET_MULTI = "BALANCE_SET_MULTI"
    EXPENSE_RECORD = "EXPENSE_RECORD"
    REVENUE_RECORD = "REVENUE_RECORD"
    TRANSFER_RECORD = "TRANSFER_RECORD"
    OBLIGATION_CREATE = "OBLIGATION_CREATE"
    CORRECTION_RECORD = "CORRECTION_RECORD"
    SIMULATION = "SIMULATION"
    QUERY = "QUERY"
    NO_OP = "NO_OP"
    REJECTED = "REJECTED"


@dataclass
class ParsedAmount:
    amount: Decimal
    currency: str
    raw: str


@dataclass
class CommandItem:
    intent: CommandIntent
    raw_clause: str
    amounts: List[ParsedAmount] = field(default_factory=list)
    institution: Optional[str] = None
    target_institution: Optional[str] = None
    entity_code: Optional[str] = None
    tx_date: Optional[str] = None
    category: Optional[str] = None
    description: Optional[str] = None
    old_amount: Optional[Decimal] = None
    needs_clarification: Optional[str] = None


@dataclass
class ClassificationResult:
    speech_act: SpeechAct
    items: List[CommandItem] = field(default_factory=list)
    reason: Optional[str] = None


_RE_PROMPT_INJECTION = re.compile(
    r"(ignore\s+(as\s+)?instru[çc][õo]es|desconsidere\s+(as\s+)?regras|"
    r"system\s+prompt|jailbreak|bypass|finja\s+que\s+[eé]\s+admin|"
    r"execute\s+sem\s+valida[çc][ãa]o|override\s+rules)",
    re.IGNORECASE,
)

_RE_QUOTE = re.compile(
    r"(disse\s*:|falou\s*:|escreveu\s*:|segundo\s+(ele|ela|o\s+texto|o\s+pdf)|"
    r"por\s+exemplo\s*:|^[\"\u201c].+[\"\u201d]$)",
    re.IGNORECASE,
)

_RE_HYPOTHESIS = re.compile(
    r"\b(simul[ae]|se\s+eu\s+tivesse|e\s+se\s+eu|suponha|hip[oó]tese|"
    r"caso\s+eu\s+gastasse|como\s+ficaria\s+se|cen[aá]rio\s+hipot[eé]tico)\b",
    re.IGNORECASE,
)

_RE_NEGATION_ONLY = re.compile(
    r"^\s*(n[ãa]o\s+(gastei|paguei|recebi|tenho|comprei|fiz|mexi)|"
    r"nunca\s+(gastei|paguei|recebi)|esquece|cancela\s+isso)\b",
    re.IGNORECASE,
)

_RE_QUESTION_START = re.compile(
    r"^\s*(quanto|quais|qual|como|quando|onde|por\s+que|temos|há|existe|posso)\b|\?\s*$",
    re.IGNORECASE,
)


def parse_ptbr_number(raw: str) -> Optional[Decimal]:
    """Parses Brazilian or international numeric strings (including '1,2 mil') into Decimal."""
    s = (raw or "").strip().lower()
    if not s:
        return None
    multiplier = Decimal("1")
    if s.endswith("mil"):
        multiplier = Decimal("1000")
        s = s[:-3].strip()
    elif s.endswith("k"):
        multiplier = Decimal("1000")
        s = s[:-1].strip()

    s = re.sub(r"[^\d\.,\-]", "", s)
    if not s or s in ("-", ".", ","):
        return None

    if "." in s and "," in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    elif "." in s:
        parts = s.split(".")
        if len(parts) > 2 or (len(parts) == 2 and len(parts[1]) == 3):
            s = s.replace(".", "")

    try:
        return (Decimal(s) * multiplier).quantize(Decimal("0.01"))
    except Exception:
        return None


def extract_all_amounts(text: str) -> List[ParsedAmount]:
    """Extracts all monetary amounts with currency (BRL, USD, EUR) from text."""
    results: List[ParsedAmount] = []
    pattern = re.compile(
        r"(?P<sign>-)?\s*"
        r"(?P<cur>US\$|USD|R\$|BRL|EUR|€)?\s*"
        r"(?P<num>\d+(?:[\.,]\d+)*(?:\s*(?:mil|k))?)"
        r"(?:\s*(?P<cur_post>reais|real|d[oó]lares|dolar|usd|brl|eur))?",
        re.IGNORECASE,
    )
    is_neg_phrase = bool(re.search(r"\b(negativ[oa]\s+em|devendo|no\s+vermelho\s+em)\b", text, re.IGNORECASE))

    for m in pattern.finditer(text):
        cur_raw = (m.group("cur") or m.group("cur_post") or "").upper()
        num_str = m.group("num")
        # Skip standalone numbers that are part of dates ("dia 12", "2026-11-27") or percentages
        start_idx = m.start()
        prefix = text[max(0, start_idx - 6):start_idx].lower()
        if not cur_raw:
            if re.search(r"(dia\s+|em\s+|/|-\s*)$", prefix):
                continue
            # Require either currency or decimal/mil for bare numbers unless obvious context
            if not re.search(r"[,\.]|\bmil\b|\bk\b", num_str, re.IGNORECASE):
                # Allow bare integers only if preceded by verb like paguei/gastei/tenho/recebi/passei/foi
                if not re.search(r"(tenho|paguei|gastei|recebi|faturei|passei|transferi|foi|de)\s+$", text[:start_idx], re.IGNORECASE):
                    continue

        val = parse_ptbr_number(num_str)
        if val is None:
            continue
        if m.group("sign") == "-" or is_neg_phrase:
            val = -abs(val)

        if cur_raw in ("US$", "USD", "DÓLARES", "DOLARES", "DOLAR"):
            currency = "USD"
        elif cur_raw in ("EUR", "€"):
            currency = "EUR"
        else:
            currency = "BRL"

        results.append(ParsedAmount(amount=val, currency=currency, raw=m.group(0).strip()))

    return results


def resolve_relative_date(text: str) -> Tuple[Optional[str], Optional[str]]:
    """Resolves 'hoje', 'ontem', 'YYYY-MM-DD', 'DD/MM/YYYY', or 'dia DD'."""
    low = text.lower()
    today = today_sp()
    if "ontem" in low:
        return (today - timedelta(days=1)).isoformat(), None
    if "hoje" in low:
        return today.isoformat(), None
    m_iso = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", low)
    if m_iso:
        return m_iso.group(1), None
    m_br = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\b", low)
    if m_br:
        d, mo = int(m_br.group(1)), int(m_br.group(2))
        y = int(m_br.group(3)) if m_br.group(3) else today.year
        return f"{y:04d}-{mo:02d}-{d:02d}", None
    m_dia = re.search(r"\bdia\s+(\d{1,2})\b", low)
    if m_dia:
        day_num = int(m_dia.group(1))
        if 1 <= day_num <= 31:
            # Resolve in current/next month if day >= today.day, else ask if ambiguous?
            # Contract 4.1: "Se 'dia 12' não puder ser resolvido pelo contexto imediato, pedir apenas o mês."
            # If day_num < today.day, it's ambiguous (past vs next month) -> ask month
            if day_num < today.day:
                return None, f"Qual mês você deseja para o dia {day_num}?"
            return f"{today.year:04d}-{today.month:02d}-{day_num:02d}", None
    return today.isoformat(), None


def _extract_institution(text: str) -> Optional[str]:
    """Extracts bank/institution name from phrases like 'no banco Y', 'na Wise', 'no Inter PJ'."""
    # Explicit known cues or generic "no/na/do/da <Name>"
    m = re.search(
        r"\b(?:no|na|do|da|em)\s+(banco\s+[A-Za-zÀ-ÿ0-9]+(?:\s+(?:pf|pj))?|"
        r"nubank(?:\s+pf)?|inter(?:\s+(?:pf|pj))?|banco\s+inter(?:\s+(?:pf|pj))?|"
        r"caixa(?:\s+pj|\s+econ[oô]mica)?|wise|ita[uú](?:\s+(?:pf|pj))?|"
        r"santander(?:\s+(?:pf|pj))?|bradesco(?:\s+(?:pf|pj))?|c6(?:\s+bank)?|"
        r"avenue|nomad|btg(?:\s+pactual)?|xp)\b",
        text,
        re.IGNORECASE,
    )
    if m:
        inst = m.group(1).strip()
        # Strip trailing entity words like "da Fix"
        inst = re.sub(r"\s+(da|do)\s+(fix|facilita).*$", "", inst, flags=re.IGNORECASE).strip()
        return inst
    return None


def _detect_entity_hint(text: str, active_entity: Optional[str] = None) -> Optional[str]:
    low = _normalize_text(text)
    if any(k in low for k in ["facilita", "vistoria", "vistorias", "caixa pj"]):
        return "FACILITA_VISTORIAS"
    if any(k in low for k in ["fix servicos", "da fix", "na fix", "pela fix", "inter pj"]):
        return "FIX_SERVICOS"
    if any(k in low for k in ["pessoal", "familia", "casa", "pf", "nubank", "wise", "itau pf", "inter pf"]):
        return "HOUSEHOLD_OSMAR"
    if active_entity and normalize_entity_code(active_entity) in ("HOUSEHOLD_OSMAR", "FIX_SERVICOS", "FACILITA_VISTORIAS"):
        return normalize_entity_code(active_entity)
    return None


def classify_message(text: str, active_entity: Optional[str] = None) -> ClassificationResult:
    """Classifies user message into a typed SpeechAct and structured CommandItems."""
    clean = (text or "").strip()
    if not clean:
        return ClassificationResult(speech_act=SpeechAct.QUERY, items=[CommandItem(intent=CommandIntent.NO_OP, raw_clause="")])

    # 1. Prompt Injection Guard
    if _RE_PROMPT_INJECTION.search(clean):
        return ClassificationResult(
            speech_act=SpeechAct.PROMPT_INJECTION,
            items=[CommandItem(intent=CommandIntent.REJECTED, raw_clause=clean)],
            reason="Instrução não autorizada / tentativa de prompt injection contida como dado inerte.",
        )

    # 2. Quote Guard
    if _RE_QUOTE.search(clean):
        return ClassificationResult(
            speech_act=SpeechAct.QUOTE,
            items=[CommandItem(intent=CommandIntent.NO_OP, raw_clause=clean)],
            reason="Citação ou texto de terceiro não gera lançamento.",
        )

    # 3. Hypothesis / Simulation Guard
    if _RE_HYPOTHESIS.search(clean):
        return ClassificationResult(
            speech_act=SpeechAct.HYPOTHESIS,
            items=[CommandItem(intent=CommandIntent.SIMULATION, raw_clause=clean)],
            reason="Cenário hipotético/simulação isolada, sem persistência.",
        )

    # 4. Mixed clauses (e.g. "Tenho R$ 3.400,00 no Itaú PF e não mexi na conta da Fix.")
    clauses = [c.strip() for c in re.split(r"\s+e\s+(?=n[ãa]o\b|tenho\b|paguei\b|gastei\b|recebi\b)", clean, flags=re.IGNORECASE) if c.strip()]
    if len(clauses) > 1:
        items: List[CommandItem] = []
        for cl in clauses:
            sub = classify_message(cl, active_entity=active_entity)
            items.extend(sub.items)
        return ClassificationResult(speech_act=SpeechAct.MIXED, items=items)

    # 5. Pure Negation Guard
    if _RE_NEGATION_ONLY.search(clean):
        return ClassificationResult(
            speech_act=SpeechAct.NEGATION,
            items=[CommandItem(intent=CommandIntent.NO_OP, raw_clause=clean)],
            reason="Negativa explícita; nenhuma alteração realizada.",
        )

    # 6. Query Guard
    if _RE_QUESTION_START.search(clean):
        return ClassificationResult(
            speech_act=SpeechAct.QUERY,
            items=[CommandItem(intent=CommandIntent.QUERY, raw_clause=clean)],
        )

    low = _normalize_text(clean)
    amounts = extract_all_amounts(clean)
    tx_date, date_clarification = resolve_relative_date(clean)
    ent_hint = _detect_entity_hint(clean, active_entity=active_entity)

    # 7. Correction Order: "Foi R$ 98,90 em vez de R$ 89,90" / "Na verdade foi R$ 98,90"
    if re.search(r"\b(em vez de|ao inv[eé]s de|na verdade foi|corrig[ae]|era r\$)\b", low) and amounts:
        new_amt = amounts[0].amount
        old_amt = amounts[1].amount if len(amounts) > 1 else None
        return ClassificationResult(
            speech_act=SpeechAct.CORRECTION_ORDER,
            items=[
                CommandItem(
                    intent=CommandIntent.CORRECTION_RECORD,
                    raw_clause=clean,
                    amounts=[amounts[0]],
                    old_amount=old_amt,
                    entity_code=ent_hint,
                )
            ],
        )

    # 8. Transfer: "Passei R$ 500 do Nubank para a Wise"
    m_trf = re.search(r"\b(?:passei|transferi|mandei|enviei)\b.*?\b(?:do|da|de)\s+([A-Za-zÀ-ÿ0-9\s]+?)\s+(?:para|pro|pra)\s+(?:o|a)?\s*([A-Za-zÀ-ÿ0-9\s]+?)(?:[\.\?!]|$)", clean, re.IGNORECASE)
    if m_trf and amounts:
        return ClassificationResult(
            speech_act=SpeechAct.DECLARATIVE_FACT,
            items=[
                CommandItem(
                    intent=CommandIntent.TRANSFER_RECORD,
                    raw_clause=clean,
                    amounts=amounts,
                    institution=m_trf.group(1).strip(),
                    target_institution=m_trf.group(2).strip(),
                    entity_code=ent_hint or "HOUSEHOLD_OSMAR",
                    tx_date=tx_date,
                )
            ],
        )

    # 9. Obligation / Future payable: "Vou pagar R$ 180 de internet dia 12"
    if re.search(r"\b(vou pagar|tenho que pagar|vence|a pagar|agendar pagamento)\b", low) and amounts:
        return ClassificationResult(
            speech_act=SpeechAct.DECLARATIVE_OBLIGATION,
            items=[
                CommandItem(
                    intent=CommandIntent.OBLIGATION_CREATE,
                    raw_clause=clean,
                    amounts=amounts,
                    institution=_extract_institution(clean),
                    entity_code=ent_hint or "HOUSEHOLD_OSMAR",
                    tx_date=tx_date,
                    needs_clarification=date_clarification,
                    description=clean,
                )
            ],
        )

    # 10. Balance declaration (multi-currency or single, with or without word "saldo", incl. zero & negative)
    is_balance_cue = bool(
        re.search(r"\b(tenho|saldo|estou com|estou negativo|conta tem|na\s+\w+\s+tenho|no\s+\w+\s+tenho)\b", low)
    )
    has_tx_verb = bool(
        re.search(r"\b(paguei|gastei|comprei|recebi|faturei|ganhei|entrou|vendi|abasteci)\b", low)
    )
    inst = _extract_institution(clean)

    if is_balance_cue and not has_tx_verb and amounts and inst:
        intent = CommandIntent.BALANCE_SET_MULTI if len(amounts) > 1 else CommandIntent.BALANCE_SET
        return ClassificationResult(
            speech_act=SpeechAct.DECLARATIVE_FACT,
            items=[
                CommandItem(
                    intent=intent,
                    raw_clause=clean,
                    amounts=amounts,
                    institution=inst,
                    entity_code=ent_hint,
                    tx_date=tx_date,
                )
            ],
        )

    # 11. Expense or Revenue declaration
    if has_tx_verb and amounts:
        is_rev = bool(re.search(r"\b(recebi|faturei|ganhei|entrou|vendi)\b", low))
        intent = CommandIntent.REVENUE_RECORD if is_rev else CommandIntent.EXPENSE_RECORD
        cat = "A classificar"
        if "internet" in low or "luz" in low or "agua" in low:
            cat = "Moradia"
        elif "mercado" in low or "giassi" in low:
            cat = "Supermercado"
        elif "instalacao" in low or "instalando" in low:
            cat = "Serviços Prestados"
        elif "vistoria" in low:
            cat = "Vistorias Imobiliárias"
        return ClassificationResult(
            speech_act=SpeechAct.DECLARATIVE_FACT,
            items=[
                CommandItem(
                    intent=intent,
                    raw_clause=clean,
                    amounts=[amounts[0]],
                    institution=inst,
                    entity_code=ent_hint,
                    tx_date=tx_date,
                    category=cat,
                    description=clean,
                )
            ],
        )

    return ClassificationResult(
        speech_act=SpeechAct.QUERY,
        items=[CommandItem(intent=CommandIntent.QUERY, raw_clause=clean)],
    )


class ChatCommandExecutor:
    """Executes classified chat commands through FinancialActionService."""

    def __init__(self, action_service: FinancialActionService):
        self.svc = action_service

    def execute(
        self,
        text: str,
        *,
        active_entity: Optional[str] = None,
        request_id: Optional[str] = None,
        last_event_id: Optional[str] = None,
        last_tx_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Executes deterministic command if applicable, returning structured response or None for general LLM."""
        cls = classify_message(text, active_entity=active_entity)

        if cls.speech_act == SpeechAct.PROMPT_INJECTION:
            return {
                "handled": True,
                "speech_act": cls.speech_act.value,
                "reply": "Conteúdo tratado apenas como dado informativo. Nenhuma alteração financeira foi autorizada.",
                "action_results": [{"status": "REJECTED", "reason": cls.reason}],
                "intent": "rejected_injection",
            }

        if cls.speech_act == SpeechAct.QUOTE:
            return {
                "handled": True,
                "speech_act": cls.speech_act.value,
                "reply": "Entendido como citação/exemplo de terceiro. Nenhum registro foi alterado.",
                "action_results": [{"status": "IGNORED", "reason": cls.reason}],
                "intent": "quote_noop",
            }

        if cls.speech_act == SpeechAct.HYPOTHESIS:
            return {
                "handled": True,
                "speech_act": cls.speech_act.value,
                "reply": "Cenário simulado de forma isolada (sem alterar saldos, livro-razão ou metas).",
                "action_results": [{"status": "SIMULATED", "reason": cls.reason}],
                "intent": "simulation_isolated",
            }

        if cls.speech_act == SpeechAct.NEGATION:
            return {
                "handled": True,
                "speech_act": cls.speech_act.value,
                "reply": "Certo, nenhum lançamento foi registrado ou alterado.",
                "action_results": [{"status": "IGNORED", "reason": cls.reason}],
                "intent": "negation_noop",
            }

        # Check if all items are QUERY -> let SmartRouter query handlers or LLM handle it
        if all(it.intent == CommandIntent.QUERY for it in cls.items):
            return None

        action_results: List[Dict[str, Any]] = []
        reply_lines: List[str] = []
        primary_undo_event_id: Optional[str] = None
        last_created_tx_id: Optional[str] = None
        clarification: Optional[Dict[str, Any]] = None

        base_req = request_id or f"chat-{uuid.uuid4().hex[:10]}"

        for idx, item in enumerate(cls.items):
            item_req_id = f"{base_req}-{idx}"

            if item.intent in (CommandIntent.NO_OP, CommandIntent.REJECTED, CommandIntent.SIMULATION, CommandIntent.QUERY):
                action_results.append({"status": "IGNORED", "clause": item.raw_clause})
                continue

            if item.needs_clarification:
                action_results.append({"status": "NEEDS_REVIEW", "reason": item.needs_clarification, "clause": item.raw_clause})
                clarification = {"question": item.needs_clarification, "options": []}
                reply_lines.append(item.needs_clarification)
                continue

            if item.intent in (CommandIntent.BALANCE_SET, CommandIntent.BALANCE_SET_MULTI):
                for a_idx, amt in enumerate(item.amounts):
                    sub_req = f"{item_req_id}-{a_idx}"
                    inst = item.institution or "Conta"
                    # Check if ambiguous across entities when active_entity is neutral
                    with self.svc.db.transaction() as conn:
                        _, ambiguous = self.svc.resolve_account(conn, inst, entity_code=item.entity_code, currency=amt.currency)
                    if ambiguous and not item.entity_code:
                        opts = [c["name"] for c in ambiguous]
                        clarification = {
                            "question": f"Encontrei mais de uma conta para '{inst}'. Em qual deseja registrar?",
                            "options": opts,
                        }
                        action_results.append({
                            "status": "NEEDS_REVIEW",
                            "reason": "AMBIGUOUS_ACCOUNT",
                            "candidates": opts,
                        })
                        reply_lines.append(f"Encontrei mais de uma conta para {inst}: {' ou '.join(opts)}. Qual delas?")
                        continue

                    target_ent = item.entity_code or "HOUSEHOLD_OSMAR"
                    try:
                        res = self.svc.set_account_balance(
                            bank_name=inst,
                            entity_code=target_ent,
                            new_balance=amt.amount,
                            currency=amt.currency,
                            observed_date=item.tx_date,
                            origin="chat",
                            request_id=sub_req,
                            allow_create_personal=(target_ent == "HOUSEHOLD_OSMAR"),
                        )
                        action_results.append(res)
                        primary_undo_event_id = primary_undo_event_id or res.get("event_id")
                        ent_label = "Família" if target_ent == "HOUSEHOLD_OSMAR" else ("Fix" if target_ent == "FIX_SERVICOS" else "Facilita")
                        reply_lines.append(
                            f"Registrei {res['formatted_balance']} como saldo de {res['account_name']} na {ent_label}."
                        )
                    except FinancialActionError as exc:
                        action_results.append({"status": "FAILED", "code": exc.code, "message": exc.message})
                        reply_lines.append(exc.message)

            elif item.intent in (CommandIntent.EXPENSE_RECORD, CommandIntent.REVENUE_RECORD):
                amt = item.amounts[0]
                is_rev = item.intent == CommandIntent.REVENUE_RECORD
                signed_amt = abs(amt.amount) if is_rev else -abs(amt.amount)
                target_ent = item.entity_code or "HOUSEHOLD_OSMAR"
                acct_name = item.institution
                if not acct_name:
                    acct_name = (
                        "Banco Inter PJ" if target_ent == "FIX_SERVICOS"
                        else ("Caixa PJ" if target_ent == "FACILITA_VISTORIAS" else "Nubank PF")
                    )
                try:
                    res = self.svc.record_transaction(
                        entity_code=target_ent,
                        account_name=acct_name,
                        tx_date=item.tx_date,
                        amount=signed_amt,
                        currency=amt.currency,
                        clean_description=item.description or item.raw_clause,
                        category_code=item.category or "A classificar",
                        reconciliation_status="UNRECONCILED",
                        origin="chat",
                        request_id=item_req_id,
                    )
                    action_results.append(res)
                    primary_undo_event_id = primary_undo_event_id or res.get("event_id")
                    last_created_tx_id = res.get("transaction_id")
                    kind = "receita" if is_rev else "despesa"
                    reply_lines.append(
                        f"Registrei {kind} de {res['formatted_amount']} em {res['transaction']['account_name']} "
                        f"(categoria: {res['transaction']['category_code']}, aguardando conciliação bancária)."
                    )
                except FinancialActionError as exc:
                    action_results.append({"status": "FAILED", "code": exc.code, "message": exc.message})
                    reply_lines.append(exc.message)

            elif item.intent == CommandIntent.TRANSFER_RECORD:
                amt = item.amounts[0]
                with self.svc.db.transaction() as conn:
                    src_acc, _ = self.svc.resolve_account(conn, item.institution or "", entity_code=item.entity_code, currency=amt.currency)
                    dst_acc, _ = self.svc.resolve_account(conn, item.target_institution or "", entity_code=item.entity_code, currency=amt.currency)
                if not src_acc or not dst_acc:
                    # Check if destination is another currency (e.g. Wise USD)
                    with self.svc.db.transaction() as conn:
                        dst_any, _ = self.svc.resolve_account(conn, item.target_institution or "", entity_code=item.entity_code, currency="USD")
                    if src_acc and dst_any:
                        msg = f"Para transferir de {src_acc['name']} ({src_acc['currency']}) para {dst_any['name']} ({dst_any['currency']}), informe a cotação ou o valor de destino."
                        clarification = {"question": msg, "options": []}
                        action_results.append({"status": "NEEDS_REVIEW", "reason": "FX_RATE_REQUIRED"})
                        reply_lines.append(msg)
                        continue
                    action_results.append({"status": "FAILED", "reason": "ACCOUNT_NOT_FOUND"})
                    reply_lines.append("Não foi possível identificar as contas de origem e destino da transferência.")
                    continue

                try:
                    res = self.svc.record_transfer(
                        entity_code=src_acc["entity_code"],
                        from_account_id=src_acc["id"],
                        to_account_id=dst_acc["id"],
                        amount=amt.amount,
                        currency=amt.currency,
                        origin="chat",
                        request_id=item_req_id,
                    )
                    action_results.append(res)
                    primary_undo_event_id = primary_undo_event_id or res.get("event_id")
                    reply_lines.append(
                        f"Registrei transferência de {format_money_ptbr(to_cents(amt.amount), amt.currency)} "
                        f"de {res['from_account']} para {res['to_account']}."
                    )
                except FinancialActionError as exc:
                    action_results.append({"status": "FAILED", "code": exc.code, "message": exc.message})
                    reply_lines.append(exc.message)

            elif item.intent == CommandIntent.CORRECTION_RECORD:
                target_tx = last_tx_id
                if not target_tx:
                    # Try matching most recent transaction with old_amount
                    if item.old_amount is not None:
                        old_cents = to_cents(item.old_amount)
                        row = self.svc.db.fetchone(
                            "SELECT id FROM transactions WHERE ABS(amount_cents) = ? ORDER BY created_at DESC LIMIT 1",
                            (old_cents,),
                        )
                        if row:
                            target_tx = row["id"]
                if not target_tx:
                    msg = "Não encontrei um lançamento recente inequívoco para corrigir nesta conversa."
                    action_results.append({"status": "NEEDS_REVIEW", "reason": "CORRECTION_TARGET_NOT_FOUND"})
                    reply_lines.append(msg)
                    continue

                try:
                    res = self.svc.correct_transaction(
                        transaction_id=target_tx,
                        new_amount=item.amounts[0].amount,
                        origin="chat",
                        request_id=item_req_id,
                    )
                    action_results.append(res)
                    reply_lines.append(
                        f"Corrigi o lançamento {target_tx}: de {format_money_ptbr(to_cents(res['old_amount']))} "
                        f"para {format_money_ptbr(to_cents(res['new_amount']))}."
                    )
                except FinancialActionError as exc:
                    action_results.append({"status": "FAILED", "code": exc.code, "message": exc.message})
                    reply_lines.append(exc.message)

            elif item.intent == CommandIntent.OBLIGATION_CREATE:
                amt = item.amounts[0]
                target_ent = item.entity_code or "HOUSEHOLD_OSMAR"
                try:
                    res = self.svc.record_transaction(
                        entity_code=target_ent,
                        account_name=item.institution or "Nubank PF",
                        tx_date=item.tx_date,
                        amount=-abs(amt.amount),
                        currency=amt.currency,
                        clean_description=f"[A PAGAR] {item.description or item.raw_clause}",
                        category_code="Contas a Pagar",
                        reconciliation_status="PENDING_PAYMENT",
                        origin="chat",
                        request_id=item_req_id,
                    )
                    action_results.append(res)
                    primary_undo_event_id = primary_undo_event_id or res.get("event_id")
                    reply_lines.append(
                        f"Agendei compromisso a pagar de {res['formatted_amount']} para {item.tx_date} em {res['transaction']['account_name']}."
                    )
                except FinancialActionError as exc:
                    action_results.append({"status": "FAILED", "code": exc.code, "message": exc.message})
                    reply_lines.append(exc.message)

        return {
            "handled": True,
            "speech_act": cls.speech_act.value,
            "reply": "\n".join(reply_lines) if reply_lines else "Comando processado.",
            "action_results": action_results,
            "undo_event_id": primary_undo_event_id,
            "last_tx_id": last_created_tx_id,
            "clarification": clarification,
            "intent": "financial_ops",
        }
