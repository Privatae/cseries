"""The organisation's policy for this Host: settings the person's own cannot change.

A person sets their own preferences (user policy: behavioral_params, written
from Settings and the Orchestrator). An organisation that runs Hosts for its
people sets policy ABOVE that, the way a managed browser policy sits above a
browser's own settings: a JSON file the organisation puts on the machine,
which the Host reads and never writes, and which no Host tool, app or route
can change.

    CSERIES_ORG_POLICY   where the file is (default /etc/cseries/policy.json)

No file is no organisation policy: every setting is the person's. One
section per subject; each subject's module says what its section means and
how it combines with the person's setting (coding_placement.policy_for for
`coding_place`).

A file that is there but cannot be read, or is not a JSON object, is NOT read
as "no policy": an organisation that wrote one meant something by it, so
`unreadable()` says why and each subject falls back to its own most
conservative reading.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Optional

log = logging.getLogger("cseries.org_policy")

DEFAULT_PATH = "/etc/cseries/policy.json"
_MAX_BYTES = 256 * 1024

# (path, dev, inode, mtime_ns, ctime_ns, size) -> (document or None, why
# unreadable or ""). The inode and ctime are in it because mtime and size alone
# miss a file replaced by one of the same size with its mtime kept (cp -p,
# rsync -t, an atomic rename of a staged copy), and a chmod that makes an
# unreadable file readable: either would keep the old answer until a restart.
_cache: dict = {}


def path() -> str:
    return (os.environ.get("CSERIES_ORG_POLICY") or "").strip() or DEFAULT_PATH


def _read() -> tuple[Optional[dict], str]:
    """(document, '') for a readable file, (None, '') for no file, and
    (None, why) for a file that is there and cannot be used."""
    p = path()
    try:
        st = os.stat(p)
    except FileNotFoundError:
        return None, ""
    except OSError as e:
        return None, f"the organisation's policy file could not be read ({e.strerror or e})"
    key = (p, st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size)
    hit = _cache.get(key)
    if hit is not None:
        return hit
    if st.st_size > _MAX_BYTES:
        out: tuple[Optional[dict], str] = (None, "the organisation's policy file is too large to read")
    else:
        try:
            with open(p, "rb") as f:
                doc = json.loads(f.read().decode("utf-8"))
            out = (doc, "") if isinstance(doc, dict) else (
                None, "the organisation's policy file is not a JSON object")
        except (OSError, UnicodeDecodeError, ValueError) as e:
            out = (None, f"the organisation's policy file could not be read ({type(e).__name__})")
    if out[1]:
        log.warning("org policy at %s: %s", p, out[1])
    _cache.clear()
    _cache[key] = out
    return out


def unreadable() -> str:
    """'' when there is no file or it reads; otherwise why it cannot be used."""
    return _read()[1]


def section(name: str) -> Optional[Any]:
    """The organisation's section `name`, or None when it sets none (or the
    file is absent or unreadable: check unreadable() for the second)."""
    doc, _why = _read()
    if not doc:
        return None
    return doc.get(name)
