"""
Maintainer tag audit: find notes whose Malleus tags no longer match Notion,
and plan the fix as a few dozen decisions rather than thousands of card edits.

Dependency-free (no aqt), so it can be tested against a copy of a collection
with plain Python; ui/tag_audit_dialog.py is the window on top of it.

The unit of work is a Group: one change that applies to every note it lists.

  outdated  an own-database tag (see tag_aliases.OWN_PREFIX) that Notion no
            longer generates.  Fixed by replacing it with a current page's
            tags, or removing it.
  add       a tag a note's pages generate today that the note is missing:
            eMedici, rotation and Geeky Medics tags.
  remove    an eMedici tag none of a note's pages generate any more.

Derived (add / remove) groups are worked out from each note's tags as they
will be once the approved outdated replacements are applied, so fixing a
renamed page also brings that page's current eMedici and rotation tags.

Rotation and Geeky Medics tags are only ever added, never removed: they are
sometimes put on a card by hand (Paediatrics on a meningitis card), and the
audit can't tell those apart from ones that came from the database.  Only
eMedici tags are treated as wholly the database's.

Tags from outside the Notion databases (#Yield, #Card_Feature, !TO_DO!, ...)
are never touched.
"""
import re
from typing import Dict, Iterable, List, Optional, Set, Tuple

try:  # add-on package vs standalone (tests)
    from .tag_aliases import (OWN_PREFIX, HIERARCHY_PROPS, Resolver, _page_name,
                              _squash, norm_id)
except ImportError:
    from tag_aliases import (OWN_PREFIX, HIERARCHY_PROPS, Resolver, _page_name,
                             _squash, norm_id)

SUBJECTS_ID = "2674b67cbdf84a11a057a29cc24c524f"
PHARMACOLOGY_ID = "9ff96451736d43909d49e3b9d60971f8"
# Databases whose subtag properties carry eMedici tags, so that a note tagged
# with only the bare hierarchy "Tag" says nothing about which eMedici it needs.
SUBTAG_DATABASES = {SUBJECTS_ID, PHARMACOLOGY_ID}

EMEDICI = "#Malleus_CM::#Question_Banks::eMedici"
ADD_ONLY_PREFIXES = ("#Malleus_CM::#Resources_by_Rotation::",
                     "#Malleus_CM::#Question_Banks::Geeky_Medics")


def is_emedici(tag: str) -> bool:
    return tag.lower() == EMEDICI.lower() or tag.lower().startswith(EMEDICI.lower() + "::")


def storable(tag: str) -> bool:
    """Whether Anki can keep this tag as written.  Notion sometimes emits one
    with an empty segment (an eMedici entry with no number gives
    "...::eMedici::0-999::"); Anki drops those, so proposing one would come
    back after every batch."""
    return all(tag.split("::"))


def is_add_only(tag: str) -> bool:
    low = tag.lower()
    return any(low.startswith(p.lower()) for p in ADD_ONLY_PREFIXES)


def db_label(db_id: Optional[str]) -> str:
    """'#Malleus_CM::#Subjects::' -> 'Subjects'."""
    if not db_id or db_id not in OWN_PREFIX:
        return ""
    return OWN_PREFIX[db_id].split("::")[1].lstrip("#").replace("_", " ")


# ── Groups and decisions ─────────────────────────────────────────────────────

class Group:
    __slots__ = ("key", "kind", "tag", "db", "status", "candidates",
                 "deleted", "note_ids", "decision")

    def __init__(self, kind: str, tag: str, db: Optional[str] = None,
                 status: str = "", candidates=None, deleted=None):
        self.key = f"{kind}|{tag.lower()}"
        self.kind = kind
        self.tag = tag
        self.db = db
        self.status = status            # resolver status, for outdated groups
        self.candidates = candidates or []
        self.deleted = deleted or []
        self.note_ids: List[int] = []
        self.decision: dict = {}

    # decision: {"action": "replace", "tags": [...], "label": str, "approved": bool}
    #       or  {"action": "remove", "approved": bool}
    #       or  {} (undecided: nothing happens)
    @property
    def approved(self) -> bool:
        return bool(self.decision.get("approved")) and self.decision.get("action") in ("replace", "remove", "add")

    def needs_review(self) -> bool:
        """Undecided, or decided by the audit but flagged for a person."""
        if not self.decision.get("action"):
            return True
        return bool(self.decision.get("flagged")) and not self.approved


