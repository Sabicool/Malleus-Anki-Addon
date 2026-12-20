"""
Tag Audit window (maintainers only, behind the maintainer_mode setting).

Lists every change that would bring the collection's Malleus tags back in line
with Notion, one row per change rather than per card (see tag_audit.py), lets
a maintainer settle the doubtful ones, then applies the approved changes in
batches so each batch can be pushed to AnkiCollab on its own.

Decisions are kept in user_files/tag_audit_decisions.json, so a long clean-up
can be picked up again in a later session.  Progress needs no record of its
own: applied notes simply no longer show up when the audit rescans.
"""
import json
import os
import re
import time
from typing import Dict, List, Optional

from aqt import mw, dialogs
from aqt.operations import CollectionOp, QueryOp
from aqt.qt import (QDialog, QVBoxLayout, QHBoxLayout, QWidget, QLabel, QSizePolicy,
                    QPushButton, QComboBox, QLineEdit, QTableWidget,
                    QTableWidgetItem, QHeaderView, QAbstractItemView, QSplitter,
                    QListWidget, QListWidgetItem, QSpinBox, QCheckBox,
                    QMessageBox, QDialogButtonBox, Qt, QTimer)
from aqt.utils import showWarning, tooltip

from .. import tag_aliases as ta
from .. import tag_audit as au
from ..config import DATABASE_PROPERTIES, get_database_name
from .styles import apply_malleus_style, make_header, COLORS

MALLEUS_PREFIX = "#Malleus_CM::"

SHOW_OPTIONS = [
    ("Needs a look", lambda g: g.needs_review()),
    ("Ready to apply", lambda g: g.approved),
    ("Not ticked", lambda g: not g.approved),
    ("Everything", lambda g: True),
]
KIND_OPTIONS = [
    ("All changes", None),
    ("Outdated tags", "outdated"),
    ("Tags to add", "add"),
    ("eMedici to remove", "remove"),
]


def _short(tag: str) -> str:
    return tag[len(MALLEUS_PREFIX):] if tag.startswith(MALLEUS_PREFIX) else tag


def _wrappable(text: str) -> str:
    """A tag has no spaces, so Qt can't wrap it and a long one widens its
    whole panel.  A zero-width space after each :: lets it break there."""
    return text.replace("::", "::\u200b")


