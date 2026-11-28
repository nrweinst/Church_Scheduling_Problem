"""Fuzzy-match the free-text "Samen met" field to other volunteers' full names,
then apply the manual corrections from the 'Pair fixes' tab.

Automatically, only matches that are not part of an "A or B" answer count as "want to
work together" pairs. A manual fix always wins over the automatic result.
"""
import re
import unicodedata
from dataclasses import dataclass

import pandas as pd
from rapidfuzz import fuzz

from . import config

EMAIL = re.compile(r"[\w.+-]+\s*@\s*[\w.-]+")
EMAIL_THRESHOLD = 92  # emails are typed with typos too ("hotmail.con"), but are less ambiguous
# "A of B" / "A or B" / "A/B": the person gave alternatives, not a firm group.
ALTERNATIVE = re.compile(r"\bof\b|/|\bor\b", re.IGNORECASE)

# values accepted in the Decision column
PAIR, NOT_PAIR, IGNORE = "pair", "not a pair", "no partner needed"
DECISIONS = {
    PAIR: {"pair", "yes", "ja", "y", "match"},
    NOT_PAIR: {"not a pair", "no", "nee", "n", "no match", "not pair"},
    IGNORE: {"no partner needed", "ignore"},
}


def norm(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s.lower())).strip()


def decision(value):
    value = value.strip().lower()
    return next((d for d, words in DECISIONS.items() if value in words), None)


def match_partners(people):
    """Automatic matches: one row per (person, partner named in their text)."""
    people = people.assign(full=people["name"].map(norm))
    # duplicate submissions: link to the most recent row for each name
    latest = people.sort_values("submitted").drop_duplicates("full", keep="last")
    candidates = latest[latest.full.str.count(" ") >= 1]  # need first + last name
    asking = people[people.together_with.str.strip() != ""]

    rows = []
    for p in asking.itertuples():
        text = norm(p.together_with)
        for c in candidates.itertuples():
            if c.person_id == p.person_id or c.full == p.full:
                continue
            score = fuzz.partial_ratio(c.full, text)
            if score >= config.MATCH_THRESHOLD:
                rows.append((p.person_id, p.name, c.person_id, c.name, round(score, 1),
                             bool(ALTERNATIVE.search(p.together_with)), p.together_with))

    # people who typed someone's e-mail address instead of a name
    by_email = people[people.email.str.contains("@")]
    for p in asking.itertuples():
        for raw in EMAIL.findall(p.together_with):
            raw = re.sub(r"\s+", "", raw).lower()
            for c in by_email.itertuples():
                # skip self and anyone sharing the person's own address (family inbox)
                if c.person_id == p.person_id or c.email == p.email:
                    continue
                score = fuzz.ratio(raw, c.email)
                if score >= EMAIL_THRESHOLD:
                    rows.append((p.person_id, p.name, c.person_id, c.name, round(score, 1),
                                 bool(ALTERNATIVE.search(p.together_with)), p.together_with))
    m = pd.DataFrame(rows, columns=["person_id", "name", "partner_id", "partner_name",
                                    "score", "is_alternative", "raw_text"])
    m = (m.sort_values("score", ascending=False, kind="stable")
          .drop_duplicates(["person_id", "partner_id"])
          .sort_values("person_id", kind="stable"))
    m["use"] = ~m.is_alternative.astype(bool)
    m["needs_review"] = m.score < config.REVIEW_BELOW
    return m


def name_index(people):
    """normalised name -> person_id of that person's latest submission."""
    ordered = people.sort_values("submitted")
    return {norm(n): i for n, i in zip(ordered["name"], ordered.person_id)}


def read_fixes(people, fixes):
    """Resolve fix rows to ids. Returns (pair decisions, ignored people, problems).

    A later row about the same two people replaces an earlier one.
    """
    ids = name_index(people)
    decided, ignored, problems = {}, set(), []
    for n, row in enumerate(fixes, start=2):          # row 1 is the heading
        where = f"'{config.FIXES_TAB}' row {n}"
        what = decision(row["Decision"])
        if what is None:
            problems.append(f"{where}: Decision '{row['Decision']}' was ignored. Use "
                            f"'{PAIR}', '{NOT_PAIR}' or '{IGNORE}'.")
            continue
        names = [row["Person A"]] if what == IGNORE else [row["Person A"], row["Person B"]]
        unknown = [x for x in names if norm(x) not in ids]
        if unknown:
            shown = ", ".join(f"'{x}'" if x else "(empty)" for x in unknown)
            problems.append(f"{where} was ignored: {shown} is not a name in the form "
                            "responses.")
            continue
        if what == IGNORE:
            ignored.add(ids[norm(names[0])])
            continue
        a, b = sorted(ids[norm(x)] for x in names)
        if a == b:
            problems.append(f"{where} was ignored: it names the same person twice.")
            continue
        decided[(a, b)] = what
    return decided, ignored, problems


