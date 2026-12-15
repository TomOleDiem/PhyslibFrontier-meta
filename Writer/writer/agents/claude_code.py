"""The claude backend: the writing agent run by Claude Code, on your Claude subscription.

Claude Code runs the agent's loop and talks to Claude with your own login
(`claude auth login`), so the work counts against your subscription rather
than an API key. It gets none of its own tools for running commands or
editing files. Its only tools are the writer's, the same ones the API agent
uses (agent.make_tools), which this module serves to it over MCP on a local
port: commands still run in the sandbox with no network, and edits are still
refused for files the task may not change.

Claude Code runs in an empty folder of its own, never in the project. For a
paper, the PDF is put in that folder and Claude Code may read that one file.
It may also read web pages with its WebFetch tool, for references and
documentation (Claude Code itself refuses localhost and other local names).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from agents.base import AgentError, ReviewUnavailable, UsageLimit
from agents.mcp_server import SERVER_NAME, ToolServer

NAME = "claude"
LABEL = "Claude Code, on your Claude subscription"


def label(cfg: dict) -> str:
    return LABEL
READS_PDF = True

ClaudeCodeError = AgentError

def login_status() -> dict | None:
    """What `claude auth status` reports, or None if Claude Code isn't installed."""
    claude = shutil.which("claude")
    if not claude:
        return None
    try:
        result = subprocess.run([claude, "auth", "status"], capture_output=True, text=True, timeout=60,
                                env=_subscription_env())
        return json.loads(result.stdout)
    except (subprocess.SubprocessError, ValueError):
        return {"loggedIn": False}


def _subscription_env() -> dict:
    """The environment for Claude Code, without API credentials, so it uses the subscription login."""
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    # Commands such as a full build can take a long time; let one tool call run for up to 3 hours.
    env["MCP_TOOL_TIMEOUT"] = str(3 * 3600 * 1000)
    return env


# ------------------------------------------------------------ running Claude Code

def _usage_limit(text: str) -> UsageLimit | None:
    if not re.search(r"usage limit|hit your limit|limit reached|rate limit", text, re.IGNORECASE):
        return None
    epoch = re.search(r"\|(\d{10})\b", text)
    return UsageLimit(text.strip()[:300], float(epoch[1]) if epoch else None)