def _plain(html: str, limit: int = 220) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    text = re.sub(r"\{\{c\d+::(.*?)(::[^}]*)?\}\}", r"\1", text)
    text = re.sub(r"&nbsp;", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


# ── Loading (background thread) ──────────────────────────────────────────────

def _collab_guids() -> (Optional[set], str):
    """GUIDs of the Malleus notes on AnkiCollab, from AnkiCollab's own local
    record.  None when it can't be read (then every note is audited)."""
    try:
        from .. import deck_setup as ds
        if ds.addon_status(ds.ANKICOLLAB_ADDON_ID) != "loaded":
            return None, "AnkiCollab isn't installed, so every Malleus note is included"
        deck_key = ds.load_settings().get("deck_key", "")
        store = ds._module(ds.ANKICOLLAB_ADDON_ID, "note_status").CollabNoteStore.for_current_profile()
        if store is None or not store.path.exists():
            return None, "AnkiCollab has no note record yet, so every Malleus note is included"
        import sqlite3
        conn = sqlite3.connect(f"file:{store.path}?mode=ro", uri=True)
        try:
            complete = conn.execute("SELECT 1 FROM decks WHERE deck_hash = ?", (deck_key,)).fetchone()
            guids = {g for (g,) in conn.execute(
                "SELECT guid FROM notes WHERE deck_hash = ? AND deleted = 0", (deck_key,))}
        finally:
            conn.close()
        if not complete:
            return None, "AnkiCollab's note record isn't complete yet, so every Malleus note is included"
        return guids, ""
    except Exception as e:
        return None, f"Couldn't read AnkiCollab's note record ({e}), so every Malleus note is included"


def _read_notes(col) -> List[tuple]:
    rows = col.db.all("SELECT id, guid, tags FROM notes WHERE tags LIKE '%#Malleus\\_CM::%' ESCAPE '\\'")
    return [(nid, guid, tags.split()) for nid, guid, tags in rows]


def load_audit_inputs(col, notion_cache, addon_dir: str) -> dict:
    """Everything the audit needs.  Runs off the main thread."""
    downloaded = notion_cache.download_tag_aliases_from_github()
    path = notion_cache.tag_aliases_path()
    if not path.exists():
        # A development checkout carries the table in its own cache/.
        path = os.path.join(addon_dir, "cache", ta.ALIASES_FILE)
    table = ta.load(str(path))
    if not table["databases"]:
        raise RuntimeError("The retired-tag table couldn't be downloaded. "
                           "Check your connection and try again.")
    current, oldest = {}, None
    for db_id in ta.OWN_PREFIX:
        pages, stamp = notion_cache.load_from_cache(db_id, warn_if_expired=False)
        if not pages:
            raise RuntimeError(f"The {get_database_name(db_id)} database hasn't been "
                               "downloaded yet. Update the Malleus database and try again.")
        current[db_id] = pages
        oldest = stamp if oldest is None else min(oldest, stamp)
    guids, scope_note = _collab_guids()
    return {
        "resolver": ta.Resolver(table, current),
        "table_date": table.get("updated") or "",
        "table_fresh": downloaded,
        "cache_age_days": (time.time() - (oldest or 0)) / 86400,
        "guids": guids,
        "scope_note": scope_note,
        "notes": _read_notes(col),
    }


# ── Choosing a page by hand ──────────────────────────────────────────────────

class PagePickerDialog(QDialog):
    """Search one database for the page an outdated tag should become."""

    def __init__(self, parent, resolver, notion_cache, group):
        super().__init__(parent)
        self.resolver = resolver
        self.notion_cache = notion_cache
        self.group = group
        self.result_decision: Optional[dict] = None
        self.setWindowTitle("Choose a page")
        self.setMinimumSize(640, 480)

        lay = QVBoxLayout(self)
        old = QLabel(f"Replacing <b>{_short(group.tag)}</b>")
        old.setWordWrap(True)
        lay.addWidget(old)

        row = QHBoxLayout()
        self.db_combo = QComboBox()
        for db_id in ta.OWN_PREFIX:
            self.db_combo.addItem(get_database_name(db_id), db_id)
        if group.db:
            self.db_combo.setCurrentIndex(max(0, self.db_combo.findData(group.db)))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search pages…")
        row.addWidget(self.db_combo)
        row.addWidget(self.search, 1)
        lay.addLayout(row)

        self.results = QListWidget()
        lay.addWidget(self.results, 1)

        prop_row = QHBoxLayout()
        prop_row.addWidget(QLabel("Subtag:"))
        self.prop_combo = QComboBox()
        prop_row.addWidget(self.prop_combo, 1)
        lay.addLayout(prop_row)

        self.preview = QLabel("")
        self.preview.setWordWrap(True)
        self.preview.setStyleSheet("color: palette(placeholderText); font-size: 11px;")
        lay.addWidget(self.preview)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        self.ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText("Use this page")
        self.ok.setEnabled(False)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._search)
        self.search.textChanged.connect(lambda _: self._timer.start(250))
        self.db_combo.currentIndexChanged.connect(self._db_changed)
        self.results.currentItemChanged.connect(lambda *_: self._update_preview())
        self.prop_combo.currentIndexChanged.connect(lambda *_: self._update_preview())

        # Start from the old tag's page name and subtag.
        parts = group.tag.split("::")
        self._old_subtag = parts[-1] if re.match(r"^\d\d_", parts[-1]) else None
        name_seg = parts[-2] if self._old_subtag and len(parts) > 2 else parts[-1]
        self._db_changed()
        self.search.setText(name_seg.replace("_", " ").lstrip("*"))
        apply_malleus_style(self)

    def _db(self) -> str:
        return self.db_combo.currentData()

    def _db_changed(self):
        self.prop_combo.blockSignals(True)
        self.prop_combo.clear()
        name = get_database_name(self._db())
        for prop in DATABASE_PROPERTIES.get(name, [""]):
            self.prop_combo.addItem(prop or "Main tag", prop or "Main Tag")
        if self._old_subtag:
            want = ta._squash(re.sub(r"^\d\d_", "", self._old_subtag))
            for i in range(self.prop_combo.count()):
                if ta._squash(self.prop_combo.itemData(i)) == want:
                    self.prop_combo.setCurrentIndex(i)
        self.prop_combo.blockSignals(False)
        self._search()

    def _search(self):
        self.results.clear()
        text = self.search.text().strip()
        pages = list(self.resolver.pages.get(self._db(), {}).values())
        found = []
        if len(text.replace(" ", "")) >= 3:
            try:
                found = self.notion_cache.filter_pages(pages, re.sub(r"['’‘]", "", text))
            except Exception:
                found = []
            if not found:
                low = text.lower()
                found = [p for p in pages if low in ta._page_name(p).lower()]
        for page in found[:60]:
            item = QListWidgetItem(ta._page_name(page))
            item.setData(Qt.ItemDataRole.UserRole, ta.norm_id(page["id"]))
            self.results.addItem(item)
        if self.results.count():
            self.results.setCurrentRow(0)
        self._update_preview()

    def _current(self):
        item = self.results.currentItem()
        if not item:
            return None, None, []
        pid = item.data(Qt.ItemDataRole.UserRole)
        prop = self.prop_combo.currentData() or "Main Tag"
        return pid, prop, self.resolver.page_tags(self._db(), pid, prop)

    def _update_preview(self):
        pid, prop, tags = self._current()
        self.ok.setEnabled(bool(tags))
        self.preview.setText("Becomes: " + "<br>".join(_short(t) for t in tags[:4])
                             + (f"<br>(+{len(tags) - 4} more)" if len(tags) > 4 else "")
                             if tags else ("This page has no tags for that subtag." if pid else ""))

    def _accept(self):
        pid, prop, tags = self._current()
        if not tags:
            return
        self.result_decision = {
            "action": "replace", "tags": tags, "page": pid, "db": self._db(),
            "property": prop, "label": self.results.currentItem().text(),
            "approved": True,
        }
        self.accept()


