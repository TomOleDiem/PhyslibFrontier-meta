"""The Arena's link to the Core server (Gerrit).

Reading: the Arena keeps a shallow clone of the project's main branch and
shows what is merged there, which is exactly what the agents see:

    Goals/<id>/Goal.md                  an approved question
    Goals/<id>/Evidence/Basic.md        the writers' evidence, for physicists
    Goals/<id>/Evidence/Challenge.lean  the question stated in Lean
    Goals/<id>/Evidence/Solution.lean   its proof
    Directions/<id>.md                  an approved, general direction
    Papers/<arXiv id>/                  a paper, and links from its results to
                                        the library (see papers.py)

The clone is anonymous: code on the Core is public.

Writing: when a maintainer approves a submission, the Arena opens a change
adding its file, as the Arena's own Gerrit account, through Gerrit's REST
API. The reviewer servers then check it and merge it.
"""

from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import papers as paper_files

ITEM_ID = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?")
FILE_LIMIT = 200_000
REFRESH_SECONDS = 60
EVIDENCE_FILES = ("Basic.md", "Challenge.lean", "Solution.lean")


class CoreError(Exception):
    """The Core server couldn't be reached or refused a request."""


@dataclass
class Item:
    id: str
    title: str
    text: str
    url: str
    evidence: dict | None = None

    def public(self) -> dict:
        data = {"id": self.id, "title": self.title, "text": self.text, "url": self.url}
        if self.evidence is not None:
            data["evidence"] = self.evidence
        return data


def slug(title: str) -> str:
    """A file-name-safe id from a title: lowercase words joined by hyphens."""
    words = re.findall(r"[a-z0-9]+", title.lower())
    text = "-".join(words)[:56].strip("-")
    return text or "item"


def title_of(text: str, fallback: str) -> str:
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip() or fallback
    return fallback


