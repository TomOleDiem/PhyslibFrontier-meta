"""The agent's loop for chat APIs with tool calling: OpenAI-style ones, and Ollama's own.

Used by the openai and ollama backends. The writer runs the loop itself: it sends the
conversation and the tools, runs the tool calls the model makes (through base.ToolBox, like every
backend), and stops when the agent submits, gives up, or runs out of turns or time. The model also
gets fetch_url, for web pages, and a paper's text instead of its PDF.

Two protocols:
- OpenAIStyle: POST <base_url>/chat/completions, for OpenAI, OpenRouter, vLLM, LM Studio and
  others. If the server is seen cutting the prompt short, the run stops and says so.
- OllamaNative: POST <host>/api/chat, Ollama's own API, which (unlike its OpenAI-style one) lets
  each request set the context length. Ollama's default context is about 2,000 tokens, which
  would silently cut the writer's instructions.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

from agents.base import AgentError, ReviewUnavailable, ToolBox, UsageLimit, fetch_tool, parse_json, pdf_text

NUDGE = ("Carry on with the task using the tools. When the change is done and `check` passes, call submit. "
         "If the task can't be done, call submit and say why.")
PAPER_LIMIT = 150_000


def _post(url: str, body: dict, headers: dict, timeout: float) -> dict:
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:500]
        if error.code == 429:
            raise UsageLimit(f"{url} says the usage or rate limit is reached: {detail}") from None
        if error.code in (401, 403):
            raise AgentError(f"{url} refused the API key (HTTP {error.code}): {detail}") from None
        raise AgentError(f"{url} answered HTTP {error.code}: {detail}") from None
    except (urllib.error.URLError, OSError, TimeoutError) as error:
        raise AgentError(f"Couldn't reach {url} ({error}).") from None


def _get(url: str, headers: dict | None = None) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=10) as response:
        return json.loads(response.read())


# ------------------------------------------------------------ the two protocols

class OpenAIStyle:
    def __init__(self, settings: dict):
        self.s = settings
        self.url = settings["base_url"].rstrip("/") + "/chat/completions"
        key = os.environ.get(settings.get("api_key_env") or "", "")
        self.headers = {"Authorization": f"Bearer {key}"} if key else {}

    def chat(self, messages: list[dict], tools: list[dict] | None) -> tuple[dict, int | None]:
        body = {"model": self.s["model"], "messages": messages}
        if tools:
            body["tools"] = tools
        answer = _post(self.url, body, self.headers, self.s["request_timeout_minutes"] * 60)
        message = answer["choices"][0]["message"]
        calls = [{"id": c.get("id", ""), "name": (c.get("function") or {}).get("name", ""),
                  "arguments": (c.get("function") or {}).get("arguments") or "{}"}
                 for c in message.get("tool_calls") or []]
        return {"content": message.get("content") or "", "calls": calls,
                "raw": message}, (answer.get("usage") or {}).get("prompt_tokens")

    def assistant(self, reply: dict) -> dict:
        entry = {"role": "assistant", "content": reply["content"]}
        if reply["raw"].get("tool_calls"):
            entry["tool_calls"] = reply["raw"]["tool_calls"]
        return entry

    def tool_result(self, call: dict, text: str) -> dict:
        return {"role": "tool", "tool_call_id": call["id"], "content": text}

    def ask(self, system: str, text: str, schema: dict) -> str:
        body = {"model": self.s["model"], "messages": [{"role": "system", "content": system},
                                                       {"role": "user", "content": text}],
                "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema,
                                                                           "strict": True}}}
        answer = _post(self.url, body, self.headers, self.s["request_timeout_minutes"] * 60)
        return answer["choices"][0]["message"].get("content") or ""

    # Prompt tokens a server reports are counted in full, so a much smaller count means it cut the prompt.
    def check_length(self, messages: list[dict], prompt_tokens: int | None) -> None:
        estimate = sum(len(json.dumps(m, ensure_ascii=False)) for m in messages) // 4
        if prompt_tokens and estimate > 4000 and prompt_tokens < estimate * 0.6:
            raise AgentError(f"{self.url} took in only {prompt_tokens} tokens of a prompt of about {estimate}: it is "
                             "cutting the prompt short, so the model can't see its instructions. Give the model a "
                             "longer context on the server (for Ollama, use --agent ollama instead).")


class OllamaNative:
    def __init__(self, settings: dict):
        self.s = settings
        self.url = settings["host"].rstrip("/") + "/api/chat"
        self.options = {"num_ctx": settings["context_tokens"]}

    def chat(self, messages: list[dict], tools: list[dict] | None) -> tuple[dict, int | None]:
        body = {"model": self.s["model"], "messages": messages, "stream": False, "options": self.options}
        if tools:
            body["tools"] = tools
        answer = _post(self.url, body, {}, self.s["request_timeout_minutes"] * 60)
        message = answer.get("message") or {}
        calls = []
        for n, call in enumerate(message.get("tool_calls") or []):
            function = call.get("function") or {}
            calls.append({"id": str(n), "name": function.get("name", ""), "arguments": function.get("arguments") or {}})
        return {"content": message.get("content") or "", "calls": calls, "raw": message}, None

    def assistant(self, reply: dict) -> dict:
        entry = {"role": "assistant", "content": reply["content"]}
        if reply["raw"].get("tool_calls"):
            entry["tool_calls"] = reply["raw"]["tool_calls"]
        return entry

    def tool_result(self, call: dict, text: str) -> dict:
        return {"role": "tool", "tool_name": call["name"], "content": text}

    def ask(self, system: str, text: str, schema: dict) -> str:
        body = {"model": self.s["model"], "stream": False, "options": self.options, "format": schema,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}]}
        answer = _post(self.url, body, {}, self.s["request_timeout_minutes"] * 60)
        return (answer.get("message") or {}).get("content") or ""

    def check_length(self, messages: list[dict], prompt_tokens: int | None) -> None:
        return None     # the context is set on every request; _trim keeps the conversation within it


# ------------------------------------------------------------ the loop

def _size(messages: list[dict]) -> int:
    return sum(len(json.dumps(m, ensure_ascii=False)) for m in messages)


def _trim(messages: list[dict], limit: int) -> None:
    """Shorten the oldest tool outputs until the conversation fits in `limit` characters."""
    for message in messages[2:]:
        if _size(messages) <= limit:
            return
        if message.get("role") == "tool" and len(message.get("content", "")) > 400:
            message["content"] = message["content"][:300] + "\n[This older output was shortened to save space.]"


def _kickoff(note: str, document: tuple[str, bytes] | None) -> str:
    kickoff = "Start on the task."
    if document:
        title, data = document
        text = pdf_text(data)
        if text:
            kickoff += (f"\n\nThe paper, {title}, as text extracted from its PDF:\n\n<paper_text>\n"
                        f"{text[:PAPER_LIMIT]}\n</paper_text>")
        else:
            kickoff += (f"\n\nThe paper is {title}. Its PDF couldn't be turned into text here (install poppler's "
                        "pdftotext to have it), so read it with fetch_url from arxiv.org.")
    if note:
        kickoff += f"\n\nA note from the person running you:\n{note}"
    return kickoff


def _strip_thinking(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def run_loop(protocol, settings: dict, system: str, note: str, ctx, tools: list,
             document: tuple[str, bytes] | None) -> dict | None:
    box = ToolBox([*tools, fetch_tool()], ctx.log, settings["max_tool_calls"])
    functions = [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                   "parameters": t.schema}} for t in box.tools.values()]
    messages = [{"role": "system", "content": system}, {"role": "user", "content": _kickoff(note, document)}]
    deadline = time.monotonic() + settings["timeout_minutes"] * 60
    nudges = 0
    for _ in range(settings["max_turns"]):
        if time.monotonic() > deadline:
            ctx.log("The agent ran past its time limit and was stopped.")
            break
        _trim(messages, settings["context_characters"])
        reply, prompt_tokens = protocol.chat(messages, functions)
        protocol.check_length(messages, prompt_tokens)
        messages.append(protocol.assistant(reply))
        text = _strip_thinking(reply["content"])
        if text:
            ctx.log(text[:2000])
        if not reply["calls"]:
            if ctx.submission:
                break
            nudges += 1
            if nudges > 3:
                ctx.log("The model stopped without submitting.")
                break
            messages.append({"role": "user", "content": NUDGE})
            continue
        for call in reply["calls"]:
            arguments = call["arguments"]
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments or "{}")
                except ValueError:
                    arguments = None
            if not isinstance(arguments, dict):
                result = "Error: the tool's arguments weren't a JSON object. Call it again with valid arguments."
            else:
                result, _ = box.call(call["name"], arguments)
            messages.append(protocol.tool_result(call, result))
        if ctx.submission:
            break
    return ctx.submission


def ask_json(protocol, system: str, text: str, schema: dict) -> dict:
    """One question answered as JSON for `schema` (the self-review's), asked again once if the answer isn't."""
    last_error = None
    for attempt in range(2):
        prompt = system if attempt == 0 else (system + "\n\nAnswer with only a JSON object that matches this "
                                              "JSON schema, and nothing else:\n" + json.dumps(schema))
        try:
            return parse_json(_strip_thinking(protocol.ask(prompt, text, schema)))
        except (ValueError, KeyError, IndexError) as error:
            last_error = error
        except AgentError as error:
            raise ReviewUnavailable(str(error)) from None
    raise ReviewUnavailable(f"the model's answer wasn't the JSON asked for ({last_error})")
