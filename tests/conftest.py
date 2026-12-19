"""Isolate every test run from any real Vault on this PC.

Set before any ``vault`` import: temp data folder, alternate port, throwaway Credential Manager
prefix. The session finalizer deletes every Credential Manager entry under that prefix and fails
the run if any survive.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_HOME = Path(tempfile.mkdtemp(prefix="pcs-test-home-"))
CREDMAN_PREFIX = f"PowerCoreStarterTest-{uuid.uuid4().hex[:10]}"

os.environ["POWERCORE_HOME"] = str(_HOME)
os.environ["POWERCORE_VAULT_PORT"] = "18899"
os.environ["POWERCORE_VAULT_URL"] = "http://127.0.0.1:18899"
os.environ["POWERCORE_CREDMAN_PREFIX"] = CREDMAN_PREFIX
os.environ["POWERCORE_STORE_CATALOG_OFFLINE"] = "1"
os.environ["POWERCORE_TOAST_NATIVE"] = "0"
os.environ["POWERCORE_UPDATE_CHECK"] = "0"
os.environ.pop("POWERCORE_ENTITLEMENT_DEV", None)
os.environ.pop("POWERCORE_VAULT_FILE_STORE", None)


def credman_targets(prefix: str = CREDMAN_PREFIX) -> list[str]:
    """Credential Manager targets under ``prefix`` (Windows only; [] elsewhere)."""
    if os.name != "nt":
        return []
    out = subprocess.run(["cmdkey", "/list"], capture_output=True, text=True, check=False).stdout
    targets = []
    for line in out.splitlines():
        _, sep, rest = line.partition("target=")
        if sep and rest.strip().startswith(prefix + "/"):
            targets.append(rest.strip())
    return targets


@pytest.fixture(scope="session", autouse=True)
def _isolated_environment():
    yield
    for target in credman_targets():
        subprocess.run(["cmdkey", f"/delete:{target}"], capture_output=True, check=False)
    leftover = credman_targets()
    shutil.rmtree(_HOME, ignore_errors=True)
    assert not leftover, f"Credential Manager entries left behind: {leftover}"


@pytest.fixture
def home() -> Path:
    return _HOME
