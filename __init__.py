"""
Malleus Anki Addon
Main entry point for the addon
"""
import os
from aqt import mw, dialogs
from aqt.qt import QAction, QShortcut, QKeySequence, Qt, QMenu
from aqt.utils import showInfo
from anki.hooks import addHook
from aqt.gui_hooks import browser_menus_did_init, browser_will_show, add_cards_did_init, editor_did_load_note
import weakref

# Import sip for Qt object checking
try:
    import sip
except ImportError:
    # Qt6 uses different import
    from PyQt6 import sip

# Load environment variables
addon_dir = os.path.dirname(os.path.realpath(__file__))

# Import submodules
from .config import load_config, DATABASES, GENERATED_DATABASES
from .notion_cache import NotionCache
from .ui.page_selector import NotionPageSelector
from .ui.randomization_dialog import show_randomization_dialog, setup_editor_buttons
from .utils import open_browser_with_search
from .ui.update_subject_tags import update_subject_tags_for_browser

# Initialize config first
config = load_config()

# Initialize cache instance
notion_cache = NotionCache(addon_dir, config)

def show_page_selector(parent=None):
    """Show the page selector dialog with the appropriate parent window"""
    from aqt.qt import QWidget
    
    # Ensure we have a proper QWidget parent
    if parent is None or not isinstance(parent, QWidget):
        parent = mw

    # Use a dictionary to track dialogs per parent
    if not hasattr(parent, '_malleus_dialogs'):
        parent._malleus_dialogs = []

    # Clean up any deleted dialogs
    parent._malleus_dialogs = [d for d in parent._malleus_dialogs if not sip.isdeleted(d)]

    # Create new dialog with proper parent
    dialog = NotionPageSelector(parent, notion_cache, config)

    # Set up browser note selection change handler
    from aqt.browser import Browser
    if isinstance(parent, Browser):
        # Store original currentRowChanged handler
        original_handler = parent.onRowChanged

        # Create a wrapper function that updates the dialog
        def row_changed_wrapper(current, previous):
            # Call the original handler first
            original_handler(current, previous)

            # Update the dialog's current_note reference
            if dialog and not sip.isdeleted(dialog):
                if hasattr(parent, 'editor') and hasattr(parent.editor, 'note'):
                    dialog.current_note = parent.editor.note

        # Replace the browser's row change handler
        parent.onRowChanged = row_changed_wrapper

        # Restore original handler when dialog closes
        def on_dialog_finished():
            if hasattr(parent, 'onRowChanged') and parent.onRowChanged == row_changed_wrapper:
                parent.onRowChanged = original_handler

        dialog.finished.connect(on_dialog_finished)

    parent._malleus_dialogs.append(dialog)

    # The dialog is its own window, so the parent's shortcut doesn't fire while
    # the dialog has focus. Give the dialog the same key so it closes itself.
    close_shortcut = QShortcut(QKeySequence(config.get('shortcut', 'Ctrl+Alt+M')), dialog)
    close_shortcut.activated.connect(dialog.close)
    # On macOS the stay-on-top selector is a tool window, which shares "active"
    # with its window, so this and that window's shortcut both match and Qt
    # reports the key as ambiguous instead of activated. Either one closing the
    # selector is what we want, so handle that case too.
    close_shortcut.activatedAmbiguously.connect(dialog.close)

    dialog.show()
    return dialog

def toggle_page_selector(parent=None):
    """Close the page selector if it's open for this window, otherwise open it"""
    from aqt.qt import QWidget
    if parent is None or not isinstance(parent, QWidget):
        parent = mw
    open_dialogs = [
        d for d in getattr(parent, '_malleus_dialogs', [])
        if not sip.isdeleted(d) and d.isVisible()
    ]
    if open_dialogs:
        # A free-floating selector (page_selector_on_top off) may be hidden
        # behind this window: bring it forward. Pressing the shortcut again from
        # inside the selector closes it.
        free = [d for d in open_dialogs if d.is_free_window()]
        if free:
            free[-1].raise_()
            free[-1].activateWindow()
            return free[-1]
        for d in open_dialogs:
            d.close()
        return None
    return show_page_selector(parent)

def show_tag_audit(parent=None):
    """The maintainers' Tag Audit window (one per session; raised if open)."""
    from .ui.tag_audit_dialog import open_tag_audit
    existing = getattr(mw, '_malleus_tag_audit', None)
    if existing is not None and not sip.isdeleted(existing) and existing.isVisible():
        existing.raise_()
        existing.activateWindow()
        return existing
    mw._malleus_tag_audit = open_tag_audit(parent or mw, notion_cache, config, addon_dir)
    return mw._malleus_tag_audit

def download_github_cache(browser=None):
    """Download cache from GitHub repository and update cache from Notion"""
    from .cache_updater import perform_cache_update
    perform_cache_update(notion_cache, mw)

