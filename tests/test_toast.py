"""Toast routing: Windows notification first, in-app popup when that is off or fails."""

from __future__ import annotations

import sys

import pytest

from tray import powercore_toast as pt


@pytest.fixture
def spies(monkeypatch):
    calls = {"native": [], "popup": []}

    def native(parent, title, body, duration_ms, url, on_click):
        calls["native"].append(url)
        return calls.get("native_ok", True)

    def popup(parent, **kw):
        calls["popup"].append(kw)
        return "popup"

    monkeypatch.setattr(pt, "_show_native", native)
    monkeypatch.setattr(pt, "_show_popup", popup)
    monkeypatch.setattr(pt, "_native_enabled", lambda: True)
    return calls


def test_native_first(spies):
    assert pt.show_toast(None, title="t", url="https://powercore.app/free/") is None
    assert spies["native"] == ["https://powercore.app/free/"]
    assert spies["popup"] == []


def test_popup_when_native_fails_still_opens_url(spies, monkeypatch):
    spies["native_ok"] = False
    opened = []
    monkeypatch.setattr(pt.webbrowser, "open", opened.append)
    assert pt.show_toast(None, title="t", url="https://powercore.app/free/") == "popup"
    spies["popup"][0]["on_click"]()
    assert opened == ["https://powercore.app/free/"]


def test_opt_out_skips_native(monkeypatch):
    monkeypatch.setattr(pt.sys, "platform", "win32")
    monkeypatch.setenv("POWERCORE_TOAST_NATIVE", "0")
    assert pt._native_enabled() is False
    monkeypatch.setenv("POWERCORE_TOAST_NATIVE", "1")
    assert pt._native_enabled() is True
    monkeypatch.setattr(pt.sys, "platform", "linux")
    assert pt._native_enabled() is False


def test_native_reports_failure_without_package(monkeypatch):
    monkeypatch.setitem(sys.modules, "windows_toasts", None)
    assert pt._show_native(None, "t", "b", 6000, None, None) is False