def default_decision(group: Group) -> dict:
    """What the audit proposes before anyone has looked."""
    if group.kind == "add":
        # eMedici comes from the database; rotation / Geeky Medics additions
        # are flagged for a person to tick, or to leave with "Leave as is".
        if is_emedici(group.tag):
            return {"action": "add", "approved": True}
        return {"action": "add", "approved": False, "flagged": True}
    if group.kind == "remove":
        return {"action": "remove", "approved": True}
    if group.status in ("moved", "swapped") or (group.status in ("deleted", "unknown")
                                                 and len(group.candidates) == 1):
        c = group.candidates[0]
        flagged = bool(c.get("review")) or group.status != "moved"
        return {"action": "replace", "tags": c["tags"], "label": c["name"],
                "page": c["page"], "db": group.db, "property": c["property"],
                "approved": not flagged, "flagged": flagged}
    return {}


# ── Name-based fallback for tags history doesn't know ────────────────────────

_SUBTAG_SEG = re.compile(r"^\d\d_")


def suggest_by_name(resolver: Resolver, db_id: str, tag: str) -> List[dict]:
    """Current pages whose name matches the tag's page segment.  Catches tags
    older than the cache history, and the old Notion formula's tags that cut
    names off at a comma.  Always flagged for review."""
    parts = tag.split("::")
    if len(parts) < 3:
        return []
    subtag = None
    seg = parts[-1]
    if db_id in SUBTAG_DATABASES and _SUBTAG_SEG.match(seg) and len(parts) > 3:
        subtag, seg = seg, parts[-2]
    want = _squash(seg)
    if len(want) < 3:
        return []
    out = []
    for pid, page in resolver.pages.get(db_id, {}).items():
        have = _squash(_page_name(page))
        if not have:
            continue
        if have == want or (len(want) >= 8 and (have.startswith(want) or want.startswith(have))):
            prop = _property_for_subtag(page, subtag)
            tags = resolver.page_tags(db_id, pid, prop)
            if tags:
                out.append({"page": pid, "name": _page_name(page), "property": prop,
                            "review": True, "last_seen": "", "tags": tags,
                            "by_name": True})
    # An exact name beats a prefix match.
    exact = [c for c in out if _squash(c["name"]) == want]
    return (exact or out)[:5]


def close_name_pages(resolver: Resolver, db_id: str, tag: str) -> List[dict]:
    """Current pages whose name is all but the tag's page name, allowing for
    a spelling fix ("Neisseria Gonorrhoea" -> "Neisseria gonorrhoeae")."""
    import difflib
    seg = _page_segment(tag, db_id)
    parts = tag.split("::")
    subtag = parts[-1] if seg != parts[-1] else None
    want = _squash(seg)
    out = []
    for pid, page in resolver.pages.get(db_id, {}).items():
        have = _squash(_page_name(page))
        if have and difflib.SequenceMatcher(None, want, have).ratio() >= 0.85:
            prop = _property_for_subtag(page, subtag)
            tags = resolver.page_tags(db_id, pid, prop)
            if tags:
                out.append({"page": pid, "name": _page_name(page), "property": prop,
                            "review": True, "last_seen": "", "tags": tags, "by_name": True})
    return out


def _page_segment(tag: str, db_id: Optional[str]) -> str:
    parts = tag.split("::")
    if db_id in SUBTAG_DATABASES and _SUBTAG_SEG.match(parts[-1]) and len(parts) > 3:
        return parts[-2]
    return parts[-1]


def _property_for_subtag(page: dict, subtag: Optional[str]) -> str:
    if not subtag:
        return "Main Tag"
    want = _squash(_SUBTAG_SEG.sub("", subtag))
    for prop in page.get("properties", {}):
        if prop not in HIERARCHY_PROPS and _squash(prop) == want:
            return prop
    return "Main Tag"


# ── Tags run together ────────────────────────────────────────────────────────

_JOIN = re.compile(r"(?=#Malleus_CM::)")


def is_joined(tag: str) -> bool:
    """Two or more Malleus tags with the space between them lost, e.g.
    "...::Refeeding_syndrome#Malleus_CM::#eTG_Complete::..."."""
    return tag.find("#Malleus_CM::", 1) > 0


def split_joined(resolver: Resolver, tag: str) -> Tuple[List[str], bool]:
    """The tags a run-together tag splits into, each brought up to date where
    history can do it unaided, and whether every part came out current."""
    out, all_current = [], True
    for part in (p for p in _JOIN.split(tag) if p):
        res = resolver.resolve(part)
        if res["status"] in ("current", "foreign"):
            out.append(part)
        elif res["status"] == "moved" and not res["candidates"][0].get("review"):
            out.extend(res["candidates"][0]["tags"])
            all_current = False
        else:
            # Kept as written: it becomes its own row on the next rescan.
            out.append(part)
            all_current = False
    seen, unique = set(), []
    for t in out:
        if storable(t) and t.lower() not in seen:
            seen.add(t.lower())
            unique.append(t)
    return unique, all_current


