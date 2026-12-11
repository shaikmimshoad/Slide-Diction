"""Slide Diction desktop app: HTML UI + native Windows file/clipboard/PDF integration."""
from __future__ import annotations
import sys, os, json, time, shutil, subprocess, ctypes, threading, base64, re, zipfile, platform, logging, http.server, uuid, warnings, tempfile

os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
warnings.filterwarnings("ignore", message="Revert to STA COM threading mode", category=UserWarning)
from ctypes import wintypes
from io import BytesIO
from pathlib import Path
from datetime import datetime

from PySide6.QtCore import QObject, Signal, Slot, QTimer, QStandardPaths, QUrl, Qt, QMimeData, QThread, QEvent
from PySide6.QtGui import QIcon, QDesktopServices, QPixmap, QImage, QKeySequence, QShortcut, QPalette, QColor
from PySide6.QtWidgets import (QApplication, QMainWindow, QMessageBox, QFileDialog, QInputDialog,
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QWidget,
    QSplitter, QSpinBox, QLayout, QLineEdit, QFrame, QSizePolicy, QTextEdit, QStackedWidget)
from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebChannel import QWebChannel

# pywinauto is imported only after QApplication is created. Importing its COM
# dependencies before Qt can initialize the main thread as MTA, which conflicts
# with Qt's OleInitialize(STA) and can prevent the application from starting.
Desktop = None
PYWINAUTO_AVAILABLE = False

try:
    from PIL import Image, ImageOps
except Exception:
    Image = ImageOps = None

try:
    import pymupdf as fitz
except Exception:
    fitz = None

try:
    from pptx import Presentation
    from pptx.util import Inches
    from pptx.enum.shapes import MSO_SHAPE_TYPE
except Exception:
    Presentation = None
    Inches = None

try:
    from gtts import gTTS
    import pygame
    VOICE_AVAILABLE = True
except Exception:
    gTTS = None
    pygame = None
    VOICE_AVAILABLE = False

# The embedded, distraction-free reader lives in reader_panel.py (same folder as this file,
# or one folder up when this file sits inside translation_engine/).
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
from reader_panel import ReaderPanel

# --- built-in translation engine (user's Slide Diction v4, offline NLLB) -------
# Expected layout: slidediction.py beside english.html, engine in ./translation_engine/.
# Also supports slidediction.py living inside translation_engine/ itself.
_ENGINE_DIR = _HERE / "translation_engine"
if not (_ENGINE_DIR / "slidediction_translate.py").exists():
    _ENGINE_DIR = _HERE
if str(_ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(_ENGINE_DIR))
try:
    import slidediction_translate as _pt
    SLIDEDICTION_TRANSLATE_AVAILABLE = True
except Exception as _pt_exc:  # pragma: no cover - defensive
    _pt = None
    SLIDEDICTION_TRANSLATE_AVAILABLE = False
    print(f"built-in translation engine unavailable: {_pt_exc}")

# Remembers which translation engine to build once (offline NLLB model).
_BUILTIN_ENGINE = None
_BUILTIN_ENGINE_LOCK = threading.RLock()


def _get_builtin_translation_engine():
    """Build (once) the bundled offline translation Engine from user's v4."""
    global _BUILTIN_ENGINE
    if _BUILTIN_ENGINE is not None:
        return _BUILTIN_ENGINE
    with _BUILTIN_ENGINE_LOCK:
        if _BUILTIN_ENGINE is not None:
            return _BUILTIN_ENGINE
        if _pt is None:
            raise RuntimeError("Built-in translation engine is not available in this build.")
        gl = _pt.Glossary()
        gl.load(_pt.DEFAULT_GLOSSARY)
        # Merge Slide Diction's own "keep these words in English" list, if present.
        try:
            extra = (APPDATA / "glossary.txt").read_text(encoding="utf-8").splitlines()
            for term in extra:
                term = term.strip()
                if term and not term.startswith("#"):
                    gl.terms.setdefault(term.lower(), term)
            gl._rx = None
        except OSError:
            pass
        tr = _pt.NLLBTranslator("600M", "auto")
        cache = _pt.Cache()
        _BUILTIN_ENGINE = _pt.Engine(tr, gl, cache)
        return _BUILTIN_ENGINE

