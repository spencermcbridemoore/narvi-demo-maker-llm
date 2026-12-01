"""Provider keys, in the Windows credential store only (DESKTOP_PLAN.md section 8).

One credential per provider, named "Rubric Grader: <provider id>" (Control Panel >
Credential Manager > Windows Credentials > Generic Credentials), written through Python's
``keyring`` package, which encrypts it for the Windows user. A key crosses the locked local
connection once, when it is typed in Settings, and is never sent back, written to a file
or a log, or shown.

Every key this process has handled is remembered (in memory only) so that ``scrub`` can
take it out of any text before that text is kept or shown: provider error messages
sometimes repeat the key they were sent.

Tests use ``MemoryKeys`` (``use(MemoryKeys())``), never the real credential store.
"""

from __future__ import annotations

import logging
import threading
from typing import Protocol

SERVICE = "Rubric Grader"
USERNAME = "api-key"
HIDDEN = "[key removed]"


class KeyStore(Protocol):
    def get(self, provider_id: str) -> str | None: ...
    def set(self, provider_id: str, key: str) -> None: ...
    def delete(self, provider_id: str) -> None: ...


def target(provider_id: str) -> str:
    """The credential's name in Credential Manager."""
    return f"{SERVICE}: {provider_id}"


class WindowsKeys:
    """Windows Credential Manager, through keyring's Windows backend (named directly, so
    the built app needs no backend discovery)."""

    def __init__(self):
        from keyring.backends.Windows import WinVaultKeyring

        self._vault = WinVaultKeyring()

    def get(self, provider_id: str) -> str | None:
        return self._vault.get_password(target(provider_id), USERNAME)

    def set(self, provider_id: str, key: str) -> None:
        self._vault.set_password(target(provider_id), USERNAME, key)

    def delete(self, provider_id: str) -> None:
        from keyring.errors import PasswordDeleteError

        try:
            self._vault.delete_password(target(provider_id), USERNAME)
        except PasswordDeleteError:
            pass        # there was none


class MemoryKeys:
    """A key store in memory, for tests."""

    def __init__(self):
        self.keys: dict[str, str] = {}

    def get(self, provider_id: str) -> str | None:
        return self.keys.get(provider_id)

    def set(self, provider_id: str, key: str) -> None:
        self.keys[provider_id] = key

    def delete(self, provider_id: str) -> None:
        self.keys.pop(provider_id, None)


_lock = threading.Lock()
_store: KeyStore | None = None
_seen: set[str] = set()


def use(store: KeyStore | None) -> None:
    """The key store for this process (None: Windows Credential Manager, made when first needed)."""
    global _store
    with _lock:
        _store = store


def _the_store() -> KeyStore:
    global _store
    with _lock:
        if _store is None:
            _store = WindowsKeys()
        return _store


def remember(key: str | None) -> None:
    """Make ``scrub`` take this key out of texts from now on."""
    if key:
        with _lock:
            _seen.add(key)


def get(provider_id: str) -> str | None:
    key = _the_store().get(provider_id)
    remember(key)
    return key


def has(provider_id: str) -> bool:
    try:
        return bool(get(provider_id))
    except Exception:
        return False


def save(provider_id: str, key: str) -> None:
    remember(key)
    _the_store().set(provider_id, key)


def remove(provider_id: str) -> None:
    _the_store().delete(provider_id)


def _pieces(key: str) -> list[str]:
    """The key, and for a long key its start and end too (errors sometimes show a key cut
    short, "sk-abc...xyz")."""
    out = [key]
    if len(key) >= 16:
        out += [key[:8], key[-6:]]
    return out


def scrub(text: str | None, extra: list[str] | tuple[str, ...] = ()) -> str:
    """``text`` without any key this process has handled (or the ``extra`` ones)."""
    if not text:
        return text or ""
    with _lock:
        known = set(_seen)
    known.update(k for k in extra if k)
    for key in sorted(known, key=len, reverse=True):
        for piece in _pieces(key):
            text = text.replace(piece, HIDDEN)
    return text


class ScrubLogs(logging.Filter):
    """Takes keys out of every log line, whatever wrote it."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not _seen:
            return True
        try:
            message = record.getMessage()
        except Exception:
            return True
        cleaned = scrub(message)
        if record.exc_info:
            import traceback

            cleaned += "\n" + scrub("".join(traceback.format_exception(*record.exc_info)))
            record.exc_info = None
            record.exc_text = None
        record.msg, record.args = cleaned, None
        return True
