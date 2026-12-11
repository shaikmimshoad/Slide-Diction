"""Slide Diction embedded reader: lives INSIDE the main window and stays out of the way.

Design rules
  * The pages own the screen. Nothing but the pages is visible while reading
    (plus a tiny page counter and a 2px progress line at the bottom).
  * The only controls (Back to course, title, View) sit in a top bar that fades
    in when the pointer touches the top edge and fades out when it leaves.
  * Navigation is keyboard-first (no navigation buttons on screen), with
    invisible click zones on the left/right edges for mouse users.
  * The mouse cursor hides itself after ~2s of stillness.
"""
from __future__ import annotations
import json, time
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QTimer, QEvent, QPropertyAnimation
from PySide6.QtGui import QPixmap, QImage, QCursor, QIntValidator
from PySide6.QtWidgets import (QApplication, QWidget, QHBoxLayout, QLabel, QPushButton,
                               QLineEdit, QFrame, QSizePolicy, QGraphicsOpacityEffect)

try:
    import pymupdf as fitz
except Exception:
    fitz = None

STYLE = """
#readerPanel { background: #000000; }
QLabel#pageView { background: #000000; color: #ffffff; font-size: 14px; }
QWidget#topBar { background: #000000; border-bottom: 1px solid #2a2a2a; }
QWidget#topBar QPushButton { background: transparent; color: #ffffff; border: 0; font-size: 14px; }
QWidget#topBar QPushButton#backButton { background: rgba(255, 255, 255, 18); color: #ffffff;
                             border: 1px solid #ffffff; border-radius: 18px;
                             padding: 8px 22px; font-size: 14px; font-weight: 700; }
QWidget#topBar QPushButton#backButton:hover { background: #ffffff; color: #000000; }
QWidget#topBar QPushButton#backButton:pressed { background: #d9d9d9; color: #000000; }
QWidget#topBar QPushButton#viewButton { color: #ffffff; border: 1px solid #6a6a6a;
                             border-radius: 18px; padding: 8px 20px; font-weight: 600; }
QWidget#topBar QPushButton#viewButton:hover { border-color: #ffffff; background: #1c1c1c; }
QLabel#titleLabel { color: #ffffff; font-size: 14px; font-weight: 600; background: transparent; }
QPushButton#pageLabel { background: transparent; color: #ffffff; border: 0; font-size: 13px; font-weight: 600; }
QPushButton#pageLabel:hover { color: #ffffff; background: #1c1c1c; border-radius: 8px; }
QLineEdit#gotoInput { background: #101010; color: #ffffff; border: 1px solid #ffffff;
                      border-radius: 8px; padding: 4px 8px; font-size: 14px; }
QFrame#progressLine { background: #ffffff; border: 0; }
"""


