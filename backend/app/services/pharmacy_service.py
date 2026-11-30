"""药库管理：药房基础数据与药品近效期分析报表。

- 药房基础数据：药房名称 + 负责人（药库负责人）+ 高级负责人（总负责人），
  两个负责人都从平台用户里选。
- 报表：一次报表由多份上传文件组成，每份文件声明所属药房与类型
  （库存信息 / 消耗信息 / 追溯码信息）。
- 药品唯一键 = 药品名称 + 规格（去空白后比较）。
- 近效期判断取追溯码信息里的有效期；等级与处理方式集中在这里计算，
  页面只负责展示。
"""
from __future__ import annotations

import csv
import io
import re
import uuid
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from app.core.database import execute, executemany, fetch_all, fetch_one, utc_now_iso

KINDS: dict[str, str] = {
    "stock": "库存信息",
    "consumption": "消耗信息",
    "trace": "追溯码信息",
}

# 模板列与报表列都以用户提供的字段为准。
TEMPLATES: dict[str, list[str]] = {
    "stock": ["药品名称", "规格", "单位", "生产厂商", "库存数量"],
    "consumption": [
        "药品名称", "生产商", "规格", "单位",
        "处方出库数", "摆药出库数",
    ],
    "trace": [
        "药品名称", "规格", "生产厂家", "批价",
        "有效期", "批号", "追溯码",
    ],
}

REPORT_COLUMNS = [
    "药房", "药品名称", "规格", "单位", "库存数量",
    "消耗数量", "消耗情况", "是否滞销", "处理方式", "总负责人",
]

LEVEL_ORDER = {"临床": 0, "困难": 1, "紧急": 2, "正常": 3}
NEAR_EXPIRY_MONTHS = 8
MAX_UPLOAD_BYTES = 30 * 1024 * 1024


# ── 表头识别 ──────────────────────────────────────────────────────

_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "drug_name": ("药品名称", "药品名", "品名", "通用名", "药品"),
    "spec": ("规格", "规格型号", "药品规格"),
    "unit": ("单位", "药品单位"),
    "manufacturer": ("生产厂商", "生产厂家", "生产商", "厂家", "厂商"),
    "stock_qty": ("库存数量", "库存量", "库存", "现有库存", "结存数量"),
    "issue_document": ("单据出库数", "单据出库数量", "单据出库"),
    "issue_prescription": ("处方出库数", "处方出库数量", "处方出库"),
    "issue_dispense": ("摆药出库数", "摆药出库数量", "摆药出库"),
    "price": ("批价", "批发价", "单价"),
    "production_date": ("生产日期",),
    "expiry_date": ("有效期", "有效期至", "失效日期", "截止日期"),
    "batch_no": ("批号", "生产批号", "批次号"),
    "invoice_date": ("开票日期",),
    "trace_code": ("追溯码", "药品追溯码", "追溯码/序列号"),
}
_ALIAS_INDEX: dict[str, str] = {
    alias: field
    for field, aliases in _FIELD_ALIASES.items()
    for alias in aliases
}


class PharmacyValidationError(ValueError):
    """用户可修正的药库数据错误。"""


def _clean_header(value: Any) -> str:
    text = str(value or "")
    text = text.replace("\ufeff", "")
    for char in (" ", "\u3000", "\t", "\n", "\r", "*", "＊", "（", "）", "(", ")", ":", "："):
        text = text.replace(char, "")
    return text


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _parse_quantity(value: Any) -> float:
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = _cell_text(value).replace(",", "").replace("，", "").replace(" ", "")
    if not text:
        return 0.0
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    return float(match.group(0)) if match else 0.0


def _month_end(year: int, month: int) -> date:
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


def _parse_date(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = _cell_text(value)
    if not text:
        return None
    match = re.match(r"^(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})", text)
    if match:
        year, month, day = (int(part) for part in match.groups())
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return None
    match = re.match(r"^(\d{4})(\d{2})(\d{2})$", text)
    if match:
        year, month, day = (int(part) for part in match.groups())
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return None
    match = re.match(r"^(\d{4})[-/.年](\d{1,2})月?$", text)
    if match:
        year, month = (int(part) for part in match.groups())
        if 1 <= month <= 12:
            return _month_end(year, month).isoformat()
    # Excel 序列日期（未套用日期格式时原样读出的数字）。
    if re.fullmatch(r"\d{5}(?:\.\d+)?", text):
        serial = float(text)
        if 20000 <= serial <= 80000:
            return (date(1899, 12, 30) + timedelta(days=int(serial))).isoformat()
    return None


def _add_months(day: date, months: int) -> date:
    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    last_day = _month_end(year, month).day
    return date(year, month, min(day.day, last_day))


def _read_sheet_rows(filename: str, content: bytes) -> list[list[Any]]:
    suffix = Path(filename).suffix.lower()
    # 医院导出常把真正的 xlsx 存成 .xls（内容仍是 PK 压缩包）。按文件内容而不是
    # 扩展名选解析器，否则 xlrd 2.x 直接拒绝，上传在 500 里失败。
    if content[:4] == b"PK\x03\x04":
        return _read_xlsx_rows(filename, content)
    if content[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return _read_xls_rows(filename, content)
    if suffix in {".csv", ".txt"}:
        text: Optional[str] = None
        for encoding in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                text = content.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise PharmacyValidationError(f"{filename}：无法识别文件编码")
        return [row for row in csv.reader(io.StringIO(text))]
    if suffix in {".xlsx", ".xlsm", ".xls"}:
        raise PharmacyValidationError(f"{filename}：文件内容不是可读取的 Excel 表，请用 Excel 另存为 .xlsx 后重试")
    raise PharmacyValidationError(f"{filename}：仅支持 .xlsx / .xls / .csv 文件")


def _read_xlsx_rows(filename: str, content: bytes) -> list[list[Any]]:
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except (InvalidFileException, zipfile.BadZipFile, KeyError, ValueError):
        raise PharmacyValidationError(f"{filename}：Excel 文件已损坏或加密，请用 Excel 另存为 .xlsx 后重试")
    try:
        if not workbook.sheetnames:
            return []
        sheet = workbook[workbook.sheetnames[0]]
        return [list(row) for row in sheet.iter_rows(values_only=True)]
    finally:
        workbook.close()


def _read_xls_rows(filename: str, content: bytes) -> list[list[Any]]:
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=content)
        sheet = book.sheet_by_index(0)
        rows: list[list[Any]] = []
        for index in range(sheet.nrows):
            row: list[Any] = []
            for column in range(sheet.ncols):
                cell = sheet.cell(index, column)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    row.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode))
                else:
                    row.append(cell.value)
            rows.append(row)
        return rows
    except xlrd.XLRDError:
        raise PharmacyValidationError(f"{filename}：Excel 文件已损坏或加密，请用 Excel 另存为 .xlsx 后重试")


def _locate_header(rows: list[list[Any]]) -> tuple[int, dict[int, str]]:
    best_index = -1
    best_mapping: dict[int, str] = {}
    for index, row in enumerate(rows[:10]):
        mapping: dict[int, str] = {}
        for column, cell in enumerate(row):
            field = _ALIAS_INDEX.get(_clean_header(cell))
            if field and field not in mapping.values():
                mapping[column] = field
        if "drug_name" not in mapping.values():
            continue
        if len(mapping) > len(best_mapping):
            best_index, best_mapping = index, mapping
    if best_index < 0:
        raise PharmacyValidationError(
            "未找到表头：请使用模板下载的表头（至少包含“药品名称”）",
        )
    return best_index, best_mapping


def parse_table(filename: str, content: bytes, kind: str) -> list[dict[str, Any]]:
    """解析一份上传表，返回按药品名称+规格归并前的原始行。"""
    if kind not in KINDS:
        raise PharmacyValidationError(f"不认识的文件类型：{kind}")
    if not content:
        raise PharmacyValidationError(f"{filename}：文件为空")
    if len(content) > MAX_UPLOAD_BYTES:
        raise PharmacyValidationError(f"{filename}：文件超过 30MB")
    rows = _read_sheet_rows(filename, content)
    header_index, header_map = _locate_header(rows)

    parsed: list[dict[str, Any]] = []
    for row in rows[header_index + 1:]:
        record: dict[str, Any] = {}
        for column, field in header_map.items():
            record[field] = row[column] if column < len(row) else None
        drug_name = _cell_text(record.get("drug_name"))
        if not drug_name:
            continue
        spec = _cell_text(record.get("spec"))
        unit = _cell_text(record.get("unit"))
        payload = {
            field: _cell_text(value)
            for field, value in record.items()
            if value not in (None, "")
        }
        if kind == "stock":
            qty = _parse_quantity(record.get("stock_qty"))
            expiry = None
            batch_no = None
        elif kind == "consumption":
            document = _parse_quantity(record.get("issue_document"))
            prescription = _parse_quantity(record.get("issue_prescription"))
            dispense = _parse_quantity(record.get("issue_dispense"))
            payload["issue_document"] = document
            payload["issue_prescription"] = prescription
            payload["issue_dispense"] = dispense
            qty = document + prescription + dispense
            expiry = None
            batch_no = None
        else:
            qty = 0.0
            expiry = _parse_date(record.get("expiry_date"))
            batch_no = _cell_text(record.get("batch_no")) or None
        parsed.append({
            "drug_name": drug_name,
            "spec": spec,
            "unit": unit,
            "qty": qty,
            "expiry_date": expiry,
            "batch_no": batch_no,
            "payload": payload,
        })
    if not parsed:
        raise PharmacyValidationError(f"{filename}：表头下没有可用的药品行")
    return parsed


# ── 药房基础数据 ──────────────────────────────────────────────────

def _room_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "room_id": row["room_id"],
        "name": row["name"],
        "manager_user_id": row.get("manager_user_id"),
        "manager_name": row.get("manager_name") or "",
        "senior_manager_user_id": row.get("senior_manager_user_id"),
        "senior_manager_name": row.get("senior_manager_name") or "",
        "is_active": bool(row.get("is_active", True)),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


_ROOM_SELECT = """
    SELECT r.room_id, r.name, r.manager_user_id, r.senior_manager_user_id,
           r.is_active, r.created_at, r.updated_at,
           COALESCE(NULLIF(m.display_name, ''), m.username) AS manager_name,
           COALESCE(NULLIF(s.display_name, ''), s.username) AS senior_manager_name
    FROM pharmacy_rooms r
    LEFT JOIN users m ON m.user_id = r.manager_user_id
    LEFT JOIN users s ON s.user_id = r.senior_manager_user_id
"""


def list_rooms(conn, *, include_inactive: bool = False) -> list[dict[str, Any]]:
    where = "" if include_inactive else " WHERE r.is_active = true"
    rows = fetch_all(conn, f"{_ROOM_SELECT}{where} ORDER BY r.is_active DESC, r.name")
    return [_room_row(row) for row in rows]


def get_room(conn, room_id: str) -> Optional[dict[str, Any]]:
    row = fetch_one(conn, f"{_ROOM_SELECT} WHERE r.room_id = %s", (room_id,))
    return _room_row(row) if row else None


def list_selectable_users(conn) -> list[dict[str, str]]:
    rows = fetch_all(
        conn,
        "SELECT user_id, COALESCE(NULLIF(display_name, ''), username) AS name "
        "FROM users WHERE is_active = true ORDER BY name",
    )
    return [{"user_id": row["user_id"], "name": row["name"]} for row in rows]


def _validate_user_refs(conn, manager_user_id: Optional[str], senior_user_id: Optional[str]) -> None:
    for user_id in (manager_user_id, senior_user_id):
        if not user_id:
            continue
        row = fetch_one(conn, "SELECT user_id FROM users WHERE user_id = %s", (user_id,))
        if not row:
            raise PharmacyValidationError("负责人不存在，请重新选择")


def create_room(
    conn,
    *,
    name: str,
    manager_user_id: Optional[str] = None,
    senior_manager_user_id: Optional[str] = None,
) -> dict[str, Any]:
    clean_name = str(name or "").strip()
    if not clean_name:
        raise PharmacyValidationError("请输入药房名称")
    if len(clean_name) > 128:
        raise PharmacyValidationError("药房名称不能超过 128 个字符")
    exists = fetch_one(conn, "SELECT room_id FROM pharmacy_rooms WHERE name = %s", (clean_name,))
    if exists:
        raise PharmacyValidationError("药房名称已存在")
    _validate_user_refs(conn, manager_user_id, senior_manager_user_id)
    room_id = str(uuid.uuid4())
    now = utc_now_iso()
    execute(
        conn,
        "INSERT INTO pharmacy_rooms(room_id, name, manager_user_id, senior_manager_user_id, "
        "is_active, created_at, updated_at) VALUES (%s, %s, %s, %s, true, %s, %s)",
        (room_id, clean_name, manager_user_id, senior_manager_user_id, now, now),
    )
    return get_room(conn, room_id) or {}


def update_room(
    conn,
    room_id: str,
    *,
    name: Optional[str] = None,
    manager_user_id: Optional[str] = None,
    senior_manager_user_id: Optional[str] = None,
    is_active: Optional[bool] = None,
) -> dict[str, Any]:
    room = fetch_one(conn, "SELECT room_id, name FROM pharmacy_rooms WHERE room_id = %s", (room_id,))
    if not room:
        raise PharmacyValidationError("药房不存在")
    updates: list[str] = []
    params: list[Any] = []
    if name is not None:
        clean_name = str(name).strip()
        if not clean_name:
            raise PharmacyValidationError("请输入药房名称")
        duplicate = fetch_one(
            conn,
            "SELECT room_id FROM pharmacy_rooms WHERE name = %s AND room_id <> %s",
            (clean_name, room_id),
        )
        if duplicate:
            raise PharmacyValidationError("药房名称已存在")
        updates.append("name = %s")
        params.append(clean_name)
    if manager_user_id is not None or senior_manager_user_id is not None:
        _validate_user_refs(conn, manager_user_id, senior_manager_user_id)
    if manager_user_id is not None:
        updates.append("manager_user_id = %s")
        params.append(manager_user_id or None)
    if senior_manager_user_id is not None:
        updates.append("senior_manager_user_id = %s")
        params.append(senior_manager_user_id or None)
    if is_active is not None:
        updates.append("is_active = %s")
        params.append(bool(is_active))
    if not updates:
        return get_room(conn, room_id) or {}
    updates.append("updated_at = %s")
    params.append(utc_now_iso())
    params.append(room_id)
    execute(conn, f"UPDATE pharmacy_rooms SET {', '.join(updates)} WHERE room_id = %s", tuple(params))
    return get_room(conn, room_id) or {}


# ── 报表 ──────────────────────────────────────────────────────────

def create_report(conn, *, title: str, created_by: str) -> dict[str, Any]:
    clean_title = str(title or "").strip()
    if not clean_title:
        raise PharmacyValidationError("请输入报表名称")
    if len(clean_title) > 200:
        raise PharmacyValidationError("报表名称不能超过 200 个字符")
    report_id = str(uuid.uuid4())
    now = utc_now_iso()
    execute(
        conn,
        "INSERT INTO pharmacy_reports(report_id, title, created_by, created_at, updated_at) "
        "VALUES (%s, %s, %s, %s, %s)",
        (report_id, clean_title, created_by, now, now),
    )
    return get_report(conn, report_id) or {}


def get_report(conn, report_id: str) -> Optional[dict[str, Any]]:
    row = fetch_one(
        conn,
        "SELECT r.report_id, r.title, r.created_by, r.created_at, r.updated_at, "
        "COALESCE(NULLIF(u.display_name, ''), u.username) AS created_by_name "
        "FROM pharmacy_reports r LEFT JOIN users u ON u.user_id = r.created_by "
        "WHERE r.report_id = %s",
        (report_id,),
    )
    if not row:
        return None
    return {
        "report_id": row["report_id"],
        "title": row["title"],
        "created_by": row["created_by"],
        "created_by_name": row.get("created_by_name") or "",
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def list_reports(conn) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT r.report_id, r.title, r.created_by, r.created_at, r.updated_at,
               COALESCE(NULLIF(u.display_name, ''), u.username) AS created_by_name,
               COUNT(DISTINCT up.upload_id) AS upload_count,
               COUNT(DISTINCT up.room_id) AS room_count
        FROM pharmacy_reports r
        LEFT JOIN users u ON u.user_id = r.created_by
        LEFT JOIN pharmacy_report_uploads up ON up.report_id = r.report_id
        GROUP BY r.report_id, r.title, r.created_by, r.created_at, r.updated_at, u.display_name, u.username
        ORDER BY r.created_at DESC
        """,
    )
    return [
        {
            "report_id": row["report_id"],
            "title": row["title"],
            "created_by_name": row.get("created_by_name") or "",
            "created_at": row.get("created_at"),
            "upload_count": int(row.get("upload_count") or 0),
            "room_count": int(row.get("room_count") or 0),
        }
        for row in rows
    ]


def delete_report(conn, report_id: str) -> None:
    if not fetch_one(conn, "SELECT report_id FROM pharmacy_reports WHERE report_id = %s", (report_id,)):
        raise PharmacyValidationError("报表不存在")
    execute(conn, "DELETE FROM pharmacy_report_rows WHERE report_id = %s", (report_id,))
    execute(conn, "DELETE FROM pharmacy_report_uploads WHERE report_id = %s", (report_id,))
    execute(conn, "DELETE FROM pharmacy_reports WHERE report_id = %s", (report_id,))


def _require_report(conn, report_id: str) -> dict[str, Any]:
    report = get_report(conn, report_id)
    if not report:
        raise PharmacyValidationError("报表不存在")
    return report


def list_uploads(conn, report_id: str) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT up.upload_id, up.report_id, up.room_id, up.kind, up.file_name,
               up.row_count, up.created_at, r.name AS room_name
        FROM pharmacy_report_uploads up
        LEFT JOIN pharmacy_rooms r ON r.room_id = up.room_id
        WHERE up.report_id = %s
        ORDER BY up.created_at
        """,
        (report_id,),
    )
    return [
        {
            "upload_id": row["upload_id"],
            "room_id": row["room_id"],
            "room_name": row.get("room_name") or "",
            "kind": row["kind"],
            "kind_label": KINDS.get(row["kind"], row["kind"]),
            "file_name": row["file_name"],
            "row_count": int(row.get("row_count") or 0),
            "created_at": row.get("created_at"),
        }
        for row in rows
    ]


def add_upload(
    conn,
    *,
    report_id: str,
    room_id: Optional[str],
    kind: str,
    file_name: str,
    content: bytes,
) -> dict[str, Any]:
    _require_report(conn, report_id)
    if kind not in KINDS:
        raise PharmacyValidationError(f"不认识的文件类型：{kind}")
    room_name = ""
    # 追溯码信息描述的是药品本身（效期/批号），不挂在药房上。
    if kind != "trace":
        if not room_id:
            raise PharmacyValidationError("请选择所属药房")
        room = fetch_one(conn, "SELECT room_id, name FROM pharmacy_rooms WHERE room_id = %s", (room_id,))
        if not room:
            raise PharmacyValidationError("所属药房不存在，请先在“维护药房基础数据”里维护")
        room_name = room["name"]
    else:
        room_id = None
    rows = parse_table(file_name, content, kind)
    upload_id = str(uuid.uuid4())
    now = utc_now_iso()
    execute(
        conn,
        "INSERT INTO pharmacy_report_uploads(upload_id, report_id, room_id, kind, file_name, "
        "row_count, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (upload_id, report_id, room_id, kind, file_name[:255], len(rows), now),
    )
    executemany(
        conn,
        "INSERT INTO pharmacy_report_rows(row_id, report_id, upload_id, room_id, kind, "
        "drug_name, spec, unit, qty, expiry_date, batch_no, payload) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        [
            (
                str(uuid.uuid4()), report_id, upload_id, room_id, kind,
                row["drug_name"][:255], row["spec"][:255], row["unit"][:64],
                row["qty"], row["expiry_date"],
                (row["batch_no"] or None) and row["batch_no"][:120],
                Jsonb(row["payload"]),
            )
            for row in rows
        ],
    )
    execute(conn, "UPDATE pharmacy_reports SET updated_at = %s WHERE report_id = %s", (now, report_id))
    return {
        "upload_id": upload_id,
        "room_id": room_id,
        "room_name": room_name,
        "kind": kind,
        "kind_label": KINDS[kind],
        "file_name": file_name,
        "row_count": len(rows),
        "created_at": now,
    }


def delete_upload(conn, report_id: str, upload_id: str) -> None:
    upload = fetch_one(
        conn,
        "SELECT upload_id FROM pharmacy_report_uploads WHERE upload_id = %s AND report_id = %s",
        (upload_id, report_id),
    )
    if not upload:
        raise PharmacyValidationError("上传记录不存在")
    execute(conn, "DELETE FROM pharmacy_report_rows WHERE upload_id = %s", (upload_id,))
    execute(conn, "DELETE FROM pharmacy_report_uploads WHERE upload_id = %s", (upload_id,))
    execute(conn, "UPDATE pharmacy_reports SET updated_at = %s WHERE report_id = %s", (utc_now_iso(), report_id))


# ── 报表计算 ──────────────────────────────────────────────────────

def _norm_key(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def _fmt_qty(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _level_for(stock: float, consumption: float, expiry: Optional[date], today: date, near: date) -> str:
    if expiry and expiry <= near:
        return "临床"
    if stock <= 0:
        return "正常"
    if consumption <= 0:
        return "困难"
    if stock > consumption * 2:
        return "困难"
    if stock > consumption:
        return "紧急"
    return "正常"


def _is_slow_moving(stock: float, consumption: float) -> bool:
    """滞销：库存 2 个月以上消耗不完（含本月无消耗），与「困难」同一口径。"""
    return stock > 0 and stock > consumption * 2


def _consumption_note(
    *,
    level: str,
    stock: float,
    consumption: float,
    detail: dict[str, float],
    expiry: Optional[date],
    batch_no: Optional[str],
    today: date,
) -> str:
    parts: list[str] = [level]
    if expiry:
        days_left = (expiry - today).days
        if days_left < 0:
            parts.append(f"最近有效期 {expiry.isoformat()}（已过期 {-days_left} 天）")
        else:
            parts.append(f"最近有效期 {expiry.isoformat()}（剩余 {days_left} 天）")
        if batch_no:
            parts.append(f"批号 {batch_no}")
    if consumption <= 0:
        parts.append("本月无消耗")
    else:
        parts.append(
            "本月消耗 {total}（单据 {document}｜处方 {prescription}｜摆药 {dispense}）".format(
                total=_fmt_qty(consumption),
                document=_fmt_qty(detail.get("issue_document", 0.0)),
                prescription=_fmt_qty(detail.get("issue_prescription", 0.0)),
                dispense=_fmt_qty(detail.get("issue_dispense", 0.0)),
            ),
        )
        if stock > 0:
            parts.append(f"库存可支撑 {stock / consumption:.1f} 个月")
        else:
            parts.append("库存为 0")
    return "；".join(parts)


def build_report_result(conn, report_id: str) -> dict[str, Any]:
    report = _require_report(conn, report_id)
    rooms = {room["room_id"]: room for room in list_rooms(conn, include_inactive=True)}
    rows = fetch_all(
        conn,
        "SELECT room_id, kind, drug_name, spec, unit, qty, expiry_date, batch_no, payload "
        "FROM pharmacy_report_rows WHERE report_id = %s",
        (report_id,),
    )

    # 追溯码信息描述药品本身（有效期/批号），与药房无关：按药品名称+规格全局取最近效期。
    trace_expiry: dict[tuple[str, str], tuple[date, Optional[str]]] = {}
    buckets: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in rows:
        if row["kind"] == "trace":
            if row["expiry_date"]:
                try:
                    expiry = date.fromisoformat(str(row["expiry_date"])[:10])
                except ValueError:
                    expiry = None
                drug_key = (_norm_key(row["drug_name"]), _norm_key(row["spec"]))
                if expiry and (drug_key not in trace_expiry or expiry < trace_expiry[drug_key][0]):
                    trace_expiry[drug_key] = (expiry, row.get("batch_no"))
            continue
        key = (row["room_id"], _norm_key(row["drug_name"]), _norm_key(row["spec"]))
        bucket = buckets.get(key)
        if bucket is None:
            bucket = {
                "room_id": row["room_id"],
                "drug_name": row["drug_name"],
                "spec": row["spec"],
                "unit": row["unit"] or "",
                "stock_qty": 0.0,
                "consumption_qty": 0.0,
                "detail": {"issue_document": 0.0, "issue_prescription": 0.0, "issue_dispense": 0.0},
                "trace_drug_key": (_norm_key(row["drug_name"]), _norm_key(row["spec"])),
            }
            buckets[key] = bucket
        if row["unit"] and not bucket["unit"]:
            bucket["unit"] = row["unit"]
        if row["kind"] == "stock":
            bucket["stock_qty"] += float(row["qty"] or 0)
        elif row["kind"] == "consumption":
            bucket["consumption_qty"] += float(row["qty"] or 0)
            payload = row.get("payload") or {}
            for field in ("issue_document", "issue_prescription", "issue_dispense"):
                try:
                    bucket["detail"][field] += float(payload.get(field) or 0)
                except (TypeError, ValueError):
                    pass

    # 同一药品在不同药房的消耗量，用于「处理方式」里的调拨去向。
    consumption_by_drug: dict[tuple[str, str], list[tuple[float, str]]] = {}
    for bucket in buckets.values():
        consumption_by_drug.setdefault(bucket["trace_drug_key"], []).append(
            (bucket["consumption_qty"], bucket["room_id"]),
        )

    today = date.today()
    near = _add_months(today, NEAR_EXPIRY_MONTHS)
    items: list[dict[str, Any]] = []
    level_counts = {"临床": 0, "困难": 0, "紧急": 0, "正常": 0}
    for bucket in buckets.values():
        room = rooms.get(bucket["room_id"]) or {}
        expiry, batch_no = trace_expiry.get(bucket["trace_drug_key"], (None, None))
        level = _level_for(bucket["stock_qty"], bucket["consumption_qty"], expiry, today, near)
        level_counts[level] = level_counts.get(level, 0) + 1
        if level == "困难":
            owner_name = room.get("senior_manager_name") or ""
        elif level == "紧急":
            owner_name = room.get("manager_name") or ""
        else:
            owner_name = ""

        handling = ""
        if level != "正常":
            candidates = [
                (qty, room_id)
                for qty, room_id in consumption_by_drug.get(bucket["trace_drug_key"], [])
                if room_id != bucket["room_id"]
            ]
            candidates = [entry for entry in candidates if entry[0] > 0]
            if not candidates:
                handling = "暂无其他药房有消耗记录"
            else:
                best_qty, best_room_id = max(candidates, key=lambda entry: entry[0])
                best_room = rooms.get(best_room_id) or {}
                handling = f"需调拨给{best_room.get('name') or '（未知药房）'}（该药房消耗 {_fmt_qty(best_qty)}）"

        items.append({
            "room_id": bucket["room_id"],
            "room_name": room.get("name") or "",
            "drug_name": bucket["drug_name"],
            "spec": bucket["spec"],
            "unit": bucket["unit"],
            "stock_qty": round(bucket["stock_qty"], 4),
            "consumption_qty": round(bucket["consumption_qty"], 4),
            "consumption_detail": {key: round(value, 4) for key, value in bucket["detail"].items()},
            "consumption_note": _consumption_note(
                level=level,
                stock=bucket["stock_qty"],
                consumption=bucket["consumption_qty"],
                detail=bucket["detail"],
                expiry=expiry,
                batch_no=batch_no,
                today=today,
            ),
            "level": level,
            # 滞销与「困难」同一口径：库存够用 2 个月以上（含本月无消耗）。
            "slow_moving": _is_slow_moving(bucket["stock_qty"], bucket["consumption_qty"]),
            "handling": handling,
            "owner_name": owner_name,
            "expiry_date": expiry.isoformat() if expiry else None,
            "batch_no": batch_no,
        })

    items.sort(key=lambda item: (
        LEVEL_ORDER.get(item["level"], 9), item["room_name"], item["drug_name"], item["spec"],
    ))
    return {
        "report": report,
        "uploads": list_uploads(conn, report_id),
        "rooms": [room for room in rooms.values()],
        "items": items,
        "summary": {
            "total": len(items),
            "slow_moving": sum(1 for item in items if item["slow_moving"]),
            "levels": level_counts,
        },
    }


# ── 模板与导出 ────────────────────────────────────────────────────

def _style_sheet(sheet, columns: list[str]) -> None:
    from openpyxl.styles import Alignment, Font

    for index, title in enumerate(columns, start=1):
        cell = sheet.cell(row=1, column=index, value=title)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")
        sheet.column_dimensions[cell.column_letter].width = max(12, min(24, len(title) * 2 + 8))
    sheet.freeze_panes = "A2"


def template_workbook(kind: str) -> tuple[bytes, str]:
    if kind not in TEMPLATES:
        raise PharmacyValidationError(f"不认识的模板类型：{kind}")
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = KINDS[kind][:31]
    columns = TEMPLATES[kind]
    _style_sheet(sheet, columns)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue(), f"{KINDS[kind]}模板.xlsx"


def build_report_workbook(conn, report_id: str) -> tuple[bytes, str]:
    from openpyxl import Workbook

    result = build_report_result(conn, report_id)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "近效期分析"
    _style_sheet(sheet, REPORT_COLUMNS)
    for item in result["items"]:
        sheet.append([
            item["room_name"],
            item["drug_name"],
            item["spec"],
            item["unit"],
            item["stock_qty"],
            item["consumption_qty"],
            item["consumption_note"],
            "是" if item["slow_moving"] else "否",
            item["handling"],
            item["owner_name"],
        ])
    for letter, width in (("A", 16), ("B", 24), ("C", 16), ("D", 8), ("E", 12),
                          ("F", 12), ("G", 46), ("H", 10), ("I", 40), ("J", 16)):
        sheet.column_dimensions[letter].width = width
    buffer = io.BytesIO()
    workbook.save(buffer)
    title = f"{result['report']['title']}.xlsx".replace("/", "_")
    return buffer.getvalue(), title


# ── 异常转换 ──────────────────────────────────────────────────────

def raise_http(exc: PharmacyValidationError) -> None:
    raise HTTPException(status_code=400, detail=str(exc)) from exc
