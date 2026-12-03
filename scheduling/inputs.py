"""Turn raw sheet tabs into clean tables, explaining any problem in plain language."""
import re
from dataclasses import dataclass, field

import pandas as pd

from . import config

TASKS_PREFIX = "Ik wil één of meer van de volgende taken"
BLOCKS_PREFIX = "Ik ben beschikbaar op 25 december"

FIX_COLUMNS = ["Person A", "Person B", "Decision", "Note"]
PUBLISHED_COLUMNS = ["Name", "Task", "Block", "Planning row", "Time"]
CHANGE_COLUMNS = ["Name", "Action", "Block", "Task", "Note"]
EXTRA_COLUMNS = ["Name", "Age", "Phone", "Email", "Tasks", "Blocks", "Together with",
                 "Remarks"]
CANCEL, ADD = "cancel", "add"


class InputError(Exception):
    """An input sheet cannot be used; the message says what to fix."""


@dataclass
class Inputs:
    people: pd.DataFrame
    needs: dict            # {(need task, block): volunteers needed}
    block_labels: dict     # {block: "BLOK 1: 10.00 - 12.00"}
    ages: dict             # {task: (min age, max age)}
    fixes: list            # rows of the 'Pair fixes' tab as dicts
    settings: config.Settings
    warnings: list
    published: list = field(default_factory=list)   # rows of the 'Published schedule' tab
    changes: list = field(default_factory=list)     # rows of the 'Schedule changes' tab
    extra: list = field(default_factory=list)       # rows of the 'Extra volunteers' tab


def _text(v):
    return str(v).strip()


def _tab(tabs, name):
    for title, df in tabs.items():
        if title.strip().lower() == name.lower():
            return df
    return None


def _required_tab(tabs, name):
    df = _tab(tabs, name)
    if df is None:
        raise InputError(f"The planning sheet has no tab called '{name}'. "
                         f"Tabs found: {', '.join(tabs)}.")
    return df


def _header_row(df, first_cell):
    for i in range(len(df)):
        if _text(df.iat[i, 0]).lower() == first_cell.lower():
            return i
    return None


def parse_needs(tabs):
    df = _required_tab(tabs, config.NEEDS_TAB)
    head = _header_row(df, "Time")
    if head is None:
        raise InputError(f"Tab '{config.NEEDS_TAB}': column A needs a cell 'Time' on the "
                         "row that lists the blocks.")
    columns = {}
    labels = {}
    for j in range(1, df.shape[1]):
        label = _text(df.iat[head, j])
        found = re.search(r"BLOK\s*(\d+)", label, re.IGNORECASE)
        if found:
            columns[j] = int(found.group(1))
            labels[int(found.group(1))] = label
        elif label:
            raise InputError(f"Tab '{config.NEEDS_TAB}': column heading '{label}' does not "
                             "start with 'BLOK <number>'.")
    needs = {}
    for i in range(head + 1, len(df)):
        task = _text(df.iat[i, 0])
        for j, block in columns.items():
            value = _text(df.iat[i, j])
            if not value:
                continue
            try:
                number = float(value.replace(",", "."))
            except ValueError:
                number = -1
            if number < 0 or number != int(number):
                raise InputError(f"Tab '{config.NEEDS_TAB}': '{value}' for {task or '?'} in "
                                 f"block {block} is not a whole number.")
            if not task:
                raise InputError(f"Tab '{config.NEEDS_TAB}': row {i + 1} has numbers but "
                                 "no task name in column A.")
            if (task, block) in needs:
                raise InputError(f"Tab '{config.NEEDS_TAB}': task '{task}' appears twice.")
            needs[(task, block)] = int(number)
    if not needs:
        raise InputError(f"Tab '{config.NEEDS_TAB}' contains no volunteer numbers.")
    return needs, labels


def parse_ages(tabs):
    df = _required_tab(tabs, config.AGES_TAB)
    ages = {}
    for i in range(len(df)):
        task, lo, hi = (_text(df.iat[i, j]) if j < df.shape[1] else "" for j in range(3))
        if not task or (i == 0 and not re.match(r"^\d", lo)):
            continue  # blank line or the header
        try:
            ages[task] = (float(lo), float(hi))
        except ValueError:
            raise InputError(f"Tab '{config.AGES_TAB}': the ages for '{task}' must be "
                             f"numbers (found '{lo}' and '{hi}').") from None
    return ages


