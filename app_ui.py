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
    need_refresh = (
        force_refresh
        or "manifest_orders_cache" not in st.session_state
        or st.session_state.get("manifest_orders_need_refresh", False)
    )
    if need_refresh:
        try:
            if show_spinner:
                with st.spinner("正在從 Google Sheets 同步雲端數據..."):
                    st.session_state["manifest_orders_cache"] = repo.load_manifest_orders()
            else:
                st.session_state["manifest_orders_cache"] = repo.load_manifest_orders()
            st.session_state["manifest_orders_need_refresh"] = False
        except Exception as err:
            st.session_state["manifest_orders_need_refresh"] = False
            if "manifest_orders_cache" not in st.session_state:
                st.session_state["manifest_orders_cache"] = {}
                if show_spinner:
                    st.error(f"雲端同步失敗，請稍後重試：{err}")
            elif show_spinner:
                st.warning(
                    "⚠️ 偵測到 Google 雲端流量繁忙，已暫時維持目前快取資料，可稍後再按刷新按鈕。"
                )

    return st.session_state["manifest_orders_cache"]


def main() -> None:
    _install_clear_cache_guard()

    # 語系切換
    if "lang" not in st.session_state:
        st.session_state["lang"] = "zh"

    lang_choice = st.sidebar.selectbox(
        "Language / 語言切換",
        ["繁體中文", "日本語"],
        index=0 if st.session_state["lang"] == "zh" else 1,
        key="sidebar_lang_select",
    )
    lang = "zh" if lang_choice == "繁體中文" else "ja"
    st.session_state["lang"] = lang
    t = get_texts(lang)

    st.title(t["title"])

    # 全域重新同步按鈕
    col_reboot, _ = st.columns([1, 3])
    with col_reboot:
        if st.button(f"Reboot App / {t['reboot_btn']}", key="btn_global_reboot"):
            st.cache_data.clear()
            st.cache_resource.clear()
            st.session_state.clear()
            st.rerun()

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

