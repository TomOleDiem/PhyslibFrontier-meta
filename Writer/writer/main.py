"""Write a change to PhyslibFrontier with an AI agent, on your own computer.

    ./Writer/write work                    choose a useful task, do it, check it and upload it
    ./Writer/write work --loop             keep doing that, one change after another, until Ctrl-C
    ./Writer/write work --task revise      improve a change the reviewers didn't accept, using their feedback
    ./Writer/write work --change N         revise change N
    ./Writer/write doctor                  check that everything the writer needs is in place
    ./Writer/write list                    list the tasks
    ./Writer/write goals                   list the goals, open ones first (from the Core server)
    ./Writer/write directions              list the directions
    ./Writer/write TASK                    work on a task, then upload the change for review
    ./Writer/write goal                    work on an open goal, chosen at random (upvoted ones more often)
    ./Writer/write goal --goal ID          work on the goal in Goals/ID/Goal.md
    ./Writer/write direction               apply a direction, chosen at random
    ./Writer/write direction --direction ID  apply the direction in Directions/ID.md
    ./Writer/write papers                  list the papers, least linked first
    ./Writer/write paper                   link results of a paper, chosen at random
    ./Writer/write paper --paper ID        link results of the paper in Papers/ID/

Options:
    --agent claude  run the agent with Claude Code on your Claude subscription (the default
                    when Claude Code is installed and signed in)
    --agent api     run it with your Anthropic API key (./Writer/setup --api)
    --task TASK     with work: the task to do, instead of one chosen for you
    --note TEXT     extra directions for the agent
    --no-upload     stop before uploading, leaving the change in Writer/.data/workspace
    --yes           upload without asking first (work always does: the reviewers check it)

Each run starts from the Core server's latest code, runs the agent, runs the
reviewers' checks, and, if they pass and you agree, uploads the change with
your Gerrit account. Run ./Writer/setup once first.

Goals, directions and papers come only from the repository: Goals/<id>/Goal.md,
Directions/*.md and Papers/<arXiv id>/. A goal is open until it has
Evidence/Solution.lean. Every task gets all the directions; the goal,
direction and paper tasks also get the one they work on. For a paper, the
writer downloads its PDF from arxiv.org (the version in _defaults.json) and
gives it to the agent. From PhyslibArena the writer reads one thing, the vote
totals, and uses them only to choose: an entry with more upvotes is chosen
more often. The agent is never shown votes or comments.
"""

from __future__ import annotations

import argparse
import base64
import copy
import fcntl
import time
import json
import os
import random
import re
import sys
import tempfile
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import agents
import handbook
import local_review
from agent import Context, make_tools, system_prompt
from agents.base import AgentError, UsageLimit
from sandbox import DependencyError, Sandbox, check_docker
from workspace import Workspace, allowed

WRITER = Path(__file__).resolve().parent.parent
META = WRITER.parent
DATA = WRITER / ".data"
SECRETS = WRITER / "secrets"


# Terminal control sequences (colours, but also window titles and clipboard
# writes) from model or tool output, and other control characters.
TERMINAL_CONTROL = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])"
                              r"|[\x00-\x08\x0b-\x1f\x7f]")


def log(message: str) -> None:
    print(TERMINAL_CONTROL.sub("", message), flush=True)


ITEM_ID = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?")


def goals_in(workspace: Workspace, rev: str) -> dict[str, tuple[str, bool]]:
    """Every goal: its title, and whether it is solved (has Evidence/Solution.lean)."""
    found = {}
    for goal_id in workspace.committed_names(rev, "Goals"):
        text = workspace.committed_file(rev, f"Goals/{goal_id}/Goal.md") if ITEM_ID.fullmatch(goal_id) else None
        if text is not None:
            solved = workspace.committed_file(rev, f"Goals/{goal_id}/Evidence/Solution.lean") is not None
            found[goal_id] = (goal_title(text, goal_id), solved)
    return found


def directions_in(workspace: Workspace, rev: str) -> dict[str, str]:
    """Every direction's text, by ID."""
    found = {}
    for name in workspace.committed_names(rev, "Directions"):
        direction_id = name.removesuffix(".md")
        if name.endswith(".md") and ITEM_ID.fullmatch(direction_id):
            text = workspace.committed_file(rev, f"Directions/{name}")
            if text is not None:
                found[direction_id] = text
    return found


# A paper's folder: its arXiv ID, with "/" in an old-style ID written as "_".
PAPER_ID = re.compile(r"\d{4}\.\d{4,5}|[a-z][a-z-]*(?:\.[A-Z]{2})?_\d{7}")
PDF_LIMIT = 30_000_000


def papers_in(workspace: Workspace, rev: str) -> dict[str, tuple[str, str | None, int]]:
    """Every paper: its title, its version, and how many links it has."""
    found = {}
    for paper_id in workspace.committed_names(rev, "Papers"):
        text = workspace.committed_file(rev, f"Papers/{paper_id}/_defaults.json") if PAPER_ID.fullmatch(paper_id) else None
        if text is None:
            continue
        try:
            subject = json.loads(text).get("subject", {})
            title = subject.get("citation", {}).get("title") or f"arXiv:{paper_id}"
            version = subject.get("version")
        except (ValueError, AttributeError):
            title, version = f"arXiv:{paper_id}", None
        links = workspace.committed_file(rev, f"Papers/{paper_id}/links.jsonl") or ""
        version = version if isinstance(version, str) and re.fullmatch(r"v\d{1,3}", version) else None
        found[paper_id] = (str(title), version, sum(1 for line in links.splitlines() if line.strip()))
    return found


