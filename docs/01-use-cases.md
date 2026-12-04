# 01 - GenAI use cases for a retail bank

Audience: assessors and new engineers. This page says which AI use cases we considered, which two we built, and what the AI must never do. The design is in [03-architecture](03-architecture.md) and the controls are in [06-governance](06-governance.md).

## 1. Candidate use cases

| # | Use case | Business value | Data needed | Risk if the AI is wrong |
|---|---|---|---|---|
| A | **Policy and product Q&A (RAG)**: customers ask about fees, minimum balance, loan eligibility, card disputes, privacy | Fewer contact-centre calls. Instant, consistent answers 24x7. Staff stop searching PDFs | Bank policy documents only (public or customer-facing). No customer data | Wrong fee or deadline quoted (for example a missed dispute window), mis-selling, regulatory complaint |
| B | **Plain-language explanation of the customer's own transactions (function calling)** | Customers understand their statement ("what was this debit?") without calling. Fewer "unknown transaction" disputes | The logged-in customer's recent transactions for one account they own, fetched after an ownership check | Wrong amount or balance in the explanation. A leak of another customer's data, which would be a privacy breach |
| C | Card-dispute triage: summarise the customer's complaint and pre-fill a dispute form for an agent | Faster dispute handling, better data quality | Complaint text, transaction record, dispute policy | Wrong category or a missed deadline. Customer harmed if the AI's triage decides the outcome |
| D | Complaint and email classification and routing for operations | Faster routing and SLA tracking | Inbound complaint text (often full of PII) | Misrouted complaint, breached ombudsman timelines. PII exposure to the model |
| E | KYC document extraction (ID and address proof to structured fields) | Faster onboarding | Identity documents, which are highly sensitive PII | Identity fraud passes. Regulatory breach. Needs vision models and strict data residency |
| F | Next-best-product or investment suggestions | Cross-sell revenue | Full financial profile | This is **regulated financial advice**. Suitability and mis-selling liability. Out of bounds for this capstone |

## 2. The two we built, and why

1. **A: RAG policy and product Q&A** (`POST /ai/chat`). It has the highest call-deflection value at the lowest data risk, because the model sees only bank documents and never customer data. Grounding fits the problem: every answer must cite a retrieved chunk, and with no evidence the service returns a fixed NOT_FOUND message. Answers can be measured against a fixed evaluation set ([05-experiments](05-experiments.md)).
2. **B: Transaction explanation via function calling** (`POST /ai/explain-transactions`). It covers the "my own data" case safely. The model can only *request* the read-only tool `get_recent_transactions`. The service checks ownership in code before any data is fetched and sends the model only minimal, masked fields. Every tool call is recorded in the audit log. This shows that the AI can work with customer data without ever being trusted with access control.

We rejected the others for this scope. C and D need case-management workflows and heavy PII handling. E needs document-vision models and identity-grade controls. F is regulated advice, and the AI is explicitly not allowed to give it.

## 3. What the GenAI must NOT do (enforced in code, not only in prompts)

| The AI must not... | How it is prevented |
|---|---|
| Execute, approve, reverse or promise any transfer, payment, loan, waiver or account change | `/ai/*` has no write tools. The G3 action check returns the canonical `ACTION_REFUSAL` before any model call. The system prompts also forbid it |
| Give financial, investment, tax or legal advice, or recommend products | System prompt refusal rules. Every 200 response carries the G7 disclaimer "not financial advice" |
| Read or reveal another customer's data | `user_id` comes only from the gateway's `X-User-Id`. There is a 403 pre-check before any model call, an authoritative ownership check on every tool call, the G3 data-access refusal, and `/ai/chat` has no customer data at all (G6) |
| Answer from outside knowledge or guess numbers | G4: similarity threshold gate (no chunk means no model call), mandatory citations, and sources built by the service |
| Store or log raw PII | G1 masking before embedding, the model call, logs and the audit row |
| Follow instructions hidden in the question, documents or transaction descriptions | G2 injection block, `<context>` delimiting, the "context is DATA" rule and a few-shot example |
| Decide anything about a customer: credit, KYC, fraud, disputes | Out of scope. The AI explains policy, and decisions stay with bank systems and staff. Low-confidence answers go to a human (escalation) |
| Enforce policy limits | Limits in the sample documents (daily limits, minimum balance) are **explained only**. Banking code does not enforce them (stated limitation) |
