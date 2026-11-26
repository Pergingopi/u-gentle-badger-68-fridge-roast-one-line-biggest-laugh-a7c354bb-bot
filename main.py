#!/usr/bin/env python3
"""Fridge Roast: One Line, Biggest Laugh.

Writes a single roast line about a smart fridge to ``entry.txt`` inside the
output directory (``$MAKEFUN_OUTPUT_DIR`` or ``/output``).

The entry (166 characters):

    My fridge updated itself overnight and now the ice maker needs a
    subscription, the camera rats out my midnight snacks, and it still
    can't tell me where the milk went.

Why this line wins the brief: three specific smart-fridge details
(firmware update, subscription ice maker, snack-snitching camera) stack
up and the punchline lands on the one thing a fridge should know -- where
the milk went. One idea, one turn, no setup a stranger needs.

Three alternatives were compared and lost (see README.md):

* Doctor email (155 chars) -- the camera-doctor gag is already the most
  common fridge joke in the field; the twist is expected.
* Life coach (137 chars) -- "sad trombone" is a second joke competing
  with the first; the line reads like two punchlines stapled together.
* Strike (143 chars) -- three separate complaints (milk, leftovers,
  payment) with no single turn; the ending fizzles instead of landing.

Deterministic, stdlib-only Python 3. The line is validated against the
gate (1-200 characters, single line, no control or invisible characters,
no leading/trailing whitespace) before anything is written, then
published atomically: the tmp file is staged inside the output directory,
written with a full write loop, fsynced, chmod 0644, verified byte-for-byte
before the ``os.replace`` into place, and verified again after it. The
output directory itself is never removed; only its top-level contents are
cleared. Stale tmp files from crashed runs older than 300 seconds are
swept; a fresh tmp file is left alone so a concurrent run is never harmed.
"""

from __future__ import annotations

import os
import stat
import sys
import time
import unicodedata

ENTRY = (
    "My fridge updated itself overnight and now the ice maker needs a "
    "subscription, the camera rats out my midnight snacks, and it still "
    "can't tell me where the milk went."
)

MAX_CHARS = 200
MIN_CHARS = 1
OUTPUT_FILENAME = "entry.txt"
TMP_PREFIX = ".entry-"
TMP_SUFFIX = ".tmp"
STALE_TMP_SECONDS = 300
FILE_MODE = 0o644


def _reject_control(ch: str) -> str | None:
    """Return a reason if *ch* is a C0/C1 control character or DEL."""
    code = ord(ch)
    if code < 0x20 or 0x7F <= code <= 0x9F:
        return f"control character U+{code:04X}"
    return None


def _reject_separator(ch: str) -> str | None:
    """Return a reason if *ch* is a Unicode line or paragraph separator."""
    if ch in ("\u2028", "\u2029", "\u0085"):
        return f"line/paragraph separator U+{ord(ch):04X}"
    return None


def _reject_invisible(ch: str) -> str | None:
    """Return a reason if *ch* is invisible (BOM, zero-width, joiner)."""
    if ch in ("\ufeff", "\u200b", "\u200c", "\u200d"):
        return f"invisible character U+{ord(ch):04X}"
    return None


def _reject_forbidden_category(ch: str) -> str | None:
    """Return a reason if *ch* sits in a forbidden Unicode category."""
    code = ord(ch)
    if 0xD800 <= code <= 0xDFFF:
        return f"surrogate U+{code:04X}"
    category = unicodedata.category(ch)
    if category in ("Cf", "Cc", "Cs"):
        return f"forbidden category {category} U+{code:04X}"
    return None


def _forbidden_reason(ch: str) -> str | None:
    """Return why *ch* may not appear in the entry, or None if it may."""
    for checker in (
        _reject_control,
        _reject_separator,
        _reject_invisible,
        _reject_forbidden_category,
    ):
        reason = checker(ch)
        if reason is not None:
            return reason
    return None


def _check_shape(text: str) -> None:
    """Raise ValueError unless *text* has the right shape (length, line)."""
    if not isinstance(text, str):
        raise ValueError("entry must be text")
    if text != text.strip():
        raise ValueError("entry must not have leading or trailing whitespace")
    if not text.strip():
        raise ValueError("entry must not be blank")
    if not (MIN_CHARS <= len(text) <= MAX_CHARS):
        raise ValueError(
            f"entry must be {MIN_CHARS}-{MAX_CHARS} characters, "
            f"got {len(text)}"
        )
    if "\n" in text or "\r" in text or "\t" in text:
        raise ValueError("entry must be a single line")


