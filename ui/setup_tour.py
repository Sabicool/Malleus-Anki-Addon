"""
Malleus add-on tour
The second part of the Malleus Setup & Tour window: a short walk through
what the add-on does, with the handful of settings worth choosing on the
first day.  DeckSetupWizard mixes this in, so the tour uses the same window,
sidebar and buttons as the deck setup.  It follows the setup's finish page,
or runs on its own (Tools → Malleus Setup & Tour once Malleus is set up).

Every page can be opened from the sidebar in any order: nothing here
changes the collection, only the add-on's config and AnkiCollab's startup
setting.
"""
import os
import webbrowser

from aqt import mw
from aqt.qt import (QLabel, QPushButton, QCheckBox, QComboBox, QHBoxLayout,
                    QGridLayout, QKeySequence, QKeySequenceEdit, QPixmap, Qt)
from aqt.utils import tooltip

from .. import deck_setup as ds

try:
    from .styles import COLORS
except Exception:
    COLORS = {"accent": "#4a82cc", "danger": "#c05050"}

DOCS_URL = "https://docs.malleus.org.au/"
DISCORD_URL = "https://discord.gg/4WqgJzjVyH"

TOUR_STEPS = {
    "tour_deck":    "Your deck",
    "tour_find":    "Find cards",
    "tour_create":  "Make a card",
    "tour_browser": "In the Browser",
    "tour_prefs":   "Your preferences",
    "tour_study":   "Studying",
    "tour_done":    "Done",
}
TOUR_PLAN = list(TOUR_STEPS)

_addon_dir = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
_PICTURES = os.path.join(_addon_dir, "images", "tour")

FIND_YIELDS = [
    ("High", "High yield"),
    ("Medium", "Medium yield"),
    ("Low", "Low yield"),
    ("Beyond_medical_student_level", "Beyond medical student level"),
    ("Untagged", "No yield tag"),
]

REGIONS = [
    ([], "Australia and New Zealand"),
    (["NZ"], "Australia (hide NZ-only cards)"),
    (["AUS"], "New Zealand (hide Australia-only cards)"),
]

# The add-on's live config dict, shared with the page selector; set from
# __init__ so a change here applies without a restart.
_config = None


def set_addon_config(config: dict):
    global _config
    _config = config


def _addon_module() -> str:
    return mw.addonManager.addonFromModule(__name__)


def _get_config() -> dict:
    return _config if _config is not None else (mw.addonManager.getConfig(_addon_module()) or {})


def _save_config(**changes):
    config = _get_config()
    config.update(changes)
    try:
        mw.addonManager.writeConfig(_addon_module(), config)
    except Exception as e:
        print(f"Malleus: couldn't save the add-on config: {e}")


def _shortcut_text() -> str:
    seq = QKeySequence(_get_config().get("shortcut", "Ctrl+Alt+M"))
    return seq.toString(QKeySequence.SequenceFormat.NativeText)


def _new_card_target():
    """(deck name, note type name) new cards will use, worked out the same
    way the page selector does.  The deck is None when cards would go into
    whichever deck is selected; the note type is None when there isn't one."""
    from .page_selector import (NotionPageSelector, DEFAULT_NOTE_TYPE,
                                _malleus_note_type_ids)
    config = _get_config()

    deck = NotionPageSelector.find_target_deck(config.get("deck_name"))
    deck_name = deck["name"] if deck else None

    note_type = config.get("note_type") or DEFAULT_NOTE_TYPE
    if note_type == DEFAULT_NOTE_TYPE:
        names = _malleus_note_type_ids()
        if names:
            ids = ",".join(str(int(i)) for i in names)
            counts = dict(mw.col.db.all(
                f"select mid, count() from notes where mid in ({ids}) group by mid"))
            if counts:
                note_type = names[max(counts, key=counts.get)]
            elif len(names) == 1:
                note_type = next(iter(names.values()))
    if not mw.col.models.by_name(note_type):
        note_type = None
    return deck_name, note_type


