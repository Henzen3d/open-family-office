"""Synthetic isolated test environment for OpenFamilyOffice (T01).

Provides distinct fixtures for Família (HOUSEHOLD_OSMAR), Fix (FIX_SERVICOS),
and Facilita (FACILITA_VISTORIAS), including:
- Same-bank PF/PJ accounts (Banco Inter PF & Banco Inter PJ)
- Multi-currency accounts (Wise USD & Wise BRL)
- Closed accounting month (2026-09)
- Linked receipt & statement transactions
- Two genuine purchases of the exact same amount on the same day
- Injectable clock (America/Sao_Paulo)
"""
from __future__ import annotations

import csv
import json
from datetime import datetime, date, timezone, timedelta
from pathlib import Path
from typing import Any, Dict

try:
    from zoneinfo import ZoneInfo
    SAO_PAULO_TZ = ZoneInfo("America/Sao_Paulo")
except Exception:
    SAO_PAULO_TZ = timezone(timedelta(hours=-3), name="America/Sao_Paulo")


def fixed_clock(dt_str: str = "2026-11-27T14:30:00-03:00"):
    """Returns a deterministic clock callable in America/Sao_Paulo."""
    fixed_dt = datetime.fromisoformat(dt_str)
    if fixed_dt.tzinfo is None:
        fixed_dt = fixed_dt.replace(tzinfo=SAO_PAULO_TZ)
    return lambda: fixed_dt


