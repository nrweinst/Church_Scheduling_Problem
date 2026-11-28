"""Command-line run (the web app is app.py): read the data, solve, write outputs/.

    python run.py              # use the CSVs already in data/
    python run.py --refresh    # re-download the Google Sheets first
"""
import argparse

from scheduling import config, inputs, pipeline, reporting, sheets


def sheet_ids():
    try:
        from scheduling.local_secrets import SHEETS
    except ImportError:
        raise SystemExit(
            "Missing scheduling/local_secrets.py - copy scheduling/local_secrets.example.py "
            "to scheduling/local_secrets.py and fill in your Google Sheet IDs.") from None
    return SHEETS


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--refresh", action="store_true", help="re-download the Google Sheets")
    args = ap.parse_args()

    local = sheets.LocalSource()
    try:
        if args.refresh or not (config.DATA_DIR / config.FORM).exists():
            print("Downloading sheets")
            sheets.download(sheets.GoogleSource(sheet_ids()))
        result = pipeline.run(inputs.load(local))
    except (sheets.SourceError, inputs.InputError) as e:
        raise SystemExit(str(e)) from None

    for warning in result.warnings():
        print(f"  warning: {warning}")

    out = config.OUTPUT_DIR
    out.mkdir(exist_ok=True)
    tables = {"schedule_grid": result.grid(), "assignments": result.assignments,
              "coverage": result.coverage, "pairs": result.pairs,
              "no_shift": result.no_shift, "partner_not_found": result.not_found,
              "pairs_apart": result.apart}
    for name, table in tables.items():
        (out / f"{name}.csv").write_bytes(reporting.to_csv(table))

    for key, value in result.kpis.items():
        shown = f"{value:.0%}" if isinstance(value, float) else value
        print(f"  {key:<26}{shown}")
    print(f"  {'people_without_shift':<26}{len(result.no_shift)}")
    print(f"  {'partner_not_found':<26}{len(result.not_found)}")
    print(f"Details in {out}")


if __name__ == "__main__":
    main()