APP_NAME = "Slide Diction"
# Resolve the application-data directory before creating any subdirectories.
# Keep user data outside the extracted project folder so updates do not erase it.
APPDATA = Path(os.environ.get("APPDATA", str(Path.home() / ".local" / "share"))) / APP_NAME
APPDATA.mkdir(parents=True, exist_ok=True)
LOG_DIR = APPDATA / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(filename=str(LOG_DIR / "Slide Diction.log"), level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
ROOT = _HERE if (_HERE / "english.html").exists() else _HERE.parent
HTML_FILE = ROOT / "english.html"
VOICE_CACHE = APPDATA / "voice_cache"
VOICE_CACHE.mkdir(parents=True, exist_ok=True)
COURSES_DIR = APPDATA / "Courses"
COURSES_DIR.mkdir(exist_ok=True)
DOWNLOADS = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Downloads"
CLASSROOM_URL = "https://classroom.google.com/"
# The browser extension (classroom_extension/) saves Classroom downloads here.
# User requirement: browser-downloaded Slide Diction files land in C:\Users\<you>\Downloads,
# and Slide Diction scans that folder (not a Slide Diction Classroom subfolder).
CLASSROOM_INBOX = DOWNLOADS
CLASSROOM_EXTENSION_DIR = (ROOT / "classroom_extension") if (ROOT / "classroom_extension").exists() else (_HERE / "classroom_extension")
# Paste the extension's Chrome Web Store / Edge Add-ons page URL here after publishing it.
# While empty, Slide Diction falls back to the manual "Load unpacked" steps.
# For full control, edit add_extension.html (standalone page shown on first run).
CLASSROOM_STORE_URL = ""
# Extension ID. The user will supply this; it may differ per webstore. When a user
# adds the extension, the browser creates a folder named after this ID. Leave empty
# until known. (Slide Diction's own connection check uses CLASSROOM_PING_PORT.)
CLASSROOM_EXTENSION_ID = ""
CLASSROOM_PING_PORT = 47831   # the extension says "hello" here so the app can show "connected"
CLASSROOM_EXT_INSTALL_DIR = APPDATA / "Slide Diction Classroom Extension"   # stable copy users load in the browser
CLASSROOM_EXTS = {".pdf", ".ppt", ".pptx", ".pps", ".ppsx", ".odp"}
# Remembers which Classroom course = which Slide Diction course, and which Drive files were already imported,
# so importing the same course again only downloads NEW files.
CLASSROOM_INDEX_FILE = APPDATA / "classroom_index.json"
CLS_TAG_RE = re.compile(r"\s*\[cls-([\w-]+)\]", re.IGNORECASE)
CLS_KEY_RE = re.compile(r"\s*\[clsk-([\w-]+)\]", re.IGNORECASE)
SEC_TAG_RE = re.compile(r"\s*\[sec-(stream|classwork)\]", re.IGNORECASE)
TOPIC_TAG_RE = re.compile(r"\s*\[topic-([^\]]+)\]", re.IGNORECASE)
_cls_lock = threading.RLock()


def cls_safe_key(key: str) -> str:
    """Folder name for a Classroom course id. Must match safeKey() in the browser extension."""
    return re.sub(r"[^A-Za-z0-9_\-]", "_", str(key or ""))[:100]


def cls_index_load() -> dict:
    with _cls_lock:
        try:
            data = json.loads(CLASSROOM_INDEX_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("courses"), dict):
                return data
        except Exception:
            pass
        return {"courses": {}}


def cls_index_save(data: dict) -> None:
    with _cls_lock:
        tmp = CLASSROOM_INDEX_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(CLASSROOM_INDEX_FILE)


def cls_course_for_folder(folder_name: str) -> str:
    with _cls_lock:
        return (cls_index_load()["courses"].get(folder_name) or {}).get("courseId", "")


def cls_record_file(folder_name: str, file_id: str, name: str, lesson_id: str, path: str = "") -> None:
    if not folder_name or not file_id: return
    with _cls_lock:
        data = cls_index_load()
        entry = data["courses"].get(folder_name)
        if not entry: return
        entry.setdefault("files", {})[file_id] = {"name": name, "lessonId": lesson_id, "path": path, "at": datetime.now().isoformat(timespec="seconds")}
        cls_index_save(data)


def _cls_lesson_exists(course_id: str, info) -> bool:
    """True only when the imported lesson file is still on disk.

    The green tick in Classroom must never lie: if the user deletes the lesson file (or
    reinstalls/wipes Slide Diction data) the driveId stops counting as "already downloaded".
    """
    if not isinstance(info, dict): return False
    stored_path = str(info.get("path") or "")
    if stored_path: return Path(stored_path).exists()
    lesson_id = str(info.get("lessonId") or "")
    if not lesson_id or not course_id: return False
    lesson_dir = COURSES_DIR / safe_folder_name(course_id) / lesson_id
    try: return lesson_dir.exists() and any(p.is_file() for p in lesson_dir.iterdir())
    except OSError: return False


def cls_known_ids(folder_name: str) -> list:
    """Drive ids already imported (and still on disk) + ids of files still waiting in the inbox."""
    with _cls_lock:
        entry = cls_index_load()["courses"].get(folder_name) or {}
        files = entry.get("files") or {}
        course_id = entry.get("courseId", "")
        ids = {fid for fid, info in files.items() if fid and _cls_lesson_exists(course_id, info)}
    try:
        # CLASSROOM_INBOX is C:\Users\<you>\Downloads. Detect Slide Diction-named
        # Classroom downloads there; [cls-<id>] is the Drive file id.
        for q in CLASSROOM_INBOX.rglob("*"):
            m = CLS_TAG_RE.search(q.stem) if q.is_file() else None
            if not m: continue
            key_m = CLS_KEY_RE.search(q.stem)
            if key_m and key_m.group(1) != folder_name: continue
            ids.add(m.group(1))
    except OSError:
        pass
    return sorted(ids)
VOICE_MESSAGE = (
    "à¦†à¦ªà¦¨à¦¾à¦° à¦«à¦¾à¦‡à¦²à¦Ÿà¦¿ à¦¸à¦«à¦²à¦­à¦¾à¦¬à§‡ à¦•à¦ªà¦¿ à¦¹à¦¯à¦¼à§‡ à¦—à§‡à¦›à§‡à¥¤ à¦à¦–à¦¨ à¦“à¦ªà§‡à¦¨ à¦•à§à¦²à¦¾à¦‰à¦¡à¦¿ à¦¬à¦¾à¦Ÿà¦¨à§‡ à¦—à¦¿à¦¯à¦¼à§‡ à¦•à§à¦²à¦¾à¦‰à¦¡à¦¿à¦° à¦“à¦¯à¦¼à§‡à¦¬à¦¸à¦¾à¦‡à¦Ÿ à¦–à§à¦²à§à¦¨à¥¤ "
    "à¦ªà§à¦°à¦¥à¦®à§‡ à¦•à¦¨à§à¦Ÿà§à¦°à§‹à¦² à¦à¦¬à¦‚ à¦­à¦¿ à¦à¦•à¦¬à¦¾à¦° à¦šà¦¾à¦ªà§à¦¨, à¦¤à¦¾à¦¹à¦²à§‡ à¦«à¦¾à¦‡à¦²à¦Ÿà¦¿ à¦¯à§à¦•à§à¦¤ à¦¹à¦¬à§‡à¥¤ à¦à¦°à¦ªà¦° à¦†à¦¬à¦¾à¦° à¦•à¦¨à§à¦Ÿà§à¦°à§‹à¦² à¦à¦¬à¦‚ à¦­à¦¿ à¦šà¦¾à¦ªà§à¦¨, "
    "à¦¤à¦¾à¦¹à¦²à§‡ à¦…à¦¨à§à¦¬à¦¾à¦¦à§‡à¦° à¦¨à¦¿à¦°à§à¦¦à§‡à¦¶à¦¨à¦¾à¦Ÿà¦¿ à¦¯à§à¦•à§à¦¤ à¦¹à¦¬à§‡à¥¤ à¦à¦–à¦¨ à¦®à§‡à¦¸à§‡à¦œà¦Ÿà¦¿ à¦•à§à¦²à¦¾à¦‰à¦¡à¦¿à¦¤à§‡ à¦ªà¦¾à¦ à¦¾à¦¨ à¦à¦¬à¦‚ à¦…à¦¨à§à¦¬à¦¾à¦¦ à¦•à¦°à¦¾ à¦ªà¦¿à¦¡à¦¿à¦à¦« à¦¤à§ˆà¦°à¦¿ à¦¹à¦²à§‡ à¦¡à¦¾à¦‰à¦¨à¦²à§‹à¦¡ à¦•à¦°à§à¦¨à¥¤ "
    "à¦¡à¦¾à¦‰à¦¨à¦²à§‹à¦¡ à¦¶à§‡à¦· à¦¹à¦²à§‡ à¦¬à§à¦°à¦¾à¦‰à¦œà¦¾à¦°à¦Ÿà¦¿ à¦¬à¦¨à§à¦§ à¦•à¦°à¦¤à§‡ à¦ªà¦¾à¦°à§‡à¦¨à¥¤"
)

class VoiceWorker(QThread):
    failed = Signal(str)
    completed = Signal()

    def __init__(self, parent=None, message=None, repeat=False):
        super().__init__(parent)
        self._stop_event = threading.Event()
        self.message = message or VOICE_MESSAGE
        self.repeat = repeat

    def request_stop(self):
        self._stop_event.set()
        if VOICE_AVAILABLE:
            try:
                if pygame.mixer.get_init():
                    pygame.mixer.music.stop()
            except Exception:
                pass

    def run(self):
        if not VOICE_AVAILABLE:
            self.failed.emit("Voice playback needs gTTS and pygame. Install them with: py -m pip install gTTS pygame")
            return
        import hashlib
        audio_key = hashlib.sha1(self.message.encode("utf-8")).hexdigest()[:16]
        audio_path = VOICE_CACHE / f"guided_{audio_key}.mp3"
        try:
            if not audio_path.exists():
                gTTS(text=self.message, lang="bn", slow=False).save(str(audio_path))
            if self._stop_event.is_set():
                return
            pygame.mixer.init()
            pygame.mixer.music.load(str(audio_path))
            if self._stop_event.is_set():
                return
            pygame.mixer.music.play()
            while not self._stop_event.is_set():
                while pygame.mixer.music.get_busy() and not self._stop_event.is_set():
                    time.sleep(0.12)
                if self.repeat and not self._stop_event.is_set():
                    pygame.mixer.music.play()
                else:
                    break
            naturally_finished = not self._stop_event.is_set()
            pygame.mixer.music.stop()
            pygame.mixer.quit()
            if naturally_finished:
                self.completed.emit()
        except Exception as exc:
            try: pygame.mixer.quit()
            except Exception: pass
            if not self._stop_event.is_set():
                self.failed.emit(f"Could not play the Bangla voice instructions: {exc}")


PROMPT = ("I have this PowerPoint/PDF slide deck and I want it translated into natural, human-like Bangla so I can understand and study it. "
"Translate directly on the original slides by replacing the English text with Bangla text in the exact same positions, "
"font sizes, colors, alignment, and layout. Preserve all images, diagrams, backgrounds, shapes, and slide design. "
"Create a duplicate PDF with the same number and order of pages as the translated pages only. Do NOT put translations underneath slides, "
"do NOT add translation boxes or panels, and do NOT add extra pages. Keep technical terms, abbreviations, formulas, code, names, "
"course codes, and institution names in English wherever students would normally use them in English. Use a proper Bangla font "
"that correctly displays joined Bangla letters. Translate as many complete pages as you can. IMPORTANT: if you estimate that you may "
"run out of time or response capacity within about 1 minute (including 30 seconds), immediately create and provide the PDF containing "
"the pages you have fully translated so far; do not wait until the entire document is finished. If you have only partly translated a page, "
"skip that incomplete page and include only fully translated pages in the PDF. Do not include untranslated original pages in the translated output. "
"I will return later to continue with the remaining pages. Save the translated PDF using this exact Windows-safe filename format: "
"Slide Diction - [the original file name].pdf. Keep the original file name after the prefix.")


def get_languages():
    try:
        data=json.loads((APPDATA/"languages.json").read_text(encoding="utf-8"))
        return data.get("from","English"),data.get("to","Bangla")
    except Exception: return "English","Bangla"

PRESENTATION_FILTER = "Presentations and PDFs (*.pdf *.ppt *.pptx *.pps *.ppsx *.odp);;PDF files (*.pdf);;All files (*.*)"

def convert_to_pdf(src_path,out_dir):
    src=Path(src_path)
    if src.suffix.lower()==".pdf": return src
    out=Path(out_dir)/(safe_folder_name(src.stem)+"_converted.pdf")
    if os.name=="nt":
        ps=("$p=New-Object -ComObject PowerPoint.Application;"+f"$d=$p.Presentations.Open('{str(src).replace(chr(39),chr(39)*2)}',$true,$false,$false);"+f"$d.SaveAs('{str(out).replace(chr(39),chr(39)*2)}',32);$d.Close();$p.Quit()")
        try:
            subprocess.run(["powershell","-NoProfile","-Command",ps],capture_output=True,timeout=240)
            if out.exists(): return out
        except Exception: pass
    for exe in (shutil.which("soffice"),r"C:\Program Files\LibreOffice\program\soffice.exe",r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"):
        if exe and Path(exe).exists():
            try:
                subprocess.run([exe,"--headless","--convert-to","pdf","--outdir",str(out_dir),str(src)],capture_output=True,timeout=240)
                made=Path(out_dir)/(src.stem+".pdf")
                if made.exists(): made.replace(out); return out
            except Exception: pass
    raise RuntimeError("Could not convert this presentation. Install Microsoft PowerPoint or LibreOffice, or choose a PDF.")

def _bengali_chars(text):
    return sum(1 for ch in text if "\u0980" <= ch <= "\u09ff")


def _latin_letters(text):
    return sum(1 for ch in text if ch.isascii() and ch.isalpha())


def count_valid_translated_pages(source_doc, translated_doc, target="Bangla"):
    """Count complete translated pages; retain the translated document's true page total."""
    limit = min(len(source_doc), len(translated_doc))
    valid = 0
    for i in range(limit):
        source_text = source_doc[i].get_text()
        letters = _latin_letters(source_text)
        if letters >= 40:
            out_page = translated_doc[i]
            out_text = out_page.get_text()
            if not out_text.strip() and out_page.get_images():
                valid += 1
                continue
            if target == "Bangla" and _bengali_chars(out_text) < max(5, letters // 40):
                break
            if target != "Bangla" and out_text.strip() == source_text.strip():
                break
        valid += 1
    return valid, len(translated_doc)

def current_prompt():
    prompt=PROMPT
    try: terms=[x.strip() for x in (APPDATA/"glossary.txt").read_text(encoding="utf-8").splitlines() if x.strip()]
    except OSError: terms=[]
    src,dst=get_languages()
    prompt=prompt.replace("Bangla",dst).replace("replacing the English text",f"replacing the {src} text")
    if terms: prompt += f" Keep these terms in {src} exactly as written: " + "; ".join(terms[:200]) + "."
    return prompt

def uuid_hex() -> str:
    return uuid.uuid4().hex


def safe_folder_name(s: str) -> str:
    return "".join(ch for ch in s if ch.isalnum() or ch in "-_ ").strip()[:80] or "Lesson"


def import_classroom_file(path, course_id, section="", delete_source=True, source_label="classroom"):
    """Turn one file downloaded from Google Classroom into a lesson (original only, not yet translated).

    Runs on a worker thread. Returns the lesson dict used by english.html.
    delete_source=False (manual upload picker) keeps the user's own file in place.
    """
    import uuid
    src = Path(path)
    tag = CLS_TAG_RE.search(src.stem)
    classroom_file_id = tag.group(1) if tag else ""
    sec_tag = SEC_TAG_RE.search(src.stem)
    if sec_tag and not section:
        section = sec_tag.group(1).lower()
    topic_tag = TOPIC_TAG_RE.search(src.stem)
    topic = topic_tag.group(1).strip() if topic_tag else ""
    clean = re.sub(r"^Slide Diction[\s_:\-\u2013\u2014]*", "", src.stem, flags=re.IGNORECASE)
    clean = CLS_TAG_RE.sub("", clean).strip() or CLS_TAG_RE.sub("", src.stem).strip() or "Lesson"
    clean = CLS_KEY_RE.sub("", clean).strip() or "Lesson"
    clean = SEC_TAG_RE.sub("", clean).strip() or "Lesson"
    clean = TOPIC_TAG_RE.sub("", clean).strip() or "Lesson"
    lesson_id = f"{int(time.time()*1000)}-{os.getpid()}-{uuid.uuid4().hex[:4]}"
    lesson_dir = COURSES_DIR / safe_folder_name(course_id) / lesson_id
    lesson_dir.mkdir(parents=True, exist_ok=True)
    src_ext = src.suffix.lower()
    pdf_like = src_ext == ".pdf" or src_ext in CLASSROOM_EXTS  # pdf + presentations -> stored/converted as PDF
    original_name = clean + ".pdf" if pdf_like else clean + src_ext
    try:
        target = lesson_dir / (safe_folder_name(clean) + "_ORIGINAL.pdf") if pdf_like else lesson_dir / (safe_folder_name(clean) + "_ORIGINAL" + src_ext)
        if src_ext == ".pdf":
            shutil.copy2(str(src), str(target))
        elif src_ext in CLASSROOM_EXTS:
            converted = convert_to_pdf(src, lesson_dir)
            shutil.move(str(converted), str(target))
        else:
            # ANY other file type (docx, xlsx, png, zip, mp4, ...): stored exactly as-is.
            shutil.copy2(str(src), str(target))
        if pdf_like and fitz:
            with fitz.open(str(target)) as doc:
                if len(doc) < 1:
                    raise RuntimeError("The downloaded file has no pages.")
    except Exception:
        shutil.rmtree(lesson_dir, ignore_errors=True)
        raise
    if delete_source:
        try: src.unlink()
        except OSError: pass
    return {"id": lesson_id, "courseId": course_id, "name": clean, "originalName": original_name,
            "originalPath": str(target), "originalSourcePath": "", "lessonDir": str(lesson_dir),
            "sourcePath": str(target), "translatedPath": "", "remainingPath": "",
            "translatedPages": 0, "remainingPages": 0, "progress": 0, "round": 0, "source": source_label,
            "classroomFileId": classroom_file_id, "section": section or "classwork",
            "topic": topic, "addedAt": int(time.time() * 1000)}


def _is_smart_package(zip_path) -> bool:
    """Cheap check (central directory only): is this .zip a Slide Diction Smart Package?"""
    try:
        with zipfile.ZipFile(zip_path) as z:
            return any(Path(n).name.lower() == "class-info.json" for n in z.namelist())
    except Exception:
        return False


def _smart_package_read(zip_path):
    """Read a Slide Diction Smart Package .zip (offline single-file fallback of the extension).

    Layout: class-info.json + the lesson file (name carries [cls-id] [clsk-key] [sec-..] tags)
    + optional faculty-image.<ext>. Returns None when it is not a Smart Package.
    """
    try:
        with zipfile.ZipFile(zip_path) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            info_name = next((n for n in names if Path(n).name.lower() == "class-info.json"), None)
            if not info_name:
                return None
            info = json.loads(z.read(info_name).decode("utf-8"))
            file_name = next((n for n in names if Path(n).name.lower() != "class-info.json" and not Path(n).name.lower().startswith("faculty-image.")), None)
            if not file_name:
                return None
            photo_name = next((n for n in names if Path(n).name.lower().startswith("faculty-image.")), "")
            return {"info": info if isinstance(info, dict) else {}, "fileName": file_name,
                    "data": z.read(file_name), "photoName": photo_name,
                    "photoData": z.read(photo_name) if photo_name else b""}
    except Exception:
        return None


def convert_pdf_to_pptx(pdf_path: Path, pptx_path: Path) -> Path:
    """Create a faithful one-PDF-page-per-slide PPTX using each page as a slide image."""
    if not fitz:
        raise RuntimeError("PyMuPDF is required to convert PDF pages into PowerPoint slides.")
    if Presentation is None:
        raise RuntimeError("python-pptx is missing. Run: py -m pip install python-pptx")
    pdf_path = Path(pdf_path)
    pptx_path = Path(pptx_path)
    pptx_path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(str(pdf_path))
    if len(doc) == 0:
        doc.close()
        raise RuntimeError("The remaining PDF has no pages.")
    prs = Presentation()
    blank = prs.slide_layouts[6]
    first = doc.load_page(0)
    prs.slide_width = Inches(first.rect.width / 72)
    prs.slide_height = Inches(first.rect.height / 72)
    for page in doc:
        slide = prs.slides.add_slide(blank)
        # 1.5x rendering keeps text legible while avoiding unnecessarily huge PPTX files.
        pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False, annots=True)
        stream = BytesIO(pix.tobytes("jpeg", jpg_quality=88))
        slide.shapes.add_picture(stream, 0, 0, width=prs.slide_width, height=prs.slide_height)
    doc.close()
    tmp = pptx_path.with_name(pptx_path.stem + ".building.pptx")
    prs.save(str(tmp))
    tmp.replace(pptx_path)
    return pptx_path


class _ExtPingHandler(http.server.BaseHTTPRequestHandler):
    """Tiny local API (127.0.0.1 only) used by the Classroom browser extension.

    GET  /hello   extension says hi (the app shows "extension connected")
    GET  /state   {ok, importMode}
    POST /course  create/find the course card, answers {courseId, created, known: [driveIds already imported]}
    POST /report  summary of one finished course import
    """
    on_hello = None
    window = None

    def _origin_ok(self):
        origin = self.headers.get("Origin") or ""
        return (not origin) or origin.startswith(("chrome-extension://", "moz-extension://", "extension://"))

    def _send(self, code, obj=None):
        raw = b"" if obj is None else json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if raw: self.wfile.write(raw)

    def do_OPTIONS(self):
        self._send(204)

    def do_GET(self):
        w = _ExtPingHandler.window
        if self.path.startswith("/hello"):
            self._send(200, {"ok": True})
            if _ExtPingHandler.on_hello: _ExtPingHandler.on_hello()
        elif self.path.startswith("/state") and self._origin_ok():
            self._send(200, {"ok": True, "version": 3, "mode": "single", "importMode": bool(w and w.classroom_import_active())})
            if _ExtPingHandler.on_hello: _ExtPingHandler.on_hello()
        elif self.path.startswith("/known") and self._origin_ok():
            from urllib.parse import urlparse, parse_qs
            key = (parse_qs(urlparse(self.path).query).get("key") or [""])[0]
            self._send(200, {"ok": True, "known": cls_known_ids(cls_safe_key(key))})
        elif self.path.startswith("/lookup") and self._origin_ok() and w is not None:
            from urllib.parse import urlparse, parse_qs
            key = (parse_qs(urlparse(self.path).query).get("key") or [""])[0]
            self._send(200, w.classroom_lookup(key))
        else:
            self._send(404, {"ok": False})

    def _receive_file(self):
        """POST /file?key=&id=&section=&name=  (body = the raw file). Silent download path of the extension."""
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        g = lambda k: (q.get(k) or [""])[0]
        folder, fid, name = cls_safe_key(g("key")), g("id"), g("name")
        section = g("section") if g("section") in ("stream", "classwork") else "classwork"
        topic = re.sub(r'[<>:"/\\|?*\[\]]', " ", g("topic")).strip()[:60]
        try: length = int(self.headers.get("Content-Length") or 0)
        except ValueError: length = 0
        if not folder or not re.fullmatch(r"[\w-]{5,200}", fid) or length <= 0 or length > 800_000_000:
            return self._send(400, {"ok": False, "error": "bad request"})
        ext = Path(name).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,10}", ext): ext = ".bin"  # ANY file type is accepted (whatever Classroom holds)
        if not cls_course_for_folder(folder): return self._send(404, {"ok": False, "error": "course not imported yet"})
        dest_dir = CLASSROOM_INBOX
        dest_dir.mkdir(parents=True, exist_ok=True)
        if any(f"[cls-{fid}]" in p.name for p in CLASSROOM_INBOX.rglob("*") if p.is_file()):
            self.rfile.read(length)                      # already waiting in the inbox
            return self._send(200, {"ok": True, "duplicate": True})
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", Path(name).stem)
        stem = re.sub(r"^Slide Diction[\s_:\-\u2013\u2014]*", "", stem, flags=re.IGNORECASE)
        stem = CLS_TAG_RE.sub("", stem).strip()[:120] or "Lesson"
        stem = CLS_KEY_RE.sub("", stem).strip() or "Lesson"
        stem = SEC_TAG_RE.sub("", stem).strip() or "Lesson"
        stem = TOPIC_TAG_RE.sub("", stem).strip() or "Lesson"
        # User requirement: browser/app downloads are named Slide Diction... in C:\Users\<you>\Downloads.
        # [sec-..] keeps Stream vs Classwork intact through the inbox scan; [topic-..] keeps
        # the teacher's Classwork topic grouping so Slide Diction can group lessons by it.
        topic_tag = f" [topic-{topic}]" if topic else ""
        dest = dest_dir / f"Slide Diction - {stem} [cls-{fid}] [clsk-{folder}] [sec-{section}]{topic_tag}{ext}"
        tmp = dest.with_name(dest.name + ".part")           # .part is ignored by the inbox scanner
        try:
            left = length
            with open(tmp, "wb") as fh:
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk: raise IOError("upload interrupted")
                    fh.write(chunk); left -= len(chunk)
            tmp.replace(dest)
        except Exception as e:
            try: tmp.unlink()
            except OSError: pass
            return self._send(500, {"ok": False, "error": str(e)})
        self._send(200, {"ok": True})

    def do_POST(self):
        w = _ExtPingHandler.window
        if not self._origin_ok(): return self._send(403, {"ok": False, "error": "forbidden"})
        if self.path.startswith("/file"): return self._receive_file()
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 8_000_000: return self._send(400, {"ok": False, "error": "bad size"})
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return self._send(400, {"ok": False, "error": "bad json"})
        if w is None: return self._send(503, {"ok": False, "error": "Slide Diction is starting. Try again in a moment."})
        try:
            if self.path.startswith("/course"):
                self._send(200, w.classroom_upsert_course(data))
            elif self.path.startswith("/progress"):
                data["type"] = "progress"
                w.bridge.classroomNotice.emit(json.dumps(data, ensure_ascii=False))
                self._send(200, {"ok": True})
            elif self.path.startswith("/report"):
                w.bridge.classroomNotice.emit(json.dumps(data, ensure_ascii=False))
                self._send(200, {"ok": True})
            else:
                self._send(404, {"ok": False})
        except Exception as e:
            logging.exception("extension request failed")
            self._send(500, {"ok": False, "error": str(e)})

    def log_message(self, *a): pass


def _browser_exe(name):
    pf = os.environ.get("ProgramFiles", r"C:\Program Files"); pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"); la = os.environ.get("LOCALAPPDATA", "")
    cands = {
        "edge": [shutil.which("msedge"), pf86 + r"\Microsoft\Edge\Application\msedge.exe", pf + r"\Microsoft\Edge\Application\msedge.exe"],
        "chrome": [shutil.which("chrome"), pf + r"\Google\Chrome\Application\chrome.exe", pf86 + r"\Google\Chrome\Application\chrome.exe", la + r"\Google\Chrome\Application\chrome.exe"],
        "brave": [shutil.which("brave"), pf + r"\BraveSoftware\Brave-Browser\Application\brave.exe", la + r"\BraveSoftware\Brave-Browser\Application\brave.exe"],
    }.get(name, [])
    return next((c for c in cands if c and Path(c).exists()), None)


def _open_in_edge(url):
    """Open a URL specifically in Microsoft Edge, even if another browser is default.

    Returns True if Edge was launched. Requires Microsoft Edge to be installed.
    Falls back to the system default browser only when Edge cannot be found.
    """
    if not isinstance(url, str) or not url:
        return False
    # Internal browser pages (e.g. edge://extensions) only make sense in Edge.
    exe = _browser_exe("edge")
    if exe:
        try:
            subprocess.Popen([exe, url])
            return True
        except Exception:
            pass
    try:
        QDesktopServices.openUrl(QUrl(url))
    except Exception:
        pass
    return False


class Bridge(QObject):
    translationDetected = Signal(str)
    translationProgress = Signal(str)
    pasteDetected = Signal(int)
    integrationError = Signal(str)
    importFinished = Signal(str)
    backupFinished = Signal(str)
    restoreFinished = Signal(str)
    classroomLessonsAdded = Signal(str)
    classroomExtensionConnected = Signal()
    classroomCourseRequest = Signal(str)   # extension -> UI: create/find this Classroom course
    classroomNotice = Signal(str)          # extension -> UI: summary of a finished course import

    def __init__(self, window):
        super().__init__(); self.window=window

    @Slot(str, result=str)
    def scheduleCooldownFinishedNotification(self, end_ms):
        """Launch an independent Windows process that opens the popup at expiry."""
        try:
            if os.name != "nt":
                return "Windows only"
            APPDATA.mkdir(parents=True, exist_ok=True)
            script_path = APPDATA / "ClaudeCooldownFinished.ps1"
            ps = r"""param([Parameter(Mandatory=$true)][long]$EndMilliseconds)
# This process is independent of Slide Diction and waits against the absolute end time.
$target = [DateTimeOffset]::FromUnixTimeMilliseconds($EndMilliseconds).LocalDateTime
while ($true) {
    $remaining = ($target - [DateTime]::Now).TotalSeconds
    if ($remaining -le 0) { break }
    Start-Sleep -Seconds ([Math]::Max(1, [Math]::Min(10, [Math]::Ceiling($remaining))))
}
Add-Type -AssemblyName PresentationFramework
[xml]$xaml = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" Title="Slide Diction" Width="620" Height="310" WindowStartupLocation="CenterScreen" WindowStyle="None" ResizeMode="NoResize" Topmost="True" Background="#111827">
 <Border CornerRadius="20" BorderBrush="#3B82F6" BorderThickness="2" Padding="30" Background="#111827"><Grid><Grid.RowDefinitions><RowDefinition Height="Auto"/><RowDefinition Height="*"/><RowDefinition Height="Auto"/></Grid.RowDefinitions>
 <DockPanel><TextBlock Text="Slide Diction" Foreground="#93C5FD" FontSize="16" FontWeight="Bold"/><Button Name="CloseBtn" Content="Ã—" DockPanel.Dock="Right" Width="42" Height="38" FontSize="27" Background="#263449" Foreground="White" BorderThickness="0"/></DockPanel>
 <StackPanel Grid.Row="1" VerticalAlignment="Center" Margin="0,12"><TextBlock Text="Claude cooldown finished!" Foreground="White" FontSize="31" FontWeight="Bold" TextAlignment="Center"/><TextBlock Text="Your waiting time is over. You can continue translating in Slide Diction." Foreground="#D1D5DB" FontSize="18" TextWrapping="Wrap" TextAlignment="Center" Margin="0,14,0,0"/><TextBlock Text="00:00:00" Foreground="#60A5FA" FontSize="38" FontWeight="Bold" TextAlignment="Center" Margin="0,12,0,0"/></StackPanel>
 <TextBlock Grid.Row="2" Text="This notification will stay open until you click Ã—" Foreground="#9CA3AF" FontSize="13" TextAlignment="Center"/></Grid></Border></Window>
'@
$reader = New-Object System.Xml.XmlNodeReader $xaml
$window = [Windows.Markup.XamlReader]::Load($reader)
$window.FindName('CloseBtn').Add_Click({$window.Close()})
$null = $window.ShowDialog()
"""
            script_path.write_text(ps, encoding="utf-8-sig")
            # A detached PowerShell process survives the Slide Diction process closing.
            command = ["powershell.exe", "-NoLogo", "-NoProfile", "-STA",
                       "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                       "-File", str(script_path), str(int(float(end_ms)))]
            creationflags = (getattr(subprocess, "DETACHED_PROCESS", 0x00000008) |
                             getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200) |
                             getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
            subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True,
                             creationflags=creationflags)
            logging.info("Detached cooldown notification watcher launched for %s", end_ms)
            return "Scheduled"
        except Exception as exc:
            logging.exception("Could not launch external cooldown notification")
            return "ERROR: " + str(exc)

    @Slot(str, str, str, result=str)
    def saveCourseImage(self, data_url, course_id, image_type):
        """Store normalized course artwork as a small image file, not browser storage."""
        try:
            if Image is None:
                raise RuntimeError("Pillow is required to save course images. Install requirements.txt first.")
            if image_type not in ("faculty", "cover"):
                raise ValueError("Unknown course image type.")
            if not data_url.startswith("data:image/") or "," not in data_url:
                raise ValueError("The selected image could not be read.")
            raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
            with Image.open(BytesIO(raw)) as source:
                source = ImageOps.exif_transpose(source).convert("RGB")
                # Keep the complete faculty photo so the user can reposition its crop
                # inside the circular avatar. Course covers use a fixed landscape crop.
                if image_type == "faculty":
                    normalized = ImageOps.contain(source, (1200, 1200), method=Image.Resampling.LANCZOS)
                else:
                    normalized = ImageOps.fit(source, (640, 360), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
                folder = APPDATA / "CourseImages"
                folder.mkdir(parents=True, exist_ok=True)
                safe_id = safe_folder_name(course_id)
                stamp = int(time.time() * 1000)
                destination = folder / f"{safe_id}_{image_type}_{stamp}.jpg"
                normalized.save(destination, format="JPEG", quality=84, optimize=True)
                # Remove older versions only after the new image has been written.
                for old_image in folder.glob(f"{safe_id}_{image_type}_*.jpg"):
                    if old_image != destination:
                        try: old_image.unlink(missing_ok=True)
                        except OSError: pass
            return QUrl.fromLocalFile(str(destination)).toString()
        except Exception as exc:
            return json.dumps({"error": str(exc)}, ensure_ascii=False)

    @Slot(str, result=str)
    def selectLessonFile(self, course_id):
        path, _ = QFileDialog.getOpenFileName(self.window, "Choose lesson PDF", str(Path.home()), "PDF files (*.pdf)")
        if not path: return json.dumps({"cancelled": True})
        src=Path(path)
        if src.suffix.lower() != ".pdf": return json.dumps({"error":"Please select a PDF file."})
        lesson_id=f"{int(time.time()*1000)}-{os.getpid()}"
        lesson_dir=COURSES_DIR / safe_folder_name(course_id) / lesson_id
        lesson_dir.mkdir(parents=True,exist_ok=True)
        target=lesson_dir / (safe_folder_name(src.stem)+"_ORIGINAL.pdf")
        try: shutil.copy2(str(src),str(target))
        except Exception as e: return json.dumps({"error":f"Could not copy the selected PDF into Slide Diction's private lesson folder: {e}"})
        return json.dumps({"id":lesson_id,"name":src.stem,"originalName":src.name,"originalPath":str(target),"originalSourcePath":str(src),"lessonDir":str(lesson_dir),"selectedAt":time.time()},ensure_ascii=False)

    @Slot(str, str, str, result=str)
    def cancelUnfinishedLesson(self, lesson_id, original_path, original_source_path):
        """Discard the private working copy if abandoned before any translation.

        The user's source file is intentionally left in its original location until
        the first translated PDF has been successfully downloaded and processed.
        """
        try:
            original = Path(original_path)
            lesson_dir = original.parent
            cumulative = lesson_dir / "Slide Diction_Bangla_Combined.pdf"
            if cumulative.exists():
                try:
                    if fitz:
                        check = fitz.open(str(cumulative))
                        has_pages = len(check) > 0
                        check.close()
                        if has_pages:
                            return json.dumps({"restored": False, "preserved": True})
                except Exception:
                    return json.dumps({"restored": False, "preserved": True})
            if self.window.active_lesson_id == lesson_id:
                self.window.active_lesson = None
                self.window.active_lesson_id = None
                self.window.pending_downloads.clear()
                self.window.download_armed = False
            if lesson_dir.exists():
                shutil.rmtree(lesson_dir, ignore_errors=True)
            return json.dumps({"restored": True, "sourceLeftInPlace": True, "path": original_source_path})
        except Exception as e:
            self.integrationError.emit(f"Could not clean up the unfinished lesson copy: {e}")
            return json.dumps({"restored": False, "error": str(e)})

    @Slot(str)
    def watchLesson(self, payload):
        try:
            data=json.loads(payload); self.window.set_active_lesson(data)
        except Exception as e: self.integrationError.emit(f"Could not start lesson monitoring: {e}")
    @Slot(str)
    def translateLessonBuiltin(self, payload):
        """Translate button -> built-in offline translation engine (user's
        Slide Diction v4), then feed the output PDF into Slide Diction's normal
        translated-PDF pipeline. No external AI / manual paste."""
        try:
            data = json.loads(payload) if payload else {}
        except Exception as e:
            self.integrationError.emit(f"Could not read lesson for translation: {e}")
            return
        win = self.window
        try:
            win.set_active_lesson(data)
        except Exception as e:
            self.integrationError.emit(f"Could not start lesson monitoring: {e}")
            return

        if not SLIDEDICTION_TRANSLATE_AVAILABLE or _pt is None:
            self.integrationError.emit("Built-in translation engine is not available in this build.")
            return

        source_path = data.get("sourcePath") or data.get("originalPath") or data.get("originalSourcePath") or ""
        if not source_path or not Path(source_path).is_file():
            source_path = data.get("originalPath") or data.get("originalSourcePath") or source_path
        if not source_path or not Path(source_path).is_file():
            self.integrationError.emit("Translate: source PDF not found for this lesson.")
            return
        if Path(source_path).suffix.lower() != ".pdf":
            self.integrationError.emit("Translate: built-in translation currently works on PDF lessons. Convert the file to PDF first.")
            return

        lesson_dir = Path(data.get("lessonDir") or (APPDATA / "Courses" / "_builtin"))
        lesson_dir.mkdir(parents=True, exist_ok=True)
        stem = safe_folder_name(Path(source_path).stem) or "lesson"
        out_dir = lesson_dir / f"_builtin_translated_{stem}"
        out_dir.mkdir(parents=True, exist_ok=True)
        src = str(source_path)
        lesson_id = data.get("lessonId") or data.get("id") or ""
        course_id = data.get("courseId") or data.get("course") or ""

        def emit_progress(done, total, state="translating", extra=None):
            total = max(1, int(total or 1))
            done = max(0, int(done or 0))
            pct = min(100, round(done / total * 100))
            payload = {
                "lessonId": lesson_id,
                "courseId": course_id,
                "state": state,
                "done": done,
                "total": total,
                "pct": pct,
                "progress": pct,
            }
            if extra:
                payload.update(extra)
            self.translationProgress.emit(json.dumps(payload, ensure_ascii=False))

        def run_translation():
            engine = _get_builtin_translation_engine()
            emit_progress(0, 1, "translating", {"text": "Translating… 0 pages"})
            out = _pt.translate_pdf(
                Path(src), out_dir, engine,
                progress=lambda done, total: emit_progress(done, total, "translating",
                                                           {"text": f"Translating… {done}/{total} pages"}),
            )
            if out is None or not Path(out).exists():
                raise RuntimeError("Translation produced no output PDF.")
            return str(out)

        def on_done(out_path):
            out = Path(out_path)
            if not out.exists():
                self.integrationError.emit("Translation produced no output PDF.")
                return
            emit_progress(1, 1, "translating", {"text": "Translation finished; preparing PDF…", "pct": 100, "progress": 100})
            QTimer.singleShot(0, lambda: win.process_download(out))

        def on_failed(err_text):
            emit_progress(0, 1, "failed", {"text": f"Translation failed: {err_text}"})
            self.integrationError.emit(f"Built-in translation failed: {err_text}")

        try:
            worker = BackgroundTask(run_translation, win)
            worker.finished_result.connect(on_done)
            worker.failed_result.connect(on_failed)
            if not hasattr(win, "_translation_workers"):
                win._translation_workers = []
            win._translation_workers.append(worker)
            worker.finished_result.connect(lambda _v, w=worker: win._translation_workers.remove(w) if w in win._translation_workers else None)
            worker.failed_result.connect(lambda _v, w=worker: win._translation_workers.remove(w) if w in win._translation_workers else None)
            worker.start()
        except Exception as e:
            self.integrationError.emit(f"Built-in translation failed: {e}")

    @Slot(str, str)
    def openClaudeForLesson(self, file_path, lesson_id):
        try:
            p=Path(file_path)
            if not p.exists(): raise FileNotFoundError(f"Lesson PDF not found: {p}")
            self.window.active_lesson_id=lesson_id
            self.window.first_paste_pending=True
            self.window.paste_stage=0
            self.window.last_ctrl_v=False
            self.window.prompt_verify_pending=False
            self.window.prompt_auto_sent=False
            self.window.awaiting_user_send=False
            self.window.last_enter=False
            self.window.claude_response_waiting=False
            self.window.claude_download_clicked=False
            mime=QMimeData(); mime.setUrls([QUrl.fromLocalFile(str(p))])
            QApplication.clipboard().setMimeData(mime)
            self.window.open_embedded_claude()
        except Exception as e: self.integrationError.emit(str(e))

    @Slot(str, result=str)
    def prepareRemainingForLesson(self, lesson_id):
        """Find the saved remaining PDF inside Slide Diction's private lesson folder."""
        try:
            lesson_dirs = list(COURSES_DIR.glob(f"*/{lesson_id}"))
            matches = []
            for lesson_dir in lesson_dirs:
                matches.extend(lesson_dir.glob("Slide Diction_Remaining_English_round_*.pdf"))
                legacy = lesson_dir / "Slide Diction_Remaining_English.pdf"
                if legacy.exists():
                    matches.append(legacy)
            if not matches:
                raise FileNotFoundError("Slide Diction could not locate a saved remaining-pages PDF. It may already be fully translated, or the remaining file may be missing.")
            def remaining_round(path):
                match = re.search(r"_round_(\d+)\.pdf$", path.name, re.IGNORECASE)
                return int(match.group(1)) if match else 0
            source = max(matches, key=lambda path: (remaining_round(path), path.stat().st_mtime))
            if not source.is_file():
                raise FileNotFoundError("The saved remaining-pages PDF is missing.")

            # If an older Slide Diction upload PDF for this remaining batch is still
            # sitting in Downloads, move it into the private lesson folder.
            # Keep it (do not delete it); use a collision-safe destination.
            upload_pdf_name = source.stem + "_Slide Diction_UPLOAD.pdf"
            for candidate in DOWNLOADS.glob("*" + upload_pdf_name):
                try:
                    if not candidate.is_file():
                        continue
                    destination = lesson_dir / candidate.name
                    if destination.exists():
                        destination = lesson_dir / (
                            candidate.stem + "_from_Downloads" + candidate.suffix
                        )
                    if not destination.exists():
                        shutil.move(str(candidate), str(destination))
                except Exception as move_error:
                    logging.warning(
                        "Could not move remaining-PDF upload artifact from Downloads: %s",
                        move_error,
                    )

            target = source.with_name(source.stem + "_Slide Diction_UPLOAD.pptx")
            if not target.exists() or target.stat().st_mtime < source.stat().st_mtime:
                convert_pdf_to_pptx(source, target)
            return json.dumps({"path": str(target), "remainingPath": str(source)})
        except Exception as e:
            return json.dumps({"error": str(e)})

    @Slot()
    def playInstructionVoice(self):
        self.window.play_instruction_voice()

    @Slot(str, bool)
    def startGuidedVoice(self, message, repeat):
        self.window.start_guided_voice(message, repeat)

    @Slot()
    def announceInstructions(self):
        self.window.play_instruction_voice(automatic=True)

    @Slot()
    def stopInstructionVoice(self):
        self.window.stop_instruction_voice()

    @Slot()
    def copyPrompt(self):
        QApplication.clipboard().setText(current_prompt())

    @Slot(str)
    def copyFileToClipboard(self, path):
        p=Path(path)
        if not p.exists(): self.integrationError.emit("The file prepared for Claude was not found."); return
        mime=QMimeData(); mime.setUrls([QUrl.fromLocalFile(str(p))]); QApplication.clipboard().setMimeData(mime)

    @Slot()
    def closeEmbeddedClaude(self):
        dialog = self.window._browser_window
        if dialog is not None:
            # This is the successful-download path, not a user cancellation.
            # Do not emit the user-close callback here.
            dialog._suppress_user_close_signal = True
            dialog.close()
            self.window._browser_window = None

    @Slot(str, str)
    def openSplitReader(self, original_path, translated_path):
        """Open the reader INSIDE the main window (no separate window)."""
        try:
            if not fitz: raise RuntimeError("Install PyMuPDF to use the reader.")
            if not Path(original_path).exists() or not Path(translated_path).exists(): raise FileNotFoundError("One of the PDF files is missing.")
            self.window.show_reader(original_path, translated_path)
        except Exception as e: QMessageBox.warning(self.window,"Slide Diction Reader",str(e))

    @Slot(str)
    def startClassroomImport(self, course_id):
        """Open Google Classroom in the user's own browser and start collecting its downloads for this course."""
        try:
            CLASSROOM_INBOX.mkdir(parents=True, exist_ok=True)
            self.window.arm_classroom(course_id)
            _open_in_edge(CLASSROOM_URL)
        except Exception as e:
            self.integrationError.emit(f"Could not start the Google Classroom import: {e}")

    @Slot()
    def startClassroomCourseImport(self):
        """Home-screen button: open Classroom in Microsoft Edge; the extension then shows an Import button on every course card."""
        try:
            CLASSROOM_INBOX.mkdir(parents=True, exist_ok=True)
            self.window.classroom_import_until = time.time() + 3600
            _open_in_edge(CLASSROOM_URL)
        except Exception as e:
            self.integrationError.emit(f"Could not open Google Classroom: {e}")

    @Slot(str, str)
    def classroomCourseResolved(self, req_id, result_json):
        """UI -> app: answer to classroomCourseRequest ({courseId, created} or {error})."""
        slot = self.window._cls_waiters.get(req_id)
        if slot is None: return
        try: slot[1] = json.loads(result_json)
        except Exception: slot[1] = {"error": "Unreadable answer from the Slide Diction window."}
        slot[0].set()

    @Slot()
    def stopClassroomImport(self):
        self.window.classroom_course = None
        self.window.classroom_course_until = 0.0

    @Slot(result=bool)
    def classroomImportActive(self):
        return bool(self.window.classroom_course)

    @Slot(result=str)
    def prepareClassroomExtension(self):
        """Copy the extension to a stable folder (so moving the app never breaks it) and put its path on the clipboard."""
        try:
            if not CLASSROOM_EXTENSION_DIR.exists(): raise FileNotFoundError(f"Missing folder: {CLASSROOM_EXTENSION_DIR}")
            shutil.copytree(str(CLASSROOM_EXTENSION_DIR), str(CLASSROOM_EXT_INSTALL_DIR), dirs_exist_ok=True)
            QApplication.clipboard().setText(str(CLASSROOM_EXT_INSTALL_DIR))
            return json.dumps({"path": str(CLASSROOM_EXT_INSTALL_DIR)})
        except Exception as e:
            return json.dumps({"error": f"Could not prepare the extension folder: {e}"})

    @Slot(str)
    def copyText(self, text):
        QApplication.clipboard().setText(text)

    @Slot(str, result=bool)
    def openBrowserExtensionsPage(self, browser):
        exe = _browser_exe(browser)
        if not exe: return False
        page = {"edge": "edge://extensions", "chrome": "chrome://extensions", "brave": "brave://extensions"}[browser]
        try:
            subprocess.Popen([exe, page]); return True
        except Exception: return False

    @Slot(result=bool)
    def classroomExtensionSeen(self):
        return bool(getattr(self.window, "extension_seen", False))

    @Slot(result=str)
    def classroomStoreUrl(self):
        return CLASSROOM_STORE_URL

    @Slot()
    def installClassroomExtension(self):
        # Open the extension's webstore listing (or the manual install page) in
        # Microsoft Edge specifically, even if another browser is the default.
        if CLASSROOM_STORE_URL:
            _open_in_edge(CLASSROOM_STORE_URL)
        else:
            _open_in_edge("edge://extensions")
            self.openClassroomExtensionFolder()

    @Slot(str)
    def openInEdge(self, url):
        """Open any URL in Microsoft Edge specifically (not the default browser)."""
        _open_in_edge(url)

    @Slot(result=str)
    def extensionId(self):
        """Configured extension ID (user-supplied; may differ per webstore)."""
        return CLASSROOM_EXTENSION_ID

    @Slot()
    def openClassroomExtensionFolder(self):
        if CLASSROOM_EXTENSION_DIR.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(CLASSROOM_EXTENSION_DIR)))
        else:
            self.integrationError.emit(f"The browser extension folder is missing: {CLASSROOM_EXTENSION_DIR}")

    @Slot(str, result=str)
    def pickPresentationFile(self, title):
        path, _ = QFileDialog.getOpenFileName(self.window, title, str(Path.home()), PRESENTATION_FILTER)
        return json.dumps({"path": path, "name": Path(path).name}, ensure_ascii=False) if path else json.dumps({"cancelled": True})

    @Slot(str, str, result=str)
    def importManualToCourse(self, course_id, section):
        """'Upload PDF here' while the user is inside a course card.

        Any PDF/slides file is accepted — any name, no [cls-] tag needed. The file is
        COPIED into this course (the user's original stays where it is). A tagged
        Classroom file is routed by its [clsk-] key to its own course when that course
        is known, and a Slide Diction Smart Package (.zip) creates/finds its course card
        from class-info.json. Results arrive via classroomLessonsAdded (one per file).
        """
        section = section if section in ("stream", "classwork") else "classwork"
        try:
            paths, _ = QFileDialog.getOpenFileNames(
                self.window, "Choose any file (PDF, slides, document, image, ...) or a Slide Diction package",
                str(Path.home()),
                "Lessons and packages (*.pdf *.ppt *.pptx *.pps *.ppsx *.odp *.doc *.docx *.xls *.xlsx *.zip *.txt *.csv *.png *.jpg *.jpeg *.gif *.webp *.mp4 *.mp3);;Slide Diction Smart Package (*.zip);;All files (*.*)")
        except Exception as e:
            return json.dumps({"error": str(e)})
        if not paths:
            return json.dumps({"cancelled": True})
        win = self.window
        if not hasattr(win, "_manual_workers"):
            win._manual_workers = []

        def work(path):
            p = Path(path)
            if p.suffix.lower() == ".zip":
                return json.dumps(win.classroom_import_smart_package(str(p), course_id, delete_source=False), ensure_ascii=False)
            folder_m = CLS_KEY_RE.search(p.stem)
            folder = cls_safe_key(folder_m.group(1)) if folder_m else ""
            cid = (cls_course_for_folder(folder) if folder else "") or course_id
            tag_m = CLS_TAG_RE.search(p.stem)
            fid = tag_m.group(1) if tag_m else ""
            if fid and folder and fid in cls_known_ids(folder):
                raise RuntimeError(f"Already in Slide Diction: {p.name}")
            sec_m = SEC_TAG_RE.search(p.stem)
            lesson = import_classroom_file(p, cid, (sec_m.group(1).lower() if sec_m else section),
                                           delete_source=False, source_label="manual")
            return json.dumps({"lesson": lesson, "folder": folder, "courseId": cid}, ensure_ascii=False)

        for path in paths:
            worker = BackgroundTask(lambda p=path: work(p), win)
            win._manual_workers.append(worker)

            def done(result, w=worker):
                if w in win._manual_workers:
                    win._manual_workers.remove(w)
                try:
                    payload = json.loads(result)
                except Exception:
                    return
                lesson = payload.get("lesson") or {}
                cls_record_file(payload.get("folder", ""), lesson.get("classroomFileId", ""), lesson.get("name", ""), lesson.get("id", ""), lesson.get("originalPath", ""))
                self.classroomLessonsAdded.emit(json.dumps({"courseId": payload.get("courseId", ""), "lesson": lesson}, ensure_ascii=False))

            def failed(msg, w=worker, n=Path(path).name):
                if w in win._manual_workers:
                    win._manual_workers.remove(w)
                self.classroomLessonsAdded.emit(json.dumps({"error": f"Could not add {n}: {msg}"}, ensure_ascii=False))

            worker.finished_result.connect(done)
            worker.failed_result.connect(failed)
            worker.start()
        return json.dumps({"started": len(paths)}, ensure_ascii=False)

    @Slot(str)
    def startBackup(self, courses_json):
        try:
            dest, _ = QFileDialog.getSaveFileName(self.window, "Save Slide Diction backup", str(Path.home()/"Documents"/"Slide Diction_backup.zip"), "Zip (*.zip)")
            if not dest:
                self.backupFinished.emit(json.dumps({"cancelled": True}))
                return
            worker = BackgroundTask(lambda: MainWindow._create_backup_archive(dest, courses_json), self.window)
            if not hasattr(self.window, "_backup_workers"): self.window._backup_workers = []
            self.window._backup_workers.append(worker)
            worker.finished_result.connect(lambda path: self.backupFinished.emit(json.dumps({"path": path})))
            worker.failed_result.connect(lambda msg: self.backupFinished.emit(json.dumps({"error": msg})))
            worker.finished_result.connect(lambda _v, w=worker: self.window._backup_workers.remove(w) if w in self.window._backup_workers else None)
            worker.failed_result.connect(lambda _v, w=worker: self.window._backup_workers.remove(w) if w in self.window._backup_workers else None)
            worker.start()
        except Exception as exc:
            self.backupFinished.emit(json.dumps({"error": str(exc)}))

    @Slot()
    def startRestore(self):
        try:
            src, _ = QFileDialog.getOpenFileName(self.window, "Choose Slide Diction backup", str(Path.home()/"Documents"), "Zip (*.zip)")
            if not src:
                self.restoreFinished.emit(json.dumps({"cancelled": True}))
                return
            worker = BackgroundTask(lambda: MainWindow._restore_backup_archive(src), self.window)
            if not hasattr(self.window, "_restore_workers"): self.window._restore_workers = []
            self.window._restore_workers.append(worker)
            worker.finished_result.connect(lambda data: self.restoreFinished.emit(json.dumps({"data": data})))
            worker.failed_result.connect(lambda msg: self.restoreFinished.emit(json.dumps({"error": msg})))
            worker.finished_result.connect(lambda _v, w=worker: self.window._restore_workers.remove(w) if w in self.window._restore_workers else None)
            worker.failed_result.connect(lambda _v, w=worker: self.window._restore_workers.remove(w) if w in self.window._restore_workers else None)
            worker.start()
        except Exception as exc:
            self.restoreFinished.emit(json.dumps({"error": str(exc)}))

    @Slot(str, str, str)
    def startImportTranslatedLesson(self, course_id, original_file, translated_file):
        """Run potentially expensive presentation conversion and PDF comparison off the UI thread."""
        try:
            worker = BackgroundTask(
                lambda: self.importTranslatedLesson(course_id, original_file, translated_file),
                self.window
            )
            if not hasattr(self.window, "_import_workers"):
                self.window._import_workers = []
            self.window._import_workers.append(worker)
            worker.finished_result.connect(self.importFinished.emit)
            worker.failed_result.connect(lambda message: self.importFinished.emit(json.dumps({"error": message})))
            worker.finished_result.connect(lambda _value, w=worker: self.window._import_workers.remove(w) if w in self.window._import_workers else None)
            worker.failed_result.connect(lambda _value, w=worker: self.window._import_workers.remove(w) if w in self.window._import_workers else None)
            worker.start()
        except Exception as exc:
            self.importFinished.emit(json.dumps({"error": str(exc)}))

    @Slot(str, str, str, result=str)
    def importTranslatedLesson(self, course_id, original_file, translated_file):
        """Import an existing original + translated PDF pair as a lesson."""
        try:
            if not fitz: raise RuntimeError("PyMuPDF is required. Install requirements.txt first.")
            lesson_id=f"{int(time.time()*1000)}-{os.getpid()}"
            lesson_dir=COURSES_DIR/safe_folder_name(course_id)/lesson_id; lesson_dir.mkdir(parents=True,exist_ok=True)
            o=convert_to_pdf(original_file,lesson_dir); t=convert_to_pdf(translated_file,lesson_dir)
            with fitz.open(str(o)) as src, fitz.open(str(t)) as tr:
                valid,_=count_valid_translated_pages(src,tr,get_languages()[1])
                if valid<1: raise RuntimeError("The translated file does not contain recognizable translated pages.")
                orig=lesson_dir/(safe_folder_name(Path(original_file).stem)+"_ORIGINAL.pdf")
                if Path(o).resolve()!=orig.resolve(): shutil.copy2(str(o),orig)
                combined=lesson_dir/"Slide Diction_Bangla_Combined.pdf"
                out=fitz.open(); out.insert_pdf(tr,from_page=0,to_page=valid-1); out.save(str(combined),garbage=4,deflate=True); out.close()
                total=len(src); remaining=total-valid; rem_path=""
                if remaining:
                    rp=lesson_dir/"Slide Diction_Remaining_English_round_1.pdf"
                    rem=fitz.open(); rem.insert_pdf(src,from_page=valid,to_page=total-1); rem.save(str(rp),garbage=4,deflate=True); rem.close(); rem_path=str(rp)
            lesson={"id":lesson_id,"name":Path(original_file).stem,"originalName":Path(original_file).name,"originalPath":str(orig),"lessonDir":str(lesson_dir),"sourcePath":rem_path or str(orig),"translatedPath":str(combined),"remainingPath":rem_path,"translatedPages":valid,"remainingPages":remaining,"progress":round(valid/max(1,total)*100),"round":1}
            return json.dumps({"lesson":lesson},ensure_ascii=False)
        except Exception as e:
            logging.exception("import translated lesson failed"); return json.dumps({"error":str(e)})

    @Slot(str, str, result=str)
    def exportTranslatedPdf(self, translated_path, original_name):
        try:
            src=Path(translated_path)
            if not src.exists(): raise FileNotFoundError("Translated PDF not found.")
            docs=QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation) or str(Path.home())
            default=Path(docs)/("Slide Diction - "+safe_folder_name(Path(original_name).stem)+".pdf")
            dest,_=QFileDialog.getSaveFileName(self.window,"Export translated PDF",str(default),"PDF files (*.pdf)")
            if not dest: return json.dumps({"cancelled":True})
            shutil.copy2(src,dest); return json.dumps({"path":dest})
        except Exception as e: return json.dumps({"error":str(e)})

    @Slot(str)
    def revealInFolder(self, path):
        pth=Path(path); QDesktopServices.openUrl(QUrl.fromLocalFile(str(pth.parent if pth.is_file() else pth)))

    @Slot(str, str)
    def setLanguages(self, src, dst):
        (APPDATA / "languages.json").write_text(json.dumps({"from": src, "to": dst}, ensure_ascii=False), encoding="utf-8")

    @Slot(str)
    def openUrl(self, url):
        if isinstance(url, str) and url.startswith("https://claude.ai/"):
            QDesktopServices.openUrl(QUrl(url))

    @Slot(result=str)
    def getGlossary(self):
        try: return (APPDATA/"glossary.txt").read_text(encoding="utf-8")
        except OSError: return ""

    @Slot(str)
    def setGlossary(self, value):
        (APPDATA/"glossary.txt").write_text(value.strip(),encoding="utf-8")

    def _docs_dir(self):
        return Path(QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation) or str(Path.home()))

    @Slot(result=str)
    def exportDiagnostics(self):
        try:
            dest,_=QFileDialog.getSaveFileName(self.window,"Save diagnostics",str(self._docs_dir()/"Slide Diction_diagnostics.zip"),"Zip (*.zip)")
            if not dest: return json.dumps({"cancelled":True})
            with zipfile.ZipFile(dest,"w",zipfile.ZIP_DEFLATED) as z:
                z.writestr("system.txt",f"Slide Diction\nPython {platform.python_version()}\n{platform.platform()}\nPyMuPDF: {bool(fitz)}\nVoice: {VOICE_AVAILABLE}\nUIAutomation: {PYWINAUTO_AVAILABLE}\n")
                log=APPDATA/"logs"/"Slide Diction.log"
                if log.exists(): z.write(log,"Slide Diction.log")
            return json.dumps({"path":dest})
        except Exception as e:
            logging.exception("diagnostics export failed"); return json.dumps({"error":str(e)})

    @Slot(str, result=str)
    def exportBackup(self, courses_json):
        try:
            dest,_=QFileDialog.getSaveFileName(self.window,"Save Slide Diction backup",str(self._docs_dir()/"Slide Diction_backup.zip"),"Zip (*.zip)")
            if not dest: return json.dumps({"cancelled":True})
            with zipfile.ZipFile(dest,"w",zipfile.ZIP_DEFLATED) as z:
                z.writestr("courses.json",courses_json)
                for folder in (COURSES_DIR,APPDATA/"CourseImages"):
                    if folder.exists():
                        for f in folder.rglob('*'):
                            if f.is_file(): z.write(f,f.relative_to(APPDATA).as_posix())
            return json.dumps({"path":dest})
        except Exception as e:
            logging.exception("backup failed"); return json.dumps({"error":str(e)})

    @Slot(result=str)
    def restoreBackup(self):
        try:
            src,_=QFileDialog.getOpenFileName(self.window,"Choose Slide Diction backup",str(self._docs_dir()),"Zip (*.zip)")
            if not src: return json.dumps({"cancelled":True})
            root=APPDATA.resolve()
            with zipfile.ZipFile(src) as z:
                if "courses.json" not in z.namelist(): raise ValueError("This is not a Slide Diction backup.")
                for name in z.namelist():
                    if name.endswith('/') or not (name=="courses.json" or name.startswith(("Courses/","CourseImages/"))): continue
                    target=(APPDATA/name).resolve()
                    if root not in target.parents: continue
                    target.parent.mkdir(parents=True,exist_ok=True)
                    with z.open(name) as fi, open(target,'wb') as fo: shutil.copyfileobj(fi,fo)
            return json.dumps({"data":(APPDATA/"courses.json").read_text(encoding="utf-8")})
        except Exception as e:
            logging.exception("restore failed"); return json.dumps({"error":str(e)})

    @Slot(str)
    def deleteCourseFolder(self, course_id):
        safe_id = safe_folder_name(course_id)
        p=COURSES_DIR / safe_id
        if p.exists(): shutil.rmtree(p,ignore_errors=True)
        image_dir = APPDATA / "CourseImages"
        if image_dir.exists():
            for image_path in image_dir.glob(f"{safe_id}_*"):
                try: image_path.unlink(missing_ok=True)
                except Exception: pass
        # Forget this course's Classroom mapping too: otherwise /lookup keeps
        # reporting a deleted card as "found" and the home pill falsely shows
        # "0 saved" for a course that is no longer in Slide Diction at all.
        with _cls_lock:
            idx = cls_index_load()
            entries = idx.get("courses") or {}
            stale = [f for f, e in entries.items() if isinstance(e, dict) and str(e.get("courseId") or "") == str(course_id)]
            for f in stale: entries.pop(f, None)
            if stale: cls_index_save(idx)

    @Slot(str)
    def deleteLessonFolder(self, lesson_id):
        for p in COURSES_DIR.glob(f"*/{lesson_id}"):
            shutil.rmtree(p,ignore_errors=True)



