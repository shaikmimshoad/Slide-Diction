# Slide Dictionary - Page Manager Fix Request

## Goal
In the PDF reader (`translation_engine/reader_panel.py`), add a **simple page manager** like Google Slides:

- Show small page thumbnails/previews
- User can reorder pages with mouse (drag/drop OR simple mouse buttons, whichever is reliable)
- User can delete a page with a red delete/trash icon
- User can re-translate a selected page (only that page) from original PDF
- Keep top bar visible (Back to course etc.)

## Current problems
1. **Page moving does not work** (drag reorder fails / snaps back).
2. User wants mouse-based reorder that is reliable.
3. Delete should be a red delete/trash icon.
4. Scroll in page list was too fast (partly fixed).
5. Re-translate selected page button exists but needs to be reliable.

## Important behavior rules
- Default edit target should be **Translated PDF**.
- Allow switching target to **Original PDF** if needed.
- Delete/reorder/re-translate should apply to the selected target PDF only.
- Deleting must show confirmation.
- Keep at least 1 page.
- Re-translate should replace only the selected page (from original page) in translated PDF.

## Files
- `translation_engine/reader_panel.py` (reader UI + page manager)  <-- main file to fix
- `translation_engine/slidediction.py` (has `_retranslate_single_page` callback wiring)

## Current page manager code (from reader_panel.py)