def parse_form(tabs, warnings):
    for df in tabs.values():
        if len(df) and "Voornaam" in [_text(v) for v in df.iloc[0]]:
            break
    else:
        raise InputError("The form responses sheet has no tab with a 'Voornaam' column "
                         "on its first row.")
    f = df.iloc[1:].copy()
    f.columns = [_text(v) for v in df.iloc[0]]
    f = f[f.apply(lambda r: any(_text(v) for v in r), axis=1)].reset_index(drop=True)

    def col(prefix, optional=False):
        hits = [i for i, c in enumerate(f.columns) if c.startswith(prefix)]
        exact = [i for i in hits if f.columns[i] == prefix]
        hits = exact or hits
        if len(hits) == 1:
            return f.iloc[:, hits[0]].map(_text)
        if optional and not hits:
            return pd.Series("", index=f.index, dtype=str)
        raise InputError(f"Form responses: expected exactly one column starting "
                         f"'{prefix}', found {len(hits)}.")

    name = (col("Voornaam") + " " + col("Achternaam")).str.strip()
    age = pd.to_numeric(col("Leeftijd").str.replace(",", "."), errors="coerce")
    people = pd.DataFrame({
        "person_id": f.index,
        "name": name,
        "age": age,
        "email": col("E-mail", optional=True).str.lower(),
        "phone": col("Telefoon", optional=True),
        "form_blocks": col(BLOCKS_PREFIX).map(
            lambda s: {int(n) for n in re.findall(r"BLOK (\d+)", s)}),
        "tasks": col(TASKS_PREFIX).map(
            lambda s: {t.strip() for t in s.split(",") if t.strip()}),
        # free text where people name who they want to work with (two columns)
        "together_with": (col("Samen met") + " "
                          + col("Samen met 2", optional=True)).str.strip(),
        "remarks": col("Ruimte voor opmerkingen", optional=True),
        "submitted": f.index,  # sheet row order = submission order
    })
    if people.empty:
        raise InputError("The form responses sheet has no answers yet.")
    for p in people[people.age.isna()].itertuples():
        warnings.append(f"{p.name}: age is missing or not a number, so they cannot be "
                        "scheduled.")
    lowered = people.name.str.lower()
    for dup in sorted(set(people.name[lowered.duplicated()])):
        warnings.append(f"{dup} appears more than once in the form responses and could be "
                        "scheduled twice. Delete the old answer.")
    return people


def parse_fixes(tabs):
    df = _tab(tabs, config.FIXES_TAB)
    if df is None or not len(df):
        return []
    header = [_text(v).lower() for v in df.iloc[0]]
    if not any(header):
        return []
    missing = [c for c in FIX_COLUMNS[:3] if c.lower() not in header]
    if missing:
        raise InputError(f"Tab '{config.FIXES_TAB}': the first row must contain the "
                         f"headings {', '.join(FIX_COLUMNS)}. Missing: {', '.join(missing)}.")
    rows = []
    for i in range(1, len(df)):
        row = {c: (_text(df.iat[i, header.index(c.lower())])
                   if c.lower() in header else "") for c in FIX_COLUMNS}
        if any(row.values()):
            rows.append(row)
    return rows


def fixes_table(fixes):
    return [FIX_COLUMNS] + [[row.get(c, "") for c in FIX_COLUMNS] for row in fixes]


def _rows(tabs, tab, columns, required):
    """Rows of a tab as dicts keyed by `columns`; [] when the tab is missing or empty."""
    df = _tab(tabs, tab)
    if df is None or not len(df):
        return []
    header = [_text(v).lower() for v in df.iloc[0]]
    if not any(header):
        return []
    missing = [c for c in required if c.lower() not in header]
    if missing:
        raise InputError(f"Tab '{tab}': the first row must contain the headings "
                         f"{', '.join(columns)}. Missing: {', '.join(missing)}.")
    rows = []
    for i in range(1, len(df)):
        row = {c: (_text(df.iat[i, header.index(c.lower())])
                   if c.lower() in header else "") for c in columns}
        if any(row.values()):
            rows.append(row)
    return rows


def block_number(text):
    """'3', 'BLOK 3' or 'BLOK 3: 12.00 - 14.00' -> 3; blank -> None."""
    found = re.search(r"\d+", str(text))
    return int(found.group()) if found else None


def parse_published(tabs):
    return _rows(tabs, config.PUBLISHED_TAB, PUBLISHED_COLUMNS, ["Name", "Task", "Block"])


def published_table(rows):
    return [PUBLISHED_COLUMNS] + [[str(row.get(c, "")) for c in PUBLISHED_COLUMNS]
                                  for row in rows]


def parse_changes(tabs):
    return _rows(tabs, config.CHANGES_TAB, CHANGE_COLUMNS, ["Name", "Action"])


def changes_table(rows):
    return [CHANGE_COLUMNS] + [[str(row.get(c, "")) for c in CHANGE_COLUMNS] for row in rows]