class EmbeddedClaudeDialog(QDialog):
    """Designed workflow companion window. Claude opens in a separate native browser window."""
    user_closed = Signal()
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Slide Diction â€” Workflow Preview")
        self.setWindowFlags(self.windowFlags() | Qt.Window)
        self.resize(470, 760); self.setMinimumSize(390, 620)
        self.browser_hwnd = None; self.browser_path = None; self.browser_pid = None
        self._suppress_user_close_signal = False; self.existing_hwnds=set(); self._launch_time=0
        self.setStyleSheet("""
            QDialog{background:#08090d;color:#f4f5fa} QLabel{color:#f4f5fa}
            QPushButton{background:#171b27;color:#f4f5fa;border:1px solid #343b50;border-radius:10px;padding:11px 14px;font-weight:600}
            QPushButton:hover{background:#252d42} QFrame#hero{background:#111827;border:1px solid #303b58;border-radius:16px}
            QFrame#step{background:#10131c;border:1px solid #292f40;border-radius:12px}
        """)
        root=QVBoxLayout(self); root.setContentsMargins(22,20,22,20); root.setSpacing(13)
        top=QHBoxLayout(); brand=QLabel("Slide Diction"); brand.setStyleSheet("font-size:24px;font-weight:800")
        tag=QLabel("WORKFLOW PREVIEW"); tag.setStyleSheet("color:#9eacff;font-size:10px;font-weight:800;letter-spacing:1.8px")
        top.addWidget(brand); top.addStretch(); top.addWidget(tag); root.addLayout(top)
        self.status=QLabel("Preparing your translation workspaceâ€¦")
        self.status.setWordWrap(True); self.status.setStyleSheet("background:#111827;border:1px solid #35405c;border-radius:14px;padding:16px;font-size:14px;line-height:1.5")
        root.addWidget(self.status)
        headline=QLabel("Your translation journey"); headline.setStyleSheet("font-size:17px;font-weight:700;margin-top:4px")
        root.addWidget(headline)
        self.step_labels=[]
        steps=[("01","Attach your PDF","Click Claude's message box and press Ctrl + V."),("02","Paste the instructions","Press Ctrl + V again, then review the file and prompt."),("03","Send to Claude","Press Enter or click Send when everything looks correct."),("04","Download the result","When Claude provides the translated PDF, download it."),("05","Read your slides","Slide Diction detects the new PDF, processes it and opens Reader.")]
        for num,title,desc in steps:
            card=QFrame(); card.setObjectName("step"); row=QHBoxLayout(card); row.setContentsMargins(13,11,13,11); row.setSpacing(12)
            number=QLabel(num); number.setFixedSize(36,36); number.setAlignment(Qt.AlignCenter); number.setStyleSheet("background:#242d45;color:#b9c7ff;border-radius:18px;font-weight:800")
            texts=QVBoxLayout(); t=QLabel(title); t.setStyleSheet("font-size:13px;font-weight:700"); d=QLabel(desc); d.setWordWrap(True); d.setStyleSheet("font-size:11px;color:#aeb4c4")
            texts.addWidget(t); texts.addWidget(d); row.addWidget(number); row.addLayout(texts,1); root.addWidget(card); self.step_labels.append((number,t,d,card))
        root.addStretch(1)
        note=QLabel("The browser and this workflow window are separate windows. Your browser session stays in your default browser. Slide Diction does not read passwords.")
        note.setWordWrap(True); note.setStyleSheet("color:#9299aa;font-size:10px;border-top:1px solid #292f40;padding-top:12px")
        root.addWidget(note)
        buttons=QHBoxLayout(); self.open_button=QPushButton("Open Claude again"); self.open_button.clicked.connect(self.launch_browser)
        self.close_button=QPushButton("Close workflow"); self.close_button.clicked.connect(self.close_claude_workspace)
        buttons.addWidget(self.open_button); buttons.addWidget(self.close_button); root.addLayout(buttons)
        self.poll_timer=QTimer(self); self.poll_timer.timeout.connect(self.poll_browser); self.poll_timer.start(350)
        # This dialog is created only by the user's Open Claude click in the lesson workflow.
        # Launch the default browser asynchronously after the separate instruction window appears.
        QTimer.singleShot(250, self.launch_browser)

    def set_status(self,text): self.status.setText(text)

    def _enum_windows(self):
        found=[]
        if os.name!='nt': return found
        user32=ctypes.windll.user32
        @ctypes.WINFUNCTYPE(ctypes.c_bool,wintypes.HWND,wintypes.LPARAM)
        def cb(hwnd,_):
            if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd)>0: found.append(int(hwnd))
            return True
        user32.EnumWindows(cb,0); return found

    def launch_browser(self):
        if self.browser_hwnd and os.name=="nt" and ctypes.windll.user32.IsWindow(self.browser_hwnd):
            ctypes.windll.user32.ShowWindow(self.browser_hwnd,9)
            ctypes.windll.user32.SetForegroundWindow(self.browser_hwnd)
            return
        if os.name!='nt':
            self.set_status("Opening Claude in your default browser. Keep this workflow window open for the instructions.")
            QDesktopServices.openUrl(QUrl("https://claude.ai/new")); return
        try:
            # Resolve Windows' current-user HTTPS association.
            browser=None
            try:
                shlwapi=ctypes.WinDLL("Shlwapi",use_last_error=True); assoc=shlwapi.AssocQueryStringW
                assoc.argtypes=[ctypes.c_ulong,ctypes.c_int,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.POINTER(wintypes.DWORD)]; assoc.restype=ctypes.c_long
                buf=ctypes.create_unicode_buffer(2048); chars=wintypes.DWORD(len(buf))
                if assoc(0x400,2,"https",None,buf,ctypes.byref(chars))==0 and buf.value: browser=buf.value
            except Exception: pass
            if not browser:
                import winreg
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice") as k: prog,_=winreg.QueryValueEx(k,"ProgId")
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,prog+r"\shell\open\command") as k: cmd,_=winreg.QueryValueEx(k,"")
                m=re.search(r'"([^\"]+\.exe)"',cmd,re.I); browser=m.group(1) if m else cmd.split()[0].strip('"')
            if not browser or not Path(browser).exists(): raise FileNotFoundError("Could not locate the Windows default browser.")
            self.browser_path=browser; self.existing_hwnds=set(self._enum_windows()); self._launch_time=time.time()
            low=browser.lower()
            if any(x in low for x in ("firefox","waterfox","librewolf")):
                args=[browser,"--new-window","https://claude.ai/new"]
            elif "msedge" in low or "chrome" in low or "brave" in low:
                args=[browser,"--app=https://claude.ai/new"]
            else: args=[browser,"https://claude.ai/new"]
            proc=subprocess.Popen(args,close_fds=True); self.browser_pid=proc.pid
            self.set_status("Opening Claude in a separate browser window. The voice instructions will begin after the browser is ready and focused.")
        except Exception as exc: self.set_status(f"Could not open your default browser: {exc}")

    def poll_browser(self):
        if os.name!='nt': return
        if self.browser_hwnd:
            if not ctypes.windll.user32.IsWindow(self.browser_hwnd):
                self.browser_hwnd=None
                if not self._suppress_user_close_signal:
                    self.user_closed.emit()
                self.close()
            return
        user32=ctypes.windll.user32; kernel32=ctypes.windll.kernel32
        names=("msedge.exe","chrome.exe","brave.exe","firefox.exe","opera.exe","vivaldi.exe","chromium.exe","waterfox.exe","librewolf.exe")
        for hwnd in self._enum_windows():
            if hwnd in self.existing_hwnds or user32.IsIconic(hwnd): continue
            pid=wintypes.DWORD(); user32.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
            try:
                h=kernel32.OpenProcess(0x1000,False,pid.value)
                if not h: continue
                buf=ctypes.create_unicode_buffer(1024); n=wintypes.DWORD(1024)
                ok=kernel32.QueryFullProcessImageNameW(h,0,buf,ctypes.byref(n)); kernel32.CloseHandle(h)
                if not ok or Path(buf.value).name.lower() not in names: continue
                ln=user32.GetWindowTextLengthW(hwnd); title=ctypes.create_unicode_buffer(ln+1); user32.GetWindowTextW(hwnd,title,ln+1)
                if "claude" not in title.value.lower(): continue
                self.browser_hwnd=hwnd
                # Keep the two native windows side by side; never SetParent or WS_CHILD.
                self._place_windows(hwnd)
                self.set_status("Claude is ready in its own browser window. Click the Claude message box to attach your PDF and paste the prompt.")
                self.parent().guided_voice_waiting_for_focus=True
                return
            except Exception: continue

    def _place_windows(self, browser_hwnd):
        if os.name!='nt': return
        user32=ctypes.windll.user32; rect=wintypes.RECT(); user32.SystemParametersInfoW(0x30,0,ctypes.byref(rect),0)
        left,top=rect.left,rect.top; width=rect.right-rect.left; height=rect.bottom-rect.top
        preview_w=max(390,int(width*.31)); browser_x=left+preview_w+10; browser_w=max(600,width-preview_w-10)
        # The workflow preview is a companion window, not a browser container.
        user32.SetWindowPos(int(self.winId()),0,left,top,preview_w,height,0x0004|0x0010|0x0040)
        user32.ShowWindow(browser_hwnd,9); user32.SetWindowPos(browser_hwnd,0,browser_x,top,browser_w,height,0x0004|0x0010|0x0040)

    def close_claude_workspace(self):
        hwnd=self.browser_hwnd
        if hwnd and os.name=='nt' and ctypes.windll.user32.IsWindow(hwnd):
            try: ctypes.windll.user32.PostMessageW(hwnd,0x0010,0,0)
            except Exception: pass
        self.browser_hwnd=None; self.close()

    def closeEvent(self,event):
        self.poll_timer.stop()
        hwnd=self.browser_hwnd
        if hwnd and os.name=='nt' and ctypes.windll.user32.IsWindow(hwnd):
            try: ctypes.windll.user32.PostMessageW(hwnd,0x0010,0,0)
            except Exception: pass
        self.browser_hwnd=None
        if not self._suppress_user_close_signal: self.user_closed.emit()
        super().closeEvent(event)


