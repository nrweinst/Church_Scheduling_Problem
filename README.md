# Church_Scheduling_Problem
Modeling OR problem using Python Pulp

A web app that schedules volunteers into tasks and time blocks, putting people who want
to work together on the same shift where it can.

## The web app

`app.py` is a Streamlit app: edit the Google Sheets, press **Update schedule**, and get

- KPIs: open spots, share of wanted pairs working together, people without a match
- the schedule as a task x time block grid to copy or download
- exportable lists: no shift, partner name not found, pairs never together
- a screen to fix partner matches, saved in the `Pair fixes` tab
- settings (shifts in a row, combined tasks, time blocks) in the `App settings` tab

Setup and deployment: [docs/SETUP.md](docs/SETUP.md).

## Command line

```
pip install -r requirements.txt
python run.py              # add --refresh to re-download the Google Sheets
```

Results are written to `outputs/`.

Google Sheet IDs are kept out of git. For the command line, copy
`scheduling/local_secrets.example.py` to `scheduling/local_secrets.py` and fill in your
sheet IDs (it is gitignored). `--refresh` needs sheets viewable by link.

## How it works

| Step | File |
|---|---|
| Read the sheets or CSVs | `scheduling/sheets.py` |
| Validate and parse the inputs | `scheduling/inputs.py` |
| Feasible (person, task, block) triples | `scheduling/triples.py` |
| Fuzzy "Samen met" pairs and manual fixes | `scheduling/partners.py` |
| PuLP model, pairing first | `scheduling/model.py` |
| KPIs, lists, schedule grid | `scheduling/reporting.py` |
| All of the above in one call | `scheduling/pipeline.py` |

Model weights and matching thresholds are in `scheduling/config.py`.
