"""Windows Credential Manager and DPAPI through ctypes.

Secrets never touch a command line or a plaintext file: Credential Manager holds
values up to ``CRED_MAX_BLOB`` bytes; larger values are DPAPI-encrypted to the
current Windows user before they are written anywhere.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
CRED_MAX_BLOB = 5 * 512
CRYPTPROTECT_UI_FORBIDDEN = 0x1
_ENTROPY = b"PowerCore Vault"


def available() -> bool:
    return os.name == "nt"


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", _FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


_api: dict[str, object] = {}


def _dlls():
    if not _api:
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        pcred = ctypes.POINTER(_CREDENTIALW)

        advapi32.CredWriteW.argtypes = [pcred, wintypes.DWORD]
        advapi32.CredWriteW.restype = wintypes.BOOL
        advapi32.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(pcred)]
        advapi32.CredReadW.restype = wintypes.BOOL
        advapi32.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        advapi32.CredDeleteW.restype = wintypes.BOOL
        advapi32.CredFree.argtypes = [ctypes.c_void_p]
        advapi32.CredFree.restype = None

        pblob = ctypes.POINTER(_DATA_BLOB)
        for fn in (crypt32.CryptProtectData, crypt32.CryptUnprotectData):
            fn.restype = wintypes.BOOL
        crypt32.CryptProtectData.argtypes = [
            pblob, wintypes.LPCWSTR, pblob, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, pblob,
        ]
        crypt32.CryptUnprotectData.argtypes = [
            pblob, ctypes.c_void_p, pblob, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, pblob,
        ]
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        _api.update(advapi32=advapi32, crypt32=crypt32, kernel32=kernel32)
    return _api["advapi32"], _api["crypt32"], _api["kernel32"]


def cred_write(target: str, value: str, user: str = "powercore") -> bool:
    """Store ``value`` (UTF-16LE, like cmdkey). False when it is too large or the call fails."""
    data = value.encode("utf-16-le")
    if not data or len(data) > CRED_MAX_BLOB:
        return False
    advapi32, _, _ = _dlls()
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    cred = _CREDENTIALW()
    cred.Type = CRED_TYPE_GENERIC
    cred.TargetName = target
    cred.CredentialBlobSize = len(data)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    cred.Persist = CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = user
    return bool(advapi32.CredWriteW(ctypes.byref(cred), 0))


def cred_read(target: str) -> str | None:
    advapi32, _, _ = _dlls()
    ptr = ctypes.POINTER(_CREDENTIALW)()
    if not advapi32.CredReadW(target, CRED_TYPE_GENERIC, 0, ctypes.byref(ptr)):
        return None
    try:
        c = ptr.contents
        raw = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize) if c.CredentialBlobSize else b""
        return raw.decode("utf-16-le")
    finally:
        advapi32.CredFree(ptr)


def cred_delete(target: str) -> bool:
    """True when the entry is gone afterwards (including when it never existed)."""
    advapi32, _, _ = _dlls()
    if advapi32.CredDeleteW(target, CRED_TYPE_GENERIC, 0):
        return True
    return cred_read(target) is None


def _blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    return _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _crypt(fn_name: str, data: bytes) -> bytes:
    _, crypt32, kernel32 = _dlls()
    inp, _keep_in = _blob(data)
    ent, _keep_ent = _blob(_ENTROPY)
    out = _DATA_BLOB()
    fn = getattr(crypt32, fn_name)
    if not fn(ctypes.byref(inp), None, ctypes.byref(ent), None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out)):
        raise OSError(ctypes.get_last_error(), f"{fn_name} failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def dpapi_protect(data: bytes) -> bytes:
    return _crypt("CryptProtectData", data)


def dpapi_unprotect(data: bytes) -> bytes:
    return _crypt("CryptUnprotectData", data)