class BackgroundTask(QThread):
    finished_result = Signal(str)
    failed_result = Signal(str)
    def __init__(self, function, parent=None):
        super().__init__(parent); self.function=function
    def run(self):
        try: self.finished_result.emit(str(self.function()))
        except Exception as exc: self.failed_result.emit(str(exc))

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__(); self.setWindowTitle(APP_NAME); self.resize(1360,850); self.setMinimumSize(950,650)
        self.setStyleSheet("QMainWindow{background:#000;color:#fff;} QMenuBar,QMenu{background:#111;color:#fff;} QToolTip{background:#222;color:#fff;border:1px solid #555;}")
        self.active_lesson=None; self.active_lesson_id=None; self.first_paste_pending=False; self.last_ctrl_v=False; self.paste_stage=0
        self.prompt_verify_pending=False; self.prompt_verify_started=0.0; self.prompt_auto_sent=False; self.awaiting_user_send=False; self.last_enter=False
        self.claude_response_waiting=False; self.claude_download_clicked=False; self._claude_download_baseline=set(); self._last_uia_scan=0.0
        self.pending_downloads={}; self.download_baseline={}; self.download_armed=False; self.prompt_sent_at=0.0; self.lesson_selected_at=0.0; self.profile_dir=APPDATA/"web_profile"; self.profile_dir.mkdir(exist_ok=True)
        self.profile=QWebEngineProfile("Slide DictionProfile",self); self.profile.setPersistentStoragePath(str(self.profile_dir/"storage")); self.profile.setCachePath(str(self.profile_dir/"cache")); self.profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        self.view=QWebEngineView(self); page=QWebEnginePage(self.profile,self.view); self.view.setPage(page)
        settings=self.view.settings(); settings.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled,True); settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled,True); settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows,True); settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls,True); settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls,True)
        self.bridge=Bridge(self); self.channel=QWebChannel(page); self.channel.registerObject("slidedictionBridge",self.bridge); page.setWebChannel(self.channel)
        # The main window is a stack: layer 0 = the HTML UI (courses/lessons), layer 1 = the embedded reader.
        self.stack=QStackedWidget(self); self.stack.addWidget(self.view); self.setCentralWidget(self.stack)
        self.reader_panel=None
        if not HTML_FILE.exists(): QMessageBox.critical(self,"Slide Diction",f"Missing interface file:\n{HTML_FILE}"); raise FileNotFoundError(HTML_FILE)
        self.view.load(QUrl.fromLocalFile(str(HTML_FILE)))
        self.watch_timer=QTimer(self); self.watch_timer.timeout.connect(self.scan_downloads); self.watch_timer.start(500)
        EXT_SEEN_FLAG = APPDATA / "classroom_extension_seen.flag"
        self.extension_seen = EXT_SEEN_FLAG.exists()
        try:
            def _hello():
                self.extension_seen=True; self.bridge.classroomExtensionConnected.emit()
                try: EXT_SEEN_FLAG.write_text("1")
                except OSError: pass
            _ExtPingHandler.on_hello=_hello
            self._ping_server=http.server.ThreadingHTTPServer(("127.0.0.1", CLASSROOM_PING_PORT), _ExtPingHandler)
            threading.Thread(target=self._ping_server.serve_forever, daemon=True).start()
        except OSError:
            logging.warning("extension ping port %s unavailable", CLASSROOM_PING_PORT)
        self.classroom_course=None; self.classroom_course_until=0.0; self.classroom_seen={}; self.classroom_busy=set(); self._classroom_workers=[]
        # Baseline = files ALREADY in Downloads at startup. Leftovers from earlier
        # sessions must not silently import (and create their course cards) just
        # because the app opened: only downloads arriving AFTER launch import
        # automatically. Older packages/files are added deliberately via
        # "Upload PDF here" on a course page.
        try: self.classroom_baseline={str(p.resolve()) for p in self._classroom_files()}
        except OSError: self.classroom_baseline=set()
        self.classroom_import_until=0.0; self._cls_waiters={}
        _ExtPingHandler.window=self
        try:   # keep the browser's copy of the extension current (the browser only needs "reload" once)
            if CLASSROOM_EXT_INSTALL_DIR.exists() and CLASSROOM_EXTENSION_DIR.exists():
                shutil.copytree(str(CLASSROOM_EXTENSION_DIR), str(CLASSROOM_EXT_INSTALL_DIR), dirs_exist_ok=True)
        except Exception:
            logging.exception("could not refresh the installed extension copy")
        self.classroom_timer=QTimer(self); self.classroom_timer.timeout.connect(self.scan_classroom_inbox); self.classroom_timer.start(1200)
        self._foreground_hwnd = 0; self._foreground_checked_at = 0.0; self._foreground_is_browser = False
        self.key_timer=QTimer(self); self.key_timer.timeout.connect(self.check_paste_hotkey); self.key_timer.start(20)
        self.automation_timer=QTimer(self); self.automation_timer.timeout.connect(self.check_claude_automation); self.automation_timer.start(900)
        self.started_at=time.time(); self._browser_window=None; self.voice_worker=None
        self.guided_voice_waiting_for_focus = False
        self.current_voice_message = None
        self.current_voice_repeat = False
        self.paused_voice_for_focus = None
        # Preload/download the offline translation model in the background on
        # first app start, not only when the user first clicks Translate.
        self._engine_preload_worker = None
        QTimer.singleShot(0, self._preload_translation_engine)

    def _preload_translation_engine(self):
        """Build/download the bundled NLLB engine once, in a background thread."""
        if not SLIDEDICTION_TRANSLATE_AVAILABLE or _pt is None:
            return
        if _BUILTIN_ENGINE is not None or self._engine_preload_worker is not None:
            return
        worker = BackgroundTask(lambda: _get_builtin_translation_engine(), self)
        self._engine_preload_worker = worker
        worker.finished_result.connect(lambda _v: setattr(self, "_engine_preload_worker", None))
        worker.failed_result.connect(lambda msg: (logging.warning("translation engine preload failed: %s", msg), setattr(self, "_engine_preload_worker", None)))
        worker.start()

    # ---- Google Classroom inbox ------------------------------------------
    @staticmethod
    def _classroom_files():
        if not CLASSROOM_INBOX.exists(): return []
        # Baseline = every finished file already in Downloads (ANY type): only files that
        # appear afterwards (Slide Diction-tagged Classroom downloads, routed in _classroom_jobs)
        # are treated as new. Temp/partial suffixes excluded so a file still downloading
        # is not frozen into the baseline.
        return [p for p in CLASSROOM_INBOX.iterdir() if p.is_file() and p.suffix.lower() not in (".part", ".tmp", ".crdownload", ".download")]

    def arm_classroom(self, course_id):
        """Files already in the inbox ROOT are ignored; only new downloads become lessons of course_id.

        The armed course EXPIRES after an hour and is only ever a fallback for files with NO
        [clsk-] tag at all - a tagged file whose course is unknown is never guessed into the
        armed course (that mis-routed another class's PDF into the previously added course).
        """
        self.classroom_course = course_id
        self.classroom_course_until = time.time() + 3600
        self.classroom_baseline = {str(p.resolve()) for p in self._classroom_files()}
        self.classroom_seen.clear()

    def classroom_lookup(self, key):
        """Has this Classroom course already been imported? (used so single-file downloads join the right course)"""
        folder = cls_safe_key(key)
        cid = cls_course_for_folder(folder) if folder else ""
        return {"ok": True, "found": bool(cid), "courseId": cid}

    def classroom_import_active(self):
        return time.time() < self.classroom_import_until

    def classroom_upsert_course(self, data):
        """Called from the local-API thread. Creates (or finds) the course card in the UI and returns what is already imported."""
        key = str(data.get("key") or "").strip()
        name = str(data.get("name") or "").strip()
        if not key or not name: return {"ok": False, "error": "Missing course name."}
        req_id = uuid_hex()
        waiter = [threading.Event(), None]
        self._cls_waiters[req_id] = waiter
        try:
            payload = {"reqId": req_id, "key": key, "name": name[:200], "section": str(data.get("section") or "")[:200],
                       "faculty": str(data.get("faculty") or "")[:200], "photoDataUrl": str(data.get("photoDataUrl") or "")[:4_000_000]}
            self.bridge.classroomCourseRequest.emit(json.dumps(payload, ensure_ascii=False))
            got = waiter[0].wait(45)
        finally:
            self._cls_waiters.pop(req_id, None)
        res = waiter[1]
        if not got or not res:
            return {"ok": False, "error": "Slide Diction is not ready. Open Slide Diction, finish the welcome screens, and try again."}
        if res.get("error"): return {"ok": False, "error": str(res["error"])}
        course_id, created = res["courseId"], bool(res.get("created"))
        folder = cls_safe_key(key)
        with _cls_lock:
            idx = cls_index_load()
            entry = idx["courses"].setdefault(folder, {})
            if created or entry.get("courseId") != course_id:   # new, or the user deleted it in Slide Diction -> start fresh
                entry.clear(); entry["courseId"] = course_id; entry["files"] = {}
            entry["name"] = name; entry["key"] = key
            cls_index_save(idx)
        CLASSROOM_INBOX.mkdir(parents=True, exist_ok=True)
        return {"ok": True, "courseId": course_id, "created": created, "known": cls_known_ids(folder)}

    def classroom_import_smart_package(self, zip_path, target_course_id="", delete_source=True):
        """Import one offline Smart Package (.zip) downloaded while Slide Diction was closed.

        Creates/finds the course card from class-info.json (name, faculty, photo), then
        adds the single lesson file inside it. Already-known driveIds are skipped, so a
        second batch (e.g. 50 -> 60 files) only adds the new ones.
        Returns {"lesson": .., "folder": .., "courseId": ..}; raises on failure/duplicate.
        """
        read = _smart_package_read(zip_path)
        if not read:
            raise RuntimeError("Not a Slide Diction Smart Package (missing class-info.json or lesson file).")
        info = read["info"]
        fid = str(info.get("driveId") or info.get("fileId") or "")
        tag_m = CLS_TAG_RE.search(read["fileName"])
        if tag_m and not fid:
            fid = tag_m.group(1)
        key = str(info.get("courseKey") or info.get("key") or "")
        key_m = CLS_KEY_RE.search(read["fileName"])
        if key_m and not key:
            key = key_m.group(1)
        folder = cls_safe_key(key)
        sec_m = SEC_TAG_RE.search(read["fileName"])
        section = str(info.get("section") or info.get("sectionTab") or (sec_m.group(1).lower() if sec_m else "") or "classwork").lower()
        if section not in ("stream", "classwork"):
            section = "classwork"
        course_id = target_course_id or ""
        if folder:
            if fid and fid in cls_known_ids(folder):
                raise RuntimeError(f"Already in Slide Diction: {info.get('fileName') or Path(read['fileName']).name}")
            photo_data_url = ""
            if read["photoData"] and len(read["photoData"]) <= 4_000_000:
                mime = {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}.get(Path(read["photoName"]).suffix.lower(), "image/jpeg")
                photo_data_url = f"data:{mime};base64," + base64.b64encode(read["photoData"]).decode("ascii")
            res = self.classroom_upsert_course({
                "key": key, "name": str(info.get("name") or "Classroom course")[:200],
                "section": str(info.get("sectionName") or info.get("section") or "")[:200],
                "faculty": str(info.get("faculty") or "")[:200], "photoDataUrl": photo_data_url})
            if not res.get("ok"):
                raise RuntimeError(str(res.get("error") or "Slide Diction is not ready. Finish the welcome screens, then try again."))
            course_id = res["courseId"]
        if not course_id:
            raise RuntimeError("Open a course card in Slide Diction first, then import the package there.")
        stage_dir = Path(tempfile.mkdtemp(prefix="Slide Diction_smart_", dir=str(APPDATA)))
        try:
            stage = stage_dir / Path(read["fileName"]).name
            stage.write_bytes(read["data"])
            lesson = import_classroom_file(stage, course_id, section)
            if not lesson.get("topic") and str(info.get("topic") or "").strip():
                lesson["topic"] = str(info["topic"]).strip()[:60]
        finally:
            shutil.rmtree(stage_dir, ignore_errors=True)
        if delete_source:
            try: Path(zip_path).unlink()
            except OSError: pass
        return {"lesson": lesson, "folder": folder, "courseId": course_id}

    def _classroom_zip_jobs(self):
        """Smart Package .zips waiting in Downloads (offline extension downloads)."""
        jobs = []
        if not CLASSROOM_INBOX.exists(): return jobs
        try: entries = list(CLASSROOM_INBOX.iterdir())
        except OSError: return jobs
        for p in entries:
            if p.is_file() and p.suffix.lower() == ".zip" and _is_smart_package(p):
                jobs.append(p)
        return jobs

    def _classroom_jobs(self):
        """[(path, course_id, folder, section)] for Slide Diction-named Classroom files in C:\\Users\\<you>\\Downloads."""
        jobs = []
        if not CLASSROOM_INBOX.exists(): return jobs
        try: entries = list(CLASSROOM_INBOX.iterdir())
        except OSError: return jobs
        for p in entries:
            if p.is_file() and p.suffix.lower() not in (".part", ".tmp", ".crdownload", ".download"):
                if p.suffix.lower() == ".zip" and _is_smart_package(p): continue  # Smart Packages have their own import path
                # Only Classroom downloads, not every file in Downloads.
                if not p.name.upper().startswith("SLIDE DICTION"): continue
                if not CLS_TAG_RE.search(p.stem): continue
                key_m = CLS_KEY_RE.search(p.stem)
                folder = key_m.group(1) if key_m else ""
                cid = cls_course_for_folder(folder) if folder else ""
                if not cid and folder:
                    # Tagged for a course Slide Diction does not know yet. NEVER guess another
                    # course: leave the file in Downloads (re-download auto-adds its own
                    # course; "Upload PDF here" can also place it by hand).
                    continue
                if not cid:
                    # Legacy fallback, only for files with NO [clsk-] tag, and only while a
                    # course is freshly armed from its course page (expires after an hour).
                    armed_until = getattr(self, "classroom_course_until", 0.0)
                    if getattr(self, "classroom_course", None) and (not armed_until or time.time() < armed_until):
                        cid = self.classroom_course
                sec_m = SEC_TAG_RE.search(p.stem)
                section = sec_m.group(1).lower() if sec_m else "classwork"
                if cid: jobs.append((p, cid, folder or cid, section))
            elif p.is_dir():
                # Backwards compatibility with old Slide Diction Classroom subfolders.
                cid = cls_course_for_folder(p.name)
                if not cid: continue
                try: inner = list(p.iterdir())
                except OSError: continue
                for q in inner:   # <course>/<file>  or  <course>/stream|classwork/<file>
                    if q.is_file() and q.suffix.lower() not in (".part", ".tmp", ".crdownload", ".download"):
                        jobs.append((q, cid, p.name, "classwork"))
                    elif q.is_dir() and q.name in ("stream", "classwork"):
                        try: files = list(q.iterdir())
                        except OSError: continue
                        jobs += [(f, cid, p.name, q.name) for f in files if f.is_file() and f.suffix.lower() not in (".part", ".tmp", ".crdownload", ".download")]
        return jobs

    def scan_classroom_inbox(self):
        try:
            now = time.monotonic()
            # Offline Smart Packages (.zip in Downloads): import each once it is fully written.
            for zp in self._classroom_zip_jobs():
                zkey = str(zp.resolve())
                if zkey in self.classroom_baseline or zkey in self.classroom_busy: continue
                try: st = zp.stat()
                except OSError: continue
                if st.st_size <= 0: continue
                sig = (st.st_size, st.st_mtime_ns)
                old = self.classroom_seen.get(zkey)
                if not old or old[0] != sig:
                    self.classroom_seen[zkey] = (sig, now); continue
                if now - old[1] < 1.5: continue
                self.classroom_busy.add(zkey); self.classroom_seen.pop(zkey, None)
                worker = BackgroundTask(lambda p=zp: json.dumps(self.classroom_import_smart_package(str(p)), ensure_ascii=False), self)
                self._classroom_workers.append(worker)
                def zdone(result, w=worker, k=zkey):
                    self.classroom_busy.discard(k)
                    if w in self._classroom_workers: self._classroom_workers.remove(w)
                    try: payload = json.loads(result)
                    except Exception: return
                    lesson = payload.get("lesson") or {}
                    cls_record_file(payload.get("folder", ""), lesson.get("classroomFileId", ""), lesson.get("name", ""), lesson.get("id", ""), lesson.get("originalPath", ""))
                    self.bridge.classroomLessonsAdded.emit(json.dumps({"courseId": payload.get("courseId", ""), "lesson": lesson}, ensure_ascii=False))
                def zfailed(msg, w=worker, k=zkey, n=zp.name):
                    self.classroom_busy.discard(k)
                    if "not ready" not in msg:  # welcome screens not finished yet: retry on a later scan
                        self.classroom_baseline.add(k)
                    if w in self._classroom_workers: self._classroom_workers.remove(w)
                    logging.error("smart package import failed for %s: %s", n, msg)
                    self.bridge.classroomLessonsAdded.emit(json.dumps({"error": f"Could not add {n}: {msg}"}, ensure_ascii=False))
                worker.finished_result.connect(zdone); worker.failed_result.connect(zfailed); worker.start()
            for p, course_id, folder, section in self._classroom_jobs():
                key = str(p.resolve())
                if key in self.classroom_baseline or key in self.classroom_busy: continue
                try: st = p.stat()
                except OSError: continue
                if st.st_size <= 0: continue
                sig = (st.st_size, st.st_mtime_ns)
                old = self.classroom_seen.get(key)
                if not old or old[0] != sig:
                    self.classroom_seen[key] = (sig, now); continue
                if now - old[1] < 1.5: continue   # still being written by the browser
                self.classroom_busy.add(key); self.classroom_seen.pop(key, None)
                worker = BackgroundTask(lambda p=p, c=course_id, s=section: json.dumps(import_classroom_file(p, c, s), ensure_ascii=False), self)
                self._classroom_workers.append(worker)
                def done(result, w=worker, k=key, c=course_id, f=folder):
                    self.classroom_busy.discard(k)
                    if w in self._classroom_workers: self._classroom_workers.remove(w)
                    lesson = json.loads(result)
                    cls_record_file(f, lesson.get("classroomFileId", ""), lesson.get("name", ""), lesson.get("id", ""), lesson.get("originalPath", ""))
                    self.bridge.classroomLessonsAdded.emit(json.dumps({"courseId": c, "lesson": lesson}, ensure_ascii=False))
                def failed(msg, w=worker, k=key, n=p.name):
                    self.classroom_busy.discard(k); self.classroom_baseline.add(k)  # do not retry a bad file forever
                    if w in self._classroom_workers: self._classroom_workers.remove(w)
                    logging.error("classroom import failed for %s: %s", n, msg)
                    self.bridge.classroomLessonsAdded.emit(json.dumps({"error": f"Could not add {n}: {msg}"}, ensure_ascii=False))
                worker.finished_result.connect(done); worker.failed_result.connect(failed); worker.start()
        except Exception:
            logging.exception("classroom inbox scan failed")

    # ---- embedded reader -------------------------------------------------
    def show_reader(self, original_path, translated_path):
        """Show the reader inside this window, replacing any reader already open."""
        self.close_reader()
        panel = ReaderPanel(original_path, translated_path, self)
        panel.back_requested.connect(self.close_reader)
        self.reader_panel = panel
        self.stack.addWidget(panel)
        self.stack.setCurrentWidget(panel)
        self.raise_(); self.activateWindow()
        panel.setFocus(Qt.OtherFocusReason)

    def close_reader(self):
        """Back to the course page (the HTML UI keeps its state while the reader is open)."""
        panel = self.reader_panel
        if panel is None:
            return
        self.reader_panel = None
        if self.isFullScreen():
            self.showMaximized()
        self.stack.setCurrentWidget(self.view)
        self.stack.removeWidget(panel)
        panel.shutdown()
        panel.deleteLater()

    def _build_tools_menu(self):
        menu=self.menuBar().addMenu("Tools")
        glossary=menu.addAction("Translation glossaryâ€¦"); glossary.triggered.connect(self.edit_glossary)
        backup=menu.addAction("Back up courses and lessonsâ€¦"); backup.triggered.connect(self.backup_courses)
        restore=menu.addAction("Restore backupâ€¦"); restore.triggered.connect(self.restore_courses)
        menu.addSeparator()
        imp=menu.addAction("Import translated lessonâ€¦"); imp.triggered.connect(self.import_lesson_dialog)
        diag=menu.addAction("Export diagnosticsâ€¦"); diag.triggered.connect(self.export_diagnostics)

    def edit_glossary(self):
        current=self.bridge.getGlossary()
        value,ok=QInputDialog.getMultiLineText(self,"Translation glossary","One term per line. These terms will be preserved in the source language:",current)
        if ok: self.bridge.setGlossary(value); QMessageBox.information(self,"Slide Diction","Glossary saved.")

    def backup_courses(self):
        # Ask the WebEngine page for course metadata asynchronously; archive creation runs off the UI thread.
        self.view.page().runJavaScript("JSON.stringify(courses)", self._start_backup)

    def _start_backup(self, value):
        if value is None: return
        dest,_=QFileDialog.getSaveFileName(self,"Save Slide Diction backup",str(Path.home()/"Documents"/"Slide Diction_backup.zip"),"Zip (*.zip)")
        if not dest: return
        self._backup_worker=BackgroundTask(lambda:self._create_backup_archive(dest,value),self)
        self._backup_worker.finished_result.connect(lambda _:QMessageBox.information(self,"Backup",f"Backup saved to:\n{dest}"))
        self._backup_worker.failed_result.connect(lambda msg:QMessageBox.warning(self,"Backup",msg))
        self._backup_worker.start()

    @staticmethod
    def _create_backup_archive(dest, value):
        with zipfile.ZipFile(dest,"w",zipfile.ZIP_DEFLATED) as z:
            z.writestr("courses.json",value)
            for folder in (COURSES_DIR,APPDATA/"CourseImages"):
                if folder.exists():
                    for f in folder.rglob("*"):
                        if f.is_file(): z.write(f,f.relative_to(APPDATA).as_posix())
        return dest

    def restore_courses(self):
        src,_=QFileDialog.getOpenFileName(self,"Choose Slide Diction backup",str(Path.home()/"Documents"),"Zip (*.zip)")
        if not src: return
        self._restore_worker=BackgroundTask(lambda:self._restore_backup_archive(src),self)
        self._restore_worker.finished_result.connect(self._restore_finished)
        self._restore_worker.failed_result.connect(lambda msg:QMessageBox.warning(self,"Restore",msg))
        self._restore_worker.start()

    @staticmethod
    def _restore_backup_archive(src):
        root=APPDATA.resolve()
        with zipfile.ZipFile(src) as z:
            if "courses.json" not in z.namelist(): raise ValueError("This is not a Slide Diction backup.")
            for name in z.namelist():
                if name.endswith("/") or not (name=="courses.json" or name.startswith(("Courses/","CourseImages/"))): continue
                target=(APPDATA/name).resolve()
                if root not in target.parents: continue
                target.parent.mkdir(parents=True,exist_ok=True)
                with z.open(name) as fi, open(target,"wb") as fo: shutil.copyfileobj(fi,fo)
        return (APPDATA/"courses.json").read_text(encoding="utf-8")

    def _restore_finished(self, data):
        self.view.page().runJavaScript("localStorage.setItem('userCourses', " + json.dumps(data) + "); location.reload();")
        QMessageBox.information(self,"Restore","Backup restored. Slide Diction will reload your courses.")

    def import_lesson_dialog(self):
        # Use the active course if the dashboard exposes it; otherwise ask for its ID.
        course_id,ok=QInputDialog.getText(self,"Import translated lesson","Enter the course ID (shown in the course data):")
        if not ok or not course_id.strip(): return
        original,_=QFileDialog.getOpenFileName(self,"Choose original PDF or presentation",str(Path.home()),PRESENTATION_FILTER)
        if not original: return
        translated,_=QFileDialog.getOpenFileName(self,"Choose translated PDF or presentation",str(Path.home()),PRESENTATION_FILTER)
        if not translated: return
        self._import_worker=BackgroundTask(lambda:self.bridge.importTranslatedLesson(course_id,original,translated),self)
        self._import_worker.finished_result.connect(self._import_finished)
        self._import_worker.failed_result.connect(lambda msg:QMessageBox.warning(self,"Import lesson",msg))
        self._import_worker.start()
        QMessageBox.information(self,"Import lesson","Import started in the background. Slide Diction remains responsive while it processes the files.")

    def _import_finished(self,payload):
        result=json.loads(payload)
        if result.get("error"): QMessageBox.warning(self,"Import lesson",result["error"])
        else: QMessageBox.information(self,"Import lesson","Lesson imported successfully. Refresh the course page to see it.")

    def export_diagnostics(self):
        result=json.loads(self.bridge.exportDiagnostics())
        if result.get("path"): QMessageBox.information(self,"Diagnostics",f"Saved to:\n{result['path']}")
        elif result.get("error"): QMessageBox.warning(self,"Diagnostics",result['error'])

    def start_guided_voice(self, message, repeat=False):
        self.stop_instruction_voice()
        self.current_voice_message = message
        self.current_voice_repeat = bool(repeat)
        self.paused_voice_for_focus = None
        worker = VoiceWorker(self, message=message, repeat=repeat)
        self.voice_worker = worker
        worker.failed.connect(self.bridge.integrationError.emit)
        worker.start()

    def play_instruction_voice(self, automatic=False):
        if self.voice_worker is not None and self.voice_worker.isRunning():
            return
        if automatic:
            count_file = APPDATA / "voice_auto_play_count.txt"
            try: count = int(count_file.read_text(encoding="utf-8")) if count_file.exists() else 0
            except Exception: count = 0
            if count >= 5:
                return
        else:
            count_file = None
        worker = VoiceWorker(self, message=VOICE_MESSAGE, repeat=False)
        self.voice_worker = worker
        worker.failed.connect(self.bridge.integrationError.emit)
        if automatic and count_file is not None:
            def count_completed_playback():
                try:
                    current = int(count_file.read_text(encoding="utf-8")) if count_file.exists() else 0
                except Exception:
                    current = 0
                count_file.write_text(str(min(5, current + 1)), encoding="utf-8")
            worker.completed.connect(count_completed_playback)
        worker.start()

    def stop_instruction_voice(self):
        worker = self.voice_worker
        if worker is not None and worker.isRunning():
            worker.request_stop()
            worker.wait(1500)

    def closeEvent(self, event):
        self.close_reader()
        self.stop_instruction_voice()
        if self._browser_window is not None:
            self._browser_window._suppress_user_close_signal = True
            self._browser_window.close()
            self._browser_window = None
        super().closeEvent(event)

    def open_embedded_claude(self):
        if self._browser_window is not None and self._browser_window.isVisible():
            self._browser_window.raise_(); self._browser_window.activateWindow(); return
        self._browser_window = EmbeddedClaudeDialog(self)
        self._browser_window.user_closed.connect(self.on_claude_workspace_user_closed)
        self._browser_window.show(); self._browser_window.raise_(); self._browser_window.activateWindow()

    def on_claude_workspace_user_closed(self):
        """Cancel audio and pending keyboard automation when the user closes Claude."""
        self.stop_instruction_voice()
        self.first_paste_pending = False
        self.last_ctrl_v = False
        self.paste_stage = 0
        self.prompt_verify_pending = False
        self.prompt_auto_sent = False
        self.awaiting_user_send = False
        self.last_enter = False
        self.claude_response_waiting = False
        self.claude_download_clicked = False
        self.guided_voice_waiting_for_focus = False
        self.paused_voice_for_focus = None

    def _snapshot_slidediction_downloads(self):
        """Snapshot all existing Downloads files, not just Slide Diction-named files.

        Claude may sanitize or rename the artifact filename. The reliable
        distinction is whether a PDF appeared/changed after this round was sent.
        """
        snapshot = {}
        try:
            for path in DOWNLOADS.iterdir():
                if path.is_file():
                    try:
                        st = path.stat()
                        snapshot[str(path.resolve())] = (st.st_size, st.st_mtime_ns)
                    except OSError:
                        pass
        except OSError:
            pass
        return snapshot

    def set_active_lesson(self,data):
        self.active_lesson=data; self.active_lesson_id=data["lessonId"]; self.pending_downloads.clear()
        # The round starts when the user selects the source PDF (or starts the
        # saved-remaining-PDF workflow), not when they press Enter in Claude.
        # Any NEW Slide Diction-named PDF appearing at least two seconds after this
        # point is eligible, even if the user sends the prompt manually or
        # ignores the guided Ctrl+V sequence.
        self.download_baseline = self._snapshot_slidediction_downloads()
        self.lesson_selected_at = float(data.get("selectedAt") or time.time())
        self.download_armed = True
        self.prompt_sent_at = 0.0

    def browser_is_foreground(self):
        """True only while the separately launched Claude browser is foreground."""
        if os.name != "nt" or self._browser_window is None or not self._browser_window.isVisible():
            return False
        hwnd=int(getattr(self._browser_window,"browser_hwnd",0) or 0)
        if not hwnd or not ctypes.windll.user32.IsWindow(hwnd): return False
        try:
            user32=ctypes.windll.user32; foreground=int(user32.GetForegroundWindow() or 0)
            if not foreground: return False
            root=int(user32.GetAncestor(foreground,2) or foreground)
            browser_root=int(user32.GetAncestor(hwnd,2) or hwnd)
            if root!=browser_root: return False
            class GUITHREADINFO(ctypes.Structure):
                _fields_=[("cbSize",wintypes.DWORD),("flags",wintypes.DWORD),("hwndActive",wintypes.HWND),("hwndFocus",wintypes.HWND),("hwndCapture",wintypes.HWND),("hwndMenuOwner",wintypes.HWND),("hwndMoveSize",wintypes.HWND),("hwndCaret",wintypes.HWND),("rcCaret",wintypes.RECT)]
            pid=wintypes.DWORD(); tid=user32.GetWindowThreadProcessId(hwnd,ctypes.byref(pid)); info=GUITHREADINFO(); info.cbSize=ctypes.sizeof(info)
            if not user32.GetGUIThreadInfo(tid,ctypes.byref(info)): return foreground==hwnd
            focus=int(info.hwndFocus or 0)
            return focus==hwnd or bool(user32.IsChild(hwnd,focus)) or foreground==hwnd
        except Exception: return False

    def check_paste_hotkey(self):
        if os.name != "nt":
            return
        browser_focused = self.browser_is_foreground()
        if not browser_focused:
            self.last_ctrl_v = False
            self.last_enter = False
            if self.voice_worker is not None and self.voice_worker.isRunning():
                self.paused_voice_for_focus = (self.current_voice_message, self.current_voice_repeat)
                self.stop_instruction_voice()
            return
        if self.guided_voice_waiting_for_focus:
            self.guided_voice_waiting_for_focus = False
            self.bridge.pasteDetected.emit(7)
        elif self.paused_voice_for_focus:
            message, repeat = self.paused_voice_for_focus
            self.paused_voice_for_focus = None
            if message:
                self.start_guided_voice(message, repeat)
        try:
            user32 = ctypes.windll.user32
            ctrl = bool(user32.GetAsyncKeyState(0x11) & 0x8000)
            v = bool(user32.GetAsyncKeyState(0x56) & 0x8000)
            pressed = ctrl and v
            if self.first_paste_pending and pressed and not self.last_ctrl_v:
                if self.paste_stage == 0:
                    self.paste_stage = 1
                    # The first Ctrl+V is the file-attachment action. Stop the
                    # repeating "upload the file" instruction immediately,
                    # then copy the prompt after the browser has handled paste.
                    self.stop_instruction_voice()
                    QTimer.singleShot(800, self.copy_prompt_after_first_paste)
                elif self.paste_stage == 1:
                    self.paste_stage = 2
                    self.first_paste_pending = False
                    self.awaiting_user_send = True
                    self.prompt_verify_pending = False
                    self.prompt_auto_sent = False
                    self._snapshot_claude_download_buttons()
                    self.stop_instruction_voice()
                    self.bridge.pasteDetected.emit(2)
            self.last_ctrl_v = pressed

            enter = bool(user32.GetAsyncKeyState(0x0D) & 0x8000)
            if self.awaiting_user_send and enter and not self.last_enter:
                self.arm_download_after_user_send()
            self.last_enter = enter
        except Exception:
            pass

    def arm_download_after_user_send(self):
        if not self.awaiting_user_send:
            return
        self.awaiting_user_send = False
        self.prompt_auto_sent = True
        self.pending_downloads.clear()
        # download_baseline was captured when the source file was selected.
        # Do not replace it here: any Slide Diction PDF already in Downloads before
        # this lesson/round began must remain ineligible for this round.
        self.prompt_sent_at = time.time()
        # Monitoring was already armed at source selection. Keep the original
        # baseline so files downloaded before/after manual send are handled.
        self.download_armed = True
        self.claude_response_waiting = True
        self.claude_download_clicked = False
        self.bridge.pasteDetected.emit(3)

    def copy_prompt_after_first_paste(self):
        QApplication.clipboard().setText(current_prompt())
        self.stop_instruction_voice()
        self.bridge.pasteDetected.emit(1)

    @staticmethod
    def _uia_text(element):
        parts = []
        try:
            name = element.element_info.name
            if name: parts.append(str(name))
        except Exception: pass
        try:
            value = element.iface_value.CurrentValue
            if value: parts.append(str(value))
        except Exception: pass
        try:
            value = element.window_text()
            if value: parts.append(str(value))
        except Exception: pass
        return " ".join(parts)

    def _browser_uia_window(self):
        if not PYWINAUTO_AVAILABLE or not self._browser_window:
            return None
        hwnd = getattr(self._browser_window, "browser_hwnd", None)
        if not hwnd: return None
        try: return Desktop(backend="uia").window(handle=int(hwnd))
        except Exception: return None

    def _prompt_is_visible(self):
        window = self._browser_uia_window()
        if window is None: return False
        expected = "I have this PowerPoint/PDF slide deck"
        try:
            for element in window.descendants():
                try:
                    if not element.is_visible(): continue
                except Exception: pass
                if expected in self._uia_text(element): return True
        except Exception: return False
        return False

    @staticmethod
    def _send_enter_to_browser():
        if os.name == "nt":
            user32 = ctypes.windll.user32
            user32.keybd_event(0x0D, 0, 0, 0)
            user32.keybd_event(0x0D, 0, 0x0002, 0)

    def _snapshot_claude_download_buttons(self):
        """Remember download controls already present before this prompt is sent."""
        self._claude_download_baseline = set()
        window = self._browser_uia_window()
        if window is None:
            return
        try:
            for item in window.descendants():
                try:
                    name = (item.element_info.name or "").strip().lower()
                    if item.element_info.control_type in ("Button", "Hyperlink", "MenuItem") and "download" in name:
                        self._claude_download_baseline.add(self._download_fingerprint(item))
                except Exception:
                    continue
        except Exception:
            pass

    @staticmethod
    def _download_fingerprint(element):
        try:
            rect = element.rectangle()
            return (element.element_info.name, rect.left, rect.top, rect.right, rect.bottom)
        except Exception:
            try: return (element.element_info.name, element.element_info.runtime_id)
            except Exception: return (element.element_info.name, id(element))

    def _find_claude_download_button(self, only_new=False):
        window = self._browser_uia_window()
        if window is None: return None
        candidates = []
        try:
            for element in window.descendants():
                try:
                    if not element.is_visible() or not element.is_enabled(): continue
                except Exception: pass
                try:
                    kind = element.element_info.control_type
                    name = (element.element_info.name or "").strip().lower()
                except Exception:
                    continue
                # Firefox/Claude versions expose artifact controls with names
                # such as "Download", "Download file", "Download PDF", or
                # longer accessible labels. Match the action, not one exact label.
                if kind not in ("Button", "Hyperlink", "MenuItem", "Text", "Custom") or "download" not in name:
                    continue
                fingerprint = self._download_fingerprint(element)
                if only_new and fingerprint in self._claude_download_baseline:
                    continue
                candidates.append(element)
        except Exception: return None
        return candidates[-1] if candidates else None

    def check_claude_automation(self):
        if os.name != "nt" or not self._browser_window or not self._browser_window.isVisible(): return
        if self.awaiting_user_send:
            # Enter is detected directly by check_paste_hotkey. If the user clicks
            # Claude's Send button instead, recognize Claude's active-generation
            # controls through UI Automation. This avoids falsely rejecting a
            # successfully pasted prompt because Firefox/Claude exposes editor
            # text differently to accessibility APIs.
            now = time.monotonic()
            if now - self._last_uia_scan >= 1.0:
                self._last_uia_scan = now
                window = self._browser_uia_window()
                if window is not None:
                    try:
                        for item in window.descendants():
                            try:
                                name = (item.element_info.name or "").strip().lower()
                                kind = item.element_info.control_type
                                if kind == "Button" and any(token in name for token in ("stop response", "stop generating", "cancel response")):
                                    self.arm_download_after_user_send()
                                    break
                            except Exception:
                                continue
                    except Exception:
                        pass
            return
        if self.claude_response_waiting and not self.claude_download_clicked:
            now = time.monotonic()
            if now - self._last_uia_scan < 2.0: return
            self._last_uia_scan = now
            button = self._find_claude_download_button(only_new=True)
            if button is not None:
                try:
                    # Announce that Claude has presented a downloadable file
                    # before activating the control. This is distinct from the
                    # earlier "message sent" announcement.
                    self.bridge.pasteDetected.emit(6)
                    try: button.invoke()
                    except Exception: button.click_input()
                    self.claude_download_clicked = True
                    self.claude_response_waiting = False
                    self.bridge.pasteDetected.emit(4)
                except Exception as exc:
                    print("Claude automatic download click failed:", exc)

    @staticmethod
    def is_slidediction_download(path: Path) -> bool:
        """Accept Slide Diction-prefixed PDFs, including Windows-safe prefix variants."""
        if path.suffix.lower() != ".pdf":
            return False
        stem = path.stem.strip()
        upper = stem.upper()
        prefixes = ("Slide Diction:", "Slide Dictionï¼š", "Slide Diction -", "Slide Diction_", "Slide Diction ")
        return any(upper.startswith(prefix) for prefix in prefixes)

    def scan_downloads(self):
        """Detect a newly downloaded Slide Diction PDF from source-selection time.

        Do not require the guided Ctrl+V/Enter sequence: users may complete the
        Claude workflow in their own way. A matching PDF that was not present
        when the source was selected becomes the target once it is at least
        two seconds newer and its size/mtime have stayed stable for 2.5 seconds.
        """
        if not self.active_lesson or not self.active_lesson_id or not self.download_armed:
            return
        try:
            if not DOWNLOADS.exists():
                return
            now = time.monotonic()
            for p in DOWNLOADS.iterdir():
                if not p.is_file() or not self.is_slidediction_download(p):
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                # Ignore files that predate selection, and allow the browser a
                # moment to finish creating the download entry.
                if st.st_size <= 0 or st.st_mtime < self.lesson_selected_at + 2.0:
                    continue
                key = str(p.resolve())
                signature = (st.st_size, st.st_mtime_ns)
                baseline_signature = self.download_baseline.get(key)
                if baseline_signature is not None and signature == baseline_signature:
                    self.pending_downloads.pop(key, None)
                    continue
                old = self.pending_downloads.get(key)
                if old and old[0] == signature:
                    if now - old[1] >= 2.5:
                        # A matching new document is authoritative even if the
                        # user did not follow the voice instructions. Stop all
                        # repeating guidance before processing it.
                        self.stop_instruction_voice()
                        self.process_download(p)
                        break
                else:
                    self.pending_downloads[key] = (signature, now)
        except Exception as e:
            print("Download scan:", e)

    def process_download(self, source_file: Path):
        """Append only validated translated pages and rebuild the remaining suffix."""
        data = self.active_lesson
        if not data:
            return

        lesson_dir = Path(data["lessonDir"])
        lesson_dir.mkdir(parents=True, exist_ok=True)
        source_path = Path(data["sourcePath"])
        if not source_path.is_file():
            self.bridge.integrationError.emit(f"Current source PDF not found: {source_path}")
            return
        if source_file.suffix.lower() != ".pdf" or not fitz:
            self.bridge.integrationError.emit(
                "The downloaded file was saved, but page comparison requires a PDF and PyMuPDF. Please download a PDF."
            )
            return

        # The round number is based on durable remaining-PDF files, not temporary
        # folders (which are removed after processing).
        existing_rounds = []
        for path in lesson_dir.glob("Slide Diction_Remaining_English_round_*.pdf"):
            match = re.search(r"_round_(\d+)\.pdf$", path.name, re.IGNORECASE)
            if match:
                existing_rounds.append(int(match.group(1)))
        round_no = max(existing_rounds, default=0) + 1
        round_dir = lesson_dir / f"round_{round_no}"
        while round_dir.exists():
            round_no += 1
            round_dir = lesson_dir / f"round_{round_no}"
        round_dir.mkdir(parents=True)
        moved = round_dir / source_file.name

        source_doc = translated_doc = old_doc = merged = rem = None
        try:
            shutil.move(str(source_file), str(moved))
            source_doc = fitz.open(str(source_path))
            translated_doc = fitz.open(str(moved))
            source_count = len(source_doc)
            if source_count < 1 or len(translated_doc) < 1:
                raise RuntimeError("The source or downloaded translated PDF contains no pages.")

            target_language = get_languages()[1]
            valid_count, _ = count_valid_translated_pages(source_doc, translated_doc, target_language)
            if valid_count < 1:
                raise RuntimeError(
                    "No translated pages were detected. The downloaded PDF appears untranslated; "
                    "nothing was added to the combined PDF."
                )

            # The current source is always the untranslated suffix of the original.
            original_path = Path(data.get("originalPath", source_path))
            if not original_path.is_file():
                original_path = source_path
            original_doc = fitz.open(str(original_path))
            total_original = len(original_doc)
            original_doc.close()
            page_offset = total_original - source_count
            if page_offset < 0:
                raise RuntimeError("The current remaining PDF is larger than the original PDF; refusing to corrupt page tracking.")

            cumulative = lesson_dir / "Slide Diction_Bangla_Combined.pdf"
            if cumulative.exists():
                old_doc = fitz.open(str(cumulative))
                previous_count = len(old_doc)
                if previous_count != page_offset:
                    raise RuntimeError(
                        f"Page history mismatch: the combined PDF has {previous_count} pages, "
                        f"but the current remaining PDF starts at original page {page_offset + 1}. "
                        "The existing combined PDF was left unchanged."
                    )
                merged = fitz.open()
                merged.insert_pdf(old_doc)
                # Windows keeps the existing PDF locked while a PyMuPDF
                # document handle is open. Close it before replacing the file.
                old_doc.close()
                old_doc = None
            else:
                previous_count = 0
                if page_offset != 0:
                    raise RuntimeError(
                        "The combined translated PDF is missing even though this is not the first page batch. "
                        "The existing files were left unchanged."
                    )
                merged = fitz.open()

            # Only append the consecutive, validated prefix. Never append the
            # untranslated tail or blindly trust the downloaded PDF page count.
            merged.insert_pdf(translated_doc, from_page=0, to_page=valid_count - 1)
            tmp = cumulative.with_name(cumulative.stem + ".tmp.pdf")
            if tmp.exists():
                tmp.unlink()
            merged.save(str(tmp), garbage=4, deflate=True)
            merged.close()
            merged = None
            try:
                # All handles to the previous combined PDF are closed above.
                # os.replace is atomic on the same volume and replaces the
                # previous combined PDF without leaving a partially-written file.
                os.replace(str(tmp), str(cumulative))
            except PermissionError as exc:
                try:
                    if tmp.exists():
                        tmp.unlink()
                except Exception:
                    pass
                raise PermissionError(
                    "Windows could not replace Slide Diction_Bangla_Combined.pdf. "
                    "Close any PDF viewer showing the combined translation, "
                    "then retry this round."
                ) from exc

            remaining_count = source_count - valid_count
            remaining_path = lesson_dir / f"Slide Diction_Remaining_English_round_{round_no}.pdf"
            if remaining_count:
                rem = fitz.open()
                rem.insert_pdf(source_doc, from_page=valid_count, to_page=source_count - 1)
                rem.save(str(remaining_path), garbage=4, deflate=True)
                rem.close()
                rem = None

            # Keep the user's original file in its private lesson folder after
            # the first successful batch; do not move it before validation.
            original_source = Path(data.get("originalSourcePath", "")) if data.get("originalSourcePath") else None
            original_path_for_reader = Path(data.get("originalPath", source_path))
            if original_source and original_source.exists() and original_source.resolve() != original_path_for_reader.resolve():
                destination = lesson_dir / original_source.name
                if destination.exists() and destination.resolve() != original_source.resolve():
                    destination = lesson_dir / f"{original_source.stem}_source{original_source.suffix}"
                try:
                    shutil.move(str(original_source), str(destination))
                    original_path_for_reader = destination
                    data["originalPath"] = str(destination)
                except Exception as move_exc:
                    logging.warning("Could not move original source after translation download: %s", move_exc)

            translated_total = previous_count + valid_count
            progress_value = min(100, round(translated_total / max(1, total_original) * 100))
            data["sourcePath"] = str(remaining_path) if remaining_count else str(source_path)
            self.active_lesson = data
            result = {
                "lessonId": data["lessonId"],
                "translatedPath": str(cumulative),
                "originalPath": str(original_path_for_reader),
                "remainingPath": str(remaining_path) if remaining_count else "",
                "translatedPages": valid_count,
                "remainingPages": remaining_count,
                "progress": progress_value,
                "round": round_no,
                "translatedPageNumbers": list(range(page_offset + 1, page_offset + valid_count + 1)),
                "remainingPageNumbers": list(range(page_offset + valid_count + 1, total_original + 1)),
            }
            self.bridge.translationDetected.emit(json.dumps(result, ensure_ascii=False))

            self.active_lesson = None
            self.active_lesson_id = None
            self.pending_downloads.clear()
            self.download_armed = False
            shutil.rmtree(round_dir, ignore_errors=True)
        except Exception as e:
            logging.exception("Could not process translated PDF")
            self.bridge.integrationError.emit(f"Could not process the downloaded translation: {e}")
        finally:
            for doc in (rem, merged, old_doc, translated_doc, source_doc):
                try:
                    if doc is not None:
                        doc.close()
                except Exception:
                    pass


