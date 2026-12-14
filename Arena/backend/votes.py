"""Votes and comments on goals, directions and papers.

A signed-in person can vote an entry up or down once, and take the vote back, and can
comment on it. Both are shown on the Arena only; neither is written to PhyslibFrontier, so
writers and reviewers never read them.
"""

from __future__ import annotations

import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

KINDS = ("goal", "direction", "paper")

SCHEMA = """
CREATE TABLE IF NOT EXISTS votes (
    item TEXT NOT NULL,
    voter TEXT NOT NULL,
    value INTEGER NOT NULL CHECK (value IN (-1, 1)),
    created_at REAL NOT NULL,
    PRIMARY KEY (item, voter)
);

CREATE TABLE IF NOT EXISTS comments (
    id TEXT PRIMARY KEY,
    item TEXT NOT NULL,
    author TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS comments_item ON comments (item, created_at);

-- Comments a maintainer sent to the agents: the change on the Core that adds each to its goal's Discussion.md.
CREATE TABLE IF NOT EXISTS sent_comments (
    comment TEXT PRIMARY KEY,
    maintainer TEXT NOT NULL,
    change_url TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS folders (
    item TEXT NOT NULL,
    folder TEXT NOT NULL,
    PRIMARY KEY (item, folder)
);
"""

# The Physlib areas an entry can be filed under: the twelve on physlib.io's home page, by its names.
FOLDERS = ("classical mechanics", "electromagnetism", "relativity", "quantum mechanics", "quantum field theory",
           "particle physics", "statistical mechanics", "thermodynamics", "condensed matter", "quantum information",
           "cosmology", "classical field theory")

COMMENT_LIMIT = 2000


class Votes:
    def __init__(self, database: Path, clock=time.time):
        self.database = database
        self.clock = clock
        with closing(self._connect()) as conn, conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.database, timeout=10)

    def set(self, item: str, voter: str, value: int) -> int:
        """Record one person's vote (1 up, -1 down, 0 none), and return the entry's new score."""
        with closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM votes WHERE item = ? AND voter = ?", (item, voter))
            if value:
                conn.execute("INSERT INTO votes VALUES (?, ?, ?, ?)", (item, voter, value, self.clock()))
            return conn.execute("SELECT COALESCE(SUM(value), 0) FROM votes WHERE item = ?", (item,)).fetchone()[0]

    def scores(self) -> dict[str, int]:
        with closing(self._connect()) as conn:
            return dict(conn.execute("SELECT item, SUM(value) FROM votes GROUP BY item"))

    def by_voter(self, voter: str) -> dict[str, int]:
        with closing(self._connect()) as conn:
            return dict(conn.execute("SELECT item, value FROM votes WHERE voter = ?", (voter,)))

    # ------------------------------------------------------------ comments

    def comment(self, item: str, author: str, text: object) -> dict:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Write a comment first.")
        text = text.strip()
        if len(text) > COMMENT_LIMIT:
            raise ValueError(f"A comment can be at most {COMMENT_LIMIT} characters.")
        row = {"id": secrets.token_hex(8), "item": item, "author": author, "text": text, "created_at": self.clock()}
        with closing(self._connect()) as conn, conn:
            conn.execute("INSERT INTO comments VALUES (:id, :item, :author, :text, :created_at)", row)
        return {**row, "sent": None}

    def comments(self, item: str) -> list[dict]:
        """An entry's comments, each with the change that sent it to the agents, if a maintainer did."""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT c.id, c.item, c.author, c.text, c.created_at, s.change_url FROM comments c "
                                "LEFT JOIN sent_comments s ON s.comment = c.id WHERE c.item = ? "
                                "ORDER BY c.created_at", (item,))
            return [dict(zip(("id", "item", "author", "text", "created_at", "sent"), row)) for row in rows]

    def comment_by_id(self, comment_id: object) -> dict:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT c.id, c.item, c.author, c.text, c.created_at, s.change_url FROM comments c "
                               "LEFT JOIN sent_comments s ON s.comment = c.id WHERE c.id = ?", (comment_id,)).fetchone()
        if row is None:
            raise ValueError("No such comment.")
        return dict(zip(("id", "item", "author", "text", "created_at", "sent"), row))

    def mark_sent(self, comment_id: str, maintainer: str, change_url: str) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute("INSERT INTO sent_comments VALUES (?, ?, ?, ?)", (comment_id, maintainer, change_url, self.clock()))

    def folders(self) -> dict[str, list[str]]:
        """The Physlib folders each entry is filed under."""
        found: dict[str, list[str]] = {}
        with closing(self._connect()) as conn:
            for item, folder in conn.execute("SELECT item, folder FROM folders ORDER BY item, folder"):
                found.setdefault(item, []).append(folder)
        return found

    def set_folders(self, item: str, folders: object) -> list[str]:
        """A maintainer files an entry under Physlib folders, replacing the ones it had."""
        if not isinstance(folders, list) or any(folder not in FOLDERS for folder in folders):
            raise ValueError("Choose from the Physlib folders.")
        chosen = sorted(set(folders))
        with closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM folders WHERE item = ?", (item,))
            conn.executemany("INSERT INTO folders (item, folder) VALUES (?, ?)", [(item, folder) for folder in chosen])
        return chosen

    def comment_counts(self) -> dict[str, int]:
        with closing(self._connect()) as conn:
            return dict(conn.execute("SELECT item, COUNT(*) FROM comments GROUP BY item"))

    def delete_comment(self, comment_id: object, by: str, maintainer: bool) -> None:
        """Its author or a maintainer can remove a comment."""
        with closing(self._connect()) as conn, conn:
            row = conn.execute("SELECT author FROM comments WHERE id = ?", (comment_id,)).fetchone()
            if row is None:
                raise ValueError("No such comment.")
            if row[0] != by and not maintainer:
                raise ValueError("Only its author or a maintainer can remove a comment.")
            conn.execute("DELETE FROM comments WHERE id = ?", (comment_id,))
