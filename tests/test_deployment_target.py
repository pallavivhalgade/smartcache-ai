"""Changing Vercel accounts must never reuse the previous project's credentials."""

import json
import pytest
from scripts.deployment_target import DeploymentTarget, credential_files, linked_target


def test_new_project_uses_independent_private_files(tmp_path):
    original = DeploymentTarget("prj_vN7bYtIKTvy0fTJC8DYFLzRe3gG2", "team_nuiMC8uNscKg8YRfOES6SNYO")
    other = DeploymentTarget("prj_FictionalNew", "team_FictionalNew")
    assert credential_files(tmp_path, original) == (tmp_path / ".env.local", tmp_path / ".env.runtime")
    admin, runtime = credential_files(tmp_path, other)
    assert admin != tmp_path / ".env.local" and runtime != tmp_path / ".env.runtime"
    assert other.project_id in admin.name and other.project_id in runtime.name


def test_scope_is_read_from_actual_project_link(tmp_path):
    (tmp_path / ".vercel").mkdir()
    (tmp_path / ".vercel/project.json").write_text(json.dumps({"projectId": "prj_Fictional", "orgId": "team_Fictional"}))
    assert linked_target(tmp_path) == DeploymentTarget("prj_Fictional", "team_Fictional")


@pytest.mark.parametrize("data", [{}, {"projectId":"../outside", "orgId":"team_Fictional"}])
def test_invalid_project_identity_fails_closed(tmp_path, data):
    (tmp_path / ".vercel").mkdir()
    (tmp_path / ".vercel/project.json").write_text(json.dumps(data))
    with pytest.raises(ValueError):
        linked_target(tmp_path)
