"""Startup update notice: once per new version, shares the daily cooldown, never installs."""

from __future__ import annotations

import pytest

from vault import updates

DAY = 24 * 60 * 60
FEED = {
    "version": "9.9.9",
    "download_url": "https://powercore.app/downloads/powercore-starter-9.9.9.zip",
    "notes_url": "https://powercore.app/free/",
    "download_ready": True,
    "message": "New things.",
}


@pytest.fixture
def feed(monkeypatch):
    calls = []
    payload = dict(FEED)

    def fake_fetch(*, url=None, timeout=8.0):
        calls.append(url)
        return dict(payload)

    monkeypatch.setattr(updates, "fetch_latest", fake_fetch)
    monkeypatch.delenv("POWERCORE_UPDATE_CHECK", raising=False)
    updates._state_path().unlink(missing_ok=True)
    yield payload, calls
    updates._state_path().unlink(missing_ok=True)


def test_notice_once_per_version(feed):
    payload, calls = feed
    first = updates.startup_notice(now=1_000.0)
    assert first == {"version": "9.9.9", "message": "New things.", "url": "https://powercore.app/free/"}
    assert updates.startup_notice(now=1_000.0 + 2 * DAY) is None
    payload["version"] = "9.9.10"
    assert updates.startup_notice(now=1_000.0 + 4 * DAY)["version"] == "9.9.10"
    assert len(calls) == 3


def test_daily_cooldown_skips_network(feed):
    _, calls = feed
    updates.startup_notice(now=1_000.0)
    updates.startup_notice(now=1_000.0 + 60)
    assert len(calls) == 1


def test_no_notice_when_current(feed):
    payload, _ = feed
    payload["version"] = updates.VAULT_APP_VERSION
    assert updates.startup_notice(now=1_000.0) is None


def test_opt_out(feed, monkeypatch):
    _, calls = feed
    monkeypatch.setenv("POWERCORE_UPDATE_CHECK", "0")
    assert updates.startup_notice(now=1_000.0) is None
    assert calls == []


def test_offline_is_quiet(monkeypatch):
    def boom(*, url=None, timeout=8.0):
        raise OSError("offline")

    monkeypatch.setattr(updates, "fetch_latest", boom)
    monkeypatch.delenv("POWERCORE_UPDATE_CHECK", raising=False)
    updates._state_path().unlink(missing_ok=True)
    assert updates.startup_notice(now=1_000.0) is None


def test_settings_check_keeps_notified_version(feed):
    updates.startup_notice(now=1_000.0)
    updates.check_for_updates(force=True, now=1_000.0 + 10)
    assert updates.startup_notice(now=1_000.0 + 2 * DAY) is None
