# -*- coding: utf-8 -*-
"""Cross-statement tie-out (三表勾稽校验).

Small-business statements are most often fabricated by quietly breaking the
arithmetic that links the statements: assets that do not equal liabilities
plus equity, net income that does not bridge from pretax income, cash that
does not roll from the three cash-flow sections. This module checks those
identities and — crucially — never dresses a missing input up as a pass or a
failure: absent data or an imputed (identity-derived) cell yields REVIEW.

Four-state contract:
    pass   — computed and inside tolerance
    fail   — computed and outside tolerance
    review — missing data, zero denominator, or an imputed input; not a verdict
    skip   — this period/level does not apply (e.g. a roll with one period)

The imputed rule is the heart of it: `clean.py` derives equity from
total_assets - total_liabilities (and vice versa), which makes the balance
identity balance by construction. If any consumed cell was imputed, the check
can never report pass or fail — only review, with an explicit note that unit
consistency cannot be verified.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .model import FIELDS, StatementTable

CHECK_PASS = "pass"
CHECK_FAIL = "fail"
CHECK_REVIEW = "review"
CHECK_SKIP = "skip"

IMPUTED_NOTE = "该侧数据由恒等式补全，单位一致性无法验证，请人工核对"

# Defaults. cfg may override the numeric ones (see _setting).
BALANCE_TOLERANCE = 0.005        # |assets - (liabilities + equity)| / assets
BRIDGE_TOLERANCE = 0.01          # income-tax bridge, denominator max(|pretax|, 1)
ROLL_TOLERANCE = 0.01            # retained-earnings roll, denominator assets
CASHFLOW_TOLERANCE = 0.01        # cash bridge, denominator assets
STATUTORY_TAX_RATE = 0.25        # 25% enterprise income tax (China baseline)
TAX_RATE_CEILING_MULT = 2.0      # tax payable / pretax income must be <= 2x rate
INTEREST_RATE_FLOOR = 0.005      # 0.5%
INTEREST_RATE_CEILING = 0.30     # 30%
INVENTORY_TO_COGS_MAX = 3.0      # inventory should not dwarf one year of COGS

# Canonical model has no dedicated fields for these; try the plausible names
# so a caller that supplies them (or a future ingest mapping) just works.
_TAX_PAYABLE_FIELDS = ("tax_payable", "taxes_payable")
_RETAINED_FIELDS = ("retained_earnings", "undistributed_profit")
_DIVIDEND_FIELDS = ("dividends", "dividends_paid", "dividend")
_NET_CASH_CHANGE_FIELDS = ("net_cash_change", "cash_change", "net_increase_cash")
_ICF_FIELDS = ("icf", "investing_cash_flow", "cashflow_investing")
_CFF_FIELDS = ("cff", "financing_cash_flow", "cashflow_financing")

# Display names for the auxiliary fields the canonical model does not carry.
_EXTRA_ZH = {
    "tax_payable": "应交税费",
    "retained_earnings": "未分配利润",
    "dividends": "分红",
    "net_cash_change": "现金净增加额",
    "icf": "投资活动现金流净额",
    "cff": "筹资活动现金流净额",
}


def _zh(fieldname: str) -> str:
    if fieldname in FIELDS:
        return FIELDS[fieldname]["zh"]
    return _EXTRA_ZH.get(fieldname, fieldname)


def _setting(cfg: Optional[Dict[str, Any]], key: str, default: float) -> float:
    """Read an optional numeric override without trusting its type."""
    if not cfg or key not in cfg:
        return default
    try:
        value = float(cfg[key])
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


class _Context:
    """Table + clean report + config, with provenance lookup in one place."""

    def __init__(self, table: StatementTable, clean_report: Any,
                 cfg: Optional[Dict[str, Any]]):
        self.table = table
        self.cfg = cfg or {}
        self.labels = table.period_labels
        self._report_imputed = _report_imputed_cells(clean_report)

    def status(self, fieldname: str, period: str) -> str:
        status = self.table.cell_status(fieldname, period)
        if status == "missing" and (fieldname, period) in self._report_imputed:
            # Defensive: the clean report is the audit trail of truth even if
            # a caller built the table without carrying cell statuses.
            return "imputed"
        return status

    def pick(self, names: Sequence[str], period: str
             ) -> Tuple[Optional[str], Optional[float]]:
        """First alias present in this period; (fieldname or None, value)."""
        for name in names:
            value = self.table.get(name, period)
            if value is not None:
                return name, value
        return (names[0] if names else None), None


def _report_imputed_cells(clean_report: Any) -> set:
    """{(field, period)} marked imputed in a CleanReport (object or dict)."""
    cells = set()
    if clean_report is None:
        return cells
    actions = (clean_report.get("actions")
               if isinstance(clean_report, dict)
               else getattr(clean_report, "actions", None)) or []
    for action in actions:
        if isinstance(action, dict):
            kind, field, period = (action.get("kind"), action.get("field"),
                                   action.get("period"))
        else:
            kind, field, period = (getattr(action, "kind", None),
                                   getattr(action, "field", None),
                                   getattr(action, "period", None))
        if kind == "imputed" and field and period:
            cells.add((field, period))
    return cells


# --------------------------------------------------------------- result rows
def _row(check_id: str, label: str, period: str, status: str, detail: str,
         delta: Optional[float] = None, relative: Optional[float] = None,
         tolerance: Optional[float] = None,
         imputed_involved: bool = False) -> Dict[str, Any]:
    return {"id": check_id, "label": label, "period": period,
            "status": status, "delta": delta, "relative": relative,
            "tolerance": tolerance, "detail": detail,
            "imputed_involved": imputed_involved}


def _finish(ctx: _Context, check_id: str, label: str, period: str,
            status: str, detail: str,
            consumed: Sequence[Tuple[str, str]],
            delta: Optional[float] = None, relative: Optional[float] = None,
            tolerance: Optional[float] = None) -> Dict[str, Any]:
    """Apply the imputed cap: an imputed input can only ever yield review."""
    imputed = [fieldname for fieldname, p in consumed
               if ctx.status(fieldname, p) == "imputed"]
    if imputed and status in (CHECK_PASS, CHECK_FAIL):
        status = CHECK_REVIEW
        detail = IMPUTED_NOTE + "（原计算：" + detail + "）"
    return _row(check_id, label, period, status, detail, delta, relative,
                tolerance, bool(imputed))


def _missing_review(check_id: str, label: str, period: str,
                    missing: Sequence[str]) -> Dict[str, Any]:
    seen: List[str] = []
    for fieldname in missing:
        if fieldname not in seen:
            seen.append(fieldname)
    names = "、".join(_zh(f) for f in seen)
    return _row(check_id, label, period, CHECK_REVIEW,
                "缺 %s 字段，无法校验" % names)


def _fmt_amount(value: float) -> str:
    return "{:,.2f}".format(value)


# ------------------------------------------------------------------- checks
def _balance_identity(ctx: _Context, tol: float) -> List[Dict[str, Any]]:
    check_id, label = "balance_identity", "资产 = 负债 + 所有者权益"
    out = []
    for period in ctx.labels:
        ta = ctx.table.get("total_assets", period)
        tl = ctx.table.get("total_liabilities", period)
        eq = ctx.table.get("equity", period)
        missing = [f for f, v in (("total_assets", ta),
                                  ("total_liabilities", tl),
                                  ("equity", eq)) if v is None]
        if missing:
            out.append(_missing_review(check_id, label, period, missing))
            continue
        if abs(ta) < 1e-9:
            out.append(_row(check_id, label, period, CHECK_REVIEW,
                            "分母为 0（资产总计为 0）"))
            continue
        diff = ta - (tl + eq)
        relative = abs(diff) / abs(ta)
        status = CHECK_PASS if relative <= tol else CHECK_FAIL
        detail = ("资产 %s vs 负债+权益 %s，差异 %s（%.2f%%），容差 %.2f%%"
                  % (_fmt_amount(ta), _fmt_amount(tl + eq), _fmt_amount(diff),
                     relative * 100.0, tol * 100.0))
        out.append(_finish(ctx, check_id, label, period, status, detail,
                           (("total_assets", period),
                            ("total_liabilities", period),
                            ("equity", period)),
                           delta=abs(diff), relative=relative, tolerance=tol))
    return out


def _income_bridge(ctx: _Context, tol: float) -> List[Dict[str, Any]]:
    check_id, label = "income_bridge", "净利润 = 利润总额 − 所得税"
    out = []
    for period in ctx.labels:
        pretax = ctx.table.get("pretax_income", period)
        if pretax is None:
            out.append(_missing_review(check_id, label, period,
                                       ("pretax_income",)))
            continue
        net = ctx.table.get("net_income", period)
        tax = ctx.table.get("tax_expense", period)
        missing = [f for f, v in (("net_income", net),
                                  ("tax_expense", tax)) if v is None]
        if missing:
            out.append(_missing_review(check_id, label, period, missing))
            continue
        denom = max(abs(pretax), 1.0)
        diff = net - (pretax - tax)
        relative = abs(diff) / denom
        status = CHECK_PASS if relative <= tol else CHECK_FAIL
        detail = ("净利润 %s vs 利润总额−所得税 %s，差异 %s（%.2f%%），容差 %.2f%%"
                  % (_fmt_amount(net), _fmt_amount(pretax - tax),
                     _fmt_amount(diff), relative * 100.0, tol * 100.0))
        out.append(_finish(ctx, check_id, label, period, status, detail,
                           (("net_income", period), ("pretax_income", period),
                            ("tax_expense", period)),
                           delta=abs(diff), relative=relative, tolerance=tol))
    return out


def _retained_earnings_roll(ctx: _Context, tol: float) -> List[Dict[str, Any]]:
    check_id = "retained_earnings_roll"
    label = "期末未分配利润 = 期初 + 净利润 − 分红"
    if len(ctx.labels) < 2:
        return [_row(check_id, label, ctx.labels[-1] if ctx.labels else "",
                     CHECK_SKIP, "仅一期数据，滚动校验不适用")]
    out = []
    for prev, period in zip(ctx.labels, ctx.labels[1:]):
        re_field, close = ctx.pick(_RETAINED_FIELDS, period)
        _, opening = ctx.pick(_RETAINED_FIELDS, prev)
        net = ctx.table.get("net_income", period)
        div_field, dividends = ctx.pick(_DIVIDEND_FIELDS, period)
        assets = ctx.table.get("total_assets", period)
        missing = []
        if close is None:
            missing.append(re_field)
        if opening is None:
            missing.append(re_field)
        if net is None:
            missing.append("net_income")
        if dividends is None:
            missing.append(div_field)
        if assets is None:
            missing.append("total_assets")
        if missing:
            out.append(_missing_review(check_id, label, period, missing))
            continue
        if abs(assets) < 1e-9:
            out.append(_row(check_id, label, period, CHECK_REVIEW,
                            "分母为 0（资产总计为 0）"))
            continue
        expected = opening + net - dividends
        diff = close - expected
        relative = abs(diff) / abs(assets)
        status = CHECK_PASS if relative <= tol else CHECK_FAIL
        detail = ("期末 %s vs 期初+净利润−分红 %s，差异 %s（%.2f%% 资产），容差 %.2f%%"
                  % (_fmt_amount(close), _fmt_amount(expected),
                     _fmt_amount(diff), relative * 100.0, tol * 100.0))
        out.append(_finish(ctx, check_id, label, period, status, detail,
                           ((re_field, period), (re_field, prev),
                            ("net_income", period), (div_field, period),
                            ("total_assets", period)),
                           delta=abs(diff), relative=relative, tolerance=tol))
    return out


def _cashflow_bridge(ctx: _Context, tol: float) -> List[Dict[str, Any]]:
    check_id = "cashflow_bridge"
    label = "现金净增加 = 经营 + 投资 + 筹资"
    out = []
    for period in ctx.labels:
        change_field, change = ctx.pick(_NET_CASH_CHANGE_FIELDS, period)
        ocf = ctx.table.get("ocf", period)
        icf_field, icf = ctx.pick(_ICF_FIELDS, period)
        cff_field, cff = ctx.pick(_CFF_FIELDS, period)
        assets = ctx.table.get("total_assets", period)
        missing = []
        if change is None:
            missing.append(change_field)
        if ocf is None:
            missing.append("ocf")
        if icf is None:
            missing.append(icf_field)
        if cff is None:
            missing.append(cff_field)
        if assets is None:
            missing.append("total_assets")
        if missing:
            out.append(_missing_review(check_id, label, period, missing))
            continue
        if abs(assets) < 1e-9:
            out.append(_row(check_id, label, period, CHECK_REVIEW,
                            "分母为 0（资产总计为 0）"))
            continue
        parts = ocf + icf + cff
        diff = change - parts
        relative = abs(diff) / abs(assets)
        status = CHECK_PASS if relative <= tol else CHECK_FAIL
        detail = ("现金净增加 %s vs 三大现金流合计 %s，差异 %s（%.2f%% 资产），"
                  "容差 %.2f%%"
                  % (_fmt_amount(change), _fmt_amount(parts),
                     _fmt_amount(diff), relative * 100.0, tol * 100.0))
        out.append(_finish(ctx, check_id, label, period, status, detail,
                           ((change_field, period), ("ocf", period),
                            (icf_field, period), (cff_field, period),
                            ("total_assets", period)),
                           delta=abs(diff), relative=relative, tolerance=tol))
    return out


def _tax_plausibility(ctx: _Context, statutory: float) -> List[Dict[str, Any]]:
    check_id, label = "tax_plausibility", "应交税费 ÷ 利润总额 反推税率"
    ceiling = statutory * TAX_RATE_CEILING_MULT
    out = []
    for period in ctx.labels:
        tax_field, payable = ctx.pick(_TAX_PAYABLE_FIELDS, period)
        pretax = ctx.table.get("pretax_income", period)
        missing = [f for f, v in ((tax_field, payable),
                                  ("pretax_income", pretax)) if v is None]
        if missing:
            out.append(_missing_review(check_id, label, period, missing))
            continue
        if abs(pretax) < 1e-9:
            out.append(_row(check_id, label, period, CHECK_REVIEW,
                            "分母为 0（利润总额为 0）"))
            continue
        ratio = payable / pretax
        ok = 0.0 <= ratio <= ceiling
        status = CHECK_PASS if ok else CHECK_FAIL
        detail = ("应交税费 ÷ 利润总额 = %.2f%%，%s [0%%, %.0f%%] 区间"
                  % (ratio * 100.0, "落在" if ok else "超出", ceiling * 100.0))
        out.append(_finish(ctx, check_id, label, period, status, detail,
                           ((tax_field, period), ("pretax_income", period)),
                           relative=ratio))
    return out


def _interest_plausibility(ctx: _Context) -> List[Dict[str, Any]]:
    check_id, label = "interest_plausibility", "财务费用 ÷ 有息负债 反推利率"
    out = []
    for period in ctx.labels:
        finance = ctx.table.get("finance_expense", period)
        st = ctx.table.get("short_term_debt", period)
        lt = ctx.table.get("long_term_debt", period)
        debt = (st or 0.0) + (lt or 0.0)
        missing = []
        if finance is None:
            missing.append("finance_expense")
        if st is None and lt is None:
            missing.extend(("short_term_debt", "long_term_debt"))
        if missing:
            out.append(_missing_review(check_id, label, period, missing))
            continue
        if abs(debt) < 1e-9:
            out.append(_row(check_id, label, period, CHECK_REVIEW,
                            "分母为 0（无有息负债）"))
            continue
        if finance < 0:
            out.append(_row(check_id, label, period, CHECK_REVIEW,
                            "财务费用为负（利息收入大于利息支出），"
                            "无法反推借款利率"))
            continue
        rate = finance / debt
        ok = INTEREST_RATE_FLOOR <= rate <= INTEREST_RATE_CEILING
        status = CHECK_PASS if ok else CHECK_FAIL
        detail = ("财务费用 %s ÷ 有息负债 %s = %.2f%%，%s [0.5%%, 30%%] 区间"
                  % (_fmt_amount(finance), _fmt_amount(debt), rate * 100.0,
                     "落在" if ok else "超出"))
        consumed = [("finance_expense", period)]
        if st is not None:
            consumed.append(("short_term_debt", period))
        if lt is not None:
            consumed.append(("long_term_debt", period))
        out.append(_finish(ctx, check_id, label, period, status, detail,
                           consumed, relative=rate))
    return out


def _inventory_scale(ctx: _Context) -> List[Dict[str, Any]]:
    check_id, label = "inventory_scale", "存货 ÷ 营业成本 量级"
    out = []
    for period in ctx.labels:
        inventory = ctx.table.get("inventory", period)
        cogs = ctx.table.get("cogs", period)
        missing = [f for f, v in (("inventory", inventory),
                                  ("cogs", cogs)) if v is None]
        if missing:
            out.append(_missing_review(check_id, label, period, missing))
            continue
        if cogs <= 0:
            out.append(_row(check_id, label, period, CHECK_REVIEW,
                            "分母 ≤ 0（营业成本），无法计算存货量级"))
            continue
        ratio = inventory / cogs
        ok = 0.0 <= ratio <= INVENTORY_TO_COGS_MAX
        status = CHECK_PASS if ok else CHECK_FAIL
        detail = ("存货 ÷ 营业成本 = %.2f 倍，%s [0, %.0f] 区间"
                  % (ratio, "落在" if ok else "超出", INVENTORY_TO_COGS_MAX))
        out.append(_finish(ctx, check_id, label, period, status, detail,
                           (("inventory", period), ("cogs", period)),
                           relative=ratio))
    return out


# --------------------------------------------------------------------- main
def run_crosschecks(table: StatementTable, clean_report: Any,
                    cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Run every applicable tie-out on one table. See module docstring for
    the four-state contract; summary and verdict follow the spec."""
    ctx = _Context(table, clean_report, cfg)
    checks: List[Dict[str, Any]] = []
    if ctx.labels:
        checks.extend(_balance_identity(
            ctx, _setting(cfg, "balance_tolerance", BALANCE_TOLERANCE)))
        checks.extend(_income_bridge(
            ctx, _setting(cfg, "bridge_tolerance", BRIDGE_TOLERANCE)))
        checks.extend(_retained_earnings_roll(
            ctx, _setting(cfg, "roll_tolerance", ROLL_TOLERANCE)))
        checks.extend(_cashflow_bridge(
            ctx, _setting(cfg, "cashflow_tolerance", CASHFLOW_TOLERANCE)))
        checks.extend(_tax_plausibility(
            ctx, _setting(cfg, "statutory_tax_rate", STATUTORY_TAX_RATE)))
        checks.extend(_interest_plausibility(ctx))
        checks.extend(_inventory_scale(ctx))
    result = {"checks": checks, "summary": _summary(checks)}
    result.update(_verdict(checks))
    return result


