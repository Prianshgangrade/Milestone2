"""Settings from environment variables (names exactly as in .env.example) + startup sanity checks."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

_PARENTS = Path(__file__).resolve().parents
# Local default: <repo>/prompts (services/ai-assistant-service/app/config.py). In Docker PROMPTS_DIR is set.
_REPO_PROMPTS = _PARENTS[3] / "prompts" if len(_PARENTS) > 3 else Path("/app/prompts")


def _f(name: str, default: str) -> float:
    return float(os.getenv(name) or default)


def _i(name: str, default: str) -> int:
    return int(os.getenv(name) or default)


def _opt_f(name: str) -> float | None:
    v = os.getenv(name)
    return float(v) if v not in (None, "") else None


@dataclass
class Settings:
    azure_endpoint: str
    azure_api_key: str
    azure_api_version: str
    chat_deployment: str
    embedding_deployment: str
    embedding_dimensions: int
    azure_timeout: float
    azure_max_retries: int
    azure_retry_base: float
    cost_prompt: float
    cost_completion: float
    cost_embedding: float
    chunk_size: int
    chunk_overlap: int
    top_k: int
    similarity_threshold: float
    tokenizer_encoding: str
    rag_template: str
    tx_template: str
    prompts_dir: str
    temperature: float | None          # None -> template default (env wins when set)
    top_p: float | None
    max_output_tokens: int | None
    max_input_chars: int
    tx_temperature: float | None
    tx_max_output_tokens: int | None
    escalation_threshold: float
    qdrant_url: str
    qdrant_api_key: str | None
    qdrant_collection: str


def load_settings() -> Settings:
    mot = os.getenv("MAX_OUTPUT_TOKENS")
    txm = os.getenv("TX_EXPLAIN_MAX_OUTPUT_TOKENS")
    return Settings(
        azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT", ""),
        azure_api_key=os.getenv("AZURE_OPENAI_API_KEY", ""),
        azure_api_version=os.getenv("AZURE_OPENAI_API_VERSION", ""),
        chat_deployment=os.getenv("AZURE_OPENAI_CHAT_DEPLOYMENT", ""),
        embedding_deployment=os.getenv("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", ""),
        embedding_dimensions=_i("AZURE_OPENAI_EMBEDDING_DIMENSIONS", "1536"),
        azure_timeout=_f("AZURE_OPENAI_TIMEOUT_SECONDS", "30"),
        azure_max_retries=_i("AZURE_OPENAI_MAX_RETRIES", "3"),
        azure_retry_base=_f("AZURE_OPENAI_RETRY_BASE_SECONDS", "1.0"),
        cost_prompt=_f("COST_PER_1K_PROMPT_TOKENS_USD", "0"),
        cost_completion=_f("COST_PER_1K_COMPLETION_TOKENS_USD", "0"),
        cost_embedding=_f("COST_PER_1K_EMBEDDING_TOKENS_USD", "0"),
        chunk_size=_i("CHUNK_SIZE_TOKENS", "600"),
        chunk_overlap=_i("CHUNK_OVERLAP_TOKENS", "80"),
        top_k=_i("TOP_K", "4"),
        similarity_threshold=_f("SIMILARITY_THRESHOLD", "0.75"),
        tokenizer_encoding=os.getenv("TOKENIZER_ENCODING") or "cl100k_base",
        rag_template=os.getenv("RAG_PROMPT_TEMPLATE") or "rag_v2_structured",
        tx_template=os.getenv("TX_EXPLAIN_PROMPT_TEMPLATE") or "tx_explain_v1",
        prompts_dir=os.getenv("PROMPTS_DIR") or str(_REPO_PROMPTS),
        temperature=_opt_f("TEMPERATURE"),
        top_p=_opt_f("TOP_P"),
        max_output_tokens=int(mot) if mot else None,
        max_input_chars=_i("MAX_INPUT_CHARS", "2000"),
        tx_temperature=_opt_f("TX_EXPLAIN_TEMPERATURE"),
        tx_max_output_tokens=int(txm) if txm else None,
        escalation_threshold=_f("ESCALATION_CONFIDENCE_THRESHOLD", "0.5"),
        qdrant_url=os.getenv("QDRANT_URL") or "http://localhost:6333",
        qdrant_api_key=os.getenv("QDRANT_API_KEY") or None,
        qdrant_collection=os.getenv("QDRANT_COLLECTION") or "bank_policy_chunks",
    )


settings = load_settings()


def check(s: Settings) -> None:
    """Startup sanity checks (04 section 2.1 / 2.2). Raises RuntimeError -> startup fails."""
    if not 0 <= s.chunk_overlap < s.chunk_size:
        raise RuntimeError("CHUNK_OVERLAP_TOKENS must satisfy 0 <= overlap < CHUNK_SIZE_TOKENS")
    if s.top_k * s.chunk_size > 12000:
        raise RuntimeError("TOP_K * CHUNK_SIZE_TOKENS must be <= 12000")
    if not 0 < s.similarity_threshold <= 1:
        raise RuntimeError("SIMILARITY_THRESHOLD must be in (0, 1]")
    for tid in (s.rag_template, s.tx_template):
        if not (Path(s.prompts_dir) / f"{tid}.yaml").is_file():
            raise RuntimeError(f"prompt template file missing: {tid}.yaml")
