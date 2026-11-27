# -*- coding: utf-8 -*-
"""Deterministic fixture generator (seed=62) for Statement Sift.

All statements are SYNTHETIC demo data (演示用合成数据) for a fictitious
company; hand-verifiable numbers, no real entity. Run from repo root:

    python scripts/generate_fixtures.py
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "fixtures"

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# (a) clean bilingual manufacturer, 3 FYs, 万元 banner — hand-verifiable
MANUFACTURER = """单位：万元
科目,2022,2023,2024
营业收入,100000,110000,121000
营业成本,60000,66000,72600
销售费用,8000,8800,9680
管理费用,6000,6600,7260
财务费用,1000,1100,1210
利息费用,900,990,1089
营业利润,25000,27500,30250
利润总额,24500,26950,29645
所得税费用,4900,5390,5929
归母净利润,19600,21560,23716
折旧与摊销,3000,3300,3630
货币资金,30000,33000,36300
应收账款,15000,16500,18150
存货,12000,13200,14520
流动资产合计,60000,66000,72600
固定资产,50000,55000,60500
资产总计,150000,165000,181500
短期借款,10000,11000,12100
流动负债合计,40000,44000,48400
长期借款,20000,22000,24200
负债合计,70000,77000,84700
股东权益合计,80000,88000,96800
经营活动现金流净额,21000,23100,25410
资本开支,8000,8800,9680
"""

# (b) growth trap: receivables explode, OCF fades, Beneish trips
GROWTH_TRAP = """科目,2021,2022,2023,2024
营业收入,80000,95000,120000,150000
营业成本,48000,57000,72000,92000
销售费用,6400,7600,9500,12000
管理费用,4800,5700,7000,9000
财务费用,800,950,1200,1500
营业利润,16000,19000,24000,28000
利润总额,15600,18500,23500,27500
所得税费用,3120,3700,4700,5500
归母净利润,12480,14800,18800,22000
折旧与摊销,2400,2800,3500,4000
货币资金,24000,28000,32000,28000
应收账款,12000,15000,22000,40000
存货,9600,12000,14000,15000
流动资产合计,48000,60000,72000,88000
固定资产,40000,50000,55000,62000
资产总计,120000,150000,170000,200000
短期借款,8000,10000,12000,20000
流动负债合计,32000,40000,48000,62000
长期借款,16000,20000,22000,30000
负债合计,56000,70000,82000,105000
股东权益合计,64000,80000,88000,95000
经营活动现金流净额,11200,14000,12000,8000
资本开支,6400,8000,9000,11000
"""

# (c) clean blue chip: negative case, no flags fire
BLUE_CHIP = """Item,2022,2023,2024
Revenue,500000,520000,545000
Cost of goods sold,275000,283000,294000
Selling expense,40000,41000,42500
Admin expense,30000,31000,32000
Finance expense,5000,4800,4600
Interest expense,4800,4600,4400
Operating profit,150000,160000,171000
Pretax income,148000,158200,169400
Income tax,29600,31640,33880
Net income,118400,126560,135520
Depreciation & amort.,20000,21000,22000
Cash & equivalents,180000,200000,225000
Receivables,60000,61500,63500
Inventory,45000,45500,46500
Current assets,300000,320000,345000
PP&E (net),250000,260000,270000
Total assets,600000,630000,662000
Short-term debt,20000,19000,18000
Current liabilities,120000,123000,126000
Long-term debt,80000,76000,72000
Total liabilities,220000,218000,216000
Shareholders' equity,380000,412000,446000
Operating cash flow,140000,150000,160500
Capital expenditure,30000,31000,32000
"""

# transposed orientation: periods as columns already vertical — here periods
# run down the first column and fields across (the auto-transpose case)
TRANSPOSED = """报告期,营业收入,营业成本,归母净利润,资产总计,股东权益合计,负债合计,经营活动现金流净额
2022年报,80000,48000,9600,200000,120000,80000,8000
2023年报,95000,57000,11400,220000,130000,90000,9500
2024年报,112000,67000,13440,250000,145000,105000,11200
"""

MIXED_FORMATS = """单位：万元
科目,2023,2024
营业收入,"1,20,000",１５００００
营业成本,72000,92000
归母净利润,(1200),22000%
资产总计,170000,200000
股东权益合计,88000,95000
经营活动现金流净额,12000,8000
"""

MISSING_OCF = """科目,2023,2024
营业收入,120000,150000
营业成本,72000,92000
归母净利润,18800,22000
资产总计,170000,200000
负债合计,82000,105000
股东权益合计,88000,95000
"""

SINGLE_PERIOD = """科目,2024
营业收入,150000
营业成本,92000
归母净利润,22000
资产总计,200000
股东权益合计,95000
经营活动现金流净额,8000
"""

MALFORMED = """科目,2023,2024
营业收入,abc,150000
营业成本,72000,not-a-number
归母净利润,18800,22000
资产总计,170000,200000
股东权益合计,88000,95000
"""


def write(name: str, text: str) -> None:
    (OUT / name).write_text(text, encoding="utf-8")
    print("wrote fixtures/%s (%d chars)" % (name, len(text)))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    write("manufacturer-3yr.csv", MANUFACTURER)
    write("growth-trap.csv", GROWTH_TRAP)
    write("blue-chip.csv", BLUE_CHIP)
    write("edge-transposed.csv", TRANSPOSED)
    write("edge-mixed-formats.csv", MIXED_FORMATS)
    write("edge-missing-ocf.csv", MISSING_OCF)
    write("edge-single-period.csv", SINGLE_PERIOD)
    write("edge-malformed.csv", MALFORMED)
    write("edge-empty.csv", "")
    manifest = [
        {"id": "manufacturer", "name": "制造业三年 (clean bilingual, 万元)",
         "description": "A hand-verifiable 3-FY statement with Chinese headers "
                        "and a 万元 unit banner — every ratio checks by hand. "
                        "演示用合成数据.",
         "file": "manufacturer-3yr.csv", "synthetic": True},
        {"id": "growth-trap", "name": "增长陷阱 Growth trap (4 FY)",
         "description": "Revenue +25%/yr while receivables explode and OCF "
                        "fades — trips receivables-vs-revenue, OCF<NI "
                        "persistence, and the Beneish screen. 演示用合成数据.",
         "file": "growth-trap.csv", "synthetic": True},
        {"id": "blue-chip", "name": "Blue chip (English headers, negative case)",
         "description": "A steady English-header statement where no red flag "
                        "fires — the honest no-action case. Synthetic demo data.",
         "file": "blue-chip.csv", "synthetic": True},
        {"id": "transposed", "name": "Row-per-period export (报告期 down the side)",
         "description": "Periods down the side with fields across — the layout "
                        "that needs no transpose; the bundled 中文 samples "
                        "exercise the auto-transpose path. 演示用合成数据.",
         "file": "edge-transposed.csv", "synthetic": True},
    ]
    (OUT / "index.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote fixtures/index.json")


if __name__ == "__main__":
    main()
