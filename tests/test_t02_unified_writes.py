"""T02 Unified Transactional Write Service, Migration & Audit Trail Tests."""
from __future__ import annotations

import pytest
from decimal import Decimal
from pathlib import Path

from src.core.clock import set_clock
from src.controller.financial_action_service import (
    FinancialActionService,
    FinancialActionError,
    IdempotencyConflictError,
    ReadOnlyCutoverError,
    ScopeViolationError,
    VersionConflictError,
)
from src.database.db import DatabaseManager
from src.database.migration_from_csv import CsvToSqliteMigrator
from tests.fixtures.synthetic_family import build_synthetic_data_dir, fixed_clock


@pytest.fixture
def isolated_service(tmp_path):
    set_clock(fixed_clock("2026-11-27T14:30:00-03:00"))
    env = build_synthetic_data_dir(tmp_path / "t02_data")
    db = DatabaseManager(tmp_path / "t02_data" / "openfamilyoffice.db")
    migrator = CsvToSqliteMigrator(data_dir=env["data_dir"], db_manager=db)
    migrator.run_migration(force=False)
    svc = FinancialActionService(db=db, data_dir=env["data_dir"])
    yield svc, db, migrator, env
    set_clock(None)


def test_idempotency_same_key_same_payload_and_conflict(isolated_service):
    svc, db, _, _ = isolated_service

    res1 = svc.set_account_balance(
        bank_name="Banco Y",
        entity_code="HOUSEHOLD_OSMAR",
        new_balance=Decimal("1250.00"),
        currency="BRL",
        request_id="req-001",
    )
    assert res1["status"] == "SAVED"
    assert res1["created_new_account"] is True
    assert res1["idempotent"] is False

    # Same key, same payload -> ALREADY_APPLIED, single event
    res2 = svc.set_account_balance(
        bank_name="Banco Y",
        entity_code="HOUSEHOLD_OSMAR",
        new_balance=Decimal("1250.00"),
        currency="BRL",
        request_id="req-001",
    )
    assert res2["idempotent"] is True
    assert res2["action_status"] == "ALREADY_APPLIED"
    assert res2["event_id"] == res1["event_id"]

    evts = db.fetchall("SELECT * FROM financial_events WHERE request_id = 'req-001'")
    assert len(evts) == 1

    # Same key, different payload -> IdempotencyConflictError
    with pytest.raises(IdempotencyConflictError):
        svc.set_account_balance(
            bank_name="Banco Y",
            entity_code="HOUSEHOLD_OSMAR",
            new_balance=Decimal("9999.00"),
            currency="BRL",
            request_id="req-001",
        )


def test_consolidado_blocked_and_closed_period_enforced(isolated_service):
    svc, db, _, _ = isolated_service

    with pytest.raises(ScopeViolationError):
        svc.record_transaction(
            entity_code="CONSOLIDADO",
            account_name="Nubank PF",
            amount=Decimal("-50.00"),
            clean_description="Teste Consolidado",
        )

    svc.close_period("FIX_SERVICOS", "2026-09", closed_by="osmar")
    with pytest.raises(FinancialActionError) as exc_info:
        svc.record_transaction(
            entity_code="FIX_SERVICOS",
            account_id="inter_pj",
            tx_date="2026-09-20",
            amount=Decimal("-100.00"),
            clean_description="Lançamento em mês fechado",
        )
    assert exc_info.value.code == "PERIOD_CLOSED"

    # Reconciled/closed correction creates explicit adjustment entry instead of mutating original
    corr = svc.correct_transaction(
        transaction_id="TX-CLOSED-01",
        new_amount=Decimal("3500.00"),
        note="Ajuste de nota fiscal",
    )
    assert corr["action_status"] == "ADJUSTMENT_CREATED"
    assert corr["adjustment_transaction_id"] is not None
    orig = db.fetchone("SELECT amount_cents FROM transactions WHERE id = 'TX-CLOSED-01'")
    assert orig["amount_cents"] == 320000  # Original untouched


