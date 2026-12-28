"""Compat shim: reexporta a implementação única e endurecida de `shared.security`."""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from shared.security import *  # noqa: E402, F401, F403
from shared.security import read_local_secret_webhook as _shared_read_local_secret_webhook  # noqa: E402


def read_local_secret_webhook(base_dir: Path, key_name: str = "DISCORD_LOBBY_WEBHOOK_URL") -> str:
    return _shared_read_local_secret_webhook(base_dir, key_name=key_name)
