"""Strictly read-only wrapper around the official Zerodha Kite CLI (`kite`).

This module enforces an explicit allowlist of read-only subcommands and blocks
all order, GTT, alert, and raw request commands so the dashboard can never
place, modify, or cancel trades.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, List, Optional

ALLOWED_PREFIXES = {
    ("portfolio", "holdings"),
    ("portfolio", "positions"),
    ("user", "margins"),
    ("market", "quote"),
    ("market", "ltp"),
    ("market", "ohlc"),
    ("market", "resolve"),
    ("options", "chain"),
    ("watchlist", "list"),
    ("watchlist", "show"),
}

BLOCKED_TOKENS = {
    "--confirm",
    "place",
    "modify",
    "cancel",
    "delete",
    "create",
    "buy",
    "sell",
    "request",
    "orders",
    "gtt",
    "alerts",
}


def find_kite_binary() -> Optional[str]:
    """Locate `kite` on PATH or in standard user install directories."""
    found = shutil.which("kite")
    if found:
        return found
    for candidate in (
        Path.home() / ".local" / "bin" / "kite",
        Path.home() / ".cargo" / "bin" / "kite",
        Path("/usr/local/bin/kite"),
        Path("/opt/homebrew/bin/kite"),
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def run_kite_json(args: List[str], *, timeout: int = 25) -> Any:
    """Run an allowlisted read-only `kite --json` subcommand and parse stdout."""
    if not args or len(args) < 2:
        raise ValueError("Invalid kite command.")

    lowered = {str(a).strip().lower() for a in args}
    if lowered & BLOCKED_TOKENS:
        raise PermissionError(f"Blocked non-read-only token in kite command: {lowered & BLOCKED_TOKENS}")

    prefix = (args[0].lower(), args[1].lower())
    if prefix not in ALLOWED_PREFIXES:
        raise PermissionError(f"Command {prefix} is not in the read-only allowlist.")

    binary = find_kite_binary()
    if not binary:
        raise FileNotFoundError(
            "`kite` CLI not found. Install from https://github.com/zerodha/kite-cli and run `kite auth login`."
        )

    cmd = [binary, "--json", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"kite command failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
        )
    stdout = proc.stdout.strip()
    return json.loads(stdout) if stdout else None
