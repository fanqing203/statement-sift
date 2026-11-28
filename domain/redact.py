# -*- coding: utf-8 -*-
"""Confidentiality layer: strip identifying information before any deliverable.

Iron rule: analytical reports must never carry the subject's name, document
numbers, firm names, account numbers or phone numbers. Amounts and account
labels are kept — they are the evidence, not the identity.

This module is deliberately generic (no hard-coded company names) so it works
for every client. Apply it to EVERY output channel: HTML, Markdown, JSON.
"""
from __future__ import annotations

import re
from typing import List, Tuple

# (compiled pattern, replacement) — order matters: longer / more specific first
RULES: List[Tuple[re.Pattern, str]] = [
    # 统一社会信用代码 / 纳税人识别号（18 位字母数字）
    (re.compile(r"(?<![0-9A-Z])[0-9A-HJ-NPQRTUWXY]{18}(?![0-9A-Z])"), "〔信用代码已脱敏〕"),
    # 审计报告 / 验资 / 评估文号：XX审字〔2026〕第 021211 号
    (re.compile(r"[\u4e00-\u9fa5]{1,12}(?:审字|验字|评报字|专审字|会审字|专字|函字)"
                r"\s*[〔（(]?\s*\d{4}\s*[〕）)]?\s*第?\s*\d{2,8}\s*号"), "〔报告文号已脱敏〕"),
    # 报告编码（如 鲁264CP2VC7W），仅在"编码/编号"上下文命中，避免误伤金额
    (re.compile(r"(报告编码|报告编号|防伪编码|备案号)\s*[：:是为]?\s*[A-Za-z0-9\u4e00-\u9fa5]{6,20}"),
     r"\1：〔已脱敏〕"),
    # 会计师事务所全称（含分所）
    (re.compile(r"[\u4e00-\u9fa5]{2,16}会计师事务所(?:\s*（特殊普通合伙）|\s*\(特殊普通合伙\))?"
                r"(?:\s*[\u4e00-\u9fa5]{2,10}分所)?"), "某会计师事务所"),
    # 注册会计师签章人名
    (re.compile(r"(注册会计师|签字注册会计师|中国注册会计师)\s*[：:]?\s*"
                r"[\u4e00-\u9fa5]{2,4}(?:\s+[\u4e00-\u9fa5]{2,4}){0,3}"),
     r"\1：〔已脱敏〕"),
    # 企业全称：XX股份有限公司 / XX有限责任公司 / XX有限公司 / XX集团
    (re.compile(r"[\u4e00-\u9fa5Ａ-Ｚ]{2,24}(?:股份有限公司|有限责任公司|有限公司|集团公司|控股集团)"),
     "某企业"),
    # 手机号 / 座机
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "〔电话已脱敏〕"),
    (re.compile(r"(?<!\d)0\d{2,3}-?\d{7,8}(?!\d)"), "〔电话已脱敏〕"),
    # 银行账号（16–19 位纯数字）
    (re.compile(r"(?<!\d)\d{16,19}(?!\d)"), "〔账号已脱敏〕"),
]


def redact_text(text: str) -> str:
    """Remove identifying information from a deliverable string."""
    if not text:
        return text
    out = str(text)
    for pattern, repl in RULES:
        out = pattern.sub(repl, out)
    return out


def redact_obj(obj):
    """Recursively redact strings inside dict/list without breaking JSON syntax."""
    if isinstance(obj, str):
        return redact_text(obj)
    if isinstance(obj, dict):
        return {k: redact_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_obj(v) for v in obj]
    return obj


def redact_label(label: str) -> str:
    """Sanitize a source label (often derived from a file name)."""
    return redact_text(label or "报表数据（来源已脱敏）")


NEUTRAL_LABEL = "报表数据（来源已脱敏）"
