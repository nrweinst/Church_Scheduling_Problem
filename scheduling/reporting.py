"""Turn a solved model into the schedule, the KPIs and the "no match" lists."""
import io

import pandas as pd
from openpyxl.styles import Font

from .triples import task_slots

OPEN = "(open)"

# reasons someone has no shift
NO_AGE = "Age missing in the form"
NO_TASK = "No task ticked that is being scheduled"
NO_TIME = "No time block ticked"
AGE = "All ticked tasks outside age range"
AVAILABILITY = "Ticked tasks do not run in their free blocks"
NO_SPOT = "Eligible, but not given a shift"


def extract(model, people_names):
    t = model.triples
    chosen = t[[model.x[i].value() > 0.5 for i in t.index]]
    chosen = chosen.assign(locked=chosen["locked"] if "locked" in chosen else False)
    assignments = chosen[["person_id", "name", "task", "need_task", "block", "locked"]]\
        .sort_values(["block", "need_task", "name"]).reset_index(drop=True)

    assigned = assignments.groupby(["need_task", "block"]).size()
    coverage = pd.DataFrame(
        [(nt, b, need, int(assigned.get((nt, b), 0)))
         for (nt, b), need in sorted(model.needs.items(), key=lambda kv: (kv[0][1], kv[0][0]))],
        columns=["need_task", "block", "needed", "assigned"])
    coverage["shortfall"] = coverage.needed - coverage.assigned

    # per wanted pair: in how many shifts are they together, and why not otherwise
    together = {}
    for (a, b, nt, blk), v in model.y.items():
        together[(a, b)] = together.get((a, b), 0) + int(v.value() > 0.5)
    works = assignments.groupby("person_id").size()
    rows = []
    for a, b in sorted(model.pairs):
        shared = sum(1 for k in model.y if k[:2] == (a, b))
        n = together.get((a, b), 0)
        if n:
            why = "together"
        elif shared == 0:
            why = "No task and time block that both can do"
        elif works.get(a, 0) == 0 or works.get(b, 0) == 0:
            why = "One or both have no shift"
        else:
            why = "Scheduled apart (task full or shift limits)"
        rows.append((a, people_names[a], b, people_names[b], shared, n, why))
    pairs = pd.DataFrame(rows, columns=["person_a", "name_a", "person_b", "name_b",
                                        "common_options", "shifts_together", "status"])
    return assignments, coverage, pairs


def kpis(assignments, coverage, pairs):
    needed = int(coverage.needed.sum())
    short = int(coverage.shortfall.sum())
    together = int((pairs.shifts_together > 0).sum())
    possible = int((pairs.common_options > 0).sum())
    return {
        "slots_needed": needed,
        "slots_filled": int(coverage.assigned.sum()),
        "total_shortfall": short,
        "sum_block_max_shortfall": int(coverage.groupby("block").shortfall.max().sum()),
        "people_scheduled": int(assignments.person_id.nunique()),
        "pairs_total": len(pairs),
        "pairs_possible": possible,
        "pairs_together": together,
        "paired_shifts": int(pairs.shifts_together.sum()),
        "pct_pairs": together / len(pairs) if len(pairs) else None,
        "pct_possible_pairs": together / possible if possible else None,
    }


def _contact(p, suffix=""):
    age = "" if pd.isna(p.age) else int(p.age) if p.age == int(p.age) else p.age
    return {f"Name{suffix}": p["name"], f"Age{suffix}": age,
            f"Email{suffix}": p.email, f"Phone{suffix}": p.phone}


def _blocks(blocks):
    return ", ".join(map(str, sorted(blocks))) or "none"


def no_shift_list(people, needs, ages, settings, triples, assignments):
    """Everyone without a single shift, and why."""
    slots = task_slots(needs, settings)
    scheduled = set(assignments.person_id)
    eligible = set(triples.person_id)
    rows = []
    for _, p in people[~people.person_id.isin(scheduled)].iterrows():
        offered = sorted(t for t in p.tasks if t in slots and t in ages)
        fits_age = [t for t in offered if ages[t][0] <= p.age <= ages[t][1]]
        if p.person_id in eligible:
            reason, detail = NO_SPOT, "The spots they could fill went to others"
        elif pd.isna(p.age):
            reason, detail = NO_AGE, ""
        elif not offered:
            reason, detail = NO_TASK, ", ".join(sorted(p.tasks))
        elif not p.form_blocks:
            reason, detail = NO_TIME, ""
        elif not fits_age:
            reason = AGE
            detail = "; ".join(f"{t} is for ages {ages[t][0]:g}-{ages[t][1]:g}"
                               for t in offered)
        else:
            reason = AVAILABILITY
            detail = "; ".join(f"{t} runs in blocks {_blocks(slots[t])}" for t in fits_age)
        rows.append({**_contact(p), "Reason": reason, "Detail": detail,
                     "Ticked tasks": ", ".join(sorted(p.tasks)),
                     "Free blocks": _blocks(p.form_blocks)})
    columns = ["Name", "Age", "Email", "Phone", "Reason", "Detail", "Ticked tasks",
               "Free blocks"]
    return (pd.DataFrame(rows, columns=columns)
            .sort_values(["Reason", "Name"]).reset_index(drop=True))


