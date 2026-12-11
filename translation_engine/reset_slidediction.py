#!/usr/bin/env python3
"""
Slide Diction reset - single Python code.

Close Slide Diction/Slide DictionFresh completely, then run:

    python reset_Slide Diction.py

Resets Slide Diction app information/caches. Does NOT delete actual software and does
NOT delete NLLB model/tokenizer folders (translation_engine/models, nllb-*).
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

APP_NAME = "Slide Diction"

# App roots supported. Actual software under these roots is NOT deleted;
# only caches/app-created working folders listed below are removed.
HERE = Path(__file__).resolve().parent
APP_ROOTS = [
    HERE,
    Path(r"C:\Users\shoad\OneDrive\Documents\Default Project\Slide DictionFresh"),
    Path(r"E:\Slide Diction"),
    Path(os.getcwd()) / "Slide DictionFresh",
    Path(os.getcwd()),
]

# App-data roots. On Windows:
#   C:\Users\shoad\AppData\Roaming\Slide Diction*
#   C:\Users\shoad\AppData\Local\Slide Diction*
APPDATA = Path(os.environ.get("APPDATA", str(Path.home() / ".local" / "share")))
LOCALAPPDATA = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".cache")))
DOWNLOADS = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Downloads"


def _norm(p: Path) -> str:
    try:
        return str(p.resolve()).rstrip("\\/").lower()
    except OSError:
        return str(p).rstrip("\\/").lower()


def _is_protected_model(path: Path) -> bool:
    """Never delete NLLB model/tokenizer or translation model directories."""
    s = _norm(path)
    name = path.name.lower()
    if name in {"models", "nllb-600m-ct2", "nllb-600m-tokenizer", "nllb-1.3b-ct2", "nllb-1.3b-tokenizer"}:
        return True
    if name.startswith("nllb-"):
        return True
    if s.endswith("\\translation_engine\\models") or s.endswith("/translation_engine/models"):
        return True
    if "\\translation_engine\\models\\" in s or "/translation_engine/models/" in s:
        return True
    if name == "model.bin" or name == "sentencepiece.bpe.model":
        return True
    return False


def remove(path: Path) -> bool:
    """Remove file/dir safely. Returns True if something was removed."""
    try:
        p = Path(path)
        if not p.exists() and not p.is_symlink():
            return False
        if _is_protected_model(p):
            return False
        if p.is_symlink() or p.is_file():
            p.unlink(missing_ok=True)
        elif p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        return True
    except Exception:
        return False


def remove_glob(base: Path, pattern: str) -> int:
    count = 0
    try:
        if not base.exists():
            return 0
        for p in sorted(base.glob(pattern), key=lambda x: str(x).lower()):
            if remove(p):
                count += 1
    except Exception:
        pass
    return count


def main() -> int:
    removed = 0

    # C:\Users\shoad\AppData\Roaming\Slide Diction*
    removed += remove_glob(APPDATA, APP_NAME + "*")
    # C:\Users\shoad\AppData\Local\Slide Diction*
    removed += remove_glob(LOCALAPPDATA, APP_NAME + "*")

    # C:\Users\shoad\Downloads\Slide Diction Classroom
    removed += 1 if remove(DOWNLOADS / "Slide Diction Classroom") else 0
    # C:\Users\shoad\Downloads\Slide Diction*
    removed += remove_glob(DOWNLOADS, "Slide Diction*")

    # App-created caches. Works for Slide DictionFresh and E:\Slide Diction.
    seen = set()
    for root in APP_ROOTS:
        try:
            root = root.resolve()
        except OSError:
            root = Path(root)
        if _norm(root) in seen or not root.exists():
            continue
        seen.add(_norm(root))

        # Slide DictionFresh\__pycache__ / E:\Slide Diction\__pycache__
        removed += 1 if remove(root / "__pycache__") else 0
        # Slide DictionFresh\translation_engine\__pycache__
        removed += 1 if remove(root / "translation_engine" / "__pycache__") else 0
        # Slide DictionFresh\classroom_extension\__pycache__
        removed += 1 if remove(root / "classroom_extension" / "__pycache__") else 0

        # Recursively remove every __pycache__ under app root.
        try:
            for cache in list(root.rglob("__pycache__")):
                if remove(cache):
                    removed += 1
        except OSError:
            pass

        # translation_engine\cache (translation cache; NOT NLLB model)
        tx_cache = root / "translation_engine" / "cache"
        if tx_cache.exists():
            for child in list(tx_cache.iterdir()):
                if remove(child):
                    removed += 1
            # Keep empty cache folder; app will recreate DB. Removing it is also safe.
            # We intentionally do NOT touch translation_engine\models.
        removed += 1 if remove(tx_cache) else 0

    print(f"Slide Diction reset done. Removed {removed} app-data/cache item(s).")
    print("Actual software was not deleted.")
    print("NLLB model/tokenizer was not deleted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())



