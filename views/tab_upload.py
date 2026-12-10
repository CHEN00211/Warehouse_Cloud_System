"""Tab 1：上傳到貨明細、上傳盤點明細、未入庫單據一覽與防誤觸軟刪除。"""

from __future__ import annotations

from typing import Any, Callable, Dict, List

import pandas as pd
import streamlit as st

import sheets_repo as repo
from i18n import bi, get_texts
from utils import (
    INVENTORY_CSV_ALIASES,
    MANIFEST_CSV_ALIASES,
    VERIFIED_STATUSES,
    normalize_jan,
    parse_eta_date,
    read_normalized_csv,
    to_int,
)


def _init_tab1_state() -> None:
    defaults = {
        "f_op_name": "",
        "f_vendor_name": "",
        "f_eta_date": "",
        "t1_form_key": 0,
        "t4_form_key": 0,
        "t1_confirm_delete_order": "",
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


def render_tab_upload(
    lang: str,
    get_manifest_orders: Callable[..., Dict[str, Any]],
) -> None:
    _init_tab1_state()
    t = get_texts(lang)

    if st.session_state.get("t1_success_msg"):
        st.success(st.session_state["t1_success_msg"])
        st.session_state["t1_success_msg"] = ""
    if st.session_state.get("t1_inv_success_msg"):
        st.success(st.session_state["t1_inv_success_msg"])
        st.session_state["t1_inv_success_msg"] = ""

    # 以分頁切換「到貨上傳」與「盤點上傳」，縮短手機畫面捲動距離
    sub_tab_manifest, sub_tab_inventory = st.tabs(
        [
            bi(lang, "上傳到貨明細", "入庫予定データの取り込み"),
            bi(lang, "上傳盤點明細", "棚卸データのインポート"),
        ]
    )

    # ==========================================================
    # 子分頁 1：上傳到貨明細
    # ==========================================================
    with sub_tab_manifest:
        with st.container(border=True):
            col_imp1, col_imp2, col_imp3 = st.columns(3)
            with col_imp1:
                operator_name = st.text_input(
                    t["op_name_label"],
                    value=st.session_state.f_op_name,
                    key=f"op_input_slot_{st.session_state.t1_form_key}",
                )
            with col_imp2:
                vendor_name = st.text_input(
                    t["vendor_name_label"],
                    value=st.session_state.f_vendor_name,
                    key=f"vn_input_slot_{st.session_state.t1_form_key}",
                )
            with col_imp3:
                eta_date_input = st.text_input(
                    t["eta_date_label"],
                    value=st.session_state.f_eta_date,
                    placeholder="2026/12/31",
                    key=f"eta_input_slot_{st.session_state.t1_form_key}",
                )

            uploaded_file = st.file_uploader(
                bi(
                    lang,
                    "上傳到貨明細 CSV（欄位：jan_code, name_ja, expected_count, expected_cases, pcs_per_case）",
                    "入庫予定CSVをアップロード（jan_code, name_ja, expected_count, expected_cases, pcs_per_case）",
                ),
                type=["csv"],
                key=f"csv_uploader_slot_{st.session_state.t1_form_key}",
            )
            submit_upload_btn = st.button(
                t["btn_upload_label"],
                type="primary",
                use_container_width=True,
                key=f"btn_submit_slot_{st.session_state.t1_form_key}",
            )

        if submit_upload_btn:
            st.session_state.f_op_name = operator_name
            st.session_state.f_vendor_name = vendor_name
            st.session_state.f_eta_date = eta_date_input

            parsed_eta, eta_err = parse_eta_date(eta_date_input)
            if not operator_name.strip() or not vendor_name.strip() or uploaded_file is None or eta_err == "format":
                st.error(t["warning_missing"])
            elif eta_err == "invalid":
                st.error(t["warning_date_invalid"])
            elif eta_err == "past":
                st.error(t["warning_past_date"])
            else:
                assert parsed_eta is not None
                final_eta_str = parsed_eta.strftime("%Y/%m/%d")
                try:
                    df_upload = read_normalized_csv(uploaded_file, MANIFEST_CSV_ALIASES)
                    required_cols = ["jan_code", "name_ja", "expected_count", "expected_cases", "pcs_per_case"]
                    if not all(col in df_upload.columns for col in required_cols):
                        st.error(t["err_csv_header"])
                    else:
                        items_by_jan: Dict[str, Dict[str, Any]] = {}
                        for _, row in df_upload.iterrows():
                            jan_key = normalize_jan(row["jan_code"])
                            if not jan_key:
                                continue
                            items_by_jan[jan_key] = {
                                "jan_code": jan_key,
                                "name_ja": str(row["name_ja"]).strip() or "-",
                                "expected_count": to_int(row["expected_count"], 0),
                                "expected_cases": to_int(row["expected_cases"], 0),
                                "pcs_per_case": to_int(row["pcs_per_case"], 0),
                            }

                        items_list = list(items_by_jan.values())
                        if not items_list:
                            st.error(bi(lang, "錯誤：CSV 中沒有有效的商品資料", "エラー：CSVに有効な商品データがありません"))
                        else:
                            with st.spinner(bi(lang, "正在上傳至 Google Sheets...", "Google Sheets にアップロード中...")):
                                auto_order_no = repo.create_manifest_order(
                                    operator=operator_name.strip(),
                                    vendor=vendor_name.strip(),
                                    expected_delivery=final_eta_str,
                                    items=items_list,
                                )

                            st.session_state["t1_success_msg"] = f"{t['success_msg_prefix']}: {auto_order_no}"
                            st.session_state.f_op_name = ""
                            st.session_state.f_vendor_name = ""
                            st.session_state.f_eta_date = ""
                            st.session_state.t1_form_key += 1
                            st.session_state["manifest_orders_need_refresh"] = True
                            st.rerun()
                except Exception as err:
                    st.error(f"{bi(lang, '雲端上傳失敗', 'アップロード失敗')}: {err}")

    # ==========================================================
    # 子分頁 2：上傳盤點明細
    # ==========================================================
    with sub_tab_inventory:
        with st.container(border=True):
            col_inv_up1, col_inv_up2 = st.columns(2)
            with col_inv_up1:
                inv_sheet_id = st.text_input(
                    bi(lang, "盤點單號 (必填)", "棚卸番号 (必須)"),
                    key=f"inv_sheet_id_input_t1_move_{st.session_state.t4_form_key}",
                ).strip()
            with col_inv_up2:
                inv_operator = st.text_input(
                    bi(lang, "盤點人員 (必填)", "担当者 (必須)"),
                    key=f"inv_operator_input_t1_move_{st.session_state.t4_form_key}",
                ).strip()

            uploaded_inv_file = st.file_uploader(
                bi(
                    lang,
                    "上傳盤點明細 CSV（欄位：jan_code, name_ja, location, expiry, stock）",
                    "棚卸明細CSVをアップロード（jan_code, name_ja, location, expiry, stock）",
                ),
                type=["csv"],
                key=f"uploaded_inv_file_uploader_t1_move_{st.session_state.t4_form_key}",
            )

            submit_inv_btn = st.button(
                bi(lang, "確認導入盤點明細", "棚卸明細を登録"),
                type="primary",
                use_container_width=True,
                key="submit_new_inv_sheet_btn_t1_move",
            )

        if submit_inv_btn:
            if not inv_sheet_id or not inv_operator or uploaded_inv_file is None:
                st.error(
                    bi(
                        lang,
                        "錯誤：請填寫盤點單號、人員並上傳 CSV 檔案",
                        "エラー：棚卸番号、担当者、CSVファイルを入力・添付してください",
                    )
                )
            else:
                try:
                    df_inv_upload = read_normalized_csv(uploaded_inv_file, INVENTORY_CSV_ALIASES)
                    required_inv_cols = ["jan_code", "name_ja", "location", "expiry", "stock"]
                    if not all(col in df_inv_upload.columns for col in required_inv_cols):
                        st.error(
                            bi(
                                lang,
                                "CSV欄位錯誤，必須包含: jan_code, name_ja, location, expiry, stock",
                                "CSVヘッダー不正: jan_code, name_ja, location, expiry, stock",
                            )
                        )
                    else:
                        inv_items: List[Dict[str, Any]] = []
                        for _, row in df_inv_upload.iterrows():
                            jan_val = normalize_jan(row["jan_code"])
                            if not jan_val:
                                continue
                            inv_items.append(
                                {
                                    "jan_code": jan_val,
                                    "name_ja": str(row["name_ja"]).strip(),
                                    "location": str(row["location"]).strip(),
                                    "expiry": str(row["expiry"]).strip(),
                                    "stock": to_int(row["stock"], 0),
                                }
                            )

                        if not inv_items:
                            st.error(bi(lang, "錯誤：CSV 中沒有有效的盤點資料", "エラー：CSVに有効な棚卸データがありません"))
                        else:
                            with st.spinner(bi(lang, "正在導入盤點明細...", "棚卸データを登録中...")):
                                repo.upload_tab4_sheet(inv_sheet_id, inv_operator, inv_items)

                            st.session_state.pop("t4_cached_data", None)
                            st.session_state.t4_form_key += 1
                            st.session_state["t1_inv_success_msg"] = bi(
                                lang,
                                f"成功導入盤點明細：{inv_sheet_id}",
                                f"棚卸明細 {inv_sheet_id} が登録されました",
                            )
                            st.rerun()
                except Exception as err:
                    st.error(f"{bi(lang, '解析或上傳錯誤', '解析・登録エラー')}: {err}")

    # ==========================================================
    # 未入庫單據一覽與防誤觸軟刪除
    # ==========================================================
    st.markdown("---")
    col_hist_title, col_hist_refresh = st.columns([3, 1])
    with col_hist_title:
        st.subheader(t["history_title"])
    with col_hist_refresh:
        if st.button(bi(lang, "重新整理", "一覧更新"), key="t1_refresh_manifest_btn", use_container_width=True):
            get_manifest_orders(True)
            st.rerun()

    orders = get_manifest_orders(False)
    history_data: List[Dict[str, Any]] = []
    active_orders: List[str] = []

    display_idx = 1
    for o_no in sorted(orders.keys(), reverse=True):
        doc = orders[o_no]
        if doc.get("archived_order"):
            continue

        main_rows = [r for r in doc.get("rows", []) if not r.get("is_sub_row")]
        if not main_rows:
            continue

        active_orders.append(o_no)
        total_items = len(main_rows)
        verified_items = sum(1 for r in main_rows if r.get("status") in VERIFIED_STATUSES)
        info = doc.get("info", {})

        if verified_items == total_items:
            grid_status = bi(lang, "全數驗收", "全数検収")
        elif verified_items > 0:
            grid_status = bi(lang, "部分驗收", "一部検収")
        else:
            grid_status = bi(lang, "未驗收", "未検収")

        if lang == "zh":
            history_data.append(
                {
                    "序號": display_idx,
                    "入庫單號": o_no,
                    "供應商": info.get("vendor", "-"),
                    "預計入庫日": info.get("expected_delivery", "-"),
                    "操作人員": info.get("operator", "-"),
                    "驗收進度": f"{verified_items} / {total_items}",
                    "狀態": grid_status,
                }
            )
        else:
            history_data.append(
                {
                    "項番": display_idx,
                    "伝票番号": o_no,
                    "仕入先": info.get("vendor", "-"),
                    "納品予定日": info.get("expected_delivery", "-"),
                    "担当者": info.get("operator", "-"),
                    "検収進捗": f"{verified_items} / {total_items}",
                    "ステータス": grid_status,
                }
            )
        display_idx += 1

    if history_data:
        st.dataframe(pd.DataFrame(history_data), use_container_width=True, hide_index=True)

        with st.expander(bi(lang, "刪除未入庫單據", "未納品伝票を削除"), expanded=bool(st.session_state.t1_confirm_delete_order)):
            col_del1, col_del2 = st.columns([3, 1])
            with col_del1:
                target_to_delete = st.selectbox(
                    t["del_select_label"],
                    options=active_orders,
                    key="delete_order_select",
                    label_visibility="collapsed",
                )
            with col_del2:
                if st.button(bi(lang, "刪除單據", "削除"), use_container_width=True, key="t1_req_delete_order_btn"):
                    st.session_state.t1_confirm_delete_order = target_to_delete

            if st.session_state.t1_confirm_delete_order:
                pending_del = st.session_state.t1_confirm_delete_order
                st.warning(
                    bi(
                        lang,
                        f"確定要刪除入庫單 {pending_del} 嗎？刪除後此單將從未入庫清單中隱藏。",
                        f"入庫伝票 {pending_del} を削除しますか？",
                    )
                )
                c_yes, c_no = st.columns(2)
                if c_yes.button(t["del_btn_label"], type="primary", use_container_width=True, key="t1_confirm_del_yes"):
                    try:
                        with st.spinner(bi(lang, "正在刪除單據...", "伝票を削除中...")):
                            repo.soft_delete_manifest_order(pending_del)
                        st.session_state.t1_confirm_delete_order = ""
                        st.session_state.pop("delete_order_select", None)
                        st.session_state["manifest_orders_need_refresh"] = True
                        st.session_state["t1_success_msg"] = bi(
                            lang,
                            f"單據 {pending_del} 已成功刪除！",
                            f"伝票 {pending_del} が正常に削除されました！",
                        )
                        st.rerun()
                    except Exception as err:
                        st.error(f"{bi(lang, '刪除失敗', '削除失敗')}: {err}")
                if c_no.button(bi(lang, "取消", "キャンセル"), use_container_width=True, key="t1_confirm_del_no"):
                    st.session_state.t1_confirm_delete_order = ""
                    st.rerun()
    else:
        st.info(t["no_manifest_msg"])

