"""Settle wait after the first start (docs 07 5.4), the first file of the run."""

from __future__ import annotations

import pytest

from e2e.conftest import SETTLE_TIMEOUT_S, App, SettleResult

pytestmark = pytest.mark.e2e

FULL_SETTLE_CONDITIONS = {
    "vault_initialized_and_index_ready",
    "no_runnable_pending_measurement",
    "deck_import_note",
    "deck_knowledge_note",
    "weekly_audit_today",
    "vault_worktree_clean",
}


def test_first_start_settles_within_deadline_with_every_condition(
    settled: App,
) -> None:
    """07 5.4: every settle condition holds within 180 s of ``up --wait``."""
    result = settled.memo.get("first_settle", SettleResult)
    assert set(result.conditions) == FULL_SETTLE_CONDITIONS
    assert all(result.conditions.values()), result.conditions
    assert result.elapsed_s <= SETTLE_TIMEOUT_S


def test_first_start_runs_without_api_key_claude_disabled(settled: App) -> None:
    """07 5.4: layer 2 runs without a key (the No-Key requirement of develop.md)."""
    status = settled.api.get("/api/status").json()
    assert status["claude"]["enabled"] is False
    assert status["claude"]["reason"] == "no_api_key"
    assert status["active_profile"] == "computational-sim"