def not_found_list(people, person_ids, suggest):
    """People whose "Samen met" answer did not lead to any partner."""
    by_id = people.set_index("person_id", drop=False)
    rows = [{**_contact(by_id.loc[i]), "They wrote": by_id.loc[i].together_with,
             "Possibly meant": ", ".join(suggest(i))} for i in person_ids]
    columns = ["Name", "Age", "Email", "Phone", "They wrote", "Possibly meant"]
    return pd.DataFrame(rows, columns=columns).sort_values("Name").reset_index(drop=True)


def apart_list(people, pairs):
    """Wanted pairs that never share a shift."""
    by_id = people.set_index("person_id", drop=False)
    rows = [{**_contact(by_id.loc[r.person_a], " A"),
             **_contact(by_id.loc[r.person_b], " B"), "Reason": r.status}
            for r in pairs[pairs.shifts_together == 0].itertuples()]
    columns = [f"{c} {s}" for s in "AB" for c in ("Name", "Age", "Email", "Phone")]
    return (pd.DataFrame(rows, columns=columns + ["Reason"])
            .sort_values(["Reason", "Name A"]).reset_index(drop=True))


def schedule_grid(assignments, needs, block_labels, show_open=False):
    """Tasks down the side, time blocks across, one volunteer per cell.

    A task takes as many rows as its busiest block; its name is on the first row.
    """
    blocks = sorted({b for _, b in needs})
    tasks = list(dict.fromkeys(t for t, _ in needs))   # order of the needs sheet
    names = {}
    for r in assignments.sort_values("name").itertuples():
        label = r.name if r.task == r.need_task else f"{r.name} ({r.task})"
        names.setdefault((r.need_task, r.block), []).append(label)
    rows = []
    for task in tasks:
        cells = {}
        for b in blocks:
            filled = list(names.get((task, b), []))
            if show_open:
                filled += [OPEN] * (needs.get((task, b), 0) - len(filled))
            cells[b] = filled
        height = max([len(c) for c in cells.values()] + [1])
        for i in range(height):
            rows.append([task if i == 0 else ""]
                        + [cells[b][i] if i < len(cells[b]) else "" for b in blocks])
    columns = ["Task"] + [block_labels.get(b, f"BLOK {b}") for b in blocks]
    return pd.DataFrame(rows, columns=columns)


ROSTER_COLUMNS = ["task", "block", "name", "age", "telephone", "email", "samen met",
                  "ruimte voor opmerkingen"]


def roster(assignments, people, block_labels, needs):
    """One row per shift with contact details, in the order of the needs sheet."""
    contact = people.set_index("person_id")
    tasks = {t: i for i, t in enumerate(dict.fromkeys(t for t, _ in needs))}
    rows = []
    for r in assignments.itertuples():
        p = contact.loc[r.person_id]
        age = "" if pd.isna(p.age) else int(p.age) if p.age == int(p.age) else p.age
        rows.append((tasks.get(r.need_task, len(tasks)), r.block, r.need_task,
                     block_labels.get(r.block, f"BLOK {r.block}"), r.name, age, p.phone,
                     p.email, p.together_with, p.remarks))
    rows.sort(key=lambda row: (row[1], row[0], row[4]))
    return pd.DataFrame([row[2:] for row in rows], columns=ROSTER_COLUMNS)


def shortfall_grid(coverage, block_labels):
    """Open spots per task and block (empty where the task does not run)."""
    grid = coverage.pivot(index="need_task", columns="block", values="shortfall")
    grid = grid.reindex(list(dict.fromkeys(coverage.need_task)))
    grid = grid.rename(columns=lambda b: block_labels.get(b, f"BLOK {b}"))
    grid = grid.apply(lambda col: col.map(lambda v: "" if pd.isna(v) else str(int(v))))
    grid.index.name, grid.columns.name = "Task", None
    return grid.reset_index()


# --- exports -----------------------------------------------------------------

def safe(df):
    """Form answers are free text: stop spreadsheets reading them as formulas."""
    def clean(v):
        if not isinstance(v, str):
            return v
        v = " ".join(v.split())
        return "'" + v if v[:1] in ("=", "+", "-", "@") else v
    return df.apply(lambda col: col.map(clean))


def to_tsv(df):
    """Tab-separated text that pastes into Google Sheets or Excel as cells."""
    rows = [list(df.columns)] + safe(df).astype(object).fillna("").values.tolist()
    return "\n".join("\t".join(str(v) for v in row) for row in rows)


def to_csv(df):
    return safe(df).to_csv(index=False).encode("utf-8-sig")  # BOM: Excel shows accents


def to_xlsx(sheets):
    """{sheet name: DataFrame} -> an Excel file, with readable column widths."""
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        for name, df in sheets.items():
            safe(df).to_excel(writer, sheet_name=name[:31], index=False)
            sheet = writer.sheets[name[:31]]
            sheet.freeze_panes = "B2"
            for cells in sheet.columns:
                width = max(len(str(c.value or "")) for c in cells)
                sheet.column_dimensions[cells[0].column_letter].width = min(width + 2, 45)
            for cell in sheet[1]:
                cell.font = Font(bold=True)
    return buffer.getvalue()
