<div align="center">

English | [简体中文](README.zh-CN.md) 　**← 中文说明（含升级版更新，推荐）**

# Statement Sift

**Financial statements, cleaned and cross-examined — 万/亿 units normalized with a full audit trail, cited ratios and DuPont attribution, and a red-flag screen where every flag shows the number that would flip it.**

![Python](https://img.shields.io/badge/Python-3.8+-1E5C4F) ![stdlib only](https://img.shields.io/badge/dependencies-stdlib_only-B98A2E) ![tests](https://img.shields.io/badge/tests-267_passing-1E5C4F) ![local first](https://img.shields.io/badge/runs-100%25_local-20241F) ![BYOK](https://img.shields.io/badge/AI-bring_your_own_key-B3362B) ![license](https://img.shields.io/badge/license-MIT-black)

[Quick start](#quick-start) · [Demo](#demo--screenshots) · [How it works](#how-it-works) · [Limitations](#limitations)

</div>

![Statement Sift red-flag screen](docs/assets/screenshot-flags.png)

## Problem

You export a financial statement from 同花顺 or 东方财富 and get a table where revenue is "12万", last year is a column, losses wear parentheses, and there's a `单位：万元` banner quietly multiplying everything by ten thousand. Before any analysis happens, someone has to clean that — and every cloud tool that would do it for you meters the privilege: Simply Wall St caps free analysis at **5 companies/month**, Finbox charges **$20/region/month extra just to export CSV**, Fiscal.ai sells AI statement chat at $49–99/month, and 理杏仁/挖优狗 are subscription dashboards that never touch *your* exported files. Meanwhile GPT wrappers happily read your statement — on someone else's server, with no deterministic math underneath the prose.

## Why existing approaches are not enough

- **Cloud fundamentals platforms** — metered analyses, export paywalls, and their data, not yours.
- **CN retail dashboards (理杏仁 etc.)** — time-metered subscriptions; no offline processing of broker exports.
- **Open-source toolkits (FinanceToolkit, 5.2k stars)** — transparent math, but API-tethered: they cannot ingest the CSV you already have.
- **GPT wrappers** — upload your statement to a third-party cloud and get narrative without a single auditable ratio under it.
- **None of them** log what the cleaner changed, downgrade confidence when inputs were imputed, or tell you which input would flip a red flag.

## What this project does

Statement Sift is a local web app: a Python-stdlib backend does the math, your browser does the interaction, and the statement never leaves your machine. Paste or upload a statement table (Chinese 报告期/营业收入 headers or English, periods as rows or columns — orientation auto-detected) and it:

1. **Cleans forensically** — `单位:万元` banners and `1.2亿` cell suffixes, percent strings, parenthesised negatives, full-width digits, comma strips, duplicate periods, IQR and YoY-jump outliers — with **every action logged** to a CleanReport that ships in the record's appendix. Derivable fields (gross profit, SG&A, the balance identity) are imputed and *marked* imputed, never silently.
2. **Computes a cited ratio ledger** — 20+ ratios across profitability (ROE/ROA/ROIC), liquidity, leverage, efficiency (turnovers and days on average balances), and cash quality (OCF/NI, accruals ratio, FCF) — each cell carrying its formula, its actual inputs, and a provenance stamp inherited from the worst input cell.
3. **Attributes ROE with DuPont** — 3-step and 5-step decomposition plus a period-over-period **driver attribution** (exact log-decomposition: which factor moved ROE and by how many pp, no residual).
4. **Screens red flags with counterfactuals** — AAII-cited divergence rules (receivables vs revenue, inventory vs COGS, OCF persistence, margin erosion, leverage spikes) and the **full 8-component Beneish M-Score** with exact 1999 coefficients. Every flag: severity, confidence (downgraded when inputs were imputed or missing), evidence numbers, and the counterfactual — *the input level at which the flag would flip*.
5. **Tracks trends** — YoY, interval-correct CAGR, and common-size statements.

Everything compiles into an evidence-labeled **analysis decision record (决策简报)** with the cleaning log as an appendix. Optionally — with **your own API key** — an AI model writes a plain-language interpretation carrying the data-quality caveats, and a per-flag walkthrough runs as a resumable background job (OpenAI, Anthropic, Gemini, DeepSeek, Kimi, GLM, or any OpenAI-compatible relay; mock mode works offline).

## Key features

| Mechanism | What it does | Question it answers |
| --- | --- | --- |
| M1 Ingest & orientation | Bilingual header mapping, auto-transpose, user re-mapping UI | Did it read my export right? |
| M2 Forensic cleaner | Units/formats normalized with a complete action log | What did you change in my numbers? |
| M3 Ratio ledger | 20+ cited-formula ratios with worst-input provenance stamps | How is the business doing — and how sure are we? |
| M4 DuPont attribution | 3/5-step decomposition + exact pp driver attribution | *Why* did ROE move? |
| M5 Trends & common size | YoY, interval-correct CAGR, vertical analysis | What direction, at what pace? |
| M6 Red-flag screen | AAII rules + full Beneish, confidence-aware, counterfactual per flag | Where should skepticism go first? |
| **M7 Industry priors** | Prepaid-membership card: zero deferred revenue is a major red flag; tax-burden matching; amortization cap | Is this normal for the industry, or a real problem? |
| **M8 Attention score** | 0–95 screening score (NOT a fraud probability) + 4 bands + data-tier cap, never 100 | Worth investigating, and how deep? |
| **M9 2026 tax check** | VAT/CIT rate derivation + identity–tax mismatch hints (guidance only, not scored) | Does its tax burden match its status? |
| M10 Record + BYOK AI | Decision record with cleaning appendix; grounded interpretation + flag walkthrough | What do I circulate — and what does it mean? |

## Demo / Screenshots

Bundled synthetic samples (演示用合成数据) run everything with zero keys: a hand-verifiable bilingual manufacturer, a **growth trap** engineered to trip the receivables/OCF/Beneish flags, a clean blue chip where nothing fires (the honest negative case), and a row-per-period layout.

![DuPont driver attribution](docs/assets/screenshot-dupont.png)

All screenshots come from the machine visual-integrity audit (4 viewports × 6 states, 24/24 runs passing — see `qa/visual-integrity.json`).

## Quick start

```powershell
git clone https://github.com/fanqing203/statement-sift.git
cd statement-sift
python server.py
# open http://127.0.0.1:8162 and click a bundled sample
```

Requires Python 3.8+. No pip installs — the backend is standard library only.

## Example input / output

Input — a broker-style export, mess included:

```csv
单位：万元
科目,2023,2024
营业收入,"120,000",1.5亿
归母净利润,(1200),22000
```

Output (from the decision record):

```markdown
- ROE 2024: 24.0% ˢ [estimated — avg equity; gross profit was imputed from revenue−COGS]
- DuPont Δ ROE +1.7pp: asset_turnover +2.1pp, net_margin −0.9pp, equity_multiplier +0.5pp
- ⚑ receivables_vs_revenue (high severity, high confidence) — receivables +81.8% vs
  revenue +25.0%; counterfactual: flag clears if receivables growth falls to 35.0%
- ⚑ beneish — M = −1.53 (above −1.78); TATA flips the score at 0.0168
- Appendix: 47 cleaning actions logged (unit-hint ×1, parens-negative ×1, imputed ×8, …)
```

## Use cases

- **Retail investors** — screen a company's statements on your own machine before trusting anyone's summary.
- **Finance students** — every ratio shows its formula and inputs; DuPont attribution makes the drivers concrete.
- **Analysts with CN exports** — 万/亿 normalization and bilingual field mapping are first-class, not an afterthought.
- **Skeptics** — the counterfactual on every flag turns "red flag!" into a checkable claim.

## How it works

```mermaid
flowchart LR
  A[statement CSV/TSV/JSON] --> B[M1 Ingest\norientation + mapping]
  B --> C[M2 Cleaner\nunits + formats + log]
  C --> D[M3 Ratio ledger\nprovenance stamps]
  C --> E[M4 DuPont\ndriver attribution]
  C --> F[M5 Trends\nCAGR + common size]
  C --> G[M6 Red flags\nAAII + Beneish + counterfactuals]
  D --> H[Decision record\ncleaning appendix, md + html]
  E --> H
  F --> H
  G --> H
  G -.optional, your key.-> I[BYOK AI\ninterpretation + flag walkthrough]
  I --> H
```

The backend is `http.server` + pure-Python domain modules; the frontend is vanilla JS served from `web/`. The AI gateway (`provider.py`) forwards your key per-request to the provider you chose and never stores or logs it.

## Project structure

```
server.py            # local HTTP server, routes, AI job manager
provider.py          # BYOK gateway: presets + custom endpoint + mock
domain/
  model.py           # canonical fields, periods, provenance statuses
  ingest.py          # bilingual header mapping, orientation detection
  clean.py           # forensic cleaner with the full action log
  ratios.py          # cited ratio ledger with worst-input provenance
  dupont.py          # 3/5-step DuPont + exact pp attribution
  trends.py          # YoY, interval-correct CAGR, common size
  redflags.py        # AAII rules + full Beneish + counterfactuals
  industry.py        # Industry priors (prepaid-membership card)
  scoring_model.py   # Attention-score model (weights in scoring_model.json)
  scoring_model.json # Model config v1.0.0
  tax_rules.py       # 2026 tax rules lookup + consistency checks
  level.py           # L0–L3 data-richness tiers
  ai.py              # grounded interpretation + per-flag walkthrough
  brief.py           # decision record with cleaning appendix
fixtures/            # 9 synthetic statements incl. edge cases (committed)
data/
  tax-rules-2026.json# 2026 enterprise tax rule library
tests/               # 80 unit + API tests incl. hand-computed Beneish check
web/                 # frontend (forensic-ledger design system)
```

## Roadmap

- XLSX import (openpyxl optional dependency, off by default)
- Multi-company peer comparison view
- Piotroski F-Score alongside Beneish
- Optional local model narration via Ollama-compatible endpoints

## Limitations

- The cleaner maps the fields it recognizes and shows the rest as unmapped — it never guesses a column meaning silently; use the re-mapping UI for unusual headers.
- Beneish and the AAII-style rules are screens calibrated on US annual data; they are evidence to investigate, not verdicts.
- Quarterly data is parsed but flags and CAGR are most meaningful on annual periods.
- Chinese quarterly filings are cumulative: `06-30` is H1 year-to-date and `09-30` is 9-month year-to-date. Growth rates, CAGR and turnover days treat every period as an independent single period, so they overstate period-over-period moves on cumulative data (read them as changes in the cumulative total, not single-quarter growth). Import annual data when in doubt — the cleaner emits an explicit warning when Q2/Q3 periods are present.
- Bundled fixtures are synthetic (演示用合成数据); they demonstrate the machinery, not any real company.
- Nothing in this tool is investment advice.

## License

MIT — see [LICENSE](LICENSE).
