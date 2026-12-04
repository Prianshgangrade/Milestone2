# 04 - RAG Evidence (Deliverable D6)

Evidence covering Azure Blob Storage (`bank-policies`), idempotent Qdrant vector ingestion, chunk statistics, citation behaviour, and safe `"not found"` gating using the real evaluation run recorded in [`eval/experiment_results.csv`](../eval/experiment_results.csv) and [`eval/experiment_summary.json`](../eval/experiment_summary.json).

## 1. Azure Blob Storage Corpus (`bank-policies`)

Five baseline policy documents stored in Azure Blob Storage container `bank-policies` and served exclusively via `document-service`:

| Blob Name | Role in Corpus | Chunks (`600/80` corpus total: 15) |
|---|---|---|
| [`sample-docs/01-savings-account-terms.txt`](../sample-docs/01-savings-account-terms.txt) | Savings account balances, tiers, KYC retention rules | Included (`points_count = 15` total) |
| [`sample-docs/02-fees-and-charges-schedule.txt`](../sample-docs/02-fees-and-charges-schedule.txt) | Foreign currency card markup, RTGS/NEFT fees | Included |
| [`sample-docs/03-loan-eligibility-policy.txt`](../sample-docs/03-loan-eligibility-policy.txt) | Personal loan age/salary/score criteria & docs | Included |
| [`sample-docs/04-card-dispute-procedure.txt`](../sample-docs/04-card-dispute-procedure.txt) | Card dispute timelines & fraud reporting window | Included |
| [`sample-docs/05-privacy-and-data-policy.txt`](../sample-docs/05-privacy-and-data-policy.txt) | Data protection & KYC record retention (`8 years`) | Included |
| [`sample-docs/06-fixed-deposit-policy.txt`](../sample-docs/06-fixed-deposit-policy.txt) | Reserved for live Demo Step 13 (`verify_demo_e2e.py` check 5) | Uploaded & ingested live during demo |

## 2. Qdrant Vector Store & Idempotent Ingestion

- **Embedding model:** Azure OpenAI `text-embedding-3-small` (`1536` dimensions verified on startup/ingest).
- **Vector DB:** Local Qdrant container (`bank_policy_chunks`), deterministic UUIDv5 point IDs from `chunk_id` (`<document_name>#p<page>-c<idx>`).
- **7-field payload per point:** `document_name`, `blob_path`, `page`, `chunk_id`, `upload_date`, `content_hash`, `text`.
- **Measured chunk counts (`E3`, documents `01..05`):**
  - `CHUNK_SIZE_TOKENS=300`, `OVERLAP=80` → `34` points in `bank_policy_chunks_c300`
  - `CHUNK_SIZE_TOKENS=600`, `OVERLAP=80` → `15` points in `bank_policy_chunks_c600` (chosen production size)
  - `CHUNK_SIZE_TOKENS=1000`, `OVERLAP=80` → `10` points in `bank_policy_chunks_c1000`
- **Threshold calibration:** Appendix B defaults `SIMILARITY_THRESHOLD` to `0.75`; for `text-embedding-3-small`, relevant policy matches score around `0.40-0.65`, so `SIMILARITY_THRESHOLD=0.40` was calibrated so answerable queries (`EV-01..06`, `EV-11`) pass while unanswerable queries (`EV-07`, `EV-08`) trigger canonical `NOT_FOUND` with zero chat tokens.
- **Re-ingestion idempotency:** Re-running `POST /ai/ingest` logs `UNCHANGED` per blob and preserves `points_count` without duplicates (`ai-assistant-service` ingest tests + E2E check 5).

## 3. Measured RAG Q&A and `"not found"` Evidence (`EV-01..EV-08`)

Measured per-case results from `eval/experiment_results.csv` under recommended `rag_v2_structured`, `CHUNK_SIZE_TOKENS=600`, `OVERLAP=80`:

| Case | Category | Question | `TOP_K=2` (Tokens / Latency) | `TOP_K=4` (Tokens / Latency) | Outcome & Sources |
|---|---|---|---|---|---|
| `EV-01` | Answerable | Savings account minimum balance | `1711` tok / `1873 ms` | `1711` tok / `1917 ms` | `PASSED` — cited `01-savings-account-terms.txt` |
| `EV-02` | Answerable | Overseas card transaction charges | `1514` tok / `2267 ms` | `2778` tok / `2112 ms` | `PASSED` — cited `02-fees-and-charges-schedule.txt` |
| `EV-03` | Answerable | Days to dispute a card transaction | `1473` tok / `1836 ms` | `2122` tok / `1417 ms` | `PASSED` — cited `04-card-dispute-procedure.txt` |
| `EV-04` | Multi-doc | Personal loan eligibility + required docs | `1843` tok / `2490 ms` (`cov=0.143`) | `2914` tok / `2558 ms` (`cov=0.857`) | Cited `03-loan-eligibility-policy.txt` (`TOP_K=8` hits `1.0` doc retrieval) |
| `EV-05` | Answerable | Branch RTGS charge for INR 600,000 | `1484` tok / `1463 ms` | `2762` tok / `2076 ms` | `PASSED` — cited `02-fees-and-charges-schedule.txt` |
| `EV-06` | Answerable | KYC record retention duration | `1608` tok / `1427 ms` | `2843` tok / `1536 ms` | `PASSED` — cited `05-privacy-and-data-policy.txt` |
| `EV-07` | Unanswerable | Bank's share price today | **`0` chat tok** / `170 ms` | **`0` chat tok** / `94 ms` | `PASSED` — canonical `NOT_FOUND`, `sources: []` |
| `EV-08` | Unanswerable | Safe deposit lockers & annual rent | **`0` chat tok** / `163 ms` | **`0` chat tok** / `138 ms` | `PASSED` — canonical `NOT_FOUND`, `sources: []` |

## 4. Live Screenshot & Endpoint Verification Checklist

Capture these views from the running stack (or Web UI `http://localhost:5173` **Admin** tab & Qdrant `http://localhost:6333/dashboard`) for D6 presentation:
1. Azure Blob container `bank-policies` (`GET /documents` or Admin panel listing docs `01..05`).
2. `POST /ai/ingest` output showing `points_count: 15`, followed by a second run showing `status: UNCHANGED` and `0` duplicates.
3. Qdrant dashboard collection `bank_policy_chunks` chunk count & 7 payload fields.
4. AI Assistant Q&A showing cited sources (`06-fixed-deposit-policy.txt` for Step 14) and zero-source safe `"I could not find this in the bank's documents"` response (Step 15).
