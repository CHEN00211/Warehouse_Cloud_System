"""Google Sheets 資料存取層：局部列更新、追加寫入、軟刪除與 429 重試保護。"""

from __future__ import annotations

import datetime
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, TypeVar

import gspread
import streamlit as st

from utils import (
    VERIFIED_STATUSES,
    clean_cell_text,
    is_deleted_flag,
    is_inactive_order_flag,
    normalize_jan,
    normalize_order_no,
    to_bool,
    to_int,
)

T = TypeVar("T")

SPREADSHEET_NAME = "Inventory_DB"
DELETED_TAB4_PREFIX = "__DELETED__"

# 預設標準表頭（與既有 Google Sheets 完全相容）
DEFAULT_MANIFEST_HEADERS = [
    "order_no",
    "vendor",
    "expected_delive",
    "operator",
    "jan_code",
    "name_ja",
    "lot_no",
    "expiry",
    "expected_count",
    "actual_count",
    "expected_cases",
    "pcs_per_case",
    "actual_cases",
    "status",
    "archived_order",
]

DEFAULT_ARCHIVE_HEADERS = list(DEFAULT_MANIFEST_HEADERS)

DEFAULT_INVENTORY_HEADERS = [
    "jan_code",
    "name_ja",
    "lot_no",
    "expiry",
    "stock",
    "actual_cases",
    "pcs_per_case",
]

DEFAULT_TAB4_HEADERS = [
    "sheet_id",
    "operator",
    "upload_date",
    "jan_code",
    "name_ja",
    "location",
    "expiry",
    "stock",
    "actual_stock",
    "is_counted",
]

# 欄位別名對應（canonical_key -> 可能的表頭名稱）
MANIFEST_HEADER_ALIASES: Dict[str, List[str]] = {
    "order_no": ["order_no", "單據編號", "入庫單號", "伝票番号", "單號"],
    "upload_date": ["upload_date", "上傳日期", "アップロード日"],
    "expected_delivery": [
        "expected_delive",
        "expected_delivery",
        "預計到貨日",
        "預計入庫",
        "納品予定日",
    ],
    "operator": ["operator", "操作人員", "操作員", "担当者"],
    "vendor": ["vendor", "供應商", "仕入先"],
    "jan_code": ["jan_code", "JAN條碼", "JAN 條碼", "JAN碼", "JAN Code"],
    "name_ja": ["name_ja", "商品名稱", "商品名", "品名"],
    "lot_no": ["lot_no", "Lot批次", "Lot 批次", "批次", "ロット番号"],
    "expiry": ["expiry", "有效期限", "效期", "賞味期限"],
    "expected_count": ["expected_count", "預計應到數量", "預計數量", "予定数"],
    "actual_count": ["actual_count", "實到數量", "驗收數量", "納品数"],
    "expected_cases": ["expected_cases", "預計箱數", "應到箱數", "予定箱数"],
    "pcs_per_case": ["pcs_per_case", "箱入數", "入數", "入数"],
    "actual_cases": ["actual_cases", "實到箱數", "箱數", "實收箱數"],
    "status": ["status", "狀態", "ステータス"],
    "is_sub_row": ["is_sub_row", "是否為副行", "副行"],
    "parent_jan": ["parent_jan", "主行JAN", "親JAN"],
    "archived_order": ["archived_order", "是否結案", "歷史存檔"],
}

INVENTORY_HEADER_ALIASES: Dict[str, List[str]] = {
    "jan_code": ["jan_code", "JAN條碼", "JAN 條碼", "JAN碼", "JAN Code"],
    "name_ja": ["name_ja", "商品名稱", "商品名", "品名"],
    "lot_no": ["lot_no", "Lot批次", "Lot 批次", "批次", "ロット番号", "ロット"],
    "expiry": ["expiry", "有效期限", "效期", "賞味期限", "期限"],
    "stock": ["stock", "庫存數量", "庫存", "實到數量", "數量"],
    "actual_cases": ["actual_cases", "實到箱數", "箱數", "ケース数"],
    "pcs_per_case": ["pcs_per_case", "箱入數", "入數", "入数"],
}

TAB4_HEADER_ALIASES: Dict[str, List[str]] = {
    "sheet_id": ["sheet_id", "盤點單號", "棚卸番号"],
    "operator": ["operator", "盤點人員", "操作人員", "担当者"],
    "upload_date": ["upload_date", "上傳日期", "建立時間", "登録時間"],
    "jan_code": ["jan_code", "JAN條碼", "JAN 條碼", "JAN碼", "JANコード"],
    "name_ja": ["name_ja", "商品名稱", "商品名", "品名"],
    "location": ["location", "貨位", "ロケーション"],
    "expiry": ["expiry", "有效期限", "效期", "賞味期限"],
    "stock": ["stock", "庫存數", "庫存數量", "在庫数"],
    "actual_stock": ["actual_stock", "實際盤點數", "盤點數", "実棚数"],
    "is_counted": ["is_counted", "是否已盤點", "盤點狀態"],
}

# Manifest 若因舊版 Bug 遺失必備欄位，會自動補在表頭右側
MANIFEST_REQUIRED_COLUMNS: List[Tuple[str, str]] = [
    ("order_no", "order_no"),
    ("vendor", "vendor"),
    ("expected_delivery", "expected_delive"),
    ("operator", "operator"),
    ("jan_code", "jan_code"),
    ("name_ja", "name_ja"),
    ("lot_no", "lot_no"),
    ("expiry", "expiry"),
    ("expected_count", "expected_count"),
    ("actual_count", "actual_count"),
    ("expected_cases", "expected_cases"),
    ("pcs_per_case", "pcs_per_case"),
    ("actual_cases", "actual_cases"),
    ("status", "status"),
    ("archived_order", "archived_order"),
]

TAB4_REQUIRED_COLUMNS: List[Tuple[str, str]] = [
    ("sheet_id", "sheet_id"),
    ("operator", "operator"),
    ("upload_date", "upload_date"),
    ("jan_code", "jan_code"),
    ("name_ja", "name_ja"),
    ("location", "location"),
    ("expiry", "expiry"),
    ("stock", "stock"),
    ("actual_stock", "actual_stock"),
    ("is_counted", "is_counted"),
]


def _col_to_a1(col_index_1based: int) -> str:
    """將 1-based 欄號轉為 A1 欄名（1 -> A, 27 -> AA）。"""
    result = ""
    num = col_index_1based
    while num > 0:
        num, rem = divmod(num - 1, 26)
        result = chr(65 + rem) + result
    return result


def _with_retry(func: Callable[[], T], retries: int = 3, base_delay: float = 1.5) -> T:
    """遇到 Google Sheets 429 或暫時性 5xx 錯誤時自動退避重試。"""
    last_err: Optional[Exception] = None
    for attempt in range(retries):
        try:
            return func()
        except Exception as err:
            last_err = err
            msg = str(err)
            is_retryable = any(
                code in msg for code in ("429", "500", "502", "503", "504", "RESOURCE_EXHAUSTED")
            )
            if not is_retryable or attempt == retries - 1:
                raise
            time.sleep(base_delay * (2**attempt))
    assert last_err is not None
    raise last_err


@st.cache_resource
def _get_spreadsheet() -> gspread.Spreadsheet:
    creds = st.secrets["gcp_service_account"]
    gc = gspread.service_account_from_dict(creds)
    return gc.open(SPREADSHEET_NAME)


@st.cache_resource
def get_google_sheet(sheet_name: str) -> gspread.Worksheet:
    return _with_retry(lambda: _get_spreadsheet().worksheet(sheet_name))


def _safe_batch_update(
    sheet: gspread.Worksheet,
    updates: List[Dict[str, Any]],
    value_input_option: str = "RAW",
) -> None:
    """相容新舊版 gspread 的批次區間更新（絕不清空整張表）。"""
    if not updates:
        return
    _with_retry(lambda: sheet.batch_update(updates, value_input_option=value_input_option))


def _safe_append_rows(
    sheet: gspread.Worksheet,
    rows: List[List[Any]],
    value_input_option: str = "RAW",
) -> None:
    """安全追加資料列，所有欄位轉為字串並使用 RAW 模式避免條碼科學記號化。"""
    if not rows:
        return
    clean_rows = [[str(cell if cell is not None else "") for cell in r] for r in rows]
    _with_retry(
        lambda: sheet.append_rows(
            clean_rows,
            value_input_option=value_input_option,
            insert_data_option="INSERT_ROWS",
            table_range="A1",
        )
    )


def _build_header_index(
    headers: List[str],
    aliases: Dict[str, List[str]],
) -> Dict[str, int]:
    """回傳 canonical_key -> 0-based column index 對應表。"""
    stripped = [str(h).strip() for h in headers]
    mapping: Dict[str, int] = {}
    for canonical, candidates in aliases.items():
        for idx, h in enumerate(stripped):
            if h in candidates:
                mapping[canonical] = idx
                break
    return mapping


def _ensure_headers(
    sheet: gspread.Worksheet,
    all_values: List[List[str]],
    default_headers: List[str],
    aliases: Dict[str, List[str]],
    required_cols: Optional[List[Tuple[str, str]]] = None,
) -> Tuple[List[str], Dict[str, int]]:
    """
    確保工作表有第一列標頭；若舊版刪單 Bug 導致必要欄位遺失，自動補齊於右側。
    """
    if not all_values or not any(str(c).strip() for c in all_values[0]):
        _safe_batch_update(sheet, [{"range": "A1", "values": [default_headers]}])
        headers = list(default_headers)
        return headers, _build_header_index(headers, aliases)

    headers = [str(h).strip() for h in all_values[0]]
    col_map = _build_header_index(headers, aliases)

    if required_cols:
        missing_names: List[str] = []
        for canonical, default_name in required_cols:
            if canonical not in col_map:
                missing_names.append(default_name)
        if missing_names:
            start_col = len(headers) + 1
            headers.extend(missing_names)
            a1 = f"{_col_to_a1(start_col)}1"
            _safe_batch_update(sheet, [{"range": a1, "values": [missing_names]}])
            col_map = _build_header_index(headers, aliases)

    return headers, col_map


def _cell(row: List[str], col_map: Dict[str, int], key: str, default: str = "") -> str:
    idx = col_map.get(key)
    if idx is None or idx >= len(row):
        return default
    return str(row[idx])


def _dict_to_sheet_row(
    record: Dict[str, Any],
    headers: List[str],
    col_map: Dict[str, int],
    existing_row: Optional[List[str]] = None,
) -> List[str]:
    """依據實際工作表第一列順序組裝寫入列，保留未管理欄位的原始內容。"""
    width = len(headers)
    if existing_row is not None:
        out = [str(existing_row[i]) if i < len(existing_row) else "" for i in range(width)]
    else:
        out = [""] * width

    for canonical, val in record.items():
        idx = col_map.get(canonical)
        if idx is not None and idx < width:
            out[idx] = str(val if val is not None else "")
    return out


# =====================================================================
# Manifest 讀取與解析
# =====================================================================


def load_manifest_orders() -> Dict[str, Dict[str, Any]]:
    """
    一次性讀取 Manifest 工作表並結構化為以單號為鍵的字典。
    每個 order 底下保留 `rows`（含 Google Sheets 真實 1-based `row_number`）。
    自動過濾已被軟刪除（archived_order == 'DELETED'）的列。
    """
    sheet = get_google_sheet("Manifest")
    all_values = _with_retry(sheet.get_all_values)
    headers, col_map = _ensure_headers(
        sheet,
        all_values,
        DEFAULT_MANIFEST_HEADERS,
        MANIFEST_HEADER_ALIASES,
        MANIFEST_REQUIRED_COLUMNS,
    )
    _ = headers

    orders: Dict[str, Dict[str, Any]] = {}
    seen_main_jan_by_order: Dict[str, set] = {}

    for sheet_row_num, raw_row in enumerate(all_values[1:], start=2):
        o_no = normalize_order_no(_cell(raw_row, col_map, "order_no"))
        if not o_no:
            continue

        archived_raw = clean_cell_text(_cell(raw_row, col_map, "archived_order", "False"))
        if is_deleted_flag(archived_raw):
            continue

        jan_raw = normalize_jan(_cell(raw_row, col_map, "jan_code"))
        parent_jan_raw = normalize_jan(_cell(raw_row, col_map, "parent_jan"))
        # 相容舊版把 "_sub_" 存進 jan_code 欄的情況
        if "_sub_" in jan_raw:
            jan_clean = jan_raw.split("_sub_", 1)[0].strip()
            explicit_sub = True
        else:
            jan_clean = parent_jan_raw or jan_raw
            explicit_sub = False

        if not jan_clean:
            continue

        if o_no not in orders:
            orders[o_no] = {
                "info": {
                    "order_no": o_no,
                    "vendor": clean_cell_text(_cell(raw_row, col_map, "vendor", "-")) or "-",
                    "expected_delivery": clean_cell_text(
                        _cell(raw_row, col_map, "expected_delivery", "-")
                    )
                    or "-",
                    "operator": clean_cell_text(_cell(raw_row, col_map, "operator", "-")) or "-",
                    "upload_date": clean_cell_text(_cell(raw_row, col_map, "upload_date", "-"))
                    or "-",
                },
                "archived_order": False,
                "rows": [],
            }
            seen_main_jan_by_order[o_no] = set()

        # 若前面某列 info 欄位缺漏，從後面有值的列補齊
        info = orders[o_no]["info"]
        for field in ("vendor", "expected_delivery", "operator", "upload_date"):
            val = clean_cell_text(_cell(raw_row, col_map, field, ""))
            if val and val != "-" and info[field] == "-":
                info[field] = val

        exp_cnt = to_int(_cell(raw_row, col_map, "expected_count", "0"), 0)
        act_cnt = to_int(_cell(raw_row, col_map, "actual_count", "0"), 0)
        exp_cases = to_int(_cell(raw_row, col_map, "expected_cases", "0"), 0)
        pcs_per_case = to_int(_cell(raw_row, col_map, "pcs_per_case", "0"), 0)
        act_cases = to_int(_cell(raw_row, col_map, "actual_cases", "0"), 0)
        lot_no = clean_cell_text(_cell(raw_row, col_map, "lot_no", ""))
        expiry = clean_cell_text(_cell(raw_row, col_map, "expiry", ""))
        status = clean_cell_text(_cell(raw_row, col_map, "status", "未點收")) or "未點收"

        is_sub_col = to_bool(_cell(raw_row, col_map, "is_sub_row", ""))
        is_sub = (
            explicit_sub
            or is_sub_col
            or (exp_cnt == 0 and (jan_clean in seen_main_jan_by_order[o_no] or bool(lot_no or expiry)))
        )
        if not is_sub:
            seen_main_jan_by_order[o_no].add(jan_clean)

        orders[o_no]["rows"].append(
            {
                "row_number": sheet_row_num,
                "jan_code": jan_clean,
                "name_ja": clean_cell_text(_cell(raw_row, col_map, "name_ja", "-")),
                "lot_no": lot_no,
                "expiry": expiry,
                "expected_count": exp_cnt,
                "actual_count": act_cnt,
                "expected_cases": exp_cases,
                "pcs_per_case": pcs_per_case,
                "actual_cases": act_cases,
                "status": status,
                "is_sub_row": is_sub,
                "archived_order": archived_raw or "False",
            }
        )

    # 判定每張單是否已歸檔（所有有效列皆為 archived 才算歸檔）
    for doc in orders.values():
        rows = doc["rows"]
        doc["archived_order"] = bool(rows) and all(
            is_inactive_order_flag(r.get("archived_order")) for r in rows
        )

    return orders


# =====================================================================
# Tab1：新增入庫單（安全發號 + 僅追加列）與 軟刪除入庫單
# =====================================================================


def generate_next_order_no(existing_manifest_values: List[List[str]], col_map: Dict[str, int]) -> str:
    """
    產生 YYYYMMDD + 3 碼流水號（例如 20261210001）。
    同時比對 System_Settings 與 Manifest 已有單號，避免計數器失同步或撞號。
    """
    today_ymd = datetime.date.today().strftime("%Y%m%d")

    # 1. 掃描 Manifest 今天已存在的最大流水號
    max_seq_in_manifest = 0
    for row in existing_manifest_values[1:]:
        o_no = normalize_order_no(_cell(row, col_map, "order_no"))
        if o_no.startswith(today_ymd) and len(o_no) == len(today_ymd) + 3:
            suffix = o_no[len(today_ymd) :]
            if suffix.isdigit():
                max_seq_in_manifest = max(max_seq_in_manifest, int(suffix))

    # 2. 讀取 System_Settings A1:B1
    settings_sheet: Optional[gspread.Worksheet] = None
    max_seq_in_settings = 0
    try:
        settings_sheet = get_google_sheet("System_Settings")
        first_row = _with_retry(lambda: settings_sheet.row_values(1))
        cloud_seq = first_row[0] if len(first_row) > 0 else ""
        cloud_date = first_row[1] if len(first_row) > 1 else ""
        if str(cloud_date).strip() == today_ymd and str(cloud_seq).strip().isdigit():
            max_seq_in_settings = int(str(cloud_seq).strip())
    except Exception:
        settings_sheet = None

    next_seq = max(max_seq_in_manifest, max_seq_in_settings) + 1

    # 3. 回寫 System_Settings（不因失敗阻斷建單）
    if settings_sheet is not None:
        try:
            _safe_batch_update(
                settings_sheet,
                [{"range": "A1:B1", "values": [[str(next_seq), today_ymd]]}],
            )
        except Exception:
            pass

    return f"{today_ymd}{next_seq:03d}"


def create_manifest_order(
    operator: str,
    vendor: str,
    expected_delivery: str,
    items: List[Dict[str, Any]],
) -> str:
    """
    以追加模式（append_rows）建立新入庫單，完全不動其他既有訂單的列。
    """
    sheet = get_google_sheet("Manifest")
    all_values = _with_retry(sheet.get_all_values)
    headers, col_map = _ensure_headers(
        sheet,
        all_values,
        DEFAULT_MANIFEST_HEADERS,
        MANIFEST_HEADER_ALIASES,
        MANIFEST_REQUIRED_COLUMNS,
    )

    order_no = generate_next_order_no(all_values, col_map)
    upload_date = datetime.datetime.now().strftime("%Y/%m/%d")

    rows_to_append: List[List[str]] = []
    for item in items:
        record = {
            "order_no": order_no,
            "upload_date": upload_date,
            "vendor": vendor,
            "expected_delivery": expected_delivery,
            "operator": operator,
            "jan_code": normalize_jan(item["jan_code"]),
            "name_ja": str(item.get("name_ja", "-")).strip(),
            "lot_no": "",
            "expiry": "",
            "expected_count": to_int(item.get("expected_count"), 0),
            "actual_count": 0,
            "expected_cases": to_int(item.get("expected_cases"), 0),
            "pcs_per_case": to_int(item.get("pcs_per_case"), 0),
            "actual_cases": 0,
            "status": "未點收",
            "is_sub_row": "False",
            "parent_jan": "",
            "archived_order": "False",
        }
        rows_to_append.append(_dict_to_sheet_row(record, headers, col_map))

    _safe_append_rows(sheet, rows_to_append, value_input_option="RAW")
    return order_no


def soft_delete_manifest_order(order_no: str) -> int:
    """
    軟刪除指定單號：僅將該單號列的 archived_order 標記為 DELETED。
    絕不整表 clear、絕不物理刪列，其他人的訂單列號完全不位移。
    """
    sheet = get_google_sheet("Manifest")
    all_values = _with_retry(sheet.get_all_values)
    _, col_map = _ensure_headers(
        sheet,
        all_values,
        DEFAULT_MANIFEST_HEADERS,
        MANIFEST_HEADER_ALIASES,
        MANIFEST_REQUIRED_COLUMNS,
    )

    archived_col_letter = _col_to_a1(col_map["archived_order"] + 1)
    target_order = normalize_order_no(order_no)
    updates: List[Dict[str, Any]] = []

    for row_num, raw_row in enumerate(all_values[1:], start=2):
        if normalize_order_no(_cell(raw_row, col_map, "order_no")) == target_order:
            updates.append(
                {
                    "range": f"{archived_col_letter}{row_num}",
                    "values": [["DELETED"]],
                }
            )

    _safe_batch_update(sheet, updates)
    return len(updates)


# =====================================================================
# Tab2：PDA 驗收局部回寫 + Inventory 追加寫入 + 結案歸檔
# =====================================================================


def save_receiving_verification(
    order_no: str,
    jan_code: str,
    validated_rows: List[Dict[str, Any]],
) -> None:
    """
    安全回寫單一品項的驗收結果：
    1. 即時重讀 Manifest，精準定位該 (order_no, jan_code) 的主列與既有副列。
    2. 只用 batch_update 覆寫該品項的列，新增加的 Lot 副列用 append_rows 追加。
    3. 僅將本次點收的項目追加至 Inventory 工作表，絕不清空舊庫存。
    """
    if not validated_rows:
        raise ValueError("驗收資料不可為空")

    target_order = normalize_order_no(order_no)
    target_jan = normalize_jan(jan_code)

    sheet = get_google_sheet("Manifest")
    all_values = _with_retry(sheet.get_all_values)
    headers, col_map = _ensure_headers(
        sheet,
        all_values,
        DEFAULT_MANIFEST_HEADERS,
        MANIFEST_HEADER_ALIASES,
        MANIFEST_REQUIRED_COLUMNS,
    )

    matching_rows: List[Tuple[int, List[str]]] = []
    for row_num, raw_row in enumerate(all_values[1:], start=2):
        if normalize_order_no(_cell(raw_row, col_map, "order_no")) != target_order:
            continue
        archived_raw = clean_cell_text(_cell(raw_row, col_map, "archived_order", "False"))
        if is_deleted_flag(archived_raw):
            continue

        row_jan = normalize_jan(_cell(raw_row, col_map, "jan_code"))
        row_parent_jan = normalize_jan(_cell(raw_row, col_map, "parent_jan"))
        if "_sub_" in row_jan:
            row_jan = row_jan.split("_sub_", 1)[0].strip()
        effective_jan = row_parent_jan or row_jan
        if effective_jan == target_jan:
            matching_rows.append((row_num, raw_row))

    if not matching_rows:
        raise ValueError(f"在雲端 Manifest 找不到單號 {target_order} 的條碼 {target_jan}")

    # 主列優先挑 expected_count > 0 且非副列的那一列，否則取第一列
    main_idx = 0
    for idx, (_, raw_row) in enumerate(matching_rows):
        exp_cnt = to_int(_cell(raw_row, col_map, "expected_count", "0"), 0)
        is_sub_col = to_bool(_cell(raw_row, col_map, "is_sub_row", ""))
        if exp_cnt > 0 and not is_sub_col:
            main_idx = idx
            break

    main_row_num, main_raw_row = matching_rows[main_idx]
    existing_sub_rows = [pair for idx, pair in enumerate(matching_rows) if idx != main_idx]

    main_expected_count = to_int(_cell(main_raw_row, col_map, "expected_count", "0"), 0)
    total_actual = sum(to_int(v["actual"], 0) for v in validated_rows)
    final_status = "驗貨完畢" if total_actual == main_expected_count else "數量有差異"

    last_col_letter = _col_to_a1(len(headers))
    archived_col_letter = _col_to_a1(col_map["archived_order"] + 1)

    batch_updates: List[Dict[str, Any]] = []
    rows_to_append: List[List[str]] = []

    # 1. 更新主列（第 1 組 Lot / 效期）
    first = validated_rows[0]
    main_patch = {
        "jan_code": target_jan,
        "lot_no": first["lot"],
        "expiry": first["expiry"],
        "actual_count": to_int(first["actual"], 0),
        "pcs_per_case": to_int(first["pcs_per_case"], 0),
        "actual_cases": to_int(first["cases"], 0),
        "status": final_status,
        "is_sub_row": "False",
        "parent_jan": "",
        "archived_order": "False",
    }
    updated_main_row = _dict_to_sheet_row(main_patch, headers, col_map, existing_row=main_raw_row)
    batch_updates.append(
        {
            "range": f"A{main_row_num}:{last_col_letter}{main_row_num}",
            "values": [updated_main_row],
        }
    )

    # 2. 更新 / 軟刪除 / 追加額外 Lot 副列（第 2 組起）
    extra_lots = validated_rows[1:]
    base_info_record = {
        "order_no": target_order,
        "upload_date": clean_cell_text(_cell(main_raw_row, col_map, "upload_date", "")),
        "vendor": clean_cell_text(_cell(main_raw_row, col_map, "vendor", "-")),
        "expected_delivery": clean_cell_text(_cell(main_raw_row, col_map, "expected_delivery", "-")),
        "operator": clean_cell_text(_cell(main_raw_row, col_map, "operator", "-")),
        "jan_code": target_jan,
        "name_ja": clean_cell_text(_cell(main_raw_row, col_map, "name_ja", "-")),
    }

    for sub_i, sub_data in enumerate(extra_lots):
        sub_record = {
            **base_info_record,
            "lot_no": sub_data["lot"],
            "expiry": sub_data["expiry"],
            "expected_count": 0,
            "actual_count": to_int(sub_data["actual"], 0),
            "expected_cases": 0,
            "pcs_per_case": to_int(sub_data["pcs_per_case"], 0),
            "actual_cases": to_int(sub_data["cases"], 0),
            "status": final_status,
            "is_sub_row": "True",
            "parent_jan": target_jan,
            "archived_order": "False",
        }
        if sub_i < len(existing_sub_rows):
            sub_row_num, sub_raw_row = existing_sub_rows[sub_i]
            updated_sub = _dict_to_sheet_row(sub_record, headers, col_map, existing_row=sub_raw_row)
            batch_updates.append(
                {
                    "range": f"A{sub_row_num}:{last_col_letter}{sub_row_num}",
                    "values": [updated_sub],
                }
            )
        else:
            rows_to_append.append(_dict_to_sheet_row(sub_record, headers, col_map))

    # 若重複點收後副列變少，將多出的舊副列軟刪除（不物理刪列）
    for leftover_row_num, _ in existing_sub_rows[len(extra_lots) :]:
        batch_updates.append(
            {
                "range": f"{archived_col_letter}{leftover_row_num}",
                "values": [["DELETED"]],
            }
        )

    _safe_batch_update(sheet, batch_updates)
    if rows_to_append:
        _safe_append_rows(sheet, rows_to_append, value_input_option="RAW")

    # 3. 追加本次點收紀錄至 Inventory 工作表（絕不清空既有庫存）
    inv_sheet = get_google_sheet("Inventory")
    inv_all_values = _with_retry(inv_sheet.get_all_values)
    inv_headers, inv_col_map = _ensure_headers(
        inv_sheet,
        inv_all_values,
        DEFAULT_INVENTORY_HEADERS,
        INVENTORY_HEADER_ALIASES,
    )
    inv_rows_to_append: List[List[str]] = []
    product_name = base_info_record["name_ja"]
    for v_row in validated_rows:
        inv_record = {
            "jan_code": target_jan,
            "name_ja": product_name,
            "lot_no": v_row["lot"],
            "expiry": v_row["expiry"],
            "stock": to_int(v_row["actual"], 0),
            "actual_cases": to_int(v_row["cases"], 0),
            "pcs_per_case": to_int(v_row["pcs_per_case"], 0),
        }
        inv_rows_to_append.append(_dict_to_sheet_row(inv_record, inv_headers, inv_col_map))

    _safe_append_rows(inv_sheet, inv_rows_to_append, value_input_option="RAW")


def archive_manifest_order(order_no: str) -> int:
    """
    完成本單驗貨歸檔：
    1. 即時讀取 Manifest 中該單號所有有效列，追加寫入 Archive 分頁。
    2. 僅將 Manifest 中該單號列的 archived_order 標記為 True（不刪列、不位移）。
    """
    target_order = normalize_order_no(order_no)
    manifest_sheet = get_google_sheet("Manifest")
    all_values = _with_retry(manifest_sheet.get_all_values)
    _, col_map = _ensure_headers(
        manifest_sheet,
        all_values,
        DEFAULT_MANIFEST_HEADERS,
        MANIFEST_HEADER_ALIASES,
        MANIFEST_REQUIRED_COLUMNS,
    )

    order_rows: List[Tuple[int, List[str]]] = []
    jan_total_actual: Dict[str, int] = {}

    for row_num, raw_row in enumerate(all_values[1:], start=2):
        if normalize_order_no(_cell(raw_row, col_map, "order_no")) != target_order:
            continue
        archived_raw = clean_cell_text(_cell(raw_row, col_map, "archived_order", "False"))
        if is_inactive_order_flag(archived_raw):
            continue
        order_rows.append((row_num, raw_row))

        c_jan = normalize_jan(_cell(raw_row, col_map, "jan_code"))
        if "_sub_" in c_jan:
            c_jan = c_jan.split("_sub_", 1)[0].strip()
        c_status = clean_cell_text(_cell(raw_row, col_map, "status", "未點收"))
        if c_status in VERIFIED_STATUSES:
            jan_total_actual[c_jan] = jan_total_actual.get(c_jan, 0) + to_int(
                _cell(raw_row, col_map, "actual_count", "0"), 0
            )

    if not order_rows:
        return 0

    archive_sheet = get_google_sheet("Archive")
    archive_values = _with_retry(archive_sheet.get_all_values)
    archive_headers, archive_col_map = _ensure_headers(
        archive_sheet,
        archive_values,
        DEFAULT_ARCHIVE_HEADERS,
        MANIFEST_HEADER_ALIASES,
    )

    rows_to_archive: List[List[str]] = []
    archived_col_letter = _col_to_a1(col_map["archived_order"] + 1)
    manifest_updates: List[Dict[str, Any]] = []

    for row_num, raw_row in order_rows:
        c_jan = normalize_jan(_cell(raw_row, col_map, "jan_code"))
        if "_sub_" in c_jan:
            c_jan = c_jan.split("_sub_", 1)[0].strip()
        exp_cnt = to_int(_cell(raw_row, col_map, "expected_count", "0"), 0)
        act_cnt = to_int(_cell(raw_row, col_map, "actual_count", "0"), 0)
        raw_status = clean_cell_text(_cell(raw_row, col_map, "status", "未點收"))
        lot_no = clean_cell_text(_cell(raw_row, col_map, "lot_no", ""))
        expiry = clean_cell_text(_cell(raw_row, col_map, "expiry", ""))
        is_sub_col = to_bool(_cell(raw_row, col_map, "is_sub_row", ""))
        is_sub = is_sub_col or (exp_cnt == 0 and bool(lot_no or expiry))

        if raw_status in VERIFIED_STATUSES:
            if not is_sub and exp_cnt != jan_total_actual.get(c_jan, 0):
                final_status = "數量有差異"
            else:
                final_status = "驗貨完畢"
        else:
            final_status = "未點收"

        archive_record = {
            "order_no": target_order,
            "upload_date": clean_cell_text(_cell(raw_row, col_map, "upload_date", "-")),
            "vendor": clean_cell_text(_cell(raw_row, col_map, "vendor", "-")),
            "expected_delivery": clean_cell_text(_cell(raw_row, col_map, "expected_delivery", "-")),
            "operator": clean_cell_text(_cell(raw_row, col_map, "operator", "-")),
            "jan_code": c_jan,
            "name_ja": clean_cell_text(_cell(raw_row, col_map, "name_ja", "-")),
            "lot_no": lot_no,
            "expiry": expiry,
            "expected_count": exp_cnt,
            "actual_count": act_cnt,
            "expected_cases": to_int(_cell(raw_row, col_map, "expected_cases", "0"), 0),
            "pcs_per_case": to_int(_cell(raw_row, col_map, "pcs_per_case", "0"), 0),
            "actual_cases": to_int(_cell(raw_row, col_map, "actual_cases", "0"), 0),
            "status": final_status,
            "archived_order": "True",
        }
        rows_to_archive.append(_dict_to_sheet_row(archive_record, archive_headers, archive_col_map))
        manifest_updates.append(
            {
                "range": f"{archived_col_letter}{row_num}",
                "values": [["True"]],
            }
        )

    _safe_append_rows(archive_sheet, rows_to_archive, value_input_option="RAW")
    _safe_batch_update(manifest_sheet, manifest_updates)
    return len(order_rows)


# =====================================================================
# Tab4：實體盤點（安全追加、局部列更新、軟刪除）
# =====================================================================


def load_tab4_sheets() -> Dict[str, Any]:
    """讀取 tab4 工作表，保留每筆資料的真實 1-based row_number，過濾軟刪除表單。"""
    sheet = get_google_sheet("tab4")
    all_values = _with_retry(sheet.get_all_values)
    _, col_map = _ensure_headers(
        sheet,
        all_values,
        DEFAULT_TAB4_HEADERS,
        TAB4_HEADER_ALIASES,
        TAB4_REQUIRED_COLUMNS,
    )

    inventory_sheets: Dict[str, Dict[str, Any]] = {}

    for row_num, raw_row in enumerate(all_values[1:], start=2):
        s_id = clean_cell_text(_cell(raw_row, col_map, "sheet_id", ""))
        if not s_id or s_id.startswith(DELETED_TAB4_PREFIX):
            continue

        operator = clean_cell_text(_cell(raw_row, col_map, "operator", ""))
        upload_date = clean_cell_text(_cell(raw_row, col_map, "upload_date", ""))

        if s_id not in inventory_sheets:
            inventory_sheets[s_id] = {
                "info": {
                    "operator": operator,
                    "upload_date": upload_date,
                },
                "items": [],
            }
        else:
            if operator and not inventory_sheets[s_id]["info"]["operator"]:
                inventory_sheets[s_id]["info"]["operator"] = operator
            if upload_date and not inventory_sheets[s_id]["info"]["upload_date"]:
                inventory_sheets[s_id]["info"]["upload_date"] = upload_date

        inventory_sheets[s_id]["items"].append(
            {
                "row_number": row_num,
                "sheet_id": s_id,
                "operator": operator,
                "upload_date": upload_date,
                "jan_code": normalize_jan(_cell(raw_row, col_map, "jan_code", "")),
                "name_ja": clean_cell_text(_cell(raw_row, col_map, "name_ja", "")),
                "location": clean_cell_text(_cell(raw_row, col_map, "location", "")),
                "expiry": clean_cell_text(_cell(raw_row, col_map, "expiry", "")),
                "stock": to_int(_cell(raw_row, col_map, "stock", "0"), 0),
                "actual_stock": to_int(_cell(raw_row, col_map, "actual_stock", "0"), 0),
                "is_counted": to_bool(_cell(raw_row, col_map, "is_counted", "False")),
            }
        )

    return {"inventory_sheets": inventory_sheets}


def upload_tab4_sheet(
    sheet_id: str,
    operator: str,
    items: List[Dict[str, Any]],
) -> None:
    """
    導入新盤點單至 tab4：
    - 若同名 sheet_id 已存在，先將舊列軟刪除（不動其他盤點單）。
    - 每列完整寫入 sheet_id / operator / upload_date，並以 append_rows 追加。
    """
    clean_sheet_id = sheet_id.strip()
    sheet = get_google_sheet("tab4")
    all_values = _with_retry(sheet.get_all_values)
    headers, col_map = _ensure_headers(
        sheet,
        all_values,
        DEFAULT_TAB4_HEADERS,
        TAB4_HEADER_ALIASES,
        TAB4_REQUIRED_COLUMNS,
    )

    # 若已有同編號盤點單，先軟標記舊列
    sid_col_letter = _col_to_a1(col_map["sheet_id"] + 1)
    delete_updates: List[Dict[str, Any]] = []
    for row_num, raw_row in enumerate(all_values[1:], start=2):
        if clean_cell_text(_cell(raw_row, col_map, "sheet_id", "")) == clean_sheet_id:
            delete_updates.append(
                {
                    "range": f"{sid_col_letter}{row_num}",
                    "values": [[f"{DELETED_TAB4_PREFIX}{clean_sheet_id}"]],
                }
            )
    if delete_updates:
        _safe_batch_update(sheet, delete_updates)

    upload_date = datetime.datetime.now().strftime("%Y/%m/%d %H:%M:%S")
    rows_to_append: List[List[str]] = []
    for item in items:
        record = {
            "sheet_id": clean_sheet_id,
            "operator": operator.strip(),
            "upload_date": upload_date,
            "jan_code": normalize_jan(item["jan_code"]),
            "name_ja": str(item.get("name_ja", "")).strip(),
            "location": str(item.get("location", "")).strip(),
            "expiry": str(item.get("expiry", "")).strip(),
            "stock": to_int(item.get("stock"), 0),
            "actual_stock": 0,
            "is_counted": "FALSE",
        }
        rows_to_append.append(_dict_to_sheet_row(record, headers, col_map))

    _safe_append_rows(sheet, rows_to_append, value_input_option="RAW")


def update_tab4_counts(
    sheet_id: str,
    item_updates: List[Dict[str, Any]],
) -> int:
    """
    只更新指定盤點項目的 actual_stock 與 is_counted 兩個儲存格，絕不覆蓋其他列。
    `item_updates` 每項包含: row_number, jan_code, location, expiry, actual_stock。
    """
    if not item_updates:
        return 0

    clean_sheet_id = sheet_id.strip()
    sheet = get_google_sheet("tab4")
    all_values = _with_retry(sheet.get_all_values)
    _, col_map = _ensure_headers(
        sheet,
        all_values,
        DEFAULT_TAB4_HEADERS,
        TAB4_HEADER_ALIASES,
        TAB4_REQUIRED_COLUMNS,
    )

    act_col_letter = _col_to_a1(col_map["actual_stock"] + 1)
    cnt_col_letter = _col_to_a1(col_map["is_counted"] + 1)
    batch_updates: List[Dict[str, Any]] = []

    for upd in item_updates:
        target_row_num: Optional[int] = None
        hint_row_num = upd.get("row_number")
        target_jan = normalize_jan(upd.get("jan_code", ""))
        target_loc = clean_cell_text(upd.get("location", ""))
        target_exp = clean_cell_text(upd.get("expiry", ""))

        # 先驗證 hint_row_num 是否仍指向同一筆資料
        if isinstance(hint_row_num, int) and 2 <= hint_row_num <= len(all_values):
            candidate = all_values[hint_row_num - 1]
            if (
                clean_cell_text(_cell(candidate, col_map, "sheet_id", "")) == clean_sheet_id
                and normalize_jan(_cell(candidate, col_map, "jan_code", "")) == target_jan
            ):
                target_row_num = hint_row_num

        # 若列號沒對上，改用 (sheet_id, jan_code, location, expiry) 重新定位
        if target_row_num is None:
            for row_num, raw_row in enumerate(all_values[1:], start=2):
                if (
                    clean_cell_text(_cell(raw_row, col_map, "sheet_id", "")) == clean_sheet_id
                    and normalize_jan(_cell(raw_row, col_map, "jan_code", "")) == target_jan
                    and clean_cell_text(_cell(raw_row, col_map, "location", "")) == target_loc
                    and clean_cell_text(_cell(raw_row, col_map, "expiry", "")) == target_exp
                ):
                    target_row_num = row_num
                    break

        if target_row_num is not None:
            batch_updates.append(
                {
                    "range": f"{act_col_letter}{target_row_num}",
                    "values": [[str(to_int(upd["actual_stock"], 0))]],
                }
            )
            batch_updates.append(
                {
                    "range": f"{cnt_col_letter}{target_row_num}",
                    "values": [["TRUE"]],
                }
            )

    _safe_batch_update(sheet, batch_updates)
    return len(batch_updates) // 2


def soft_delete_tab4_sheet(sheet_id: str) -> int:
    """軟刪除指定盤點單：僅改寫該盤點單列的 sheet_id 標記，不動其他盤點單。"""
    clean_sheet_id = sheet_id.strip()
    sheet = get_google_sheet("tab4")
    all_values = _with_retry(sheet.get_all_values)
    _, col_map = _ensure_headers(
        sheet,
        all_values,
        DEFAULT_TAB4_HEADERS,
        TAB4_HEADER_ALIASES,
        TAB4_REQUIRED_COLUMNS,
    )

    sid_col_letter = _col_to_a1(col_map["sheet_id"] + 1)
    updates: List[Dict[str, Any]] = []
    for row_num, raw_row in enumerate(all_values[1:], start=2):
        if clean_cell_text(_cell(raw_row, col_map, "sheet_id", "")) == clean_sheet_id:
            updates.append(
                {
                    "range": f"{sid_col_letter}{row_num}",
                    "values": [[f"{DELETED_TAB4_PREFIX}{clean_sheet_id}"]],
                }
            )

    _safe_batch_update(sheet, updates)
    return len(updates)
