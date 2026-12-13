"""
Find Cards demo for the add-on tour
Plays a short search in the real Page Selector, with a callout explaining
each step: types a topic, ticks the top result, picks a subtag, points out
the yield filter and presses Find Cards.  In the Browser it selects the
cards and shows how to unsuspend them, then waits for the user to do it,
and finishes on the deck's Study Now screen.

The demo never changes the collection itself: unsuspending is left to the
user, as it decides what they'll be studying.
"""
from anki.utils import ids2str
from aqt import dialogs, gui_hooks, mw
from aqt.qt import (QFrame, QKeySequence, QLabel, QPoint, QTimer, QVBoxLayout,
                    Qt)

try:
    import sip
except ImportError:
    from PyQt6 import sip

DEMO_TOPIC = "heart failure"
DEMO_SUBTAG = "Management"
TYPE_DELAY = 90      # ms between typed letters
READ_DELAY = 2200    # ms to read a callout before the demo acts on it


class _Callout(QFrame):
    """A speech-bubble label floating over the Page Selector."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("malleusTourCallout")
        self.setStyleSheet(
            "#malleusTourCallout { background: #4a82cc; border-radius: 8px; }"
            "#malleusTourCallout QLabel { color: white; background: transparent;"
            " font-size: 13px; }"
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.setFixedWidth(300)
        layout.addWidget(self.label)

    def _set_text(self, text):
        # Narrower in small windows, such as a slim Browser
        self.label.setFixedWidth(max(180, min(300, self.parentWidget().width() - 40)))
        self.label.setText(text)
        self.adjustSize()

    def _place(self, x, y):
        parent = self.parentWidget()
        x = min(max(8, x), parent.width() - self.width() - 8)
        y = min(max(8, y), parent.height() - self.height() - 8)
        self.move(x, y)
        self.show()
        self.raise_()

    def point_at(self, widget, text):
        """Show text just below widget, or above it if there's no room."""
        self._set_text(text)
        parent = self.parentWidget()
        top_left = widget.mapTo(parent, QPoint(0, 0))
        y = top_left.y() + widget.height() + 6
        if y + self.height() > parent.height() - 8:
            y = top_left.y() - self.height() - 6
        self._place(top_left.x() + 12, y)

    def show_inside(self, widget, text, top=60, centred=False):
        """Show text over widget, such as a table or page: near its top-left,
        or centred across it top pixels down."""
        self._set_text(text)
        top_left = widget.mapTo(self.parentWidget(), QPoint(0, 0))
        x = (top_left.x() + (widget.width() - self.width()) // 2 if centred
             else top_left.x() + 24)
        self._place(x, top_left.y() + top)


def _native(sequence) -> str:
    return QKeySequence(sequence).toString(QKeySequence.SequenceFormat.NativeText)


def _suspended_count(cids) -> int:
    return mw.col.db.scalar(
        f"select count() from cards where queue = -1 and id in {ids2str(cids)}")


def run_find_demo():
    from .. import show_page_selector

    dlg = show_page_selector(mw)
    dlg.raise_()
    dlg.activateWindow()
    dlg._set_mode("find")
    dlg.search_input.clear()
    callout = _Callout(dlg)

    def alive():
        return not sip.isdeleted(dlg) and dlg.isVisible()

    def later(ms, step):
        QTimer.singleShot(ms, lambda: alive() and step())

    def start():
        callout.point_at(dlg.search_input,
                         "<b>1.</b> Type a topic: a condition, drug, guideline or "
                         "textbook chapter.")
        later(900, lambda: type_letter(1))

    def type_letter(n):
        dlg.search_input.setText(DEMO_TOPIC[:n])
        if n < len(DEMO_TOPIC):
            later(TYPE_DELAY, lambda: type_letter(n + 1))
        elif dlg.config.get("autosearch", True):
            # Results appear once the search box's own delay runs out
            later(dlg.config.get("search_delay", 150) + 400, show_results)
        else:
            dlg.perform_search()
            later(300, show_results)

    def show_results():
        rows = dlg._result_rows
        if not rows:
            callout.point_at(dlg.search_input,
                             "No results here. Use <b>Update Database</b> at the top "
                             "of this window, then try the demo again.")
            return
        callout.point_at(rows[0]["row_widget"],
                         "<b>2.</b> Tick the topics you want. You can tick several, "
                         "from any database.")
        later(1300, lambda: tick(rows[0]))

    def tick(row):
        row["checkbox"].setChecked(True)
        later(READ_DELAY, lambda: show_subtag(row))

    def show_subtag(row):
        chip = row.get("subtag_combo")
        index = chip.findText(DEMO_SUBTAG) if chip is not None else -1
        if index < 0 or not chip.isVisible():
            show_yield()
            return
        callout.point_at(chip,
                         "<b>2a.</b> Optional: pick a subtag, such as "
                         f"<b>{DEMO_SUBTAG}</b>, to narrow it to that part of "
                         "the topic.")

        def choose():
            chip.setCurrentIndex(index)
            dlg._recompute_rotation_autoselect()
            later(READ_DELAY, show_yield)
        later(1500, choose)

    def show_yield():
        # Only pointed at: these buttons save their choice to the config
        callout.point_at(dlg.yield_segment,
                         "<b>2b.</b> Optional: filter by yield. Switch the yields "
                         "you want on or off; your choice is remembered.")
        later(READ_DELAY + 800, point_at_find)

    def point_at_find():
        callout.point_at(dlg.find_cards_button,
                         "<b>3.</b> Press <b>Find Cards</b>. The Browser opens on "
                         "every card tagged with them.")
        later(READ_DELAY + 300, press_find)

    def press_find():
        callout.hide()
        dlg.find_cards_button.animateClick()
        # The Page Selector closes; the demo carries on in the Browser
        QTimer.singleShot(1500, _browser_steps)

    later(400, start)


