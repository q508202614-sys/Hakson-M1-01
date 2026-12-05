"""Import the supplied D01 layout and archive the untouched workbook."""
import argparse
import hashlib
import io
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from .database import _write, initialize
from .repositories import _add_inquiry, _audit, _d01_rule_set, _json, _save_property

HEADERS = (
    ("房源编号", "楼宇位置", "面积 (㎡)", "规划工位", "空间类型", "月租参考区间 (元/月)", "推荐产业定位"),
    ("线索编号", "来源渠道", "客户咨询原文（需求短文本）", "数据标注与考点提示"),
    ("规则维度", "规则内容与计算标准", "AI 判定逻辑与风控要求"),
)
RULE_NAMES = (
    "基准报价口径", "长期租赁折扣", "可挂载扶持权益", "转人工审批红线", "信息缺失待确认", "商业机密保护",
)
BENEFITS = {
    "工位补贴（每工位100元/月）": ("工位补贴", "100", "元/工位/月"),
    "免费会议室时长（每月10小时）": ("免费会议室时长", "10", "小时/月"),
    "高企政策代办": ("高企政策代办", None, None),
    "产业资源对接": ("产业资源对接", None, None),
}


def _parse(binary):
    sheets = pd.read_excel(io.BytesIO(binary), sheet_name=None, header=None,
                           engine="openpyxl", dtype=object, keep_default_na=False)
    inventory = {name: {"rows": len(frame), "columns": frame.shape[1]} for name, frame in sheets.items()}
    if set(sheets) != {"Sheet1"}:
        raise ValueError(f"Unreviewed D01 sheets: {list(sheets)}")
    rows = list(sheets["Sheet1"].itertuples(index=False, name=None))
    if not rows or not str(rows[0][0]).startswith("D01 ·"):
        raise ValueError("Missing D01 title")
    sections = []
    header = None
    checklist = None
    for number, row in enumerate(rows, 1):
        first, *rest = row
        if all(value == "" for value in row):
            continue
        if header is None and len(sections) < len(HEADERS):
            candidate = HEADERS[len(sections)]
            if tuple(row[:len(candidate)]) == candidate and not any(row[len(candidate):]):
                header = candidate
                sections.append([])
                continue
        if isinstance(first, str) and not any(rest):
            if first.startswith("【表 ") or first.startswith("对应任务卡：") or number == 1:
                header = None
                continue
            if first.startswith("验收自查清单："):
                checklist = number
                header = None
                continue
        if header is None or any(row[len(header):]) or any(value == "" for value in row[:len(header)]):
            raise ValueError(f"Unmapped or incomplete row: Sheet1!{number}")
        sections[-1].append((number, row[:len(header)]))
    if len(sections) != 3 or any(not section for section in sections) or checklist is None:
        raise ValueError("Missing D01 section")
    return inventory, sections, checklist


def import_workbook(workbook, database):
    workbook = Path(workbook)
    binary = workbook.read_bytes()
    digest = hashlib.sha256(binary).hexdigest()
    sheets, (properties, inquiries, rules), checklist = _parse(binary)
    if tuple(row[0] for _, row in rules) != RULE_NAMES:
        raise ValueError("Unreviewed rule names or order")
    _d01_rule_set({fields[0]: fields[1] for _, fields in rules})
    benefit_text = rules[2][1][1].rstrip("。").split("、")
    if set(benefit_text) != set(BENEFITS) or len(benefit_text) != len(BENEFITS):
        raise ValueError("Unreviewed benefit values")
    now = datetime.now(timezone.utc).isoformat()
    report = {
        "file": workbook.name, "sha256": digest, "data_classification": "脱敏模拟数据",
        "sheets": sheets, "task_card_expected_property_count": 12,
        "workbook_actual_property_count": len(properties), "count_mismatch": len(properties) != 12,
        "inquiries": len(inquiries), "rules": len(rules), "benefits": len(benefit_text),
        "duplicates": {}, "checklist_row": checklist, "already_imported": False,
        "headers": HEADERS,
        "unmapped": ["客户身份", "结构化需求", "交通距离", "停车位", "会议室位置", "装修状况", "可租日期", "自主调价授权"],
        "source_rows": {
            "properties": [number for number, _ in properties],
            "inquiries": [number for number, _ in inquiries],
            "rules": [number for number, _ in rules],
        },
    }
    initialize(database)
    with _write(database) as db:
        existing = db.execute("SELECT report FROM import_batches WHERE sha256=?", (digest,)).fetchone()
        if existing:
            return {**json.loads(existing["report"]), "already_imported": True}
        db.execute("INSERT INTO import_batches VALUES (?,?,?,?)", (digest, workbook.name, binary, "{}"))
        for number, (code, location, area, desks, space, rent, industry) in properties:
            bounds = re.fullmatch(r"¥([\d,]+)\s*–\s*([\d,]+)", rent)
            if not bounds:
                raise ValueError(f"Unknown rent range format: Sheet1!F{number}")
            low, high = (value.replace(",", "") for value in bounds.groups())
            _save_property(
                db, code, attributes=dict(location=location, area=area, desks=desks,
                                          space_type=space, industry=industry, status="ACTIVE"),
                pricing=dict(rent_min_monthly=low, rent_max_monthly=high, authority_status="NOT_CONFIGURED",
                             source=f"{digest}:Sheet1!F{number}", effective_at=now),
                actor="D01_IMPORT", reason="Initial import", expected_version=0, batch=digest, row=number,
            )
        for number, (code, source, raw, _) in inquiries:
            duplicate = _add_inquiry(db, code, source, raw, batch=digest, row=number, created_at=now)
            if duplicate:
                report["duplicates"][code] = duplicate
        db.execute("INSERT INTO pricing_rule_sets VALUES (?,?)", (digest, _json(rules)))
        for source in benefit_text:
            name, amount, unit = BENEFITS[source]
            db.execute("INSERT INTO benefit_catalog VALUES (?,?,?,?,?)", (digest, name, source, amount, unit))
        db.execute("UPDATE import_batches SET report=? WHERE sha256=?", (_json(report), digest))
        _audit(db, "IMPORT_D01", digest, "D01_IMPORT", "Import source workbook", None, report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("workbook")
    parser.add_argument("database")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if Path(args.workbook).resolve() == Path(args.database).resolve():
        parser.error("Workbook and database must be distinct files")
    if args.report and args.report.resolve() in (Path(args.workbook).resolve(), Path(args.database).resolve()):
        parser.error("Report path must be distinct from the workbook and database")
    try:
        result = json.dumps(import_workbook(args.workbook, args.database), ensure_ascii=False, indent=2)
        if args.report:
            args.report.write_text(result + "\n", encoding="utf-8")
        else:
            print(result)
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, f"Import failed: {exc}\n")



