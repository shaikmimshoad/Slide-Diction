#!/usr/bin/env python3
"""
Slide Diction - offline English -> Bangla PDF translator that keeps the original layout.

Pipeline
  1. Extract text blocks with position / size / colour   (PyMuPDF)
     (scanned pages -> offline OCR with RapidOCR)
  2. Split into paragraphs, bullets and sentences
  3. Protect glossary terms, URLs, e-mails, code words    (placeholders)
  4. Translate offline                                    (NLLB-200 via CTranslate2)
  5. Restore protected terms, clean up Bangla punctuation
  6. Remove native PDF text with transparent text-only redactions; use OpenCV
     only for scanned pages whose lettering is part of the page image
  7. Write Bangla into the original text panel when one exists; otherwise use
     the original text box. Move a whole block to a continuation page if needed.

First run downloads the model, tokenizer and fonts into ./models and ./fonts.
After that everything works without internet.

Usage
  python slidediction_translate.py lecture1.pdf lecture2.pdf -o translated
  python slidediction_translate.py slides.pdf --time-limit 30      # minutes
  python slidediction_translate.py slides.pdf --engine mock        # layout test, no model
"""
from __future__ import annotations

import argparse
import csv
import gc
import html
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import pymupdf as fitz  # PyMuPDF >= 1.24.3 (insert_htmlbox)

# Keep Hugging Face output clean; no token is required for public model repos,
# but authenticated users get higher rate limits. Do not fake/set HF_TOKEN.
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("HF_HUB_VERBOSITY", "error")
os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "120")
os.environ.setdefault("HF_HUB_ETAG_TIMEOUT", "60")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

log = logging.getLogger("slidediction")

APP_DIR = Path(__file__).resolve().parent
MODELS_DIR = APP_DIR / "models"
FONTS_DIR = APP_DIR / "fonts"
CACHE_DB = APP_DIR / "cache" / "translations.sqlite"
DEFAULT_GLOSSARY = APP_DIR / "glossary.csv"
OUT_PREFIX = "Slide Diction"

# --------------------------------------------------------------------------- #
# 0. Model + font management (downloads on first run)
# --------------------------------------------------------------------------- #
MODELS = {
    "600M": {
        "original": "facebook/nllb-200-distilled-600M",
        # pre-converted CTranslate2 int8 copies (tried in order)
        "ct2": [
            "JustFrederik/nllb-200-distilled-600M-ct2-int8",
            "entai2965/nllb-200-distilled-600M-ctranslate2",
        ],
    },
    "1.3B": {
        "original": "facebook/nllb-200-distilled-1.3B",
        "ct2": ["JustFrederik/nllb-200-distilled-1.3B-ct2-int8"],
    },
}

FONT_URLS = {
    "HindSiliguri-Regular.ttf": "https://github.com/google/fonts/raw/main/ofl/hindsiliguri/HindSiliguri-Regular.ttf",
    "HindSiliguri-Bold.ttf": "https://github.com/google/fonts/raw/main/ofl/hindsiliguri/HindSiliguri-Bold.ttf",
}


def ensure_fonts() -> None:
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    for name, url in FONT_URLS.items():
        dst = FONTS_DIR / name
        if dst.exists() and dst.stat().st_size > 50_000:
            continue
        log.info("Downloading font %s ...", name)
        try:
            urllib.request.urlretrieve(url, dst)
        except Exception as e:  # fall back to a system font (Windows: Nirmala UI)
            log.warning("Font download failed (%s).", e)
            win = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
            fallback = {"HindSiliguri-Regular.ttf": "Nirmala.ttf", "HindSiliguri-Bold.ttf": "NirmalaB.ttf"}[name]
            if (win / fallback).exists():
                shutil.copy(win / fallback, dst)
            else:
                raise RuntimeError(
                    f"No Bangla font available. Put {name} (any Bangla TTF) into {FONTS_DIR}"
                ) from e


def ensure_model(size: str = "600M") -> tuple[Path, Path]:
    """Return (ct2_model_dir, tokenizer_dir); download/convert on first run."""
    from huggingface_hub import snapshot_download

    spec = MODELS[size]
    ct2_dir = MODELS_DIR / f"nllb-{size}-ct2"
    tok_dir = MODELS_DIR / f"nllb-{size}-tokenizer"
    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    if not (ct2_dir / "model.bin").exists():
        done = False
        for repo in spec["ct2"]:
            try:
                log.info("Downloading translation model %s (first run only) ...", repo)
                snapshot_download(repo, local_dir=str(ct2_dir))
                done = (ct2_dir / "model.bin").exists()
                if done:
                    break
            except Exception as e:
                log.warning("  could not use %s: %s", repo, e)
        if not done:
            log.info("Pre-converted model unavailable -> converting %s locally (needs torch + transformers)",
                     spec["original"])
            try:
                from ctranslate2.converters import TransformersConverter

                TransformersConverter(spec["original"]).convert(str(ct2_dir), quantization="int8", force=True)
            except ImportError as e:
                raise RuntimeError(
                    "Model download failed and local conversion needs: pip install torch transformers"
                ) from e

    if not (tok_dir / "sentencepiece.bpe.model").exists():
        log.info("Downloading tokenizer files ...")
        snapshot_download(
            spec["original"],
            local_dir=str(tok_dir),
            allow_patterns=["sentencepiece.bpe.model", "tokenizer*", "special_tokens_map.json", "config.json"],
        )
    return ct2_dir, tok_dir


# --------------------------------------------------------------------------- #
# 1. Glossary
# --------------------------------------------------------------------------- #
class Glossary:
    """CSV with two columns: english,bangla.  Empty bangla = keep the English term."""

    def __init__(self) -> None:
        self.terms: dict[str, str] = {}
        self._rx: Optional[re.Pattern] = None

    def load(self, path: Path) -> "Glossary":
        if not path.exists():
            log.warning("Glossary %s not found - continuing without it", path)
            return self
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.reader(f):
                if not row or not row[0].strip() or row[0].lstrip().startswith("#"):
                    continue
                en = row[0].strip()
                bn = row[1].strip() if len(row) > 1 else ""
                self.terms[en.lower()] = bn or en  # keep-English when bangla empty
        self._rx = None
        log.info("Glossary: %d terms", len(self.terms))
        return self

    def exact(self, text: str) -> Optional[str]:
        return self.terms.get(re.sub(r"[\s:.]+$", "", text.strip()).lower())

    def _regex(self) -> Optional[re.Pattern]:
        if self._rx is None and self.terms:
            keys = sorted(self.terms, key=len, reverse=True)
            self._rx = re.compile(
                r"(?<![\w])(" + "|".join(re.escape(k) for k in keys) + r")(?:s|es)?(?![\w])", re.I
            )
        return self._rx


