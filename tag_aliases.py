"""
Retired-tag lookup table: every tag a Malleus database has ever generated that
it no longer generates, mapped to the Notion page (and subtag property) that
carried it.

Notion page IDs survive renames and moves, so a card still carrying an old tag
can be traced to the page it was tagged from, and from there to that page's
current tag.  Matching on the tag's last segment by name (what
ui/update_subject_tags.py does) survives a move but not a rename.

Built from the cache's own git history: the nightly CI commits every database
cache, so each commit is a snapshot of every page's tags on that day.

    python3 tag_aliases.py backfill   # one-off: walk the whole git history
    python3 tag_aliases.py update     # nightly: HEAD's cache vs the working tree

Only a database's OWN tags are recorded (e.g. #Subjects:: in Subjects).  The
cross-reference tags a page also emits (#Resources_by_Rotation::, eMedici under
#Question_Banks::) belong to other databases and are recorded there, or are
re-derived from the page's relations rather than looked up.

Dependency-free (no aqt) so CI can run it.

File shape (cache/_tag_aliases.json):
    {
      "version": 2,
      "updated": "2026-12-19",
      "databases": {
        "<db id>": {
          "prefix": "#Malleus_CM::#Subjects::",
          "tags":  {"<retired tag>": [["<page id>", "<property>", "<last seen>", <owner>], ...]},
          "pages": {"<page id>": "<last known page name>"}
        }
      }
    }
A tag maps to several entries when more than one page emitted it, or when it
sat in more than one property of the same page.  "pages" holds a name for every
page referenced, so a page since deleted can still be shown by name.
<owner> is 1 when the page's name at the time matched the tag's own segment:
category pages also emit their children's tags, and those aren't theirs.
"""
import difflib
import json
import re
import os
import subprocess
import sys
import time
from typing import Dict, Iterable, List, Optional, Set, Tuple

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
ALIASES_FILE = "_tag_aliases.json"
VERSION = 2

# Database id -> its own tag prefix.  Keep the ids in step with config.py and
# update_cache.py (config.py imports aqt, so it can't be imported here).
OWN_PREFIX = {
    "2674b67cbdf84a11a057a29cc24c524f": "#Malleus_CM::#Subjects::",
    "9ff96451736d43909d49e3b9d60971f8": "#Malleus_CM::#Pharmacology::",
    "22282971487f4f559dce199476709b03": "#Malleus_CM::#eTG_Complete::",
    "13d5964e68a48056b40de8148dd91a06": "#Malleus_CM::#Guidelines::",
    "13d5964e68a480bfb07cf7e2f1786075": "#Malleus_CM::#Textbooks::",
    "69b3e7fdce1548438b26849466d7c18e": "#Malleus_CM::#Resources_by_Rotation::",
}

Occurrence = Tuple[str, str, bool]      # (page id without dashes, property, owner)

# The bare hierarchy properties; every other tag property is a subtag, whose
# tags end ...::<Page>::NN_<Subtag>.
HIERARCHY_PROPS = ("Tag", "Main Tag")


def _squash(text: str) -> str:
    return re.sub(r"[^0-9a-z]", "", text.lower())


def is_owner(tag: str, prop: str, name: str) -> bool:
    """Whether `tag` names this page itself, rather than a descendant whose
    tags a category page also emits (e.g. "02 Opioid analgesics" carrying
    every opioid's tags)."""
    parts = tag.split("::")
    segment = parts[-1] if prop in HIERARCHY_PROPS or len(parts) < 2 else parts[-2]
    return bool(name) and _squash(segment) == _squash(name)


def norm_id(page_id: str) -> str:
    return page_id.replace("-", "")


def _page_name(page: dict) -> str:
    title = page.get("properties", {}).get("Name", {}).get("title", [])
    return "".join(seg.get("plain_text") or seg.get("text", {}).get("content", "")
                   for seg in title)


def own_tags(pages: Iterable[dict], prefix: str) -> Dict[str, Set[Occurrence]]:
    """Every tag under `prefix` that these pages emit -> where it came from."""
    out: Dict[str, Set[Occurrence]] = {}
    for page in pages:
        pid = norm_id(page.get("id", ""))
        name = _page_name(page)
        for prop, value in page.get("properties", {}).items():
            if value.get("type") != "formula":
                continue
            for tag in (value.get("formula", {}).get("string") or "").split():
                if tag.startswith(prefix):
                    out.setdefault(tag, set()).add(
                        (pid, prop, is_owner(tag, prop, name)))
    return out


def page_names(pages: Iterable[dict]) -> Dict[str, str]:
    return {norm_id(p.get("id", "")): _page_name(p) for p in pages}


def _pages_from_json(text: str) -> List[dict]:
    data = json.loads(text)
    return data.get("pages", []) if isinstance(data, dict) else data


