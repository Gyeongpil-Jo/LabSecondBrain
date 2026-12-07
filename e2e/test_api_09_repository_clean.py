"""P10 and the run-wide part of P4 (docs 07 6.2). The last file of the run."""

from __future__ import annotations

import pytest

from e2e.conftest import REPO_ROOT, App, repo_status

pytestmark = pytest.mark.e2e


def test_p10_run_leaves_the_app_repository_status_as_it_was(settled: App) -> None:
    """P10: after the whole run ``git status --porcelain`` of the app repository is
    what it was before the session started (empty on a clean checkout, as in CI)."""
    assert repo_status() == settled.memo.get("repo_status_at_start", str)


def test_p10_sample_vault_has_no_git_folder() -> None:
    """P10: ``sample_vault/`` holds no ``.git`` (D-27)."""
    assert not (REPO_ROOT / "sample_vault" / ".git").exists()


def test_p4_no_response_of_the_whole_run_carried_access_control_headers(
    settled: App,
) -> None:
    """P4: no response of the whole run had an ``Access-Control-*`` header."""
    assert settled.api.access_control_headers == []