@dataclass
class Partners:
    pairs: set               # {(a, b)} with a < b: the model tries to schedule these together
    matches: pd.DataFrame    # automatic matches
    decided: dict            # {(a, b): PAIR or NOT_PAIR} from manual fixes
    not_found: list          # person_ids whose "Samen met" led to nobody
    problems: list           # fix rows that could not be applied


def find_partners(people, fixes):
    matches = match_partners(people)
    decided, ignored, problems = read_fixes(people, fixes)
    automatic = {tuple(sorted((int(a), int(b))))
                 for a, b, use in zip(matches.person_id, matches.partner_id, matches.use)
                 if use}
    pairs = ((automatic | {k for k, d in decided.items() if d == PAIR})
             - {k for k, d in decided.items() if d == NOT_PAIR})

    # being named by someone else does not show their own request was understood,
    # but a manual pair does
    fixed = {i for pair, d in decided.items() if d == PAIR for i in pair}
    # people with at least one match from their own text that was not rejected
    found = {int(r.person_id) for r in matches.itertuples()
             if decided.get(tuple(sorted((r.person_id, r.partner_id)))) != NOT_PAIR}
    asking = people[people.together_with.str.strip() != ""].person_id
    not_found = [int(i) for i in asking if i not in found | fixed | ignored]
    return Partners(pairs, matches, decided, not_found, problems)


def review_table(people, partners):
    """One row per possible pair, doubtful ones first, for the review screen."""
    names = dict(zip(people.person_id, people["name"]))
    text = dict(zip(people.person_id, people.together_with))
    found = {}
    for r in partners.matches.itertuples():
        found.setdefault(tuple(sorted((r.person_id, r.partner_id))), []).append(r)

    rows = []
    for key in sorted(set(found) | set(partners.decided)):
        a, b = key
        hits = found.get(key, [])
        manual = partners.decided.get(key, "")
        reasons = []
        if hits:
            if max(h.score for h in hits) < config.REVIEW_BELOW:
                reasons.append("spelling differs")
            if all(h.is_alternative for h in hits):
                reasons.append("'A or B' answer")
        rows.append({
            "a": a, "b": b,
            "Person A": names[a], "Person B": names[b],
            "Used now": "yes" if key in partners.pairs else "no",
            "Check?": "" if manual else ", ".join(reasons),
            "A wrote": text[a], "B wrote": text[b],
            "Decision": manual,
        })
    columns = ["a", "b", "Person A", "Person B", "Used now", "Check?",
               "A wrote", "B wrote", "Decision"]
    table = pd.DataFrame(rows, columns=columns)
    return (table.assign(_clear=table["Check?"] == "")
                 .sort_values(["_clear", "Person A"], kind="stable")
                 .drop(columns="_clear").reset_index(drop=True))


def suggestions(people, person_id, limit=3):
    """Closest names to someone's "Samen met" text, for entries nothing matched."""
    me = people.set_index("person_id").loc[person_id]
    text = norm(me.together_with)
    words = set(text.split())
    scored = []
    for p in people.itertuples():
        if p.person_id == person_id:
            continue
        name = norm(p.name)
        # whole-name similarity, with a bonus for each exactly typed name part
        shared = sum(w in words for w in set(name.split()) if len(w) > 2)
        score = fuzz.partial_ratio(name, text) + 15 * shared
        if score >= 70:
            scored.append((score, p.name))
    return [name for _, name in sorted(scored, reverse=True)[:limit]]


def merge_fixes(existing, new):
    """Add new fix rows, replacing earlier rows about the same people."""
    def key(row):
        what = decision(row["Decision"])
        if what == IGNORE:
            return ("ignore", norm(row["Person A"]))
        if what is None:
            return None
        return ("pair", *sorted((norm(row["Person A"]), norm(row["Person B"]))))

    replaced = {key(r) for r in new} - {None}
    return [r for r in existing if key(r) not in replaced] + list(new)
