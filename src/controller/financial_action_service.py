"""Unified Transactional Financial Action Service (T02).

Single authoritative write boundary for chat, UI, and legacy routes.
All mutations execute inside a single SQLite ACID transaction (`BEGIN IMMEDIATE`)
updating domain tables, `financial_events`, `idempotency_keys`, and `audit_logs`
atomically.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.core.clock import from_cents, format_money_ptbr, now_utc_iso, today_sp, to_cents
from src.database.db import DatabaseManager, get_db

VALID_WRITE_ENTITIES = {"HOUSEHOLD_OSMAR", "FIX_SERVICOS", "FACILITA_VISTORIAS"}
READ_ONLY_ENTITIES = {"CONSOLIDADO", "CONSOLIDADO (LEITURA)"}


class FinancialActionError(Exception):
    """Base error for financial action service."""

    def __init__(self, code: str, message: str, status_code: int = 400, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


class IdempotencyConflictError(FinancialActionError):
    def __init__(self, request_id: str):
        super().__init__(
            code="IDEMPOTENCY_CONFLICT",
            message=f"Conflito de idempotência: request_id '{request_id}' já utilizado com payload diferente.",
            status_code=409,
        )


class VersionConflictError(FinancialActionError):
    def __init__(self, target_id: str, expected: int, actual: int):
        super().__init__(
            code="VERSION_CONFLICT",
            message=f"Conflito de versão em '{target_id}': esperado v{expected}, atual v{actual}.",
            status_code=409,
            details={"expected_version": expected, "actual_version": actual},
        )


class ScopeViolationError(FinancialActionError):
    def __init__(self, entity_code: str, message: Optional[str] = None):
        super().__init__(
            code="SCOPE_VIOLATION",
            message=message or f"Escopo '{entity_code}' não autorizado para escrita.",
            status_code=400,
        )


class ReadOnlyCutoverError(FinancialActionError):
    def __init__(self):
        super().__init__(
            code="READ_ONLY_CUTOVER",
            message="Sistema em modo somente-leitura temporário para janela de corte/migração.",
            status_code=503,
        )


def _normalize_text(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").strip().lower())
    no_accents = "".join(c for c in nfkd if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", no_accents).strip()


def _slugify(text: str) -> str:
    norm = _normalize_text(text)
    slug = re.sub(r"[^a-z0-9]+", "_", norm).strip("_")
    return slug or "conta"


def _payload_hash(operation: str, payload: Dict[str, Any]) -> str:
    canonical = json.dumps({"op": operation, "payload": payload}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def normalize_entity_code(entity_code: Optional[str]) -> Optional[str]:
    if not entity_code:
        return None
    up = entity_code.strip().upper()
    mapping = {
        "NUBANK_PF": "HOUSEHOLD_OSMAR",
        "PF": "HOUSEHOLD_OSMAR",
        "FAMILIA": "HOUSEHOLD_OSMAR",
        "HOUSEHOLD": "HOUSEHOLD_OSMAR",
        "HOUSEHOLD_OSMAR": "HOUSEHOLD_OSMAR",
        "INTER_CNPJ": "FIX_SERVICOS",
        "FIX": "FIX_SERVICOS",
        "FIX_SERVICOS": "FIX_SERVICOS",
        "CAIXA_PJ": "FACILITA_VISTORIAS",
        "FACILITA": "FACILITA_VISTORIAS",
        "FACILITA_VISTORIAS": "FACILITA_VISTORIAS",
        "CONSOLIDADO": "CONSOLIDADO",
        "ALL": "CONSOLIDADO",
    }
    return mapping.get(up, up)


class FinancialActionService:
    """Authoritative SQLite transactional write & balance-read service."""

    def __init__(self, db: Optional[DatabaseManager] = None, data_dir: Optional[Path] = None):
        if db is not None:
            self.db = db
        elif data_dir is not None:
            self.db = DatabaseManager(Path(data_dir) / "openfamilyoffice.db")
        else:
            self.db = get_db()

    # ── System State / Feature Flags / Cutover Mode ─────────────────────────

    def get_system_flag(self, key: str, default: str = "false") -> str:
        row = self.db.fetchone("SELECT value FROM system_state WHERE key = ?", (key,))
        return row["value"] if row else default

    def set_system_flag(self, key: str, value: str) -> None:
        self.db.execute(
            """
            INSERT INTO system_state (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (key, str(value), now_utc_iso()),
        )

    def is_read_only(self) -> bool:
        return self.get_system_flag("read_only_mode", "false").lower() in ("true", "1", "yes")

    # ── Scope & Period Validation ───────────────────────────────────────────

    @staticmethod
    def validate_write_entity(entity_code: Optional[str]) -> str:
        norm = normalize_entity_code(entity_code)
        if not norm or norm in READ_ONLY_ENTITIES:
            raise ScopeViolationError(
                norm or "NONE",
                "CONSOLIDADO é um escopo exclusivo de leitura. Selecione Fix Serviços, Facilita Vistorias ou Família PF.",
            )
        if norm not in VALID_WRITE_ENTITIES:
            raise ScopeViolationError(norm, f"Entidade '{norm}' inválida para escrituração.")
        return norm

    def is_period_closed(self, conn, entity_code: str, tx_date: str) -> bool:
        period = tx_date[:7]
        row = conn.execute(
            "SELECT 1 FROM closed_periods WHERE entity_code = ? AND period = ?",
            (entity_code, period),
        ).fetchone()
        return row is not None

    def close_period(self, entity_code: str, period: str, closed_by: str = "system") -> None:
        ent = self.validate_write_entity(entity_code)
        self.db.execute(
            """
            INSERT OR REPLACE INTO closed_periods (entity_code, period, closed_at, closed_by)
            VALUES (?, ?, ?, ?)
            """,
            (ent, period, now_utc_iso(), closed_by),
        )

    # ── Idempotency Helpers ─────────────────────────────────────────────────

    def _check_idempotency(self, conn, request_id: Optional[str], operation: str, p_hash: str) -> Optional[Dict[str, Any]]:
        if not request_id:
            return None
        row = conn.execute(
            "SELECT operation, payload_hash, response_json FROM idempotency_keys WHERE request_id = ?",
            (request_id,),
        ).fetchone()
        if not row:
            return None
        if row["payload_hash"] != p_hash or row["operation"] != operation:
            raise IdempotencyConflictError(request_id)
        cached = json.loads(row["response_json"])
        cached["idempotent"] = True
        cached["action_status"] = "ALREADY_APPLIED"
        return cached

    def _save_idempotency(self, conn, request_id: Optional[str], operation: str, p_hash: str, response: Dict[str, Any], ts: str) -> None:
        if not request_id:
            return
        conn.execute(
            """
            INSERT INTO idempotency_keys (request_id, operation, payload_hash, status, response_json, created_at)
            VALUES (?, ?, ?, 'APPLIED', ?, ?)
            """,
            (request_id, operation, p_hash, json.dumps(response, ensure_ascii=False, default=str), ts),
        )

    def get_by_request_id(self, request_id: str) -> Optional[Dict[str, Any]]:
        row = self.db.fetchone(
            "SELECT response_json FROM idempotency_keys WHERE request_id = ?",
            (request_id,),
        )
        return json.loads(row["response_json"]) if row else None

    # ── Account Resolution ──────────────────────────────────────────────────

    def resolve_account(
        self,
        conn,
        institution_or_name: str,
        entity_code: Optional[str] = None,
        currency: str = "BRL",
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
        """Resolves an account by ID, alias, bank_name, or name.

        Returns (matched_account_dict, ambiguous_candidates).
        """
        cur = (currency or "BRL").upper()
        norm_q = _normalize_text(institution_or_name)
        ent = normalize_entity_code(entity_code) if entity_code and normalize_entity_code(entity_code) in VALID_WRITE_ENTITIES else None

        # 1. Exact ID match
        row = conn.execute("SELECT * FROM accounts WHERE id = ? AND active = 1", (institution_or_name,)).fetchone()
        if row:
            return dict(row), []

        # 2. Alias table match
        if ent:
            alias_row = conn.execute(
                """
                SELECT a.* FROM account_aliases al
                JOIN accounts a ON a.id = al.account_id
                WHERE al.entity_code = ? AND al.alias_normalized = ? AND UPPER(al.currency) = ? AND a.active = 1
                """,
                (ent, norm_q, cur),
            ).fetchone()
            if alias_row:
                return dict(alias_row), []

        # 3. Scan active accounts by currency and entity
        rows = conn.execute("SELECT * FROM accounts WHERE active = 1").fetchall()
        candidates: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            if (d.get("currency") or "BRL").upper() != cur:
                continue
            if ent and d.get("entity_code") != ent:
                continue
            name_n = _normalize_text(d.get("name", ""))
            bank_n = _normalize_text(d.get("bank_name", ""))
            id_n = _normalize_text(d.get("id", ""))
            if norm_q in (name_n, bank_n, id_n) or (norm_q and (norm_q in name_n or norm_q in bank_n)):
                candidates.append(d)

        if len(candidates) == 1:
            return candidates[0], []
        if len(candidates) > 1:
            # Prefer exact name/bank match
            exact = [c for c in candidates if _normalize_text(c.get("name", "")) == norm_q or _normalize_text(c.get("bank_name", "")) == norm_q]
            if len(exact) == 1:
                return exact[0], []
            return None, candidates
        return None, []

    # ── Core Operations ─────────────────────────────────────────────────────

    def set_account_balance(
        self,
        *,
        account_id: Optional[str] = None,
        bank_name: Optional[str] = None,
        entity_code: Optional[str] = "HOUSEHOLD_OSMAR",
        new_balance: Decimal | float | int | str,
        currency: str = "BRL",
        observed_date: Optional[str] = None,
        note: Optional[str] = None,
        origin: str = "chat",
        actor: str = "user",
        request_id: Optional[str] = None,
        expected_version: Optional[int] = None,
        allow_create_personal: bool = True,
    ) -> Dict[str, Any]:
        """Records an observed account balance (creating a personal account if unambiguous)."""
        if self.is_read_only():
            raise ReadOnlyCutoverError()

        ent = self.validate_write_entity(entity_code or "HOUSEHOLD_OSMAR")
        cur = (currency or "BRL").upper()
        bal_cents = to_cents(new_balance)
        obs_date = observed_date or today_sp().isoformat()
        ts = now_utc_iso()

        payload = {
            "account_id": account_id,
            "bank_name": bank_name,
            "entity_code": ent,
            "balance_cents": bal_cents,
            "currency": cur,
            "observed_date": obs_date,
            "note": note,
        }
        p_hash = _payload_hash("SET_BALANCE", payload)

        with self.db.transaction() as conn:
            cached = self._check_idempotency(conn, request_id, "SET_BALANCE", p_hash)
            if cached:
                return cached

            target: Optional[Dict[str, Any]] = None
            ambiguous: List[Dict[str, Any]] = []

            if account_id:
                row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
                if row:
                    target = dict(row)

            if target is None and bank_name:
                target, ambiguous = self.resolve_account(conn, bank_name, entity_code=ent, currency=cur)
                if ambiguous:
                    raise FinancialActionError(
                        code="AMBIGUOUS_ACCOUNT",
                        message=f"Mais de uma conta compatível com '{bank_name}' encontrada.",
                        status_code=409,
                        details={"candidates": [{"id": c["id"], "name": c["name"], "entity_code": c["entity_code"]} for c in ambiguous]},
                    )

            created_new = False
            if target is None:
                if not allow_create_personal or not bank_name or ent != "HOUSEHOLD_OSMAR":
                    raise FinancialActionError(
                        code="ACCOUNT_NOT_FOUND",
                        message=f"Conta '{account_id or bank_name}' não encontrada para {ent}.",
                        status_code=404,
                    )
                # Create unambiguous personal account (e.g. "banco Y" or "Wise USD")
                clean_bank = bank_name.strip()
                suffix = f"_{cur.lower()}" if cur != "BRL" else "_pf"
                new_id = f"{_slugify(clean_bank)}{suffix}"
                # Ensure unique ID if already taken by another currency/entity
                exists_id = conn.execute("SELECT 1 FROM accounts WHERE id = ?", (new_id,)).fetchone()
                if exists_id:
                    new_id = f"{new_id}_{uuid.uuid4().hex[:6]}"
                display_name = f"{clean_bank} {cur}" if cur != "BRL" and cur.lower() not in clean_bank.lower() else clean_bank
                conn.execute(
                    """
                    INSERT INTO accounts (
                        id, name, bank_name, entity_code, holder, purpose, currency,
                        balance_cents, account_type, color, active, last_adjusted_at,
                        observed_at, balance_source, version, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'CHECKING', 'indigo', 1, ?, ?, ?, 1, ?, ?, ?)
                    """,
                    (
                        new_id,
                        display_name,
                        clean_bank,
                        ent,
                        "Casal (Osmar & Vera)",
                        f"Conta Pessoal ({cur})",
                        cur,
                        bal_cents,
                        ts,
                        obs_date,
                        origin,
                        note or f"Criada via {origin}",
                        ts,
                        ts,
                    ),
                )
                # Register alias
                conn.execute(
                    """
                    INSERT OR IGNORE INTO account_aliases (account_id, entity_code, alias_normalized, institution, currency, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (new_id, ent, _normalize_text(clean_bank), clean_bank, cur, ts),
                )
                target = dict(conn.execute("SELECT * FROM accounts WHERE id = ?", (new_id,)).fetchone())
                created_new = True
                old_balance_cents = 0
                new_version = 1
                is_retroactive = False
            else:
                if expected_version is not None and target["version"] != expected_version:
                    raise VersionConflictError(target["id"], expected_version, target["version"])
                old_balance_cents = int(target["balance_cents"])
                current_obs_date = target.get("observed_at")
                is_retroactive = bool(current_obs_date and obs_date < current_obs_date)
                new_version = int(target["version"]) + 1

                if not is_retroactive:
                    conn.execute(
                        """
                        UPDATE accounts
                        SET balance_cents = ?, last_adjusted_at = ?, observed_at = ?,
                            balance_source = ?, version = ?, notes = COALESCE(?, notes), updated_at = ?
                        WHERE id = ?
                        """,
                        (bal_cents, ts, obs_date, origin, new_version, note, ts, target["id"]),
                    )

            event_id = f"EVT-{uuid.uuid4().hex[:12]}"
            obs_id = f"OBS-{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO balance_observations (
                    id, account_id, entity_code, currency, balance_cents,
                    observed_date, effective_at, source, origin_event_id, is_retroactive, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    obs_id,
                    target["id"],
                    ent,
                    cur,
                    bal_cents,
                    obs_date,
                    ts,
                    origin,
                    event_id,
                    1 if is_retroactive else 0,
                    note,
                    ts,
                ),
            )

            result = {
                "status": "SAVED",
                "action_status": "SAVED",
                "idempotent": False,
                "event_id": event_id,
                "observation_id": obs_id,
                "account_id": target["id"],
                "account_name": target["name"],
                "entity_code": ent,
                "currency": cur,
                "old_balance": float(from_cents(old_balance_cents)),
                "new_balance": float(from_cents(bal_cents)),
                "balance_cents": bal_cents,
                "formatted_balance": format_money_ptbr(bal_cents, cur),
                "observed_date": obs_date,
                "is_retroactive": is_retroactive,
                "created_new_account": created_new,
                "version": new_version,
                "undoable": not is_retroactive,
            }

            conn.execute(
                """
                INSERT INTO financial_events (
                    id, operation, entity_code, actor, origin, request_id,
                    payload_json, result_json, status, target_type, target_id, target_version, created_at
                ) VALUES (?, 'SET_BALANCE', ?, ?, ?, ?, ?, ?, 'APPLIED', 'account', ?, ?, ?)
                """,
                (
                    event_id,
                    ent,
                    actor,
                    origin,
                    request_id,
                    json.dumps(payload, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False),
                    target["id"],
                    new_version,
                    ts,
                ),
            )
            conn.execute(
                """
                INSERT INTO audit_logs (
                    event_id, entity_code, actor, action, target_type, target_id, before_json, after_json, note, created_at
                ) VALUES (?, ?, ?, ?, 'account', ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    ent,
                    actor,
                    "CREATE_AND_SET_BALANCE" if created_new else ("RETROACTIVE_BALANCE_OBS" if is_retroactive else "SET_BALANCE"),
                    target["id"],
                    json.dumps({"balance_cents": old_balance_cents, "created_new": created_new}),
                    json.dumps({"balance_cents": bal_cents, "observed_date": obs_date, "is_retroactive": is_retroactive}),
                    note or f"Saldo informado via {origin}",
                    ts,
                ),
            )
            self._save_idempotency(conn, request_id, "SET_BALANCE", p_hash, result, ts)
            return result

    def record_transaction(
        self,
        *,
        entity_code: str,
        account_id: Optional[str] = None,
        account_name: Optional[str] = None,
        tx_date: Optional[str] = None,
        amount: Decimal | float | int | str,
        currency: str = "BRL",
        clean_description: str,
        raw_description: Optional[str] = None,
        category_code: str = "A classificar",
        counterparty: str = "",
        is_transfer: bool = False,
        transfer_pair_id: Optional[str] = None,
        reconciliation_status: str = "UNRECONCILED",
        receipt_id: Optional[str] = None,
        notes: Optional[str] = None,
        tx_id: Optional[str] = None,
        origin: str = "chat",
        actor: str = "user",
        request_id: Optional[str] = None,
        allow_closed_period: bool = False,
    ) -> Dict[str, Any]:
        """Records a single financial transaction atomically with idempotency and audit."""
        if self.is_read_only():
            raise ReadOnlyCutoverError()

        ent = self.validate_write_entity(entity_code)
        cur = (currency or "BRL").upper()
        amt_cents = to_cents(amount)
        eff_date = tx_date or today_sp().isoformat()
        ts = now_utc_iso()

        payload = {
            "tx_id": tx_id,
            "entity_code": ent,
            "account_id": account_id,
            "account_name": account_name,
            "date": eff_date,
            "amount_cents": amt_cents,
            "currency": cur,
            "clean_description": clean_description,
            "category_code": category_code,
            "counterparty": counterparty,
            "is_transfer": is_transfer,
        }
        p_hash = _payload_hash("RECORD_TRANSACTION", payload)

        with self.db.transaction() as conn:
            cached = self._check_idempotency(conn, request_id, "RECORD_TRANSACTION", p_hash)
            if cached:
                return cached

            if not allow_closed_period and self.is_period_closed(conn, ent, eff_date):
                raise FinancialActionError(
                    code="PERIOD_CLOSED",
                    message=f"Período '{eff_date[:7]}' está fechado para {ent}. Use mecanismo de estorno/ajuste.",
                    status_code=409,
                )

            resolved_acct = None
            if account_id:
                row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
                if row:
                    resolved_acct = dict(row)
            if resolved_acct is None and account_name:
                resolved_acct, _ = self.resolve_account(conn, account_name, entity_code=ent, currency=cur)

            eff_acct_id = resolved_acct["id"] if resolved_acct else account_id
            eff_acct_name = resolved_acct["name"] if resolved_acct else (account_name or "Conta Padrão")

            final_tx_id = tx_id or f"TX-{uuid.uuid4().hex[:12].upper()}"
            event_id = f"EVT-{uuid.uuid4().hex[:12]}"

            conn.execute(
                """
                INSERT INTO transactions (
                    id, entity_code, account_id, account_name, date, amount_cents, currency,
                    raw_description, clean_description, category_code, counterparty,
                    is_transfer, transfer_pair_id, reconciliation_status, source,
                    version, notes, receipt_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                """,
                (
                    final_tx_id,
                    ent,
                    eff_acct_id,
                    eff_acct_name,
                    eff_date,
                    amt_cents,
                    cur,
                    raw_description or clean_description,
                    clean_description,
                    category_code,
                    counterparty,
                    1 if is_transfer else 0,
                    transfer_pair_id,
                    reconciliation_status,
                    origin,
                    notes,
                    receipt_id,
                    ts,
                    ts,
                ),
            )

            tx_dict = {
                "id": final_tx_id,
                "date": eff_date,
                "entity_code": ent,
                "account_id": eff_acct_id,
                "account_name": eff_acct_name,
                "clean_description": clean_description,
                "category_code": category_code,
                "counterparty": counterparty,
                "currency": cur,
                "amount": float(from_cents(amt_cents)),
                "amount_cents": amt_cents,
                "is_transfer": is_transfer,
                "reconciliation_status": reconciliation_status,
                "version": 1,
            }

            result = {
                "status": "SAVED",
                "action_status": "SAVED",
                "idempotent": False,
                "event_id": event_id,
                "transaction_id": final_tx_id,
                "transaction": tx_dict,
                "formatted_amount": format_money_ptbr(abs(amt_cents), cur),
                "undoable": True,
            }

            conn.execute(
                """
                INSERT INTO financial_events (
                    id, operation, entity_code, actor, origin, request_id,
                    payload_json, result_json, status, target_type, target_id, target_version, created_at
                ) VALUES (?, 'RECORD_TRANSACTION', ?, ?, ?, ?, ?, ?, 'APPLIED', 'transaction', ?, 1, ?)
                """,
                (
                    event_id,
                    ent,
                    actor,
                    origin,
                    request_id,
                    json.dumps(payload, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False),
                    final_tx_id,
                    ts,
                ),
            )
            conn.execute(
                """
                INSERT INTO audit_logs (
                    event_id, entity_code, actor, action, target_type, target_id, before_json, after_json, note, created_at
                ) VALUES (?, ?, ?, 'CREATE_TRANSACTION', 'transaction', ?, NULL, ?, ?, ?)
                """,
                (event_id, ent, actor, final_tx_id, json.dumps(tx_dict, ensure_ascii=False), notes or clean_description, ts),
            )
            self._save_idempotency(conn, request_id, "RECORD_TRANSACTION", p_hash, result, ts)
            return result

    def record_transfer(
        self,
        *,
        entity_code: str,
        from_account_id: str,
        to_account_id: str,
        amount: Decimal | float | int | str,
        currency: str = "BRL",
        to_amount: Optional[Decimal | float | int | str] = None,
        to_currency: Optional[str] = None,
        tx_date: Optional[str] = None,
        note: Optional[str] = None,
        origin: str = "chat",
        actor: str = "user",
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Atomically records both legs of a transfer inside a single SQLite transaction."""
        if self.is_read_only():
            raise ReadOnlyCutoverError()

        ent = self.validate_write_entity(entity_code)
        src_cur = (currency or "BRL").upper()
        dst_cur = (to_currency or src_cur).upper()
        out_cents = abs(to_cents(amount))
        in_cents = abs(to_cents(to_amount)) if to_amount is not None else out_cents
        if src_cur != dst_cur and to_amount is None:
            raise FinancialActionError(
                code="FX_RATE_REQUIRED",
                message=f"Transferência entre {src_cur} e {dst_cur} exige valor de destino ou cotação informada.",
                status_code=400,
            )

        eff_date = tx_date or today_sp().isoformat()
        ts = now_utc_iso()
        payload = {
            "entity_code": ent,
            "from_account_id": from_account_id,
            "to_account_id": to_account_id,
            "out_cents": out_cents,
            "in_cents": in_cents,
            "src_cur": src_cur,
            "dst_cur": dst_cur,
            "date": eff_date,
        }
        p_hash = _payload_hash("RECORD_TRANSFER", payload)

        with self.db.transaction() as conn:
            cached = self._check_idempotency(conn, request_id, "RECORD_TRANSFER", p_hash)
            if cached:
                return cached

            from_acc = conn.execute("SELECT * FROM accounts WHERE id = ? AND active = 1", (from_account_id,)).fetchone()
            to_acc = conn.execute("SELECT * FROM accounts WHERE id = ? AND active = 1", (to_account_id,)).fetchone()
            if not from_acc or not to_acc:
                raise FinancialActionError(
                    code="ACCOUNT_NOT_FOUND",
                    message="Conta de origem ou destino não encontrada para transferência.",
                    status_code=404,
                )

            pair_id = f"TRF-{uuid.uuid4().hex[:10].upper()}"
            out_tx_id = f"{pair_id}-OUT"
            in_tx_id = f"{pair_id}-IN"
            event_id = f"EVT-{uuid.uuid4().hex[:12]}"

            for leg_id, acc_row, leg_cents, leg_cur, desc in [
                (out_tx_id, dict(from_acc), -out_cents, src_cur, f"Transferência para {to_acc['name']}"),
                (in_tx_id, dict(to_acc), in_cents, dst_cur, f"Transferência de {from_acc['name']}"),
            ]:
                conn.execute(
                    """
                    INSERT INTO transactions (
                        id, entity_code, account_id, account_name, date, amount_cents, currency,
                        raw_description, clean_description, category_code, counterparty,
                        is_transfer, transfer_pair_id, reconciliation_status, source,
                        version, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Transferência Interna', ?, 1, ?, 'CONFIRMED', ?, 1, ?, ?, ?)
                    """,
                    (
                        leg_id,
                        acc_row["entity_code"],
                        acc_row["id"],
                        acc_row["name"],
                        eff_date,
                        leg_cents,
                        leg_cur,
                        desc,
                        desc,
                        to_acc["name"] if leg_cents < 0 else from_acc["name"],
                        pair_id,
                        origin,
                        note or f"Par {pair_id}",
                        ts,
                        ts,
                    ),
                )

            result = {
                "status": "SAVED",
                "action_status": "SAVED",
                "idempotent": False,
                "event_id": event_id,
                "transfer_pair_id": pair_id,
                "out_transaction_id": out_tx_id,
                "in_transaction_id": in_tx_id,
                "from_account": from_acc["name"],
                "to_account": to_acc["name"],
                "amount": float(from_cents(out_cents)),
                "currency": src_cur,
                "undoable": True,
            }

            conn.execute(
                """
                INSERT INTO financial_events (
                    id, operation, entity_code, actor, origin, request_id,
                    payload_json, result_json, status, target_type, target_id, target_version, created_at
                ) VALUES (?, 'RECORD_TRANSFER', ?, ?, ?, ?, ?, ?, 'APPLIED', 'transfer', ?, 1, ?)
                """,
                (event_id, ent, actor, origin, request_id, json.dumps(payload), json.dumps(result), pair_id, ts),
            )
            self._save_idempotency(conn, request_id, "RECORD_TRANSFER", p_hash, result, ts)
            return result

    def correct_transaction(
        self,
        *,
        transaction_id: str,
        new_amount: Decimal | float | int | str,
        expected_version: Optional[int] = None,
        note: Optional[str] = None,
        origin: str = "chat",
        actor: str = "user",
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Corrects a transaction, using an explicit adjustment entry if reconciled or closed."""
        if self.is_read_only():
            raise ReadOnlyCutoverError()

        new_cents = to_cents(new_amount)
        ts = now_utc_iso()
        payload = {"transaction_id": transaction_id, "new_amount_cents": new_cents, "note": note}
        p_hash = _payload_hash("CORRECT_TRANSACTION", payload)

        with self.db.transaction() as conn:
            cached = self._check_idempotency(conn, request_id, "CORRECT_TRANSACTION", p_hash)
            if cached:
                return cached

            row = conn.execute("SELECT * FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
            if not row:
                raise FinancialActionError("TX_NOT_FOUND", f"Lançamento '{transaction_id}' não encontrado.", 404)
            tx = dict(row)

            if expected_version is not None and tx["version"] != expected_version:
                raise VersionConflictError(transaction_id, expected_version, tx["version"])

            old_cents = int(tx["amount_cents"])
            signed_new_cents = -abs(new_cents) if old_cents < 0 else abs(new_cents)
            is_locked = tx["reconciliation_status"] == "RECONCILED" or self.is_period_closed(conn, tx["entity_code"], tx["date"])
            event_id = f"EVT-{uuid.uuid4().hex[:12]}"

            if is_locked:
                # Create explicit adjustment entry instead of mutating reconciled/closed row
                diff_cents = signed_new_cents - old_cents
                adj_id = f"TX-ADJ-{uuid.uuid4().hex[:10].upper()}"
                conn.execute(
                    """
                    INSERT INTO transactions (
                        id, entity_code, account_id, account_name, date, amount_cents, currency,
                        raw_description, clean_description, category_code, counterparty,
                        is_transfer, reconciliation_status, source, reverses_tx_id, version, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'CONFIRMED', ?, ?, 1, ?, ?, ?)
                    """,
                    (
                        adj_id,
                        tx["entity_code"],
                        tx["account_id"],
                        tx["account_name"],
                        today_sp().isoformat(),
                        diff_cents,
                        tx["currency"],
                        f"Ajuste de lançamento {transaction_id}",
                        f"Ajuste: {tx['clean_description']}",
                        tx["category_code"],
                        tx["counterparty"],
                        origin,
                        transaction_id,
                        note or f"Ajuste sobre item conciliado/fechado {transaction_id}",
                        ts,
                        ts,
                    ),
                )
                mode = "ADJUSTMENT_CREATED"
                target_ver = tx["version"]
            else:
                target_ver = int(tx["version"]) + 1
                conn.execute(
                    "UPDATE transactions SET amount_cents = ?, version = ?, updated_at = ?, notes = COALESCE(?, notes) WHERE id = ?",
                    (signed_new_cents, target_ver, ts, note, transaction_id),
                )
                adj_id = None
                mode = "CORRECTED"

            result = {
                "status": "CORRECTED",
                "action_status": mode,
                "idempotent": False,
                "event_id": event_id,
                "transaction_id": transaction_id,
                "adjustment_transaction_id": adj_id,
                "old_amount": float(from_cents(abs(old_cents))),
                "new_amount": float(from_cents(abs(signed_new_cents))),
                "version": target_ver,
            }

            conn.execute(
                """
                INSERT INTO financial_events (
                    id, operation, entity_code, actor, origin, request_id,
                    payload_json, result_json, status, target_type, target_id, target_version, created_at
                ) VALUES (?, 'CORRECT_TRANSACTION', ?, ?, ?, ?, ?, ?, 'APPLIED', 'transaction', ?, ?, ?)
                """,
                (event_id, tx["entity_code"], actor, origin, request_id, json.dumps(payload), json.dumps(result), transaction_id, target_ver, ts),
            )
            conn.execute(
                """
                INSERT INTO audit_logs (
                    event_id, entity_code, actor, action, target_type, target_id, before_json, after_json, note, created_at
                ) VALUES (?, ?, ?, ?, 'transaction', ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    tx["entity_code"],
                    actor,
                    mode,
                    transaction_id,
                    json.dumps({"amount_cents": old_cents}),
                    json.dumps({"amount_cents": signed_new_cents, "adjustment_id": adj_id}),
                    note or "Correção de lançamento",
                    ts,
                ),
            )
            self._save_idempotency(conn, request_id, "CORRECT_TRANSACTION", p_hash, result, ts)
            return result

    def undo_event(self, event_id: str, actor: str = "user", request_id: Optional[str] = None) -> Dict[str, Any]:
        """Atomically undoes a previously applied financial event."""
        if self.is_read_only():
            raise ReadOnlyCutoverError()

        ts = now_utc_iso()
        p_hash = _payload_hash("UNDO_EVENT", {"event_id": event_id})

        with self.db.transaction() as conn:
            cached = self._check_idempotency(conn, request_id, "UNDO_EVENT", p_hash)
            if cached:
                return cached

            evt_row = conn.execute("SELECT * FROM financial_events WHERE id = ?", (event_id,)).fetchone()
            if not evt_row:
                raise FinancialActionError("EVENT_NOT_FOUND", f"Evento '{event_id}' não encontrado.", 404)
            evt = dict(evt_row)
            if evt.get("undone_by_event_id"):
                raise FinancialActionError("ALREADY_UNDONE", f"Evento '{event_id}' já foi desfeito.", 409)

            res_data = json.loads(evt["result_json"] or "{}")
            undo_evt_id = f"EVT-UNDO-{uuid.uuid4().hex[:10]}"

            if evt["operation"] == "SET_BALANCE":
                acct_id = res_data["account_id"]
                if res_data.get("created_new_account"):
                    conn.execute("UPDATE accounts SET active = 0, updated_at = ? WHERE id = ?", (ts, acct_id))
                else:
                    old_cents = to_cents(res_data.get("old_balance", 0))
                    conn.execute(
                        "UPDATE accounts SET balance_cents = ?, version = version + 1, updated_at = ? WHERE id = ?",
                        (old_cents, ts, acct_id),
                    )
                conn.execute("DELETE FROM balance_observations WHERE origin_event_id = ?", (event_id,))
            elif evt["operation"] == "RECORD_TRANSACTION":
                tx_id = res_data["transaction_id"]
                conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
            elif evt["operation"] == "RECORD_TRANSFER":
                pair_id = res_data["transfer_pair_id"]
                conn.execute("DELETE FROM transactions WHERE transfer_pair_id = ?", (pair_id,))
            else:
                raise FinancialActionError("UNDO_UNSUPPORTED", f"Operação '{evt['operation']}' não suporta desfazer direto.", 400)

            conn.execute("UPDATE financial_events SET undone_by_event_id = ? WHERE id = ?", (undo_evt_id, event_id))

            result = {
                "status": "UNDONE",
                "action_status": "UNDONE",
                "undone_event_id": event_id,
                "undo_event_id": undo_evt_id,
                "operation": evt["operation"],
            }
            conn.execute(
                """
                INSERT INTO financial_events (
                    id, operation, entity_code, actor, origin, request_id,
                    payload_json, result_json, status, target_type, target_id, created_at
                ) VALUES (?, 'UNDO_EVENT', ?, ?, 'system', ?, ?, ?, 'APPLIED', 'financial_event', ?, ?)
                """,
                (undo_evt_id, evt["entity_code"], actor, request_id, json.dumps({"event_id": event_id}), json.dumps(result), event_id, ts),
            )
            self._save_idempotency(conn, request_id, "UNDO_EVENT", p_hash, result, ts)
            return result

    # ── Balance Reading (Anchored + Post-Anchor Uncovered Movements) ────────

    def compute_effective_balance(self, account_id: str, currency: Optional[str] = None) -> Dict[str, Any]:
        """Computes effective balance anchored on latest non-retroactive observation + later uncovered movements."""
        acct = self.db.fetchone("SELECT * FROM accounts WHERE id = ?", (account_id,))
        if not acct:
            raise FinancialActionError("ACCOUNT_NOT_FOUND", f"Conta '{account_id}' não encontrada.", 404)

        cur = (currency or acct["currency"] or "BRL").upper()
        obs = self.db.fetchone(
            """
            SELECT * FROM balance_observations
            WHERE account_id = ? AND UPPER(currency) = ? AND is_retroactive = 0
            ORDER BY observed_date DESC, effective_at DESC LIMIT 1
            """,
            (account_id, cur),
        )

        if obs:
            anchor_cents = int(obs["balance_cents"])
            anchor_date = obs["observed_date"]
            # Sum only movements strictly after anchor_date (avoiding same-day double counting without timestamp order)
            # and not already covered by a statement import
            later_rows = self.db.fetchall(
                """
                SELECT amount_cents, statement_coverage_key FROM transactions
                WHERE (account_id = ? OR account_name = ?)
                  AND UPPER(currency) = ?
                  AND date > ?
                """,
                (account_id, acct["name"], cur, anchor_date),
            )
            delta_cents = sum(int(r["amount_cents"]) for r in later_rows if not r.get("statement_coverage_key"))
            effective_cents = anchor_cents + delta_cents
            return {
                "account_id": account_id,
                "currency": cur,
                "anchor_balance_cents": anchor_cents,
                "anchor_date": anchor_date,
                "post_anchor_delta_cents": delta_cents,
                "effective_balance_cents": effective_cents,
                "effective_balance": float(from_cents(effective_cents)),
                "formatted_balance": format_money_ptbr(effective_cents, cur),
                "source": obs["source"],
            }

        bal_cents = int(acct["balance_cents"])
        return {
            "account_id": account_id,
            "currency": cur,
            "anchor_balance_cents": bal_cents,
            "anchor_date": acct.get("observed_at"),
            "post_anchor_delta_cents": 0,
            "effective_balance_cents": bal_cents,
            "effective_balance": float(from_cents(bal_cents)),
            "formatted_balance": format_money_ptbr(bal_cents, cur),
            "source": acct.get("balance_source", "manual"),
        }

    # ── Read Helpers & Compatibility Exporters ──────────────────────────────

    def list_accounts(self, entity_code: Optional[str] = None) -> List[Dict[str, Any]]:
        if entity_code and normalize_entity_code(entity_code) in VALID_WRITE_ENTITIES:
            ent = normalize_entity_code(entity_code)
            rows = self.db.fetchall("SELECT * FROM accounts WHERE active = 1 AND entity_code = ? ORDER BY name", (ent,))
        else:
            rows = self.db.fetchall("SELECT * FROM accounts WHERE active = 1 ORDER BY entity_code, name")
        for r in rows:
            r["balance"] = float(from_cents(int(r["balance_cents"])))
            r["formatted_balance"] = format_money_ptbr(int(r["balance_cents"]), r.get("currency", "BRL"))
            r["active"] = bool(r["active"])
        return rows

    def export_accounts_json(self, output_path: Path) -> None:
        """Compatibility exporter for legacy readers of accounts.json."""
        rows = self.list_accounts()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        export_list = [
            {
                "id": r["id"],
                "name": r["name"],
                "bank_name": r["bank_name"],
                "entity_code": r["entity_code"],
                "holder": r["holder"],
                "purpose": r["purpose"],
                "currency": r["currency"],
                "balance": r["balance"],
                "account_type": r["account_type"],
                "color": r["color"],
                "active": r["active"],
                "last_adjusted_at": r["last_adjusted_at"],
                "notes": r["notes"],
            }
            for r in rows
        ]
        output_path.write_text(json.dumps(export_list, indent=2, ensure_ascii=False), encoding="utf-8")