_URL = re.compile(r"(https?://\S+|www\.\S+|[\w.+-]+@[\w-]+\.[\w.-]+)")
_CODE = re.compile(r"\b(?:[A-Za-z_]+\(\)|[a-z]+(?:[A-Z][a-z0-9]+)+|[A-Za-z]+_[A-Za-z0-9_]+)\b")
_PH = re.compile(r"\[\s*T\s*(\d+)\s*\]")


def protect(text: str, gl: Glossary) -> tuple[str, dict[int, str]]:
    """Replace glossary terms / URLs / code-words with [T1] placeholders."""
    mapping: dict[int, str] = {}

    def sub_with(value_fn):
        def _f(m: re.Match) -> str:
            n = len(mapping) + 1
            mapping[n] = value_fn(m)
            return f"[T{n}]"
        return _f

    text = _URL.sub(sub_with(lambda m: m.group(0)), text)
    text = _CODE.sub(sub_with(lambda m: m.group(0)), text)
    rx = gl._regex()
    if rx:
        text = rx.sub(sub_with(lambda m: gl.terms[m.group(1).lower()]), text)
    return text, mapping


def restore(text: str, mapping: dict[int, str]) -> Optional[str]:
    """Put protected values back. Returns None if the model lost a placeholder."""
    found = [int(n) for n in _PH.findall(text)]
    if sorted(found) != sorted(mapping):
        return None
    return _PH.sub(lambda m: mapping[int(m.group(1))], text)


