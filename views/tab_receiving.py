"""Tab 2：PDA 條碼盲刷、手動挑選商品、手機後鏡頭掃碼、多 Lot/效期輸入與防誤觸歸檔。"""

from __future__ import annotations

import html
from typing import Any, Callable, Dict, List, Optional

import pandas as pd
import streamlit as st

import sheets_repo as repo
from components.rear_camera import rear_camera_input
from i18n import bi, get_texts
from utils import (
    VERIFIED_STATUSES,
    decode_barcode_from_image,
    itf_to_jan13,
    normalize_jan,
    parse_expiry_date,
    to_int,
)


def _init_pda_state() -> None:
    defaults = {
        "pda_key": 0,
        "pda_current_verified_jan": "",
        "pda_temp_name_ja": "",
        "pda_temp_expected_count": 0,
        "pda_temp_pcs_per_case": 1,
        "pda_show_dup_warning": False,
        "pda_error_msg": "",
        "pda_cam_warning": "",
        "pda_last_selected_order": "",
        "pda_confirm_archive_order": "",
        "pda_manual_pick_counter": 0,
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


def _clear_pda_selection() -> None:
    st.session_state.pda_current_verified_jan = ""
    st.session_state.pda_temp_name_ja = ""
    st.session_state.pda_temp_expected_count = 0
    st.session_state.pda_temp_pcs_per_case = 1
    st.session_state.pda_show_dup_warning = False
    st.session_state.pda_error_msg = ""


def _find_main_row_for_jan(order_rows: List[Dict[str, Any]], target_jan: str) -> Optional[Dict[str, Any]]:
    matched = [r for r in order_rows if normalize_jan(r.get("jan_code")) == target_jan]
    if not matched:
        return None
    for row in matched:
        if not row.get("is_sub_row"):
            return row
    return matched[0]


def _is_jan_verified(order_rows: List[Dict[str, Any]], target_jan: str) -> bool:
    return any(
        normalize_jan(r.get("jan_code")) == target_jan and r.get("status") in VERIFIED_STATUSES
        for r in order_rows
    )


def render_tab_receiving(
    lang: str,
    get_manifest_orders: Callable[..., Dict[str, Any]],
) -> None:
    _init_pda_state()
    t = get_texts(lang)

    if st.session_state.get("pda_success_msg"):
        st.success(st.session_state["pda_success_msg"])
        st.session_state["pda_success_msg"] = ""

    orders = get_manifest_orders(False)
    active_orders = [
        o_no for o_no in sorted(orders.keys(), reverse=True) if not orders[o_no].get("archived_order")
    ]

    if not active_orders:
        st.info(t["no_manifest_msg"])
        return

    placeholder_text = bi(lang, "請選擇入庫單號", "伝票番号を選択してください")
    order_options = [placeholder_text] + active_orders

    col_sel, col_sync = st.columns([3.5, 1])
    with col_sel:
        selected_order = st.selectbox(
            t["order_no"],
            options=order_options,
            index=0,
            key="tab2_receiving_order_select",
        )
    with col_sync:
        st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
        if st.button(bi(lang, "刷新單據", "伝票更新"), key="tab2_refresh_btn", use_container_width=True):
            get_manifest_orders(True)
            st.rerun()

    # 若切換單號，自動清除上一張單的待輸入與結案確認狀態
    if st.session_state.pda_last_selected_order != selected_order:
        st.session_state.pda_last_selected_order = selected_order
        st.session_state.pda_confirm_archive_order = ""
        _clear_pda_selection()

    if selected_order == placeholder_text:
        return

    current_doc = orders.get(selected_order, {})
    current_info = current_doc.get("info", {})
    current_rows: List[Dict[str, Any]] = current_doc.get("rows", [])

    # 預先計算進度與各 JAN 彙總實到數
    jan_total_actual: Dict[str, int] = {}
    jan_first_order: Dict[str, int] = {}
    main_rows_list: List[Dict[str, Any]] = []
    order_seq = 0
    for row in current_rows:
        c_jan = normalize_jan(row.get("jan_code"))
        if not row.get("is_sub_row"):
            main_rows_list.append(row)
            if c_jan not in jan_first_order:
                jan_first_order[c_jan] = order_seq
                order_seq += 1
        if row.get("status") in VERIFIED_STATUSES:
            jan_total_actual[c_jan] = jan_total_actual.get(c_jan, 0) + to_int(row.get("actual_count", 0), 0)

    total_main_count = len(main_rows_list)
    verified_main_count = sum(1 for r in main_rows_list if r.get("status") in VERIFIED_STATUSES)
    unverified_main_count = max(0, total_main_count - verified_main_count)
    diff_main_count = sum(
        1
        for r in main_rows_list
        if r.get("status") in VERIFIED_STATUSES
        and to_int(r.get("expected_count", 0), 0) != jan_total_actual.get(normalize_jan(r.get("jan_code")), 0)
    )

    # ==========================================================
    # 單據精簡摘要卡片 + 驗收進度條
    # ==========================================================
    vendor_txt = html.escape(str(current_info.get("vendor", "-")))
    eta_txt = html.escape(str(current_info.get("expected_delivery", "-")))
    op_txt = html.escape(str(current_info.get("operator", "-")))

    st.markdown(
        f"""
        <div class="wh-summary-bar">
            <span class="wh-summary-item"><strong>{bi(lang, "供應商", "仕入先")}：</strong>{vendor_txt}</span>
            <span class="wh-summary-item"><strong>{bi(lang, "預計入庫", "納品予定日")}：</strong>{eta_txt}</span>
            <span class="wh-summary-item"><strong>{bi(lang, "操作人員", "担当者")}：</strong>{op_txt}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    progress_ratio = (verified_main_count / total_main_count) if total_main_count > 0 else 0.0
    progress_label = bi(
        lang,
        f"驗收進度：{verified_main_count} / {total_main_count} 品項（剩餘 {unverified_main_count} 項未點收"
        + (f"，差異 {diff_main_count} 項" if diff_main_count else "")
        + "）",
        f"検収進捗：{verified_main_count} / {total_main_count} 品目（未検収 {unverified_main_count} 件"
        + (f"・差異 {diff_main_count} 件" if diff_main_count else "")
        + "）",
    )
    st.progress(progress_ratio, text=progress_label)

    # ==========================================================
    # 商品帶入區：PDA 盲刷 + 手動挑選商品 + 手機後鏡頭掃碼
    # ==========================================================
    def _process_scanned_barcode(raw_barcode: str, allow_spinner: bool = False) -> None:
        target_jan = normalize_jan(itf_to_jan13(raw_barcode))
        if not target_jan:
            return

        order_rows_for_lookup = current_rows
        matched_main = _find_main_row_for_jan(order_rows_for_lookup, target_jan)

        if matched_main is None:
            refreshed = get_manifest_orders(True, allow_spinner)
            order_rows_for_lookup = refreshed.get(selected_order, {}).get("rows", [])
            matched_main = _find_main_row_for_jan(order_rows_for_lookup, target_jan)

        if matched_main is not None:
            pcs_val = to_int(matched_main.get("pcs_per_case", 1), 1)
            st.session_state.pda_current_verified_jan = target_jan
            st.session_state.pda_temp_name_ja = matched_main.get("name_ja", "-")
            st.session_state.pda_temp_expected_count = to_int(matched_main.get("expected_count", 0), 0)
            st.session_state.pda_temp_pcs_per_case = pcs_val if pcs_val > 0 else 1
            st.session_state.pda_show_dup_warning = _is_jan_verified(order_rows_for_lookup, target_jan)
            st.session_state.pda_error_msg = ""
        else:
            st.session_state.pda_current_verified_jan = "ERROR_NOT_FOUND"
            st.session_state.pda_error_msg = f"{t['jan_not_found']} ({target_jan})"
            st.session_state.pda_show_dup_warning = False

    def handle_pda_scan() -> None:
        current_key = f"pda_input_slot_{selected_order}_{st.session_state.pda_key}"
        raw_input = str(st.session_state.get(current_key, "")).strip()
        if raw_input:
            _process_scanned_barcode(raw_input, allow_spinner=False)
        st.session_state.pda_key += 1

    # 準備手動挑選清單（未點收排前面，已點收排後面）
    unverified_choices: List[tuple[str, str]] = []
    verified_choices: List[tuple[str, str]] = []
    for r in main_rows_list:
        c_jan = normalize_jan(r.get("jan_code"))
        c_name = str(r.get("name_ja", "-"))
        short_name = c_name if len(c_name) <= 28 else c_name[:28] + "..."
        exp_val = to_int(r.get("expected_count", 0), 0)
        if r.get("status") in VERIFIED_STATUSES:
            tag = bi(lang, "已點收", "済")
            verified_choices.append((c_jan, f"[{tag}] {c_jan} | {short_name} ({exp_val})"))
        else:
            tag = bi(lang, "未點收", "未")
            unverified_choices.append((c_jan, f"[{tag}] {c_jan} | {short_name} ({exp_val})"))

    manual_choices = unverified_choices + verified_choices
    manual_placeholder = bi(lang, "條碼刷不到時可由此直接選商品...", "バーコード読取不可時はここから選択...")
    manual_label_to_jan = {label: jan for jan, label in manual_choices}
    manual_pick_key = f"tab2_manual_pick_{selected_order}_{st.session_state.pda_manual_pick_counter}"

    def handle_manual_pick() -> None:
        picked = st.session_state.get(manual_pick_key, manual_placeholder)
        picked_jan = manual_label_to_jan.get(picked)
        if picked_jan:
            _process_scanned_barcode(picked_jan, allow_spinner=False)
            st.session_state.pda_manual_pick_counter += 1

    col_scan, col_pick = st.columns([1.2, 1.3])
    with col_scan:
        st.text_input(
            t["scan_jan"],
            placeholder=bi(lang, "使用 PDA 刷條碼或手動輸入後按 Enter", "PDAスキャンまたは入力してEnter"),
            key=f"pda_input_slot_{selected_order}_{st.session_state.pda_key}",
            on_change=handle_pda_scan,
        )
    with col_pick:
        st.selectbox(
            bi(lang, "手動挑選商品", "リストから商品を選択"),
            options=[manual_placeholder] + [label for _, label in manual_choices],
            index=0,
            key=manual_pick_key,
            on_change=handle_manual_pick,
        )

    use_camera = st.toggle(
        bi(lang, "使用手機後鏡頭掃條碼", "スマホ背面カメラでバーコード読取"),
        key="tab2_use_camera",
    )
    if use_camera:
        cam_status_slot = st.empty()
        last_cam_id_key = "tab2_last_cam_id"
        cam_result = rear_camera_input(
            label=bi(lang, "拍照掃碼", "撮影して読取"),
            hint=bi(
                lang,
                "預設後鏡頭：將條碼對準畫面中央（距離約 15 公分），點一下畫面即可拍照辨識。",
                "背面カメラ：バーコードを中央に合わせ（約15cm）、画面をタップして撮影・読取します。",
            ),
            key="tab2_rear_cam_fixed",
        )
        if cam_result is not None:
            camera_img, capture_id = cam_result
            if capture_id != st.session_state.get(last_cam_id_key):
                st.session_state[last_cam_id_key] = capture_id
                decoded_barcode, decode_err = decode_barcode_from_image(camera_img)
                if decode_err:
                    st.session_state.pda_cam_warning = decode_err
                elif not decoded_barcode:
                    st.session_state.pda_cam_warning = bi(
                        lang,
                        "已收到照片，但未能辨識到條碼。請讓條碼水平對準畫面中央、距離約 15～20 公分後重拍。",
                        "写真を受信しましたがバーコードを読み取れませんでした。中央に水平に合わせ約15〜20cm離して再撮影してください。",
                    )
                else:
                    st.session_state.pda_cam_warning = ""
                    _process_scanned_barcode(decoded_barcode, allow_spinner=True)
                    st.rerun()

        if st.session_state.get("pda_cam_warning"):
            cam_status_slot.warning(st.session_state["pda_cam_warning"])
            st.session_state["pda_cam_warning"] = ""

    if st.session_state.get("pda_current_verified_jan") == "ERROR_NOT_FOUND":
        st.error(st.session_state.pda_error_msg.replace("！", ""))
        st.session_state.pda_current_verified_jan = ""

    # ==========================================================
    # 驗收輸入卡片（手機兩列式排版，支援多 Lot / 效期）
    # ==========================================================
    current_jan = st.session_state.get("pda_current_verified_jan", "")
    if current_jan and current_jan != "ERROR_NOT_FOUND":
        total_expected = to_int(st.session_state.get("pda_temp_expected_count", 0), 0)
        final_per_val = to_int(st.session_state.get("pda_temp_pcs_per_case", 1), 1)
        if final_per_val <= 0:
            final_per_val = 1

        with st.container(border=True):
            col_head, col_close = st.columns([4, 1])
            with col_head:
                safe_name = html.escape(str(st.session_state.pda_temp_name_ja))
                st.markdown(
                    f"<div class='wh-item-title'>{safe_name}</div>"
                    f"<div class='wh-item-meta'>JAN: <code>{html.escape(current_jan)}</code> &nbsp;|&nbsp; "
                    f"{bi(lang, '預計應到數', '予定数')}: <strong>{total_expected}</strong></div>",
                    unsafe_allow_html=True,
                )
            with col_close:
                if st.button(bi(lang, "取消", "閉じる"), key=f"dlg_close_{selected_order}_{current_jan}", use_container_width=True):
                    _clear_pda_selection()
                    st.rerun()

            if st.session_state.pda_show_dup_warning:
                st.warning(t["dup_warning"].replace("？", "").replace("！", ""))

            row_count_key = f"dlg_rows_{selected_order}_{current_jan}"
            if row_count_key not in st.session_state:
                st.session_state[row_count_key] = 1

            def update_actual_quantity(box_key: str, per_val: int, act_key: str) -> None:
                current_box = to_int(st.session_state.get(box_key, 0), 0)
                st.session_state[act_key] = int(current_box * per_val)

            final_box_val = total_expected // final_per_val if final_per_val > 0 else total_expected
            collected_rows_data: List[Dict[str, Any]] = []

            for idx in range(st.session_state[row_count_key]):
                with st.container(border=True):
                    if st.session_state[row_count_key] > 1:
                        st.caption(bi(lang, f"批號組合 {idx + 1}", f"ロット組み合わせ {idx + 1}"))

                    box_widget_key = f"dlg_box_widget_{selected_order}_{current_jan}_{idx}"
                    per_widget_key = f"dlg_per_widget_{selected_order}_{current_jan}_{idx}"
                    act_widget_key = f"dlg_act_widget_{selected_order}_{current_jan}_{idx}"
                    lot_widget_key = f"dlg_lot_{selected_order}_{current_jan}_{idx}"
                    exp_widget_key = f"dlg_exp_{selected_order}_{current_jan}_{idx}"

                    if per_widget_key not in st.session_state:
                        st.session_state[per_widget_key] = int(final_per_val)
                    if box_widget_key not in st.session_state:
                        st.session_state[box_widget_key] = int(final_box_val if idx == 0 else 0)
                    if act_widget_key not in st.session_state:
                        default_act = (
                            total_expected
                            if (idx == 0 and final_box_val * final_per_val != total_expected)
                            else int(st.session_state[box_widget_key] * st.session_state[per_widget_key])
                        )
                        st.session_state[act_widget_key] = int(default_act)

                    # 第 1 列：數量區（箱入數 / 箱數 / 驗收數量）
                    col_per, col_box, col_act = st.columns([1, 1, 1.2])
                    with col_per:
                        r_per_case = st.number_input(
                            bi(lang, "箱入數", "入数"),
                            min_value=0,
                            step=1,
                            key=per_widget_key,
                            disabled=True,
                        )
                    with col_box:
                        r_cases = st.number_input(
                            bi(lang, "箱數", "箱数"),
                            min_value=0,
                            step=1,
                            key=box_widget_key,
                            on_change=update_actual_quantity,
                            args=(box_widget_key, final_per_val, act_widget_key),
                        )
                    with col_act:
                        r_actual = st.number_input(
                            t["actual"],
                            min_value=0,
                            step=1,
                            key=act_widget_key,
                        )

                    # 第 2 列：批號與效期區
                    col_lot, col_exp = st.columns(2)
                    with col_lot:
                        r_lot = st.text_input(
                            t["lot_no_label"],
                            value="",
                            placeholder=bi(lang, "輸入 Lot 批次", "ロット番号を入力"),
                            key=lot_widget_key,
                        )
                    with col_exp:
                        r_expiry = st.text_input(
                            t["expiry"],
                            value="",
                            placeholder="2026/12/31",
                            key=exp_widget_key,
                        )

                    collected_rows_data.append(
                        {
                            "actual": int(r_actual),
                            "lot": r_lot,
                            "expiry": r_expiry,
                            "cases": int(r_cases),
                            "pcs_per_case": int(r_per_case),
                        }
                    )

            col_btn1, col_btn2 = st.columns([1.4, 1])
            with col_btn1:
                submit_btn = st.button(
                    t["submit"],
                    use_container_width=True,
                    type="primary",
                    key=f"dlg_sub_btn_{selected_order}_{current_jan}",
                )
            with col_btn2:
                add_row_label = bi(lang, "+ 增加期限與批次", "+ ロット欄を追加")
                if st.button(
                    add_row_label,
                    use_container_width=True,
                    key=f"dlg_add_btn_{selected_order}_{current_jan}",
                ):
                    st.session_state[row_count_key] += 1
                    st.rerun()

            if submit_btn:
                is_all_rows_valid = True
                error_message_to_show = ""
                validated_rows: List[Dict[str, Any]] = []

                for row_idx, row_data in enumerate(collected_rows_data):
                    c_lot = str(row_data["lot"]).strip()
                    c_exp = str(row_data["expiry"]).strip()

                    if not c_lot and not c_exp:
                        is_all_rows_valid = False
                        error_message_to_show = bi(
                            lang,
                            f"第 {row_idx + 1} 組錯誤：批次與有效期限不能同時空白",
                            f"第 {row_idx + 1} 組エラー：ロット番号と賞味期限を同時に空白にすることはできません",
                        )
                        break

                    standard_expiry, date_ok = parse_expiry_date(c_exp)
                    if not date_ok or standard_expiry is None:
                        is_all_rows_valid = False
                        error_message_to_show = t["date_err"]
                        break

                    validated_rows.append(
                        {
                            "actual": row_data["actual"],
                            "lot": c_lot,
                            "expiry": standard_expiry,
                            "cases": row_data["cases"],
                            "pcs_per_case": row_data["pcs_per_case"],
                        }
                    )

                if not is_all_rows_valid:
                    st.error(error_message_to_show)
                else:
                    try:
                        with st.spinner(bi(lang, "正在安全回寫至雲端...", "クラウドへ保存中...")):
                            repo.save_receiving_verification(
                                order_no=selected_order,
                                jan_code=current_jan,
                                validated_rows=validated_rows,
                            )

                        total_created_rows = st.session_state.get(row_count_key, 1)
                        for row_idx in range(total_created_rows):
                            for key_to_clean in (
                                f"dlg_box_widget_{selected_order}_{current_jan}_{row_idx}",
                                f"dlg_per_widget_{selected_order}_{current_jan}_{row_idx}",
                                f"dlg_act_widget_{selected_order}_{current_jan}_{row_idx}",
                                f"dlg_lot_{selected_order}_{current_jan}_{row_idx}",
                                f"dlg_exp_{selected_order}_{current_jan}_{row_idx}",
                            ):
                                st.session_state.pop(key_to_clean, None)

                        st.session_state[row_count_key] = 1
                        _clear_pda_selection()
                        st.session_state["manifest_orders_need_refresh"] = True
                        st.session_state["pda_success_msg"] = f"{t['success']} ({current_jan})"
                        st.rerun()
                    except Exception as cloud_err:
                        st.error(f"{bi(lang, '雲端持久化失敗', 'クラウド保存失敗')}: {cloud_err}")

    # ==========================================================
    # 驗收進度報表（水平快速篩選）
    # ==========================================================
    st.markdown("---")
    filter_opt_all = t["filter_all"]
    filter_opt_pending = bi(lang, "僅顯示未點收", "未検収のみ")
    filter_opt_short = bi(lang, "僅顯示數量差異", "差異ありのみ")

    filter_mode = st.radio(
        t["filter_mode"],
        [filter_opt_all, filter_opt_pending, filter_opt_short],
        horizontal=True,
        label_visibility="collapsed",
        key=f"tab2_filter_{selected_order}",
    )

    if lang == "zh":
        jan_col, name_col, req_col, act_col, short_col, lot_col, exp_col, status_col = (
            "JAN 條碼",
            "商品名稱",
            "預計應到",
            "實到數量",
            "差異",
            "Lot 批次",
            "有效期限",
            "狀態",
        )
    else:
        jan_col, name_col, req_col, act_col, short_col, lot_col, exp_col, status_col = (
            "JAN Code",
            "商品名",
            "予定数",
            "納品数",
            "差異",
            "ロット番号",
            "賞味期限",
            "ステータス",
        )

    receiving_report_list: List[Dict[str, Any]] = []
    for row in current_rows:
        c_jan = normalize_jan(row.get("jan_code"))
        is_sub = bool(row.get("is_sub_row"))
        val_expected = to_int(row.get("expected_count", 0), 0)
        val_actual = to_int(row.get("actual_count", 0), 0)
        is_verified = row.get("status") in VERIFIED_STATUSES

        if is_sub:
            calc_expected = 0
            calc_shortage = 0
        else:
            calc_expected = val_expected
            calc_shortage = val_expected - jan_total_actual.get(c_jan, 0)

        if is_verified:
            if not is_sub and calc_shortage != 0:
                item_status = t["status_diff"]
            else:
                item_status = t["status_done"]
        else:
            item_status = t["status_pending"]

        if filter_mode == filter_opt_pending and (is_sub or is_verified):
            continue
        if filter_mode == filter_opt_short and (is_sub or not is_verified or calc_shortage == 0):
            continue

        receiving_report_list.append(
            {
                jan_col: c_jan,
                name_col: row.get("name_ja", "-"),
                req_col: calc_expected,
                act_col: val_actual,
                short_col: calc_shortage,
                lot_col: row.get("lot_no", ""),
                exp_col: row.get("expiry", ""),
                status_col: item_status,
                "_sort_idx": jan_first_order.get(c_jan, 999999),
                "_sort_sub": 1 if is_sub else 0,
            }
        )

    if receiving_report_list:
        df_receiving = (
            pd.DataFrame(receiving_report_list)
            .sort_values(by=["_sort_idx", "_sort_sub"], ascending=[True, True], kind="stable")
            .drop(columns=["_sort_idx", "_sort_sub"])
        )
        st.dataframe(df_receiving, use_container_width=True, hide_index=True)
    else:
        st.info(bi(lang, "無符合目前過濾條件的項目。", "該当する項目がありません。"))

    # ==========================================================
    # 防誤觸二次確認：完成本單驗貨歸檔
    # ==========================================================
    st.markdown("---")
    archive_btn_label = bi(
        lang,
        "完成本單驗貨（移至歷史存檔）",
        "検収完了（履歴に移動）",
    )
    if st.button(
        archive_btn_label,
        type="primary",
        use_container_width=True,
        key=f"archive_order_btn_{selected_order}",
    ):
        st.session_state.pda_confirm_archive_order = selected_order

    if st.session_state.pda_confirm_archive_order == selected_order:
        if unverified_main_count > 0:
            st.warning(
                bi(
                    lang,
                    f"防呆警示：本單尚有 {unverified_main_count} 筆品項未完成驗貨，確定仍要結案並移至 Archive 嗎？",
                    f"確認：未検収の商品が {unverified_main_count} 件残っています。このまま検収完了にして Archive へ移動しますか？",
                )
            )
        else:
            st.info(
                bi(
                    lang,
                    f"本單共 {total_main_count} 筆品項已全數點收，確定結案並移至 Archive 嗎？",
                    f"全 {total_main_count} 件の検収が完了しています。Archive へ移動しますか？",
                )
            )

        col_arc_yes, col_arc_no = st.columns(2)
        if col_arc_yes.button(
            bi(lang, "確認結案歸檔", "はい、完了して移動"),
            type="primary",
            use_container_width=True,
            key=f"archive_confirm_yes_{selected_order}",
        ):
            try:
                with st.spinner(bi(lang, "正在歸檔至 Archive...", "Archive へ移動中...")):
                    repo.archive_manifest_order(selected_order)
                _clear_pda_selection()
                st.session_state.pda_confirm_archive_order = ""
                st.session_state.pop("tab2_receiving_order_select", None)
                st.session_state["manifest_orders_need_refresh"] = True
                st.session_state["pda_success_msg"] = bi(
                    lang,
                    f"單據 {selected_order} 已移至雲端【Archive】歷史存檔分頁，並已於【Manifest】標記結案！",
                    f"伝票 {selected_order} を【Archive】へ移動し、検収完了として記録しました！",
                )
                st.rerun()
            except Exception as err:
                st.error(f"{bi(lang, '結案歸檔失敗', 'アーカイブ失敗')}: {err}")
        if col_arc_no.button(
            bi(lang, "取消返回", "キャンセル"),
            use_container_width=True,
            key=f"archive_confirm_no_{selected_order}",
        ):
            st.session_state.pda_confirm_archive_order = ""
            st.rerun()
