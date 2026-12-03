"""Web app for the volunteer scheduler.

    streamlit run app.py

With sheet IDs in Streamlit secrets (or scheduling/local_secrets.py) it works on the
Google Sheets; otherwise on the CSV files in data/.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from scheduling import config, inputs, partners, pipeline, reporting, sheets

st.set_page_config(page_title="Volunteer scheduler", page_icon="📅", layout="wide")

TIMEZONE = ZoneInfo("Europe/Amsterdam")
CHOOSE = "choose…"            # an undecided pair on the review screen
TASK_COLUMN = {"Task": st.column_config.TextColumn(width="medium", pinned=True)}


def get_source():
    """Not cached, so that newly saved secrets take effect straight away."""
    try:
        secrets = dict(st.secrets)
    except FileNotFoundError:          # no secrets file at all
        secrets = {}
    ids = dict(secrets.get("sheets", {}))
    account = secrets.get("gcp_service_account")
    if not ids:
        try:
            from scheduling.local_secrets import SHEETS as ids
        except ImportError:
            ids = {}
    if secrets.get("data_source") == "local":
        return sheets.LocalSource()
    if not ids:
        if (config.DATA_DIR / config.FORM).exists():
            return sheets.LocalSource()
        raise sheets.SourceError(
            "No Google Sheets are connected. In the app's Settings > Secrets, add the "
            "[sheets] and [gcp_service_account] sections (see docs/SETUP.md). If you "
            "have just saved them and still see this, reboot the app.")
    return sheets.GoogleSource(ids, account)


# --- running -----------------------------------------------------------------

def update_schedule():
    """Read the inputs afresh and solve. Keeps the previous result if this fails."""
    try:
        with st.spinner("Reading the sheets and building the schedule…"):
            result = pipeline.run(inputs.load(source))
    except (inputs.InputError, sheets.SourceError) as e:
        st.session_state.error = str(e)
        return False
    except Exception as e:  # show something useful instead of a stack trace
        st.session_state.error = (f"The schedule could not be built "
                                  f"({type(e).__name__}: {e}).")
        return False
    st.session_state.result = result
    st.session_state.when = datetime.now(TIMEZONE).strftime("%d %b %Y, %H:%M")
    st.session_state.version = st.session_state.get("version", 0) + 1
    st.session_state.pop("error", None)
    return True


def save_and_update(tab, rows, message):
    try:
        source.write_tab(config.PLANNING, tab, rows)
    except sheets.SourceError as e:
        st.error(str(e))
        return
    update_schedule()
    st.session_state.flash = message
    st.rerun()


def save_fixes(new_rows=(), replace_all=None):
    """Save pair fixes. New rows are merged into the latest version of the tab."""
    if replace_all is None:
        try:
            current = inputs.parse_fixes(source.read(config.PLANNING))
        except (inputs.InputError, sheets.SourceError) as e:
            st.error(str(e))
            return
        replace_all = partners.merge_fixes(current, list(new_rows))
    if source.can_write:
        save_and_update(config.FIXES_TAB, inputs.fixes_table(replace_all),
                        "Pair fixes saved and the schedule updated.")
    else:
        st.warning(f"This app cannot save to the sheet. Copy these rows into the "
                   f"'{config.FIXES_TAB}' tab, then press Update schedule.")
        st.code(reporting.to_tsv(pd.DataFrame(replace_all, columns=inputs.FIX_COLUMNS)),
                language=None)


def save_changes(new_rows=(), replace_all=None):
    """Save cancellations/additions. New rows are appended to the latest version."""
    if replace_all is None:
        try:
            current = inputs.parse_changes(source.read(config.PLANNING))
        except (inputs.InputError, sheets.SourceError) as e:
            st.error(str(e))
            return
        replace_all = current + list(new_rows)
    save_and_update(config.CHANGES_TAB, inputs.changes_table(replace_all),
                    "Change saved and the suggestions updated.")


def save_extra(new_rows=(), replace_all=None):
    """Save hand-added volunteers. New rows are appended to the latest version."""
    if replace_all is None:
        try:
            current = inputs.parse_extra(source.read(config.PLANNING))
        except (inputs.InputError, sheets.SourceError) as e:
            st.error(str(e))
            return
        replace_all = current + list(new_rows)
    save_and_update(config.EXTRA_TAB, inputs.extra_table(replace_all),
                    "Volunteer saved and the schedule updated.")


def publish(r, accepted=None, message="Schedule published."):
    save_and_update(config.PUBLISHED_TAB, inputs.published_table(r.published_rows(accepted)),
                    message)


def export(df, filename, key):
    """Copy and download buttons for a table."""
    left, right = st.columns([1, 4])
    left.download_button("Download CSV", reporting.to_csv(df), f"{filename}.csv",
                         "text/csv", key=f"csv_{key}", on_click="ignore")
    with right.expander("Copy to a spreadsheet"):
        st.caption("Press the copy icon at the top right of the box, click a cell in "
                   "Google Sheets or Excel, and paste.")
        st.code(reporting.to_tsv(df), language=None, height=250)


def percent(value):
    return "–" if value is None else f"{value:.0%}"


# --- tabs --------------------------------------------------------------------

def overview(r):
    k = r.kpis
    a, b, c = st.columns(3)
    a.metric("Open spots (shortfall)", k["total_shortfall"])
    a.caption(f"{k['slots_filled']} of {k['slots_needed']} spots filled")
    b.metric("Pairs working together", percent(k["pct_pairs"]))
    b.caption(f"{k['pairs_together']} of all {k['pairs_total']} wanted pairs share at "
              "least one shift")
    c.metric("Possible pairs working together", percent(k["pct_possible_pairs"]))
    c.caption(f"{k['pairs_together']} of {k['pairs_possible']} pairs that have a task and "
              "time in common")

    st.subheader("People with no match")
    a, b, c = st.columns(3)
    a.metric("No shift at all", len(r.no_shift))
    a.caption(f"{k['people_scheduled']} of {len(r.inputs.people)} people have a shift")
    b.metric("Partner name not found", len(r.not_found))
    b.caption("Wrote a name under 'Samen met' that matched nobody")
    c.metric("Pairs never together", len(r.apart))
    c.caption("Wanted pairs without a shared shift")

    st.subheader("Open spots per task and time block")
    st.caption("Blank means the task does not run then; 0 means it is full.")
    st.dataframe(reporting.shortfall_grid(r.coverage, r.inputs.block_labels),
                 hide_index=True, height="content", column_config=TASK_COLUMN)


def schedule(r):
    show_open = st.toggle("Mark open spots", help=f"Adds '{reporting.OPEN}' for every "
                                                  "spot nobody fills.")
    grid = r.grid(show_open)
    st.caption("To copy: press the copy icon at the top right of the grey box, click cell "
               "A1 in an empty Google Sheet or Excel tab, and paste.")
    st.code(reporting.to_tsv(grid), language=None, height=220)
    everything = {"Roster": r.roster(), "Schedule": grid,
                  "No shift": r.no_shift, "Partner not found": r.not_found,
                  "Pairs apart": r.apart}
    st.download_button("Download Excel file (schedule and lists)",
                       reporting.to_xlsx(everything), "schedule.xlsx", on_click="ignore",
                       type="primary")
    st.subheader("Preview")
    st.dataframe(grid, hide_index=True, height=600, column_config=TASK_COLUMN)


def changes_tab(r):
    if not source.can_write:
        st.warning("Publishing and changes are saved in the planning sheet, which needs a "
                   "Google service account.")
        return
    version = st.session_state.version
    st.write("**Publish** the schedule once people have been told their shifts. From then on "
             "those shifts stay fixed. Cancellations and additions below only change the "
             "spots they free up, and the app **suggests** who could fill them.")

    st.subheader("1. Published schedule")
    if not r.locked_mode:
        st.info("Nothing is published yet, so every update builds a new schedule from "
                "scratch.")
        if st.button("Publish this schedule", type="primary"):
            publish(r)
    else:
        locked = int(r.assignments.locked.sum())
        st.write(f"**{locked}** published shifts are fixed. "
                 f"**{len(r.assignments) - locked}** suggested shifts are not published yet.")
        with st.expander("Start over or unpublish"):
            st.caption("Replaces the published shifts by the current schedule, including "
                       "all suggestions.")
            if st.button("Publish current schedule, suggestions included"):
                publish(r)
            st.caption("Or remove the published schedule: nothing stays fixed and the next "
                       "update builds a new schedule from scratch. Saved changes are kept.")
            if st.button("Unpublish"):
                save_and_update(config.PUBLISHED_TAB, inputs.published_table([]),
                                "Schedule unpublished.")

    st.subheader("2. Suggestions")
    if not r.locked_mode:
        st.caption("Suggestions appear here once a schedule is published.")
    else:
        sug = r.suggestions()
        if sug.empty:
            st.success("No suggestions. Everything that can be filled is filled.")
        else:
            st.caption("Tick the shifts you accept, then press the button. Until accepted, "
                       "suggestions can change when you update. The Excel roster also lists "
                       "them.")
            edited = st.data_editor(
                sug, hide_index=True, key=f"suggest_{version}",
                disabled=[c for c in sug.columns if c != "Accept"],
                column_config={"Accept": st.column_config.CheckboxColumn(width="small")})
            picked = edited[edited.Accept]
            left, right = st.columns(2)
            if left.button(f"Accept {len(picked)} selected and publish", type="primary",
                           disabled=picked.empty):
                publish(r, set(zip(picked.Name, picked.Task, picked.Block)),
                        "Accepted shifts published.")
            if right.button("Accept all and publish"):
                publish(r, None, "All suggestions published.")

    st.subheader("3. Cancel a volunteer")
    people = sorted(set(r.assignments.name), key=str.lower)
    with st.form(f"cancel_{version}", border=False):
        who = st.selectbox("Who cancels?", people, index=None)
        blocks = st.multiselect("Which time blocks? Leave empty for all of them",
                                sorted(r.inputs.block_labels),
                                format_func=lambda b: r.inputs.block_labels[b])
        note = st.text_input("Note (optional)", key=f"cancel_note_{version}")
        if st.form_submit_button("Cancel and suggest replacements"):
            if not who:
                st.error("Choose a person.")
            else:
                save_changes([{"Name": who, "Action": inputs.CANCEL, "Block": str(b),
                               "Task": "", "Note": note} for b in blocks or [""]])

    st.subheader("4. Add a volunteer to a shift")
    st.caption("New sign-ups in the form are picked up automatically and may appear under "
               "suggestions. Use this to place someone yourself.")
    everyone = sorted(set(r.inputs.people["name"]), key=str.lower)
    with st.form(f"add_shift_{version}", border=False):
        a, b, c = st.columns(3)
        who = a.selectbox("Who?", everyone, index=None)
        task = b.selectbox("Task", list(dict.fromkeys(t for t, _ in r.inputs.needs)),
                           index=None)
        block = c.selectbox("Time block", sorted(r.inputs.block_labels), index=None,
                            format_func=lambda x: r.inputs.block_labels[x])
        note = st.text_input("Note (optional)", key=f"add_note_{version}")
        if st.form_submit_button("Add to this shift"):
            if not who or not task or block is None:
                st.error("Choose a person, a task and a time block.")
            else:
                save_changes([{"Name": who, "Action": inputs.ADD, "Block": str(block),
                               "Task": task, "Note": note}])

    st.subheader("5. Add a volunteer who is not in the form")
    st.caption("For people who did not fill in the form. They are treated like any other "
               "sign-up: they can be suggested, paired, and appear in the Excel roster. "
               "Afterwards, place them with the section above or wait for a suggestion.")
    form_tasks = sorted({t for nt, _ in r.inputs.needs
                         for t in r.inputs.settings.combined_tasks.get(nt, [nt])})
    with st.form(f"extra_{version}", border=False, clear_on_submit=True):
        a, b, c, d = st.columns(4)
        name = a.text_input("Full name")
        age = b.text_input("Age")
        phone = c.text_input("Telephone")
        email = d.text_input("Email")
        tasks = st.multiselect("Tasks they can do", form_tasks)
        blocks = st.multiselect("Time blocks they are available",
                                sorted(r.inputs.block_labels),
                                format_func=lambda x: r.inputs.block_labels[x])
        together = st.text_input("Wants to work with (optional)")
        remarks = st.text_input("Remarks (optional)")
        if st.form_submit_button("Save volunteer"):
            if not name.strip() or not age.strip() or not tasks or not blocks:
                st.error("Name, age, at least one task and one time block are needed.")
            else:
                save_extra([{"Name": name.strip(), "Age": age.strip(), "Phone": phone.strip(),
                             "Email": email.strip(), "Tasks": ", ".join(tasks),
                             "Blocks": ", ".join(map(str, blocks)),
                             "Together with": together.strip(),
                             "Remarks": remarks.strip()}])
    if r.inputs.extra:
        st.caption("Saved extra volunteers. To remove one, select its row with the box on "
                   "the left, press the bin icon, then Save list.")
        with st.form(f"saved_extra_{version}", border=False):
            kept = st.data_editor(
                pd.DataFrame(r.inputs.extra, columns=inputs.EXTRA_COLUMNS),
                hide_index=True, num_rows="dynamic", key=f"extra_editor_{version}")
            if st.form_submit_button("Save list"):
                save_extra(replace_all=[
                    row for row in kept.fillna("").to_dict("records")
                    if any(str(v).strip() for v in row.values())])

    st.subheader(f"6. Saved changes ({len(r.inputs.changes)})")
    if not r.inputs.changes:
        st.caption("Nothing saved yet.")
        return
    st.caption("Changes are applied top to bottom. To undo one, select its row with the box "
               "on the left, press the bin icon, then Save changes.")
    with st.form(f"saved_changes_{version}", border=False):
        saved = st.data_editor(
            pd.DataFrame(r.inputs.changes, columns=inputs.CHANGE_COLUMNS), hide_index=True,
            num_rows="dynamic", key=f"changes_editor_{version}")
        if st.form_submit_button("Save changes"):
            save_changes(replace_all=[
                row for row in saved.fillna("").to_dict("records")
                if any(str(v).strip() for v in row.values())])


def no_matches(r):
    lists = [
        ("No shift at all", r.no_shift, "people_without_shift",
         "These people signed up but are not in the schedule."),
        ("Partner name not found", r.not_found, "partner_not_found",
         "Their 'Samen met' answer matched nobody. Fix these on the Fix pairs tab."),
        ("Pairs never together", r.apart, "pairs_never_together",
         "These pairs are recognised but share no shift."),
    ]
    tabs = st.tabs([name for name, *_ in lists])
    for tab, (_, table, filename, caption) in zip(tabs, lists):
        with tab:
            st.write(f"**{len(table)}** · {caption}")
            if table.empty:
                st.success("Nobody on this list.")
                continue
            st.dataframe(table, hide_index=True, height="content")
            export(table, filename, filename)


def fix_pairs(r):
    people = r.inputs.people
    version = st.session_state.version
    st.write("The app reads each 'Samen met' answer and guesses who is meant. Correct it "
             f"here. Choices are saved in the '{config.FIXES_TAB}' tab of the planning "
             "sheet and used every time the schedule is updated.")

    st.subheader("1. Check the pairs")
    table = partners.review_table(people, r.partners)
    to_check = int((table["Check?"] != "").sum())
    pairs = table = table.assign(Decision=table.Decision.replace("", CHOOSE))
    only = st.toggle(f"Only show pairs that need a check ({to_check})", value=to_check > 0)
    if only:
        pairs = table[table["Check?"] != ""]
    if pairs.empty:
        st.success("No pairs left to check.")
    else:
        st.caption(f"Choose '{partners.PAIR}' or '{partners.NOT_PAIR}' in the Decision "
                   "column, then press Save.")
        with st.form(f"review_{version}_{only}", border=False):
            edited = st.data_editor(
                pairs, hide_index=True, key=f"review_editor_{version}_{only}",
                column_order=["Person A", "Person B", "Decision", "Used now", "Check?",
                              "A wrote", "B wrote"],
                disabled=[c for c in pairs.columns if c != "Decision"],
                column_config={"Decision": st.column_config.SelectboxColumn(
                    options=[CHOOSE, partners.PAIR, partners.NOT_PAIR], width="medium",
                    required=True)})
            if st.form_submit_button("Save decisions", type="primary"):
                changed = edited[edited.Decision.ne(pairs.Decision)
                                 & edited.Decision.ne(CHOOSE)]
                if changed.empty:
                    st.info("No decisions were changed.")
                else:
                    save_fixes([{"Person A": row["Person A"], "Person B": row["Person B"],
                                 "Decision": row.Decision, "Note": ""}
                                for _, row in changed.iterrows()])

    st.subheader(f"2. Names that were not found ({len(r.partners.not_found)})")
    everyone = sorted(set(people["name"]), key=str.lower)
    by_id = people.set_index("person_id")
    none = "No partner needed"
    if not r.partners.not_found:
        st.success("Every 'Samen met' answer led to someone.")
    else:
        st.caption("Pick who is meant, or 'No partner needed' to remove the entry from "
                   "the list. Leave it empty if the person has not signed up.")
        with st.form(f"missing_{version}", border=False):
            picks = {}
            for i in sorted(r.partners.not_found, key=lambda i: by_id.loc[i, "name"]):
                me = by_id.loc[i, "name"]
                likely = partners.suggestions(people, i)
                options = [none] + likely + [n for n in everyone
                                             if n != me and n not in likely]
                hint = f" · suggestion: {', '.join(likely)}" if likely else ""
                st.markdown(f"**{me}** wrote:")
                st.text(by_id.loc[i, "together_with"])
                picks[me] = st.multiselect(
                    f"Partner(s) of {me}{hint}", options, key=f"pick_{version}_{i}")
            if st.form_submit_button("Save partners", type="primary"):
                new = []
                for me, chosen in picks.items():
                    others = [c for c in chosen if c != none]
                    new += [{"Person A": me, "Person B": o, "Decision": partners.PAIR,
                             "Note": ""} for o in others]
                    if chosen and not others:
                        new.append({"Person A": me, "Person B": "",
                                    "Decision": partners.IGNORE, "Note": ""})
                if new:
                    save_fixes(new)
                else:
                    st.info("Nothing was chosen.")

    st.subheader("3. Add a pair yourself")
    with st.form(f"add_{version}", border=False):
        a, b, c = st.columns([2, 2, 1])
        first = a.selectbox("Person A", everyone, index=None)
        second = b.selectbox("Person B", everyone, index=None)
        what = c.selectbox("Decision", [partners.PAIR, partners.NOT_PAIR])
        note = st.text_input("Note (optional)")
        if st.form_submit_button("Save pair"):
            if not first or not second or first == second:
                st.error("Choose two different people.")
            else:
                save_fixes([{"Person A": first, "Person B": second, "Decision": what,
                             "Note": note}])

    st.subheader(f"4. Saved fixes ({len(r.inputs.fixes)})")
    if not r.inputs.fixes:
        st.caption("Nothing saved yet.")
        return
    st.caption("To undo a fix, select its row with the box on the left, press the bin "
               "icon, then Save changes.")
    with st.form(f"saved_{version}", border=False):
        saved = st.data_editor(
            pd.DataFrame(r.inputs.fixes, columns=inputs.FIX_COLUMNS), hide_index=True,
            num_rows="dynamic", key=f"saved_editor_{version}")
        if st.form_submit_button("Save changes"):
            kept = [row for row in saved.fillna("").to_dict("records")
                    if any(str(v).strip() for v in row.values())]
            save_fixes(replace_all=kept)


def settings_tab(r):
    st.info("You normally don't need to change anything here. These rules apply to "
            "every future schedule.")
    s = r.inputs.settings
    version = st.session_state.version
    with st.form(f"settings_{version}", border=False):
        in_row = st.number_input("Most shifts one person may work in a row", 1,
                                 max(7, s.max_shifts_in_row), s.max_shifts_in_row)
        with st.expander("Combined tasks"):
            st.caption("Use this when one row in the 'volunteers needed' tab covers "
                       "several tasks from the form. Separate tasks with commas.")
            combined = st.data_editor(
                pd.DataFrame([(k, ", ".join(v)) for k, v in s.combined_tasks.items()],
                             columns=["Row in 'volunteers needed'", "Form tasks"],
                             dtype=str),
                hide_index=True, num_rows="dynamic", key=f"combined_{version}")
        with st.expander("Time blocks"):
            st.caption("To be scheduled in a planning block, a person must have ticked all "
                       "the form blocks listed next to it, for example '2, 3'.")
            labels = r.inputs.block_labels
            blocks = st.data_editor(
                pd.DataFrame(
                    [(labels[b], ", ".join(map(str, sorted(s.required_form_blocks(b)))))
                     for b in sorted(labels)],
                    columns=["Planning block", "Required form blocks"]),
                hide_index=True, disabled=["Planning block"], key=f"blocks_{version}")
        save = st.form_submit_button("Save settings", type="primary",
                                     disabled=not source.can_write)
        reset = st.form_submit_button("Restore the default settings",
                                      disabled=not source.can_write)
    if not source.can_write:
        st.warning("Settings cannot be saved without a Google service account.")
    if reset:
        save_and_update(config.SETTINGS_TAB, inputs.settings_table(config.Settings()),
                        "Default settings restored and the schedule updated.")
    if save:
        new = config.Settings(max_shifts_in_row=int(in_row), combined_tasks={},
                              block_requires={})
        for name, tasks in combined.fillna("").itertuples(index=False):
            parts = [t.strip() for t in str(tasks).split(",") if t.strip()]
            if str(name).strip() and parts:
                new.combined_tasks[str(name).strip()] = parts
        for block, (_, value) in zip(sorted(labels), blocks.fillna("").iterrows()):
            wanted = [v.strip() for v in str(value["Required form blocks"]).split(",")]
            if not all(v.isdigit() for v in wanted):
                st.error(f"Block {block}: enter block numbers separated by commas.")
                return
            new.block_requires[block] = [int(v) for v in wanted]
        save_and_update(config.SETTINGS_TAB, inputs.settings_table(new),
                        "Settings saved and the schedule updated.")


def help_text():
    st.markdown(f"""