def parse_extra(tabs):
    return _rows(tabs, config.EXTRA_TAB, EXTRA_COLUMNS, ["Name"])


def extra_table(rows):
    return [EXTRA_COLUMNS] + [[str(row.get(c, "")) for c in EXTRA_COLUMNS] for row in rows]


def add_extra(people, rows, warnings):
    """Volunteers typed in by hand join the people from the form."""
    if not rows:
        return people
    known = set(people.name.str.lower())
    added = []
    for row in rows:
        name = row["Name"]
        if not name:
            continue
        if name.lower() in known:
            warnings.append(f"{name} is both in the form answers and in "
                            f"'{config.EXTRA_TAB}'. Delete one of them.")
        known.add(name.lower())
        age = pd.to_numeric(row["Age"].replace(",", "."), errors="coerce")
        if pd.isna(age):
            warnings.append(f"{name} ('{config.EXTRA_TAB}'): age is missing or not a "
                            "number, so they cannot be scheduled by the solver.")
        added.append({
            "person_id": len(people) + len(added), "name": name, "age": age,
            "email": row["Email"].lower(), "phone": row["Phone"],
            "form_blocks": {int(n) for n in re.findall(r"\d+", row["Blocks"])},
            "tasks": {t.strip() for t in row["Tasks"].split(",") if t.strip()},
            "together_with": row["Together with"], "remarks": row["Remarks"],
            "submitted": len(people) + len(added)})
    return pd.concat([people, pd.DataFrame(added, columns=people.columns)],
                     ignore_index=True)


def _numbers(s):
    return [int(float(n)) for n in re.findall(r"\d+(?:\.\d+)?", s)]


def parse_settings(tabs, warnings):
    settings = config.Settings()
    df = _tab(tabs, config.SETTINGS_TAB)
    if df is None:
        return settings
    combined, blocks = {}, {}
    for i in range(1, len(df)):
        kind, key, value = (_text(df.iat[i, j]) if j < df.shape[1] else "" for j in range(3))
        if not kind:
            continue
        try:
            if kind == "max_shifts_in_row":
                n = int(float(value))
                if n < 1:
                    raise ValueError
                settings.max_shifts_in_row = n
            elif kind == "combined_task":
                parts = [t.strip() for t in value.split(",") if t.strip()]
                if not key or not parts:
                    raise ValueError
                combined[key] = parts
            elif kind == "block_requires":
                wanted = _numbers(value)
                if not wanted:
                    raise ValueError
                blocks[int(float(key))] = wanted
            else:
                raise ValueError
        except ValueError:
            warnings.append(f"Tab '{config.SETTINGS_TAB}' row {i + 1} was ignored because "
                            "it could not be understood.")
    # the saved list is complete: removing every combined task must stay removed
    settings.combined_tasks = combined
    if blocks:
        settings.block_requires = blocks
    return settings


def settings_table(s):
    rows = [["Setting", "Key", "Value"],
            ["max_shifts_in_row", "", str(s.max_shifts_in_row)]]
    rows += [["combined_task", k, ", ".join(v)] for k, v in s.combined_tasks.items()]
    rows += [["block_requires", str(b), ", ".join(map(str, v))]
             for b, v in sorted(s.block_requires.items())]
    return rows


def check_task_names(people, needs, ages, settings, warnings):
    """Spelling differences between the three inputs silently lose volunteers."""
    need_tasks = {t for t, _ in needs}
    offered = {t for nt in need_tasks for t in settings.combined_tasks.get(nt, [nt])}
    for task in sorted(offered - set(ages)):
        warnings.append(f"Task '{task}' has no row in '{config.AGES_TAB}', so nobody can be "
                        "scheduled for it. Check the spelling, or the combined tasks in "
                        "Settings.")
    chosen = set().union(*people.tasks) if len(people) else set()
    for task in sorted(chosen - offered):
        n = int(people.tasks.map(lambda s: task in s).sum())
        warnings.append(f"{n} people ticked '{task}' on the form, but no row in "
                        f"'{config.NEEDS_TAB}' asks for it.")


def load(source):
    """Read both workbooks from a source and return validated Inputs."""
    planning, form = source.read(config.PLANNING), source.read(config.FORM)
    warnings = []
    needs, labels = parse_needs(planning)
    ages = parse_ages(planning)
    settings = parse_settings(planning, warnings)
    extra = parse_extra(planning)
    people = add_extra(parse_form(form, warnings), extra, warnings)
    check_task_names(people, needs, ages, settings, warnings)
    return Inputs(people, needs, labels, ages, parse_fixes(planning), settings, warnings,
                  parse_published(planning), parse_changes(planning), extra)
