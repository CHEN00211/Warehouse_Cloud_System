"""到貨驗收系統主入口（Streamlit App）。"""

from __future__ import annotations

from typing import Any, Dict

import streamlit as st
import streamlit.components.v1 as components

import sheets_repo as repo
from i18n import bi, get_texts
from views.tab_inventory import render_tab_inventory
from views.tab_receiving import render_tab_receiving
from views.tab_upload import render_tab_upload


# 1. 頁面設定（必須是第一個 Streamlit 指令）
st.set_page_config(page_title="到貨驗收系統", layout="wide")


def _inject_mobile_friendly_css() -> None:
    """優化手機 / PDA 觸控體驗：縮小頂部留白、加大按鈕與表單操作區、膠囊導覽樣式。"""
    st.markdown(
        """
        <style>
        /* 留出 Streamlit 頂部固定列高度避免標題被截斷 */
        .block-container {
            padding-top: 3.6rem !important;
            padding-bottom: 2.5rem !important;
            padding-left: 1rem !important;
            padding-right: 1rem !important;
        }
        /* 精簡主標題字距並確保不被上緣裁切 */
        h1 {
            font-size: 1.55rem !important;
            line-height: 1.4 !important;
            margin-top: 0 !important;
            margin-bottom: 0.5rem !important;
            padding-top: 0.15rem !important;
        }
        h2, h3 {
            margin-top: 0.4rem !important;
            margin-bottom: 0.4rem !important;
        }
        /* 按鈕符合 44px 觸控標準，單手好按不誤觸 */
        div.stButton > button,
        div.stDownloadButton > button {
            min-height: 44px !important;
            font-weight: 600 !important;
            border-radius: 8px !important;
        }
        /* 輸入框高度加大，方便手機點選與 PDA 確認焦點 */
        div[data-testid="stTextInput"] input,
        div[data-testid="stNumberInput"] input {
            min-height: 42px !important;
            font-size: 16px !important;
        }
        /* 頂部水平導覽 Radio 改為清晰膠囊分段樣式 */
        div[role="radiogroup"][aria-orientation="horizontal"] {
            gap: 8px !important;
            flex-wrap: wrap !important;
        }
        div[role="radiogroup"][aria-orientation="horizontal"] > label {
            border: 1px solid rgba(128, 128, 128, 0.35);
            border-radius: 8px;
            padding: 8px 14px !important;
            margin-right: 0 !important;
            min-height: 42px;
            display: inline-flex;
            align-items: center;
        }
        /* 精簡資訊摘要卡片 */
        .wh-summary-bar {
            display: flex;
            flex-wrap: wrap;
            gap: 8px 18px;
            padding: 10px 14px;
            border-radius: 8px;
            border: 1px solid rgba(128, 128, 128, 0.25);
            background-color: rgba(128, 128, 128, 0.08);
            font-size: 14px;
            line-height: 1.5;
            margin-bottom: 8px;
        }
        .wh-summary-item strong {
            font-weight: 600;
        }
        .wh-item-title {
            font-size: 1.05rem;
            font-weight: 700;
            margin-bottom: 4px;
            line-height: 1.4;
        }
        .wh-item-meta {
            font-size: 0.9rem;
            opacity: 0.82;
            margin-bottom: 8px;
        }
        /* 限制後鏡頭與內建相機預覽尺寸，避免佔滿手機畫面 */
        iframe[title*="back_camera_input"] {
            max-width: 340px !important;
            max-height: 230px !important;
            border-radius: 10px !important;
        }
        div[data-testid="stCameraInput"] {
            max-width: 340px !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _install_clear_cache_guard() -> None:
    """
    防止 PDA 刷條碼焦點不在輸入框時誤觸 Streamlit 的 'C' (Clear caches) 快捷鍵。
    採單例註冊避免每次 rerun 重複建立監聽器，也不會無差別隱藏一般 Dialog。
    """
    components.html(
        """
        <script>
        (function () {
            const parentWin = window.parent;
            if (!parentWin || parentWin.__warehouseClearCacheGuardInstalled) {
                return;
            }
            parentWin.__warehouseClearCacheGuardInstalled = true;
            const doc = parentWin.document;

            // 1. 攔截非輸入框狀態下按 'c' / 'C' 觸發 Clear caches 彈窗
            doc.addEventListener("keydown", function (e) {
                if (e.ctrlKey || e.metaKey || e.altKey) return;
                if (e.key !== "c" && e.key !== "C") return;
                const active = doc.activeElement;
                const tag = active ? active.tagName.toLowerCase() : "";
                const isTyping = tag === "input" || tag === "textarea" || (active && active.isContentEditable);
                if (!isTyping) {
                    e.stopImmediatePropagation();
                    e.preventDefault();
                }
            }, true);

            // 2. 保底：僅在真的出現 "Clear caches" 彈窗時自動關閉，不動其他 Dialog
            const observer = new MutationObserver(function () {
                const dialogs = doc.querySelectorAll('div[role="dialog"]');
                dialogs.forEach(function (modal) {
                    if (modal.textContent && modal.textContent.includes("Clear caches")) {
                        const buttons = modal.querySelectorAll("button");
                        for (const btn of buttons) {
                            const txt = (btn.textContent || "").toLowerCase();
                            if (txt.includes("cancel")) {
                                btn.click();
                                return;
                            }
                        }
                        if (buttons.length > 0) {
                            buttons[0].click();
                        }
                    }
                });
            });
            observer.observe(doc.body, { childList: true, subtree: true });
        })();
        </script>
        """,
        height=0,
    )


def get_manifest_orders(force_refresh: bool = False, show_spinner: bool = True) -> Dict[str, Any]:
    """
    統一管理 Manifest 快取：
    - 避免單次頁面刷新重複打多次 Google Sheets API。
    - 遇到 429 或短暫斷線時自動退回上一次快取，不讓頁面崩潰。
    """
    lang = st.session_state.get("lang", "zh")
    need_refresh = (
        force_refresh
        or "manifest_orders_cache" not in st.session_state
        or st.session_state.get("manifest_orders_need_refresh", False)
    )
    if need_refresh:
        try:
            if show_spinner:
                with st.spinner(bi(lang, "正在從 Google Sheets 同步雲端數據...", "クラウドデータを同期中...")):
                    st.session_state["manifest_orders_cache"] = repo.load_manifest_orders()
            else:
                st.session_state["manifest_orders_cache"] = repo.load_manifest_orders()
            st.session_state["manifest_orders_need_refresh"] = False
        except Exception as err:
            st.session_state["manifest_orders_need_refresh"] = False
            if "manifest_orders_cache" not in st.session_state:
                st.session_state["manifest_orders_cache"] = {}
                if show_spinner:
                    st.error(
                        bi(
                            lang,
                            f"雲端同步失敗，請稍後重試：{err}",
                            f"クラウド同期に失敗しました。しばらくしてから再試行してください：{err}",
                        )
                    )
            elif show_spinner:
                st.warning(
                    bi(
                        lang,
                        "偵測到 Google 雲端流量繁忙，已暫時維持目前快取資料，可稍後再按刷新按鈕。",
                        "Google 側のアクセスが混雑しているため、一時的にキャッシュを表示しています。少し時間を置いて更新してください。",
                    )
                )

    return st.session_state["manifest_orders_cache"]


def main() -> None:
    _inject_mobile_friendly_css()
    _install_clear_cache_guard()

    # 語系與系統維護操作收進側邊欄，讓手機主畫面空間最大化
    if "lang" not in st.session_state:
        st.session_state["lang"] = "zh"

    with st.sidebar:
        lang_choice = st.selectbox(
            "言語 / 語言切換",
            ["繁體中文", "日本語"],
            index=0 if st.session_state["lang"] == "zh" else 1,
            key="sidebar_lang_select",
        )
        lang = "zh" if lang_choice == "繁體中文" else "ja"
        st.session_state["lang"] = lang
        t = get_texts(lang)

        st.markdown("---")
        reboot_label = f"Reboot / {t['reboot_btn']}" if lang == "zh" else "Reboot"
        if st.button(reboot_label, key="btn_global_reboot", use_container_width=True):
            st.cache_data.clear()
            st.cache_resource.clear()
            st.session_state.clear()
            st.rerun()

    st.title(t["title"])

    # 主導航列（以穩定內部鍵值切換，避免語系切換時跑回第一頁）
    tab_labels = {
        "upload": t["nav_upload"],
        "receiving": t["nav_receiving"],
        "inventory": t["nav_inventory"],
    }
    active_tab = st.radio(
        t["nav_label"],
        options=["upload", "receiving", "inventory"],
        format_func=lambda key: tab_labels[key],
        key="nav_radio_slot",
        horizontal=True,
        label_visibility="collapsed",
    )

    st.markdown("---")

    if active_tab == "upload":
        render_tab_upload(lang=lang, get_manifest_orders=get_manifest_orders)
    elif active_tab == "receiving":
        render_tab_receiving(lang=lang, get_manifest_orders=get_manifest_orders)
    elif active_tab == "inventory":
        render_tab_inventory(lang=lang)
    else:
        st.info(bi(lang, "請選擇功能分頁", "メニューを選択してください"))


if __name__ == "__main__":
    main()