def test_atomic_transfer_and_rollback_on_failure(isolated_service):
    svc, db, _, _ = isolated_service

    # Failure when destination account does not exist -> zero rows written
    before_count = db.fetchone("SELECT COUNT(*) AS cnt FROM transactions")["cnt"]
    with pytest.raises(FinancialActionError):
        svc.record_transfer(
            entity_code="HOUSEHOLD_OSMAR",
            from_account_id="nubank_pf",
            to_account_id="nonexistent_acct",
            amount=Decimal("500.00"),
        )
    after_count = db.fetchone("SELECT COUNT(*) AS cnt FROM transactions")["cnt"]
    assert after_count == before_count

    # Valid atomic transfer
    trf = svc.record_transfer(
        entity_code="HOUSEHOLD_OSMAR",
        from_account_id="nubank_pf",
        to_account_id="inter_pf",
        amount=Decimal("500.00"),
        request_id="req-trf-1",
    )
    legs = db.fetchall("SELECT * FROM transactions WHERE transfer_pair_id = ?", (trf["transfer_pair_id"],))
    assert len(legs) == 2
    assert sum(l["amount_cents"] for l in legs) == 0


def test_anchored_balance_and_retroactive_observation(isolated_service):
    svc, db, _, _ = isolated_service

    # Anchor Nubank PF on 2026-11-27 with R$ 10.000,00
    svc.set_account_balance(
        account_id="nubank_pf",
        entity_code="HOUSEHOLD_OSMAR",
        new_balance=Decimal("10000.00"),
        observed_date="2026-11-27",
        request_id="req-anchor-1",
    )
    # Retroactive observation on 2026-11-15 must NOT overwrite current balance
    retro = svc.set_account_balance(
        account_id="nubank_pf",
        entity_code="HOUSEHOLD_OSMAR",
        new_balance=Decimal("8500.00"),
        observed_date="2026-11-15",
        request_id="req-retro-1",
    )
    assert retro["is_retroactive"] is True
    acct = db.fetchone("SELECT balance_cents FROM accounts WHERE id = 'nubank_pf'")
    assert acct["balance_cents"] == 1000000

    # Earlier transaction (2026-11-20) must NOT be added to anchor
    eff_before = svc.compute_effective_balance("nubank_pf")
    assert eff_before["effective_balance_cents"] == 1000000

    # Later transaction (2026-11-28) IS added to anchor
    svc.record_transaction(
        entity_code="HOUSEHOLD_OSMAR",
        account_id="nubank_pf",
        tx_date="2026-11-28",
        amount=Decimal("-150.00"),
        clean_description="Supermercado",
        request_id="req-later-1",
    )
    eff_after = svc.compute_effective_balance("nubank_pf")
    assert eff_after["effective_balance_cents"] == 985000


def test_double_migration_preserves_sqlite_edits_and_read_only_cutover(isolated_service):
    svc, db, migrator, _ = isolated_service

    # Add a new account via SQLite after first migration
    svc.set_account_balance(
        bank_name="C6 Bank",
        entity_code="HOUSEHOLD_OSMAR",
        new_balance=Decimal("750.00"),
        request_id="req-c6",
    )
    # Re-run migration with force=True
    res2 = migrator.run_migration(force=True)
    assert res2["status"] == "SUCCESS"
    verification = migrator.verify_migration()
    assert verification["orphan_matched_receipts"] == 0

    # C6 Bank created in SQLite must still be present
    c6 = db.fetchone("SELECT * FROM accounts WHERE bank_name = 'C6 Bank'")
    assert c6 is not None and c6["balance_cents"] == 75000

    # Read-only cutover mode blocks writes
    svc.set_system_flag("read_only_mode", "true")
    with pytest.raises(ReadOnlyCutoverError):
        svc.record_transaction(
            entity_code="HOUSEHOLD_OSMAR",
            account_id="nubank_pf",
            amount=Decimal("-10.00"),
            clean_description="Blocked during cutover",
        )
    svc.set_system_flag("read_only_mode", "false")


def test_undo_event_reverts_balance_and_transaction(isolated_service):
    svc, db, _, _ = isolated_service
    res = svc.set_account_balance(
        bank_name="Banco Z",
        entity_code="HOUSEHOLD_OSMAR",
        new_balance=Decimal("500.00"),
        request_id="req-z",
    )
    undo_res = svc.undo_event(res["event_id"], request_id="req-undo-z")
    assert undo_res["status"] == "UNDONE"
    acct = db.fetchone("SELECT active FROM accounts WHERE id = ?", (res["account_id"],))
    assert acct["active"] == 0