# ── The window ───────────────────────────────────────────────────────────────

class TagAuditDialog(QDialog):
    COLS = ["", "Notes", "Change", "Tag", "Becomes", "Database"]

    def __init__(self, parent, notion_cache, config, addon_dir):
        super().__init__(parent)
        self.notion_cache = notion_cache
        self.config = config
        self.addon_dir = addon_dir
        self.audit: Optional[au.Audit] = None
        self.inputs: dict = {}
        self.last_batch: List[int] = []
        self._filling = False
        self._decisions_path = os.path.join(addon_dir, "user_files", "tag_audit_decisions.json")

        self.setWindowTitle("Malleus Tag Audit")
        self.resize(1180, 760)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self._build()
        apply_malleus_style(self)
        self._load()

    # ── Layout ───────────────────────────────────────────────────────────────

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(make_header("Tag Audit",
                                    "Maintainers: bring card tags back in line with Notion"))

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(8)
        outer.addWidget(body, 1)

        self.status = QLabel("Loading…")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("font-size: 11px; color: palette(placeholderText);")
        lay.addWidget(self.status)

        bar = QHBoxLayout()
        self.collab_only = QCheckBox("Only notes on AnkiCollab")
        self.collab_only.setChecked(True)
        self.collab_only.toggled.connect(lambda _: self._rebuild_audit())
        self.show_combo = QComboBox()
        for label, _ in SHOW_OPTIONS:
            self.show_combo.addItem(label)
        self.kind_combo = QComboBox()
        for label, _ in KIND_OPTIONS:
            self.kind_combo.addItem(label)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter by tag or page…")
        for w in (self.show_combo, self.kind_combo):
            w.currentIndexChanged.connect(lambda _: self._fill_table())
        self.filter_edit.textChanged.connect(lambda _: self._fill_table())
        self.tick_btn = QPushButton("Tick all")
        self.tick_btn.setObjectName("secondary")
        self.tick_btn.setToolTip("Approve every change listed (ones still needing a page are skipped)")
        self.tick_btn.clicked.connect(lambda: self._tick_shown(True))
        self.untick_btn = QPushButton("Untick all")
        self.untick_btn.setToolTip("Untick every change listed")
        self.untick_btn.setObjectName("secondary")
        self.untick_btn.clicked.connect(lambda: self._tick_shown(False))
        self.undo_bulk_btn = QPushButton("Undo tick/untick")
        self.undo_bulk_btn.setObjectName("secondary")
        self.undo_bulk_btn.setToolTip("Put back the ticks as they were before the last "
                                      "Tick all / Untick all")
        self.undo_bulk_btn.setVisible(False)
        self.undo_bulk_btn.clicked.connect(self._undo_bulk)
        self._bulk_undo: Dict[str, Optional[dict]] = {}
        rescan = QPushButton("Rescan")
        rescan.setObjectName("secondary")
        rescan.clicked.connect(self._load)
        bar.addWidget(self.collab_only)
        bar.addSpacing(12)
        bar.addWidget(QLabel("Show:"))
        bar.addWidget(self.show_combo)
        bar.addWidget(self.kind_combo)
        bar.addWidget(self.filter_edit, 1)
        bar.addWidget(self.tick_btn)
        bar.addWidget(self.untick_btn)
        bar.addWidget(self.undo_bulk_btn)
        bar.addWidget(rescan)
        lay.addLayout(bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        lay.addWidget(split, 1)

        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setTextElideMode(Qt.TextElideMode.ElideLeft)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(False)
        hdr = self.table.horizontalHeader()
        for i, mode in enumerate([QHeaderView.ResizeMode.ResizeToContents,
                                  QHeaderView.ResizeMode.ResizeToContents,
                                  QHeaderView.ResizeMode.ResizeToContents,
                                  QHeaderView.ResizeMode.Stretch,
                                  QHeaderView.ResizeMode.Stretch,
                                  QHeaderView.ResizeMode.ResizeToContents]):
            hdr.setSectionResizeMode(i, mode)
        self.table.setMinimumWidth(560)
        self.table.itemChanged.connect(self._item_changed)
        self.table.itemSelectionChanged.connect(self._show_details)
        split.addWidget(self.table)

        detail = QWidget()
        detail.setMinimumWidth(380)
        # The panel's width is the splitter's to decide, never its contents'.
        detail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        dl = QVBoxLayout(detail)
        dl.setContentsMargins(10, 0, 0, 0)
        self.detail_title = QLabel("")
        self.detail_title.setWordWrap(True)
        self.detail_title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail_text = QLabel("Select a change to see it here.")
        self.detail_text.setWordWrap(True)
        self.candidates = QListWidget()
        self.candidates.setWordWrap(True)
        self.candidates.itemDoubleClicked.connect(lambda _: self._use_candidate())
        btns = QHBoxLayout()
        self.use_btn = QPushButton("Use selected page")
        self.use_btn.clicked.connect(self._use_candidate)
        self.pick_btn = QPushButton("Choose another page…")
        self.pick_btn.setObjectName("secondary")
        self.pick_btn.clicked.connect(self._pick_page)
        btns.addWidget(self.use_btn)
        btns.addWidget(self.pick_btn)
        btns2 = QHBoxLayout()
        self.remove_btn = QPushButton("Remove the tag")
        self.remove_btn.setObjectName("danger")
        self.remove_btn.clicked.connect(lambda: self._decide_selected({"action": "remove", "approved": True}))
        self.leave_btn = QPushButton("Leave as is")
        self.leave_btn.setObjectName("secondary")
        self.leave_btn.clicked.connect(lambda: self._decide_selected({"action": "leave", "approved": False}))
        self.browse_btn = QPushButton("Show notes in Browser")
        self.browse_btn.setObjectName("secondary")
        self.browse_btn.clicked.connect(self._browse_selected)
        btns2.addWidget(self.remove_btn)
        btns2.addWidget(self.leave_btn)
        btns2.addStretch()
        btns2.addWidget(self.browse_btn)
        self.samples = QLabel("")
        self.samples.setWordWrap(True)
        self.samples.setStyleSheet("font-size: 11px; color: palette(placeholderText);")
        self.samples.setAlignment(Qt.AlignmentFlag.AlignTop)
        for label in (self.detail_title, self.detail_text):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.candidates.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        dl.addWidget(self.detail_title)
        dl.addWidget(self.detail_text)
        dl.addWidget(self.candidates, 1)
        dl.addLayout(btns)
        dl.addLayout(btns2)
        dl.addWidget(QLabel("Example notes:"))
        dl.addWidget(self.samples, 1)
        split.addWidget(detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([700, 460])

        foot = QHBoxLayout()
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        foot.addWidget(self.summary, 1)
        foot.addWidget(QLabel("Batch size:"))
        self.batch = QSpinBox()
        # AnkiCollab takes at most 2,000 notes in one suggestion.
        self.batch.setRange(10, 2000)
        self.batch.setToolTip("Notes changed per batch. AnkiCollab accepts up to 2,000 "
                              "notes in one suggestion.")
        self.batch.setSingleStep(50)
        self.batch.setValue(min(2000, int(self.config.get("tag_audit_batch_size", 300))))
        self.batch.valueChanged.connect(self._batch_changed)
        foot.addWidget(self.batch)
        self.last_btn = QPushButton("Show last batch in Browser")
        self.last_btn.setObjectName("secondary")
        self.last_btn.setEnabled(False)
        self.last_btn.clicked.connect(lambda: self._browse(self.last_batch))
        self.suggest_btn = QPushButton("Suggest batch to AnkiCollab…")
        self.suggest_btn.setObjectName("secondary")
        self.suggest_btn.setEnabled(False)
        self.suggest_btn.setToolTip("Send the batch you just applied to AnkiCollab as one "
                                    "\"Updated Tags\" suggestion")
        self.suggest_btn.clicked.connect(self._suggest_last_batch)
        self.apply_btn = QPushButton("Apply next batch")
        self.apply_btn.setEnabled(False)
        self.apply_btn.clicked.connect(self._apply_batch)
        foot.addWidget(self.last_btn)
        foot.addWidget(self.suggest_btn)
        foot.addWidget(self.apply_btn)
        lay.addLayout(foot)
        self._show_details()

    # ── Loading ──────────────────────────────────────────────────────────────

    def _load(self):
        self.status.setText("Loading the databases, the retired-tag table and your notes…")
        self.apply_btn.setEnabled(False)
        QueryOp(
            parent=self,
            op=lambda col: load_audit_inputs(col, self.notion_cache, self.addon_dir),
            success=self._loaded,
        ).failure(self._load_failed).with_progress("Scanning Malleus tags…").run_in_background()

    def _load_failed(self, exc):
        self.status.setText(f"Couldn't load the audit: {exc}")
        showWarning(str(exc), parent=self, title="Malleus Tag Audit")

    def _loaded(self, inputs: dict):
        self.inputs = inputs
        self._rebuild_audit()

    def _saved_decisions(self) -> Dict[str, dict]:
        try:
            with open(self._decisions_path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _save_decisions(self):
        if not self.audit:
            return
        try:
            os.makedirs(os.path.dirname(self._decisions_path), exist_ok=True)
            tmp = self._decisions_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.audit.saved, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self._decisions_path)
        except OSError as e:
            tooltip(f"Couldn't save decisions: {e}", parent=self)

    def _rebuild_audit(self):
        if not self.inputs:
            return
        guids = self.inputs["guids"]
        use_collab = self.collab_only.isChecked() and guids is not None
        self.collab_only.setEnabled(guids is not None)
        notes = [(nid, tags) for nid, guid, tags in self.inputs["notes"]
                 if not use_collab or guid in guids]
        self.audit = au.Audit(self.inputs["resolver"], notes, self._saved_decisions())
        bits = [f"{len(notes):,} Malleus notes audited"]
        if not use_collab and guids is not None:
            bits.append("including notes that aren't on AnkiCollab")
        if self.inputs["scope_note"]:
            bits.append(self.inputs["scope_note"])
        bits.append(f"retired-tag table from {self.inputs['table_date'] or 'unknown date'}"
                    + ("" if self.inputs["table_fresh"] else " (offline copy)"))
        age = self.inputs["cache_age_days"]
        if age > 2:
            bits.append(f"⚠ your database copy is {age:.0f} days old: update it first, "
                        "or tags renamed since won't be caught")
        self.status.setText(" · ".join(bits))
        self._fill_table()

    # ── Table ────────────────────────────────────────────────────────────────

    def _visible_groups(self) -> List[au.Group]:
        if not self.audit:
            return []
        show = SHOW_OPTIONS[self.show_combo.currentIndex()][1]
        kind = KIND_OPTIONS[self.kind_combo.currentIndex()][1]
        text = self.filter_edit.text().strip().lower()
        out = []
        for g in self.audit.groups.values():
            if kind and g.kind != kind or not show(g):
                continue
            if text and text not in g.tag.lower() and text not in str(g.decision.get("label", "")).lower():
                continue
            out.append(g)
        out.sort(key=lambda g: (-len(g.note_ids), g.tag.lower()))
        return out

    @staticmethod
    def _change_text(g: au.Group) -> (str, str):
        action = g.decision.get("action")
        if g.kind == "add":
            return ("Leave", "not added") if action == "leave" else ("Add", "added")
        if g.kind == "remove":
            return "Remove", "removed (no page generates it now)"
        if action == "replace":
            # The table elides from the left, so lead with nothing that
            # matters less than the tag's own end.
            n = len(g.decision.get("tags", []))
            first = _short(g.decision["tags"][0]) if n else ""
            return "Replace", first + (f"  (+{n - 1})" if n > 1 else "")
        if action == "remove":
            return "Remove", "removed"
        if action == "leave":
            return "Leave", "left as is"
        return "Choose", {"ambiguous": "? several pages", "joined": "? tags run together",
                          "deleted": "? page deleted"}.get(g.status, "? not in history")

    def _fill_table(self, keep_key: Optional[str] = None):
        if keep_key is None:
            keep_key = self._selected_key()
        groups = self._visible_groups()
        self._filling = True
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(groups))
        warn = Qt.GlobalColor.darkYellow
        reselect = -1
        for row, g in enumerate(groups):
            change, becomes = self._change_text(g)
            check = QTableWidgetItem()
            flags = Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled
            if g.decision.get("action") in ("replace", "remove", "add"):
                flags |= Qt.ItemFlag.ItemIsUserCheckable
            check.setFlags(flags)
            check.setCheckState(Qt.CheckState.Checked if g.approved else Qt.CheckState.Unchecked)
            check.setData(Qt.ItemDataRole.UserRole, g.key)
            cells = [check, QTableWidgetItem(), QTableWidgetItem(change),
                     QTableWidgetItem(_short(g.tag)), QTableWidgetItem(becomes),
                     QTableWidgetItem(au.db_label(g.db) or au.db_label(self.audit.resolver.database_of(g.tag)))]
            cells[1].setData(Qt.ItemDataRole.DisplayRole, len(g.note_ids))
            cells[3].setToolTip(g.tag)
            cells[4].setToolTip("\n".join(g.decision.get("tags", [])) or becomes)
            if g.needs_review():
                for c in cells[2:5]:
                    c.setForeground(warn)
            for col, cell in enumerate(cells):
                if col:
                    cell.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
                self.table.setItem(row, col, cell)
            if g.key == keep_key:
                reselect = row
        self.table.setUpdatesEnabled(True)
        self._filling = False
        if reselect >= 0:
            self.table.selectRow(reselect)
        self._update_summary()
        self._update_bulk_buttons(groups)
        self._show_details()

    def _bulk_targets(self, on: bool, groups=None) -> List[au.Group]:
        """Listed rows a Tick all / Untick all would change."""
        groups = self._visible_groups() if groups is None else groups
        return [g for g in groups
                if g.decision.get("action") in ("replace", "remove", "add") and g.approved != on]

    def _update_bulk_buttons(self, groups):
        n_on, n_off = len(self._bulk_targets(True, groups)), len(self._bulk_targets(False, groups))
        self.tick_btn.setText(f"Tick all {n_on:,}" if n_on else "Tick all")
        self.untick_btn.setText(f"Untick all {n_off:,}" if n_off else "Untick all")
        self.tick_btn.setEnabled(bool(n_on))
        self.untick_btn.setEnabled(bool(n_off))

    def _selected_key(self) -> Optional[str]:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _selected_group(self) -> Optional[au.Group]:
        key = self._selected_key()
        return self.audit.groups.get(key) if (self.audit and key) else None

    def _item_changed(self, item):
        if self._filling or item.column() != 0 or not self.audit:
            return
        g = self.audit.groups.get(item.data(Qt.ItemDataRole.UserRole))
        if not g or not g.decision.get("action"):
            return
        decision = dict(g.decision, approved=item.checkState() == Qt.CheckState.Checked)
        self._decide(g.key, decision)

    def _decide(self, key: str, decision: dict, refill: bool = True):
        self.audit.decide(key, decision)
        self._save_decisions()
        if refill:
            # Deferred: refilling inside the table's own signal is unsafe.
            QTimer.singleShot(0, lambda: self._fill_table(keep_key=key))

    def _decide_selected(self, decision: dict):
        g = self._selected_group()
        if g:
            self._decide(g.key, decision)

    def _tick_shown(self, on: bool):
        if not self.audit:
            return
        targets = self._bulk_targets(on)
        if not targets:
            return
        if len(targets) > 20:
            where = self.show_combo.currentText()
            moved = ("They'll leave this list and appear under Ready to apply."
                     if on and where != "Ready to apply" and where != "Everything" else
                     "They'll leave this list and appear under Not ticked."
                     if not on and where == "Ready to apply" else "")
            answer = QMessageBox.question(
                self, "Tag Audit",
                f"{'Tick' if on else 'Untick'} all {len(targets):,} listed changes? {moved}\n\n"
                "You can put them back with Undo tick/untick.")
            if answer != QMessageBox.StandardButton.Yes:
                return
        # Remember each row's decision as saved before, for Undo tick/untick.
        self._bulk_undo = {g.key: (dict(self.audit.saved[g.key]) if g.key in self.audit.saved else None)
                           for g in targets}
        for g in targets:
            self.audit.decide(g.key, dict(g.decision, approved=on), rederive=False)
        self.audit.rederive()
        self._save_decisions()
        self.undo_bulk_btn.setVisible(True)
        self._fill_table()
        tooltip(f"{'Ticked' if on else 'Unticked'} {len(targets):,} changes", parent=self)

    def _undo_bulk(self):
        """Back to how each row was before the last Tick all / Untick all: its
        earlier saved decision, or the audit's own proposal if it had none."""
        if not self._bulk_undo or not self.audit:
            return
        for key, before in self._bulk_undo.items():
            if before is None:
                self.audit.saved.pop(key, None)
            else:
                self.audit.saved[key] = before
        self._bulk_undo = {}
        self.undo_bulk_btn.setVisible(False)
        self._save_decisions()
        self._rebuild_audit()      # re-reads saved decisions, defaults for the rest
        tooltip("Ticks put back as they were", parent=self)

    # ── Details ──────────────────────────────────────────────────────────────

    def _show_details(self):
        g = self._selected_group()
        outdated = bool(g and g.kind == "outdated")
        for w in (self.use_btn, self.pick_btn, self.remove_btn):
            w.setVisible(outdated)
        # Additions can be turned down too, which takes them out of Needs a look.
        self.leave_btn.setVisible(bool(g and g.kind in ("outdated", "add")))
        self.leave_btn.setText("Don't add" if g and g.kind == "add" else "Leave as is")
        self.candidates.setVisible(outdated)
        self.browse_btn.setEnabled(bool(g))
        self.candidates.clear()
        if not g:
            self.detail_title.setText("")
            self.detail_text.setText("Select a change to see it here.")
            self.samples.setText("")
            return
        self.detail_title.setText(f"<b>{_wrappable(_short(g.tag))}</b>")
        n = len(g.note_ids)
        notes = f"{n:,} note{'s' if n != 1 else ''}"
        if g.kind == "add":
            text = f"These {notes}' pages generate this tag today, but the notes don't have it."
            if au.is_add_only(g.tag):
                text += (" Rotation and Geeky Medics tags are sometimes added by hand, so "
                         "additions wait for you: tick to add, or Don't add. They're never removed.")
        elif g.kind == "remove":
            text = (f"None of these {notes}' pages generate this eMedici tag any more. "
                    "Notes with any tag the audit can't vouch for are left out.")
        else:
            text = {
                "moved": f"Notion still has this page, under a new name or place. On {notes}.",
                "ambiguous": f"More than one current page carried this tag: pick one. On {notes}.",
                "deleted": f"The page that carried this tag was deleted from Notion"
                           + (f" ({', '.join(g.deleted[:3])})" if g.deleted else "") + f". On {notes}.",
                "swapped": f"This tag's page was renamed to something unrelated, but another "
                           f"page now has the old name: page names were probably swapped. The "
                           f"page with the old name is suggested first. On {notes}.",
                "joined": f"This is two or more tags run together with no space between "
                          f"them, so Anki treats it as one tag. Splitting it gives the tags below. On {notes}.",
                "unknown": f"This tag isn't in Notion's history: it's older than the history, "
                           f"was typed by hand, or was cut short by the old formula. On {notes}.",
            }.get(g.status, "")
            if g.candidates and g.candidates[0].get("by_name"):
                text += " The pages below match its name, not its history, so check them."
            elif any(c.get("review") for c in g.candidates):
                text += (" ⚠ The page's name changed a lot since: make sure it's still the "
                         "same topic, as pages sometimes get reused.")
            chosen = g.decision.get("page")
            for c in g.candidates:
                tags = c.get("tags", [])
                item = QListWidgetItem(
                    f"{c['name']}" + (f"  ·  {c['property']}" if c.get('property') else "") + "\n→ "
                    + ("\n→ ".join(_wrappable(_short(t)) for t in tags[:3]) or "(no tags)")
                    + (f"\n   (+{len(tags) - 3} more)" if len(tags) > 3 else ""))
                item.setData(Qt.ItemDataRole.UserRole, c)
                item.setToolTip("\n".join(tags))
                self.candidates.addItem(item)
                if c["page"] == chosen:
                    item.setSelected(True)
                    self.candidates.setCurrentItem(item)
            if g.decision.get("action") == "replace" and not any(
                    c["page"] == chosen for c in g.candidates):
                item = QListWidgetItem(f"{g.decision.get('label', '')}  ·  {g.decision.get('property', '')}"
                                       f"  (chosen by hand)\n→ "
                                       + "\n→ ".join(_wrappable(_short(t)) for t in g.decision.get("tags", [])[:3]))
                self.candidates.addItem(item)
            self.use_btn.setEnabled(bool(g.candidates))
            self.use_btn.setText("Use this split" if g.status == "joined" else "Use selected page")
        self.detail_text.setText(text)
        self._show_samples(g)

    def _show_samples(self, g: au.Group):
        lines = []
        for nid in g.note_ids[:4]:
            try:
                note = mw.col.get_note(nid)
                lines.append("• " + _plain(note.fields[0] if note.fields else ""))
            except Exception:
                continue
        self.samples.setText("<br>".join(lines) if lines else "")

    def _use_candidate(self):
        g = self._selected_group()
        item = self.candidates.currentItem()
        c = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not g or not c:
            return
        if c.get("split"):
            self._decide(g.key, {"action": "replace", "split": True, "tags": c["tags"],
                                 "label": c["name"], "approved": True})
            return
        self._decide(g.key, {"action": "replace", "tags": c["tags"], "page": c["page"],
                             "db": g.db, "property": c["property"], "label": c["name"],
                             "approved": True})

    def _pick_page(self):
        g = self._selected_group()
        if not g:
            return
        dlg = PagePickerDialog(self, self.audit.resolver, self.notion_cache, g)
        if dlg.exec() and dlg.result_decision:
            self._decide(g.key, dlg.result_decision)

    # ── Browser ──────────────────────────────────────────────────────────────

    def _browse_selected(self):
        g = self._selected_group()
        if g:
            self._browse(g.note_ids)

    def _browse(self, nids: List[int]):
        if not nids:
            return
        browser = dialogs.open("Browser", mw)
        browser.search_for("nid:" + ",".join(str(n) for n in nids))

    # ── Applying ─────────────────────────────────────────────────────────────

    def _update_summary(self):
        if not self.audit:
            self.summary.setText("")
            return
        s = self.audit.summary()
        self.summary.setText(
            f"<b>{s['notes_to_change']:,} notes</b> will change from "
            f"{s['approved_groups']:,} ticked changes · {s['review']:,} still need a look")
        self.apply_btn.setEnabled(s["notes_to_change"] > 0)
        n = min(self.batch.value(), s["notes_to_change"])
        self.apply_btn.setText(f"Apply next {n:,}" if n else "Apply next batch")

    def _batch_changed(self, value: int):
        self.config["tag_audit_batch_size"] = value
        try:
            mw.addonManager.writeConfig(__name__.split(".")[0], self.config)
        except Exception:
            pass
        self._update_summary()

    def _apply_batch(self):
        plan = self.audit.plan()
        nids = sorted(plan)[: self.batch.value()]
        if not nids:
            return
        tag_changes = sum(len(plan[n][0]) + len(plan[n][1]) for n in nids)
        answer = QMessageBox.question(
            self, "Apply tag changes",
            f"Change tags on {len(nids):,} notes ({tag_changes:,} tags added or removed)?\n\n"
            "This is one step in Edit → Undo. Afterwards, push the batch to AnkiCollab "
            "before applying the next one.")
        if answer != QMessageBox.StandardButton.Yes:
            return

        def op(col):
            pos = col.add_custom_undo_entry("Malleus Tag Audit")
            changed = []
            for nid in nids:
                note = col.get_note(nid)
                remove, add = plan[nid]
                new = au.Audit.apply_to(note.tags, remove, add)
                if new != note.tags:
                    note.tags = new
                    changed.append(note)
            col.update_notes(changed)
            return col.merge_undo_entries(pos)

        def done(_changes):
            self.last_batch = nids
            self.last_btn.setEnabled(True)
            self.suggest_btn.setEnabled(True)
            self.suggest_btn.setText(f"Suggest these {len(nids):,} to AnkiCollab…")
            tooltip(f"Updated tags on {len(nids):,} notes. Next: suggest them to AnkiCollab.",
                    parent=self)
            self._rescan_notes()

        CollectionOp(self, op).success(done).run_in_background()

    def _suggest_last_batch(self):
        """Hand the batch to AnkiCollab's own bulk suggestion, preset to
        "Updated Tags".  Its dialog offers "Approve automatically" to
        maintainers."""
        if not self.last_batch:
            return
        try:
            from .. import deck_setup as ds
            export = ds._module(ds.ANKICOLLAB_ADDON_ID, "export_manager")
            rationale = 7    # "Updated Tags" in AnkiCollab's list of reasons
            export.suggest_notes(list(self.last_batch), rationale)
        except Exception as e:
            showWarning(
                f"Couldn't start AnkiCollab's suggestion ({e}).\n\n"
                "Use Show last batch in Browser, select all, then Notes → "
                "AnkiCollab: Bulk suggest notes.", parent=self, title="Malleus Tag Audit")

    def _rescan_notes(self):
        """Re-read every note's tags (the batch just changed, and the
        maintainer may have edited cards meanwhile), keeping the databases."""
        def got(notes):
            self.inputs["notes"] = notes
            self._rebuild_audit()
        QueryOp(parent=self, op=_read_notes, success=got).run_in_background()


def open_tag_audit(parent, notion_cache, config, addon_dir):
    dlg = TagAuditDialog(parent, notion_cache, config, addon_dir)
    dlg.show()
    return dlg