def build_synthetic_data_dir(base_dir: Path) -> Dict[str, Any]:
    """Populates a temporary DATA_DIR with isolated synthetic fixtures."""
    base_dir.mkdir(parents=True, exist_ok=True)
    (base_dir / "ledger").mkdir(parents=True, exist_ok=True)
    (base_dir / "receipts").mkdir(parents=True, exist_ok=True)
    (base_dir / "portfolio").mkdir(parents=True, exist_ok=True)
    (base_dir / "governance").mkdir(parents=True, exist_ok=True)
    (base_dir / "config").mkdir(parents=True, exist_ok=True)
    (base_dir / "macro_cache").mkdir(parents=True, exist_ok=True)

    accounts = [
        {
            "id": "nubank_pf",
            "name": "Nubank PF",
            "bank_name": "Nubank",
            "entity_code": "HOUSEHOLD_OSMAR",
            "holder": "Casal (Osmar & Vera)",
            "purpose": "Reserva Familiar & Gastos Domésticos",
            "currency": "BRL",
            "balance": 10000.00,
            "account_type": "CHECKING",
            "color": "indigo",
            "active": True,
            "last_adjusted_at": "2026-11-01T12:00:00+00:00",
            "notes": "Conta familiar principal",
        },
        {
            "id": "inter_pf",
            "name": "Banco Inter PF",
            "bank_name": "Banco Inter",
            "entity_code": "HOUSEHOLD_OSMAR",
            "holder": "Osmar (PF)",
            "purpose": "Conta Pessoal Inter",
            "currency": "BRL",
            "balance": 2500.00,
            "account_type": "CHECKING",
            "color": "emerald",
            "active": True,
            "last_adjusted_at": "2026-11-01T12:00:00+00:00",
            "notes": "Mesmo banco em PF",
        },
        {
            "id": "inter_pj",
            "name": "Banco Inter PJ",
            "bank_name": "Banco Inter",
            "entity_code": "FIX_SERVICOS",
            "holder": "Fix Serviços MEI (Osmar)",
            "purpose": "Operacional MEI Fix",
            "currency": "BRL",
            "balance": 15000.00,
            "account_type": "CHECKING",
            "color": "amber",
            "active": True,
            "last_adjusted_at": "2026-11-01T12:00:00+00:00",
            "notes": "Mesmo banco em PJ",
        },
        {
            "id": "caixa_pj",
            "name": "Caixa PJ",
            "bank_name": "Caixa Econômica",
            "entity_code": "FACILITA_VISTORIAS",
            "holder": "Facilita Vistorias MEI (Vera)",
            "purpose": "Operacional MEI Facilita",
            "currency": "BRL",
            "balance": 8000.00,
            "account_type": "CHECKING",
            "color": "rose",
            "active": True,
            "last_adjusted_at": "2026-11-01T12:00:00+00:00",
            "notes": "Conta PJ Facilita",
        },
        {
            "id": "wise_usd",
            "name": "Wise USD",
            "bank_name": "Wise",
            "entity_code": "HOUSEHOLD_OSMAR",
            "holder": "Casal (Osmar & Vera)",
            "purpose": "Reserva Internacional USD",
            "currency": "USD",
            "balance": 500.00,
            "account_type": "CHECKING",
            "color": "sky",
            "active": True,
            "last_adjusted_at": "2026-11-01T12:00:00+00:00",
            "notes": "Subconta Wise USD",
        },
    ]
    accounts_file = base_dir / "accounts.json"
    accounts_file.write_text(json.dumps(accounts, indent=2, ensure_ascii=False), encoding="utf-8")

    # Ledger CSV with closed month (2026-09), linked receipt, and two genuine purchases of same value
    tx_rows = [
        ["id", "entity_code", "account_name", "date", "amount", "currency", "raw_description", "clean_description", "category_code", "counterparty", "is_transfer", "transfer_pair_id", "reconciliation_status", "notes"],
        ["TX-CLOSED-01", "FIX_SERVICOS", "Banco Inter PJ", "2026-09-15", "3200.00", "BRL", "PIX CLIENTE ALPHA", "Serviço Elétrico Residencial", "Serviços Prestados", "Cliente Alpha", "false", "", "RECONCILED", "Mês fechado 2026-09"],
        ["TX-RCP-LINKED-01", "HOUSEHOLD_OSMAR", "Nubank PF", "2026-11-10", "-189.90", "BRL", "SUPERMERCADO GIASSI", "Compras Supermercado Giassi", "Supermercado", "Giassi", "false", "", "RECONCILED", "[RECEIPT_ID: rcp-syn-001]"],
        ["TX-SAME-AMT-01", "HOUSEHOLD_OSMAR", "Nubank PF", "2026-11-20", "-45.00", "BRL", "CAFE PADARIA MANHA", "Café Padaria", "Alimentação", "Padaria Central", "false", "", "CONFIRMED", "Compra genuína 1"],
        ["TX-SAME-AMT-02", "HOUSEHOLD_OSMAR", "Nubank PF", "2026-11-20", "-45.00", "BRL", "CAFE PADARIA TARDE", "Café Padaria Tarde", "Alimentação", "Padaria Central", "false", "", "CONFIRMED", "Compra genuína 2 mesmo valor"],
        ["TX-FAC-01", "FACILITA_VISTORIAS", "Caixa PJ", "2026-11-18", "480.00", "BRL", "TED IMOBILIARIA SUL", "Vistoria Imóvel Centro", "Vistorias Imobiliárias", "Imobiliária Sul", "false", "", "CONFIRMED", "Receita Facilita"],
    ]
    tx_file = base_dir / "ledger" / "transactions.csv"
    with open(tx_file, "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerows(tx_rows)

    receipts = [
        {
            "id": "rcp-syn-001",
            "entity_code": "HOUSEHOLD_OSMAR",
            "image_storage_path": "receipts/giassi_syn.jpg",
            "merchant_name": "Supermercado Giassi",
            "issue_date": "2026-11-10",
            "total_amount": 189.90,
            "tax_amount": 0.0,
            "discount_amount": 0.0,
            "payment_method": "CREDIT_CARD",
            "matched_transaction_id": "TX-RCP-LINKED-01",
            "confidence_score": 0.98,
            "source_channel": "CAMERA_PHOTO",
            "parser_engine": "SYNTHETIC_FIXTURE",
            "items": [],
        }
    ]
    (base_dir / "receipts" / "receipts_db.json").write_text(json.dumps(receipts, indent=2), encoding="utf-8")

    # Closed period marker
    (base_dir / "governance" / "closed_periods.json").write_text(
        json.dumps({"closed_periods": ["2026-09"]}, indent=2), encoding="utf-8"
    )

    # Empty providers to force deterministic local behavior without external network
    (base_dir / "providers.json").write_text("[]", encoding="utf-8")

    # Market cache fixture
    market_cache = {
        "updated_at": "2026-11-27T12:00:00+00:00",
        "rates": {
            "SELIC": {"value": 11.25, "source": "BCB_SYNTHETIC"},
            "IPCA_12M": {"value": 4.5, "source": "IBGE_SYNTHETIC"},
            "PTAX": {"value": 5.75, "source": "BCB_SYNTHETIC"},
        },
        "fx": {"USD_BRL": 5.75, "EUR_BRL": 6.10},
        "indices": {},
    }
    (base_dir / "macro_cache" / "market_overview.json").write_text(json.dumps(market_cache), encoding="utf-8")

    return {
        "data_dir": base_dir,
        "accounts_file": accounts_file,
        "tx_file": tx_file,
        "closed_periods": ["2026-09"],
    }