def _browser_steps():
    browser = dialogs.open("Browser", mw)
    callout = _Callout(browser)
    table = browser.form.tableView

    def alive():
        return not sip.isdeleted(browser) and browser.isVisible()

    def later(ms, step):
        QTimer.singleShot(ms, lambda: alive() and step())

    select_all = _native(QKeySequence.StandardKey.SelectAll)
    toggle = _native(browser.form.actionToggle_Suspend.shortcut()) or "Ctrl+J"
    callout.show_inside(table,
                        "<b>4.</b> Here are the cards Find Cards found. Select them "
                        f"all: click one, then press <b>{select_all}</b>.")

    def select():
        browser.table.select_all()
        later(READ_DELAY, show_suspend)

    def show_suspend():
        cids = list(browser.selected_cards())
        if not cids:
            callout.hide()
            return
        if not _suspended_count(cids):
            # Nothing to unsuspend yet, e.g. before the deck is suspended
            callout.show_inside(table,
                                "<b>5.</b> These cards are already active, so "
                                "there's nothing to unsuspend. Once you've "
                                "suspended the deck (see <b>Studying</b> in the "
                                "tour), bring a topic back by selecting its cards "
                                f"and pressing <b>{toggle}</b> (Cards → Toggle "
                                "Suspend).")
            later(READ_DELAY * 3, lambda: (callout.hide(), _study_step(cids)))
            return
        callout.show_inside(table,
                            "<b>5.</b> Yellow cards are suspended. Your turn: "
                            f"press <b>{toggle}</b> (Cards → Toggle Suspend) to "
                            "unsuspend them, so they join your reviews.")
        _wait_for_unsuspend(browser, callout, cids, toggle)

    later(1300, select)


def _wait_for_unsuspend(browser, callout, cids, toggle):
    """Carry on once the user's toggle has unsuspended the cards."""

    def on_op(changes, handler):
        if sip.isdeleted(browser) or not browser.isVisible():
            gui_hooks.operation_did_execute.remove(on_op)
            return
        if not changes.card:
            return
        if _suspended_count(cids) == 0:
            gui_hooks.operation_did_execute.remove(on_op)
            callout.hide()
            _study_step(cids)
        elif _suspended_count(cids) == len(cids):
            # Toggle Suspend follows the current card, so it can suspend
            callout.show_inside(browser.form.tableView,
                                f"That suspended them. Press <b>{toggle}</b> again "
                                "to unsuspend them.")

    gui_hooks.operation_did_execute.append(on_op)


def _study_step(cids):
    """Finish on the deck's overview, where the cards are studied."""
    deck = mw.col.decks.name(mw.col.get_card(cids[0]).did).split("::")[0]
    did = mw.col.decks.id_for_name(deck)
    if did:
        mw.col.decks.select(did)
    mw.moveToState("overview")
    mw.raise_()
    mw.activateWindow()
    callout = _Callout(mw)
    callout.show_inside(mw.web,
                        f"<b>6.</b> Active cards show up in <b>{deck}</b>. Press "
                        "<b>Study Now</b> to review them; new ones come in at your "
                        "daily new-card limit.",
                        # Below the deck's counts and Study Now button
                        top=int(mw.web.height() * 0.42), centred=True)

    def done(*_args):
        gui_hooks.state_did_change.remove(done)
        if not sip.isdeleted(callout):
            callout.deleteLater()

    gui_hooks.state_did_change.append(done)
    QTimer.singleShot(20000, lambda: callout in mw.findChildren(_Callout) and done())
