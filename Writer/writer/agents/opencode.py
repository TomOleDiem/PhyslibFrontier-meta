"""The opencode backend: the writing agent run by opencode (https://opencode.ai), with any model.

opencode runs the agent's loop, as Claude Code does for the claude backend: it gets the writer's
tools over MCP (agents/mcp_server.py) and none of its own. Its built-in tools (shell, read, edit,
search, web) are switched off and denied, it runs in an empty folder of its own with --pure (no
plugins) and its own config folder (none of your opencode settings), and web pages are read with
the writer's fetch_url, which refuses local and private addresses. So commands still run in the
sandbox, and edits are still limited to what the task allows.

The model is opencode's provider/model, from [agents.opencode]. For an Ollama model, the writer
makes an alias of it with a long enough context (Ollama's default would cut the instructions, and
opencode reaches Ollama through its OpenAI-style API, which can't set the context). Other
providers use your own opencode sign-in (`opencode auth login`).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
from pathlib import Path

from agents import chat
from agents.base import AgentError, UsageLimit, fetch_tool
from agents.mcp_server import SERVER_NAME, ToolServer

NAME = "opencode"
READS_PDF = False
DEFAULTS = {"model": "", "ollama_host": "http://localhost:11434", "context_tokens": 65536,
            "max_turns": 150, "max_tool_calls": 300, "timeout_minutes": 480}

# opencode's own tools, all switched off: the agent gets only the writer's, over MCP.
BUILTIN_TOOLS = ("read", "edit", "write", "patch", "multiedit", "glob", "grep", "list", "bash", "task",
                 "todowrite", "todoread", "webfetch", "websearch", "codesearch", "lsp", "skill", "question")
DENIED = ("read", "edit", "glob", "grep", "list", "bash", "task", "webfetch", "websearch", "lsp", "skill",
          "question", "todowrite", "external_directory", "doom_loop")


def settings(cfg: dict) -> dict:
    return {**DEFAULTS, **cfg.get("agents", {}).get("opencode", {})}


def label(cfg: dict) -> str:
    return f"opencode with {settings(cfg)['model'] or '(no model chosen)'}"


def _ollama_model(s: dict) -> str | None:
    provider, _, model = s["model"].partition("/")
    return model if provider == "ollama" else None


def _alias(model: str, context: int) -> str:
    """The Ollama alias with the writer's context: qwen3.5:9b -> qwen3.5-physlib-writer-65536:9b."""
    name, _, tag = model.partition(":")
    return f"{name}-physlib-writer-{context}:{tag or 'latest'}"


def problem(cfg: dict) -> str | None:
    if not shutil.which("opencode"):
        return "opencode isn't installed: https://opencode.ai (for example `npm install -g opencode-ai`)."
    s = settings(cfg)
    if "/" not in s["model"]:
        return ("Choose opencode's model with --model, as provider/model: for example "
                "--model ollama/qwen3.5:9b, or --model openai/<model> after `opencode auth login`.")
    model = _ollama_model(s)
    if model:
        return chat_problem(s, model)
    return None


def chat_problem(s: dict, model: str) -> str | None:
    try:
        tags = chat._get(s["ollama_host"].rstrip("/") + "/api/tags")
    except (urllib.error.URLError, OSError, ValueError):
        return f"Ollama isn't running at {s['ollama_host']}: start it (the Ollama app, or `ollama serve`)."
    names = {m.get("name") for m in tags.get("models", [])}
    if model not in names and f"{model}:latest" not in names:
        return f"Ollama doesn't have {model}: run `ollama pull {model}`, or choose another with --model."
    return None


def _ensure_alias(s: dict, model: str) -> str:
    alias = _alias(model, s["context_tokens"])
    host = s["ollama_host"].rstrip("/")
    names = {m.get("name") for m in chat._get(host + "/api/tags").get("models", [])}
    if alias not in names:
        chat._post(host + "/api/create", {"model": alias, "from": model, "stream": False,
                                          "parameters": {"num_ctx": s["context_tokens"]}}, {}, 600)
    return alias