# Register shortcut in a window
def register_shortcut(window):
    shortcut_key = config.get('shortcut', 'Ctrl+Alt+M')

    # Guard: don't register more than once per window — duplicate QShortcuts for
    # the same key on the same parent cause Qt to fire activatedAmbiguously()
    # instead of activated(), silently breaking the shortcut.  This happens when
    # on_editor_did_load_note fires again after a tag is saved (note reload).
    if hasattr(window, '_malleus_shortcuts'):
        # Clean up any shortcuts that Qt has already destroyed
        window._malleus_shortcuts = [
            s for s in window._malleus_shortcuts
            if not sip.isdeleted(s)
        ]
        if window._malleus_shortcuts:
            return  # Already registered on this window

    shortcut = QShortcut(QKeySequence(shortcut_key), window)

    # Handle Qt version differences for shortcut context
    if hasattr(Qt, 'ShortcutContext'):
        # Qt6 style
        shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
    else:
        # Qt5 style
        shortcut.setContext(Qt.WindowShortcut)

    weak_window = weakref.ref(window)

    def trigger():
        target_window = weak_window()
        if target_window and not sip.isdeleted(target_window):
            toggle_page_selector(target_window)

    shortcut.activated.connect(trigger)
    shortcut.activatedAmbiguously.connect(trigger)  # see show_page_selector

    if not hasattr(window, '_malleus_shortcuts'):
        window._malleus_shortcuts = []
    window._malleus_shortcuts.append(shortcut)

def register_shortcuts():
    """Register shortcut for main window - others via hooks"""
    register_shortcut(mw)

# Hooks to register shortcut when windows are created
def on_browser_setup(browser):
    register_shortcut(browser)

def on_addcards_setup(add_cards_dialog):
    register_shortcut(add_cards_dialog)

def on_editor_did_load_note(editor):
    # Check if we're in an EditCurrent window
    from aqt.editcurrent import EditCurrent
    if isinstance(editor.parentWindow, EditCurrent):
        register_shortcut(editor.parentWindow)

def setup_browser_menu(browser):
    """Setup browser menu items"""
    from aqt.qt import QToolBar
    
    # Get or create Malleus menu
    def getMenu(parent, menu_name):
        menubar = parent.form.menubar
        for action in menubar.actions():
            if menu_name == action.text():
                return action.menu()
        return menubar.addMenu(menu_name)

    notion_menu = getMenu(browser, "&Malleus")

    # Add action for showing page selector
    page_selector_action = QAction(browser)
    page_selector_action.setText("Find/Create Malleus Cards")
    notion_menu.addAction(page_selector_action)
    page_selector_action.triggered.connect(lambda _, b=browser: show_page_selector(b))

    # Add action for updating Notion cache
    update_cache_action = QAction(browser)
    update_cache_action.setText("Update Malleus Database Cache")
    notion_menu.addAction(update_cache_action)
    update_cache_action.triggered.connect(lambda _, b=browser: download_github_cache(b))

    # Maintainers only: off unless "maintainer_mode": true is set in the config.
    if config.get('maintainer_mode'):
        notion_menu.addSeparator()
        audit_action = QAction(browser)
        audit_action.setText("Tag Audit (maintainers)…")
        notion_menu.addAction(audit_action)
        audit_action.triggered.connect(lambda _, b=browser: show_tag_audit(b))

    # Add to browser toolbar
    try:
        toolbar = browser.findChild(QToolBar)
        if toolbar:
            page_selector_button = QAction(browser)
            page_selector_button.setText("Malleus")
            page_selector_button.setToolTip("Find/Create Malleus Cards")
            page_selector_button.triggered.connect(lambda _, b=browser: show_page_selector(b))
            toolbar.addAction(page_selector_button)
    except:
        pass

def _set_yield_for_cards(browser, yield_tag: str):
    """Set a specific yield tag on all selected cards, replacing any existing yield."""
    selected_card_ids = browser.selectedCards()
    if not selected_card_ids:
        return

    yield_prefix = "#Malleus_CM::#Yield::"

    notes_seen = set()
    modified = 0
    for card_id in selected_card_ids:
        card = mw.col.get_card(card_id)
        note = card.note()
        if note.id in notes_seen:
            continue
        notes_seen.add(note.id)

        current_tags = [t for t in note.tags if not t.startswith(yield_prefix)]
        current_tags.append(yield_tag)
        note.tags = current_tags
        note.flush()
        modified += 1

    browser.model.reset()
    from aqt.utils import tooltip
    label = yield_tag.replace(yield_prefix, '').replace('_', ' ')
    tooltip(f"Set yield to '{label}' on {modified} note(s)")


