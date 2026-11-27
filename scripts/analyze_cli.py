# -*- coding: utf-8 -*-
"""CLI wrapper: analyze a statement file without starting the web server.

Usage:
    python3 scripts/analyze_cli.py <statement.csv> [--format md|json]
    python3 scripts/analyze_cli.py fixtures/growth-trap.csv

Runs the same pipeline as the web app:
    orient_and_map -> clean -> run_crosschecks -> build_evidence -> build_report
Output: decision report (markdown by default) to stdout.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from domain.model import merged_config                     # noqa: E402
from domain.clean import build_table                       # noqa: E402
from domain.crosscheck import run_crosschecks              # noqa: E402
from domain.evidence import build_evidence               # noqa: E402
from domain.report import build_report                   # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description="Statement Sift CLI: analyze a statement file")
    ap.add_argument("input", help="statement file path (.csv or pasted table text)")
    ap.add_argument("--format", choices=["md", "json"], default="md")
    ap.add_argument("--preset", default="auto")
    args = ap.parse_args()

    content = Path(args.input).read_text(encoding="utf-8")
    cfg = merged_config(None)
    table, report = build_table(content, args.preset, None, cfg)
    if not table.periods:
        print("ERROR: no periods survived cleaning; see clean report:", file=sys.stderr)
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=1), file=sys.stderr)
        sys.exit(2)

    crosschecks = run_crosschecks(table, report, cfg)
    evidence = build_evidence(table, report, cfg)
    evidence.setdefault("crosschecks", crosschecks)
    if args.format == "json":
        print(json.dumps({
            "clean_report": report.to_dict(),
            "table": table.to_dict(),
            "evidence": evidence,
        }, ensure_ascii=False, indent=1, default=str))
    else:
        print(build_report(evidence, table, report, cfg))


if __name__ == "__main__":
    main()