# ------------------------------------------------------------ revising changes after review

TASK_LINE = re.compile(r"^Task:\s*(\S+)\s*$", re.MULTILINE)
MAX_PATCH_SETS = 4       # a writer revises a change at most 3 times; after that, it's left to a person
OTHERS_IDLE_DAYS = 3     # someone else's change is revised only after this long without activity


def gerrit_get(cfg: dict, env: dict, path: str):
    """GET from the Core's REST API as you."""
    password = (SECRETS / "gerrit-http-password").read_text().strip()
    token = base64.b64encode(f"{env['GERRIT_USER']}:{password}".encode()).decode()
    url = cfg["core"]["url"].rstrip("/") + "/a/" + path.lstrip("/")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": f"Basic {token}"}),
                                timeout=60) as response:
        return json.loads(response.read().decode().removeprefix(")]}'"))


def find_revision(cfg: dict, env: dict, tasks: dict, number: int | None = None) -> dict | None:
    """An open change the reviewers sent back that a writer may revise, or None.

    Your own changes come first, then other people's that have had no activity
    for OTHERS_IDLE_DAYS. A change qualifies when its latest patch set got
    Code-Review or Verified -1 (never one the security check blocked), it was
    made for a writer task, and it has fewer than MAX_PATCH_SETS patch sets.
    """
    core = cfg["core"]
    options = "o=CURRENT_REVISION&o=CURRENT_COMMIT&o=MESSAGES&o=DETAILED_ACCOUNTS"
    if number is not None:
        candidates = [gerrit_get(cfg, env, f"changes/{urllib.parse.quote(core['project'], safe='')}~{number}?{options}")]
    else:
        wanted = (f"project:{core['project']} branch:{core['branch']} status:open -is:wip "
                  "(label:Code-Review<0 OR label:Verified<0) -label:Security-Check<0")
        candidates = []
        for extra in ("owner:self", f"-owner:self age:{OTHERS_IDLE_DAYS}d"):
            found = gerrit_get(cfg, env, "changes/?n=25&" + options + "&q=" + urllib.parse.quote(f"{wanted} {extra}"))
            random.shuffle(found)
            candidates += found
    for change in candidates:
        if change.get("status") != "NEW":
            continue
        revision = change["revisions"][change["current_revision"]]
        task_ids = TASK_LINE.findall(revision["commit"]["message"])
        task = tasks.get(task_ids[-1]) if task_ids else None
        if task is None or task.get("made_by") == "arena":
            continue
        if revision["_number"] >= MAX_PATCH_SETS:
            if number is not None:
                raise SystemExit(f"Change {number} already has {revision['_number']} patch sets; it's left to a person.")
            continue
        return change
    if number is not None:
        raise SystemExit(f"Change {number} isn't one a writer can revise (open, made for a writer task, "
                         "and sent back by the reviewers).")
    return None


def review_feedback(cfg: dict, env: dict, change: dict, files: list[str]) -> str:
    """What the reviewers said about the change's latest patch set, for the agent."""
    revision = change["revisions"][change["current_revision"]]
    patch_set = revision["_number"]
    parts = [f"Change {change['_number']}, patch set {patch_set}: {change['subject']}",
             "", "Its commit message:", revision["commit"]["message"].strip(),
             "", "The files it changes:", *[f"  {path}" for path in files]]
    messages = [m for m in change.get("messages", []) if m.get("_revision_number") == patch_set
                and not str(m.get("tag", "")).startswith("autogenerated:gerrit")]
    for message in messages:
        author = (message.get("author") or {}).get("username", "someone")
        parts += ["", f"Review by {author}:", message.get("message", "").strip()]
    comments = gerrit_get(cfg, env, f"changes/{change['id']}/comments")
    lines = [f"  {path} line {c.get('line', 0)}: {c.get('message', '').strip()}"
             for path, items in sorted(comments.items()) for c in items if c.get("patch_set") == patch_set]
    if lines:
        parts += ["", "Comments on particular lines:", *lines]
    return "\n".join(parts)[:40000]


