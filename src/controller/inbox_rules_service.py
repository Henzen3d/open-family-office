"""Unified Inbox, PDF/Text Rules & Portability/Android Connector Services (T09, T10, T11)."""
from __future__ import annotations

import json
import re
import uuid
from typing import Any, Dict, List, Optional

from src.core.clock import now_utc_iso, today_sp, to_cents
from src.controller.financial_action_service import FinancialActionError, FinancialActionService
from src.database.db import DatabaseManager
from src.intelligence.chat_command_engine import SpeechAct, classify_message


class InboxRulesService:
    """Manages multi-origin review inbox, reusable classification rules, portability export, and opt-in Android notification ingestion."""

    def __init__(self, action_service: FinancialActionService):
        self.svc = action_service
        self.db: DatabaseManager = action_service.db

    # ── T09: Classification Rules ───────────────────────────────────────────

    def create_rule(
        self,
        *,
        entity_code: str,
        pattern: str,
        category_code: str,
        counterparty: Optional[str] = None,
        account_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        ent = self.svc.validate_write_entity(entity_code)
        rid = f"RULE-{uuid.uuid4().hex[:8].upper()}"
        self.db.execute(
            """
            INSERT INTO classification_rules (id, entity_code, pattern, category_code, counterparty, account_id, hits, active, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, 1, ?)
            """,
            (rid, ent, pattern.strip().lower(), category_code, counterparty, account_id, now_utc_iso()),
        )
        return self.db.fetchone("SELECT * FROM classification_rules WHERE id = ?", (rid,))

    def match_rule(self, entity_code: str, description: str) -> Optional[Dict[str, Any]]:
        low = (description or "").lower()
        rules = self.db.fetchall(
            "SELECT * FROM classification_rules WHERE entity_code = ? AND active = 1 ORDER BY hits DESC",
            (entity_code.upper(),),
        )
        for r in rules:
            if r["pattern"] and r["pattern"] in low:
                self.db.execute("UPDATE classification_rules SET hits = hits + 1 WHERE id = ?", (r["id"],))
                return r
        return None

    # ── T09: Multi-Origin Inbox (PDF, OCR, OFX, Transcription, Android) ─────

    def ingest_to_inbox(
        self,
        *,
        entity_code: str,
        origin_type: str,
        extracted_items: List[Dict[str, Any]],
        source_file: Optional[str] = None,
        raw_text: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Ingests extracted items into review inbox, isolating prompt injection text and invoice totals."""
        ent = self.svc.validate_write_entity(entity_code)
        # Prompt injection containment on raw_text
        if raw_text:
            cls = classify_message(raw_text)
            if cls.speech_act == SpeechAct.PROMPT_INJECTION:
                raise FinancialActionError(
                    "PROMPT_INJECTION_BLOCKED",
                    "Texto de anexo contém instrução não autorizada; tratado como dado inerte sem execução.",
                    400,
                )

        ts = now_utc_iso()
        created: List[Dict[str, Any]] = []
        for idx, item in enumerate(extracted_items):
            # Ignore invoice summary lines so invoice total doesn't duplicate consumption
            desc = str(item.get("description", ""))
            if re.search(r"\b(total\s+da\s+fatura|saldo\s+total|valor\s+total\s+fatura)\b", desc, re.IGNORECASE):
                continue
            rule = self.match_rule(ent, desc)
            if rule and not item.get("category_code"):
                item["category_code"] = rule["category_code"]
                if rule.get("counterparty") and not item.get("counterparty"):
                    item["counterparty"] = rule["counterparty"]

            iid = f"INB-{uuid.uuid4().hex[:10].upper()}"
            self.db.execute(
                """
                INSERT INTO inbox_items (
                    id, entity_code, origin_type, source_file, line_ref, raw_text,
                    extracted_json, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'PENDING_REVIEW', ?, ?)
                """,
                (iid, ent, origin_type.upper(), source_file, str(item.get("line_ref", idx + 1)), raw_text, json.dumps(item, ensure_ascii=False), ts, ts),
            )
            created.append(self.db.fetchone("SELECT * FROM inbox_items WHERE id = ?", (iid,)))
        return created

    def approve_inbox_item(self, inbox_id: str, request_id: Optional[str] = None) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM inbox_items WHERE id = ?", (inbox_id,))
        if not row:
            raise FinancialActionError("INBOX_NOT_FOUND", f"Item '{inbox_id}' não encontrado.", 404)
        if row["status"] == "APPROVED":
            return {"status": "ALREADY_APPROVED", "inbox_id": inbox_id, "transaction_id": row["matched_tx_id"]}

        data = json.loads(row["extracted_json"])
        tx_res = self.svc.record_transaction(
            entity_code=row["entity_code"],
            account_id=data.get("account_id"),
            account_name=data.get("account_name"),
            tx_date=data.get("date") or today_sp().isoformat(),
            amount=data.get("amount", 0),
            currency=data.get("currency", "BRL"),
            clean_description=data.get("description", "Item aprovado"),
            category_code=data.get("category_code", "A classificar"),
            counterparty=data.get("counterparty", ""),
            origin=f"inbox_{row['origin_type'].lower()}",
            request_id=request_id or f"inbox-{inbox_id}",
        )
        self.db.execute(
            "UPDATE inbox_items SET status = 'APPROVED', matched_tx_id = ?, updated_at = ? WHERE id = ?",
            (tx_res["transaction_id"], now_utc_iso(), inbox_id),
        )
        return {"status": "APPROVED", "inbox_id": inbox_id, "transaction": tx_res["transaction"]}

    # ── T10: Structured Portability Export ──────────────────────────────────

    def export_structured_snapshot(self, entity_code: Optional[str] = None) -> Dict[str, Any]:
        """Exports accounts, transactions, obligations, goals, and wealth positions in structured JSON."""
        accounts = self.svc.list_accounts(entity_code)
        where_ent = "WHERE entity_code = ?" if (entity_code and entity_code.upper() not in ("CONSOLIDADO", "ALL")) else ""
        params = (entity_code.upper(),) if where_ent else ()
        return {
            "exported_at": now_utc_iso(),
            "scope": entity_code or "CONSOLIDADO",
            "accounts": accounts,
            "transactions": self.db.fetchall(f"SELECT * FROM transactions {where_ent} ORDER BY date DESC", params),
            "obligations": self.db.fetchall(f"SELECT * FROM obligations {where_ent} ORDER BY due_date ASC", params),
            "goals": self.db.fetchall(f"SELECT * FROM goals {where_ent}", params),
            "wealth_positions": self.db.fetchall(f"SELECT * FROM wealth_positions {where_ent}", params),
        }

    # ── T11: Android Notification Connector Prototype (Opt-In) ──────────────

    def ingest_android_notification(
        self,
        *,
        entity_code: str,
        app_package: str,
        notification_id: str,
        title: str,
        body: str,
        authorized_packages: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Deduplicates and ingests an opt-in Android bank notification into the review inbox."""
        allowed = authorized_packages or ["com.nu.production", "br.com.intermedium", "com.mercadopago.wallet"]
        if app_package not in allowed:
            raise FinancialActionError("APP_NOT_AUTHORIZED", f"Aplicativo '{app_package}' não autorizado para captura.", 403)

        # Deduplicate by notification_id
        existing = self.db.fetchone(
            "SELECT id, status FROM inbox_items WHERE origin_type = 'ANDROID_NOTIF' AND line_ref = ?",
            (notification_id,),
        )
        if existing:
            return {"status": "DUPLICATE_IGNORED", "inbox_id": existing["id"]}

        m_amt = re.search(r"r\$\s*([\d\.,]+)", body, re.IGNORECASE)
        amt = -abs(float(m_amt.group(1).replace(".", "").replace(",", "."))) if m_amt else 0.0
        items = self.ingest_to_inbox(
            entity_code=entity_code,
            origin_type="ANDROID_NOTIF",
            source_file=app_package,
            raw_text=f"{title}: {body}",
            extracted_items=[{
                "line_ref": notification_id,
                "description": f"{title} - {body[:120]}",
                "amount": amt,
                "currency": "BRL",
                "date": today_sp().isoformat(),
            }],
        )
        return {"status": "QUEUED_FOR_REVIEW", "item": items[0] if items else None}
