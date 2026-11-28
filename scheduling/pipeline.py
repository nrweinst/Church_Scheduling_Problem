"""Inputs -> feasible triples -> partner pairs -> solve -> every result table.

Used by both the web app (app.py) and the command line (run.py).
"""
from dataclasses import dataclass

import pandas as pd

from . import model, partners, reporting, triples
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

    def grid(self, show_open=False):
        return reporting.schedule_grid(self.assignments, self.inputs.needs,
                                       self.inputs.block_labels, show_open)

    def warnings(self):
        return self.inputs.warnings + self.partners.problems


def run(inputs):
    people, needs, ages, settings = (inputs.people, inputs.needs, inputs.ages,
                                     inputs.settings)
    feasible = triples.build_triples(people, needs, ages, settings)
    if feasible.empty:
        raise InputError("Nobody can be scheduled for anything. Check that task names, "
                         "ages and time blocks in the sheets match each other.")
    wanted = partners.find_partners(people, inputs.fixes)
    solved = model.solve(feasible, needs, wanted.pairs, settings.max_shifts_in_row)
    names = dict(zip(people.person_id, people["name"]))
    assignments, coverage, pairs = reporting.extract(solved, names)
    return Result(
        inputs, wanted, assignments, coverage, pairs,
        reporting.kpis(assignments, coverage, pairs),
        reporting.no_shift_list(people, needs, ages, settings, feasible, assignments),
        reporting.not_found_list(people, wanted.not_found,
                                 lambda i: partners.suggestions(people, i)),
        reporting.apart_list(people, pairs))