def paper_pdf(paper_id: str, version: str | None) -> bytes:
    """The paper's PDF, from arxiv.org itself, at the version the links refer to."""
    url = f"https://arxiv.org/pdf/{paper_id.replace('_', '/')}{version or ''}"
    request = urllib.request.Request(url, headers={"User-Agent": "PhyslibFrontier-Writer"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            data = response.read(PDF_LIMIT + 1)
    except (urllib.error.URLError, OSError) as error:
        raise SystemExit(f"Couldn't download {url}: {error}") from None
    if len(data) > PDF_LIMIT or not data.startswith(b"%PDF"):
        raise SystemExit(f"{url} didn't give a PDF the agent can read.")
    return data


def arena_votes(cfg: dict) -> dict[str, int]:
    """Vote totals from PhyslibArena, by "goal/<id>", "direction/<id>" or "paper/<id>".

    Only the numbers are read, and only to weight the choice below. If the
    Arena can't be reached, or answers with anything else, there are no votes."""
    url = cfg.get("arena", {}).get("url", "")
    if not url.startswith("https://"):
        return {}
    try:
        request = urllib.request.Request(url.rstrip("/") + "/api/votes", headers={"User-Agent": "physlib-writer"})
        with urllib.request.urlopen(request, timeout=10) as response:
            votes = json.loads(response.read(1_000_000)).get("votes", {})
        return {item: score for item, score in votes.items() if isinstance(item, str) and type(score) is int}
    except (OSError, ValueError, AttributeError):
        return {}


def choose(options: list[str], what: str, kind: str = "", votes: dict[str, int] | None = None) -> str:
    """One of the options at random; each net upvote on the Arena counts as one more chance."""
    if not options:
        raise SystemExit(f"There is no {what} to work on.")
    votes = votes or {}
    weights = [1 + min(max(votes.get(f"{kind}/{option}", 0), 0), 100) for option in options]
    return random.choices(options, weights=weights)[0]


def goal_title(text: str, fallback: str) -> str:
    first = text.splitlines()[0] if text else ""
    return first[2:].strip() if first.startswith("# ") else fallback


def load_toml(path: Path) -> dict:
    with path.open("rb") as f:
        return tomllib.load(f)


def read_settings() -> dict[str, str]:
    """Writer/.env: KEY="value" lines, as setup writes them (older files have no quotes)."""
    env = {}
    path = WRITER / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] == '"':
                    value = re.sub(r"\\(.)", r"\1", value[1:-1])
                env[key.strip()] = value
    return env


def load_env(agent: str) -> dict[str, str]:
    env = read_settings()
    missing = [key for key in ("GERRIT_USER", "GIT_NAME", "GIT_EMAIL") if not env.get(key)]
    needed = ["gerrit-http-password"] + (["anthropic-api-key"] if agent == "api" else [])
    secrets = [name for name in needed if not (SECRETS / name).is_file()]
    if missing or secrets:
        raise SystemExit("The writer isn't set up yet. Run `physlib-frontier setup` (or ./Writer/setup from a clone)"
                         + (" with --api, to store an API key." if "anthropic-api-key" in secrets else "."))
    return env


def choose_agent(asked: str | None, cfg: dict) -> str:
    """Which backend runs the agent (agents/): --agent, or [agent] backend in writer.toml. "auto" is
    Claude Code when it is signed in, otherwise your Anthropic API key."""
    agent = asked or cfg["agent"].get("backend", "auto")
    if agent == "auto":
        status = agents.backend("claude").login_status()
        if status and status.get("loggedIn"):
            return "claude"
        if (SECRETS / "anthropic-api-key").is_file():
            return "api"
        if status is None:
            raise SystemExit("Install Claude Code (https://claude.com/claude-code) and sign in with "
                             "`claude auth login` to use your Claude subscription, or store an API key "
                             "with ./Writer/setup --api, or choose another model with --agent "
                             "(ollama, openai, opencode; see writer.toml).")
        raise SystemExit("Claude Code isn't signed in. Run `claude auth login`, or store an API key with "
                         "./Writer/setup --api.")
    if agent not in agents.NAMES:
        raise SystemExit(f"Unknown agent `{agent}`: use {', '.join(agents.NAMES)}.")
    if agent != "claude":            # Claude Code says itself what is missing when it runs
        problem = agents.backend(agent).problem(cfg)
        if problem:
            raise SystemExit(problem)
    return agent


def set_model(cfg: dict, agent: str, model: str) -> None:
    """--model: the model for this backend, in place of writer.toml's."""
    if agent in ("auto", "claude", "api"):
        cfg["agent"]["model"] = model
        cfg.setdefault("claude_code", {})["model"] = model
    else:
        cfg.setdefault("agents", {}).setdefault(agent, {})["model"] = model


def choose_reviewer(agent: str, cfg: dict) -> str:
    """Which backend answers the self-review: [review] backend in writer.toml. "auto" is the agent's
    own for claude and api; for another model, Claude Code if it is signed in, since it predicts the
    reviewers' Claude best, and otherwise the agent's own model."""
    chosen = cfg.get("review", {}).get("backend", "auto")
    if chosen == "auto":
        if agent in ("claude", "api"):
            return agent
        status = agents.backend("claude").login_status()
        chosen = "claude" if status and status.get("loggedIn") else agent
    if chosen not in agents.NAMES:
        raise SystemExit(f"[review] backend `{chosen}` isn't one of auto, {', '.join(agents.NAMES)}.")
    return chosen


def resolve_task(tasks: dict, task_id: str, args) -> tuple[dict, str | None]:
    """The task and what it works on, after checking the ID and the --goal/--direction/--paper options."""
    if task_id not in tasks or tasks[task_id].get("made_by") == "arena":
        raise SystemExit(f"Unknown task `{task_id}`. See ./Writer/write list.")
    task = tasks[task_id]
    works_on = task.get("works_on")
    if works_on not in (None, "goal", "direction", "paper"):
        raise SystemExit(f"Task `{task_id}` works on `{works_on}`, which the writer doesn't know.")
    for kind, value in (("goal", args.goal), ("direction", args.direction), ("paper", args.paper)):
        if value and works_on != kind:
            raise SystemExit(f"Task `{task_id}` doesn't work on a {kind}; leave out --{kind}.")
        if value and not (PAPER_ID if kind == "paper" else ITEM_ID).fullmatch(value):
            raise SystemExit(f"That isn't a {kind} ID. See ./Writer/write {kind}s.")
    return task, works_on


# Given to the agent when it carries on with its own change after the checks found something.
CARRY_ON = """## Carrying on

You have already worked on this change: the project folder holds your work so far, and \
`<review_feedback>` says why it doesn't pass yet, from the same checks the reviewers run. Don't \
start again. Read what's there, fix every point, run `check` and `review` until both pass, then \
submit. Your title and description describe the whole change as it now stands."""


# The tasks `work` chooses from, and how often: goals first, then papers and
# directions, with the occasional tidy-up. A task is left out when there is
# nothing for it to work on. (Bumping versions is left to people.)
AUTO_TASKS = {"goal": 4, "paper": 2, "direction": 2, "clean-up": 1, "attribution": 1}


def pick_task(workspace: Workspace, rev: str, directions: dict, tasks: dict) -> str:
    weights = dict(AUTO_TASKS)
    if not any(not solved for _, solved in goals_in(workspace, rev).values()):
        weights.pop("goal")
    if not papers_in(workspace, rev):
        weights.pop("paper")
    if not directions:
        weights.pop("direction")
    names = [name for name in weights if name in tasks]
    return random.choices(names, weights=[weights[name] for name in names])[0]


def ci_report(results) -> tuple[bool, str]:
    lines, passed = [], True
    for name, result in results:
        if result.passed:
            lines.append(f"{name}: passed")
        else:
            passed = False
            lines.append(f"{name}: FAILED (exit code {result.code})\n{result.output[-6000:]}")
    return passed, "\n\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("task")
    parser.add_argument("--task", dest="work_task", help="with work: the task to do (default: chosen for you)")
    parser.add_argument("--loop", action="store_true", help="with work: keep going until Ctrl-C")
    parser.add_argument("--agent", choices=list(agents.NAMES),
                        help="who runs the agent: claude (your subscription, the default), api (Anthropic API key), "
                             "ollama (a local model), openai (an OpenAI-style API) or opencode; see writer.toml")
    parser.add_argument("--change", type=int, help="with work: revise this change, after its review")
    parser.add_argument("--model", help="the model the agent runs on: required with ollama (a model you've pulled, "
                                        "e.g. qwen3.5:9b), openai, and opencode (provider/model, e.g. "
                                        "ollama/qwen3.5:9b); for claude and api it replaces [agent] model")
    parser.add_argument("--goal", help="a goal's ID (default: an open goal at random)")
    parser.add_argument("--direction", help="a direction's ID (default: one at random)")
    parser.add_argument("--paper", help="a paper's folder in Papers/, its arXiv ID (default: one at random)")
    parser.add_argument("--note", default="")
    parser.add_argument("--no-upload", action="store_true")
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()

    cfg = load_toml(WRITER / "writer.toml")
    if args.model:
        set_model(cfg, args.agent or cfg["agent"].get("backend", "auto"), args.model)
    reviewer_cfg = load_toml(META / "Reviewer" / "reviewer.toml")
    tasks = load_toml(WRITER / "tasks.toml").get("writer-task", {})

    core = cfg["core"]
    project_url = core["url"].rstrip("/") + "/" + core["project"]
    if args.task == "list":
        for task_id, task in tasks.items():
            if task.get("made_by") != "arena":
                log(f"{task_id:12} {task.get('name', '')}\n{'':12} {task.get('description', '')}\n")
        return 0
    if args.task in ("goals", "directions", "papers"):
        with tempfile.TemporaryDirectory() as scratch:
            listing = Workspace(Path(scratch))
            rev = listing.reset(project_url, core["branch"])
            if args.task == "goals":
                found = goals_in(listing, rev)
                for goal_id, (title, solved) in sorted(found.items(), key=lambda item: item[1][1]):
                    log(f"{goal_id}{'  (solved)' if solved else ''}\n    {title}")
                if not found:
                    log("There are no goals yet.")
            elif args.task == "directions":
                for direction_id, text in directions_in(listing, rev).items():
                    log(f"{direction_id}\n    {goal_title(text, direction_id)}")
            else:
                found = papers_in(listing, rev)
                for paper_id, (title, _, links) in sorted(found.items(), key=lambda item: item[1][2]):
                    log(f"{paper_id}  ({links} link{'' if links == 1 else 's'})\n    {title}")
                if not found:
                    log("There are no papers yet.")
        return 0
    if args.task == "doctor":
        return doctor(cfg, args.agent)
    if args.task == "work":
        return work(args, cfg, reviewer_cfg, tasks, project_url)
    if args.loop or args.work_task or args.change:
        raise SystemExit("--loop, --task and --change go with work, for example: ./Writer/write work --loop")
    return run_round(args, args.task, args.yes, cfg, reviewer_cfg, tasks, project_url)


def run_round(args, task_id: str, yes: bool, cfg: dict, reviewer_cfg: dict, tasks: dict, project_url: str) -> int:
    """Make one change: 0 if it was uploaded (or left for you with --no-upload), 1 if not."""
    core = cfg["core"]
    if task_id == "auto":   # chosen once the latest code is in, unless an option settles it
        task_id = next((kind for kind in ("goal", "direction", "paper") if getattr(args, kind)), "auto")
    if getattr(args, "change", None):
        task_id = "revise"
    if task_id not in ("auto", "revise"):
        task, works_on = resolve_task(tasks, task_id, args)
    agent = choose_agent(args.agent, cfg)
    env = load_env(agent)
    # Changes the reviewers sent back come before new work.
    revision = None
    if task_id in ("auto", "revise"):
        revision = find_revision(cfg, env, tasks, getattr(args, "change", None))
        if revision is None and task_id == "revise":
            log("No change needs revising right now.")
            return 1
    if revision:
        message = revision["revisions"][revision["current_revision"]]["commit"]["message"]
        task_id = TASK_LINE.findall(message)[-1]
        args = copy.copy(args)
        for kind in ("goal", "direction", "paper"):
            found = re.findall(rf"^{kind.capitalize()}:\s*(\S+)\s*$", message, re.MULTILINE)
            setattr(args, kind, found[-1] if found else None)
        task, works_on = resolve_task(tasks, task_id, args)
    check_docker()
    DATA.mkdir(exist_ok=True)
    lock = (DATA / "lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("Another ./Writer/write is already running.") from None
    try:
        return _round(args, task_id, yes, cfg, reviewer_cfg, tasks, project_url, core, agent, env,
                      *((task, works_on) if task_id != "auto" else (None, None)), revision)
    finally:
        lock.close()


def _round(args, task_id, yes, cfg, reviewer_cfg, tasks, project_url, core, agent, env, task, works_on,
           revision: dict | None = None) -> int:
    # 1. Start from the Core server's latest code (or, to revise a change, from
    #    its latest patch set), and read the goals and directions from `main`.
    workspace = Workspace(DATA)
    feedback = None
    if revision:
        current = revision["revisions"][revision["current_revision"]]
        log(f"Revising change {revision['_number']} (patch set {current['_number']}) after its review: "
            f"{revision['subject']}\n{core['url'].rstrip('/')}/c/{core['project']}/+/{revision['_number']}")
        head, base = workspace.reset_to_change(project_url, core["branch"], current["ref"])
        main_rev = workspace.git("rev-parse", f"core/{core['branch']}").strip()
        changed_before, deleted_before = workspace.changes(base)
        feedback = review_feedback(cfg, env, revision, changed_before + deleted_before)
    else:
        log(f"Fetching the latest {core['project']} from {core['url']}")
        base = main_rev = workspace.reset(project_url, core["branch"])
    directions = directions_in(workspace, main_rev)
    if task_id == "auto":
        task_id = pick_task(workspace, main_rev, directions, tasks)
        task, works_on = resolve_task(tasks, task_id, args)
        log(f"Chose the task `{task_id}`: {task.get('name', '')}")
    log(f"Agent: {agents.backend(agent).label(cfg)}.")
    goal = direction = paper = None
    document = None
    votes = arena_votes(cfg) if works_on and not (args.goal or args.direction or args.paper) else {}
    if works_on == "goal":
        found = goals_in(workspace, main_rev)
        goal_id = args.goal or choose([g for g, (_, solved) in found.items() if not solved], "open goal", "goal", votes)
        if goal_id not in found:
            raise SystemExit(f"There is no goal `{goal_id}` (no Goals/{goal_id}/Goal.md). See ./Writer/write goals.")
        goal = (goal_id, workspace.committed_file(main_rev, f"Goals/{goal_id}/Goal.md"))
        log(f"Working on goal `{goal_id}`: {found[goal_id][0]}")
    elif works_on == "direction":
        direction_id = args.direction or choose(list(directions), "direction", "direction", votes)
        if direction_id not in directions:
            raise SystemExit(f"There is no direction `{direction_id}` (no Directions/{direction_id}.md). "
                             "See ./Writer/write directions.")
        direction = (direction_id, directions[direction_id])
        log(f"Applying direction `{direction_id}`: {goal_title(direction[1], direction_id)}")
    elif works_on == "paper":
        found = papers_in(workspace, main_rev)
        paper_id = args.paper or choose(list(found), "paper", "paper", votes)
        if paper_id not in found:
            raise SystemExit(f"There is no paper `{paper_id}` (no Papers/{paper_id}/_defaults.json). "
                             "See ./Writer/write papers.")
        title, version, _ = found[paper_id]
        paper = (paper_id, workspace.committed_file(main_rev, f"Papers/{paper_id}/_defaults.json"))
        log(f"Linking paper `{paper_id}`: {title}\nDownloading it from arxiv.org.")
        document = (f"arXiv:{paper_id.replace('_', '/')}{version or ''}: {title}"[:500],
                    paper_pdf(paper_id, version))
    may_change = lambda path: allowed(path, task.get("permissions", []),  # noqa: E731
                                      goal[0] if goal else None, direction[0] if direction else None,
                                      paper[0] if paper else None)

    # 2. Dependencies, downloaded once per version, without the project's code present.
    sandbox = Sandbox(cfg, reviewer_cfg["dependencies"], workspace.root, DATA / "state")
    if not sandbox.runtime:
        log("gVisor isn't available, so commands run in an ordinary Docker container.")
    try:
        sandbox.prepare_dependencies(log)
    except DependencyError as error:
        raise SystemExit(f"The project's dependency files aren't allowed: {error}") from None

    def check() -> str:
        workspace.prepare_ci_input(base, DATA / "ci-input", task_id)
        passed, report = ci_report(sandbox.run_ci(reviewer_cfg["ci"]["build_command"], DATA / "ci-input"))
        return ("All checks passed.\n\n" if passed else "Some checks failed.\n\n") + report

    # 3. The agent.
    prompt_path = (WRITER / task.get("prompt", "")).resolve() if task.get("prompt") else None
    task_prompt = prompt_path.read_text() if prompt_path and prompt_path.is_file() else ""
    if task.get("prompt") and not task_prompt:
        log(f"Note: the task's prompt file {task['prompt']} doesn't exist; using its description only.")
    if revision:
        task_prompt += "\n\n" + (WRITER / "Tasks" / "Revise" / "Prompt.md").read_text()
    # The writers' notes for each other: the goal's or direction's Scratchpad.md, as it is on main.
    scratchpad = None
    if goal or direction:
        path = f"Goals/{goal[0]}/Scratchpad.md" if goal else f"Directions/{direction[0]}/Scratchpad.md"
        scratchpad = (path, workspace.committed_file(main_rev, path))
    task_handbooks = handbook.for_task(reviewer_cfg["code_review"], DATA, works_on, log)
    # A task without its own goal, such as clean-up, may also clean up one goal's evidence. The
    # reviewers then review it with that goal and the Evidence handbook, so the agent gets both.
    goal_handbooks = handbook.for_task(reviewer_cfg["code_review"], DATA, "goal", log) \
        if not works_on and any(rule.startswith("./Goals/") for rule in task.get("permissions", [])) else None
    handbooks = goal_handbooks or task_handbooks
    system = system_prompt(task_id, task, task_prompt, goal, direction, directions, handbooks, paper, feedback,
                           scratchpad)

    def commit_message(title: str, description: str) -> str:
        message = f"{title}\n\n{description}\n\nTask: {task_id}"
        if goal:
            message += f"\nGoal: {goal[0]}"
        if direction:
            message += f"\nDirection: {direction[0]}"
        if paper:
            message += f"\nPaper: {paper[0]}"
        if revision:   # the same Change-Id, so Gerrit takes it as a new patch set of the same change
            message += f"\nChange-Id: {revision['change_id']}"
        return message

    # The reviewers' AI checks, run here: the agent's `review` tool, and the last check before uploading.
    review_backend = choose_reviewer(agent, cfg)
    if review_backend != agent:
        log(f"Self-review: {agents.backend(review_backend).label(cfg)}.")
    # A model on this computer answers one question at a time: several at once would each need
    # their own copy of its (long) context in memory.
    parallel = cfg.get("agents", {}).get(review_backend, {}).get("review_parallel", 1) \
        if review_backend in ("ollama", "opencode") else cfg.get("review", {}).get("parallel", 20)
    reviewer = local_review.LocalReview(
        reviewer_cfg, review_backend, handbooks,
        (SECRETS / "anthropic-api-key").read_text().strip() if review_backend == "api" else None, log,
        parallel, cfg)
    # "full": the round's full review, once one has scored every page. Every later review is a
    # review-check of its points (see local_review.py); the reviewers always review afresh.
    reviews = {"rounds": 0, "passed": None, "full": None, "full_handbooks": None,
               "max": cfg.get("review", {}).get("max_rounds", 3)}

    def cleaned_goal() -> str | None:
        """For a task without its own goal: the one goal whose files the change touches (the reviewers
        refuse more than one), as Reviewer/app/main.py's evidence_goal does."""
        if not goal_handbooks:
            return None
        changed, deleted = workspace.changes(base)
        goals = sorted({path.split("/")[1] for path in changed + deleted
                        if path.startswith("Goals/") and path.count("/") >= 2 and may_change(path)})
        return goals[0] if len(goals) == 1 else None

    def local_check(change: str, indent: str = "") -> dict:
        """The round's first full review, or a review-check of that review's points."""
        # The handbooks the reviewers will use for the change as it now stands: with the Evidence
        # handbook when it cleans up a goal's evidence. A check of a full review against other
        # handbooks wouldn't cover every page, so then the review is full again.
        reviewer.handbooks = goal_handbooks if goal_handbooks and cleaned_goal() else task_handbooks
        if reviews["full"] is not None and reviews["full_handbooks"] != sorted(reviewer.handbooks):
            reviews["full"] = None
        if reviews["full"] is not None:
            log(f"{indent}Checking the points of the full review (under a minute).")
            return reviewer.check(change, reviews["full"])
        log(f"{indent}Reviewing the change as the reviewers will: every handbook page (a few minutes).")
        result = reviewer.run(change)
        # Later reviews check this one's points, so it must have scored every page, and its
        # security check must have passed (a review-check doesn't run it again).
        if not result["error"] and result["security"].get("decision") == "pass" \
                and all(isinstance(page, dict) for page in result["pages"].values()):
            reviews["full"], reviews["full_handbooks"] = result, sorted(reviewer.handbooks)
        return result

    def described(title: str, description: str) -> str:
        """The change as the reviewers' AI checks read it: what would be uploaded, with this message."""
        changed, deleted = workspace.changes(base)
        files = sorted(path for path in changed + deleted if may_change(path))
        return local_review.ai.describe_change(
            task, task_id, commit_message(title, description), files,
            workspace.diff(base, reviewer_cfg["ai"]["diff_context_lines"], files),
            goal=goal[1] if goal else (workspace.committed_file(main_rev, f"Goals/{g}/Goal.md")
                                       if (g := cleaned_goal()) else None),
            direction=direction[1] if direction else None, paper=paper[1] if paper else None)

    def review(title: str, description: str) -> str:
        if reviews["rounds"] >= reviews["max"]:
            return (f"You have used all {reviews['max']} reviews. Submit now, saying in the description what "
                    "the last review asked for that is still left. The writer reviews the final change once "
                    "more and uploads it only if that passes.")
        reviews["rounds"] += 1
        change = described(title, description)
        result = local_check(change, "  ")
        reviews["passed"] = local_review.fingerprint(change) if result["passed"] else None
        text = local_review.report(result)
        log(f"  Review {reviews['rounds']} of {reviews['max']}: {text.splitlines()[0]}")
        return f"Review {reviews['rounds']} of {reviews['max']}.\n{text}"

    ctx = Context(workspace=workspace, sandbox=sandbox, may_change=may_change, check=check,
                  can_update_dependencies=may_change("lake-manifest.json"),
                  output_characters=cfg["agent"]["output_characters"], log=log, review=review)
    # 4-6. The agent works, then the reviewers' checks run on what it made: CI, then the AI review. Until
    #      both pass, the agent carries on with what they said, on the same work. It stops only if it
    #      makes no progress for a few attempts in a row, rather than use up your Claude usage.
    attempt, best, stalled = 0, None, 0
    current_prompt, current_feedback = task_prompt, feedback
    stall_limit = cfg.get("review", {}).get("stall_limit", 3)
    while True:
        attempt += 1
        system = system_prompt(task_id, task, current_prompt, goal, direction, directions, handbooks, paper,
                               current_feedback, scratchpad)
        ctx.submission = None
        reviews["rounds"] = 0
        log(f"Starting the agent on task `{task_id}`.\n" if attempt == 1 else
            f"\nAttempt {attempt}: the agent carries on with the same change, fixing what the checks found.\n")
        submission = agents.backend(agent).run(cfg, system, args.note, ctx, make_tools(ctx), document)
        if submission is None:
            log("\nThe agent stopped without submitting a change. Nothing was uploaded.")
            return 1

        # What changed, limited to what the task may change.
        changed, deleted = workspace.changes(base)
        outside = [path for path in changed + deleted if not may_change(path)]
        files = [path for path in changed + deleted if may_change(path)]
        if outside:
            log("\nThese files changed but the task may not change them, so they are left out:\n  "
                + "\n  ".join(outside))
        if not files or (revision and workspace.changes(head) == ([], [])):
            log(f"\nThe agent made no change it may upload.\n\n{submission['description']}")
            return 1

        # The reviewers' CI, then their AI checks. As on the reviewers, every handbook page must score 5
        # and the security check must pass.
        log("\nRunning the reviewers' CI checks on the change.")
        report = check()
        log(report)
        if not report.startswith("All checks passed"):
            what, distance, findings, still = "CI", 10_000, report, "the CI checks fail"
        else:
            final = described(submission["title"], submission["description"])
            if reviews["passed"] == local_review.fingerprint(final):
                log("\nThe agent's last review was of exactly this change, and it passed.")
                break
            log("")
            result = local_check(final)
            findings = local_review.report(result)
            log(findings)
            if result["passed"]:
                break
            what, distance, still = "the review", local_review.distance(result), local_review.shortfall(result)

        if best is None or distance < best:
            best, stalled = distance, 0
        else:
            stalled += 1
        if stalled >= stall_limit:
            # Upload what there is, so the work isn't lost: the reviewers review it, a writer can revise it
            # (it counts toward the change's revisions), and a person can pick it up.
            log(f"\n{stall_limit} attempts in a row haven't brought the change closer to passing, so the writer "
                f"stops working on it and uploads it as it stands, so the work isn't lost. Still to do: {still}.")
            break
        log(f"\nThe change doesn't pass {what} yet, so the agent carries on with what it found.")
        current_prompt = task_prompt + "\n\n" + CARRY_ON
        current_feedback = (f"Your change doesn't pass {what} yet. What it found:\n\n{findings}"
                            + (f"\n\nThe earlier review on Gerrit that this revision started from:\n\n{feedback}"
                               if feedback else ""))

    # Nothing about the writer's own checks goes into the commit message: the reviewers judge the
    # change afresh, and may well find it passes.
    message = commit_message(submission["title"], submission["description"])
    log(f"\n{'=' * 72}\n{message}\n{'=' * 72}\nFiles:\n  " + "\n  ".join(files))
    if args.no_upload:
        log(f"\nNot uploaded (--no-upload). The change is in {workspace.root}.")
        return 0
    if not yes:
        answer = input(f"\nUpload this change to {core['url']} as {env['GERRIT_USER']}? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            log(f"Not uploaded. The change is in {workspace.root}.")
            return 0

    # 7. Upload for review: a new change, or a new patch set of the change being revised.
    if revision:
        workspace.amend(files, message, env["GIT_NAME"], env["GIT_EMAIL"])
    else:
        workspace.commit(files, message, env["GIT_NAME"], env["GIT_EMAIL"])
    try:
        output = workspace.push(project_url, env["GERRIT_USER"], SECRETS / "gerrit-http-password", core["branch"])
    except RuntimeError as error:
        log(f"\n{error}\nThe change is in {workspace.root}.")
        return 1
    log("\nUploaded for review." if not revision else
        f"\nUploaded as a new patch set of change {revision['_number']}, for review.")
    for line in output.splitlines():
        if "http" in line:
            log(line.removeprefix("remote:").strip())
    return 0


# ------------------------------------------------------------ work and doctor

def relaunch() -> None:
    """Start the next round through the physlib-frontier command, which updates this code first."""
    launcher = os.environ.get("PHYSLIB_FRONTIER_LAUNCHER")
    if launcher and os.path.isfile(launcher) and os.access(launcher, os.X_OK):
        os.execv(launcher, [launcher, *sys.argv[1:]])


def work(args, cfg: dict, reviewer_cfg: dict, tasks: dict, project_url: str) -> int:
    """Choose a useful task, make the change, check it and upload it; with --loop, keep going."""
    task_id = args.work_task or "auto"
    if task_id != "auto":
        resolve_task(tasks, task_id, args)
    try:
        while True:
            try:
                code = run_round(args, task_id, True, cfg, reviewer_cfg, tasks, project_url)
            except UsageLimit as limit:
                if not args.loop:
                    log(f"\nYour Claude usage limit is reached ({limit}). Try again later.")
                    return 75
                wait = max(600.0, limit.resets_at - time.time() + 120) if limit.resets_at else 1800.0
                code = None
                log(f"\nYour Claude usage limit is reached. Waiting until "
                    f"{time.strftime('%H:%M', time.localtime(time.time() + wait))}, then carrying on.")
            except AgentError as error:
                if not args.loop:
                    raise SystemExit(str(error)) from None
                code, wait = 1, 600.0
                log(f"\n{error}")
            if not args.loop:
                return code
            if code is not None:
                wait = 60.0 if code == 0 else 300.0
            log(f"\nNext round in {max(1, round(wait / 60))} minute(s). Press Ctrl-C to stop.")
            time.sleep(wait)
            relaunch()   # returns only when not started through physlib-frontier
    except KeyboardInterrupt:
        log("\nStopped.")
        return 0


def doctor(cfg: dict, asked_agent: str | None) -> int:
    """Check everything the writer needs, and say how to fix what's missing."""
    import base64 as b64
    import subprocess
    import urllib.error
    import urllib.request

    problems = 0

    def report(ok: bool, what: str, fix: str = "") -> None:
        nonlocal problems
        problems += 0 if ok else 1
        log(f"  {'ok  ' if ok else 'FIX '} {what}" + (f"\n        {fix}" if fix and not ok else ""))

    log("Checking the writer:")
    home = os.environ.get("PHYSLIB_FRONTIER_HOME")
    head = subprocess.run(["git", "-C", str(META), "log", "-1", "--format=%h %cs %s"], capture_output=True,
                          text=True).stdout.strip()
    log(f"  code {head}" + (f"  (kept up to date in {home})" if home else ""))
    docker = subprocess.run(["docker", "info"], capture_output=True)
    report(docker.returncode == 0, "Docker is running", "Start Docker (Docker Desktop on macOS and Windows).")
    if docker.returncode == 0:
        image = subprocess.run(["docker", "image", "inspect", cfg["sandbox"]["image"]], capture_output=True)
        report(image.returncode == 0, "the sandbox image is built", "Run ./Writer/setup to build it.")
    env = read_settings()
    password = SECRETS / "gerrit-http-password"
    if env.get("GERRIT_USER") and password.is_file():
        token = b64.b64encode(f"{env['GERRIT_USER']}:{password.read_text().strip()}".encode()).decode()
        url = cfg["core"]["url"].rstrip("/") + "/a/accounts/self"
        try:
            urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": f"Basic {token}"}),
                                   timeout=30)
            report(True, f"signed in to {cfg['core']['url']} as {env['GERRIT_USER']}")
        except urllib.error.HTTPError as error:
            report(False, f"Gerrit refused {env['GERRIT_USER']} (HTTP {error.code})",
                   "Make a new HTTP password and run ./Writer/setup --replace gerrit-http-password.")
        except OSError as error:
            report(False, f"can't reach {cfg['core']['url']} ({error})")
    else:
        report(False, "your Gerrit account", "Run ./Writer/setup (physlib-frontier asks on first use).")
    status = agents.backend("claude").login_status()
    if status is None:
        log("  --   Claude Code isn't installed (needed for your Claude subscription): https://claude.com/claude-code")
    elif status.get("loggedIn"):
        log(f"  ok   Claude Code is signed in ({status.get('authMethod')}"
            + (f", {status['email']}" if status.get("email") else "") + ")")
    else:
        log("  --   Claude Code isn't signed in: run `claude auth login`")
    has_key = (SECRETS / "anthropic-api-key").is_file()
    log(f"  {'ok  ' if has_key else '--  '} {'an' if has_key else 'no'} Anthropic API key stored"
        + ("" if has_key else " (only needed with --agent api)"))
    for name in ("ollama", "openai", "opencode"):
        problem = agents.backend(name).problem(cfg)
        log(f"  {'--  ' if problem else 'ok  '} --agent {name}: "
            + (problem if problem else agents.backend(name).label(cfg)))
    try:
        log(f"Agent: {choose_agent(asked_agent, cfg)}.")
    except SystemExit as error:
        report(False, "an agent to run", str(error))
    log("Everything's ready." if not problems else f"{problems} thing(s) to fix.")
    return 0 if not problems else 1


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
