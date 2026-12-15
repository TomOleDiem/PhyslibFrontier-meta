"""The api backend: the writing agent run with your Anthropic API key, by the SDK's tool runner.

The work is billed to the key (Writer/setup --api stores it). Long runs are summarised as they
grow, a refused turn is retried on a fallback model, and the model reads web pages with the API's
own web fetch tool. The self-review uses the reviewers' own client (Reviewer/app/ai.py).
"""

from __future__ import annotations

import base64
from pathlib import Path

import anthropic

from agents.base import AgentError

NAME = "api"
LABEL = "your Anthropic API key"


def label(cfg: dict) -> str:
    return LABEL
READS_PDF = True

SECRETS = Path(__file__).resolve().parent.parent.parent / "secrets"    # Writer/secrets
# Web pages the agent may read in one run (Claude Code has its own limits).
MAX_WEB_FETCHES = 30


def api_key_from(cfg: dict) -> str:
    path = SECRETS / "anthropic-api-key"
    if not path.is_file():
        raise AgentError("No Anthropic API key is stored. Run ./Writer/setup --api.")
    return path.read_text().strip()


def problem(cfg: dict) -> str | None:
    return None if (SECRETS / "anthropic-api-key").is_file() else \
        "No Anthropic API key is stored: run ./Writer/setup --api."


def run(cfg: dict, system: str, note: str, ctx, tools: list,
        document: tuple[str, bytes] | None = None) -> dict | None:
    """Run the agent until it submits. `document` is a PDF to read, as (title, bytes)."""
    agent = cfg["agent"]
    api_key = api_key_from(cfg)
    client = anthropic.Anthropic(api_key=api_key, max_retries=4, timeout=1800)
    kickoff: str | list = "Start on the task." + (f"\n\nA note from the person running you:\n{note}" if note else "")
    if document:
        title, data = document
        kickoff = [{"type": "document", "title": title,
                    "source": {"type": "base64", "media_type": "application/pdf",
                               "data": base64.standard_b64encode(data).decode()}},
                   {"type": "text", "text": kickoff}]
    runner = client.beta.messages.tool_runner(
        model=agent["model"],
        max_tokens=agent["max_tokens"],
        max_iterations=agent["max_turns"],
        tools=[*tools, {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": MAX_WEB_FETCHES}],
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": kickoff}],
        cache_control={"type": "ephemeral"},
        output_config={"effort": agent["effort"]},
        # Long runs are summarised as they grow; refusals retry on a fallback model.
        betas=["compact-2026-01-12", "server-side-fallback-2026-07-01"],
        context_management={"edits": [{"type": "compact_20260112",
                                       "trigger": {"type": "input_tokens", "value": agent["compact_after_tokens"]}}]},
        fallbacks="default",
    )
    last = None
    for message in runner:
        last = message
        for block in message.content:
            if block.type == "text" and block.text.strip():
                ctx.log(block.text.strip())
            elif block.type == "tool_use" and block.name not in ("run", "check", "update_dependencies"):
                detail = block.input.get("path") or block.input.get("folder") or block.input.get("pattern") or ""
                ctx.log(f"  {block.name} {detail}".rstrip())
    if last is not None and last.stop_reason == "refusal":
        ctx.log("The model declined to continue with this task.")
    return ctx.submission
