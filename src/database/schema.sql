-- OpenFamilyOffice SQLite Relational Schema (v2)
-- Enables full ACID compliance, indexed queries, idempotency, audit trail, and referential integrity.

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    bank_name TEXT,
    entity_code TEXT NOT NULL,
    holder TEXT,
    purpose TEXT,
    currency TEXT NOT NULL DEFAULT 'BRL',
    bank_code TEXT,
    balance_cents INTEGER NOT NULL DEFAULT 0,
    account_type TEXT NOT NULL DEFAULT 'CHECKING',
    color TEXT NOT NULL DEFAULT 'indigo',
    active INTEGER NOT NULL DEFAULT 1,
    last_adjusted_at TEXT,
    observed_at TEXT,
    balance_source TEXT NOT NULL DEFAULT 'manual',
    version INTEGER NOT NULL DEFAULT 1,
    notes TEXT,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS account_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id TEXT NOT NULL,
    entity_code TEXT NOT NULL,
    alias_normalized TEXT NOT NULL,
    institution TEXT,
    currency TEXT NOT NULL DEFAULT 'BRL',
    created_at TEXT NOT NULL,
    UNIQUE(entity_code, alias_normalized, currency),
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS balance_observations (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    entity_code TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'BRL',
    balance_cents INTEGER NOT NULL,
    observed_date TEXT NOT NULL,
    effective_at TEXT NOT NULL,
    source TEXT NOT NULL,
    origin_event_id TEXT,
    is_retroactive INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    account_id TEXT,
    account_name TEXT NOT NULL,
    date TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    currency TEXT NOT NULL DEFAULT 'BRL',
    raw_description TEXT,
    clean_description TEXT,
    category_code TEXT,
    counterparty TEXT,
    is_transfer INTEGER NOT NULL DEFAULT 0,
    transfer_pair_id TEXT,
    reconciliation_status TEXT NOT NULL DEFAULT 'UNRECONCILED',
    source TEXT NOT NULL DEFAULT 'manual',
    statement_coverage_key TEXT,
    reversed_by_tx_id TEXT,
    reverses_tx_id TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    notes TEXT,
    receipt_id TEXT,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS receipts (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    image_storage_path TEXT,
    merchant_name TEXT,
    merchant_tax_id TEXT,
    issue_date TEXT,
    total_cents INTEGER NOT NULL DEFAULT 0,
    tax_cents INTEGER NOT NULL DEFAULT 0,
    discount_cents INTEGER NOT NULL DEFAULT 0,
    payment_method TEXT,
    card_last_digits TEXT,
    fiscal_access_key TEXT,
    matched_transaction_id TEXT,
    confidence_score REAL NOT NULL DEFAULT 1.0,
    source_channel TEXT,
    parser_engine TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS receipt_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    receipt_id TEXT NOT NULL,
    item_index INTEGER,
    description TEXT NOT NULL,
    quantity REAL NOT NULL DEFAULT 1.0,
    unit_measure TEXT,
    unit_price_cents INTEGER NOT NULL DEFAULT 0,
    total_price_cents INTEGER NOT NULL DEFAULT 0,
    category TEXT,
    FOREIGN KEY (receipt_id) REFERENCES receipts(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS financial_events (
    id TEXT PRIMARY KEY,
    operation TEXT NOT NULL,
    entity_code TEXT NOT NULL,
    actor TEXT NOT NULL,
    origin TEXT NOT NULL,
    request_id TEXT,
    payload_json TEXT NOT NULL,
    result_json TEXT,
    status TEXT NOT NULL,
    target_type TEXT,
    target_id TEXT,
    target_version INTEGER,
    undone_by_event_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    request_id TEXT PRIMARY KEY,
    operation TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT,
    entity_code TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    before_json TEXT,
    after_json TEXT,
    note TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS closed_periods (
    entity_code TEXT NOT NULL,
    period TEXT NOT NULL,
    closed_at TEXT NOT NULL,
    closed_by TEXT,
    PRIMARY KEY (entity_code, period)
);

CREATE TABLE IF NOT EXISTS statement_coverages (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'BRL',
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    source_file TEXT,
    imported_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS system_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS migrations_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    migration_name TEXT NOT NULL UNIQUE,
    applied_at TEXT NOT NULL,
    records_migrated INTEGER NOT NULL DEFAULT 0,
    checksum TEXT NOT NULL
);

-- P1: T05 Agenda, Cartões, Parcelas, Recorrências e Passivos
CREATE TABLE IF NOT EXISTS obligations (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    kind TEXT NOT NULL, -- PAYABLE | RECEIVABLE | DEBT
    title TEXT NOT NULL,
    counterparty TEXT,
    account_id TEXT,
    currency TEXT NOT NULL DEFAULT 'BRL',
    total_cents INTEGER NOT NULL,
    paid_cents INTEGER NOT NULL DEFAULT 0,
    principal_cents INTEGER,
    annual_interest_rate REAL,
    due_date TEXT NOT NULL,
    competence_period TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING', -- PENDING | PARTIAL | PAID | OVERDUE | CANCELLED
    source TEXT NOT NULL DEFAULT 'manual',
    settled_tx_id TEXT,
    recurrence_id TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS credit_cards (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    name TEXT NOT NULL,
    last_four TEXT,
    closing_day INTEGER NOT NULL DEFAULT 1,
    due_day INTEGER NOT NULL DEFAULT 10,
    limit_cents INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'BRL',
    account_id TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS card_installments (
    id TEXT PRIMARY KEY,
    card_id TEXT NOT NULL,
    entity_code TEXT NOT NULL,
    purchase_group_id TEXT NOT NULL,
    description TEXT NOT NULL,
    installment_number INTEGER NOT NULL,
    total_installments INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL,
    invoice_month TEXT NOT NULL, -- YYYY-MM
    due_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN', -- OPEN | PAID | CANCELLED
    settled_tx_id TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (card_id) REFERENCES credit_cards(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS recurrences (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    kind TEXT NOT NULL, -- PAYABLE | RECEIVABLE
    title TEXT NOT NULL,
    account_id TEXT,
    currency TEXT NOT NULL DEFAULT 'BRL',
    amount_cents INTEGER NOT NULL,
    day_of_month INTEGER NOT NULL,
    frequency TEXT NOT NULL DEFAULT 'MONTHLY', -- MONTHLY | WEEKLY | YEARLY
    status TEXT NOT NULL DEFAULT 'ACTIVE', -- ACTIVE | SUSPENDED
    last_generated_period TEXT,
    created_at TEXT NOT NULL
);

-- P1: T06 Patrimônio, Carteira e Qualidade dos Dados
CREATE TABLE IF NOT EXISTS wealth_positions (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    asset_class TEXT NOT NULL, -- CASH | B3_EQUITY | FIXED_INCOME | US_EQUITY | CRYPTO | REAL_ASSET | LIABILITY
    symbol TEXT,
    name TEXT NOT NULL,
    broker_or_custodian TEXT,
    currency TEXT NOT NULL DEFAULT 'BRL',
    quantity REAL NOT NULL DEFAULT 1.0,
    cost_basis_cents INTEGER NOT NULL DEFAULT 0,
    market_value_cents INTEGER NOT NULL DEFAULT 0,
    funded_by_account_id TEXT,
    liquidity_days INTEGER NOT NULL DEFAULT 0,
    quality_status TEXT NOT NULL DEFAULT 'OBSERVED', -- OBSERVED | RECONCILED | ESTIMATED | STALE | UNAVAILABLE
    source TEXT NOT NULL DEFAULT 'manual',
    reference_date TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS wealth_snapshots (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    total_assets_brl_cents INTEGER NOT NULL,
    total_liabilities_brl_cents INTEGER NOT NULL,
    net_worth_brl_cents INTEGER NOT NULL,
    coverage_pct REAL NOT NULL DEFAULT 100.0,
    net_inflows_cents INTEGER NOT NULL DEFAULT 0,
    market_fx_delta_cents INTEGER NOT NULL DEFAULT 0,
    adjustments_cents INTEGER NOT NULL DEFAULT 0,
    breakdown_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- P1: T07 Orçamento, Metas e Laboratório Financeiro
CREATE TABLE IF NOT EXISTS budgets (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    period TEXT NOT NULL, -- YYYY-MM
    category_code TEXT NOT NULL,
    limit_cents INTEGER NOT NULL,
    currency TEXT NOT NULL DEFAULT 'BRL',
    created_at TEXT NOT NULL,
    UNIQUE(entity_code, period, category_code)
);

CREATE TABLE IF NOT EXISTS goals (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    name TEXT NOT NULL,
    target_cents INTEGER NOT NULL,
    reserved_cents INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'BRL',
    target_date TEXT NOT NULL,
    linked_account_id TEXT,
    priority INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'ACTIVE',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS saved_scenarios (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    name TEXT NOT NULL,
    horizon_months INTEGER NOT NULL DEFAULT 12,
    assumptions_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- P1: T08 Consultor Proativo e Memória Financeira
CREATE TABLE IF NOT EXISTS wealth_policy (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    reserve_target_months REAL NOT NULL DEFAULT 6.0,
    working_capital_cents INTEGER NOT NULL DEFAULT 0,
    horizon_years INTEGER NOT NULL DEFAULT 5,
    planned_monthly_contribution_cents INTEGER NOT NULL DEFAULT 0,
    max_single_asset_pct REAL NOT NULL DEFAULT 25.0,
    max_fx_exposure_pct REAL NOT NULL DEFAULT 40.0,
    school_weights_json TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'family_input',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS advisor_memory (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    memory_type TEXT NOT NULL, -- FACT | PREFERENCE | DECISION | DISMISSED_ALERT
    key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    evidence_hash TEXT,
    source TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS advisor_briefings (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    evidence_hash TEXT NOT NULL,
    actions_json TEXT NOT NULL,
    summary_text TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- P2: T09 Caixa de Entrada e Regras de Classificação
CREATE TABLE IF NOT EXISTS inbox_items (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    origin_type TEXT NOT NULL, -- RECEIPT | OFX | INVOICE_PDF | FORM | TRANSCRIPTION | ANDROID_NOTIF
    source_file TEXT,
    line_ref TEXT,
    raw_text TEXT,
    extracted_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING_REVIEW', -- PENDING_REVIEW | APPROVED | REJECTED | MATCHED
    matched_tx_id TEXT,
    rejection_reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS classification_rules (
    id TEXT PRIMARY KEY,
    entity_code TEXT NOT NULL,
    pattern TEXT NOT NULL,
    category_code TEXT NOT NULL,
    counterparty TEXT,
    account_id TEXT,
    hits INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

-- Optimized query indexes
CREATE INDEX IF NOT EXISTS idx_accounts_entity ON accounts(entity_code);
CREATE INDEX IF NOT EXISTS idx_account_aliases_norm ON account_aliases(alias_normalized);
CREATE INDEX IF NOT EXISTS idx_balance_obs_acct ON balance_observations(account_id, observed_date);
CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions(date);
CREATE INDEX IF NOT EXISTS idx_transactions_account ON transactions(account_name);
CREATE INDEX IF NOT EXISTS idx_transactions_entity ON transactions(entity_code);
CREATE INDEX IF NOT EXISTS idx_transactions_category ON transactions(category_code);
CREATE INDEX IF NOT EXISTS idx_financial_events_req ON financial_events(request_id);
CREATE INDEX IF NOT EXISTS idx_audit_logs_target ON audit_logs(target_type, target_id);
CREATE INDEX IF NOT EXISTS idx_receipts_date ON receipts(issue_date);
CREATE INDEX IF NOT EXISTS idx_receipts_merchant ON receipts(merchant_name);
CREATE INDEX IF NOT EXISTS idx_receipts_matched_tx ON receipts(matched_transaction_id);
CREATE INDEX IF NOT EXISTS idx_receipt_items_receipt_id ON receipt_items(receipt_id);
