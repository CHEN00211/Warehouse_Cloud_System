"""共用純函式工具：條碼轉換、數字/日期解析、CSV 表頭正規化。"""

from __future__ import annotations

import datetime
import re
from typing import Any, Dict, Optional, Tuple

import pandas as pd


VERIFIED_STATUSES = frozenset(
    {
        "決收點貨",
        "驗收點貨",
        "驗貨完畢",
        "數量有差異",
        "已點收驗收",
        "検収完了",
        "数量差異あり",
    }
)


def to_int(value: Any, default: int = 0) -> int:
    """安全轉換為整數，容錯空字串、None、浮點字串與逗號。"""
    if value is None:
        return default
    try:
        text = str(value).strip().replace(",", "")
        if not text or text.lower() in {"nan", "none", "-"}:
            return default
        return int(float(text))
    except (TypeError, ValueError):
        return default


def to_bool(value: Any) -> bool:
    """安全轉換常見布林值表示法。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"true", "1", "yes"}


def is_inactive_order_flag(value: Any) -> bool:
    """判斷 archived_order 欄位是否為已結案或已軟刪除。"""
    text = str(value or "").strip().lower()
    return text in {"true", "1", "yes", "deleted"}


def is_deleted_flag(value: Any) -> bool:
    """判斷是否為軟刪除標記。"""
    return str(value or "").strip().upper() == "DELETED"


def normalize_jan(value: Any) -> str:
    """正規化 JAN 條碼，處理 Google Sheets 科學記號與前後空白。"""
    raw = str(value or "").strip()
    if not raw or raw == "-":
        return ""
    # 去掉舊版殘留的前置單引號
    if raw.startswith("'"):
        raw = raw[1:].strip()
    if "e+" in raw.lower():
        try:
            raw = str(int(float(raw)))
        except (TypeError, ValueError):
            pass
    elif raw.endswith(".0") and raw[:-2].isdigit():
        raw = raw[:-2]
    return raw


def clean_cell_text(value: Any) -> str:
    """清除儲存格文字的前後空白與舊版誤加的前置單引號。"""
    text = str(value if value is not None else "").strip()
    if text.startswith("'"):
        text = text[1:].strip()
    return text


def normalize_order_no(value: Any) -> str:
    """正規化單號：保留 11 碼新單號，舊 7 碼以下數字單號補滿 7 位。"""
    raw = clean_cell_text(value)
    if not raw or raw == "-":
        return ""
    if raw.endswith(".0") and raw[:-2].isdigit():
        raw = raw[:-2]
    if raw.isdigit() and len(raw) < 7:
        raw = raw.zfill(7)
    if set(raw) == {"0"}:
        return ""
    return raw


def itf_to_jan13(barcode: str) -> str:
    """若輸入為 14 位純數字 ITF 碼，自動轉換為 13 位 JAN 碼；其餘原樣返回。"""
    if not barcode:
        return ""
    cleaned = str(barcode).strip()
    if len(cleaned) == 14 and cleaned.isdigit():
        jan_core = cleaned[1:13]
        odd_sum = sum(int(jan_core[i]) for i in range(0, 12, 2))
        even_sum = sum(int(jan_core[i]) for i in range(1, 12, 2))
        total = odd_sum + (even_sum * 3)
        check_digit = (10 - (total % 10)) % 10
        return jan_core + str(check_digit)
    return cleaned


def parse_eta_date(date_text: str) -> Tuple[Optional[datetime.date], Optional[str]]:
    """
    解析預計入庫日 (YYYY/MM/DD 或 YYYY-MM-DD)。
    回傳 (date_obj, error_code)，error_code 為 None / 'format' / 'invalid' / 'past'。
    """
    cleaned = str(date_text or "").strip().replace("/", "-")
    match = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", cleaned)
    if not match:
        return None, "format"
    year, month, day = match.groups()
    try:
        parsed = datetime.date(int(year), int(month), int(day))
    except ValueError:
        return None, "invalid"
    if parsed < datetime.date.today():
        return None, "past"
    return parsed, None


def parse_expiry_date(date_text: str) -> Tuple[Optional[str], bool]:
    """
    解析有效期限，支援 YYYY/MM/DD、YYYY-MM-DD、YYYY/MM、YYYY-MM。
    空字串視為合法（回傳 ("", True)）。
    """
    cleaned_raw = str(date_text or "").strip()
    if not cleaned_raw:
        return "", True

    cleaned = cleaned_raw.replace("/", "-")
    match_ymd = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", cleaned)
    if match_ymd:
        year, month, day = match_ymd.groups()
        try:
            validated = datetime.date(int(year), int(month), int(day))
            return validated.strftime("%Y/%m/%d"), True
        except ValueError:
            return None, False

    match_ym = re.match(r"^(\d{4})-(\d{1,2})$", cleaned)
    if match_ym:
        year, month = match_ym.groups()
        try:
            m_int = int(month)
            if 1 <= m_int <= 12:
                return f"{int(year)}/{m_int:02d}", True
        except ValueError:
            pass
    return None, False


MANIFEST_CSV_ALIASES: Dict[str, str] = {
    "JANコード": "jan_code",
    "JAN條碼": "jan_code",
    "JAN 條碼": "jan_code",
    "JAN碼": "jan_code",
    "JAN Code": "jan_code",
    "商品名": "name_ja",
    "商品名稱": "name_ja",
    "品名": "name_ja",
    "預計應到數量": "expected_count",
    "預計數量": "expected_count",
    "予定数": "expected_count",
    "預計箱數": "expected_cases",
    "應到箱數": "expected_cases",
    "予定箱数": "expected_cases",
    "箱入數": "pcs_per_case",
    "入數": "pcs_per_case",
    "入数": "pcs_per_case",
}

INVENTORY_CSV_ALIASES: Dict[str, str] = {
    "JANコード": "jan_code",
    "JAN條碼": "jan_code",
    "JAN 條碼": "jan_code",
    "JAN碼": "jan_code",
    "JAN Code": "jan_code",
    "商品名": "name_ja",
    "商品名稱": "name_ja",
    "品名": "name_ja",
    "貨位": "location",
    "ロケーション": "location",
    "有效期限": "expiry",
    "效期": "expiry",
    "賞味期限": "expiry",
    "庫存數": "stock",
    "庫存數量": "stock",
    "庫存": "stock",
    "在庫数": "stock",
}


def read_normalized_csv(uploaded_file: Any, alias_map: Dict[str, str]) -> pd.DataFrame:
    """讀取 CSV（支援 UTF-8 BOM 與多語系別名表頭），全部先以字串讀入避免 JAN 失真。"""
    df = pd.read_csv(uploaded_file, dtype=str, encoding="utf-8-sig").fillna("")
    cleaned_cols = [str(col).replace("\ufeff", "").strip() for col in df.columns]
    df.columns = [alias_map.get(col, col) for col in cleaned_cols]
    return df


def _pick_best_barcode_text(results: Any) -> Optional[str]:
    """從 zxingcpp 辨識結果中優先挑出純數字商品條碼（JAN/ITF/UPC），否則取第一筆。"""
    if not results:
        return None
    texts = [str(r.text).strip() for r in results if getattr(r, "text", None)]
    texts = [t for t in texts if t]
    if not texts:
        return None
    for text in texts:
        if text.isdigit() and len(text) in (8, 12, 13, 14):
            return text
    return texts[0]


def decode_barcode_from_image(image_file: Any) -> Tuple[Optional[str], Optional[str]]:
    """
    從手機相機拍攝的影像中辨識一維/二維條碼（支援 JAN-13、14 碼 ITF 等）。
    回傳 (decoded_text, error_message)：
      - 成功：(barcode_str, None)
      - 照片中未辨識到條碼：(None, None)
      - 套件未安裝或影像讀取異常：(None, error_msg)
    """
    try:
        from PIL import Image, ImageOps
        import zxingcpp
    except ImportError as err:
        return None, f"缺少條碼辨識套件（請確認 requirements.txt 已安裝 Pillow 與 zxing-cpp）: {err}"

    try:
        if hasattr(image_file, "seek"):
            image_file.seek(0)
        img = ImageOps.exif_transpose(Image.open(image_file))
    except Exception as err:
        return None, f"無法讀取相機影像: {err}"

    # 第 1 輪：原圖直接辨識
    best = _pick_best_barcode_text(zxingcpp.read_barcodes(img))
    if best:
        return best, None

    # 第 2 輪：灰階 + 自動對比強化（改善反光或低對比一維條碼）
    try:
        gray = ImageOps.autocontrast(img.convert("L"))
        best = _pick_best_barcode_text(zxingcpp.read_barcodes(gray))
        if best:
            return best, None
    except Exception:
        gray = None

    # 第 3 輪：裁切畫面中央對準框區域（排除包裝周圍雜訊文字干擾）
    try:
        base_img = gray if gray is not None else img
        w, h = base_img.size
        crop_box = (int(w * 0.05), int(h * 0.18), int(w * 0.95), int(h * 0.82))
        cropped = base_img.crop(crop_box)
        best = _pick_best_barcode_text(zxingcpp.read_barcodes(cropped))
        if best:
            return best, None
    except Exception:
        pass

    # 第 4 輪：高解析度手機照片適度縮圖再辨識（降低雜訊與輕微失焦影響）
    try:
        if img.width > 1200:
            ratio = 1000.0 / float(img.width)
            resized = (gray if gray is not None else img).resize(
                (1000, max(1, int(img.height * ratio)))
            )
            best = _pick_best_barcode_text(zxingcpp.read_barcodes(resized))
            if best:
                return best, None
    except Exception:
        pass

    return None, None