def _read(path: Path) -> str | None:
    """A regular file's text, or None. Never follows a symlink."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > FILE_LIMIT:
        return None
    return path.read_text(encoding="utf-8", errors="replace")


class Core:
    def __init__(self, public_url: str, api_url: str, project: str, branch: str, checkout: Path,
                 user: str | None = None, password: str | None = None, clock=time.monotonic):
        self.public_url = public_url.rstrip("/") + "/"
        self.api_url = api_url.rstrip("/") + "/"
        self.project = project
        self.branch = branch
        self.checkout = checkout
        self.user = user
        self.password = password
        self.clock = clock
        self._lock = threading.Lock()
        self._fetched_at: float | None = None
        self._commit: str | None = None
        self.error: str | None = None

    # ------------------------------------------------------------ reading

    @property
    def can_write(self) -> bool:
        return bool(self.user and self.password)

    def _git(self, *args: str) -> str:
        result = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-C", str(self.checkout), *args],
                                capture_output=True, text=True, timeout=120,
                                env={"GIT_TERMINAL_PROMPT": "0", "PATH": "/usr/bin:/bin:/usr/local/bin",
                                     "HOME": str(self.checkout.parent)})
        if result.returncode:
            raise CoreError(f"git {args[0]} failed")
        return result.stdout

    def refresh(self, force: bool = False) -> None:
        """Fetch main from the Core, at most once a minute."""
        with self._lock:
            now = self.clock()
            if not force and self._fetched_at is not None and now - self._fetched_at < REFRESH_SECONDS:
                return
            self._fetched_at = now
            try:
                if not (self.checkout / ".git").is_dir():
                    shutil.rmtree(self.checkout, ignore_errors=True)
                    self.checkout.mkdir(parents=True)
                    self._git("init", "-q")
                url = self.api_url + urllib.parse.quote(self.project)
                self._git("fetch", "-q", "--depth", "1", "--no-tags", url, f"refs/heads/{self.branch}")
                self._git("checkout", "-q", "--force", "FETCH_HEAD")
                self._commit = self._git("rev-parse", "HEAD").strip()
                self.error = None
            except (CoreError, OSError, subprocess.TimeoutExpired):
                # Keep showing the last good copy.
                self.error = "The Core server couldn't be reached; showing the last copy."

    def _file_url(self, path: str) -> str:
        return (f"{self.public_url}plugins/gitiles/{urllib.parse.quote(self.project)}/+/"
                f"refs/heads/{self.branch}/{path}")

    def goals(self) -> list[Item]:
        self.refresh()
        items = []
        folder = self.checkout / "Goals"
        for path in sorted(folder.iterdir()) if folder.is_dir() and not folder.is_symlink() else []:
            text = _read(path / "Goal.md")
            if not ITEM_ID.fullmatch(path.name) or text is None:
                continue
            evidence = {name: (path / "Evidence" / name).is_file() for name in EVIDENCE_FILES}
            items.append(Item(path.name, title_of(text, path.name), text, self._file_url(f"Goals/{path.name}"),
                              evidence))
        return items

    def goal_discussion(self, goal_id: str) -> str | None:
        """A goal's Discussion.md: the comments maintainers sent from the Arena for the agents to read."""
        return _read(self.checkout / "Goals" / goal_id / "Discussion.md")

    def directions(self) -> list[Item]:
        self.refresh()
        items = []
        folder = self.checkout / "Directions"
        for path in sorted(folder.glob("*.md")) if folder.is_dir() and not folder.is_symlink() else []:
            text = _read(path)
            if not ITEM_ID.fullmatch(path.stem) or text is None:
                continue
            items.append(Item(path.stem, title_of(text, path.stem), text, self._file_url(f"Directions/{path.name}")))
        return items

    def goal_evidence(self, goal_id: str) -> dict[str, str]:
        """The evidence files of one goal, for its page."""
        if not ITEM_ID.fullmatch(goal_id):
            raise KeyError(goal_id)
        self.refresh()
        folder = self.checkout / "Goals" / goal_id / "Evidence"
        return {name: text for name in EVIDENCE_FILES if (text := _read(folder / name)) is not None}

    def _paper_folders(self) -> list[Path]:
        folder = self.checkout / "Papers"
        if not folder.is_dir() or folder.is_symlink():
            return []
        return [p for p in sorted(folder.iterdir())
                if p.is_dir() and not p.is_symlink() and paper_files.PAPER_ID.fullmatch(p.name)]

    def papers(self) -> list[dict]:
        """Every paper, with how many of its results are linked, and how."""
        self.refresh()
        listed = []
        for folder in self._paper_folders():
            defaults, annotations, problems = paper_files.read_paper(folder)
            summary = paper_files.paper_summary(folder.name, defaults)
            relations: dict[str, int] = {}
            for annotation in annotations:
                relation = annotation.get("relation") if isinstance(annotation.get("relation"), str) else "unlinked"
                if not annotation.get("object"):
                    relation = "unlinked"
                relations[relation] = relations.get(relation, 0) + 1
            listed.append({**summary, "links": len(annotations), "relations": relations, "problems": len(problems),
                           "url": self._file_url(f"Papers/{folder.name}")})
        return sorted(listed, key=lambda p: p["arxiv"], reverse=True)

    def paper(self, folder_id: str) -> dict | None:
        """One paper, with every link shaped for its page."""
        if not paper_files.PAPER_ID.fullmatch(folder_id):
            return None
        self.refresh()
        folder = self.checkout / "Papers" / folder_id
        if folder.is_symlink() or not folder.is_dir():
            return None
        defaults, annotations, problems = paper_files.read_paper(folder)
        links = [paper_files.link_view(a, self.public_url, self.project, self.branch) for a in annotations]
        return {**paper_files.paper_summary(folder_id, defaults), "links": links, "problems": problems,
                "url": self._file_url(f"Papers/{folder_id}")}

    def has_paper(self, arxiv: str) -> bool:
        self.refresh()
        return (self.checkout / "Papers" / paper_files.folder_name(arxiv)).is_dir()

    def taken_ids(self) -> set[str]:
        return {item.id for item in self.goals()} | {item.id for item in self.directions()}

    # ------------------------------------------------------------ writing

    def _rest(self, method: str, path: str, body: bytes | dict | None = None,
              content_type: str = "application/json") -> object:
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        request = urllib.request.Request(self.api_url + "a/" + path, data=data, method=method)
        token = base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        request.add_header("Authorization", f"Basic {token}")
        if data is not None:
            request.add_header("Content-Type", content_type)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                text = response.read().decode()
        except urllib.error.HTTPError as error:
            raise CoreError(f"The Core server refused the change (HTTP {error.code}).") from None
        except (urllib.error.URLError, OSError):
            raise CoreError("The Core server couldn't be reached.") from None
        text = text.removeprefix(")]}'")
        return json.loads(text) if text.strip() else None

    def open_change(self, path: str, content: str, subject: str, footer: str) -> str:
        """Open a change adding one file, and return its link.

        The change starts as work in progress, so reviewers don't pick up its
        empty first version, and is marked ready once the file is in it.
        """
        if not self.can_write:
            raise CoreError("The Arena has no Gerrit account set up, so it can't open changes.")
        change = self._rest("POST", "changes/", {"project": self.project, "branch": self.branch,
                                                 "subject": subject, "work_in_progress": True})
        change_id = urllib.parse.quote(f"{self.project}~{change['_number']}", safe="")
        self._rest("PUT", f"changes/{change_id}/edit/{urllib.parse.quote(path, safe='')}",
                   content.encode("utf-8"), "application/octet-stream")
        message = f"{subject}\n\n{footer}\nChange-Id: {change['change_id']}\n"
        self._rest("PUT", f"changes/{change_id}/edit:message", {"message": message})
        self._rest("POST", f"changes/{change_id}/edit:publish", {"notify": "NONE"})
        self._rest("POST", f"changes/{change_id}/ready", {})
        return f"{self.public_url}c/{urllib.parse.quote(self.project)}/+/{change['_number']}"
