"""Where the data lives: Google Sheets (web app) or downloaded CSVs (command line).

Both sources offer the same three calls:
    read(label)                    -> {tab name: DataFrame of strings, no header row}
    write_tab(label, tab, rows)    -> replace a tab's contents (only if `writable`)
    can_write / description
"""
import csv
import io
import re
from urllib.request import urlopen

# Imported here rather than at first use: Streamlit runs scripts in parallel threads,
# and two first-time imports at once can leave a library half loaded.
import gspread
import openpyxl  # noqa: F401  (pandas would otherwise import it on the first read)
import pandas as pd
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials

from . import config

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
GOOGLE_SHEET = "application/vnd.google-apps.spreadsheet"
SCOPES = ["https://www.googleapis.com/auth/spreadsheets",
          "https://www.googleapis.com/auth/drive.readonly"]


class SourceError(Exception):
    """A problem reaching or saving data, with a message fit to show the user."""


def _parse_workbook(content):
    tabs = pd.read_excel(content, sheet_name=None, header=None, dtype=str)
    return {name: df.fillna("") for name, df in tabs.items()}


class GoogleSource:
    """Google Sheets. With a service account it can read private sheets and save tabs;
    without one it only reads sheets shared as "anyone with the link can view"."""

    def __init__(self, sheet_ids, service_account=None):
        missing = [k for k in (config.PLANNING, config.FORM) if not sheet_ids.get(k)]
        if missing:
            raise SourceError(f"No sheet ID configured for: {', '.join(missing)}")
        self.ids = dict(sheet_ids)
        self.account = dict(service_account) if service_account else None
        self.can_write = self.account is not None
        self.description = "Google Sheets"

    def url(self, label):
        return f"https://docs.google.com/spreadsheets/d/{self.ids[label]}/edit"

    def _credentials(self):
        return Credentials.from_service_account_info(self.account, scopes=SCOPES)

    def read(self, label):
        sheet = label.replace('_', ' ')
        try:
            content = self._download(label)
        except Exception as e:
            who = (f"shared with {self.account.get('client_email')}" if self.account
                   else 'shared as "anyone with the link can view"')
            raise SourceError(
                f"Could not open the {sheet} sheet. Check that it is {who}. "
                f"(Technical detail: {type(e).__name__}: {e})") from e
        try:
            return _parse_workbook(content)
        except Exception as e:
            raise SourceError(
                f"The {sheet} sheet was downloaded but could not be read. Try again; if "
                f"it keeps happening, reboot the app. "
                f"(Technical detail: {type(e).__name__}: {e})") from e

    def _download(self, label):
        sheet_id = self.ids[label]
        if not self.account:
            url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=xlsx"
            with urlopen(url, timeout=60) as response:
                return io.BytesIO(response.read())
        session = AuthorizedSession(self._credentials())
        base = f"https://www.googleapis.com/drive/v3/files/{sheet_id}"
        meta = session.get(base, params={"fields": "mimeType",
                                         "supportsAllDrives": "true"}, timeout=60)
        meta.raise_for_status()
        # a native Google Sheet must be exported; an uploaded .xlsx is downloaded
        if meta.json()["mimeType"] == GOOGLE_SHEET:
            got = session.get(f"{base}/export", params={"mimeType": XLSX}, timeout=60)
        else:
            got = session.get(base, params={"alt": "media",
                                            "supportsAllDrives": "true"}, timeout=60)
        got.raise_for_status()
        return io.BytesIO(got.content)

    def write_tab(self, label, tab, rows):
        if not self.can_write:
            raise SourceError("Saving needs a Google service account (see the setup guide).")
        try:
            book = gspread.authorize(self._credentials()).open_by_key(self.ids[label])
            found = [w for w in book.worksheets() if w.title.lower() == tab.lower()]
            width = max(len(r) for r in rows)
            sheet = found[0] if found else book.add_worksheet(tab, len(rows) + 50, width)
            height = max(sheet.row_count, len(rows))
            wide = max(sheet.col_count, width)
            if (height, wide) != (sheet.row_count, sheet.col_count):
                sheet.resize(height, wide)
            # one single update that also blanks old cells, so a failure cannot leave
            # the tab half-erased. RAW: text is never interpreted as a formula.
            padded = [list(r) + [""] * (wide - len(r)) for r in rows]
            padded += [[""] * wide] * (height - len(rows))
            sheet.update(values=padded, range_name="A1", value_input_option="RAW")
        except Exception as e:
            raise SourceError(
                f"Could not save the '{tab}' tab. Check that the planning sheet is a "
                f"Google Sheet shared with {self.account.get('client_email')} as Editor. "
                f"(Technical detail: {type(e).__name__}: {e})") from e


def _safe_name(name):
    return re.sub(r"[^\w\- ]", "_", name).strip()


class LocalSource:
    """CSV files in data/<label>/<tab>.csv."""

    can_write = True

    def __init__(self, root=config.DATA_DIR):
        self.root = root
        self.description = f"CSV files in {root}"

    def read(self, label):
        folder = self.root / label
        files = sorted(folder.glob("*.csv"))
        if not files:
            raise SourceError(f"No CSV files in {folder}. Run: python run.py --refresh")
        tabs = {}
        for path in files:
            with open(path, encoding="utf-8-sig", newline="") as f:
                tabs[path.stem] = pd.DataFrame(list(csv.reader(f))).fillna("")
        return tabs

    def write_tab(self, label, tab, rows):
        path = self.root / label / f"{_safe_name(tab)}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            csv.writer(f).writerows(rows)


def download(source, root=config.DATA_DIR):
    """Save every tab of both workbooks as CSV files under data/."""
    local = LocalSource(root)
    for label in (config.PLANNING, config.FORM):
        for name, df in source.read(label).items():
            local.write_tab(label, name, df.values.tolist())
            print(f"  {label}/{name}: {len(df)} rows x {df.shape[1]} cols")
