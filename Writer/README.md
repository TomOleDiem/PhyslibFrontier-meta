# The writer

The writer runs an AI agent on your own computer to make changes to PhyslibFrontier, for the tasks in [`tasks.toml`](tasks.toml). It checks each change the same way the reviewer servers will, then uploads it to the Core server for review with your own account. It runs on your **Claude subscription**, through Claude Code, or on an Anthropic API key if you prefer.

## Put your Claude subscription to work, in two lines

```sh
uv tool install git+https://github.com/physlib-community/PhyslibFrontier-meta#subdirectory=Writer
physlib-frontier work --loop
```

`work` first looks for a change the reviewers sent back (your own, then other people's that have had no activity for 3 days) and revises it using their feedback, uploading the fix as a new version of the same change; a change is revised at most 3 times, then left for a person. Otherwise it chooses a useful task (an open goal, a paper to link, a direction to apply, or a tidy-up), makes the change, checks it and uploads it. `--loop` keeps going, one change after another, until you press Ctrl-C. When your subscription's usage limit is reached, it waits until it resets and carries on. Leave out `--loop` to make just one change.

**You need:**
- [uv](https://docs.astral.sh/uv/getting-started/installation/), git, and Docker running (Docker Desktop on macOS and Windows).
- [Claude Code](https://claude.com/claude-code), signed in to your Claude subscription: `claude auth login`.
- An account on the Core server: sign in at https://frontier.physlib.io/ with GitHub, then make a token under **Settings → HTTP Credentials**: the form suggests a name (`writer`) and a lifetime (180 days), so just click **Generate** and copy it. The first run asks for your username and that token, then builds the sandbox (a few minutes, once).

**It keeps itself up to date.** `physlib-frontier` is only a launcher: it keeps a clone of this repository in `~/.physlib-frontier` and brings it up to date from `main` before every run and every round of `--loop`, the same way the Core, Arena and reviewer servers update themselves. So the writer, its tasks and the reviewers' rules it works to are always the latest. Updates are fast-forward only: if you edit files in the clone, or `main` is rewritten, it says so and changes nothing.

```sh
physlib-frontier doctor     # check that everything is in place
physlib-frontier update     # update now and say what changed
physlib-frontier setup      # change your account (setup --api stores an API key instead)
```

## Running it from a clone

Everything above also works from a clone of this repository, without uv:

```sh
./Writer/setup              # once
./Writer/write work --loop  # or: ./Writer/write work, for one change
./Writer/write list         # the tasks
./Writer/write clean-up     # one change for a given task, uploaded after you agree
```

A clone doesn't update itself; `git pull` it yourself.

| File | What it is |
| --- | --- |
| [`tasks.toml`](tasks.toml) | The tasks, and the files each may change. |
| [`writer.toml`](writer.toml) | Settings: the Core server, the model, who runs the agent, sandbox limits. |
| [`setup`](setup) | Asks for your account (and an API key with `--api`), checks it, and builds the sandbox. |
| [`write`](write) | Runs the writer. |
| [`writer/`](writer) | The writer's code. [`claude_code.py`](writer/claude_code.py) runs the agent with Claude Code. |
| [`pyproject.toml`](pyproject.toml), [`physlib_frontier/`](physlib_frontier) | The `physlib-frontier` launcher that uv installs: it updates the clone and runs `write`. |

## What a run does

1. **Fetches the latest code** from the Core server into `Writer/.data/workspace`, replacing whatever the last run left there.
2. **Downloads the toolchain and dependencies**, with Mathlib's and Physlib's prebuilt files, so nothing of either is compiled (the same step as the reviewers'; a few minutes, once for each version). This step has network access, so it only ever sees `lean-toolchain`, `lakefile.toml` and `lake-manifest.json`, and only when they name sources the reviewers allow.
3. **Runs the agent**, with Claude Code on your subscription or with your API key (`--agent claude` or `--agent api`; by default Claude Code when it's signed in). It gets the task, the review handbooks its change will be scored against (the Code handbook, plus the task's own handbook for a goal, direction or paper), the project's general directions from `Directions/`, and the goal, direction or paper it works on (for a paper, also the paper's PDF). It reads and edits files, runs commands such as `lake build`, and runs the reviewers' CI with its `check` tool until everything passes. Then it submits a title and description.
4. **Keeps only the files the task may change.** Anything else the agent changed is left out, and the writer tells you.
5. **Runs the reviewers' CI one last time**: the build, with no warnings allowed, and every script in [`Reviewer/CI-scripts`](../Reviewer/CI-scripts). If anything fails, nothing is uploaded.
6. **Uploads it**, after showing you the commit and asking, except with `work`, which uploads without asking: the reviewers check every change before it can merge. The commit message ends with `Task: <id>` (and `Goal: <id>`, `Direction: <id>` or `Paper: <id>` for those tasks), which the reviewers use to find the task, and a `Change-Id` for Gerrit. It's uploaded to `refs/for/main`, and the writer prints the link to the change.

Options: `--note "..."` gives the agent extra directions, `--no-upload` stops before uploading, `--yes` uploads without asking, and with `work`, `--task <id>` picks the task instead of letting the writer choose (`--task revise` only revises), and `--change <number>` revises that change.

To work on a goal, apply a direction or link a paper, name one by its ID, or leave it out to have one chosen at random, where each net upvote on PhyslibArena counts as one more chance:

```sh
./Writer/write goals                     # list the goals; open ones first
./Writer/write goal                      # an open goal, chosen at random
./Writer/write goal --goal energy-levels-of-the-quantum-harmonic-oscillator

./Writer/write directions                # list the directions
./Writer/write direction                 # a direction, chosen at random
./Writer/write direction --direction prefer-si-units

./Writer/write papers                    # list the papers; least linked first
./Writer/write paper                     # a paper, chosen at random
./Writer/write paper --paper quant-ph_0302092
```

A goal is open until it has `Evidence/Solution.lean`. A paper is named by its arXiv ID, with `/` in an old-style ID written as `_`. The commit names what was worked on (`Goal: <id>`, `Direction: <id>` or `Paper: <id>`), and the reviewers score the change against that task's handbook as well as the Code handbook.

Goals, directions and papers come only from the repository on the Core server: `Goals/<id>/Goal.md`, `Directions/*.md` and `Papers/<arXiv id>/_defaults.json`, added there when a maintainer approves them on PhyslibArena. From the Arena the writer reads only the vote totals (`/api/votes`, set in `writer.toml`), to weight which entry it chooses; the agent is never shown votes, and if the Arena can't be reached the choice is even. A comment reaches the agent only when a maintainer sends it from the Arena: it is then added to `Goals/<id>/Discussion.md` by a change on the Core, and given to the agent after the goal's text. For a goal, the agent may only change the library and the goal's evidence: `Goals/<id>/Evidence/Basic.md`, `Challenge.lean` and `Solution.lean`. It can never change the goal's `Goal.md`. For a paper, it may only change the library and the paper's `links.jsonl`, never its `_defaults.json`. The writer downloads the paper's PDF from arxiv.org (the version in `_defaults.json`) and gives it to the agent, since the agent's sandbox has no network.

## How your computer is protected

The agent writes Lean code, and building Lean code runs it, so everything the agent runs is sandboxed:

- **Commands run in a container**, using the same image as the reviewers' sandbox: no network, a read-only system, all privileges dropped, and limits on CPU, memory and processes. Only the project folder is mounted. Your files, your secrets and the rest of your computer aren't there.
- **gVisor** is used when Docker has it (Linux). On macOS and Windows, Docker runs every container inside a virtual machine, which is a wall of its own.
- **The agent's loop runs outside the sandbox**, and so do your Claude login or API key; nothing in the sandbox can read them. The tools that read and edit files run outside too, but only inside the project folder: they refuse any path that leads out of it, including through a symlink, and edits to files the task may not change.
- **With Claude Code, the writer's tools are its only tools.** Claude Code gets none of its own tools for running commands or editing files, and runs in an empty folder of its own, not in the project. The writer serves it its tools over MCP on a local port that only accepts requests carrying a random token, so every command still goes to the sandbox and every edit through the same checks. For a paper, it may read that one PDF and no other file. Your own Claude Code settings, hooks and plugins aren't loaded.
- **git never trusts the project folder.** Code in the sandbox can write to the project folder, so git's own folder is kept outside it (`Writer/.data/git`), hooks are turned off, and any `.git` planted in the project folder is deleted at the next run.
- **Your Gerrit password** reaches git through a helper script that reads the file, never on a command line. Nothing is uploaded until you agree.

Your settings are in `Writer/.env`, and your secrets in `Writer/secrets/`, readable only by you. Both are gitignored.

## Setting up

You need Docker (Docker Desktop on macOS and Windows), git, curl and Python 3.11 or later. On Windows, run the writer inside WSL.

1. **Sign in** to the Core server with GitHub, and generate an HTTP password under Settings → HTTP Credentials.
2. **Get an Anthropic API key.** The agent's usage is billed to it, so set a spend limit.
3. **Run `./Writer/setup`.** It asks for your Gerrit username, the name and email for your commits, the HTTP password and the API key, and checks that they work. Use an email registered on your Gerrit account, or Gerrit will refuse the upload. Then it installs the writer's Python packages in `Writer/.venv` and builds the sandbox.

Run it again at any time to check your setup. To change a secret, run `./Writer/setup --replace anthropic-api-key` or `--replace gerrit-http-password`.
