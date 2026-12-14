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
more often. The agent is never shown votes, and sees a comment only once a
maintainer has sent it to the goal's Discussion.md in the repository.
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

import claude_code
import handbook
from agent import Context, make_tools, run_agent, system_prompt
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
    """claude (Claude Code, your subscription) or api (your API key)."""
    agent = asked or cfg["agent"].get("backend", "auto")
    if agent == "auto":
        status = claude_code.login_status()
        if status and status.get("loggedIn"):
            return "claude"
        if (SECRETS / "anthropic-api-key").is_file():
            return "api"
        if status is None:
            raise SystemExit("Install Claude Code (https://claude.com/claude-code) and sign in with "
                             "`claude auth login` to use your Claude subscription, or store an API key "
                             "with ./Writer/setup --api.")
        raise SystemExit("Claude Code isn't signed in. Run `claude auth login`, or store an API key with "
                         "./Writer/setup --api.")
    if agent not in ("claude", "api"):
        raise SystemExit(f"Unknown agent `{agent}`: use claude or api.")
    return agent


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
    parser.add_argument("--agent", choices=["claude", "api"], help="claude (your subscription) or api (API key)")
    parser.add_argument("--change", type=int, help="with work: revise this change, after its review")
    parser.add_argument("--goal", help="a goal's ID (default: an open goal at random)")
    parser.add_argument("--direction", help="a direction's ID (default: one at random)")
    parser.add_argument("--paper", help="a paper's folder in Papers/, its arXiv ID (default: one at random)")
    parser.add_argument("--note", default="")
    parser.add_argument("--no-upload", action="store_true")
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()

    cfg = load_toml(WRITER / "writer.toml")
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
    log(f"Agent: {'Claude Code, on your Claude subscription' if agent == 'claude' else 'your Anthropic API key'}.")
    goal = direction = paper = None
    document = None
    votes = arena_votes(cfg) if works_on and not (args.goal or args.direction or args.paper) else {}
    if works_on == "goal":
        found = goals_in(workspace, main_rev)
        goal_id = args.goal or choose([g for g, (_, solved) in found.items() if not solved], "open goal", "goal", votes)
        if goal_id not in found:
            raise SystemExit(f"There is no goal `{goal_id}` (no Goals/{goal_id}/Goal.md). See ./Writer/write goals.")
        goal = (goal_id, workspace.committed_file(main_rev, f"Goals/{goal_id}/Goal.md"))
        # Comments on the goal that a maintainer sent from PhyslibArena, through the Core like the goal itself.
        discussion = workspace.committed_file(main_rev, f"Goals/{goal_id}/Discussion.md")
        if discussion:
            goal = (goal_id, f"{goal[1].rstrip()}\n\n{discussion.strip()}\n")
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
        workspace.prepare_ci_input(base, DATA / "ci-input")
        passed, report = ci_report(sandbox.run_ci(reviewer_cfg["ci"]["build_command"], DATA / "ci-input"))
        return ("All checks passed.\n\n" if passed else "Some checks failed.\n\n") + report

    # 3. The agent.
    prompt_path = (WRITER / task.get("prompt", "")).resolve() if task.get("prompt") else None
    task_prompt = prompt_path.read_text() if prompt_path and prompt_path.is_file() else ""
    if task.get("prompt") and not task_prompt:
        log(f"Note: the task's prompt file {task['prompt']} doesn't exist; using its description only.")
    if revision:
        task_prompt += "\n\n" + (WRITER / "Tasks" / "Revise" / "Prompt.md").read_text()
    system = system_prompt(task_id, task, task_prompt, goal, direction, directions,
                           handbook.for_task(reviewer_cfg["code_review"], DATA, works_on, log), paper, feedback)
    ctx = Context(workspace=workspace, sandbox=sandbox, may_change=may_change, check=check,
                  can_update_dependencies=may_change("lake-manifest.json"),
                  output_characters=cfg["agent"]["output_characters"], log=log)
    log(f"Starting the agent on task `{task_id}`.\n")
    if agent == "claude":
        submission = claude_code.run_agent(cfg, system, args.note, ctx, make_tools(ctx), document)
    else:
        submission = run_agent((SECRETS / "anthropic-api-key").read_text().strip(), cfg, system, args.note, ctx,
                               (document[0], base64.standard_b64encode(document[1]).decode()) if document else None)
    if submission is None:
        log("\nThe agent stopped without submitting a change. Nothing was uploaded.")
        return 1

    # 4. What changed, limited to what the task may change.
    changed, deleted = workspace.changes(base)
    outside = [path for path in changed + deleted if not may_change(path)]
    files = [path for path in changed + deleted if may_change(path)]
    if outside:
        log("\nThese files changed but the task may not change them, so they are left out:\n  "
            + "\n  ".join(outside))
    if not files or (revision and workspace.changes(head) == ([], [])):
        log(f"\nThe agent made no change it may upload.\n\n{submission['description']}")
        return 1

    # 5. The reviewers' checks, one last time.
    log("\nRunning the reviewers' CI checks on the final change.")
    report = check()
    log(report)
    if not report.startswith("All checks passed"):
        log(f"\nThe change doesn't pass CI, so it wasn't uploaded. It's in {workspace.root}.")
        return 1

    message = f"{submission['title']}\n\n{submission['description']}\n\nTask: {task_id}"
    if goal:
        message += f"\nGoal: {goal[0]}"
    if direction:
        message += f"\nDirection: {direction[0]}"
    if paper:
        message += f"\nPaper: {paper[0]}"
    if revision:   # the same Change-Id, so Gerrit takes it as a new patch set of the same change
        message += f"\nChange-Id: {revision['change_id']}"
    log(f"\n{'=' * 72}\n{message}\n{'=' * 72}\nFiles:\n  " + "\n  ".join(files))
    if args.no_upload:
        log(f"\nNot uploaded (--no-upload). The change is in {workspace.root}.")
        return 0
    if not yes:
        answer = input(f"\nUpload this change to {core['url']} as {env['GERRIT_USER']}? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            log(f"Not uploaded. The change is in {workspace.root}.")
            return 0

    # 6. Upload for review: a new change, or a new patch set of the change being revised.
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
            except claude_code.UsageLimit as limit:
                if not args.loop:
                    log(f"\nYour Claude usage limit is reached ({limit}). Try again later.")
                    return 75
                wait = max(600.0, limit.resets_at - time.time() + 120) if limit.resets_at else 1800.0
                code = None
                log(f"\nYour Claude usage limit is reached. Waiting until "
                    f"{time.strftime('%H:%M', time.localtime(time.time() + wait))}, then carrying on.")
            except claude_code.ClaudeCodeError as error:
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
    status = claude_code.login_status()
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
    try:
        log(f"Agent: {choose_agent(asked_agent, cfg)}.")
    except SystemExit as error:
        report(False, "an agent to run", str(error))
    log("Everything's ready." if not problems else f"{problems} thing(s) to fix.")
    return 0 if not problems else 1


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
