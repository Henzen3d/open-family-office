# T01 · Mapa de Entrada, Validação, Armazenamento, Proxy e Reprodução

**Data do diagnóstico:** 27 de novembro de 2026 (checkout base `e28adee`)

## 1. Mapa de escritores e leitores por domínio

| Domínio | Armazenamento legado | Escritores identificados | Leitores identificados |
| --- | --- | --- | --- |
| Contas bancárias | `data/accounts.json` | `AccountManager.save_accounts`, `AccountManager.adjust_balance`, `settings_router` (`/api/accounts`, `/api/accounts/adjust-balance`), `SmartRouter.execute_chat` (ramo `parse_balance_list`) | `AccountManager.load_accounts`, `ReportsManager`, `assistant_tools.get_account_balances`, `strategy_router`, `economic_schools_router`, `settings_router` |
| Livro-Razão | `data/ledger/transactions.csv` | `LedgerManager.save_transactions`, `chat_router.confirm_ledger_card` (`/api/ledger/confirm-card`), `receipts_router.apply_receipt_correction`, `ExpenseEstimatorEngine`, `OfxParser` / `statements_router`, `cli.py` | `LedgerManager.load_transactions`, `ReportsManager`, `MonthlyClosing`, `assistant_tools.query_transactions`, `SmartRouter` |
| Recibos / Cupons | `data/receipts/receipts_db.json` | `ReceiptStore.save_receipt`, `receipts_router` (`/api/receipts/upload`, `apply_receipt_correction`) | `ReceiptStore.load_receipts`, `SmartRouter`, `ReportsManager` |
| Carteira US | `data/portfolio/us_stocks.json` | `PortfolioManager.save_positions`, `portfolio_router`, `SmartRouter.execute_chat` (ramo `parse_us_stocks_list`) | `PortfolioManager.load_positions`, `portfolio_router` |
| Auditoria | `data/governance/*.jsonl` | `AccountManager.adjust_balance` (`balance_adjustments.jsonl`), `_append_correction_audit` (`receipt_corrections.jsonl`) | Leitura manual / auditoria |
| SQLite | `data/openfamilyoffice.db` | `DatabaseManager`, `CsvToSqliteMigrator` (não conectado aos fluxos ativos de escrita no checkout base) | `tests/test_database_migration.py` |

## 2. Fronteira de rede, proxy e acesso

- `ofo-api` (FastAPI/Uvicorn) escuta em `:8000` dentro da rede `ofo-network` (`docker-compose.yml`), publicado no host em `${HOST_API_PORT:-8001}:8000`.
- `ofo-web` (Next.js) escuta em `:3000` e faz rewrite de `/api/py/:path*` e `/api/:path*` para `BACKEND_INTERNAL_URL` (`http://ofo-api:8000`) via `web/next.config.mjs`.
- `ofo-tunnel` (`cloudflared`) aponta para `ofo-web:3000`, expondo todas as rotas `/api/*` do FastAPI através do proxy Next.js.
- **Conclusão de fronteira:** não há middleware de autenticação por rota no proxy; portanto, identidade do ator, escopo (`entity_code`, bloqueio de `CONSOLIDADO` para escrita) e validação de payload precisam ser impostos na fronteira do serviço único de escrita no backend, incluindo rotas legadas como `/api/ledger/confirm-card` e `/api/accounts/adjust-balance`.

## 3. Reprodução do checkout base

1. `parse_balance_list("Tenho R$ 1.250,00 no banco Y.")`, `parse_balance_list("Tenho R$ 1.250,00 no Nubank.")` e `parse_balance_list("Tenho US$ 350 na Wise.")` retornam `None`.
2. `parse_balance_list("Simule se eu tivesse R$ 2.000 de saldo no Nubank.")` retorna ajuste de `R$ 2.000,00` para `nubank_pf`, que em `SmartRouter.execute_chat()` entra diretamente no ramo de escrita de `AccountManager.adjust_balance()`.
3. `web/app/page.tsx` envia `context_entity: selectedEntityChat` com default inicial `'inter_cnpj'` na aba `'all'`, não propaga `conversation_id`, e `handleConfirmCard` marca `CONFIRMED` para qualquer `res.ok`, mesmo quando `/api/ledger/confirm-card` retorna `status: "RECEIPT_NOT_FOUND"`.
4. `tests/fixtures/phrases_acceptance.json` fixado com 22 frases canônicas em pt-BR e `tests/fixtures/synthetic_family.py` criado com fixtures isoladas para Família, Fix e Facilita.
