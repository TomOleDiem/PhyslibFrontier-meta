"""The openai backend: the writing agent run by any model behind an OpenAI-style chat API.

For example OpenAI itself, OpenRouter (many providers' models), vLLM or LM Studio. For Ollama,
use the ollama backend, which can set the context length. Settings: [agents.openai] in
writer.toml (the address, the model, and the environment variable holding the API key).
"""

from __future__ import annotations

import os
import urllib.error

from agents import chat

NAME = "openai"
READS_PDF = False
DEFAULTS = {"base_url": "https://api.openai.com/v1", "model": "", "api_key_env": "OPENAI_API_KEY",
            "context_characters": 400_000, "max_turns": 150, "max_tool_calls": 300, "timeout_minutes": 240,
            "request_timeout_minutes": 30}


def settings(cfg: dict) -> dict:
    return {**DEFAULTS, **cfg.get("agents", {}).get("openai", {})}


def label(cfg: dict) -> str:
    s = settings(cfg)
    return f"{s['model'] or '(no model set)'} through an OpenAI-style API at {s['base_url']}"


def problem(cfg: dict) -> str | None:
    s = settings(cfg)
    if not s["model"]:
        return "Choose the model with --model, and the API with [agents.openai] base_url in writer.toml."
    key = os.environ.get(s["api_key_env"] or "", "")
    if s["api_key_env"] and not key:
        return f"Put the API key in the environment variable {s['api_key_env']} ([agents.openai] api_key_env)."
    try:
        chat._get(s["base_url"].rstrip("/") + "/models", {"Authorization": f"Bearer {key}"} if key else {})
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            return f"{s['base_url']} refused the API key in {s['api_key_env']} (HTTP {error.code})."
    except (urllib.error.URLError, OSError, ValueError):
        return f"Can't reach {s['base_url']}."
    return None


def run(cfg: dict, system: str, note: str, ctx, tools: list, document=None) -> dict | None:
    s = settings(cfg)
    return chat.run_loop(chat.OpenAIStyle(s), s, system, note, ctx, tools, document)


def ask_json(cfg: dict, reviewer_cfg: dict, system: str, text: str, schema: dict, effort: str) -> dict:
    return chat.ask_json(chat.OpenAIStyle(settings(cfg)), system, text, schema)