def main():
    global Desktop, PYWINAUTO_AVAILABLE
    # Let Qt establish its required COM apartment before importing UI Automation.
    app=QApplication(sys.argv); app.setApplicationName(APP_NAME); app.setOrganizationName(APP_NAME)
    try:
        if sys.platform.startswith("win"): ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Slide Diction.App")
    except Exception: pass
    try:
        _icon = ROOT / "logo.ico"
        if _icon.exists(): app.setWindowIcon(QIcon(str(_icon)))
    except Exception: pass
    try:
        from pywinauto import Desktop as _Desktop
        Desktop = _Desktop
        PYWINAUTO_AVAILABLE = True
    except Exception as exc:
        Desktop = None
        PYWINAUTO_AVAILABLE = False
        print(f"Windows UI Automation is unavailable; manual Claude download remains supported: {exc}")
    app.setStyle("Fusion")
    palette = app.palette()
    palette.setColor(QPalette.Window, QColor("#111111"))
    palette.setColor(QPalette.WindowText, QColor("#f2f2f2"))
    palette.setColor(QPalette.Base, QColor("#171717"))
    palette.setColor(QPalette.AlternateBase, QColor("#222222"))
    palette.setColor(QPalette.Text, QColor("#f2f2f2"))
    palette.setColor(QPalette.Button, QColor("#292929"))
    palette.setColor(QPalette.ButtonText, QColor("#f2f2f2"))
    palette.setColor(QPalette.Highlight, QColor("#555555"))
    palette.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    app.setPalette(palette)
    win=MainWindow(); win.showMaximized(); return app.exec()

if __name__=="__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        import traceback
        error_text = traceback.format_exc()
        try:
            log_path = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Slide Diction_startup_error.txt"
            log_path.write_text(error_text, encoding="utf-8")
        except Exception:
            log_path = None
        try:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(None, "Slide Diction could not start",
                "Slide Diction encountered a startup error.\n\n" + error_text[-5000:] +
                (f"\n\nFull log: {log_path}" if log_path else ""))
        except Exception:
            print(error_text)
        raise





