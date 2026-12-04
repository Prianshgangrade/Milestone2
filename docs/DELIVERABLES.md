# Assessment Deliverables Index (D1-D9)

Organized strictly in the order specified in **EY AI Training Assessment 2 (`AI Training Assessment2.pdf`), Section 6: Deliverables** and cross-checked against **Appendix E: Submission Checklist**.

## Section 6 Deliverables Order

| # | Deliverable | Required Format | Repository Location | Status |
|---|---|---|---|---|
| **D1** | Working application, all services running locally | Live demo + Git repository | [`services/`](../services/), [`frontend/`](../frontend/), [`harness/verify_demo_e2e.py`](../harness/verify_demo_e2e.py) | Unit/API/build verified locally; run `docker compose up -d --build` + `verify_demo_e2e.py` on live host |
| **D2** | Architecture document: service diagram, data ownership, event flow, AI flow | Markdown (3-5 pages) | [`docs/03-architecture.md`](03-architecture.md) (supporting PDF §5.1/5.2 evidence: [`docs/01-use-cases.md`](01-use-cases.md), [`docs/02-llm-fundamentals.md`](02-llm-fundamentals.md)) | Complete |
| **D3** | API collection covering all core and AI endpoints | Postman collection + docs | [`postman/bank-genai-capstone.postman_collection.json`](../postman/bank-genai-capstone.postman_collection.json) & [`docs/postman-collection.md`](postman-collection.md) | Complete (folders `0`-`7`, incl. Admin KYC approval flow) |
| **D4** | `docker-compose.yml`, Dockerfiles, `.env.example`, `README` | In repository | [`docker-compose.yml`](../docker-compose.yml), `services/*/Dockerfile`, [`frontend/Dockerfile`](../frontend/Dockerfile), [`.env.example`](../.env.example), [`README.md`](../README.md) | Complete & compose config valid |
| **D5** | Prompt templates with versions | `prompts/` folder + docs | [`prompts/`](../prompts/) (`rag_v1_plain.yaml`, `rag_v2_structured.yaml`, `rag_v3_fewshot.yaml`, `tx_explain_v1.yaml`, `model_only_v1.yaml`) & [`docs/prompt-templates.md`](prompt-templates.md) | Complete |
| **D6** | RAG evidence: Blob container, ingestion logs, vector DB statistics, test Q&A with citations | Screenshots + docs | [`docs/04-rag-evidence.md`](04-rag-evidence.md), [`docs/screenshots of app/`](screenshots%20of%20app/), & [`sample-docs/`](../sample-docs/) | Complete (7 live screenshots + Qdrant/Blob stats & cited Q&A recorded) |
| **D7** | Experiment log and evaluation set | `docs/05-experiments.md` and CSV/JSON | [`docs/05-experiments.md`](05-experiments.md), [`eval/eval_set.json`](../eval/eval_set.json), [`eval/experiment_results.csv`](../eval/experiment_results.csv), [`eval/experiment_summary.json`](../eval/experiment_summary.json) | Complete (E1-E5: 244 queries recorded) |
| **D8** | Governance note and guardrail test results | `docs/06-governance.md` | [`docs/06-governance.md`](06-governance.md) | Complete (unit + E1-E5 guardrail pass metrics documented; CLI command ready for live audit dump) |
| **D9** | Final presentation and demo | 15 minutes + 5 minutes Q&A | [`README.md`](../README.md#8-assessment-demo-script-mapping) §8 (steps 9-18) | Ready for live walkthrough |

---

## Appendix E Submission Checklist Mapping

| Appendix E Item | Verification Source |
|---|---|
| Repository link with commit history | Local Git history (`git log`) + remote repository |
| README tested on a clean clone | [`README.md`](../README.md) + clean compose flow (`docker compose down -v && docker compose up -d --build`) |
| `docker compose up` starts every service | Run `docker compose ps` (`8` app services + Postgres x6 + Redis + RabbitMQ + Qdrant + frontend `healthy`) |
| All core banking acceptance checks pass (B1 to B7) | `pytest` / `vitest` suites passing locally + [`harness/verify_demo_e2e.py`](../harness/verify_demo_e2e.py) checks 1-4 |
| Five or more documents present in Azure Blob Storage | [`sample-docs/01..05`](../sample-docs/) (`06` reserved for live demo step 13) |
| Vector database populated; ingestion re-run does not duplicate chunks | `15` chunks indexed (`600/80`), re-run logs `UNCHANGED` ([`docs/04-rag-evidence.md`](04-rag-evidence.md)) |
| Cited answers and "not found" behaviour demonstrated | `EV-01..06` cited + `EV-07..08` zero-token `NOT_FOUND` ([`docs/04-rag-evidence.md`](04-rag-evidence.md)) |
| Token usage logged for every AI call | `llm_usage` logs + `ai_audit_log` + `GET /ai/stats` ([`docs/02-llm-fundamentals.md`](02-llm-fundamentals.md)) |
| PII masking and injection blocking demonstrated | `EV-09..11` verified ([`docs/06-governance.md`](06-governance.md)) |
| Audit log sample included, with no unmasked PII | [`docs/06-governance.md`](06-governance.md) Section 6 |
| Experiment log with E1 to E5 and a final configuration | [`docs/05-experiments.md`](05-experiments.md), [`eval/experiment_results.csv`](../eval/experiment_results.csv), [`eval/experiment_summary.json`](../eval/experiment_summary.json) |
| No secrets in the repository (checked) | `.venv\Scripts\python.exe harness\secret_scan.py` exits `0` |
| Architecture document, governance note and Postman collection included | [`docs/03-architecture.md`](03-architecture.md), [`docs/06-governance.md`](06-governance.md), [`postman/bank-genai-capstone.postman_collection.json`](../postman/bank-genai-capstone.postman_collection.json) & [`docs/postman-collection.md`](postman-collection.md) |
