"""Resolve deployment scope from the linked project, never a remembered account."""

from dataclasses import dataclass
import json
from pathlib import Path
import re


@dataclass(frozen=True)
class DeploymentTarget:
    project_id: str
    team_id: str


def linked_target(root: Path) -> DeploymentTarget:
    data = json.loads((root / ".vercel" / "project.json").read_text(encoding="utf-8-sig"))
    project, team = data.get("projectId", ""), data.get("orgId", "")
    if not re.fullmatch(r"prj_[A-Za-z0-9]+", project) or not re.fullmatch(r"team_[A-Za-z0-9]+", team):
        raise ValueError("Link a valid Vercel project before configuring hosting")
    return DeploymentTarget(project, team)


def credential_files(root: Path, target: DeploymentTarget) -> tuple[Path, Path]:
    # The legacy credentials belong only to the original deployment. A newly
    # linked account/project gets independent files, tenant identity and secrets.
    if target == DeploymentTarget("prj_vN7bYtIKTvy0fTJC8DYFLzRe3gG2", "team_nuiMC8uNscKg8YRfOES6SNYO"):
        return root / ".env.local", root / ".env.runtime"
    return root / f".env.{target.project_id}.admin", root / f".env.{target.project_id}.runtime"
