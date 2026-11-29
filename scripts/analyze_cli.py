# -*- coding: utf-8 -*-
"""CLI wrapper: analyze a statement file without starting the web server.

Usage:
    python3 scripts/analyze_cli.py <statement.csv> [--format html|md|json] [--out PATH]
    python3 scripts/analyze_cli.py fixtures/growth-trap.csv

Runs the same pipeline as the web app:
    orient_and_map -> clean -> run_crosschecks -> build_evidence -> build_report

Default (--format html): writes a self-contained HTML report file next to the
input (or --out PATH) and prints its path + verdict to stdout. Use --format md
for markdown on stdout, --format json for raw evidence JSON.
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
from domain.evidence import build_evidence                 # noqa: E402
from domain.report import build_report                     # noqa: E402
from domain.html_report import render                      # noqa: E402
from domain.tax_rules import check_tax_consistency, format_tax_section  # noqa: E402
from domain.redact import redact_text, redact_obj, redact_label, NEUTRAL_LABEL  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description="Statement Sift CLI: analyze a statement file")
    ap.add_argument("input", help="statement file path (.csv or pasted table text)")
    ap.add_argument("--format", choices=["html", "md", "json"], default="html",
                    help="html (default): write HTML report file; md/json: print to stdout")
    ap.add_argument("--out", default=None, help="HTML output path (default: neutral name next to input)")
    ap.add_argument("--preset", default="auto")
    ap.add_argument("--industry", default=None,
                    help="行业先验开关（如 健身 / 健身房 / prepaid）。不传则不启用行业规则")
    ap.add_argument("--source-label", default=None,
                    help="custom source label (auto-redacted; default: neutral '报表数据（来源已脱敏）')")
    ap.add_argument("--no-tax", action="store_true",
                    help="skip the tax-rules section (included by default)")
    args = ap.parse_args()

    src = Path(args.input)
    content = src.read_text(encoding="utf-8")
    cfg = merged_config(None)
    table, report = build_table(content, args.preset, None, cfg)
    if not table.periods:
        print("ERROR: no periods survived cleaning; see clean report:", file=sys.stderr)
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=1), file=sys.stderr)
        sys.exit(2)

    crosschecks = run_crosschecks(table, report, cfg)
    evidence = build_evidence(table, report, cfg, industry=args.industry)
    evidence.setdefault("crosschecks", crosschecks)
    # 税收规则只输出取证标尺，不参与概率计分（模型权重锁定）。
    tax_result = check_tax_consistency(table, industry=args.industry)
    tax_section = format_tax_section(tax_result) if not args.no_tax else None
    md = build_report(evidence, table, report, cfg, tax_section=tax_section)

    # CONFIDENTIALITY: redact every output channel, no exceptions.
    md = redact_text(md)
    evidence = redact_obj(evidence)
    label = redact_label(args.source_label) if args.source_label else NEUTRAL_LABEL

    if args.format == "json":
        payload = redact_obj({
            "clean_report": report.to_dict(),
            "table": table.to_dict(),
            "evidence": evidence,
        })
        print(json.dumps(payload, ensure_ascii=False, indent=1, default=str))
    elif args.format == "md":
        print(md)
    else:
        # Neutral default file name: never leak the source file's company name.
        out = Path(args.out) if args.out else src.with_name("报表合理性分析报告_已脱敏.html")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render(md, evidence, source_label=label), encoding="utf-8")
        print("REPORT: %s" % out)
        p = evidence.get("probability") or {}
        print("PROBABILITY: %s%% — %s" % (
            p.get("concern_probability", "?"), p.get("level", "—")))
        print("VERDICT: %s" % (evidence.get("verdict_text") or "证据不足"))
        print("REASONS: %d (hard %d / strong %d / weak %d)" % (
            len(evidence.get("reasons") or []),
            sum(1 for r in evidence.get("reasons") or [] if r.get("strength") == "hard"),
            sum(1 for r in evidence.get("reasons") or [] if r.get("strength") == "strong"),
            sum(1 for r in evidence.get("reasons") or [] if r.get("strength") == "weak")))


if __name__ == "__main__":
    main()
