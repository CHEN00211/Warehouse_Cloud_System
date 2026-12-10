"""Tab 4：實體盤點（安全局部更新列、軟刪除、進度檢視與 Excel 匯出）。"""

from __future__ import annotations

import datetime
import io
from typing import Any, Dict, List

import pandas as pd
import streamlit as st

import sheets_repo as repo
from components.rear_camera import rear_camera_input
from i18n import bi
from utils import decode_barcode_from_image, itf_to_jan13, normalize_jan, to_int


def _get_tab4_data(force_refresh: bool = False) -> Dict[str, Any]:
    if force_refresh or "t4_cached_data" not in st.session_state:
        try:
            st.session_state["t4_cached_data"] = repo.load_tab4_sheets()
        except Exception as err:
            st.error(f"雲端讀取失敗: {err}")
            if "t4_cached_data" not in st.session_state:
                st.session_state["t4_cached_data"] = {"inventory_sheets": {}}
    return st.session_state["t4_cached_data"]


def render_tab_inventory(lang: str) -> None:
    if st.session_state.get("t4_success_msg"):
        st.success(st.session_state["t4_success_msg"])
        st.session_state["t4_success_msg"] = ""

    t4_data = _get_tab4_data(False)

    col_title, col_sync = st.columns([4, 1])
    with col_title:
        st.subheader(bi(lang, "2. 選擇盤點表單", "2. 棚卸明細の選択"))
    with col_sync:
        if st.button(bi(lang, "刷新盤點表", "棚卸更新"), key="t4_refresh_btn", use_container_width=True):
            _get_tab4_data(True)
            st.rerun()

    sheet_options = list(t4_data["inventory_sheets"].keys())
    if not sheet_options:
        st.warning(
            bi(
                lang,
                "目前系統中尚無任何盤點明細，請由「上傳明細」分頁導入您的第一張 CSV 盤點明細",
                "棚卸伝票がありません。「データ登録」タブからインポートしてください。",
            )
        )
        return

    sorted_sheets = sorted([str(opt) for opt in sheet_options if opt], reverse=True)

    col_select, col_delete = st.columns([4, 1])
    with col_select:
        selected_sheet = st.selectbox(
            bi(lang, "請選擇盤點明細", "棚卸明細を選択してください"),
            options=sorted_sheets,
            key="active_inventory_sheet_selector_t4",
        )
    with col_delete:
        st.markdown("<br>", unsafe_allow_html=True)
        if st.button(bi(lang, "刪除", "削除"), key="del_btn_t4", use_container_width=True):
            st.session_state["confirm_delete_t4"] = True

    if st.session_state.get("confirm_delete_t4"):
        st.warning(bi(lang, f"確定要刪除盤點單 {selected_sheet} 嗎？", f"{selected_sheet} を削除しますか？"))
        d_c1, d_c2 = st.columns(2)
        if d_c1.button(bi(lang, "確認刪除", "はい、削除します"), type="primary", key="confirm_del_btn_t4"):
            try:
                with st.spinner(bi(lang, "正在刪除盤點單...", "棚卸明細を削除中...")):
                    repo.soft_delete_tab4_sheet(selected_sheet)
                st.session_state["confirm_delete_t4"] = False
                st.session_state.pop("active_inventory_sheet_selector_t4", None)
                st.session_state.pop("t4_cached_data", None)
                st.session_state["t4_success_msg"] = bi(
                    lang,
                    f"盤點單 {selected_sheet} 已刪除！",
                    f"棚卸明細 {selected_sheet} を削除しました！",
                )
                st.rerun()
            except Exception as err:
                st.error(f"{bi(lang, '刪除失敗', '削除失敗')}: {err}")
        if d_c2.button(bi(lang, "取消", "いいえ"), key="cancel_del_btn_t4"):
            st.session_state["confirm_delete_t4"] = False
            st.rerun()

    if not selected_sheet:
        return

    current_sheet_data = t4_data["inventory_sheets"][selected_sheet]
    inventory_list: List[Dict[str, Any]] = current_sheet_data.get("items", [])
    sheet_info = current_sheet_data.get("info", {})

    st.info(
        f"{bi(lang, '目前操作內容', '選択伝票')}：{selected_sheet} | "
        f"{bi(lang, '建立時間', '登録時間')}：{sheet_info.get('upload_date') or '-'} | "
        f"{bi(lang, '盤點負責人', '担当者')}：{sheet_info.get('operator') or '-'}"
    )

    # ==========================================================
    # PDA 條碼掃描盤點 + iPhone / 手機相機拍照掃碼
    # ==========================================================
    st.markdown(f"### {bi(lang, '掃描條碼', 'バーコードスキャン')}")
    scan_counter_key = f"scan_counter_{selected_sheet}"
    cam_last_id_key = f"t4_last_cam_id_{selected_sheet}"
    cam_jan_key = f"t4_cam_scanned_jan_{selected_sheet}"
    cam_warn_key = f"t4_cam_warn_{selected_sheet}"
    if scan_counter_key not in st.session_state:
        st.session_state[scan_counter_key] = 0
    if cam_jan_key not in st.session_state:
        st.session_state[cam_jan_key] = ""

    scan_input_key = f"pda_box_{selected_sheet}_{st.session_state[scan_counter_key]}"
    scan_input = st.text_input(
        bi(lang, "請將游標停在此處並使用 PDA 刷條碼", "JANコードをスキャンしてください"),
        key=scan_input_key,
    )

    if scan_input.strip():
        st.session_state[cam_jan_key] = ""

    use_camera_t4 = st.toggle(
        bi(lang, "使用手機後鏡頭掃條碼（支援 iPhone）", "スマホ背面カメラでバーコード読取（iPhone対応）"),
        key=f"t4_use_camera_{selected_sheet}",
    )
    if use_camera_t4:
        cam_status_slot_t4 = st.empty()
        cam_result_t4 = rear_camera_input(
            label=bi(lang, "拍照掃碼", "撮影して読取"),
            hint=bi(
                lang,
                "預設後鏡頭：將條碼對準紅線（距離約 15 公分），點畫面或下方「拍照掃碼」即可辨識。",
                "背面カメラ：バーコードを赤線に合わせ（約15cm）、画面または「撮影して読取」をタップしてください。",
            ),
            processing_text=bi(lang, "辨識條碼中...", "バーコード読取中..."),
            flip_label=bi(lang, "切換鏡頭", "カメラ切替"),
            key=f"t4_rear_cam_{selected_sheet}",
        )
        if cam_result_t4 is not None:
            cam_img_t4, capture_id_t4 = cam_result_t4
            if capture_id_t4 != st.session_state.get(cam_last_id_key):
                st.session_state[cam_last_id_key] = capture_id_t4
                decoded_t4, decode_err_t4 = decode_barcode_from_image(cam_img_t4)
                if decode_err_t4:
                    st.session_state[cam_warn_key] = decode_err_t4
                elif not decoded_t4:
                    st.session_state[cam_warn_key] = bi(
                        lang,
                        "已收到照片，但未能辨識到條碼。請讓條碼水平對準紅線、距離約 15～20 公分後重拍。",
                        "写真を受信しましたがバーコードを読み取れませんでした。赤線に水平に合わせ約15〜20cm離して再撮影してください。",
                    )
                else:
                    st.session_state[cam_warn_key] = ""
                    st.session_state[cam_jan_key] = decoded_t4
                    st.rerun()

        if st.session_state.get(cam_warn_key):
            cam_status_slot_t4.warning(st.session_state[cam_warn_key])
            st.session_state[cam_warn_key] = ""

    active_scan_raw = scan_input.strip() or str(st.session_state.get(cam_jan_key, "")).strip()

    if active_scan_raw:
        scanned_jan = normalize_jan(itf_to_jan13(active_scan_raw))
        if st.session_state.get(cam_jan_key):
            col_cam_info, col_cam_clear = st.columns([4, 1])
            with col_cam_info:
                st.caption(bi(lang, f"相機辨識條碼：{scanned_jan}", f"カメラ読取バーコード：{scanned_jan}"))
            with col_cam_clear:
                if st.button(bi(lang, "清除條碼", "クリア"), key=f"t4_clear_cam_jan_{selected_sheet}", use_container_width=True):
                    st.session_state[cam_jan_key] = ""
                    st.rerun()

        all_matches_indices: List[int] = []
        for idx, item in enumerate(inventory_list):
            item_jan = normalize_jan(item.get("jan_code", ""))
            if item_jan and (item_jan == scanned_jan or item_jan.lstrip("0") == scanned_jan.lstrip("0")):
                all_matches_indices.append(idx)

        if not all_matches_indices:
            st.error(bi(lang, f"警告：條碼 {scanned_jan} 不在此明細中", f"警告：{scanned_jan} はこのリストにありません"))
        else:
            st.markdown(f"### {bi(lang, '條碼比對結果', 'バーコード照合結果')}")
            first_name = inventory_list[all_matches_indices[0]].get("name_ja", "未知商品")
            st.warning(f"{bi(lang, '商品品名', '商品名')}： {first_name}")

            input_results: Dict[int, int] = {}
            allow_submit = True
            if len(all_matches_indices) > 1:
                st.markdown(
                    bi(
                        lang,
                        "偵測到此商品有複數貨位或效期組合，請在下方確認並輸入數量：",
                        "複数のロケーションまたは賞味期限が検出されました。数量を入力してください：",
                    )
                )

            for m_idx in all_matches_indices:
                target_item = inventory_list[m_idx]
                has_counted = bool(target_item.get("is_counted", False))
                with st.container(border=True):
                    if has_counted:
                        st.error(bi(lang, "提示：此商品之前已完成盤點！", "注意：この商品は既に棚卸完了しています！"))
                    col_det, col_warn = st.columns(2)
                    with col_det:
                        st.markdown(f"{bi(lang, '貨位', 'ロケーション')}： `{target_item.get('location') or '無'}`")
                        st.markdown(f"{bi(lang, '效期', '使用期限')}： `{target_item.get('expiry') or '無'}`")
                        st.write(f"{bi(lang, '庫存數', '在庫数')}: **{to_int(target_item.get('stock', 0), 0)}**")
                    with col_warn:
                        if has_counted:
                            override_check = st.checkbox(
                                bi(lang, "確認覆蓋原數據", "既存データを上書きする"),
                                key=f"pda_override_check_{selected_sheet}_{m_idx}",
                            )
                            if not override_check:
                                allow_submit = False
                            actual_input = st.number_input(
                                bi(lang, "重新輸入", "再入力"),
                                min_value=0,
                                value=to_int(target_item.get("actual_stock", 0), 0),
                                step=1,
                                key=f"pda_actual_input_retry_{selected_sheet}_{m_idx}",
                                disabled=not override_check,
                            )
                        else:
                            actual_input = st.number_input(
                                bi(lang, "請輸入盤點數量", "実棚数を入力"),
                                min_value=0,
                                value=to_int(target_item.get("stock", 0), 0),
                                step=1,
                                key=f"pda_actual_input_normal_{selected_sheet}_{m_idx}",
                            )
                        input_results[m_idx] = int(actual_input)

            st.markdown(" ")
            if st.button(
                bi(lang, "確認提交", "確定"),
                type="primary",
                use_container_width=True,
                key=f"pda_confirm_all_btn_{selected_sheet}",
                disabled=not allow_submit,
            ):
                updates_payload: List[Dict[str, Any]] = []
                for idx_key, qty_val in input_results.items():
                    item_ref = inventory_list[idx_key]
                    updates_payload.append(
                        {
                            "row_number": item_ref.get("row_number"),
                            "jan_code": item_ref.get("jan_code", ""),
                            "location": item_ref.get("location", ""),
                            "expiry": item_ref.get("expiry", ""),
                            "actual_stock": qty_val,
                        }
                    )

                try:
                    with st.spinner(bi(lang, "正在更新盤點數量...", "棚卸数量を更新中...")):
                        repo.update_tab4_counts(selected_sheet, updates_payload)

                    # 同步更新本地快取，避免多打一次整表讀取
                    for idx_key, qty_val in input_results.items():
                        inventory_list[idx_key]["actual_stock"] = qty_val
                        inventory_list[idx_key]["is_counted"] = True

                    st.session_state[scan_counter_key] += 1
                    st.session_state[cam_jan_key] = ""
                    st.session_state["t4_success_msg"] = bi(
                        lang,
                        "條碼資料已確認更新！",
                        "データが更新されました！",
                    )
                    st.rerun()
                except Exception as err:
                    st.error(f"{bi(lang, '雲端存檔失敗', '保存失敗')}: {err}")

    # ==========================================================
    # 盤點進度動態清單
    # ==========================================================
    st.markdown("---")
    st.markdown(f"### {bi(lang, '盤點進度', '棚卸状況')}")
    uncounted_list: List[Dict[str, Any]] = []
    counted_list: List[Dict[str, Any]] = []

    for item in inventory_list:
        stock_qty = to_int(item.get("stock", 0), 0)
        row_data: Dict[str, Any] = {
            bi(lang, "條碼 (JAN)", "JANコード"): item.get("jan_code", ""),
            bi(lang, "商品品名", "商品名"): item.get("name_ja", ""),
            bi(lang, "貨位", "ロケーション"): item.get("location", ""),
            bi(lang, "有效期限", "賞味期限"): item.get("expiry", ""),
            bi(lang, "在庫數", "実在庫数"): stock_qty,
        }
        if item.get("is_counted", False):
            act_qty = to_int(item.get("actual_stock", 0), 0)
            row_data[bi(lang, "盤點數", "実棚数")] = act_qty
            row_data[bi(lang, "庫存差異", "差異")] = act_qty - stock_qty
            counted_list.append(row_data)
        else:
            uncounted_list.append(row_data)

    col_tab_left, col_tab_right = st.columns(2)
    with col_tab_left:
        st.markdown(f"{bi(lang, '未盤點品項', '未棚卸品目')} ({len(uncounted_list)} {bi(lang, '筆', '件')})")
        if uncounted_list:
            st.dataframe(pd.DataFrame(uncounted_list), use_container_width=True, hide_index=True)
        else:
            st.success(bi(lang, "本張單據所有品項已全數盤點完畢", "すべての品目の棚卸が完了しました"))
    with col_tab_right:
        st.markdown(f"{bi(lang, '已盤點品項', '棚卸完了品目')} ({len(counted_list)} {bi(lang, '筆', '件')})")
        if counted_list:
            st.dataframe(pd.DataFrame(counted_list), use_container_width=True, hide_index=True)
        else:
            st.text(bi(lang, "暫無已盤點數據", "データなし"))

    # ==========================================================
    # 匯出 Excel
    # ==========================================================
    st.markdown(" ")
    if inventory_list:
        full_report = []
        for item in inventory_list:
            is_cnt = bool(item.get("is_counted", False))
            full_report.append(
                {
                    "JAN Code": item.get("jan_code", ""),
                    "商品名": item.get("name_ja", ""),
                    "貨位": item.get("location", ""),
                    "有效期限": item.get("expiry", ""),
                    "原系統庫存": to_int(item.get("stock", 0), 0),
                    "實際盤點數": to_int(item.get("actual_stock", 0), 0) if is_cnt else bi(lang, "未盤點", "未棚卸"),
                    "狀態": bi(lang, "已盤點", "完了") if is_cnt else bi(lang, "未盤點", "未完了"),
                }
            )
        inv_excel_buffer = io.BytesIO()
        with pd.ExcelWriter(inv_excel_buffer, engine="openpyxl") as writer:
            pd.DataFrame(full_report).to_excel(writer, index=False, sheet_name="棚卸実績")
        st.download_button(
            label=bi(lang, "匯出 Excel", "Excel出力"),
            data=inv_excel_buffer.getvalue(),
            file_name=f"INV_{selected_sheet}_{datetime.date.today().strftime('%Y%m%d')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key=f"inv_excel_download_t4_{selected_sheet}",
        )