# ── The table ────────────────────────────────────────────────────────────────

def empty_table() -> dict:
    return {"version": VERSION, "updated": None, "databases": {}}


def load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            table = json.load(f)
        if table.get("version") == VERSION:
            return table
    except (OSError, ValueError):
        pass
    return empty_table()


def save(table: dict, path: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(table, f, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    os.replace(tmp, path)


def _db_entry(table: dict, db_id: str) -> dict:
    return table["databases"].setdefault(
        db_id, {"prefix": OWN_PREFIX[db_id], "tags": {}, "pages": {}})


def record(table: dict, db_id: str, tags: Dict[str, Set[Occurrence]],
           names: Dict[str, str], seen: str) -> None:
    """Note that these tags were emitted on date `seen`.  Called oldest first,
    so a later snapshot's date and page name overwrite an earlier one's."""
    entry = _db_entry(table, db_id)
    for tag, occurrences in tags.items():
        known = {(o[0], o[1]): o for o in entry["tags"].get(tag, [])}
        for pid, prop, owner in occurrences:
            # Once an owner, always: a later rename stops the name matching.
            was = bool(known.get((pid, prop), [0, 0, 0, 0])[3])
            known[(pid, prop)] = [pid, prop, seen, int(owner or was)]
            if names.get(pid):
                entry["pages"][pid] = names[pid]
        entry["tags"][tag] = sorted(known.values())


def prune_current(table: dict, db_id: str, current: Dict[str, Set[Occurrence]]) -> None:
    """Drop tags the database generates today (they aren't retired), and the
    names of pages no remaining tag refers to."""
    entry = _db_entry(table, db_id)
    for tag in list(entry["tags"]):
        if tag in current:
            del entry["tags"][tag]
    used = {o[0] for occ in entry["tags"].values() for o in occ}
    entry["pages"] = {pid: n for pid, n in entry["pages"].items() if pid in used}


# ── Using it ─────────────────────────────────────────────────────────────────

class Resolver:
    """Answers "what should this tag be now?" for one set of current caches.

    current: {db id: [pages]}, the caches as they are today.
    """

    def __init__(self, table: dict, current: Dict[str, List[dict]]):
        self.prefix_db = sorted(((p, db) for db, p in OWN_PREFIX.items()),
                                key=lambda x: -len(x[0]))
        self.pages: Dict[str, Dict[str, dict]] = {}     # db -> pid -> page
        self.current_tags: Set[str] = set()             # lower-cased
        for db_id, pages in current.items():
            self.pages[db_id] = {norm_id(p["id"]): p for p in pages}
            if db_id in OWN_PREFIX:
                self.current_tags.update(
                    t.lower() for t in own_tags(pages, OWN_PREFIX[db_id]))
        # Anki tags are case-insensitive, so look them up lower-cased.
        self.retired: Dict[str, Tuple[str, list]] = {}
        self.names: Dict[str, Dict[str, str]] = {}
        for db_id, entry in table.get("databases", {}).items():
            self.names[db_id] = entry.get("pages", {})
            for tag, occ in entry.get("tags", {}).items():
                self.retired[tag.lower()] = (db_id, occ)

    def database_of(self, tag: str) -> Optional[str]:
        for prefix, db_id in self.prefix_db:
            if tag.startswith(prefix):
                return db_id
        return None

    def page_tags(self, db_id: str, pid: str, prop: str) -> List[str]:
        """The database's own tags in `prop` of a current page, as tagging a
        card with that page and subtag today would add them."""
        page = self.pages.get(db_id, {}).get(pid)
        if not page:
            return []
        prefix = OWN_PREFIX[db_id]
        for name in (prop, "Main Tag", "Tag"):
            value = page.get("properties", {}).get(name, {})
            tags = [t for t in (value.get("formula", {}).get("string") or "").split()
                    if t.startswith(prefix)]
            if tags:
                return tags
        return []

    def resolve(self, tag: str) -> dict:
        """
        {"status": ..., "db": db id, "candidates": [{"page", "name", "property",
         "tags"}], "deleted": [names]}

        status is one of
          current    the tag is generated today: nothing to do
          moved      one live page carried it: candidates[0] is the answer
          ambiguous  several live pages carried it: a person picks
          deleted    only pages since deleted carried it
          unknown    not in the table: older than the history, or never
                     generated (hand-typed, or the old formula's truncations)
          foreign    not a Malleus database tag this table covers
        """
        db_id = self.database_of(tag)
        # A candidate with "review" set was renamed to something that doesn't
        # look like its old name: a page reused for another topic keeps its
        # id, so history alone can't vouch for it.
        result = {"status": "foreign", "db": db_id, "candidates": [], "deleted": []}
        if db_id is None:
            return result
        if tag.lower() in self.current_tags:
            result["status"] = "current"
            return result
        hit = self.retired.get(tag.lower())
        if not hit:
            result["status"] = "unknown"
            return result
        _, occurrences = hit
        # Pages that owned the tag beat categories that only passed it on.
        owners = [o for o in occurrences if o[3]]
        by_page: Dict[str, List[list]] = {}
        for pid, prop, seen, _owner in (owners or occurrences):
            by_page.setdefault(pid, []).append([prop, seen])
        for pid, props in by_page.items():
            if pid not in self.pages.get(db_id, {}):
                result["deleted"].append(self.names.get(db_id, {}).get(pid, pid))
                continue
            # The most specific property it sat in: a subtag beats the bare
            # hierarchy "Tag", which every subtag also starts with.
            props.sort(key=lambda ps: (ps[0] == "Tag", ps[0] == "Main Tag"))
            prop = props[0][0]
            name = _page_name(self.pages[db_id][pid])
            result["candidates"].append({
                "page": pid,
                "name": name,
                "review": not _looks_alike(tag, prop, name),
                "property": prop,
                "last_seen": max(s for _, s in props),
                "tags": self.page_tags(db_id, pid, prop),
            })
        n = len(result["candidates"])
        result["status"] = "moved" if n == 1 else "ambiguous" if n else "deleted"
        return result


def _looks_alike(tag: str, prop: str, name: str) -> bool:
    parts = tag.split("::")
    old = parts[-1] if prop in HIERARCHY_PROPS or len(parts) < 2 else parts[-2]
    old, new = _squash(old), _squash(name)
    return old in new or new in old or \
        difflib.SequenceMatcher(None, old, new).ratio() >= 0.6


# ── Building it ──────────────────────────────────────────────────────────────

def _git(*args: str, cwd: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout


def backfill(repo: str, table: Optional[dict] = None) -> dict:
    """Walk every commit that changed each database's cache, oldest first."""
    table = table or empty_table()
    for db_id, prefix in OWN_PREFIX.items():
        rel = f"cache/{db_id}.json"
        lines = _git("log", "--reverse", "--format=%H %as", "--", rel, cwd=repo).split("\n")
        commits = [ln.split() for ln in lines if ln.strip()]
        print(f"{prefix}: {len(commits)} snapshots", flush=True)
        for sha, date in commits:
            try:
                pages = _pages_from_json(_git("show", f"{sha}:{rel}", cwd=repo))
            except (subprocess.CalledProcessError, ValueError):
                continue        # file deleted in that commit, or not valid JSON
            record(table, db_id, own_tags(pages, prefix), page_names(pages), date)
        current = _current_pages(db_id)
        if current is not None:
            prune_current(table, db_id, own_tags(current, prefix))
        print(f"  {len(_db_entry(table, db_id)['tags'])} retired tags", flush=True)
    table["updated"] = time.strftime("%Y-%m-%d")
    return table


def _current_pages(db_id: str) -> Optional[List[dict]]:
    try:
        with open(os.path.join(CACHE_DIR, f"{db_id}.json"), encoding="utf-8") as f:
            return _pages_from_json(f.read())
    except (OSError, ValueError):
        return None


def update_from_head(repo: str, table: dict) -> dict:
    """Nightly step, run after update_cache.py has rewritten cache/ and before
    the commit: HEAD holds yesterday's caches, the working tree today's."""
    today = time.strftime("%Y-%m-%d")
    for db_id, prefix in OWN_PREFIX.items():
        rel = f"cache/{db_id}.json"
        new_pages = _current_pages(db_id)
        if new_pages is None:
            continue
        try:
            old_pages = _pages_from_json(_git("show", f"HEAD:{rel}", cwd=repo))
        except (subprocess.CalledProcessError, ValueError):
            old_pages = []
        # Yesterday's tags are recorded as last seen yesterday-or-earlier; the
        # exact day doesn't matter, only that it predates today's tags.
        record(table, db_id, own_tags(old_pages, prefix), page_names(old_pages),
               _git("log", "-1", "--format=%as", cwd=repo).strip() or today)
        prune_current(table, db_id, own_tags(new_pages, prefix))
    table["updated"] = today
    return table


def main(argv: List[str]) -> None:
    repo = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(CACHE_DIR, ALIASES_FILE)
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "backfill":
        table = backfill(repo)
    elif cmd == "update":
        table = update_from_head(repo, load(path))
    else:
        raise SystemExit("usage: tag_aliases.py backfill|update")
    save(table, path)
    total = sum(len(d["tags"]) for d in table["databases"].values())
    print(f"Wrote {path}: {total} retired tags, {os.path.getsize(path) // 1024} KB")


if __name__ == "__main__":
    main(sys.argv)
