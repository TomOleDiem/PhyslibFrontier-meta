"""The ollama backend: the writing agent run by a model in Ollama, on your own computer.

Free to run, and nothing leaves your computer except what the agent reads on the web, but local
models are much weaker than Claude at long, exact work like this, so expect far fewer changes to
pass. Settings: [agents.ollama] in writer.toml (the model, the context length). Uses Ollama's own
API, which sets the context on every request (see chat.py).
"""

from __future__ import annotations

import urllib.error

from agents import chat

NAME = "ollama"
READS_PDF = False
DEFAULTS = {"host": "http://localhost:11434", "model": "", "context_tokens": 65536,
            "max_turns": 150, "max_tool_calls": 300, "timeout_minutes": 480, "request_timeout_minutes": 30}


def settings(cfg: dict) -> dict:
    s = {**DEFAULTS, **cfg.get("agents", {}).get("ollama", {})}
    # Characters of conversation to keep: about 3 per token, with room for the answer.
    s.setdefault("context_characters", int(s["context_tokens"] * 3 * 0.85))
    return s


def label(cfg: dict) -> str:
    s = settings(cfg)
    return f"{s['model'] or '(no model chosen)'} in Ollama ({s['host']}, a {s['context_tokens']:,}-token context)"


def problem(cfg: dict) -> str | None:
    s = settings(cfg)
    if not s["model"]:
        return ("Choose the Ollama model to run, with --model (for example --model qwen3.5:9b), after "
                "`ollama pull` of it. Pick one that can call tools.")
    try:
        tags = chat._get(s["host"].rstrip("/") + "/api/tags")
    except (urllib.error.URLError, OSError, ValueError):
        return f"Ollama isn't running at {s['host']}: start it (the Ollama app, or `ollama serve`)."
    names = {m.get("name") for m in tags.get("models", [])}
    if s["model"] not in names and f"{s['model']}:latest" not in names:
        return f"Ollama doesn't have {s['model']}: run `ollama pull {s['model']}`, or choose another with --model."
    return None


def run(cfg: dict, system: str, note: str, ctx, tools: list, document=None) -> dict | None:
    s = settings(cfg)
    return chat.run_loop(chat.OllamaNative(s), s, system, note, ctx, tools, document)


def ask_json(cfg: dict, reviewer_cfg: dict, system: str, text: str, schema: dict, effort: str) -> dict:
    return chat.ask_json(chat.OllamaNative(settings(cfg)), system, text, schema)
