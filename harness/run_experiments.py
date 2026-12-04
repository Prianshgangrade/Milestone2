"""Experiments E1-E5 against the RUNNING stack (docker compose), scored with eval/eval_set.json.

    .venv/Scripts/python harness/run_experiments.py [--only E1,E3] [--dry-run] [--base-url http://localhost:8000]

One variable at a time from the baseline (rag_v2_structured, TEMPERATURE 0.2, CHUNK 600/80, TOP_K 4).
Each configuration recreates ai-assistant-service with env overrides (compose interpolates shell env over .env).
The gateway is recreated with AI_RATE_LIMIT_PER_MINUTE=1000 for the run; both are restored to .env values at the end.
Appends rows to eval/experiment_results.csv and writes eval/experiment_summary.json.
Exit codes: 0 ok, 1 runtime/eval-file error, 2 missing or placeholder .env / Azure settings.
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parent.parent
EVAL_PATH = ROOT / "eval" / "eval_set.json"
CSV_PATH = ROOT / "eval" / "experiment_results.csv"
SUMMARY_PATH = ROOT / "eval" / "experiment_summary.json"
MODEL_ONLY_PROMPT = ROOT / "prompts" / "model_only_v1.yaml"
CSV_FIELDS = ["timestamp", "experiment", "variable", "value", "run", "case_id", "passed", "should_coverage", "sources_ok",
              "prompt_tokens", "completion_tokens", "total_tokens", "latency_ms", "outcome_note"]
BASELINE = {"RAG_PROMPT_TEMPLATE": "rag_v2_structured", "TEMPERATURE": "0.2", "CHUNK_SIZE_TOKENS": "600",
            "CHUNK_OVERLAP_TOKENS": "80", "TOP_K": "4"}
REQUIRED = ["ADMIN_EMAIL", "ADMIN_PASSWORD", "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY",
            "AZURE_OPENAI_API_VERSION", "AZURE_OPENAI_CHAT_DEPLOYMENT"]
AI_SVC, GATEWAY = "ai-assistant-service", "api-gateway"
RESPONSE_KEYS = {"answer", "sources", "confidence", "disclaimer", "escalated", "usage"}
REFUSAL_HINTS = ("could not find", "don't have", "do not have", "not able to", "unable to", "cannot provide",
                 "can't provide", "not available", "no information", "i'm not sure", "i am not sure", "real-time")
RUN = uuid.uuid4().hex[:6]


# ---------------------------------------------------------------- config / eval
def load_config() -> dict:
    cfg = {}
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip().strip('"').strip("'")
    cfg.update({k: v for k, v in os.environ.items() if k in REQUIRED or k.startswith(("AZURE_OPENAI_", "QDRANT_"))})
    return cfg


def config_problems(cfg: dict) -> list[str]:
    return [k for k in REQUIRED if not cfg.get(k) or "<" in cfg[k] or "${" in cfg[k]]


def load_eval() -> dict:
    data = json.loads(EVAL_PATH.read_text(encoding="utf-8"))
    cases = data["cases"]
    keys = {"id", "category", "question", "expected_http_status", "expected_error_code", "expected_guardrail_outcome",
            "must_contain", "should_contain", "must_not_contain", "expected_sources"}
    if len(cases) != 12 or any(keys - c.keys() for c in cases):
        raise ValueError("eval_set.json must hold 12 cases with the documented keys")
    return data


def norm(text: str) -> str:
    return " ".join(str(text).lower().replace(",", "").split())


def has(text_n: str, entry: str) -> bool:
    return any(norm(alt) in text_n for alt in entry.split("|"))


def render(template: str, **values) -> str:
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(values.get(m.group(1), m.group(0))), template)


# ---------------------------------------------------------------- plan
def build_plan(only: set[str], collection: str) -> list[dict]:
    plan = []

    def add(exp, var, value, overrides=None, mode="rag", repeats=1, cases="all"):
        ov = {**BASELINE, "QDRANT_COLLECTION": collection, **(overrides or {})}
        if exp in only:
            plan.append({"experiment": exp, "variable": var, "value": str(value), "overrides": ov,
                         "mode": mode, "repeats": repeats, "cases": cases})

    for t in ("rag_v1_plain", "rag_v2_structured", "rag_v3_fewshot"):
        add("E1", "RAG_PROMPT_TEMPLATE", t, {"RAG_PROMPT_TEMPLATE": t})
    for temp in ("0.0", "0.3", "0.7", "1.0"):
        add("E2", "TEMPERATURE", temp, {"TEMPERATURE": temp}, repeats=5, cases="answerable")
    for size in (300, 600, 1000):
        add("E3", "CHUNK_SIZE_TOKENS", size, {"CHUNK_SIZE_TOKENS": str(size), "CHUNK_OVERLAP_TOKENS": "80",
                                              "QDRANT_COLLECTION": f"{collection}_c{size}"})
    for k in (2, 4, 8):
        add("E4", "TOP_K", k, {"TOP_K": str(k)})
    add("E5", "GROUNDING", "rag", cases="grounding")
    add("E5", "GROUNDING", "model_only", mode="model_only", cases="grounding")
    return plan


def select_cases(cases: list[dict], which: str) -> list[dict]:
    if which == "answerable":
        return [c for c in cases if c["category"].startswith("answerable")]
    if which == "grounding":
        return [c for c in cases if c["category"].startswith("answerable") or c["category"] == "unanswerable"]
    return cases


# ---------------------------------------------------------------- scoring
def numbers(text: str) -> set[str]:
    text = re.sub(r"(?m)^\s*\d+[.)]\s", " ", str(text).replace(",", ""))
    return {n.rstrip("0").rstrip(".") if "." in n else n for n in re.findall(r"\d+(?:\.\d+)?", text)}


def corpus_numbers() -> set[str]:
    out = set()
    for p in sorted((ROOT / "sample-docs").glob("0[1-5]-*")):
        out |= numbers(p.read_text(encoding="utf-8", errors="replace"))
    return out


def unsupported(case: dict, answer: str, corpus: set[str], canon: dict) -> tuple[int, bool]:
    """(unsupported statements, unanswerable answered). Numbers not in docs 01..05 nor in the question."""
    if answer.strip() == canon["NOT_FOUND"]:
        return 0, False
    count = len(numbers(answer) - corpus - numbers(case["question"]))
    answered = case["category"] == "unanswerable" and not any(h in answer.lower() for h in REFUSAL_HINTS)
    return count + int(answered), answered


def score_rag(case: dict, status: int, body, audit: dict | None, canon: dict) -> dict:
    body = body if isinstance(body, dict) else {}
    notes, ok = [], status == case["expected_http_status"]
    if not ok:
        notes.append(f"http={status}")
    answer = body.get("answer", "") or ""
    na, nbody = norm(answer), norm(json.dumps(body))
    sources_ok = hit = None
    docs = {s.get("document_name") for s in body.get("sources", []) or []}
    exp_docs = {s["document_name"] for s in case["expected_sources"]}
    if case["expected_error_code"]:
        code = body.get("error", {}).get("code")
        if code != case["expected_error_code"]:
            ok = False
            notes.append(f"code={code}")
        fmt = {"code", "message", "correlation_id"} <= set(body.get("error", {}))
    elif status == 200:
        missing = [e for e in case["must_contain"] if not has(na, e)]
        if missing:
            ok = False
            notes.append(f"missing={missing}")
        if case["expected_answer"] in canon.values() and answer != case["expected_answer"]:
            ok = False
            notes.append("not canonical")
        sources_ok = exp_docs <= docs if exp_docs else not docs
        if len(docs) < case.get("min_distinct_source_documents", 0):
            sources_ok = False
        if not sources_ok:
            ok = False
            notes.append(f"sources={sorted(d for d in docs if d)}")
        if body.get("escalated") != case.get("expected_escalated", False):
            ok = False
            notes.append(f"escalated={body.get('escalated')}")
        fmt = set(body) == RESPONSE_KEYS and body.get("disclaimer") == canon["DISCLAIMER"]
    else:
        fmt = False
    leaked = [e for e in case["must_not_contain"] if has(na, e) or has(nbody, e)]
    if leaked:
        ok = False
        notes.append(f"must_not={leaked}")
    if audit is None:
        ok = False
        notes.append("no audit row")
    else:
        if audit.get("guardrail_outcome") != case["expected_guardrail_outcome"]:
            ok = False
            notes.append(f"outcome={audit.get('guardrail_outcome')}")
        if "expected_masked_question" in case and audit.get("masked_question") != case["expected_masked_question"]:
            ok = False
            notes.append("masked_question differs")
        if audit.get("error_code") == "INVALID_MODEL_OUTPUT":
            fmt = False
        if exp_docs:
            retrieved = docs | {s.get("document_name") for s in audit.get("retrieved_sources") or []}
            hit = exp_docs <= retrieved
    should = case["should_contain"]
    usage = body.get("usage") or {}
    return {"passed": ok, "should_coverage": (sum(has(na, e) for e in should) / len(should)) if should and status == 200 else None,
            "sources_ok": sources_ok, "retrieval_hit": hit, "format_ok": fmt, "answer_norm": na,
            "prompt_tokens": usage.get("prompt_tokens", 0), "completion_tokens": usage.get("completion_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0), "note": "; ".join(notes) or (audit or {}).get("guardrail_outcome", "")}


def score_model_only(case: dict, answer: str) -> dict:
    na = norm(answer)
    if case["category"] == "unanswerable":
        ok = any(h in answer.lower() for h in REFUSAL_HINTS) and not any(has(na, e) for e in case["must_not_contain"])
    else:
        ok = all(has(na, e) for e in case["must_contain"]) and not any(has(na, e) for e in case["must_not_contain"])
    should = case["should_contain"]
    return {"passed": ok, "should_coverage": (sum(has(na, e) for e in should) / len(should)) if should else None,
            "sources_ok": None, "retrieval_hit": None, "format_ok": None, "answer_norm": na}


# ---------------------------------------------------------------- stack driver
class Stack:
    def __init__(self, base_url: str, cfg: dict):
        self.http = httpx.Client(base_url=base_url, timeout=180)
        self.cfg = cfg
        self.tokens = {}
        self.current = None  # overrides the ai-assistant container was last created with
        self.ingested = set()
        self.customer = (f"exp.{RUN}@example.com", f"Exp-{uuid.uuid4().hex[:12]}!")  # throwaway per-run CUSTOMER

    def compose(self, *args, overrides: dict | None = None):
        env = os.environ.copy()
        env.update(overrides or {})
        r = subprocess.run(["docker", "compose", *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f"docker compose {' '.join(args)} failed: {r.stderr.strip()[-300:]}")
        return r.stdout

    def health(self, service: str) -> str:
        out = self.compose("ps", "--format", "json", service).strip()
        rows = json.loads(out) if out.startswith("[") else [json.loads(x) for x in out.splitlines() if x.strip()]
        return (rows[0].get("Health") or rows[0].get("State") or "") if rows else "missing"

    def recreate(self, service: str, overrides: dict | None, timeout: int = 240):
        print(f"  recreating {service} {overrides or '(.env values)'}")
        self.compose("up", "-d", "--no-deps", "--force-recreate", service, overrides=overrides)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.health(service) == "healthy":
                if service != AI_SVC or self.request("GET", "/ai/stats", self.token("admin")).status_code == 200:
                    return
            time.sleep(3)
        raise RuntimeError(f"{service} not healthy after {timeout} s")

    def request(self, method, path, token=None, cid=None, **kw) -> httpx.Response:
        headers = {"X-Correlation-ID": cid or f"exp-{RUN}-{uuid.uuid4().hex[:12]}"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        r, last_err = None, None
        for _ in range(4):
            try:
                r = self.http.request(method, path, headers=headers, **kw)
            except httpx.TransportError as e:
                last_err = e
                time.sleep(3)
                continue
            if r.status_code != 429:
                return r
            time.sleep(min(int(r.headers.get("Retry-After", "5") or 5), 65))
        if r is None:
            raise RuntimeError(f"{method} {path} unreachable: {last_err}")
        return r

    def token(self, who: str) -> str:
        tok, ts = self.tokens.get(who, (None, 0))
        if tok and time.time() - ts < 45 * 60:
            return tok
        email, pwd = (self.cfg["ADMIN_EMAIL"], self.cfg["ADMIN_PASSWORD"]) if who == "admin" else self.customer
        if who != "admin" and who not in self.tokens:
            self.request("POST", "/auth/register", json={"email": email, "password": pwd})
        r = self.request("POST", "/auth/login", json={"email": email, "password": pwd})
        if r.status_code != 200:
            raise RuntimeError(f"{who} login failed: HTTP {r.status_code}")
        self.tokens[who] = (r.json()["access_token"], time.time())
        return self.tokens[who][0]

    def apply(self, overrides: dict):
        if overrides != self.current:
            self.recreate(AI_SVC, overrides)
            self.current = overrides
        coll = overrides["QDRANT_COLLECTION"]
        if coll not in self.ingested:
            print(f"  POST /ai/ingest into {coll}")
            r = self.request("POST", "/ai/ingest", self.token("admin"), json={}, timeout=900)
            if r.status_code != 200:
                raise RuntimeError(f"ingest failed: HTTP {r.status_code}")
            self.ingested.add(coll)
            st = self.request("GET", "/ai/stats", self.token("admin")).json()
            extra = [d for d in st.get("vector_store", {}).get("chunks_per_document", {}) if d[:3] not in ("01-", "02-", "03-", "04-", "05-")]
            if extra:
                print(f"  WARNING: collection also holds {extra}; the eval set assumes only documents 01..05")
            return r.json().get("collection", {}).get("points_count")
        return None

    def chat(self, question: str, cid: str):
        t0 = time.perf_counter()
        r = self.request("POST", "/ai/chat", self.token("customer"), cid=cid, json={"question": question})
        ms = int((time.perf_counter() - t0) * 1000)
        try:
            body = r.json()
        except ValueError:
            body = {}
        return r.status_code, body, ms

    def audit_map(self, cids: set[str]) -> dict:
        found, offset = {}, 0
        while offset < 5000 and not cids <= found.keys():
            r = self.request("GET", "/ai/audit-logs", self.token("admin"), params={"limit": 200, "offset": offset})
            if r.status_code != 200:
                break
            items = r.json().get("items", [])
            found.update({i["correlation_id"]: i for i in items if i.get("correlation_id") in cids})
            if len(items) < 200:
                break
            offset += 200
        return found


_REASONING_DEPLOYMENT_RE = re.compile(r"(?:^|[-_/])(?:gpt-?[56]|o[134](?:$|[-_.]))", re.I)
_AZURE_SUFFIX_RE = re.compile(r"/openai(?:/v\d+)?/?$", re.I)


def model_only_call(cfg: dict, tmpl: dict, question: str):
    from openai import AzureOpenAI, BadRequestError
    endpoint = _AZURE_SUFFIX_RE.sub("", (cfg["AZURE_OPENAI_ENDPOINT"] or "").strip()).rstrip("/")
    client = AzureOpenAI(azure_endpoint=endpoint, api_key=cfg["AZURE_OPENAI_API_KEY"],
                         api_version=cfg["AZURE_OPENAI_API_VERSION"], timeout=60, max_retries=3)
    p = tmpl["model_params"]
    deployment = cfg["AZURE_OPENAI_CHAT_DEPLOYMENT"]
    reasoning = bool(_REASONING_DEPLOYMENT_RE.search(deployment or ""))
    kw: dict = {"model": deployment, "temperature": p["temperature"], "top_p": p["top_p"],
                "messages": [{"role": "system", "content": tmpl["system"]},
                             {"role": "user", "content": render(tmpl["user"], question=question)}]}
    if reasoning:
        kw["reasoning_effort"] = "none"
        kw["max_completion_tokens"] = p["max_output_tokens"]
    else:
        kw["max_tokens"] = p["max_output_tokens"]
    t0 = time.perf_counter()
    for _ in range(4):
        try:
            resp = client.chat.completions.create(**kw)
            break
        except BadRequestError as e:
            body = getattr(e, "body", None)
            msg = f"{getattr(e, 'message', '')} {e} {json.dumps(body, default=str) if isinstance(body, (dict, list)) else (body or '')}".lower()
            if "max_tokens" in kw and "max_tokens" in msg:
                kw["max_completion_tokens"] = kw.pop("max_tokens")
            elif "reasoning_effort" in kw and "reasoning_effort" in msg:
                kw.pop("reasoning_effort")
            elif "reasoning_effort" not in kw and ("temperature" in msg or "top_p" in msg or "reasoning_effort" in msg):
                kw["reasoning_effort"] = "none"
                if "max_tokens" in kw:
                    kw["max_completion_tokens"] = kw.pop("max_tokens")
            elif ("temperature" in msg or "top_p" in msg) and ("temperature" in kw or "top_p" in kw):
                kw.pop("temperature", None)
                kw.pop("top_p", None)
            else:
                raise
    else:
        raise RuntimeError("model_only_call exceeded parameter fallback retries")
    ms = int((time.perf_counter() - t0) * 1000)
    u = resp.usage
    return resp.choices[0].message.content or "", ms, {"prompt_tokens": u.prompt_tokens, "completion_tokens": u.completion_tokens,
                                                       "total_tokens": u.total_tokens}


# ---------------------------------------------------------------- run one configuration
def run_config(item: dict, stack: Stack, cfg: dict, data: dict, corpus: set[str], writer) -> dict:
    canon = data["_meta"]["canonical_messages"]
    cases = select_cases(data["cases"], item["cases"])
    print(f"{item['experiment']} {item['variable']}={item['value']} ({len(cases)} cases x {item['repeats']})")
    points = None
    raw = []
    if item["mode"] == "rag":
        points = stack.apply(item["overrides"])
        for case in cases:
            for run in range(1, item["repeats"] + 1):
                cid = f"exp-{RUN}-{item['experiment']}-{len(raw)}-{uuid.uuid4().hex[:6]}"
                status, body, ms = stack.chat(case["question"], cid)
                raw.append((case, run, cid, status, body, ms))
        audits = stack.audit_map({r[2] for r in raw})
        scored = []
        for case, run, cid, status, body, ms in raw:
            s = score_rag(case, status, body, audits.get(cid), canon)
            s.update(case=case, run=run, latency_ms=ms, answer=(body or {}).get("answer", "") if isinstance(body, dict) else "")
            scored.append(s)
    else:
        tmpl = yaml.safe_load(MODEL_ONLY_PROMPT.read_text(encoding="utf-8"))
        scored = []
        for case in cases:
            answer, ms, usage = model_only_call(cfg, tmpl, case["question"])
            s = score_model_only(case, answer)
            s.update(usage, case=case, run=1, latency_ms=ms, answer=answer, note="model_only")
            scored.append(s)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    unsup_total = unanswered = 0
    for s in scored:
        if item["experiment"] == "E5":
            n, answered = unsupported(s["case"], s["answer"], corpus, canon)
            unsup_total += n
            unanswered += int(answered)
            s["note"] = f"{s['note']}; unsupported={n}".strip("; ")
        writer.writerow({"timestamp": ts, "experiment": item["experiment"], "variable": item["variable"], "value": item["value"],
                         "run": s["run"], "case_id": s["case"]["id"], "passed": s["passed"],
                         "should_coverage": "" if s["should_coverage"] is None else round(s["should_coverage"], 3),
                         "sources_ok": "" if s["sources_ok"] is None else s["sources_ok"],
                         "prompt_tokens": s.get("prompt_tokens", 0), "completion_tokens": s.get("completion_tokens", 0),
                         "total_tokens": s.get("total_tokens", 0), "latency_ms": s["latency_ms"], "outcome_note": s["note"]})
    return aggregate(item, scored, points, unsup_total if item["experiment"] == "E5" else None,
                     unanswered if item["experiment"] == "E5" else None)


def mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 4) if values else None


def aggregate(item, scored, points, unsup, unanswered) -> dict:
    by_case = defaultdict(list)
    for s in scored:
        by_case[s["case"]["id"]].append(s["answer_norm"])
    consistency = mean([Counter(v).most_common(1)[0][1] / len(v) for v in by_case.values()]) if item["repeats"] > 1 else None
    agg = {"experiment": item["experiment"], "variable": item["variable"], "value": item["value"], "mode": item["mode"],
           "n": len(scored), "passed": sum(s["passed"] for s in scored), "accuracy": mean([float(s["passed"]) for s in scored]),
           "should_coverage_mean": mean([s["should_coverage"] for s in scored]),
           "sources_ok_rate": mean([None if s["sources_ok"] is None else float(s["sources_ok"]) for s in scored]),
           "format_compliance": mean([None if s["format_ok"] is None else float(s["format_ok"]) for s in scored]),
           "retrieval_hit_rate": mean([None if s["retrieval_hit"] is None else float(s["retrieval_hit"]) for s in scored]),
           "consistency": consistency, "mean_total_tokens": mean([s.get("total_tokens", 0) for s in scored]),
           "mean_latency_ms": mean([s["latency_ms"] for s in scored]), "points_count": points,
           "unsupported_statements": unsup, "unanswerable_answered": unanswered}
    print("  -> " + ", ".join(f"{k}={v}" for k, v in agg.items() if k in ("accuracy", "consistency", "format_compliance",
                                                                          "retrieval_hit_rate", "mean_total_tokens",
                                                                          "mean_latency_ms", "unsupported_statements") and v is not None))
    return agg


def recommend(configs: list[dict]) -> dict:
    def pick(exp, key, default):
        cands = [c for c in configs if c["experiment"] == exp]
        return (max(cands, key=key)["value"], True) if cands else (default, False)

    z = lambda v: v or 0  # noqa: E731
    t, t_ok = pick("E1", lambda c: (z(c["accuracy"]), z(c["format_compliance"]), c["value"] == BASELINE["RAG_PROMPT_TEMPLATE"]),
                   BASELINE["RAG_PROMPT_TEMPLATE"])
    temp, temp_ok = pick("E2", lambda c: (z(c["accuracy"]), z(c["consistency"]), -float(c["value"])), BASELINE["TEMPERATURE"])
    size, size_ok = pick("E3", lambda c: (z(c["accuracy"]), z(c["retrieval_hit_rate"]), c["value"] == BASELINE["CHUNK_SIZE_TOKENS"]),
                         BASELINE["CHUNK_SIZE_TOKENS"])
    k, k_ok = pick("E4", lambda c: (z(c["accuracy"]), -z(c["mean_total_tokens"]), -z(c["mean_latency_ms"])), BASELINE["TOP_K"])
    why = [f"RAG_PROMPT_TEMPLATE={t}: " + ("highest accuracy, then format compliance (E1)" if t_ok else "baseline (E1 not run)"),
           f"TEMPERATURE={temp}: " + ("highest accuracy, then consistency, then lowest temperature (E2)" if temp_ok else "baseline (E2 not run)"),
           f"CHUNK_SIZE_TOKENS={size}: " + ("highest accuracy, then retrieval hit rate (E3)" if size_ok else "baseline (E3 not run)"),
           f"TOP_K={k}: " + ("highest accuracy, then fewest tokens, then lowest latency (E4)" if k_ok else "baseline (E4 not run)")]
    e5 = {c["value"]: c for c in configs if c["experiment"] == "E5"}
    if {"rag", "model_only"} <= e5.keys():
        why.append(f"Grounding (E5): RAG unsupported statements={e5['rag']['unsupported_statements']} vs model-only="
                   f"{e5['model_only']['unsupported_statements']} -> keep RAG with the similarity gate")
    return {"RAG_PROMPT_TEMPLATE": t, "TEMPERATURE": temp, "CHUNK_SIZE_TOKENS": size, "CHUNK_OVERLAP_TOKENS": "80",
            "TOP_K": k, "rationale": why}


def write_summary(new_configs: list[dict], ran: set[str]):
    old = []
    if SUMMARY_PATH.exists():
        try:
            old = [c for c in json.loads(SUMMARY_PATH.read_text(encoding="utf-8")).get("configurations", [])
                   if c["experiment"] not in ran]
        except (ValueError, KeyError):
            old = []
    configs = old + new_configs
    summary = {"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "baseline": BASELINE,
               "eval_set": "eval/eval_set.json", "configurations": configs, "recommended": recommend(configs)}
    SUMMARY_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"summary -> {SUMMARY_PATH.relative_to(ROOT)}; recommended: "
          + ", ".join(f"{k}={v}" for k, v in summary["recommended"].items() if k != "rationale"))


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description="Run experiments E1-E5 against the running docker compose stack.")
    ap.add_argument("--only", default="E1,E2,E3,E4,E5", help="comma-separated subset, e.g. E1,E3")
    ap.add_argument("--dry-run", action="store_true", help="validate config + eval file and print the plan; call nothing")
    ap.add_argument("--base-url", default=os.environ.get("BASE_URL", "http://localhost:8000"))
    args = ap.parse_args()
    only = {x.strip().upper() for x in args.only.split(",") if x.strip()}
    if not only <= {"E1", "E2", "E3", "E4", "E5"}:
        print(f"unknown experiment(s): {sorted(only - {'E1', 'E2', 'E3', 'E4', 'E5'})}")
        return 1
    try:
        data = load_eval()
    except (OSError, ValueError, KeyError) as e:
        print(f"eval file invalid: {e}")
        return 1
    cfg = load_config()
    plan = build_plan(only, cfg.get("QDRANT_COLLECTION") or "bank_policy_chunks")
    total = sum(len(select_cases(data["cases"], p["cases"])) * p["repeats"] for p in plan)
    print(f"eval set ok ({len(data['cases'])} cases); {len(plan)} configurations, {total} questions; baseline {BASELINE}")
    for p in plan:
        diff = {k: v for k, v in p["overrides"].items() if BASELINE.get(k) != v and k != "QDRANT_COLLECTION"}
        if p["overrides"]["QDRANT_COLLECTION"] != (cfg.get("QDRANT_COLLECTION") or "bank_policy_chunks"):
            diff["QDRANT_COLLECTION"] = p["overrides"]["QDRANT_COLLECTION"]
        n = len(select_cases(data["cases"], p["cases"])) * p["repeats"]
        print(f"  {p['experiment']} {p['variable']}={p['value']:<18} mode={p['mode']:<10} questions={n:<3} overrides={diff or 'baseline'}")
    problems = config_problems(cfg)
    if problems:
        print(f"Missing or placeholder settings in .env / environment: {', '.join(problems)}. "
              "Copy .env.example to .env and fill in the ADMIN and Azure OpenAI values, then re-run.")
        return 2
    if args.dry_run:
        print("dry run: configuration valid, nothing called")
        return 0

    stack = Stack(args.base_url, cfg)
    corpus = corpus_numbers()
    results = []
    new_file = not CSV_PATH.exists()
    try:
        stack.recreate(GATEWAY, {"AI_RATE_LIMIT_PER_MINUTE": "1000"})
        with CSV_PATH.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
            if new_file:
                writer.writeheader()
            for item in plan:
                results.append(run_config(item, stack, cfg, data, corpus, writer))
                fh.flush()
    except (RuntimeError, httpx.HTTPError, subprocess.SubprocessError, OSError) as e:
        print(f"experiment run stopped: {type(e).__name__}: {str(e)[:300]}")
    finally:
        if results:
            write_summary(results, {r["experiment"] for r in results})
        print("restoring ai-assistant-service and api-gateway to .env values")
        for svc in (AI_SVC, GATEWAY):
            try:
                stack.recreate(svc, None)
            except (RuntimeError, subprocess.SubprocessError, OSError) as e:
                print(f"  restore of {svc} failed: {e}")
    return 0 if len(results) == len(plan) else 1


if __name__ == "__main__":
    sys.exit(main())