class TourPages:
    """Pages for DeckSetupWizard.  Uses its _page, extra, status and next."""

    def _picture(self, name, caption=None):
        path = os.path.join(_PICTURES, name)
        pixmap = QPixmap(path)
        if pixmap.isNull():
            return
        ratio = self.devicePixelRatioF()
        width = min(500, pixmap.width())
        scaled = pixmap.scaledToWidth(int(width * ratio),
                                      Qt.TransformationMode.SmoothTransformation)
        scaled.setDevicePixelRatio(ratio)
        label = QLabel()
        label.setPixmap(scaled)
        label.setStyleSheet(f"border: 1px solid {COLORS.get('border', 'rgba(74,130,204,0.28)')};"
                            " border-radius: 6px; padding: 2px;")
        self.extra.addWidget(label, 0, Qt.AlignmentFlag.AlignLeft)
        if caption:
            text = QLabel(caption)
            text.setWordWrap(True)
            text.setStyleSheet("color: gray; font-size: 12px;")
            self.extra.addWidget(text)

    def _heading(self, text):
        label = QLabel(text)
        label.setStyleSheet(f"font-weight: 700; color: {COLORS['accent']}; margin-top: 6px;")
        self.extra.addWidget(label)

    def _action_row(self, *buttons):
        row = QHBoxLayout()
        for text, callback in buttons:
            btn = QPushButton(text)
            btn.setObjectName("secondary")
            btn.clicked.connect(lambda _=False, cb=callback: cb())
            row.addWidget(btn)
        row.addStretch()
        self.extra.addLayout(row)

    def _tour_page(self, title, body):
        last = self.current == self.plan[-1]
        self._page(title, body,
                   primary=("Done", self.accept) if last else ("Next", self.next),
                   secondary=None if last else ("Close", self.close))

    def _open_page_selector(self):
        from .. import show_page_selector
        show_page_selector(mw)

    def _show_find_demo(self):
        from .tour_demo import run_find_demo
        run_find_demo()

    def _open_browser(self):
        from aqt import dialogs
        dialogs.open("Browser", mw)

    def _open_config(self):
        from aqt.addons import ConfigEditor
        module = _addon_module()
        # Anki's config editor expects to be opened from the Add-ons window
        # and only takes the add-on manager from it.
        self.mgr = mw.addonManager
        ConfigEditor(self, module, mw.addonManager.getConfig(module))

    # Pages ------------------------------------------------------------------

    def _page_tour_deck(self):
        settings = ds.load_settings()
        did = 0
        try:
            if ds.addon_status(ds.ANKICOLLAB_ADDON_ID) == "loaded":
                did = ds.collab_installed_deck_id(settings.get("deck_key", ""))
        except Exception as e:
            print(f"Malleus: couldn't look up the AnkiCollab deck: {e}")

        text = ""
        if did:
            count = ds.deck_card_count(did)
            text += (f"<p><span style='color:#3a9a5a'>✓</span>&nbsp; Malleus comes through "
                     f"<b>AnkiCollab</b> into “{mw.col.decks.name(did)}” "
                     f"({count:,} cards). To get the latest changes, use "
                     "<b>AnkiCollab → Update Decks</b>.</p>")
        elif ds.is_available(settings):
            text += ("<p>Malleus isn't set up through AnkiCollab on this computer yet. "
                     "The add-on works without it, but the deck setup gets you the deck "
                     "and keeps it up to date.</p>")

        deck, note_type = _new_card_target()
        if deck and note_type:
            text += (f"<p>New cards you make go into <b>“{deck}”</b> and use the "
                     f"<b>{note_type}</b> note type.</p>")
        elif note_type:
            text += (f"<p>New cards you make use the <b>{note_type}</b> note type and go "
                     "into whichever deck is selected.</p>")
        else:
            text += ("<p>There's no Malleus note type in your collection yet, so the add-on "
                     "can find and tag cards but not make new Malleus cards. Getting the "
                     "deck adds it.</p>")
        text += ("<p>To use a different deck or note type, set <code>deck_name</code> or "
                 "<code>note_type</code> in the add-on's settings.</p>")
        self._tour_page("Your Malleus deck", text)

        if did:
            box = QCheckBox("Check for Malleus updates every time Anki starts")
            box.setChecked(ds.collab_update_on_startup())
            box.toggled.connect(lambda on: ds.collab_set_update_on_startup(on))
            self.extra.addWidget(box)
        buttons = []
        if not did and ds.is_available(settings):
            buttons.append(("Set up the deck", self._switch_to_setup))
        buttons.append(("Open the add-on's settings", self._open_config))
        self._action_row(*buttons)

    def _page_tour_find(self):
        self._tour_page(
            "Find cards on a topic",
            "<p>The <b>Malleus Page Selector</b> searches every Malleus database at "
            "once: subjects, drugs, eTG, textbooks and guidelines. Tick the topics you "
            "want and press <b>Find Cards</b> to see every card tagged with them.</p>"
            "<p>Open it from anywhere with "
            f"<b>{_shortcut_text()}</b>, the <b>Malleus</b> button in the Browser, or "
            "<b>Tools → Malleus Find/Add Cards</b>.</p>",
        )
        # Above the picture, so they show without scrolling
        self._action_row(("Show me how", self._show_find_demo),
                         ("Try it yourself", self._open_page_selector))
        self._picture("find.png")

        self._heading("Which cards should Find Cards show?")
        chosen = set(_get_config().get("find_yields") or [])
        boxes = {}

        def save(_=None):
            picked = [key for key, _label in FIND_YIELDS if boxes[key].isChecked()]
            if picked:
                _save_config(find_yields=picked)
            else:
                self.status.setText("Pick at least one, or Find Cards won't show anything.")
                return
            self.status.setText("")

        grid = QGridLayout()
        grid.setVerticalSpacing(0)
        for i, (key, label) in enumerate(FIND_YIELDS):
            box = QCheckBox(label)
            box.setChecked(key in chosen)
            box.toggled.connect(save)
            boxes[key] = box
            grid.addWidget(box, i // 2, i % 2)
        self.extra.addLayout(grid)
        hint = QLabel("You can change this any time with the yield buttons in the "
                      "Find cards tab.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray; font-size: 12px;")
        self.extra.addWidget(hint)

    def _page_tour_create(self):
        self._tour_page(
            "Make a card",
            "<p>Found a gap? In the Page Selector, switch to <b>Create & tag</b>, tick "
            "the topics, pick a yield and press <b>Create Cards</b>. Anki's Add window "
            "opens with the right note type, deck and tags already filled in.</p>"
            "<p>In the Add and Edit windows, <b>Add Malleus Tags</b> opens the Page "
            "Selector for the card you're writing, and <b>✦ Suggest</b> proposes tags "
            "from its text. <b>Add Random</b> inserts random numbers or list items, so "
            "a card shows a different case each time.</p>"
            f"<p>Before you suggest a card, have a look at the "
            f"<a href='{DOCS_URL}contributing/'>contributing guide</a>.</p>",
        )
        self._picture("create.png")

    def _page_tour_browser(self):
        self._tour_page(
            "In the Browser",
            "<p>Select some cards in the Browser and right-click for:</p>"
            "<ul style='margin-left:-20px'>"
            "<li style='margin-bottom:4px'><b>Set Yield Level</b>: change their yield "
            "tag in one go</li>"
            "<li style='margin-bottom:4px'><b>Update Malleus Subject Tags</b>: bring "
            "their subject tags up to date</li></ul>"
            "<p>The <b>Malleus</b> menu also has <b>Update Malleus Database Cache</b>, "
            "if a topic you expect is missing from the search.</p>"
            "<p>The <b>Extra (Synced)</b> and <b>Additional Resources (Synced)</b> fields "
            "are folded away in the editor and left out of plain searches, so they don't "
            "crowd your results. Click a field's name to open it.</p>",
        )
        self._action_row(("Open the Browser", self._open_browser))

    def _page_tour_prefs(self):
        self._tour_page(
            "Your preferences",
            "<p>A few settings worth choosing now. They save as you change them.</p>",
        )
        config = _get_config()

        self._heading("Where are you studying?")
        region = QComboBox()
        excluded = sorted(config.get("exclude_region_features") or [])
        for value, label in REGIONS:
            region.addItem(label, value)
            if sorted(value) == excluded:
                region.setCurrentIndex(region.count() - 1)
        region.currentIndexChanged.connect(
            lambda i: _save_config(exclude_region_features=list(region.itemData(i))))
        self.extra.addWidget(region, 0, Qt.AlignmentFlag.AlignLeft)

        self._heading("Shortcut for the Page Selector")
        row = QHBoxLayout()
        keys = QKeySequenceEdit(QKeySequence(config.get("shortcut", "Ctrl+Alt+M")))
        if hasattr(keys, "setMaximumSequenceLength"):
            keys.setMaximumSequenceLength(1)
        row.addWidget(keys)
        row.addStretch()
        self.extra.addLayout(row)

        def save_shortcut():
            seq = keys.keySequence()
            if seq.isEmpty():
                return
            text = seq.toString(QKeySequence.SequenceFormat.PortableText)
            if text != config.get("shortcut"):
                _save_config(shortcut=text)
                self.status.setText("The new shortcut works after you restart Anki.")
        keys.editingFinished.connect(save_shortcut)

        on_top = QCheckBox("Keep the Page Selector in front of the Browser and Add Cards")
        on_top.setToolTip("Turn off to let it drop behind when you click the window "
                          "underneath; the shortcut brings it back.")
        on_top.setChecked(bool(config.get("page_selector_on_top", True)))
        on_top.toggled.connect(lambda on: _save_config(page_selector_on_top=on))
        self.extra.addWidget(on_top)

        self._heading("Search results")
        counts = QCheckBox("Show how many of your cards have each topic (slower)")
        counts.setChecked(bool(config.get("show_card_counts")))
        counts.toggled.connect(lambda on: _save_config(show_card_counts=on))
        self.extra.addWidget(counts)

        hint = QLabel("Everything else is in <b>Tools → Add-ons</b>: pick the Malleus "
                      "add-on and press <b>Config</b>.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray; font-size: 12px;")
        self.extra.addWidget(hint)
        self._action_row(("Open all settings", self._open_config))

    def _page_tour_study(self):
        self._tour_page(
            "Studying with Malleus",
            "<p>Malleus is big, so most people don't study all of it at once:</p>"
            "<ol style='margin-left:-20px'>"
            "<li style='margin-bottom:4px'><b>Suspend everything</b>, once</li>"
            "<li style='margin-bottom:4px'><b>Unsuspend what you're studying</b>: find a "
            "topic's cards with the Page Selector, or a rotation's with its tag in the "
            "Browser, select them all and unsuspend</li>"
            "<li style='margin-bottom:4px'><b>Review</b> as normal</li></ol>"
            "<p>The guide shows the first two steps with short videos.</p>",
        )
        self._action_row(("Open the studying guide",
                          lambda: webbrowser.open(DOCS_URL + "getting-started/studying/")))

    def _page_tour_done(self):
        ds.update_state(tour_offered=True)
        self._tour_page(
            "That's the tour",
            "<p>Open it again any time from <b>Tools → Malleus Setup & Tour</b>.</p>"
            f"<p>For more detail, the <a href='{DOCS_URL}addon/'>add-on guide</a> covers "
            "every feature and setting. Stuck, or found a problem? Ask in the "
            f"<a href='{DISCORD_URL}'>Malleus Discord</a>.</p>",
        )