def run(cfg: dict, system: str, note: str, ctx, tools: list,
              document: tuple[str, bytes] | None = None) -> dict | None:
    """Run the agent with Claude Code until it submits. `document` is a PDF, as (title, bytes)."""
    claude = shutil.which("claude")
    if not claude:
        raise ClaudeCodeError("Claude Code isn't installed. Install it from https://claude.com/claude-code, "
                              "then sign in with `claude auth login`.")
    agent = cfg["agent"]
    settings = cfg.get("claude_code", {})
    server = ToolServer(tools, ctx.log, settings.get("max_tool_calls", 300))
    folder = Path(tempfile.mkdtemp(prefix="physlib-frontier-agent-"))
    try:
        (folder / "system-prompt.md").write_text(system)
        mcp = {"mcpServers": {SERVER_NAME: {"type": "http", "url": server.url,
                                            "headers": {"Authorization": f"Bearer {server.token}"}}}}
        (folder / "mcp.json").write_text(json.dumps(mcp))
        os.chmod(folder / "mcp.json", 0o600)
        kickoff = "Start on the task."
        allowed = [f"mcp__{SERVER_NAME}"]
        # Web pages, for the references a goal, direction or paper gives.
        builtin = ["WebFetch"]
        allowed.append("WebFetch")
        if document:
            title, data = document
            (folder / "paper.pdf").write_bytes(data)
            kickoff += (f"\n\nThe paper, {title}, is the PDF ./paper.pdf in your working folder: read it with the "
                        "Read tool. It is the only file you may read that way; use the writer's tools for the "
                        "project.")
            allowed.append("Read(./paper.pdf)")
            builtin.append("Read")
        if note:
            kickoff += f"\n\nA note from the person running you:\n{note}"
        command = [claude, "-p", kickoff,
                   "--system-prompt-file", str(folder / "system-prompt.md"),
                   "--mcp-config", str(folder / "mcp.json"), "--strict-mcp-config",
                   "--tools", ",".join(builtin),
                   "--allowedTools", ",".join(allowed),
                   "--permission-mode", "dontAsk",
                   "--setting-sources", "",
                   "--no-session-persistence",
                   "--model", settings.get("model", agent["model"]),
                   "--effort", agent.get("effort", "high"),
                   "--output-format", "stream-json", "--verbose"]
        deadline = time.monotonic() + settings.get("timeout_minutes", 240) * 60
        process = subprocess.Popen(command, cwd=folder, env=_subscription_env(), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
        final: dict | None = None
        try:
            for line in process.stdout:
                if time.monotonic() > deadline:
                    process.kill()
                    ctx.log("Claude Code ran past its time limit and was stopped.")
                    break
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("type") == "assistant":
                    for block in (event.get("message") or {}).get("content", []):
                        if block.get("type") == "text" and block.get("text", "").strip():
                            ctx.log(block["text"].strip())
                elif event.get("type") == "result":
                    final = event
        finally:
            if process.poll() is None:
                process.wait(timeout=30)
        errors = process.stderr.read() if process.stderr else ""
        if final and final.get("is_error"):
            limit = _usage_limit(str(final.get("result", "")))
            if limit:
                raise limit
            ctx.log(f"Claude Code stopped with an error: {str(final.get('result', ''))[:500]}")
        elif final is None:
            limit = _usage_limit(errors)
            if limit:
                raise limit
            if not ctx.submission:
                raise ClaudeCodeError(f"Claude Code exited without finishing (exit code {process.returncode}). "
                                      f"{errors.strip()[-800:]}")
        return ctx.submission
    finally:
        server.close()
        shutil.rmtree(folder, ignore_errors=True)


def problem(cfg: dict) -> str | None:
    status = login_status()
    if status is None:
        return "Claude Code isn't installed: https://claude.com/claude-code, then `claude auth login`."
    if not status.get("loggedIn"):
        return "Claude Code isn't signed in: run `claude auth login`."
    return None


# ------------------------------------------------------------ the self-review's questions

def ask_json(cfg: dict, reviewer_cfg: dict, system: str, text: str, schema: dict, effort: str) -> dict:
    """One model call that answers with JSON for `schema`, for the self-review (claude -p --json-schema)."""
    claude = shutil.which("claude")
    if not claude:
        raise ReviewUnavailable("Claude Code isn't installed")
    with tempfile.TemporaryDirectory(prefix="physlib-frontier-review-") as folder:
        (Path(folder) / "system.md").write_text(system)
        command = [claude, "-p", "--system-prompt-file", str(Path(folder) / "system.md"),
                   "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence",
                   "--model", reviewer_cfg["ai"]["model"], "--effort", effort,
                   "--output-format", "json", "--json-schema", json.dumps(schema)]
        # The change goes on standard input: it can be far longer than a command line allows.
        result = subprocess.run(command, input=text, capture_output=True, text=True, cwd=folder,
                                env=_subscription_env(), timeout=1800)
    try:
        answer = json.loads(result.stdout)
    except ValueError:
        limit = _usage_limit(result.stderr)
        if limit:
            raise limit from None
        raise ReviewUnavailable(f"Claude Code gave no answer: {result.stderr.strip()[-300:]}") from None
    if answer.get("is_error") or not isinstance(answer.get("structured_output"), dict):
        limit = _usage_limit(str(answer.get("result", "")))
        if limit:
            raise limit
        raise ReviewUnavailable(str(answer.get("result", "no answer"))[:300])
    return answer["structured_output"]
