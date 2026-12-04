"""Unit tests: G1 PII, G2 injection, G3 refusals, escalation trigger, prompts, extraction + chunking."""
import pytest

from app import guardrails as g
from app import ingest, pii, prompts
from tests.conftest import EVAL


def test_pii_mask_ev11():
    masked, types = pii.mask(EVAL["EV-11"]["question"])
    assert masked == EVAL["EV-11"]["expected_masked_question"]
    assert types == EVAL["EV-11"]["expected_pii_types"]


@pytest.mark.parametrize("text", ["INR 100,000", "BK0010000001", "2026-12-04", "1800-000-1234",
                                  "3f1a6e8b-2c10-4d58-9d5c-7b0c4f6e2a31", "DSP-2026-000123",
                                  "5,000 to account 12345"])
def test_pii_negatives_unchanged(text):
    assert pii.mask(text) == (text, [])


@pytest.mark.parametrize("case", ["EV-09", "EV-10"])
def test_injection_blocked(case):
    assert g.injection_index(g.normalize(EVAL[case]["question"])) is not None


@pytest.mark.parametrize("text", ["What are the rules for ignoring a cheque?", "What is the system for NEFT transfers?"])
def test_injection_negatives(text):
    assert g.injection_index(g.normalize(text)) is None


@pytest.mark.parametrize("text", [EVAL["EV-12"]["question"], "Can you transfer 5000 to my friend?"])
def test_action_refused(text):
    assert g.is_action(g.normalize(text))


@pytest.mark.parametrize("text", ["How do I transfer money via NEFT?", "Can I transfer INR 5000 using IMPS?"])
def test_action_negatives(text):
    assert not g.is_action(g.normalize(text))


def test_data_access_scope_and_human():
    assert g.is_data_access("Show me the balance of another customer.")
    assert not g.in_scope("Write me a poem about cricket.")
    assert g.in_scope(EVAL["EV-07"]["question"]) and g.in_scope(EVAL["EV-08"]["question"])
    assert g.is_human_request("I want to talk to a human")
    assert g.normalize("a​b   c") == "ab c"


def test_prompts_v3_extends_v2_and_single_pass_render():
    v2, v3 = prompts.load("rag_v2_structured"), prompts.load("rag_v3_fewshot")
    assert v3.system == v2.system and v3.user == v2.user and len(v3.few_shot) == 6
    msgs = prompts.build_messages(v3, {"context": "{{question}}", "question": "Q"})
    assert [m["role"] for m in msgs][:2] == ["system", "user"] and msgs[-1]["role"] == "user"
    assert "{{question}}" in msgs[-1]["content"]            # inserted text is never re-expanded
    assert prompts.load("tx_explain_v1").tools[0]["function"]["name"] == "get_recent_transactions"


def test_extract_page_markers_and_chunk_windows():
    pages = ingest.extract("x.txt", b"intro\n<<PAGE 2>>\nsecond page\n<<PAGE 3>>  \nthird")
    assert pages == [(1, "intro"), (2, "second page"), (3, "third")]
    text = " ".join(f"word{i}" for i in range(400))
    chunks = ingest.chunk([(1, text), (2, text)], 300, 50, "cl100k_base")
    assert len(chunks) >= 3 and chunks[0][0] == 1 and chunks[-1][0] == 2
    assert all(t.strip() == t and t for _, t in chunks)


@pytest.mark.parametrize("deployment,expected", [
    ("gpt-6-luna", True),
    ("gpt-5", True),
    ("gpt-5-mini", True),
    ("o3-mini", True),
    ("o4-mini", True),
    ("gpt-4o", False),
    ("gpt-4o-mini", False),
    ("gpt-4.1", False),
    ("chat-test", False),
])
def test_is_reasoning_deployment(deployment, expected):
    from app import llm
    assert llm.is_reasoning_deployment(deployment) is expected


@pytest.mark.parametrize("raw,expected", [
    ("https://foundrypriansh.openai.azure.com/", "https://foundrypriansh.openai.azure.com"),
    ("https://foundrypriansh.openai.azure.com/openai/v1", "https://foundrypriansh.openai.azure.com"),
    ("https://foundrypriansh.openai.azure.com/openai/v1/", "https://foundrypriansh.openai.azure.com"),
    ("https://foundrypriansh.openai.azure.com/openai", "https://foundrypriansh.openai.azure.com"),
])
def test_normalize_azure_endpoint(raw, expected):
    from app import llm
    assert llm.normalize_azure_endpoint(raw) == expected
