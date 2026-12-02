"""Inputs -> feasible triples -> partner pairs -> solve -> every result table.

Used by both the web app (app.py) and the command line (run.py).
"""
from dataclasses import dataclass, field

import pandas as pd

from . import model, partners, reporting, triples, updates
from .inputs import InputError, Inputs


@dataclass
class Result:
    inputs: Inputs
    partners: partners.Partners
    assignments: pd.DataFrame
    coverage: pd.DataFrame
    pairs: pd.DataFrame
    kpis: dict
    no_shift: pd.DataFrame
    not_found: pd.DataFrame
    apart: pd.DataFrame
    locked_mode: bool = False      # True when a published schedule was kept fixed
    freed: dict = field(default_factory=dict)   # (need row, block) -> cancelled names
    notes: list = field(default_factory=list)

    def suggestions(self):
        """Shifts the solver proposes on top of the published schedule."""
        new = self.assignments[~self.assignments.locked] if self.locked_mode else \
            self.assignments.iloc[0:0]
        rows = [{"Accept": False, "Name": r.name, "Task": r.need_task, "Block": r.block,
                 "Time": self.inputs.block_labels.get(r.block, f"BLOK {r.block}"),
                 "Fills the spot of": ", ".join(self.freed.get((r.need_task, r.block), []))}
                for r in new.itertuples()]
        return pd.DataFrame(rows, columns=["Accept", "Name", "Task", "Block", "Time",
                                           "Fills the spot of"])

    def published_rows(self, accepted=None):
        """Rows for the 'Published schedule' tab: the locked shifts plus the accepted
        suggestions (`accepted` is a set of (name, need row, block); None = everything)."""
        a = self.assignments
        keep = a.locked | a.apply(
            lambda r: accepted is None or (r["name"], r.need_task, r.block) in accepted,
            axis=1)
        return [{"Name": r.name, "Task": r.task, "Block": r.block,
                 "Planning row": r.need_task,
                 "Time": self.inputs.block_labels.get(r.block, f"BLOK {r.block}")}
                for r in a[keep].itertuples()]

    def grid(self, show_open=False):
        return reporting.schedule_grid(self.assignments, self.inputs.needs,
                                       self.inputs.block_labels, show_open)

    def roster(self):
        return reporting.roster(self.assignments, self.inputs.people,
                                self.inputs.block_labels, self.inputs.needs)

    def warnings(self):
        return self.inputs.warnings + self.partners.problems + self.notes


def run(inputs):
    people, needs, ages, settings = (inputs.people, inputs.needs, inputs.ages,
                                     inputs.settings)
    feasible = triples.build_triples(people, needs, ages, settings)
    if feasible.empty:
        raise InputError("Nobody can be scheduled for anything. Check that task names, "
                         "ages and time blocks in the sheets match each other.")
    wanted = partners.find_partners(people, inputs.fixes)
    locked, freed, notes = [], {}, []
    if inputs.published:        # keep the published shifts, only fill what is open
        feasible, locked, needs, freed, notes = updates.lock(feasible, inputs)
    solved = model.solve(feasible, needs, wanted.pairs, settings.max_shifts_in_row, locked)
    names = dict(zip(people.person_id, people["name"]))
    assignments, coverage, pairs = reporting.extract(solved, names)
    no_shift = reporting.no_shift_list(people, needs, ages, settings, feasible, assignments)
    if inputs.published:        # people who cancelled are not "without a shift"
        gone = updates.Changes(inputs.changes, [])
        no_shift = no_shift[~no_shift.Name.map(lambda n: gone.cancelled(n, None))]
    return Result(
        inputs, wanted, assignments, coverage, pairs,
        reporting.kpis(assignments, coverage, pairs), no_shift,
        reporting.not_found_list(people, wanted.not_found,
                                 lambda i: partners.suggestions(people, i)),
        reporting.apart_list(people, pairs), bool(inputs.published), freed, notes)