def _config(s: dict, system: str, server: ToolServer) -> tuple[dict, str]:
    """opencode's config for one run, and the provider/model to run."""
    model = s["model"]
    config = {
        "$schema": "https://opencode.ai/config.json", "autoupdate": False, "share": "disabled", "snapshot": False,
        "mcp": {SERVER_NAME: {"type": "remote", "url": server.url, "enabled": True, "oauth": False,
                              "headers": {"Authorization": f"Bearer {server.token}"},
                              "timeout": 3 * 3600 * 1000}},   # a full build can take a long time
        "agent": {"writer": {
            "mode": "primary", "prompt": system, "steps": s["max_turns"],
            "tools": {tool: False for tool in BUILTIN_TOOLS},
            "permission": {**{tool: "deny" for tool in DENIED}, f"{SERVER_NAME}_*": "allow"},
        }},
    }
    ollama = _ollama_model(s)
    if ollama:
        alias = _ensure_alias(s, ollama)
        config["provider"] = {"ollama": {"npm": "@ai-sdk/openai-compatible", "name": "Ollama",
                                         "options": {"baseURL": s["ollama_host"].rstrip("/") + "/v1"},
                                         "models": {alias: {"name": alias}}}}
        model = f"ollama/{alias}"
    config["model"] = model
    return config, model


def run(cfg: dict, system: str, note: str, ctx, tools: list, document=None) -> dict | None:
    """Run the agent with opencode until it submits. `document` is a PDF, as (title, bytes)."""
    if not shutil.which("opencode"):
        raise AgentError("opencode isn't installed: https://opencode.ai")
    s = settings(cfg)
    server = ToolServer([*tools, fetch_tool()], ctx.log, s["max_tool_calls"])
    folder = Path(tempfile.mkdtemp(prefix="physlib-frontier-opencode-"))
    try:
        config, model = _config(s, system, server)
        (folder / "opencode.json").write_text(json.dumps(config))
        os.chmod(folder / "opencode.json", 0o600)
        # Its own config folder, so none of your opencode settings, agents or MCP servers are loaded;
        # your sign-ins (in its data folder) still are.
        # opencode takes its working folder from PWD, so both are set to the empty folder.
        env = {**os.environ, "XDG_CONFIG_HOME": str(folder / "config"), "PWD": str(folder)}
        command = ["opencode", "run", "--pure", "--dir", str(folder), "--agent", "writer", "--model", model,
                   "--format", "json", chat._kickoff(note, document)]
        deadline = time.monotonic() + s["timeout_minutes"] * 60
        process = subprocess.Popen(command, cwd=folder, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
        errors = []
        try:
            for line in process.stdout:
                if time.monotonic() > deadline:
                    process.kill()
                    ctx.log("opencode ran past its time limit and was stopped.")
                    break
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                _report(event, ctx, errors)
                # Once the agent has submitted, its work is done: opencode would let it carry on.
                if ctx.submission and event.get("type") == "step_finish":
                    process.terminate()
                    break
        finally:
            if process.poll() is None:
                process.wait(timeout=30)
        stderr = process.stderr.read() if process.stderr else ""
        text = " ".join(errors) + " " + stderr
        if not ctx.submission and ("rate limit" in text.lower() or "usage limit" in text.lower()):
            raise UsageLimit(text.strip()[:300])
        if not ctx.submission and process.returncode not in (0, None, -15) and not errors:
            raise AgentError(f"opencode exited without finishing (exit code {process.returncode}). "
                             f"{stderr.strip()[-800:]}")
        for error in errors:
            ctx.log(f"opencode reported an error: {error[:500]}")
        return ctx.submission
    finally:
        server.close()
        shutil.rmtree(folder, ignore_errors=True)


def _report(event: dict, ctx, errors: list) -> None:
    """Log what the model says, and keep errors. (Tool calls are logged by the tool server.)"""
    kind = event.get("type")
    part = event.get("part") or {}
    if kind == "text" and (part.get("text") or "").strip():
        ctx.log(chat._strip_thinking(part["text"])[:2000])
    elif kind == "error":
        detail = event.get("error") or {}
        errors.append(str((detail.get("data") or {}).get("message") or detail.get("message") or detail)[:500])


def ask_json(cfg: dict, reviewer_cfg: dict, system: str, text: str, schema: dict, effort: str) -> dict:
    """opencode has no one-shot JSON answers, so with an Ollama model its self-review questions go to
    the same model directly; otherwise choose a [review] backend."""
    s = settings(cfg)
    model = _ollama_model(s)
    if not model:
        raise AgentError("With a non-Ollama model in opencode, set [review] backend (claude, api or openai).")
    ollama = {"host": s["ollama_host"], "model": model, "context_tokens": s["context_tokens"],
              "request_timeout_minutes": 30}
    return chat.ask_json(chat.OllamaNative(ollama), system, text, schema)