# ── The audit ────────────────────────────────────────────────────────────────

class Audit:
    """
    notes: [(note id, [tags])], already limited to the notes to audit.
    saved: decisions a maintainer made earlier, {group key: decision}.
    """

    def __init__(self, resolver: Resolver, notes: Iterable[Tuple[int, List[str]]],
                 saved: Optional[Dict[str, dict]] = None):
        self.resolver = resolver
        self.notes: Dict[int, List[str]] = {nid: list(tags) for nid, tags in notes}
        self.saved = dict(saved or {})
        self.groups: Dict[str, Group] = {}
        self._current_occ = self._index_current()
        self._scan_outdated()
        self.rederive()

    # Every current own tag -> the (db, page, property) it comes from, the
    # page that owns it first (categories also emit their children's tags).
    def _index_current(self) -> Dict[str, List[Tuple[str, str, str]]]:
        idx: Dict[str, List[Tuple[str, str, str, bool]]] = {}
        try:
            from .tag_aliases import own_tags
        except ImportError:
            from tag_aliases import own_tags
        for db_id, pages in self.resolver.pages.items():
            if db_id not in OWN_PREFIX:
                continue
            for tag, occ in own_tags(pages.values(), OWN_PREFIX[db_id]).items():
                for pid, prop, owner in occ:
                    idx.setdefault(tag.lower(), []).append((db_id, pid, prop, owner))
        out = {}
        for tag, occ in idx.items():
            owners = [o for o in occ if o[3]] or occ
            out[tag] = [(d, p, pr) for d, p, pr, _ in owners]
        return out

    def _scan_outdated(self):
        for nid, tags in self.notes.items():
            for tag in tags:
                key = f"outdated|{tag.lower()}"
                group = self.groups.get(key)
                if group is None and is_joined(tag):
                    group = self._joined_group(tag)
                    self.groups[key] = group
                if group is None:
                    res = self.resolver.resolve(tag)
                    if res["status"] in ("current", "foreign"):
                        continue
                    cands = res["candidates"]
                    status = res["status"]
                    if status in ("unknown", "deleted"):
                        cands = suggest_by_name(self.resolver, res["db"], tag)
                    elif status == "moved" and cands[0].get("review"):
                        # Its page now has an unrelated name.  If another page
                        # has the old name exactly, the names were swapped
                        # between pages (as the bacteria were in June 2026):
                        # suggest that page first, still for a person to confirm.
                        same = [c for c in close_name_pages(self.resolver, res["db"], tag)
                                if c["page"] != cands[0]["page"]]
                        if same:
                            cands = same + cands
                            status = "swapped"
                    group = Group("outdated", tag, res["db"], status,
                                  cands, res["deleted"])
                    group.decision = (self._restore(group, self.saved.get(group.key))
                                      or default_decision(group))
                    self.groups[key] = group
                group.note_ids.append(nid)

    def _joined_group(self, tag: str) -> Group:
        parts, all_current = split_joined(self.resolver, tag)
        cand = {"page": None, "name": (f"Split into {len(parts)} tags" if len(parts) > 1
                         else "The same tag twice: keep one"), "property": "",
                "tags": parts, "review": not all_current, "split": True, "last_seen": ""}
        group = Group("outdated", tag, self.resolver.database_of(tag), "joined", [cand])
        # Splitting into tags that are all current changes nothing else, so
        # it goes ahead unless someone says otherwise.
        default = {"action": "replace", "split": True, "tags": parts, "label": cand["name"],
                   "approved": all_current, "flagged": not all_current}
        group.decision = self._restore(group, self.saved.get(group.key)) or default
        return group

    def _restore(self, group: Group, saved: Optional[dict]) -> Optional[dict]:
        """A saved decision, with a replacement's tags re-read from today's
        cache (the page may have moved again since).  None if its page has
        since gone, so the audit proposes afresh."""
        if not saved:
            return None
        decision = dict(saved)
        if decision.get("split"):
            decision["tags"] = split_joined(self.resolver, group.tag)[0]
        elif decision.get("action") == "replace":
            db_id, pid = decision.get("db") or group.db, decision.get("page")
            tags = self.resolver.page_tags(db_id, pid, decision.get("property", "Main Tag"))
            if not tags:
                self.saved.pop(group.key, None)
                return None
            decision["tags"] = tags
        return decision

    # ── Derived tags ─────────────────────────────────────────────────────────

    def _replacement(self, tag: str) -> Optional[List[str]]:
        """What an approved decision turns `tag` into: a list (empty when
        removed), or None when the tag is staying as it is."""
        group = self.groups.get(f"outdated|{tag.lower()}")
        if not group or not group.approved:
            return None
        if group.decision["action"] == "remove":
            return []
        return list(group.decision.get("tags", []))

    def own_tags_after(self, tags: List[str]) -> Tuple[List[str], bool]:
        """The note's own-database tags once approved replacements are made,
        and whether every one of them is a current tag (no tag left that the
        audit can't vouch for)."""
        result, certain = [], True
        for tag in tags:
            if self.resolver.database_of(tag) is None:
                continue
            repl = self._replacement(tag)
            if repl is None:
                if tag.lower() in self._current_occ:
                    result.append(tag)
                else:
                    certain = False
            else:
                result.extend(repl)
        return result, certain

    def expected_cross_tags(self, own: List[str]) -> Tuple[Set[str], bool]:
        """Cross-reference tags the note's pages emit today, and whether that
        set is complete enough to remove eMedici tags against."""
        expected: Set[str] = set()
        complete = True
        for tag in own:
            for db_id, pid, prop in self._current_occ.get(tag.lower(), []):
                if db_id in SUBTAG_DATABASES and prop == "Tag":
                    complete = False     # bare hierarchy tag: no subtag, no eMedici info
                page = self.resolver.pages[db_id][pid]
                value = page.get("properties", {}).get(prop, {})
                for t in (value.get("formula", {}).get("string") or "").split():
                    if t.startswith("#Malleus_CM::") and not t.startswith(OWN_PREFIX[db_id]):
                        expected.add(t)
        return expected, complete

    def rederive(self):
        """Rebuild the add / remove groups.  Call after outdated decisions change."""
        for key in [k for k, g in self.groups.items() if g.kind != "outdated"]:
            del self.groups[key]
        for nid, tags in self.notes.items():
            own, certain = self.own_tags_after(tags)
            if not own:
                continue
            expected, complete = self.expected_cross_tags(own)
            have = {t.lower() for t in tags}
            for t in expected:
                if (is_emedici(t) or is_add_only(t)) and storable(t) and t.lower() not in have:
                    self._derived("add", t, nid)
            if certain and complete:
                exp_low = {t.lower() for t in expected}
                for t in tags:
                    if is_emedici(t) and t.lower() not in exp_low:
                        self._derived("remove", t, nid)

    def _derived(self, kind: str, tag: str, nid: int):
        key = f"{kind}|{tag.lower()}"
        group = self.groups.get(key)
        if group is None:
            group = Group(kind, tag, status="derived")
            group.decision = self.saved.get(key) or default_decision(group)
            self.groups[key] = group
        group.note_ids.append(nid)

    # ── Decisions ────────────────────────────────────────────────────────────

    def decide(self, key: str, decision: dict, rederive: bool = True):
        """Record a maintainer's decision.  Pass rederive=False when making
        many at once, then call rederive() once at the end."""
        group = self.groups[key]
        group.decision = dict(decision)
        self.saved[key] = group.decision
        if rederive and group.kind == "outdated":
            self.rederive()

    # ── Planning the edit ────────────────────────────────────────────────────

    def plan(self) -> Dict[int, Tuple[List[str], List[str]]]:
        """{note id: (tags to remove, tags to add)} for every approved group."""
        out: Dict[int, Tuple[Set[str], Set[str]]] = {}
        for group in self.groups.values():
            if not group.approved:
                continue
            for nid in group.note_ids:
                rm, add = out.setdefault(nid, (set(), set()))
                if group.kind == "add":
                    add.add(group.tag)
                elif group.kind == "remove":
                    rm.add(group.tag)
                else:
                    rm.add(group.tag)
                    if group.decision["action"] == "replace":
                        add.update(group.decision.get("tags", []))
        return {nid: (sorted(rm), sorted(add)) for nid, (rm, add) in out.items()}

    @staticmethod
    def apply_to(tags: List[str], remove: List[str], add: List[str]) -> List[str]:
        """The note's new tag list.  Case-insensitive, like Anki's tags."""
        rm = {t.lower() for t in remove}
        out = [t for t in tags if t.lower() not in rm]
        seen = {t.lower() for t in out}
        for t in add:
            if t.lower() not in seen:
                seen.add(t.lower())
                out.append(t)
        return out

    def summary(self) -> Dict[str, int]:
        plan = self.plan()
        return {
            "notes": len(self.notes),
            "groups": len(self.groups),
            "approved_groups": sum(1 for g in self.groups.values() if g.approved),
            "review": sum(1 for g in self.groups.values() if g.needs_review()),
            "notes_to_change": len(plan),
        }
