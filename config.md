# Malleus Addon — Configuration Reference

All settings are edited via **Tools → Add-ons → Malleus Clinical Medicine → Config**.

---

## `deck_name`
**Default:** `"Default"`

The deck where new cards are created. Left at `"Default"`, new cards go into your
Malleus deck: the one AnkiCollab keeps (AnkiCollab can only suggest cards inside it),
or otherwise the deck holding the most Malleus cards. Set a name to choose a different
deck; use `::` for a subdeck.

```
"deck_name": "Pre-Made Decks::Malleus Medicine"
```

---

## `note_type`
**Default:** `"MalleusCM - Cloze (Malleus Clinical Medicine [AU/NZ] / Stapedius)"`

The note type used for new cards. Left at this default, new cards use whichever Malleus
note type (name starting `MalleusCM - Cloze`) holds your Malleus notes, so after moving
from AnkiHub to AnkiCollab they use AnkiCollab's. Set another name to choose. If the
name you set isn't in your collection, the add-on uses the only note type whose name
starts with `MalleusCM - Cloze`; if you have more than one, it asks you to pick.

```
"note_type": "MalleusCM - Cloze (Malleus Clinical Medicine [AU/NZ] / Stapedius)"
```

---

## `shortcut`
**Default:** `"Ctrl+Alt+M"`

Keyboard shortcut to open the Malleus Page Selector from anywhere in Anki.
Use standard Anki key notation, e.g. `"Ctrl+Shift+M"`, `"Alt+M"`.

```
"shortcut": "Ctrl+Alt+M"
```

---

## `cache_expiry`
**Default:** `1` (days)

How many days before the local database cache is considered stale and the add-on re-checks
GitHub on startup. The check is conditional (it only downloads a database if it actually
changed since last time), so a short value keeps you in sync with the daily rebuild at little
network cost. Higher values reduce how often the add-on checks.

```
"cache_expiry": 1
```

---

## `autosearch`
**Default:** `true`

When `true`, the Page Selector searches automatically as you type (after `search_delay` ms).
Set to `false` to require pressing Enter to trigger a search.

```
"autosearch": true
```

---

## `search_delay`
**Default:** `300` (milliseconds)

How long to wait after you stop typing before the auto-search fires. Only applies when `autosearch` is `true`.
Increase this if searches feel laggy; decrease it if you want faster results.

```
"search_delay": 300
```

---

## `request_timeout`
**Default:** `30` (seconds)

Timeout for network requests when downloading database caches from GitHub.
Increase this if you are on a slow connection and cache updates are timing out.

```
"request_timeout": 30
```

---

## `show_card_counts`
**Default:** `false`

When `true`, each search result shows how many notes in your collection are already
tagged with that page. Computing the counts scans every note's tags, which can slow
down search results appearing on large collections — hence off by default.

```
"show_card_counts": false
```

---

## `card_count_threshold`
**Default:** `10`

Only applies when `show_card_counts` is `true`. Maximum number of search results for
which per-result note counts are shown. When results exceed this number the counts
are hidden to keep the UI fast. Set to a high number (e.g. `50`) to always show them.

```
"card_count_threshold": 10
```

---

## `remember_yield_selection`
**Default:** `false`

When `true`, the Page Selector re-selects the yield level you last chose whenever it
opens (remembered for the rest of the Anki session). Useful when making many cards
at the same yield in a row.

```
"remember_yield_selection": false
```

---

## `remember_subtag_selection`
**Default:** `false`

When `true`, new search results have their subtag chip pre-set to the subtag you last
picked (remembered for the rest of the Anki session). Useful when tagging many cards
under the same subtag (e.g. a Management run).

```
"remember_subtag_selection": false
```

---

## `page_selector_on_top`
**Default:** `true`

When `true`, the Page Selector stays in front of the window it was opened from (the
Browser, Add Cards or Edit window), so you can click notes in the Browser while it
stays visible. Set it to `false` to let the Page Selector drop behind when you click
the window underneath; pressing the `shortcut` then brings it back to the front, and
pressing it again from the Page Selector closes it.

```
"page_selector_on_top": true
```

---

## `find_yields`
**Default:** `["High", "Medium", "Untagged"]`

Which yield levels **Find Cards** returns. Allowed values: `"High"`, `"Medium"`, `"Low"`,
`"Beyond_medical_student_level"` and `"Untagged"` (notes with no yield tag).

You don't normally edit this by hand: the Yield buttons in the Page Selector's
**🔍 Find cards** tab update it (tick as many as you like; "No yield" is the `"Untagged"` value),
so your choice is remembered between sessions.

This is separate from the yield in the **🏷 Create & tag** tab, which sets the single yield used
when tagging or creating cards. When `show_card_counts` is on, the per-result note counts also
follow this filter.

```
"find_yields": ["High", "Medium", "Untagged"]
```

---

## `exclude_region_features`
**Default:** `[]`

Region-specific cards that **Find Cards** leaves out. Allowed values: `"NZ"` (cards tagged
`#Malleus_CM::#Card_Feature::NZ_Only`) and `"AUS"` (cards tagged
`#Malleus_CM::#Card_Feature::AUS_Only`). For example, a New Zealand student would use:

```
"exclude_region_features": ["AUS"]
```

The NZ / AUS buttons in the **🔍 Find cards** tab update this automatically: setting one to
**Not NZ** / **Not AUS** saves it, and turning it off removes it. This only affects searching and
never changes card tags. **NZ only** / **AUS only** (in either tab) is never saved and starts off
each time the Page Selector opens; in the **🏷 Create & tag** tab it adds the tag to cards.

---

## Maintainers only

These don't appear in the default config. Add them by hand.

### `maintainer_mode`
**Default:** `false`

Adds **Malleus → Tag Audit (maintainers)…** to the Browser. The audit finds every
Malleus tag that no longer matches Notion (pages renamed, moved or deleted) and
the eMedici, rotation and Geeky Medics tags a note's pages generate but the note
is missing. It groups them into one change per tag, and applies the approved ones
in batches so each batch can be pushed to AnkiCollab. Only notes on AnkiCollab
are audited unless you untick that.

```
"maintainer_mode": true
```

### `tag_audit_batch_size`
**Default:** `300`

How many notes **Apply next batch** changes at a time. The Tag Audit window
updates this for you.
