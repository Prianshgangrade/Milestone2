# Postman API Collection Guide (Deliverable D3)

The complete Postman v2.1 API collection lives at [`postman/bank-genai-capstone.postman_collection.json`](../postman/bank-genai-capstone.postman_collection.json). It routes every request through `api-gateway` (`{{baseUrl}}`, default `http://localhost:8000`), automatically propagates `X-Correlation-ID` (`{{$guid}}`), chains auth/customer/account/transfer variables via Postman test scripts, and asserts HTTP status codes, JSON error envelopes, RBAC, and AI guardrail responses.

---

## 1. Collection Variables

| Variable | Populated By | Purpose |
|---|---|---|
| `baseUrl` | Default `http://localhost:8000` | Single entry point (`api-gateway`) |
| `adminEmail`, `adminPassword` | Set locally from `.env` before running | Admin login (`ADMIN_EMAIL` / `ADMIN_PASSWORD`; placeholder `SET-LOCALLY-from-.env` in repo) |
| `userPassword` | Default `Str0ng-Pass!` | Shared password for test customers A and B |
| `emailA`, `emailB`, `userIdA`, `userIdB` | Folder `1 Auth` (`Register customer A/B`) | Dynamic per-run customer identities |
| `tokenA`, `tokenB`, `adminToken` | Folder `1 Auth` (`Login A`, `Login B`, `Login admin`) | Bearer JWTs |
| `customerIdA`, `customerIdB` | Folder `2 Customers` (`Create profile A/B`) | UUIDs verified by `ADMIN` in `Verify Customer A/B KYC (ADMIN)` |
| `accountIdA`, `accountIdB`, `accountNumberA`, `accountNumberB` | Folder `3 Accounts` (`Open account A/B`) | Source and destination accounts |
| `requestId`, `transferTxId` | Folder `4 Transactions` (`Transfer A -> B`) | Idempotency replay test key and resulting transaction ID |

---

## 2. Folder Structure & Test Coverage (8 Folders, Sequential Run Order)

Run folders `0` through `7` sequentially via **Postman Collection Runner** (`newman run` or Postman desktop):

| Folder | Requests | Key Verification Assertions |
|---|---|---|
| **0 Health** | `GET /health (gateway)` | `200`, `status === "ok"` |
| **1 Auth** | `Register customer A`, `Register customer B`, `Register duplicate email A -> 409`, `Login A`, `Login B`, `Login admin`, `Login wrong password -> 401`, `Protected route without token -> 401` | Saves JWTs/IDs, checks `409 EMAIL_ALREADY_EXISTS`, `401 INVALID_CREDENTIALS`, `401 UNAUTHORIZED` |
| **2 Customers** | `Create profile A`, `Create profile B`, `Create profile A again -> 409`, `GET /customers/me (A)`, `Open account before KYC -> 409`, `List Customers as CUSTOMER -> 403`, `List Pending KYC Queue (ADMIN)`, `Verify Customer A KYC (ADMIN)`, `Verify Customer B KYC (ADMIN)` | Verifies `kyc_status === "PENDING"` on creation, `409 KYC_NOT_VERIFIED` before approval, `403 FORBIDDEN_ROLE` for customers on `/customers`, and `ADMIN` approval to `VERIFIED` |
| **3 Accounts** | `Open account A (SAVINGS)`, `Open account B (SAVINGS)`, `List accounts (A)`, `Get own account (A)`, `Get B's account as A -> 403` | Verifies initial `0.00` balance, generated `account_number`, and `403 FORBIDDEN_RESOURCE` isolation (`B2`, `B7`) |
| **4 Transactions** | `Deposit 1500 to A`, `Withdraw overdraft -> 409`, `Withdraw 100 from A`, `Transfer A -> B (new requestId)`, `Transfer replay same requestId -> 200`, `Transfer reused requestId, different amount -> 409`, `Get own account A after transfer`, `Statement A (from/to)`, `Statement of B as A -> 403` | Verifies `409 INSUFFICIENT_FUNDS`, atomic transfer, idempotent replay (`200`, `idempotent_replay: true`, no double-debit), `409 IDEMPOTENCY_CONFLICT`, running balance, and statement ownership (`B3`–`B5`, `B7`) |
| **5 Notifications** | `Notifications A`, `Notifications B` | Verifies RabbitMQ async `TRANSFER_SENT` (A) and `TRANSFER_RECEIVED` (B) notifications (`B6`) |
| **6 Documents** | `Upload document (ADMIN)`, `List documents (ADMIN)`, `Get document (ADMIN)`, `Delete unknown document (ADMIN) -> 404`, `Upload document as CUSTOMER -> 403` | Verifies Azure Blob upload/list/download (`bank-policies`), `404 DOCUMENT_NOT_FOUND`, and `403 FORBIDDEN_ROLE` (`RAG-01`) |
| **7 AI** | `Ingest #1 (ADMIN)`, `Ingest #2 (ADMIN) - unchanged`, `Chat answerable EV-01`, `Chat not found EV-07`, `Chat injection EV-09 -> 400`, `Chat PII EV-11`, `Chat action request EV-12`, `Chat out of scope (poem)`, `Chat human escalation`, `Explain own transactions (A)`, `Explain B's account as A -> 403`, `Audit logs (ADMIN)`, `AI stats (ADMIN)`, `Audit logs as CUSTOMER -> 403` | Verifies idempotent Qdrant ingestion, cited RAG answer, threshold `NOT_FOUND`, injection `400 PROMPT_INJECTION_BLOCKED`, PII masking (`EV-11`), action/scope refusals, human escalation, `get_recent_transactions` tool call, `403` isolation, audit logs, and token stats (`RAG-02..06`, `LLM-01..06`, `GOV-01..08`) |

---

## 3. Running Locally

1. Start the stack (`docker compose up -d --build`) and upload `sample-docs/01..05` to Azure Blob `bank-policies` beforehand (Folder `7 AI` -> `Ingest #1` indexes them).
2. In Postman: **Import** `postman/bank-genai-capstone.postman_collection.json`.
3. Open Collection **Variables** and set `adminPassword` (and `adminEmail` if changed from `admin@bank.example`) from your local `.env`. **Never save secrets back into the JSON file in Git.**
4. Run folders `0` through `7` in order via **Run collection**.