**Making a new schedule**
1. Change the Google Sheets: the form answers, how many volunteers are needed per task and
   block, or the age limits.
2. Press **Update schedule** here.
3. Check the **Overview**, then copy the grid on the **Schedule** tab.

**Fixing pairs**: use the **Fix pairs** tab. You can also type in the
'{config.FIXES_TAB}' tab of the planning sheet: two full names as written in the form
answers, and `{partners.PAIR}`, `{partners.NOT_PAIR}` or `{partners.IGNORE}` (for the
last one, leave Person B empty). Then press **Update schedule**.

**After people have been told their shifts**: press **Publish** on the **Changes** tab. The
published shifts then stay fixed. Add cancellations and extra people there and accept the
suggested replacements.

**Good to know**: the app shows the schedule from the last time you pressed the button and
forgets it when you close the page, so copy or download it when you are happy with it.
Updating again can move people around, even if only a little changed.
""")


# --- page --------------------------------------------------------------------

st.title("Volunteer scheduler")
try:
    source = get_source()
except sheets.SourceError as e:
    st.error(str(e))
    st.stop()

clicked = st.button("Update schedule", type="primary")
if source.description == "Google Sheets":
    st.markdown(f"Inputs: [planning sheet]({source.url(config.PLANNING)}) · "
                f"[form answers]({source.url(config.FORM)})")
else:
    st.caption(f"Reading {source.description}")
# build the schedule when the page first opens; after a failure wait for the button
first_visit = "result" not in st.session_state and "error" not in st.session_state
if clicked or first_visit:
    update_schedule()

if "flash" in st.session_state:
    st.success(st.session_state.pop("flash"))
if "error" in st.session_state:
    st.error(st.session_state.error)
    if "result" in st.session_state:
        st.caption("The results below are from the previous successful update.")

result = st.session_state.get("result")
if result is None:
    st.write("Press **Update schedule** to build a schedule from the current sheets.")
    help_text()
    st.stop()

st.caption(f"Schedule made on {st.session_state.when}")
if result.warnings():
    with st.expander(f"⚠️ {len(result.warnings())} things in the sheets to check",
                     expanded=False):
        for warning in result.warnings():
            st.text(f"• {warning}")

pages = st.tabs(["Overview", "Schedule", "Changes", "No matches", "Fix pairs", "Help",
                 "Settings"])
for page, show in zip(pages, [overview, schedule, changes_tab, no_matches, fix_pairs]):
    with page:
        show(result)
with pages[5]:
    help_text()
with pages[6]:
    settings_tab(result)