# --------------------------------------------------------------------------- #
# 2. Translation engines + cache
# --------------------------------------------------------------------------- #
class Cache:
    def __init__(self, path: Path = CACHE_DB) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS t (engine TEXT, src TEXT, bn TEXT, PRIMARY KEY(engine, src))")

    def get(self, engine: str, src: str) -> Optional[str]:
        r = self.db.execute("SELECT bn FROM t WHERE engine=? AND src=?", (engine, src)).fetchone()
        return r[0] if r else None

    def put(self, engine: str, src: str, bn: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO t VALUES (?,?,?)", (engine, src, bn))

    def commit(self) -> None:
        self.db.commit()


class NLLBTranslator:
    name = "nllb"

    def __init__(self, size: str = "600M", device: str = "auto", threads: int = 0) -> None:
        import ctranslate2
        import transformers

        ct2_dir, tok_dir = ensure_model(size)
        self.name = f"nllb-{size}"
        self.tok = transformers.AutoTokenizer.from_pretrained(str(tok_dir), src_lang="eng_Latn")
        self._ct2_dir = ct2_dir
        self._device = device
        self._threads = threads or max(1, (os.cpu_count() or 4) // 2)
        self.tr = ctranslate2.Translator(
            str(ct2_dir), device=device, compute_type="auto", intra_threads=self._threads,
        )

    def restart(self) -> None:
        """Release and reload the local inference runtime at a 10-page boundary."""
        import ctranslate2
        old = self.tr
        del self.tr
        del old
        gc.collect()
        self.tr = ctranslate2.Translator(
            str(self._ct2_dir), device=self._device, compute_type="auto",
            intra_threads=self._threads,
        )

    def translate(self, sentences: list[str], beam: int = 4, batch: int = 4) -> list[str]:
        """Translate without tokenizer truncation; retry smaller batches on failure."""
        out: list[str] = []
        # Keep the inference batch deliberately small to reduce RAM/VRAM spikes.
        for offset in range(0, len(sentences), max(1, batch)):
            part = sentences[offset:offset + max(1, batch)]
            encoded = [self.tok.encode(s, truncation=False) for s in part]
            if any(len(ids) > 480 for ids in encoded):
                raise ValueError("Internal translation chunk exceeds 480 tokens; split it before inference")
            toks = [self.tok.convert_ids_to_tokens(ids) for ids in encoded]
            try:
                res = self.tr.translate_batch(
                    toks, target_prefix=[["ben_Beng"]] * len(toks), beam_size=beam,
                    max_decoding_length=512, repetition_penalty=1.1,
                    max_batch_size=max(1, batch),
                )
                if len(res) != len(part):
                    raise RuntimeError(f"Model returned {len(res)} results for {len(part)} inputs")
                for r in res:
                    ids = self.tok.convert_tokens_to_ids(r.hypotheses[0][1:])
                    out.append(self.tok.decode(ids, skip_special_tokens=True).strip())
            except Exception:
                # A batch-level failure is retried one sentence at a time so one
                # problematic item cannot silently discard its neighbours.
                for ids in toks:
                    res_one = self.tr.translate_batch(
                        [ids], target_prefix=[["ben_Beng"]], beam_size=beam,
                        max_decoding_length=512, repetition_penalty=1.1, max_batch_size=1,
                    )
                    if len(res_one) != 1 or not res_one[0].hypotheses:
                        raise RuntimeError("Translation model returned no result for an input sentence")
                    out_ids = self.tok.convert_tokens_to_ids(res_one[0].hypotheses[0][1:])
                    out.append(self.tok.decode(out_ids, skip_special_tokens=True).strip())
        if len(out) != len(sentences):
            raise RuntimeError(f"Translation count mismatch: {len(out)} results for {len(sentences)} inputs")
        return out



class MockTranslator:
    """Layout testing without any model: returns Bangla text of similar length."""
    name = "mock"
    _w = ["à¦à¦Ÿà¦¿", "à¦à¦•à¦Ÿà¦¿", "à¦ªà¦°à§€à¦•à§à¦·à¦¾à¦®à§‚à¦²à¦•", "à¦…à¦¨à§à¦¬à¦¾à¦¦", "à¦¯à§‡à¦–à¦¾à¦¨à§‡", "à¦¬à¦¾à¦‚à¦²à¦¾", "à¦²à§‡à¦–à¦¾", "à¦¸à§à¦²à¦¾à¦‡à¦¡à§‡à¦°", "à¦¨à¦•à¦¶à¦¾", "à¦ à¦¿à¦•", "à¦¥à¦¾à¦•à§‡"]

    def translate(self, sentences: list[str], **_) -> list[str]:
        res = []
        for s in sentences:
            n = max(1, round(len(s.split()) * 1.1))
            res.append(" ".join(self._w[i % len(self._w)] for i in range(n)) + "à¥¤")
        return res


_SENT = re.compile(r'(?<=[.!?])\s+(?=[A-Z0-9"â€œ(\[])')
_BN_DIGITS = str.maketrans("0123456789", "à§¦à§§à§¨à§©à§ªà§«à§¬à§­à§®à§¯")


def _split_long_text(text: str, tokenizer, max_tokens: int = 220) -> list[str]:
    """Split long prose at sentence/word boundaries without dropping any text."""
    text = text.strip()
    if not text:
        return []
    if len(tokenizer.encode(text, truncation=False)) <= max_tokens:
        return [text]
    sentences = [x.strip() for x in re.split(r'(?<=[.!?à¥¤])\s+', text) if x.strip()]
    if not sentences:
        sentences = [text]
    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        if len(tokenizer.encode(sentence, truncation=False)) > max_tokens:
            words = sentence.split()
            piece = ""
            for word in words:
                candidate = (piece + " " + word).strip()
                if piece and len(tokenizer.encode(candidate, truncation=False)) > max_tokens:
                    chunks.append(piece); piece = word
                else:
                    piece = candidate
            if piece:
                if current:
                    chunks.append(current); current = ""
                chunks.append(piece)
            continue
        candidate = (current + " " + sentence).strip()
        if current and len(tokenizer.encode(candidate, truncation=False)) > max_tokens:
            chunks.append(current); current = sentence
        else:
            current = candidate
    if current:
        chunks.append(current)
    # Defensive invariant: reconstructed source must contain every original word.
    if " ".join(" ".join(chunks).split()) != " ".join(text.split()):
        raise RuntimeError("Long-text splitter failed its content-preservation check")
    return chunks


class Engine:
    def __init__(self, translator, glossary: Glossary, cache: Optional[Cache], bn_digits: bool = False):
        self.t, self.gl, self.cache, self.bn_digits = translator, glossary, cache, bn_digits

    def _post(self, s: str) -> str:
        s = re.sub(r"\s+", " ", s).strip()
        s = re.sub(r"\s+([,;:!?à¥¤])", r"\1", s)
        s = re.sub(r"(?<=[\u0980-\u09FF])\.(?=\s|$)", "à¥¤", s)  # Bangla full stop
        return s.translate(_BN_DIGITS) if self.bn_digits else s

    def _raw(self, srcs: list[str]) -> list[str]:
        """Translate (cache-aware) a list of already-protected sentences."""
        res: dict[str, str] = {}
        todo: list[str] = []
        for s in dict.fromkeys(srcs):
            hit = self.cache.get(self.t.name, s) if self.cache else None
            if hit is not None:
                res[s] = hit
            else:
                todo.append(s)
        if todo:
            translated = self.t.translate(todo)
            if len(translated) != len(todo):
                raise RuntimeError(f"Translation count mismatch: {len(translated)} results for {len(todo)} inputs")
            for source, bangla in zip(todo, translated):
                if not bangla or not bangla.strip():
                    raise RuntimeError("Translation model returned an empty result; the text was not silently skipped")
                res[source] = bangla
                if self.cache:
                    self.cache.put(self.t.name, source, bangla)
            if self.cache:
                self.cache.commit()
        return [res[s] for s in srcs]

    @staticmethod
    def _prep(text: str) -> str:
        words = text.split()
        if len(words) > 1 and text.isupper():  # ALL CAPS headings confuse the model
            return text.capitalize()
        return text

    def translate_texts(self, texts: list[str]) -> list[str]:
        results: list[Optional[str]] = [None] * len(texts)
        jobs: list[tuple[int, int, str, dict]] = []  # (text idx, sentence idx, protected, mapping)
        n_sent = [0] * len(texts)
        for i, t in enumerate(texts):
            ex = self.gl.exact(t)
            if ex:
                results[i] = ex
                continue
            sents = [s for s in _SENT.split(self._prep(t)) if s.strip()]
            safe_sents: list[str] = []
            tokenizer = getattr(self.t, "tok", None)
            for sentence in sents:
                safe_sents.extend(_split_long_text(sentence, tokenizer) if tokenizer is not None else [sentence])
            n_sent[i] = len(safe_sents)
            for j, sentence in enumerate(safe_sents):
                p, m = protect(sentence, self.gl)
                jobs.append((i, j, p, m))

        raw = self._raw([j[2] for j in jobs])
        if len(raw) != len(jobs):
            raise RuntimeError(f"Internal result mismatch: {len(raw)} translations for {len(jobs)} text chunks")
        out: dict[tuple[int, int], str] = {}
        retry: list[tuple[int, int, str]] = []
        for (i, j, p, m), r in zip(jobs, raw):
            fixed = restore(r, m)
            if fixed is None:  # model damaged a placeholder -> retry without protection
                retry.append((i, j, _PH.sub(lambda mm: m[int(mm.group(1))], p)))
            else:
                out[(i, j)] = fixed
        if retry:
            retry_results = self._raw([x[2] for x in retry])
            if len(retry_results) != len(retry):
                raise RuntimeError("Protected-term retry returned an incomplete result set")
            for (i, j, _), r in zip(retry, retry_results):
                out[(i, j)] = r
        for i in range(len(texts)):
            if results[i] is None:
                results[i] = self._post(" ".join(out.get((i, j), "") for j in range(n_sent[i])))
        return results  # type: ignore[return-value]


# --------------------------------------------------------------------------- #
# 3. Extraction
# --------------------------------------------------------------------------- #
_BULLET = re.compile(r"^\s*((?:\(\s*\d{1,3}\s*\)|\d{1,3}[.)]|\(\s*[A-Za-zivxlcdmIVXLCDM]+\s*\)|[A-Za-zivxlcdmIVXLCDM][.)])|[â€¢â—â–ªâ—¦â—‹â– â–¡â–¶â–ºâ€£Â·*\-â€“â€”â—†â™¦â–â˜â˜‘âœ“])\s*")
_BULLET_CHARS = set("â€¢â—â–ªâ—¦â—‹â– â–¡â–¶â–ºâ€£Â·*-â€“â€”â—†â™¦â–â˜â˜‘âœ“")
_BN = re.compile(r"[\u0980-\u09FF]")

# Mathematical expressions are content, not prose. Keep them exactly as authored.
_MATH_CHARS = set("=+*/^_â‰¤â‰¥â‰ â‰ˆâˆ‘âˆ«âˆâˆšâˆžâ†’â†”âŠ•âŠ—Â¬â€²'")
def _is_math_or_formula(text: str) -> bool:
    """Return True only for compact symbolic expressions, not ordinary prose."""
    t = re.sub(r"\s+", "", text)
    if not t:
        return False
    # A real equation/Boolean expression has a symbolic operator. Do not treat
    # apostrophes in ordinary English (it's, gate's) as mathematical operators.
    if re.search(r"[=+*/^_â‰¤â‰¥â‰ â‰ˆâˆ‘âˆ«âˆâˆšâˆžâ†’â†”âŠ•âŠ—Â¬]", t):
        return bool(re.search(r"[A-Za-z0-9]", t))
    # Compact Boolean complements such as A'B, A' + B, or AÌ…B.
    if len(t) <= 32 and re.fullmatch(r"[A-Z0-9()'.Â·Ì…]+", t):
        return bool(re.search(r"[A-Z]", t) and re.search(r"['Ì…Â·.]", t))
    return False


def _table_regions(page: fitz.Page) -> list[fitz.Rect]:
    """Return detected table bounds so cell contents/grid data are never flattened."""
    try:
        finder = page.find_tables()
        return [fitz.Rect(t.bbox) for t in finder.tables]
    except Exception:
        return []


def _remove_table_units(units: list[Unit], page: fitz.Page) -> list[Unit]:
    regions = _table_regions(page)
    if not regions:
        return units
    kept = []
    for u in units:
        area = max(u.bbox.get_area(), 1)
        covered = max((u.bbox & r).get_area() / area for r in regions)
        if covered < 0.15:
            kept.append(u)
    return kept


@dataclass
class Unit:
    bbox: fitz.Rect
    text: str
    size: float
    color: int = 0
    bold: bool = False
    italic: bool = False
    align: str = "left"
    bullet: str = ""
    ocr: bool = False


def _line_text(line: dict) -> str:
    return "".join(s["text"] for s in line["spans"]).strip()


def extract_units(page: fitz.Page) -> list[Unit]:
    d = page.get_text("dict", flags=fitz.TEXT_MEDIABOX_CLIP)
    units: list[Unit] = []
    pw = page.rect.width
    for b in d["blocks"]:
        if b["type"] != 0:
            continue
        lines = [l for l in b["lines"] if abs(l["dir"][1]) < 0.1 and l["dir"][0] > 0 and _line_text(l)]
        if not lines:
            continue
        # --- split block into paragraphs ------------------------------------
        paras: list[list[dict]] = [[lines[0]]]
        bw = b["bbox"][2] - b["bbox"][0]
        for prev, cur in zip(lines, lines[1:]):
            size = max(s["size"] for s in cur["spans"])
            gap = cur["bbox"][1] - prev["bbox"][3]
            new_bullet = bool(_BULLET.match(_line_text(cur))) or _line_text(cur)[:1] in _BULLET_CHARS
            short_end = (_line_text(prev)[-1:] in ".!?:") and (prev["bbox"][2] - prev["bbox"][0] < 0.8 * bw)
            if new_bullet or gap > 0.55 * size or short_end:
                paras.append([cur])
            else:
                paras[-1].append(cur)
        for pl in paras:
            parts = []
            for l in pl:
                t = _line_text(l)
                if parts and parts[-1].endswith("-") and t[:1].islower():
                    parts[-1] = parts[-1][:-1] + t
                else:
                    parts.append(t)
            text = " ".join(parts)
            bullet = ""
            m = _BULLET.match(text)
            if m or text[:1] in _BULLET_CHARS:
                bullet = (m.group(1) if m else text[0]).strip()
                text = text[m.end():] if m else text[1:].strip()
            letters = re.findall(r"[A-Za-z]", text)
            if len(letters) < 2 or _BN.search(text) or _is_math_or_formula(text):
                continue
            spans = [s for l in pl for s in l["spans"] if s["text"].strip() and s["text"].strip() not in _BULLET_CHARS]
            if not spans:
                continue
            dom = max(spans, key=lambda s: len(s["text"].strip()))
            rect = fitz.Rect(pl[0]["bbox"])
            for l in pl[1:]:
                rect |= fitz.Rect(l["bbox"])
            align = "left"
            centers = [(l["bbox"][0] + l["bbox"][2]) / 2 for l in pl]
            lefts = [l["bbox"][0] for l in pl]
            if len(pl) >= 2 and max(centers) - min(centers) < 0.03 * rect.width and max(lefts) - min(lefts) > 0.04 * rect.width:
                align = "center"
            elif len(pl) == 1 and abs((rect.x0 + rect.x1) / 2 - pw / 2) < 0.02 * pw and rect.width < 0.85 * pw:
                align = "center"
            units.append(Unit(rect, text, dom["size"], dom["color"], bool(dom["flags"] & 16) or "bold" in dom["font"].lower(),
                              bool(dom["flags"] & 2), align, bullet))
    return units


def _filled_shape_container(page: fitz.Page, bbox: fitz.Rect) -> Optional[fitz.Rect]:
    """Return the smallest non-white filled vector shape containing a text block."""
    area = max(bbox.get_area(), 1.0)
    candidates: list[tuple[float, fitz.Rect]] = []
    try:
        drawings = page.get_drawings()
    except Exception:
        return None
    for drawing in drawings:
        fill = drawing.get("fill")
        if fill is None:
            continue
        try:
            rgb = tuple(float(c) for c in fill[:3])
        except Exception:
            continue
        if len(rgb) < 3 or (min(rgb) > 0.88 and max(rgb) - min(rgb) < 0.08):
            continue
        rect = fitz.Rect(drawing.get("rect", (0, 0, 0, 0)))
        if rect.is_empty or not rect.contains(bbox):
            continue
        ratio = rect.get_area() / area
        # Only use compact label/title cards as containers. A full-width banner
        # should not swallow a title's original left/right alignment.
        width_ratio = rect.width / max(bbox.width, 1.0)
        height_ratio = rect.height / max(bbox.height, 1.0)
        aspect = rect.width / max(rect.height, 1.0)
        if (1.15 <= ratio <= 15 and 1.0 < width_ratio <= 7.0
                and 1.0 < height_ratio <= 4.0 and aspect <= 6.5):
            candidates.append((ratio, rect))
    return min(candidates, key=lambda item: item[0])[1] if candidates else None


def group_units_by_container(page: fitz.Page, units: list[Unit]) -> list[Unit]:
    """Join separate lines that belong to the same filled slide label/title panel."""
    groups: dict[tuple[float, float, float, float], list[Unit]] = {}
    containers: dict[tuple[float, float, float, float], fitz.Rect] = {}
    untouched: list[Unit] = []
    for unit in units:
        container = _filled_shape_container(page, unit.bbox)
        if container is None:
            untouched.append(unit)
            continue
        key = tuple(round(v, 1) for v in container)
        groups.setdefault(key, []).append(unit)
        containers[key] = container

    merged = list(untouched)
    for key, group in groups.items():
        group.sort(key=lambda u: (u.bbox.y0, u.bbox.x0))
        if len(group) == 1:
            only = group[0]
            panel = containers[key]
            center = (only.bbox.x0 + only.bbox.x1) / 2
            is_centered = abs(center - (panel.x0 + panel.x1) / 2) < panel.width * 0.15
            if is_centered:
                only = Unit(only.bbox, only.text, only.size, only.color, only.bold,
                            only.italic, "center", only.bullet, only.ocr)
            merged.append(only)
            continue
        text = " ".join(u.text.strip() for u in group if u.text.strip())
        bbox = fitz.Rect(group[0].bbox)
        for unit in group[1:]:
            bbox |= unit.bbox
        style = max(group, key=lambda u: u.size)
        panel = containers[key]
        panel_center = (panel.x0 + panel.x1) / 2
        centers = [(u.bbox.x0 + u.bbox.x1) / 2 for u in group]
        is_centered = all(abs(c - panel_center) < panel.width * 0.15 for c in centers)
        merged.append(Unit(
            bbox=bbox, text=text, size=style.size, color=style.color,
            bold=any(u.bold for u in group), italic=any(u.italic for u in group),
            align="center" if is_centered else style.align,
            bullet=next((u.bullet for u in group if u.bullet), ""),
            ocr=any(u.ocr for u in group),
        ))
    return sorted(merged, key=lambda u: (round(u.bbox.y0, 1), u.bbox.x0))


def ocr_units(page: fitz.Page, dpi: int = 200) -> list[Unit]:
    """Offline OCR for scanned pages (RapidOCR ships its ONNX models inside the wheel)."""
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        from rapidocr import RapidOCR  # newer package name
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, 3)
    res = RapidOCR()(img)
    items = res[0] if isinstance(res, tuple) else getattr(res, "to_json", lambda: [])()
    z = dpi / 72
    raw = []
    for box, text, score in items or []:
        xs, ys = [p[0] for p in box], [p[1] for p in box]
        r = fitz.Rect(min(xs) / z, min(ys) / z, max(xs) / z, max(ys) / z)
        if float(score) > 0.5 and re.search(r"[A-Za-z]{2}", text):
            raw.append((r, text.strip()))
    raw.sort(key=lambda a: (round(a[0].y0 / 4), a[0].x0))
    merged: list[list] = []
    for r, t in raw:  # merge consecutive lines of one paragraph
        if merged:
            pr, pt = merged[-1]
            h = r.height
            if 0 <= r.y0 - pr.y1 < 0.6 * h and abs(r.x0 - pr.x0) < 1.5 * h and 0.7 < r.height / max(pr.height / pt.count("\n").__add__(1), 1) < 1.4:
                merged[-1] = [pr | r, pt + "\n" + t]
                continue
        merged.append([r, t])
    return [Unit(r, t.replace("\n", " "), max(6.0, r.height / (t.count("\n") + 1) * 0.8), ocr=True) for r, t in merged]


# --------------------------------------------------------------------------- #
# 4. Rendering
# --------------------------------------------------------------------------- #
FONT_CSS = (
    "@font-face{font-family:bn;src:url('HindSiliguri-Regular.ttf');}"
    "@font-face{font-family:bn;font-weight:bold;src:url('HindSiliguri-Bold.ttf');}"
    "p{font-family:bn;margin:0;padding:0;}"
)


def _html(u: Unit, bn: str, size: float) -> str:
    col = "#%06x" % u.color
    bullet = ""
    if u.bullet:
        bullet = u.bullet + " "
    return (
        f'<p style="text-align:{u.align};color:{col};font-size:{size:.2f}pt;line-height:1.3;'
        f'font-weight:{"bold" if u.bold else "normal"};font-style:{"italic" if u.italic else "normal"}">'
        f"{html.escape(bullet + bn)}</p>"
    )


# A translated text block must stay inside its own source region.  If it does not
# fit at a readable size, the WHOLE block goes to a continuation page.  We never
# enlarge it into a neighbouring label or place only a clipped prefix on page 1.
MIN_SOURCE_SCALE = 0.68
CONTINUATION_SCALE = 0.72
CONT_MARGIN_X = 42.0
CONT_MARGIN_TOP = 62.0
CONT_MARGIN_BOTTOM = 42.0
SOURCE_RENDER_DPI = 300
SOURCE_TEXT_MASK_PAD_PT = 1.15
SOURCE_TEXT_BOX_PAD_X = 0.8
SOURCE_TEXT_BOX_PAD_Y = 1.6


def _make_clean_background(source_page: fitz.Page, units: list[Unit], dpi: int) -> bytes:
    """Rasterize the source page and remove all translated text in one global pass.

    A single page-wide mask avoids the white seams/smudges caused by separate tiny
    inpaint patches on gradient shapes (for example, blue PowerPoint label boxes).
    The background is kept at 300 DPI; translated text is added as vector text later.
    """
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError(
            "OpenCV is required for clean background restoration. "
            "Install the packages from requirements.txt."
        ) from exc

    scale = dpi / 72.0
    pix = source_page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
    image = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    if pix.n == 4:
        image = cv2.cvtColor(image, cv2.COLOR_RGBA2RGB)
    else:
        image = image[:, :, :3].copy()

    mask = np.zeros((pix.height, pix.width), dtype=np.uint8)
    pad = SOURCE_TEXT_MASK_PAD_PT * scale
    page_rect = source_page.rect
    for unit in units:
        rect = fitz.Rect(unit.bbox) & page_rect
        if rect.is_empty or rect.width <= 0 or rect.height <= 0:
            continue
        x0 = max(0, int(np.floor((rect.x0 - page_rect.x0) * scale - pad)))
        y0 = max(0, int(np.floor((rect.y0 - page_rect.y0) * scale - pad)))
        x1 = min(pix.width - 1, int(np.ceil((rect.x1 - page_rect.x0) * scale + pad)))
        y1 = min(pix.height - 1, int(np.ceil((rect.y1 - page_rect.y0) * scale + pad)))
        if x1 > x0 and y1 > y0:
            cv2.rectangle(mask, (x0, y0), (x1, y1), 255, thickness=-1)

    if np.any(mask):
        # Telea works well for short text strokes over smooth PowerPoint fills and
        # gradients. All masks are inpainted together so neighbouring patches blend.
        image = cv2.inpaint(image, mask, 4, cv2.INPAINT_TELEA)

    ok, encoded = cv2.imencode('.png', cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
    if not ok:
        raise RuntimeError("Could not encode the cleaned page background")
    return encoded.tobytes()


def _source_text_rect(source_page: fitz.Page, unit: Unit) -> tuple[fitz.Rect, bool]:
    """Use the original filled panel when available; otherwise stay near the glyph box."""
    page_rect = source_page.rect
    panel = _filled_shape_container(source_page, unit.bbox)
    if panel is not None:
        inset_x = min(5.0, panel.width * 0.035)
        inset_y = min(3.5, panel.height * 0.10)
        rect = fitz.Rect(panel.x0 + inset_x, panel.y0 + inset_y,
                         panel.x1 - inset_x, panel.y1 - inset_y) & page_rect
        if rect.width >= unit.bbox.width * 0.75 and rect.height >= unit.bbox.height * 0.65:
            return rect, True

    rect = fitz.Rect(
        max(page_rect.x0 + 2, unit.bbox.x0 - SOURCE_TEXT_BOX_PAD_X),
        max(page_rect.y0 + 2, unit.bbox.y0 - SOURCE_TEXT_BOX_PAD_Y),
        min(page_rect.x1 - 2, unit.bbox.x1 + SOURCE_TEXT_BOX_PAD_X),
        min(page_rect.y1 - 2, unit.bbox.y1 + SOURCE_TEXT_BOX_PAD_Y),
    )
    return rect, unit.align == "center"


def render_page(source_page: fitz.Page, page: fitz.Page, units: list[Unit],
                bn_texts: list[str], arch: fitz.Archive,
                inpaint: str = "auto", raster_background: bool = False) -> list[tuple[Unit, str]]:
    """Render one normal-sized translated page and return whole blocks that overflow.

    Native PDFs use transparent text-only redactions, preserving vector artwork and
    gradients exactly. Scanned pages use a cleaned raster background. Translated text
    is kept vector-based and stays inside its original text region; oversized blocks
    move whole to continuation pages rather than overlapping nearby objects.
    """
    if len(units) != len(bn_texts):
        raise RuntimeError(
            f"Translation engine returned {len(bn_texts)} results for {len(units)} text blocks"
        )

    # If the engine returns an empty string, leave that source block visible in the
    # raster background rather than erasing it or moving untranslated text elsewhere.
    translatable = [(unit, text) for unit, text in zip(units, bn_texts)
                    if text and text.strip()]
    mask_units = [unit for unit, _ in translatable]
    if raster_background:
        background = _make_clean_background(source_page, mask_units, SOURCE_RENDER_DPI)
        page.insert_image(page.rect, stream=background, overlay=True)
    elif mask_units:
        # Remove only the original glyphs. Do not paint over the panel fill, shadows,
        # gradients, borders, diagrams, or other vector artwork underneath them.
        for unit in mask_units:
            rect = fitz.Rect(unit.bbox)
            rect.x0 -= 0.65
            rect.y0 -= 0.65
            rect.x1 += 0.65
            rect.y1 += 0.65
            page.add_redact_annot(rect, fill=False)
        try:
            page.apply_redactions(
                images=fitz.PDF_REDACT_IMAGE_NONE,
                graphics=fitz.PDF_REDACT_LINE_ART_NONE,
            )
        except TypeError:
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)

    overflow: list[tuple[Unit, str]] = []
    scratch = fitz.open()
    test_page = scratch.new_page(width=page.rect.width, height=page.rect.height)

    for unit, translated in translatable:
        box, center_vertically = _source_text_rect(source_page, unit)
        size = max(6.0, unit.size * 0.88)

        # Measure in the exact same box before touching the output page.
        spare, scale = test_page.insert_htmlbox(
            box, _html(unit, translated, size), css=FONT_CSS, archive=arch,
            scale_low=MIN_SOURCE_SCALE,
        )
        if spare >= 0 and scale >= MIN_SOURCE_SCALE:
            render_box = box
            if center_vertically and spare > 1.0:
                shift = max(0.0, (spare - 1.0) / 2.0)
                render_box = fitz.Rect(box.x0, box.y0 + shift,
                                       box.x1, box.y1 - shift)
            spare_out, scale_out = page.insert_htmlbox(
                render_box, _html(unit, translated, size), css=FONT_CSS, archive=arch,
                scale_low=MIN_SOURCE_SCALE,
            )
            if spare_out >= 0 and scale_out >= MIN_SOURCE_SCALE:
                continue

        # The complete block moves to a continuation page. No clipped prefix,
        # overlapping text, or half-translated label is left on the source page.
        overflow.append((unit, translated))

    scratch.close()
    return overflow


def _continuation_page(doc: fitz.Document, width: float, height: float,
                       source_page_number: int) -> fitz.Page:
    """Create a clean continuation sheet with the same page dimensions."""
    pg = doc.new_page(width=width, height=height)
    pg.draw_rect(pg.rect, color=None, fill=(1, 1, 1), overlay=False)
    pg.insert_text((CONT_MARGIN_X, 30), f"Continued from original page {source_page_number}",
                   fontname="helv", fontsize=10, color=(0.35, 0.35, 0.35))
    pg.draw_line((CONT_MARGIN_X, 42), (width - CONT_MARGIN_X, 42),
                 color=(0.78, 0.78, 0.78), width=0.6)
    return pg


def _measure_html_fit(width: float, height: float, unit: Unit, text: str,
                      size: float, arch: fitz.Archive, bullet: bool,
                      min_scale: float = CONTINUATION_SCALE) -> bool:
    """Measure a chunk in an isolated page so failed attempts do not leave marks."""
    tmp = fitz.open()
    tp = tmp.new_page(width=width, height=height)
    u = Unit(unit.bbox, unit.text, unit.size, unit.color, unit.bold, unit.italic,
             unit.align, unit.bullet if bullet else "", unit.ocr)
    spare, scale = tp.insert_htmlbox(fitz.Rect(0, 0, width, height), _html(u, text, size),
                                     css=FONT_CSS, archive=arch,
                                     scale_low=min_scale)
    tmp.close()
    return spare >= 0 and scale >= min_scale


def _largest_fitting_prefix(words: list[str], width: float, height: float,
                             unit: Unit, size: float, arch: fitz.Archive,
                             bullet: bool, min_scale: float = CONTINUATION_SCALE) -> int:
    """Find the largest word-boundary chunk that fits into one continuation box."""
    lo, hi, best = 1, len(words), 0
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = " ".join(words[:mid])
        if _measure_html_fit(width, height, unit, candidate, size, arch, bullet, min_scale):
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def render_continuations(doc: fitz.Document, source_width: float, source_height: float,
                         overflow: list[tuple[Unit, str]], arch: fitz.Archive,
                         source_page_number: int) -> list[fitz.Page]:
    """Place overflow text on one or more new pages of the source page's exact size."""
    made: list[fitz.Page] = []
    current: fitz.Page | None = None
    y = CONT_MARGIN_TOP
    x0, x1 = CONT_MARGIN_X, source_width - CONT_MARGIN_X
    usable_w = x1 - x0
    bottom = source_height - CONT_MARGIN_BOTTOM
    gap = 10.0

    def new_page() -> fitz.Page:
        nonlocal y
        pg = _continuation_page(doc, source_width, source_height, source_page_number)
        made.append(pg)
        y = CONT_MARGIN_TOP
        return pg

    for unit, translated in overflow:
        words = translated.split()
        if not words:
            continue
        size = max(9.0, min(18.0, unit.size * 0.92))
        first_chunk = True
        while words:
            if current is None:
                current = new_page()
            remaining_h = bottom - y
            if remaining_h < max(24.0, size * 1.8):
                current = new_page()
                remaining_h = bottom - y

            chunk_count = _largest_fitting_prefix(
                words, usable_w, remaining_h, unit, size, arch, first_chunk
            )
            if chunk_count == 0:
                # The current sheet may have only a small tail left; retry on a fresh sheet.
                if y > CONT_MARGIN_TOP + 1:
                    current = new_page()
                    continue
                # Extremely long unbroken tokens: split by characters rather than lose content.
                token = words[0]
                lo, hi, best_chars = 1, len(token), 0
                while lo <= hi:
                    mid = (lo + hi) // 2
                    piece = token[:mid]
                    if _measure_html_fit(usable_w, bottom - y, unit, piece, size, arch, first_chunk):
                        best_chars = mid
                        lo = mid + 1
                    else:
                        hi = mid - 1
                if best_chars == 0:
                    raise RuntimeError("A translated word could not fit on a standard-size continuation page")
                chunk_text = token[:best_chars]
                words[0] = token[best_chars:]
                if not words[0]:
                    words.pop(0)
            else:
                chunk_text = " ".join(words[:chunk_count])
                del words[:chunk_count]

            # Continuation sheets are white, so convert text originally intended
            # for dark/blue panels (often white lettering) to a readable dark tone.
            u = Unit(unit.bbox, unit.text, unit.size, 0x202020, unit.bold, unit.italic,
                     unit.align, unit.bullet if first_chunk else "", unit.ocr)
            box = fitz.Rect(x0, y, x1, bottom)
            spare, scale = current.insert_htmlbox(box, _html(u, chunk_text, size), css=FONT_CSS,
                                                  archive=arch, scale_low=CONTINUATION_SCALE)
            if spare < 0 or scale < CONTINUATION_SCALE:
                # Retry the chunk on a fresh sheet if the insertion result differs from measurement.
                current = new_page()
                box = fitz.Rect(x0, y, x1, bottom)
                spare, scale = current.insert_htmlbox(box, _html(u, chunk_text, size), css=FONT_CSS,
                                                      archive=arch, scale_low=CONTINUATION_SCALE)
                if spare < 0 or scale < CONTINUATION_SCALE:
                    raise RuntimeError("Could not place translated content on a continuation page")
            used = max(1.0, box.height - spare)
            y += used + gap
            first_chunk = False
            if words and y >= bottom - size:
                current = new_page()

    return made


# --------------------------------------------------------------------------- #
# 5. Document-level driver
# --------------------------------------------------------------------------- #
def pptx_to_pdf(src: Path, out_dir: Path) -> Path:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise RuntimeError("PPTX input needs LibreOffice (soffice) installed, or export the PPTX to PDF first")
    subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", str(out_dir), str(src)], check=True)
    return out_dir / (src.stem + ".pdf")


def output_name(src: Path) -> str:
    stem = src.stem
    return f"{stem}.pdf" if stem.upper().startswith(OUT_PREFIX) else f"{OUT_PREFIX}_{stem}.pdf"


def translate_pdf(src: Path, out_dir: Path, engine: Engine, ocr: str = "auto", inpaint: str = "auto",
                  time_limit_min: float = 0, progress: Optional[Callable[[int, int], None]] = None,
                  on_page: Optional[Callable[[int, list[fitz.Page]], None]] = None,
                  should_stop: Optional[Callable[[], bool]] = None) -> Optional[Path]:
    """Translate source pages, adding normal-sized continuation pages only when needed.

    Output order is grouped by source page: source page 1, its continuations, source
    page 2, its continuations, and so on. ``on_page`` receives each original page's
    translated page group and its output page indices for the side-by-side viewer.
    """
    src, out_dir = Path(src), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if src.suffix.lower() in (".ppt", ".pptx"):
        src = pptx_to_pdf(src, out_dir)
    ensure_fonts()
    arch = fitz.Archive(str(FONTS_DIR))
    source_doc = fitz.open(src)
    output_doc = fitz.open()
    deadline = time.time() + time_limit_min * 60 if time_limit_min else None
    done_pages: list[int] = []
    selected_output_indices: list[int] = []
    total = source_doc.page_count

    batch_size = 10
    checkpoint_dir = out_dir / f".{src.stem}_Slide Diction_checkpoints"
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    stopped = False
    for batch_start in range(0, total, batch_size):
        batch_end = min(total, batch_start + batch_size)
        log.info("Starting translation batch %d: source pages %d-%d", batch_start // batch_size + 1, batch_start + 1, batch_end)
        for pno in range(batch_start, batch_end):
            if (deadline and time.time() > deadline) or (should_stop and should_stop()):
                log.warning("Stopped at a safe page boundary after %d complete source pages", len(done_pages))
                stopped = True
                break

            # Native PDFs are copied as vector pages so their artwork remains crisp.
            # Scanned pages are rebuilt from a high-resolution cleaned page image.
            source_page = source_doc[pno]
            scanned = len(source_page.get_text().strip()) < 15 and bool(source_page.get_images())
            raster_background = (ocr == "force" or (ocr == "auto" and scanned))
            if raster_background:
                base_index = output_doc.page_count
                page = output_doc.new_page(width=source_page.rect.width, height=source_page.rect.height)
            else:
                output_doc.insert_pdf(source_doc, from_page=pno, to_page=pno)
                base_index = output_doc.page_count - 1
                page = output_doc[base_index]

            units: list[Unit] = []
            try:
                units = ocr_units(source_page) if raster_background else extract_units(source_page)
                # Equations and complete table regions stay untouched in this iteration.
                units = _remove_table_units(units, source_page)
                units = [u for u in units if not _is_math_or_formula(u.text)]
                if not raster_background:
                    units = group_units_by_container(source_page, units)

                bn = engine.translate_texts([u.text for u in units]) if units else []
                overflow = render_page(source_page, page, units, bn, arch, inpaint, raster_background)
                continuation_pages: list[fitz.Page] = []
                if overflow:
                    continuation_pages = render_continuations(
                        output_doc, page.rect.width, page.rect.height,
                        overflow, arch, pno + 1,
                    )

                # The base page plus any continuation pages are one logical source-page group.
                group_indices = list(range(base_index, output_doc.page_count))
                group_pages = [output_doc[i] for i in group_indices]
                done_pages.append(pno)
                selected_output_indices.extend(group_indices)
                if on_page:
                    on_page(pno, group_pages)
            except Exception as exc:
                log.exception("Page %d failed; aborting rather than silently omitting content", pno + 1)
                raise RuntimeError(f"Page {pno + 1} failed. No incomplete final PDF was produced. Details: {exc}") from exc
            if progress:
                progress(pno + 1, total)
            log.info("page %d/%d  (%d text blocks, %d output page(s))",
                     pno + 1, total, len(units), max(0, output_doc.page_count - base_index))

        if engine.cache:
            engine.cache.commit()
        # Persist a recoverable snapshot after every 10-page batch. This is a
        # checkpoint, not the final deliverable; it is removed after a clean save.
        if output_doc.page_count:
            checkpoint = checkpoint_dir / f"batch_{batch_start // batch_size + 1:03d}.pdf"
            output_doc.save(checkpoint, garbage=3, deflate=True)
            log.info("Checkpoint saved after source pages %d-%d", batch_start + 1, batch_end)
        if stopped:
            break
        if batch_end < total and hasattr(engine.t, "restart"):
            log.info("Releasing and reloading the local translation runtime before the next batch")
            engine.t.restart()

    source_doc.close()
    if not stopped and len(done_pages) != total:
        output_doc.close()
        raise RuntimeError(f"Incomplete translation: completed {len(done_pages)} of {total} source pages")
    if not done_pages:
        output_doc.close()
        return None

    if len(selected_output_indices) != output_doc.page_count:
        output_doc.select(selected_output_indices)

    out = out_dir / output_name(src)
    if out.resolve() == src.resolve():
        output_doc.close()
        raise RuntimeError("Output folder must differ from the source folder")
    try:
        output_doc.subset_fonts()
    except Exception:
        pass
    output_doc.save(out, garbage=3, deflate=True)
    output_doc.close()
    shutil.rmtree(checkpoint_dir, ignore_errors=True)
    return out


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Offline English->Bangla PDF translator (keeps layout)")
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("-o", "--out", type=Path, default=Path("translated"))
    ap.add_argument("--glossary", type=Path, action="append", default=None, help="extra glossary CSV (repeatable)")
    ap.add_argument("--engine", choices=["nllb", "mock"], default="nllb")
    ap.add_argument("--model", choices=list(MODELS), default="600M", help="NLLB size (1.3B = better, slower)")
    ap.add_argument("--device", default="auto", help="auto | cpu | cuda")
    ap.add_argument("--ocr", choices=["auto", "off", "force"], default="auto")
    ap.add_argument(
        "--inpaint", choices=["auto", "always", "never"], default="auto",
        help="legacy compatibility option; native PDF text uses transparent redaction and scanned pages use automatic inpainting",
    )
    ap.add_argument("--bn-digits", action="store_true", help="convert 0-9 to à§¦-à§¯")
    ap.add_argument("--time-limit", type=float, default=0, help="minutes; saves only fully translated pages")
    ap.add_argument("--no-cache", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")

    gl = Glossary()
    gl.load(DEFAULT_GLOSSARY)
    for g in args.glossary or []:
        gl.load(g)
    tr = MockTranslator() if args.engine == "mock" else NLLBTranslator(args.model, args.device)
    eng = Engine(tr, gl, None if args.no_cache else Cache(), args.bn_digits)
    for f in args.files:
        out = translate_pdf(f, args.out, eng, args.ocr, args.inpaint, args.time_limit)
        log.info("-> %s", out if out else "nothing translated")
    return 0


if __name__ == "__main__":
    sys.exit(main())



