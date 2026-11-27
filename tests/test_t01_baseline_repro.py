"""T01 Baseline Reproduction & Fixture Verification Tests."""
from __future__ import annotations

import json
from pathlib import Path

from tests.fixtures.synthetic_family import build_synthetic_data_dir, fixed_clock
from src.intelligence.nlp_transaction_parser import parse_balance_list


def test_acceptance_phrases_fixture_is_valid():
    fixture_path = Path("tests/fixtures/phrases_acceptance.json")
    assert fixture_path.exists()
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    phrases = data["phrases"]
    assert len(phrases) >= 20
    ids = [p["id"] for p in phrases]
    assert len(ids) == len(set(ids))


def test_synthetic_family_fixture_isolation(tmp_path):
    env = build_synthetic_data_dir(tmp_path / "ofo_t01")
    accounts = json.loads(env["accounts_file"].read_text(encoding="utf-8"))
    entity_codes = {a["entity_code"] for a in accounts}
    assert entity_codes == {"HOUSEHOLD_OSMAR", "FIX_SERVICOS", "FACILITA_VISTORIAS"}
    currencies = {a["currency"] for a in accounts}
    assert {"BRL", "USD"}.issubset(currencies)

    # Verify same-bank PF/PJ distinction
    inter_accounts = [a for a in accounts if a["bank_name"] == "Banco Inter"]
    assert len(inter_accounts) == 2
    assert {a["entity_code"] for a in inter_accounts} == {"HOUSEHOLD_OSMAR", "FIX_SERVICOS"}

    clk = fixed_clock("2026-11-27T23:55:00-03:00")
    assert clk().strftime("%Y-%m-%d") == "2026-11-27"


def test_t01_repro_legacy_parser_gaps_documented():
    """Documents the exact legacy behavior of parse_balance_list() before T03 fixes."""
    # Legacy parser requires explicit balance cue for single account and hardcoded aliases
    assert parse_balance_list("Tenho R$ 1.250,00 no banco Y.") is None
    assert parse_balance_list("Tenho R$ 1.250,00 no Nubank.") is None
    assert parse_balance_list("Tenho US$ 350 na Wise.") is None
    # Legacy parser false-positive on simulation with 'saldo'
    sim = parse_balance_list("Simule se eu tivesse R$ 2.000 de saldo no Nubank.")
    assert sim is not None and sim[0]["account_id"] == "nubank_pf"
