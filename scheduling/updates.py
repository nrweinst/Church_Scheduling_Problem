"""Keep the published schedule fixed and only fill what changed.

The 'Published schedule' tab holds the shifts people were told about. The 'Schedule
changes' tab lists cancellations and manual additions since then. Locking means: every
published shift stays (minus cancellations, plus additions) and the solver only decides
the remaining open spots, which become suggestions.
"""
import pandas as pd

from . import config, inputs
from .triples import task_slots


class Changes:
    """Cancellations and additions, applied in sheet order: a later row wins."""

    def __init__(self, rows, warnings):
        self.events = []        # (action, lower-case name, block or None, task)
        self.display = {}       # lower-case name -> name as typed
        for row in rows:
            action, name = row["Action"].strip().lower(), row["Name"].strip()
            block = inputs.block_number(row["Block"])
            if action not in (inputs.CANCEL, inputs.ADD) or not name:
                warnings.append(f"Tab '{config.CHANGES_TAB}': the row for "
                                f"'{name or '?'}' was ignored. Action must be "
                                f"'{inputs.CANCEL}' or '{inputs.ADD}'.")
            elif action == inputs.ADD and (block is None or not row["Task"].strip()):
                warnings.append(f"Tab '{config.CHANGES_TAB}': to add {name} you need "
                                "a task and a block. The row was ignored.")
            else:
                self.events.append((action, name.lower(), block, row["Task"].strip()))
                self.display[name.lower()] = name

    def cancelled(self, name, block):
        """True when the latest change that touches this person and block is a cancel."""
        for action, who, when, _ in reversed(self.events):
            if who == name.lower() and (when is None or when == block):
                return action == inputs.CANCEL
        return False

    def additions(self):
        seen = {}
        for action, who, block, task in self.events:
            if action == inputs.ADD and not self.cancelled(who, block):
                seen[(who, block)] = task
        return [(who, block, task) for (who, block), task in seen.items()]


def lock(feasible, inp):
    """Apply the changes and pin the published shifts.

    Returns (triples, locked triple indexes, needs, freed, notes). `freed` maps a
    (need row, block) to the names whose cancelled shift left it open.
    """
    notes = []
    changes = Changes(inp.changes, notes)
    slots = task_slots(inp.needs, inp.settings)
    ids = {}
    for p in inp.people.itertuples():
        ids.setdefault(p.name.lower(), p.person_id)
    by_id = inp.people.set_index("person_id")

    blocked = feasible.apply(lambda r: changes.cancelled(r["name"], r.block), axis=1)
    triples = feasible[~blocked] if len(feasible) else feasible

    wanted, freed = {}, {}      # (person id, block) -> (task, need row)
    for row in inp.published:
        name, task, block = row["Name"], row["Task"], inputs.block_number(row["Block"])
        need = slots.get(task, {}).get(block)
        if need is None:
            notes.append(f"{name}'s published shift ({task}, block {block}) no longer "
                         "exists in the planning sheet and was released.")
        elif changes.cancelled(name, block):
            freed.setdefault((need, block), []).append(name)
        elif name.lower() not in ids:
            notes.append(f"{name} is no longer in the form answers, so their published "
                         f"shift ({task}, block {block}) was released.")
            freed.setdefault((need, block), []).append(name)
        else:
            wanted.setdefault((ids[name.lower()], block), (task, need))

    for name, block, task in changes.additions():
        if name not in ids:
            notes.append(f"Cannot add {changes.display[name]}: nobody with that name in the form answers.")
            continue
        pid = ids[name]
        need = task if (task, block) in inp.needs else slots.get(task, {}).get(block)
        if need is None:
            notes.append(f"Cannot add {by_id.loc[pid, 'name']} to {task} in block {block}: "
                         "that task does not run then.")
            continue
        form_tasks = inp.settings.combined_tasks.get(need, [need])
        ticked = [t for t in form_tasks if t in by_id.loc[pid, "tasks"]]
        wanted[(pid, block)] = ((ticked or form_tasks)[0] if task == need else task, need)

    # one triple per locked shift: reuse the feasible one, or add it (e.g. a manual add)
    added = {(who, block) for who, block, _ in changes.additions()}
    have = {(r.person_id, r.task, r.block): i for i, r in triples.iterrows()}
    extra = []
    for (pid, block), (task, need) in wanted.items():
        if (pid, task, block) not in have:
            extra.append((pid, by_id.loc[pid, "name"], task, block, need))
            have[(pid, task, block)] = None
            if (by_id.loc[pid, "name"].lower(), block) not in added:
                notes.append(f"{by_id.loc[pid, 'name']}'s published shift ({task}, block "
                             f"{block}) no longer fits their form answers or the age "
                             "limits; it was kept.")
    triples = pd.concat([triples, pd.DataFrame(extra, columns=triples.columns)],
                        ignore_index=True)
    index = {(r.person_id, r.task, r.block): i for i, r in triples.iterrows()}
    locked = [index[(pid, task, block)] for (pid, block), (task, _) in wanted.items()]
    triples["locked"] = triples.index.isin(locked)

    # a locked row may hold more people than the sheet now asks for
    needs = dict(inp.needs)
    counts = triples[triples.locked].groupby(["need_task", "block"]).size()
    for (need, block), n in counts.items():
        if n > needs[(need, block)]:
            notes.append(f"{need} in block {block} has {n} published people but the sheet "
                         f"asks for {needs[(need, block)]}. Nobody was removed.")
            needs[(need, block)] = n
    return triples, locked, needs, freed, notes

