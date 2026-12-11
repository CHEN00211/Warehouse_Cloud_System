"""雙語（繁體中文 / 日本語）字典與輔助函式。"""

from __future__ import annotations

from typing import Dict

I18N: Dict[str, Dict[str, str]] = {
    "zh": {
        "title": "到貨驗收系統",
        "nav_label": "系統功能導航",
        "nav_upload": "上傳明細",
        "nav_receiving": "PDA驗收",
        "nav_inventory": "實體盤點",
        "reboot_btn": "重新同步雲端",
        "order_no": "入庫單號",
        "scan_jan": "JAN Code",
        "jan_not_found": "警告：此 JAN 碼不在本入貨清單中",
        "dup_warning": "警告：此條碼已點收過，狀態為 [已點收驗收]，是否進行覆蓋回寫",
        "expected": "預計應到數量",
        "actual": "驗收數量",
        "expiry": "有效期限",
        "submit": "確認提交",
        "date_err": "錯誤：效期格式必須為 YYYY/MM/DD 或 YYYY/MM",
        "success": "驗收成功回寫",
        "filter_mode": "篩選模式",
        "filter_all": "顯示全部",
        "filter_short": "顯示未到貨品項",
        "op_name_label": "操作人員 (必填)",
        "vendor_name_label": "供應商 (必填)",
        "eta_date_label": "預計入庫日 ( 2026/1/1 必填)",
        "btn_upload_label": "確認提交",
        "warning_missing": "錯誤：請填寫操作人員、供應商、預計入庫日並附加 CSV 檔案",
        "warning_past_date": "錯誤：預計入庫日不能是今天之前的日期",
        "warning_date_invalid": "錯誤：輸入的預計入庫日日期數字不合法",
        "err_csv_header": "錯誤：CSV 標頭必須包含 jan_code, name_ja, expected_count, expected_cases, pcs_per_case",
        "history_title": "未入庫單據一覽",
        "del_select_label": "刪除入貨單",
        "del_btn_label": "確認刪除",
        "no_manifest_msg": "目前尚無入庫單資料",
        "success_msg_prefix": "上傳成功",
        "lot_no_label": "Lot 批次",
        "status_done": "驗貨完畢",
        "status_pending": "未點收",
        "status_diff": "數量有差異",
    },
    "ja": {
        "title": "入荷検収システム",
        "nav_label": "メニュー",
        "nav_upload": "データ登録",
        "nav_receiving": "PDA検収",
        "nav_inventory": "実棚卸",
        "reboot_btn": "クラウド再同期",
        "order_no": "伝票番号",
        "scan_jan": "JANコード",
        "jan_not_found": "警告：このJANコードは入荷予定リストに登録されていません。",
        "dup_warning": "注意：この商品はすでに検収済みです。上書き登録しますか？",
        "expected": "入荷予定数",
        "actual": "検収数",
        "expiry": "有効期限",
        "submit": "確定",
        "date_err": "エラー：有効期限は「YYYY/MM/DD」または「YYYY/MM」の形式で入力してください。",
        "success": "検収データを登録しました",
        "filter_mode": "表示切替",
        "filter_all": "すべて表示",
        "filter_short": "未入荷品のみ表示",
        "op_name_label": "担当者（必須）",
        "vendor_name_label": "仕入先（必須）",
        "eta_date_label": "入荷予定日（例：2026/1/1・必須）",
        "btn_upload_label": "登録する",
        "warning_missing": "エラー：担当者・仕入先・入荷予定日を入力し、CSVファイルを添付してください。",
        "warning_past_date": "エラー：入荷予定日には本日以降の日付を入力してください。",
        "warning_date_invalid": "エラー：入力された入荷予定日が正しくありません。",
        "err_csv_header": "エラー：CSVヘッダーに jan_code, name_ja, expected_count, expected_cases, pcs_per_case が必要です。",
        "history_title": "未検収伝票一覧",
        "del_select_label": "削除する伝票番号を選択",
        "del_btn_label": "削除を実行",
        "no_manifest_msg": "未検収の入荷予定データがありません。「データ登録」から登録してください。",
        "success_msg_prefix": "登録完了",
        "lot_no_label": "ロット番号",
        "status_done": "検収完了",
        "status_pending": "未検収",
        "status_diff": "数量差異あり",
    },
}


def get_texts(lang: str) -> Dict[str, str]:
    """取得指定語系的字典，預設回退繁體中文。"""
    return I18N.get(lang, I18N["zh"])


def bi(lang: str, zh: str, ja: str) -> str:
    """簡潔的雙語文字選擇函式。"""
    return zh if lang == "zh" else ja
