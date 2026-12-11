"""Tab 4：實體盤點（進度條、手動挑選商品、後鏡頭掃碼、全寬分頁進度清單與 Excel 匯出）。"""

from __future__ import annotations

import datetime
import html
import io
from typing import Any, Dict, List

import pandas as pd
import streamlit as st

import sheets_repo as repo
from components.rear_camera import rear_camera_input
from i18n import bi
from utils import decode_barcode_from_image, itf_to_jan13, normalize_jan, to_int


def _get_tab4_data(lang: str, force_refresh: bool = False) -> Dict[str, Any]:
    if force_refresh or "t4_cached_data" not in st.session_state:
        try:
            st.session_state["t4_cached_data"] = repo.load_tab4_sheets()
        except Exception as err:
            st.error(bi(lang, f"雲端讀取失敗: {err}", f"クラウド読込エラー：{err}"))
            if "t4_cached_data" not in st.session_state:
                st.session_state["t4_cached_data"] = {"inventory_sheets": {}}
    return st.session_state["t4_cached_data"]


def render_tab_inventory(lang: str) -> None:
    if st.session_state.get("t4_success_msg"):
        st.success(st.session_state["t4_success_msg"])
        st.session_state["t4_success_msg"] = ""

    t4_data = _get_tab4_data(lang, False)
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

    col_select, col_refresh, col_delete = st.columns([3.5, 1, 1])
    with col_select:
        selected_sheet = st.selectbox(
            bi(lang, "選擇盤點表單", "棚卸伝票を選択"),
            options=sorted_sheets,
            key="active_inventory_sheet_selector_t4",
        )
    with col_refresh:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        if st.button(bi(lang, "刷新", "更新"), key="t4_refresh_btn", use_container_width=True):
            _get_tab4_data(lang, True)
            st.rerun()
    with col_delete:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        if st.button(bi(lang, "刪除", "削除"), key="del_btn_t4", use_container_width=True):
            st.session_state["confirm_delete_t4"] = True

    if st.session_state.get("confirm_delete_t4"):
        st.warning(bi(lang, f"確定要刪除盤點單 {selected_sheet} 嗎？", f"棚卸伝票 {selected_sheet} を削除してもよろしいですか？"))
        d_c1, d_c2 = st.columns(2)
        if d_c1.button(bi(lang, "確認刪除", "削除を実行"), type="primary", use_container_width=True, key="confirm_del_btn_t4"):
            try:
                with st.spinner(bi(lang, "正在刪除盤點單...", "棚卸伝票を削除中...")):
                    repo.soft_delete_tab4_sheet(selected_sheet)
                st.session_state["confirm_delete_t4"] = False
                st.session_state.pop("active_inventory_sheet_selector_t4", None)
                st.session_state.pop("t4_cached_data", None)
                st.session_state["t4_success_msg"] = bi(
                    lang,
                    f"盤點單 {selected_sheet} 已刪除！",
                    f"棚卸伝票 {selected_sheet} を削除しました。",
                )
                st.rerun()
            except Exception as err:
                st.error(f"{bi(lang, '刪除失敗', '削除失敗')}: {err}")
        if d_c2.button(bi(lang, "取消", "キャンセル"), use_container_width=True, key="cancel_del_btn_t4"):
            st.session_state["confirm_delete_t4"] = False
            st.rerun()

    if not selected_sheet:
        return

    current_sheet_data = t4_data["inventory_sheets"][selected_sheet]
    inventory_list: List[Dict[str, Any]] = current_sheet_data.get("items", [])
    sheet_info = current_sheet_data.get("info", {})

    total_cnt = len(inventory_list)
    counted_cnt = sum(1 for item in inventory_list if item.get("is_counted", False))
    uncounted_cnt = max(0, total_cnt - counted_cnt)

    # 精簡資訊摘要卡片 + 盤點進度條
    st.markdown(
        f"""
        <div class="wh-summary-bar">
            <span class="wh-summary-item"><strong>{bi(lang, "盤點單號", "棚卸番号")}：</strong>{html.escape(str(selected_sheet))}</span>
            <span class="wh-summary-item"><strong>{bi(lang, "建立時間", "登録日時")}：</strong>{html.escape(str(sheet_info.get("upload_date") or "-"))}</span>
            <span class="wh-summary-item"><strong>{bi(lang, "盤點人員", "担当者")}：</strong>{html.escape(str(sheet_info.get("operator") or "-"))}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.progress(
        (counted_cnt / total_cnt) if total_cnt > 0 else 0.0,
        text=bi(
            lang,
            f"盤點進度：{counted_cnt} / {total_cnt} 筆（剩餘 {uncounted_cnt} 筆未盤點）",
            f"棚卸進捗：{counted_cnt} / {total_cnt} 件（未棚卸 {uncounted_cnt} 件）",
        ),
    )

    # ==========================================================
    # PDA 條碼掃描 + 手動挑選商品 + 手機後鏡頭掃碼
    # ==========================================================
    scan_counter_key = f"scan_counter_{selected_sheet}"
    cam_last_id_key = "t4_last_cam_id"
    cam_jan_key = f"t4_cam_scanned_jan_{selected_sheet}"
    cam_warn_key = f"t4_cam_warn_{selected_sheet}"
    manual_pick_counter_key = f"t4_manual_counter_{selected_sheet}"
    if scan_counter_key not in st.session_state:
        st.session_state[scan_counter_key] = 0
    if cam_jan_key not in st.session_state:
        st.session_state[cam_jan_key] = ""
    if manual_pick_counter_key not in st.session_state:
        st.session_state[manual_pick_counter_key] = 0

    # 建立去重後的商品挑選清單（未盤點優先）
    jan_status_map: Dict[str, Dict[str, Any]] = {}
    for item in inventory_list:
        c_jan = normalize_jan(item.get("jan_code", ""))
        if not c_jan:
            continue
        is_cnt = bool(item.get("is_counted", False))
        if c_jan not in jan_status_map:
            jan_status_map[c_jan] = {
                "name": str(item.get("name_ja", "-")),
                "all_counted": is_cnt,
            }
        elif not is_cnt:
            jan_status_map[c_jan]["all_counted"] = False

    t4_uncounted_opts: List[tuple[str, str]] = []
    t4_counted_opts: List[tuple[str, str]] = []
    for c_jan, meta in jan_status_map.items():
        short_name = meta["name"] if len(meta["name"]) <= 26 else meta["name"][:26] + "..."
        if meta["all_counted"]:
            t4_counted_opts.append((c_jan, f"[{bi(lang, '已盤點', '済')}] {c_jan} | {short_name}"))
        else:
            t4_uncounted_opts.append((c_jan, f"[{bi(lang, '未盤點', '未')}] {c_jan} | {short_name}"))

    t4_manual_opts = t4_uncounted_opts + t4_counted_opts
    t4_manual_placeholder = bi(lang, "條碼刷不到時可由此直接選商品...", "バーコード読取不可時はここから選択...")
    t4_label_to_jan = {lbl: jan for jan, lbl in t4_manual_opts}
    t4_manual_key = f"t4_manual_pick_{selected_sheet}_{st.session_state[manual_pick_counter_key]}"

    def handle_t4_manual_pick() -> None:
        picked_lbl = st.session_state.get(t4_manual_key, t4_manual_placeholder)
        picked_jan = t4_label_to_jan.get(picked_lbl)
        if picked_jan:
            st.session_state[cam_jan_key] = picked_jan
            st.session_state[scan_counter_key] += 1
            st.session_state[manual_pick_counter_key] += 1

    scan_input_key = f"pda_box_{selected_sheet}_{st.session_state[scan_counter_key]}"
    col_scan_t4, col_pick_t4 = st.columns([1.2, 1.3])
    with col_scan_t4:
        scan_input = st.text_input(
            bi(lang, "掃描或輸入條碼 (JAN)", "JANコードをスキャン／入力"),
            placeholder=bi(lang, "PDA 刷條碼或輸入後按 Enter", "PDAスキャンまたは入力"),
            key=scan_input_key,
        )
    with col_pick_t4:
        st.selectbox(
            bi(lang, "手動挑選商品", "リストから商品を選択"),
            options=[t4_manual_placeholder] + [lbl for _, lbl in t4_manual_opts],
            index=0,
            key=t4_manual_key,
            on_change=handle_t4_manual_pick,
        )

    if scan_input.strip():
        st.session_state[cam_jan_key] = ""

    use_camera_t4 = st.toggle(
        bi(lang, "使用手機後鏡頭掃條碼", "スマホ背面カメラでバーコード読取"),
        key="t4_use_camera",
    )
    if use_camera_t4:
        cam_status_slot_t4 = st.empty()
        cam_result_t4 = rear_camera_input(
            label=bi(lang, "拍照掃碼", "撮影して読取"),
            hint=bi(
                lang,
                "預設後鏡頭：將條碼對準畫面中央（距離約 15 公分），點一下畫面即可拍照辨識。",
                "背面カメラ：バーコードを中央に合わせ（約15cm）、画面をタップして撮影・読取します。",
            ),
            key="t4_rear_cam_fixed",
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
                        "已收到照片，但未能辨識到條碼。請讓條碼水平對準畫面中央、距離約 15～20 公分後重拍。",
                        "写真を受信しましたがバーコードを読み取れませんでした。中央に水平に合わせ約15〜20cm離して再撮影してください。",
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
        all_matches_indices: List[int] = []
        for idx, item in enumerate(inventory_list):
            item_jan = normalize_jan(item.get("jan_code", ""))
            if item_jan and (item_jan == scanned_jan or item_jan.lstrip("0") == scanned_jan.lstrip("0")):
                all_matches_indices.append(idx)

        if not all_matches_indices:
            st.error(bi(lang, f"警告：條碼 {scanned_jan} 不在此明細中", f"警告：{scanned_jan} はこの棚卸伝票に登録されていません。"))
            if st.session_state.get(cam_jan_key):
                if st.button(bi(lang, "清除條碼", "クリア"), key=f"t4_clear_missing_jan_{selected_sheet}"):
                    st.session_state[cam_jan_key] = ""
                    st.rerun()
        else:
            with st.container(border=True):
                fallback_unknown = bi(lang, "未知商品", "不明な商品")
                first_name = html.escape(str(inventory_list[all_matches_indices[0]].get("name_ja") or fallback_unknown))
                col_item_head, col_item_clear = st.columns([4, 1])
                with col_item_head:
                    st.markdown(
                        f"<div class='wh-item-title'>{first_name}</div>"
                        f"<div class='wh-item-meta'>JAN: <code>{html.escape(scanned_jan)}</code></div>",
                        unsafe_allow_html=True,
                    )
                with col_item_clear:
                    if st.button(bi(lang, "取消", "閉じる"), key=f"t4_clear_cam_jan_{selected_sheet}", use_container_width=True):
                        st.session_state[cam_jan_key] = ""
                        st.session_state[scan_counter_key] += 1
                        st.rerun()

                input_results: Dict[int, int] = {}
                allow_submit = True
                if len(all_matches_indices) > 1:
                    st.caption(
                        bi(
                            lang,
                            f"此商品共有 {len(all_matches_indices)} 個貨位／效期組合，請分別確認數量：",
                            f"複数のロケーション／有効期限（{len(all_matches_indices)} 件）が登録されています：",
                        )
                    )

                empty_lbl = bi(lang, "無", "なし")
                for m_idx in all_matches_indices:
                    target_item = inventory_list[m_idx]
                    has_counted = bool(target_item.get("is_counted", False))
                    with st.container(border=True):
                        if has_counted:
                            st.warning(bi(lang, "此貨位／效期已完成過盤點，勾選下方核取方塊即可覆蓋修改。", "すでに棚卸済みです。上書きする場合はチェックを入れてください。"))
                        col_det, col_warn = st.columns([1.1, 1.3])
                        with col_det:
                            st.markdown(f"**{bi(lang, '貨位', 'ロケーション')}：** `{target_item.get('location') or empty_lbl}`")
                            st.markdown(f"**{bi(lang, '效期', '有効期限')}：** `{target_item.get('expiry') or empty_lbl}`")
                            st.markdown(f"**{bi(lang, '原系統庫存', 'システム在庫')}：** `{to_int(target_item.get('stock', 0), 0)}`")
                        with col_warn:
                            if has_counted:
                                override_check = st.checkbox(
                                    bi(lang, "確認覆蓋原數據", "既存データを上書きする"),
                                    key=f"pda_override_check_{selected_sheet}_{m_idx}",
                                )
                                if not override_check:
                                    allow_submit = False
                                actual_input = st.number_input(
                                    bi(lang, "重新輸入實盤數", "再入力"),
                                    min_value=0,
                                    value=to_int(target_item.get("actual_stock", 0), 0),
                                    step=1,
                                    key=f"pda_actual_input_retry_{selected_sheet}_{m_idx}",
                                    disabled=not override_check,
                                )
                            else:
                                actual_input = st.number_input(
                                    bi(lang, "實際盤點數量", "実棚数を入力"),
                                    min_value=0,
                                    value=to_int(target_item.get("stock", 0), 0),
                                    step=1,
                                    key=f"pda_actual_input_normal_{selected_sheet}_{m_idx}",
                                )
                            input_results[m_idx] = int(actual_input)

                if st.button(
                    bi(lang, "確認提交盤點數量", "実棚数を確定"),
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

                        for idx_key, qty_val in input_results.items():
                            inventory_list[idx_key]["actual_stock"] = qty_val
                            inventory_list[idx_key]["is_counted"] = True

                        st.session_state[scan_counter_key] += 1
                        st.session_state[cam_jan_key] = ""
                        st.session_state["t4_success_msg"] = bi(
                            lang,
                            f"條碼 {scanned_jan} 盤點資料已確認更新！",
                            f"{scanned_jan} の実棚数を更新しました。",
                        )
                        st.rerun()
                    except Exception as err:
                        st.error(f"{bi(lang, '雲端存檔失敗', '保存失敗')}: {err}")

    # ==========================================================
    # 盤點進度清單（改用全寬分頁切換，手機閱讀不擁擠）
    # ==========================================================
    st.markdown("---")
    uncounted_list: List[Dict[str, Any]] = []
    counted_list: List[Dict[str, Any]] = []

    for item in inventory_list:
        stock_qty = to_int(item.get("stock", 0), 0)
        row_data: Dict[str, Any] = {
            bi(lang, "貨位", "ロケーション"): item.get("location", ""),
            bi(lang, "條碼 (JAN)", "JANコード"): item.get("jan_code", ""),
            bi(lang, "商品品名", "商品名"): item.get("name_ja", ""),
            bi(lang, "有效期限", "有効期限"): item.get("expiry", ""),
            bi(lang, "原庫存", "システム在庫"): stock_qty,
        }
        if item.get("is_counted", False):
            act_qty = to_int(item.get("actual_stock", 0), 0)
            row_data[bi(lang, "實盤數", "実棚数")] = act_qty
            row_data[bi(lang, "差異", "差異")] = act_qty - stock_qty
            counted_list.append(row_data)
        else:
            uncounted_list.append(row_data)

    tab_uncnt, tab_cnt = st.tabs(
        [
            f"{bi(lang, '未盤點品項', '未棚卸品目')} ({len(uncounted_list)})",
            f"{bi(lang, '已盤點品項', '棚卸完了品目')} ({len(counted_list)})",
        ]
    )
    with tab_uncnt:
        if uncounted_list:
            st.dataframe(pd.DataFrame(uncounted_list), use_container_width=True, hide_index=True)
        else:
            st.success(bi(lang, "本張單據所有品項已全數盤點完畢", "すべての品目の棚卸が完了しました"))
    with tab_cnt:
        if counted_list:
            st.dataframe(pd.DataFrame(counted_list), use_container_width=True, hide_index=True)
        else:
            st.info(bi(lang, "暫無已盤點數據", "データなし"))

    # ==========================================================
    # 匯出 Excel
    # ==========================================================
    st.markdown(" ")
    if inventory_list:
        full_report = []
        for item in inventory_list:
            is_cnt = bool(item.get("is_counted", False))
            if lang == "zh":
                full_report.append(
                    {
                        "JAN Code": item.get("jan_code", ""),
                        "商品名": item.get("name_ja", ""),
                        "貨位": item.get("location", ""),
                        "有效期限": item.get("expiry", ""),
                        "原系統庫存": to_int(item.get("stock", 0), 0),
                        "實際盤點數": to_int(item.get("actual_stock", 0), 0) if is_cnt else "未盤點",
                        "狀態": "已盤點" if is_cnt else "未盤點",
                    }
                )
            else:
                full_report.append(
                    {
                        "JANコード": item.get("jan_code", ""),
                        "商品名": item.get("name_ja", ""),
                        "ロケーション": item.get("location", ""),
                        "有効期限": item.get("expiry", ""),
                        "システム在庫": to_int(item.get("stock", 0), 0),
                        "実棚数": to_int(item.get("actual_stock", 0), 0) if is_cnt else "未棚卸",
                        "ステータス": "完了" if is_cnt else "未完了",
                    }
                )
        inv_excel_buffer = io.BytesIO()
        with pd.ExcelWriter(inv_excel_buffer, engine="openpyxl") as writer:
            pd.DataFrame(full_report).to_excel(writer, index=False, sheet_name="棚卸実績")
        st.download_button(
            label=bi(lang, "匯出盤點報表 Excel (.xlsx)", "棚卸レポート Excel出力 (.xlsx)"),
            data=inv_excel_buffer.getvalue(),
            file_name=f"INV_{selected_sheet}_{datetime.date.today().strftime('%Y%m%d')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            key=f"inv_excel_download_t4_{selected_sheet}",
        )
