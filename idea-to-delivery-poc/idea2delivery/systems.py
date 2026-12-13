"""Stand-ins for the enterprise systems: Unity Catalog, Confluence architecture patterns and Jira.

Each is a small class with the same shape a real client would have, so it can be swapped for the
Databricks / Confluence / Jira APIs later without touching the pipeline.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .models import Backlog


class MockUnityCatalog:
    """Local JSON copy of catalog metadata + group grants.

    Production: query Unity Catalog through the Databricks MCP / AI Gateway on behalf of the user (OBO),
    so permissions are enforced by Databricks, not by this code.
    """

    def __init__(self, path: Path):
        data = json.loads(path.read_text(encoding="utf-8"))
        self._user_groups: dict[str, list[str]] = {u.lower(): g for u, g in data["users"].items()}
        self._assets: list[dict] = data["assets"]

    def accessible(self, user: str) -> set[str]:
        groups = set(self._user_groups.get(user.lower(), []))
        return {a["full_name"] for a in self._assets if groups & set(a["allowed_groups"])}

    def search(self, user: str, query: str) -> list[dict]:
        """Keyword search over name, description and tags, limited to assets the user can access."""
        terms = {t for t in re.split(r"\W+", query.lower()) if len(t) > 2}
        allowed = self.accessible(user)
        hits = []
        for a in self._assets:
            if a["full_name"] not in allowed:
                continue
            text = f"{a['full_name']} {a['description']} {' '.join(a['tags'])}".lower()
            score = sum(term in text for term in terms)
            if score:
                hits.append((score, {k: v for k, v in a.items() if k != "allowed_groups"}))
        return [a for _, a in sorted(hits, key=lambda h: -h[0])]


@dataclass(frozen=True)
class Pattern:
    id: str
    title: str
    status: str
    last_reviewed: str
    body: str


class PatternLibrary:
    """Architecture patterns as markdown files with a 'key: value' header (stand-in for Confluence)."""

    def __init__(self, folder: Path):
        self._patterns = {p.id: p for p in (self._parse(f) for f in sorted(folder.glob("*.md")))}

    @staticmethod
    def _parse(file: Path) -> Pattern:
        header, _, body = file.read_text(encoding="utf-8").partition("\n\n")
        meta = dict(line.split(":", 1) for line in header.splitlines() if ":" in line)
        meta = {k.strip(): v.strip() for k, v in meta.items()}
        return Pattern(meta["id"], meta["title"], meta["status"], meta["last_reviewed"], body.strip())

    def approved_ids(self) -> set[str]:
        return {p.id for p in self._patterns.values() if p.status == "approved"}

    def summaries(self) -> list[dict]:
        return [{"id": p.id, "title": p.title, "status": p.status, "last_reviewed": p.last_reviewed}
                for p in self._patterns.values()]

    def get(self, pattern_id: str) -> str:
        p = self._patterns.get(pattern_id)
        return f"# {p.id} {p.title} (last reviewed {p.last_reviewed})\n\n{p.body}" if p else f"Pattern '{pattern_id}' not found."


def to_jira_issues(backlog: Backlog, project_key: str) -> list[dict]:
    """Jira REST v3 create-issue payloads (epic first, then stories). Pure, so it is testable."""
    epic = {"fields": {"project": {"key": project_key}, "issuetype": {"name": "Epic"},
                       "summary": backlog.epic_title, "description": backlog.epic_description}}
    stories = [
        {"fields": {
            "project": {"key": project_key}, "issuetype": {"name": "Story"}, "summary": s.title,
            "description": s.description + "\n\nAcceptance criteria:\n" + "\n".join(f"- {c}" for c in s.acceptance_criteria),
            "labels": [s.track.value],
        }}
        for s in backlog.stories
    ]
    return [epic, *stories]


class MockJira:
    """Builds the payloads a real Jira client would POST and returns fake issue keys (no network calls)."""

    def __init__(self, project_key: str):
        self.project_key = project_key

    def create_backlog(self, backlog: Backlog) -> tuple[list[str], str]:
        issues = to_jira_issues(backlog, self.project_key)
        return [f"{self.project_key}-{i}" for i in range(1, len(issues) + 1)], json.dumps(issues, indent=2)
