"""Paths, fixed model weights, and the settings a user may change.

The Google Sheet IDs are private: the web app reads them from Streamlit secrets and
the command line reads them from scheduling/local_secrets.py (both gitignored).
"""
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"               # CSVs downloaded from Google Sheets
OUTPUT_DIR = ROOT / "outputs"

PLANNING = "planning_inputs"           # workbook with needs, ages, fixes and settings
FORM = "form_responses"                # workbook with the sign-up form answers

# tab names inside the planning workbook (compared ignoring case)
NEEDS_TAB = "number of volunteers needed"
AGES_TAB = "ages per discipline"
FIXES_TAB = "Pair fixes"
SETTINGS_TAB = "App settings"
PUBLISHED_TAB = "Published schedule"   # the schedule people were told about (locked)
EXTRA_TAB = "Extra volunteers"         # people added by hand, outside the form
CHANGES_TAB = "Schedule changes"       # cancellations and manual additions since then

# --- partner ("Samen met") matching ---
MATCH_THRESHOLD = 88   # 0-100 fuzzy score below which a name is not considered mentioned
REVIEW_BELOW = 95      # matches under this score are flagged for manual review

# --- model: pairing first ---
# One weighted objective where a paired shift is worth more than a covered slot:
#   minimise  w_max*sum(block max shortfall) + w_total*total shortfall
#             - w_pair*paired shifts - w_variety*people with 2+ disciplines
#             + w_balance*load penalty (tiny: only breaks ties)
WEIGHTS = {"w_max": 1.0, "w_total": 1.0, "w_pair": 2.0,
           "w_variety": 0.01, "w_balance": 0.001}
SOLVER_TIME_LIMIT = 300  # seconds


@dataclass
class Settings:
    """Rules the user may change (stored in the 'App settings' tab)."""
    max_shifts_in_row: int = 2
    # one row in the needs sheet -> the form tasks that count towards it
    combined_tasks: dict = field(default_factory=lambda: {
        "garderobe-koffiehoek-toiletten": ["garderobe-koffiehoek", "toiletten"]})
    # planning block -> form blocks a person must ALL have ticked to be scheduled in it.
    # A planning block without an entry requires the form block with the same number.
    block_requires: dict = field(default_factory=lambda: {b: [b] for b in range(1, 8)})

    def required_form_blocks(self, block):
        return set(self.block_requires.get(block, [block]))
