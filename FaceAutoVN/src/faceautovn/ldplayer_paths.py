# -*- coding: utf-8 -*-
"""Shared LDPlayer and ADB path auto-detection helpers for FaceAutoVN."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

DEFAULT_LDPLAYER_DIR = Path(r"D:\LDPlayer\LDPlayer9")

_EXPLICIT_CANDIDATES = (
    r"D:\LDPlayer\LDPlayer9",
    r"C:\LDPlayer\LDPlayer14",
    r"C:\LDPlayer\LDPlayer9",
    r"D:\LDPlayer\LDPlayer14",
    r"D:\LDPlayer\LDPlayer4",
    r"C:\LDPlayer\LDPlayer4",
)


def _has_ldplayer_bins(candidate: Path) -> bool:
    return candidate.is_dir() and (
        (candidate / "adb.exe").exists() or (candidate / "ldconsole.exe").exists()
    )


def find_ldplayer_dir() -> Path:
    """Locate an installed LDPlayer directory on this machine."""
    env_dir = os.environ.get("LDPLAYER_DIR", "").strip()
    if env_dir:
        env_path = Path(env_dir)
        if _has_ldplayer_bins(env_path):
            return env_path

    for raw in _EXPLICIT_CANDIDATES:
        candidate = Path(raw)
        if _has_ldplayer_bins(candidate):
            return candidate

    for drive in ("C:", "D:", "E:"):
        for folder in ("LDPlayer", "XuanZhi", r"Program Files\LDPlayer"):
            base = Path(f"{drive}\\{folder}")
            if not base.exists():
                continue
            if _has_ldplayer_bins(base):
                return base
            for sub in sorted(base.glob("LDPlayer*"), reverse=True):
                if _has_ldplayer_bins(sub):
                    return sub

    return DEFAULT_LDPLAYER_DIR


def find_adb_path(project_root: Path | None = None) -> Path:
    """Locate adb.exe from LDPlayer, bundled scrcpy, or system PATH."""
    ld_adb = find_ldplayer_dir() / "adb.exe"
    if ld_adb.exists():
        return ld_adb

    root = project_root or Path(__file__).resolve().parents[2]
    bundled_adb = root / "scrcpy-win64-v3.3.1" / "adb.exe"
    if bundled_adb.exists():
        return bundled_adb

    which_adb = shutil.which("adb")
    if which_adb:
        return Path(which_adb)

    return ld_adb