class ReaderPanel(QWidget):
    back_requested = Signal()

    MODES = ("both", "original", "translated")
    MODE_LABEL = {"both": "Both pages", "original": "Original", "translated": "Translated"}
    TOP_ZONE = 64          # px from the top edge that reveals the controls
    INTRO_SECONDS = 4.0    # controls are shown briefly on open so users know they exist

    def __init__(self, original_path, translated_path, parent=None):
        super().__init__(parent)
        if not fitz:
            raise RuntimeError("PyMuPDF is required for the reader. Install it with: py -m pip install PyMuPDF")
        self.setObjectName("readerPanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setStyleSheet(STYLE)

        self.docs = [fitz.open(str(original_path)), fitz.open(str(translated_path))]
        self.total_pages = max(1, max(len(self.docs[0]), len(self.docs[1])))
        self.current_page = 0
        self.view_mode = "both"
        self.bookmarks, self.notes = set(), {}
        self.state_path = Path(translated_path).parent / "reader_state.json"
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.current_page = max(0, min(int(state.get("page", 0)), self.total_pages - 1))
            self.bookmarks = {int(x) for x in state.get("bookmarks", [])}
            self.notes = {int(k): str(v) for k, v in state.get("notes", {}).items()}
        except Exception:
            pass

        self._closed = False
        self._render_pending = False
        self._chrome_shown = True
        self._intro_until = time.monotonic() + self.INTRO_SECONDS
        self._last_cursor = QCursor.pos()
        self._still_ticks = 0

        # --- pages: they fill everything; overlays float above them ---------
        root = QHBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 26)
        root.setSpacing(10)
        self.page_views = []
        for _ in range(2):
            view = QLabel()
            view.setObjectName("pageView")
            view.setAlignment(Qt.AlignCenter)
            view.setMinimumSize(160, 160)
            view.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)  # pixmap must never drive the size
            root.addWidget(view, 1)
            self.page_views.append(view)

        # --- top bar (the ONLY buttons) -------------------------------------
        self.top_bar = QWidget(self)
        self.top_bar.setObjectName("topBar")
        self.top_bar.setAttribute(Qt.WA_StyledBackground, True)
        bar = QHBoxLayout(self.top_bar)
        bar.setContentsMargins(16, 10, 16, 10)
        self.back_button = QPushButton("â†   Back to course")
        self.back_button.setObjectName("backButton")
        self.back_button.setMinimumHeight(36)
        self.back_button.setToolTip("Esc")
        self.back_button.clicked.connect(self.back_requested.emit)
        title = Path(str(original_path)).stem.replace("_ORIGINAL", "")
        self.title_label = QLabel(title)
        self.title_label.setObjectName("titleLabel")
        self.view_button = QPushButton()
        self.view_button.setObjectName("viewButton")
        self.view_button.setMinimumHeight(36)
        self.view_button.setToolTip("Switch between both pages / original / translated (V)")
        self.view_button.clicked.connect(self.cycle_view)
        for b in (self.back_button, self.view_button):
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
        bar.addWidget(self.back_button)
        bar.addStretch(1)
        bar.addWidget(self.title_label)
        bar.addStretch(1)
        bar.addWidget(self.view_button)
        self._opacity = QGraphicsOpacityEffect(self.top_bar)
        self._opacity.setOpacity(1.0)
        self.top_bar.setGraphicsEffect(self._opacity)
        self._fade = QPropertyAnimation(self._opacity, b"opacity", self)
        self._fade.setDuration(160)

        # --- bottom: quiet page counter + hairline progress -----------------
        self.page_label = QPushButton(self)
        self.page_label.setObjectName("pageLabel")
        self.page_label.setFocusPolicy(Qt.NoFocus)
        self.page_label.setToolTip("Click or press G to jump to a page")
        self.page_label.setCursor(Qt.PointingHandCursor)
        self.page_label.clicked.connect(self.open_goto)
        self.progress_line = QFrame(self)
        self.progress_line.setObjectName("progressLine")
        self.goto_input = QLineEdit(self)
        self.goto_input.setObjectName("gotoInput")
        self.goto_input.setAlignment(Qt.AlignCenter)
        self.goto_input.setPlaceholderText("Page")
        self.goto_input.setValidator(QIntValidator(1, self.total_pages, self))
        self.goto_input.returnPressed.connect(self._submit_goto)
        self.goto_input.hide()

        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(100)
        self.poll_timer.timeout.connect(self._poll)
        self._update_view_button()

    # ------------------------------------------------------------------ life
    def showEvent(self, event):
        super().showEvent(event)
        if self._closed:
            return
        QApplication.instance().installEventFilter(self)
        self.poll_timer.start()
        self.setFocus(Qt.OtherFocusReason)
        self._place_overlays()
        self.schedule_render(0)

    def hideEvent(self, event):
        super().hideEvent(event)
        try:
            QApplication.instance().removeEventFilter(self)
        except Exception:
            pass
        self.poll_timer.stop()

    def shutdown(self):
        """Call before discarding the panel (saves position, releases the PDFs)."""
        if self._closed:
            return
        self._save_state()
        self._closed = True
        self.poll_timer.stop()
        try:
            QApplication.instance().removeEventFilter(self)
        except Exception:
            pass
        for doc in self.docs:
            try:
                doc.close()
            except Exception:
                pass

    # ------------------------------------------------------------ navigation
    def goto(self, page_index):
        page_index = max(0, min(int(page_index), self.total_pages - 1))
        if page_index != self.current_page:
            self.current_page = page_index
            self.render_current_page()

    def page_up(self):
        self.goto(self.current_page - 1)

    def page_down(self):
        self.goto(self.current_page + 1)

    def cycle_view(self):
        self.view_mode = self.MODES[(self.MODES.index(self.view_mode) + 1) % len(self.MODES)]
        self._update_view_button()
        self.schedule_render()

    def _update_view_button(self):
        self.view_button.setText("View: " + self.MODE_LABEL[self.view_mode])
        self.page_views[0].setVisible(self.view_mode != "translated")
        self.page_views[1].setVisible(self.view_mode != "original")

    def open_goto(self):
        self.goto_input.setText("")
        self.goto_input.show()
        self.goto_input.raise_()
        self.goto_input.setFocus(Qt.OtherFocusReason)

    def _close_goto(self):
        self.goto_input.hide()
        self.setFocus(Qt.OtherFocusReason)

    def _submit_goto(self):
        text = self.goto_input.text().strip()
        if text.isdigit():
            self.goto(int(text) - 1)
        self._close_goto()

    # --------------------------------------------------------------- input
    def eventFilter(self, obj, event):
        if (event.type() == QEvent.KeyPress and self.isVisible()
                and QApplication.activeWindow() is self.window()):
            if self._handle_key(event):
                return True
        return super().eventFilter(obj, event)

    def _handle_key(self, event):
        key = event.key()
        if event.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            return False
        if self.goto_input.isVisible() and self.goto_input.hasFocus():
            if key == Qt.Key_Escape:
                self._close_goto()
                return True
            return False  # digits, Backspace, Enter go to the field
        if key in (Qt.Key_Left, Qt.Key_Up, Qt.Key_PageUp, Qt.Key_Backspace):
            self.page_up()
        elif key in (Qt.Key_Right, Qt.Key_Down, Qt.Key_PageDown, Qt.Key_Space):
            self.page_down()
        elif key == Qt.Key_Home:
            self.goto(0)
        elif key == Qt.Key_End:
            self.goto(self.total_pages - 1)
        elif key == Qt.Key_V:
            self.cycle_view()
        elif key == Qt.Key_G:
            self.open_goto()
        elif key == Qt.Key_F11:
            win = self.window()
            win.showNormal() if win.isFullScreen() else win.showFullScreen()
        elif key == Qt.Key_Escape:
            win = self.window()
            if win.isFullScreen():
                win.showNormal()
            else:
                self.back_requested.emit()
        else:
            return False
        return True

    def mousePressEvent(self, event):
        # Invisible edge zones: left 18% = previous, right 18% = next.
        if event.button() == Qt.LeftButton and self.width() > 0:
            frac = event.position().x() / self.width()
            if frac < 0.18:
                self.page_up()
                return
            if frac > 0.82:
                self.page_down()
                return
        super().mousePressEvent(event)

    def wheelEvent(self, event):
        event.accept()  # no accidental page flips from scrolling

    # ------------------------------------------------- auto-hiding controls
    def _set_chrome(self, show):
        if show == self._chrome_shown:
            return
        self._chrome_shown = show
        self.top_bar.setAttribute(Qt.WA_TransparentForMouseEvents, not show)
        self._fade.stop()
        self._fade.setStartValue(self._opacity.opacity())
        self._fade.setEndValue(1.0 if show else 0.0)
        self._fade.start()

    def _poll(self):
        if self._closed or not self.isVisible() or QApplication.activeWindow() is not self.window():
            return
        pos = QCursor.pos()
        local = self.mapFromGlobal(pos)
        inside = self.rect().contains(local)
        near_top = inside and local.y() < self.TOP_ZONE + 50
        if pos != self._last_cursor:
            self._last_cursor = pos
            self._still_ticks = 0
            self.unsetCursor()
        else:
            self._still_ticks += 1
            if self._still_ticks == 20 and not near_top:
                self.setCursor(Qt.BlankCursor)
        if inside and local.y() < self.TOP_ZONE:
            self._set_chrome(True)
        elif (self._chrome_shown and time.monotonic() > self._intro_until
              and not near_top and not self.goto_input.isVisible()):
            self._set_chrome(False)

    # ------------------------------------------------------------ rendering
    def _place_overlays(self):
        w, h = self.width(), self.height()
        self.top_bar.setGeometry(0, 0, w, 58)
        self.page_label.setGeometry((w - 100) // 2, h - 24, 100, 22)
        self.goto_input.setGeometry((w - 90) // 2, h - 62, 90, 32)
        frac = (self.current_page + 1) / self.total_pages
        self.progress_line.setGeometry(0, h - 2, int(w * frac), 2)
        for widget in (self.progress_line, self.page_label, self.top_bar):
            widget.raise_()
        if self.goto_input.isVisible():
            self.goto_input.raise_()

    def schedule_render(self, delay=120):
        if not self._render_pending:
            self._render_pending = True
            QTimer.singleShot(delay, self._delayed_render)

    def _delayed_render(self):
        self._render_pending = False
        if not self._closed:
            self.render_current_page()

    def render_current_page(self):
        if self._closed:
            return
        dpr = self.devicePixelRatioF()
        for idx, doc in enumerate(self.docs):
            view = self.page_views[idx]
            if view.isHidden():
                continue
            if self.current_page >= len(doc):
                view.setPixmap(QPixmap())
                view.setText("No page here")
                continue
            try:
                page = doc.load_page(self.current_page)
                box = view.contentsRect()
                avail_w, avail_h = max(100, box.width()), max(100, box.height())
                scale = min(avail_w / max(1, page.rect.width), avail_h / max(1, page.rect.height), 3.0)
                pix = page.get_pixmap(matrix=fitz.Matrix(scale * dpr, scale * dpr), alpha=False)
                image = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
                qpix = QPixmap.fromImage(image)
                qpix.setDevicePixelRatio(dpr)
                view.setText("")
                view.setPixmap(qpix)
            except Exception as exc:
                view.setPixmap(QPixmap())
                view.setText(f"Could not display page {self.current_page + 1}\n{exc}")
        self.page_label.setText(f"{self.current_page + 1} / {self.total_pages}")
        self._place_overlays()
        self._save_state()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_overlays()
        self.schedule_render()

    def _save_state(self):
        try:
            self.state_path.write_text(json.dumps(
                {"page": self.current_page, "bookmarks": sorted(self.bookmarks),
                 "notes": {str(k): v for k, v in self.notes.items()}}, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass



