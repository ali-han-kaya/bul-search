"""Ortak yol çözümlemesi: `yenile.py` ve `icerik.py` aynı kökü kullansın."""

from __future__ import annotations

import os
from pathlib import Path


def home_root() -> Path:
    """Ana kök: EXOCORTEX_HOME, yoksa ev dizini."""
    value = os.environ.get("EXOCORTEX_HOME")
    if value:
        return Path(value).expanduser()
    return Path.home()