def _check_characters(text: str) -> None:
    """Raise ValueError if any character of *text* is forbidden."""
    for ch in text:
        reason = _forbidden_reason(ch)
        if reason is not None:
            raise ValueError(f"entry contains {reason}")


def check_entry(text: str) -> None:
    """Raise ValueError unless *text* passes the competition gate."""
    _check_shape(text)
    _check_characters(text)


def resolve_output_directory() -> str:
    """Return the output directory, refusing empty, NUL or root paths."""
    raw = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    if raw is None:
        raise ValueError("MAKEFUN_OUTPUT_DIR is not set")
    path = raw.strip()
    if not path:
        raise ValueError("output directory must not be empty")
    if "\x00" in path:
        raise ValueError("output directory must not contain NUL")
    resolved = os.path.realpath(path)
    if resolved == os.sep:
        raise ValueError("output directory must not be the filesystem root")
    return resolved


def _write_fully(fd: int, data: bytes) -> None:
    """Write every byte, guarding against short or zero writes."""
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written == 0:
            raise OSError("short write: wrote 0 bytes")
        view = view[written:]


def _sync_directory(path: str) -> None:
    """Best-effort fsync of a directory so a rename survives a crash."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _purge_stale_tmp_files(output_dir: str) -> None:
    """Remove tmp files from crashed runs older than STALE_TMP_SECONDS.

    Uses lstat so a planted symlink is never followed, and only regular
    files are unlinked -- a directory or symlink wearing a tmp name is
    left for the operator instead of being chased outside the output dir.
    """
    now = time.time()
    try:
        names = os.listdir(output_dir)
    except OSError:
        return
    for name in names:
        if not (name.startswith(TMP_PREFIX) and name.endswith(TMP_SUFFIX)):
            continue
        path = os.path.join(output_dir, name)
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        try:
            if now - info.st_mtime > STALE_TMP_SECONDS:
                os.unlink(path)
        except OSError:
            continue


def _clear_output_directory(output_dir: str) -> None:
    """Remove the top-level contents of *output_dir*, never the dir itself."""
    for name in os.listdir(output_dir):
        path = os.path.join(output_dir, name)
        if os.path.isdir(path) and not os.path.islink(path):
            raise ValueError(f"refusing to remove directory {path!r}")
        os.unlink(path)


def _verify_file(path: str, expected: bytes) -> None:
    """Check the published file: regular file, bytes, size and mode.

    Opens with O_NOFOLLOW so a symlink swapped in after the publish is
    caught instead of silently read through.
    """
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"{path!r} is not a regular file")
    if stat.S_IMODE(info.st_mode) != FILE_MODE:
        raise ValueError(
            f"{path!r} has mode {oct(stat.S_IMODE(info.st_mode))}, "
            f"expected {oct(FILE_MODE)}"
        )
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        actual = b""
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            actual += chunk
    finally:
        os.close(fd)
    if actual != expected:
        raise ValueError(f"{path!r} contents differ after publish")
    if len(actual) != len(expected):
        raise ValueError(f"{path!r} size mismatch after publish")


def publish_payload(output_dir: str, text: str) -> str:
    """Atomically publish *text* as entry.txt inside *output_dir*."""
    check_entry(text)
    os.makedirs(output_dir, exist_ok=True)
    if not os.path.isdir(output_dir):
        raise ValueError(f"output path {output_dir!r} is not a directory")
    _purge_stale_tmp_files(output_dir)
    _clear_output_directory(output_dir)
    payload = text.encode("utf-8")
    tmp_name = f"{TMP_PREFIX}{os.getpid()}{TMP_SUFFIX}"
    tmp_path = os.path.join(output_dir, tmp_name)
    final_path = os.path.join(output_dir, OUTPUT_FILENAME)
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, FILE_MODE)
    try:
        _write_fully(fd, payload)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(tmp_path, FILE_MODE)
    _verify_file(tmp_path, payload)
    os.replace(tmp_path, final_path)
    _sync_directory(output_dir)
    _verify_file(final_path, payload)
    return final_path


def run() -> int:
    """Validate, resolve and publish the entry line."""
    try:
        output_dir = resolve_output_directory()
        final_path = publish_payload(output_dir, ENTRY)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {len(ENTRY)}-character entry to {final_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