def _summary(checks: Sequence[Dict[str, Any]]) -> Dict[str, int]:
    summary = {CHECK_PASS: 0, CHECK_FAIL: 0, CHECK_REVIEW: 0, CHECK_SKIP: 0}
    for check in checks:
        summary[check["status"]] = summary.get(check["status"], 0) + 1
    return summary


def _verdict(checks: Sequence[Dict[str, Any]]) -> Dict[str, str]:
    fails = sum(1 for c in checks if c["status"] == CHECK_FAIL)
    reviews = sum(1 for c in checks if c["status"] == CHECK_REVIEW)
    evaluated = sum(1 for c in checks
                    if c["status"] in (CHECK_PASS, CHECK_FAIL, CHECK_REVIEW))
    if fails:
        return {"verdict": "attention",
                "verdict_reason": "发现 %d 项勾稽不平" % fails}
    if evaluated == 0:
        return {"verdict": "insufficient",
                "verdict_reason": "没有可执行的勾稽校验项，结论不可靠"}
    if reviews > evaluated / 2.0:
        return {"verdict": "insufficient",
                "verdict_reason": "%d 项因数据缺失或补全无法判定，结论不可靠"
                                  % reviews}
    return {"verdict": "pass", "verdict_reason": "全部可校验项通过"}
