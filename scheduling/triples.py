"""Build the set of feasible (person, task, block) triples for the model.

A triple is feasible when the person is available in the block, chose the task,
the task runs in that block, and the person's age fits the task's age range.
"""
import pandas as pd


def task_slots(needs, settings):
    """task offered in block -> the need row that slot counts towards."""
    slots = {}
    for (need_task, block) in needs:
        for task in settings.combined_tasks.get(need_task, [need_task]):
            slots.setdefault(task, {})[block] = need_task
    return slots


def build_triples(people, needs, ages, settings):
    slots = task_slots(needs, settings)
    rows = []
    for p in people.itertuples():
        for task in sorted(p.tasks):
            if task not in ages or task not in slots:
                continue
            lo, hi = ages[task]
            if not lo <= p.age <= hi:
                continue
            for block, need_task in sorted(slots[task].items()):
                if settings.required_form_blocks(block) <= p.form_blocks:
                    rows.append((p.person_id, p.name, task, block, need_task))
    return pd.DataFrame(
        rows, columns=["person_id", "name", "task", "block", "need_task"])