```python
        # --- page manager (reorder/delete) ----------------------------------
        self.page_manager = QWidget(self)
        self.page_manager.setObjectName("pageManager")
        self.page_manager.setAttribute(Qt.WA_StyledBackground, True)
        self.page_manager.setFixedWidth(260)
        pm = QVBoxLayout(self.page_manager)
        pm.setContentsMargins(12, 12, 12, 12)
        pm.setSpacing(10)
        pm_title = QLabel("Pages")
        pm_title.setObjectName("pmTitle")
        pm_hint = QLabel("Drag pages to reorder. Use trash to delete.")
        pm_hint.setObjectName("pmHint")
        pm_hint.setWordWrap(True)
        self.pm_target = QLabel("")
        self.pm_target.setObjectName("pmHint")
        self.pm_target.setWordWrap(True)
        self.pm_switch = QPushButton("Edit: Translated PDF")
        self.pm_switch.setObjectName("pmBtn")
        self.pm_switch.setFocusPolicy(Qt.NoFocus)
        self.pm_switch.setCursor(Qt.PointingHandCursor)
        self.pm_switch.clicked.connect(self._toggle_pm_target)
        self.pm_retranslate = QPushButton("Re-translate this page")
        self.pm_retranslate.setObjectName("pmBtn")
        self.pm_retranslate.setFocusPolicy(Qt.NoFocus)
        self.pm_retranslate.setCursor(Qt.PointingHandCursor)
        self.pm_retranslate.clicked.connect(self._request_retranslate_page)
        self.pm_list = QListWidget()
        self.pm_list.setObjectName("pmList")
        self.pm_list.setDragEnabled(True)
        self.pm_list.setAcceptDrops(True)
        self.pm_list.setDropIndicatorShown(True)
        self.pm_list.setDragDropMode(QAbstractItemView.InternalMove)
        self.pm_list.setDefaultDropAction(Qt.MoveAction)
        self.pm_list.setSelectionMode(QListWidget.SingleSelection)
        self.pm_list.setSpacing(6)
        self.pm_list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.pm_list.verticalScrollBar().setSingleStep(12)
        self.pm_list.currentRowChanged.connect(self._pm_select_page)
        self.pm_list.model().rowsMoved.connect(self._on_pages_reordered)
        self.pm_list.model().layoutChanged.connect(self._on_pages_reordered)
        pm.addWidget(pm_title)
        pm.addWidget(pm_hint)
        pm.addWidget(self.pm_switch)
        pm.addWidget(self.pm_retranslate)
        pm.addWidget(self.pm_list, 1)
        self.page_manager.hide()
        root.insertWidget(0, self.page_manager)
        self._pm_edit_target = "translated" if self.translated_path else "original"
        self._update_pm_target_ui()

        # --- top bar (the ONLY buttons) -------------------------------------
        self.top_bar = QWidget(self)
        self.top_bar.setObjectName("topBar")
        self.top_bar.setAttribute(Qt.WA_StyledBackground, True)
        bar = QHBoxLayout(self.top_bar)
        bar.setContentsMargins(16, 10, 16, 10)
        self.back_button = QPushButton("← Back to course")
        self.back_button.setObjectName("backButton")
        self.back_button.setMinimumHeight(36)
        self.back_button.setToolTip("Esc")
        self.back_button.clicked.connect(self.back_requested.emit)
        title = Path(str(original_path or translated_path)).stem.replace("_ORIGINAL", "")
        self.title_label = QLabel(title)
        self.title_label.setObjectName("titleLabel")
        self.orig_toggle_btn = QPushButton("Hide Original")
        self.orig_toggle_btn.setObjectName("paneToggleBtn")
        self.orig_toggle_btn.setCheckable(True)
        self.orig_toggle_btn.setMinimumHeight(36)
        self.orig_toggle_btn.setToolTip("Show or hide the Original PDF")
        self.orig_toggle_btn.clicked.connect(self.toggle_original_pane)
        self.trans_toggle_btn = QPushButton("Hide Translated")
        self.trans_toggle_btn.setObjectName("paneToggleBtn")
        self.trans_toggle_btn.setCheckable(True)
        self.trans_toggle_btn.setMinimumHeight(36)
        self.trans_toggle_btn.setToolTip("Show or hide the Translated PDF")
        self.trans_toggle_btn.clicked.connect(self.toggle_translated_pane)
        self.both_button = QPushButton("Both (2 PDFs)")
        self.both_button.setObjectName("bothButton")
        self.both_button.setMinimumHeight(36)
        self.both_button.setToolTip("Show Original and Translated side by side (V)")
        self.both_button.clicked.connect(self.show_both_panes)
        for b in (self.back_button, self.orig_toggle_btn, self.trans_toggle_btn, self.both_button):
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
        self.pages_button = QPushButton("Pages")
        self.pages_button.setObjectName("viewButton")
        self.pages_button.setMinimumHeight(36)
        self.pages_button.setToolTip("Reorder or delete pages")
        self.pages_button.clicked.connect(self.toggle_page_manager)
        self.note_button = QPushButton("📝 Note")
        self.note_button.setObjectName("viewButton")
        self.note_button.setMinimumHeight(36)
        self.note_button.setToolTip("Add/view important note for this page")
        self.note_button.clicked.connect(self._edit_note)
        for b in (self.back_button, self.orig_toggle_btn, self.trans_toggle_btn, self.both_button):
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
        self.pages_button.setFocusPolicy(Qt.NoFocus)
        self.pages_button.setCursor(Qt.PointingHandCursor)
        self.note_button.setFocusPolicy(Qt.NoFocus)
        self.note_button.setCursor(Qt.PointingHandCursor)
        bar.setSpacing(8)
        bar.addWidget(self.back_button)
        bar.addWidget(self.pages_button)
        bar.addWidget(self.note_button)
        bar.addStretch(1)
        bar.addWidget(self.title_label)
        bar.addStretch(1)
        bar.addWidget(self.orig_toggle_btn)
        bar.addWidget(self.trans_toggle_btn)
        bar.addWidget(self.both_button)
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

    def _edit_note(self):
        current = self.notes.get(self.current_page, "")
        text, ok = QInputDialog.getMultiLineText(self, "Page note", f"Important note for page {self.current_page + 1}:", current)
        if not ok:
            return
        text = (text or "").strip()
        if text:
            self.notes[self.current_page] = text
        else:
            self.notes.pop(self.current_page, None)
        try:
            self._save_state()
        except Exception:
            pass
        if self.page_manager.isVisible():
            self._refresh_page_manager()

    # ------------------------------------------------------------------ page manager
    def toggle_page_manager(self):
        if self.page_manager.isVisible():
            self.page_manager.hide()
        else:
            self._refresh_page_manager()
            self.page_manager.show()
        self._position_overlays()

    def _active_pdf_index(self):
        # When page manager is open, use its selected target.
        if getattr(self, "page_manager", None) is not None and self.page_manager.isVisible():
            if getattr(self, "_pm_edit_target", "translated") == "original" and self.docs[0] is not None:
                return 0
            if self.docs[1] is not None:
                return 1
            return 0
        if self.view_mode == "translated" and self.docs[1] is not None:
            return 1
        if self.view_mode == "original" and self.docs[0] is not None:
            return 0
        if self.docs[1] is not None:
            return 1
        return 0

    def _active_pdf_path(self):
        idx = self._active_pdf_index()
        return self.translated_path if idx == 1 else self.original_path

    def _toggle_pm_target(self):
        if self._pm_edit_target == "translated":
            if not self.original_path:
                return
            self._pm_edit_target = "original"
        else:
            if not self.translated_path:
                return
            self._pm_edit_target = "translated"
        self._update_pm_target_ui()
        self._refresh_page_manager()

    def _update_pm_target_ui(self):
        target = getattr(self, "_pm_edit_target", "translated")
        if target == "original":
            self.pm_switch.setText("Editing: Original PDF (tap to switch)")
            self.pm_retranslate.setEnabled(False)
            self.pm_retranslate.setToolTip("Switch to Translated PDF to re-translate a page.")
        else:
            self.pm_switch.setText("Editing: Translated PDF (tap to switch)")
            can = bool(self.translated_path and self.original_path)
            self.pm_retranslate.setEnabled(can)
            self.pm_retranslate.setToolTip("Re-translate this page from the original PDF.")

    def _request_retranslate_page(self):
        if not self.translated_path or not self.original_path:
            QMessageBox.information(self, "Unavailable", "Re-translate needs both original and translated PDFs.")
            return
        row = self.pm_list.currentRow()
        if row < 0:
            return
        # Signal/callback hook. Main window can connect to this.
        cb = getattr(self, "retranslate_page_callback", None)
        if cb is None:
            QMessageBox.information(self, "Unavailable", "Re-translate page is not connected in this build.")
            return
        ans = QMessageBox.question(self, "Re-translate page", f"Re-translate page {row + 1} from the original PDF?\n\nThis will replace only this translated page.", QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if ans != QMessageBox.Yes:
            return
        try:
            cb(self.current_page, self.original_path, self.translated_path)
            QMessageBox.information(self, "Started", f"Re-translation started for page {row + 1}.")
        except Exception as e:
            QMessageBox.warning(self, "Could not start", str(e))

    def _refresh_page_manager(self):
        self.pm_list.blockSignals(True)
        self.pm_list.clear()
        idx = self._active_pdf_index()
        doc = self.docs[idx] if idx < len(self.docs) else None
        for i in range(self.total_pages):
            item = QListWidgetItem()
            item.setData(Qt.UserRole, i)
            from PySide6.QtCore import QSize
            item.setSizeHint(QSize(210, 150))
            self.pm_list.addItem(item)
            widget = self._make_page_thumb_widget(i, doc)
            self.pm_list.setItemWidget(item, widget)
        row = min(max(0, self.current_page), max(0, self.total_pages - 1))
        self.pm_list.setCurrentRow(row)
        self.pm_list.blockSignals(False)

    def _make_page_thumb_widget(self, page_index, doc):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setContentsMargins(0,0,0,0)
        lbl = QLabel(f"Page {page_index + 1}")
        lbl.setStyleSheet("color:#f4f7f6; font-weight:800; background:transparent;")
        del_btn = QPushButton("🗑")
        del_btn.setFixedSize(28, 28)
        del_btn.setCursor(Qt.PointingHandCursor)
        del_btn.setFocusPolicy(Qt.NoFocus)
        del_btn.setStyleSheet("QPushButton{background:#d64545;color:white;border:0;border-radius:8px;font-weight:900;} QPushButton:hover{background:#ef4444;}")
        del_btn.clicked.connect(lambda _=False, i=page_index: self._delete_page_at(i))
        top.addWidget(lbl)
        top.addStretch(1)
        top.addWidget(del_btn)
        thumb = QLabel()
        thumb.setAlignment(Qt.AlignCenter)
        thumb.setFixedSize(190, 100)
        thumb.setStyleSheet("background:#0f1c21; border:1px solid #37464f; border-radius:8px; color:#afbec6;")
        pix = self._render_page_thumb(doc, page_index, 190, 100)
        if pix is not None and not pix.isNull():
            thumb.setPixmap(pix)
        else:
            thumb.setText(f"Page {page_index + 1}")
        lay.addLayout(top)
        lay.addWidget(thumb)
        return w

    def _render_page_thumb(self, doc, page_index, max_w, max_h):
        if doc is None or page_index < 0 or page_index >= len(doc):
            return None
        try:
            page = doc[page_index]
            w = float(page.get_width())
            h = float(page.get_height())
            if w <= 0 or h <= 0:
                return None
            scale = min(max_w / w, max_h / h)
            bitmap = page.render(scale=scale)
            img = bitmap.to_pil()
            import io as _io
            buf = _io.BytesIO()
            img.save(buf, format='PNG')
            qimg = QImage.fromData(buf.getvalue(), 'PNG')
            if qimg.isNull():
                return None
            return QPixmap.fromImage(qimg).scaled(max_w, max_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        except Exception:
            return None

    def _on_pages_reordered(self, *args):
        if not self._active_pdf_path():
            self._refresh_page_manager()
            return
        # Read original page indices from item UserRole in current visual order.
        new_order = []
        for i in range(self.pm_list.count()):
            it = self.pm_list.item(i)
            val = it.data(Qt.UserRole) if it is not None else None
            if val is None:
                w = self.pm_list.itemWidget(it)
                lbl = w.findChild(QLabel) if w else None
                try:
                    val = int(lbl.text().replace("Page ", "").strip()) - 1
                except Exception:
                    val = i
            new_order.append(int(val))
        if sorted(new_order) != list(range(self.total_pages)):
            self._refresh_page_manager()
            return
        if new_order == list(range(self.total_pages)):
            return
        path_pdf = self._active_pdf_path()
        try:
            from pypdf import PdfReader, PdfWriter
            reader = PdfReader(path_pdf)
            pages = list(reader.pages)
            writer = PdfWriter()
            for idx in new_order:
                if 0 <= idx < len(pages):
                    writer.add_page(pages[idx])
            tmp = Path(path_pdf).with_suffix(".tmp.pdf")
            with open(tmp, "wb") as f:
                writer.write(f)
            tmp.replace(path_pdf)
            if self.current_page in new_order:
                self.current_page = new_order.index(self.current_page)
            self._reload_active_pdf()
            self._refresh_page_manager()
            self._save_state()
            self._show()
        except Exception:
            self._refresh_page_manager()

    def _delete_page_at(self, page_index):
        self.pm_list.setCurrentRow(page_index)
        self._delete_page()

    def _pm_select_page(self, row):
        if row < 0 or row >= self.total_pages:
            return
        self.current_page = row
        try:
            self._save_state()
        except Exception:
            pass
        self._show()

    def _move_page(self, delta):
        if not self._active_pdf_path():
            QMessageBox.information(self, "Unavailable", "No PDF selected.")
            return
        row = self.pm_list.currentRow()
        if row < 0:
            return
        new_row = row + delta
        if new_row < 0 or new_row >= self.total_pages:
            return
        self._reorder_pdf_page(row, new_row)
        self.current_page = new_row
        self._reload_active_pdf()
        self._refresh_page_manager()
        self.pm_list.setCurrentRow(new_row)
        self._save_state()
        self._show()

    def _delete_page(self):
        if not self._active_pdf_path():
            QMessageBox.information(self, "Unavailable", "No PDF selected.")
            return
        row = self.pm_list.currentRow()
        if row < 0 or self.total_pages <= 1:
            QMessageBox.information(self, "Cannot delete", "At least one page must remain.")
            return
        ans = QMessageBox.question(
            self,
            "Delete page",
            f"Delete Page {row + 1}? This will remove it from the PDF file.\n\nYou can cancel if you clicked the wrong page.",
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        if ans != QMessageBox.Yes:
            return
        self._delete_pdf_page(row)
        self.current_page = min(row, self.total_pages - 1)
        self._reload_active_pdf()
        self._refresh_page_manager()
        self._save_state()
        self._show()

    def _reorder_pdf_page(self, old_index, new_index):
        path = self._active_pdf_path()
        if not path or not Path(path).exists():
            return
        from pypdf import PdfReader, PdfWriter
        reader = PdfReader(path)
        pages = list(reader.pages)
        if old_index < 0 or old_index >= len(pages) or new_index < 0 or new_index >= len(pages):
            return
        page = pages.pop(old_index)
        pages.insert(new_index, page)
        writer = PdfWriter()
        for p in pages:
            writer.add_page(p)
        tmp = Path(path).with_suffix(".tmp.pdf")
        with open(tmp, "wb") as f:
            writer.write(f)
        tmp.replace(path)

    def _delete_pdf_page(self, index):
        path = self._active_pdf_path()
        if not path or not Path(path).exists():
            return
        from pypdf import PdfReader, PdfWriter
        reader = PdfReader(path)
        pages = list(reader.pages)
        if index < 0 or index >= len(pages) or len(pages) <= 1:
            return
        pages.pop(index)
        writer = PdfWriter()
        for p in pages:
            writer.add_page(p)
        tmp = Path(path).with_suffix(".tmp.pdf")
        with open(tmp, "wb") as f:
            writer.write(f)
        tmp.replace(path)

    def _reload_active_pdf(self):
        idx = self._active_pdf_index()
        path = self._active_pdf_path()
        if not path or not Path(path).exists():
            return
        try:
            old = self.docs[idx]
            if old is not None:
                try:
                    old.close()
                except Exception:
                    pass
            self.docs[idx] = pdfium.PdfDocument(str(path))
        except Exception:
            return
        self.total_pages = max(1, max((len(d) if d is not None else 0) for d in self.docs))
        self.current_page = max(0, min(self.current_page, self.total_pages - 1))
        self.goto_input.setValidator(QIntValidator(1, self.total_pages, self))

```

## What to ask Google AI Studio / coding model
"Fix the page manager in this PySide6 reader panel. Make page reorder reliable with mouse (drag and drop with thumbnails, or if Qt item widgets break drag/drop, implement a reliable alternative like drag handles / mouse press-move-release reorder). Keep small page previews, red trash delete icon, page selection, and a 'Re-translate this page' button. Apply changes to selected PDF (Translated/Original) and save to disk. Keep code simple and working."
