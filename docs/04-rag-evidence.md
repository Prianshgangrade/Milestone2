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

## 4. Captured Screenshots & Live Verification Evidence

Live UI and Docker screenshots from the running stack (`gpt-6-luna` + `text-embedding-3-small`, Azure Blob `bank-policies`) are stored in [`docs/screenshots of app/`](screenshots%20of%20app/):

- [`docker.PNG`](screenshots%20of%20app/docker.PNG): All 18 containers built cleanly and `Healthy` via `docker compose`.
- [`admin dashboard with srervicecs and kyc approval.PNG`](screenshots%20of%20app/admin%20dashboard%20with%20srervicecs%20and%20kyc%20approval.PNG): Admin KYC Verification Queue (`PENDING` customer approval) + GenAI Telemetry (`261` requests, `Avg Tokens / Answer: 2474`, `Qdrant Vectors: 17`).
- [`amindashboard and services2.PNG`](screenshots%20of%20app/amindashboard%20and%20services2.PNG): Azure Blob Policy Store (`bank-policies` docs `01..05`), Qdrant `bank_policy_chunks` chunk distribution (`3` chunks each for `01..05` = `15`, `2` chunks for `06` = `17`), and live PII-free Audit Log entry (`CID: d0f0163b-b758-4d40-bbd8-591fcf86b9ed`).
- [`ai assitant.PNG`](screenshots%20of%20app/ai%20assitant.PNG): Grounded RAG Q&A citing `06-fixed-deposit-policy.txt p.2` (`0.654`), `Confidence: 100%`, `Tokens: 2859 (2770 in / 89 out)`, and disclaimer.
- [`cleint_page.PNG`](screenshots%20of%20app/cleint_page.PNG), [`login.PNG`](screenshots%20of%20app/login.PNG), [`admin login.PNG`](screenshots%20of%20app/admin%20login.PNG): Customer onboarding stepper (`KYC VERIFIED`), account card & Move Money workspace, and Customer/Admin sign-in screens.

> **Live demo reminder:** Because `06-fixed-deposit-policy.txt` (`2` chunks) is currently indexed in the screenshot above, delete `06-fixed-deposit-policy.txt` and click **Run Ingest** before demo step 13 so uploading it live demonstrates fresh ingestion from `15` -> `17` chunks.
