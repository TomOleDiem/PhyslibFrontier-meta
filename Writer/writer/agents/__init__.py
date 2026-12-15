"""The backends that can run the writing agent. Choose one with --agent, or [agent] backend in
writer.toml; base.py says what each provides.

    claude     Claude Code, on your Claude subscription (the default)
    api        your Anthropic API key
    ollama     a model in Ollama, on your own computer ([agents.ollama])
    openai     any OpenAI-style chat API: OpenAI, OpenRouter, vLLM, LM Studio ([agents.openai])
    opencode   opencode, with the model it is set up for, Ollama's included ([agents.opencode])

Every backend gets the same tools, sandbox, checks and self-review; only the model differs.
"""

from __future__ import annotations

import importlib

MODULES = {"claude": "agents.claude_code", "api": "agents.anthropic_api", "ollama": "agents.ollama",
           "openai": "agents.openai_compatible", "opencode": "agents.opencode"}
NAMES = tuple(MODULES)


def backend(name: str):
    """The backend module for a name in NAMES."""
    return importlib.import_module(MODULES[name])