def setup_browser_context_menu(browser, menu):
    """Setup browser context menu (right-click menu)"""
    selected_cards = browser.selectedCards()
    if not selected_cards:
        return

    menu.addSeparator()

    # ── Quick Yield Change submenu ────────────────────────────────────────────
    yield_menu = QMenu("Set Yield Level", browser)

    yield_options = [
        ("High Yield",                   "#Malleus_CM::#Yield::High"),
        ("Medium Yield",                 "#Malleus_CM::#Yield::Medium"),
        ("Low Yield",                    "#Malleus_CM::#Yield::Low"),
        ("Beyond Medical Student Level", "#Malleus_CM::#Yield::Beyond_medical_student_level"),
    ]

    # Mark the current yield of the first selected card
    try:
        first_note = mw.col.get_card(selected_cards[0]).note()
        current_yields = [t for t in first_note.tags if t.startswith("#Malleus_CM::#Yield::")]
        current_yield = current_yields[0] if current_yields else None
    except Exception:
        current_yield = None

    for label, tag in yield_options:
        action = QAction(label, browser)
        # Checkmark on the currently active yield
        action.setCheckable(True)
        action.setChecked(tag == current_yield)
        action.triggered.connect(
            lambda checked, t=tag: _set_yield_for_cards(browser, t)
        )
        yield_menu.addAction(action)

    menu.addMenu(yield_menu)

    # ── Update Malleus Subject Tags ───────────────────────────────────────────
    update_tags_action = QAction("Update Malleus Subject Tags", browser)
    update_tags_action.triggered.connect(
        lambda: update_subject_tags_for_browser(browser, notion_cache, config)
    )
    menu.addAction(update_tags_action)

def init_notion_cache():
    """Initialize the cache check asynchronously on startup"""
    import threading
    
    def check_caches():
        try:
            print("Starting background cache check...")
            
            for db_id, name in DATABASES:
                if not db_id:
                    print(f"Skipping {name} - no database ID")
                    continue

                print(f"Checking {name} cache status...")
                if notion_cache.is_cache_expired(db_id):
                    # Both ordinary and generated DBs download their freshly-built
                    # cache from GitHub (the daily CI build commits the generated
                    # seed too) — cheap, no slow runtime regenerate.
                    print(f"{name} cache is expired, attempting GitHub download...")
                    if notion_cache.download_cache_from_github(db_id):
                        print(f"Successfully updated {name} cache from GitHub")
                        continue
                    # Fallback: rebuild from Notion (full regenerate for generated
                    # DBs so we never merge raw pages over the generated cache).
                    print(f"GitHub download failed for {name}, falling back to Notion update...")
                    notion_cache.update_cache_async(
                        db_id, force=True, full=(db_id in GENERATED_DATABASES)
                    )
                else:
                    print(f"{name} cache is up to date")

            print("Background cache check completed")

        except Exception as e:
            print(f"Error in background cache check: {e}")

    thread = threading.Thread(target=check_caches, daemon=True)
    thread.start()

# Setup menu action
malleus_add_card_action = QAction("Malleus Find/Add Cards", mw)
malleus_add_card_action.triggered.connect(show_page_selector)
mw.form.menuTools.addAction(malleus_add_card_action)

# Getting the Malleus deck through AnkiCollab (and off AnkiHub), then a tour
from .ui.deck_setup_wizard import open_from_menu, on_profile_open as deck_setup_on_profile_open
from .ui.setup_tour import set_addon_config
set_addon_config(config)
deck_setup_action = QAction("Malleus Setup && Tour...", mw)
deck_setup_action.triggered.connect(lambda: open_from_menu())
mw.form.menuTools.addAction(deck_setup_action)

# Changes saved in Anki's config editor reach the shared config straight away
def _on_config_saved(new_config):
    config.clear()
    config.update(new_config)
mw.addonManager.setConfigUpdatedAction(__name__, _on_config_saved)
from aqt.gui_hooks import profile_did_open
profile_did_open.append(deck_setup_on_profile_open)

# Register all hooks
browser_menus_did_init.append(setup_browser_menu)
browser_will_show.append(on_browser_setup)
add_cards_did_init.append(on_addcards_setup)
editor_did_load_note.append(on_editor_did_load_note)

# Register browser context menu hook
try:
    # Try to import the context menu hook (Anki 2.1.55+)
    from aqt.gui_hooks import browser_will_show_context_menu
    browser_will_show_context_menu.append(setup_browser_context_menu)
except ImportError:
    # Fallback for older Anki versions
    print("Browser context menu hook not available in this Anki version")

# Setup editor buttons with callback
addHook("setupEditorButtons", lambda buttons, editor: setup_editor_buttons(buttons, editor, show_page_selector))

# Initial registration for main window
register_shortcuts()

# Initialize cache when addon is loaded
init_notion_cache()
