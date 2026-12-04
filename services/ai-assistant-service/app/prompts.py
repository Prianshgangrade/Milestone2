"""Versioned YAML prompt templates (04 section 4). No prompt text lives in Python code."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from app.config import settings

_PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")
_cache: dict[str, "Template"] = {}


@dataclass
class Template:
    id: str
    version: int
    task: str
    response_format: str
    model_params: dict[str, Any]
    system: str
    user: str
    few_shot: list[dict[str, str]] = field(default_factory=list)
    tools: list[dict[str, Any]] | None = None


def load(template_id: str) -> Template:
    """Load `<PROMPTS_DIR>/<id>.yaml` once (cached)."""
    if template_id not in _cache:
        data = yaml.safe_load((Path(settings.prompts_dir) / f"{template_id}.yaml").read_text(encoding="utf-8"))
        _cache[template_id] = Template(
            id=data["id"], version=int(data["version"]), task=data["task"],
            response_format=data.get("response_format", "text"), model_params=data.get("model_params") or {},
            system=data["system"], user=data["user"], few_shot=data.get("few_shot") or [], tools=data.get("tools"),
        )
    return _cache[template_id]


def render(text: str, values: dict[str, Any]) -> str:
    """Single regex pass: inserted text is never re-expanded."""
    return _PLACEHOLDER.sub(lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), text)


def build_messages(t: Template, values: dict[str, Any]) -> list[dict[str, Any]]:
    """system, then few_shot pairs, then user."""
    msgs = [{"role": "system", "content": render(t.system, values)}]
    msgs += [{"role": m["role"], "content": m["content"]} for m in t.few_shot]
    msgs.append({"role": "user", "content": render(t.user, values)})
    return msgs
