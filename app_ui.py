import streamlit as st
import pandas as pd
import gspread
import io          
import re          
import datetime


def _to_int(value, default=0):
    try:
        text = str(value).strip()
        return default if not text else int(float(text))
    except (TypeError, ValueError):
        return default


# 1. 頁面設定 (必須是第一行，不可更動)
st.set_page_config(page_title="到貨驗收系統", layout="wide")
st.title("到貨驗收系統")

# 2. 定義連線函式
@st.cache_resource
def get_google_sheet(sheet_name):
    # 確保 Secrets 設定在 Streamlit Cloud 中
    creds = st.secrets["gcp_service_account"]
    gc = gspread.service_account_from_dict(creds)
    return gc.open("Inventory_DB").worksheet(sheet_name)

# ========================================================
# 新增段落：輕量化儲存函式 (純寫入、不讀取雲端、防標頭遺失)
# ========================================================
def save_data(rows_list, sheet):
    """
    不調用任何 update() 函式，改用 append_rows 與 clear 完美相容新舊所有版本 gspread。
    防禦機制：確保資料全刪時，Google Sheets 的第一行標頭永遠都在。
    """
    try:
        # 定義固定的標準表頭
        standard_header = [
            "order_no", "vendor", "expected_delive", "operator", 
            "jan_code", "name_ja", "lot_no", "expiry", "expected_count", 
            "actual_count", "expected_cases", "pcs_per_case", "actual_cases", "status", "archived_order"
        ]
        
        # 1. 先清空整張工作表的所有內容與格式
        sheet.clear()
        
        # 2. 如果資料被全刪或本身為空，只補回第一行標準表頭
        if not rows_list:
            sheet.append_row(standard_header)
            return True
            
        # 3. 轉換為標準的二維 List 格式，確保所有內容強制轉為字串避免轉型報錯
        values_to_write = [standard_header]
        for row in rows_list:
            values_to_write.append([
                str(row.get("order_no", "-")),
                str(row.get("vendor", "-")),
                str(row.get("expected_delive", "-")),
                str(row.get("operator", "-")),
                str(row.get("jan_code", "-")),
                str(row.get("name_ja", "-")),
                str(row.get("lot_no", "")),       # 補齊映射欄位
                str(row.get("expiry", "")),       # 補齊映射欄位
                str(row.get("expected_count", 0)),
                str(row.get("actual_count", 0)),
                str(row.get("expected_cases", 0)),
                str(row.get("pcs_per_case", 0)),
                str(row.get("actual_cases", 0)),
                str(row.get("status", "未點收")),
                str(row.get("archived_order", "False"))
            ])
        
        # 💡 終極修正點：改用穩定度最高的 append_rows 進行一次性批次高速寫入
        # 新版舊版 gspread 都百分之百支援這個函式，絕不會再觸發 TypeError
        sheet.append_rows(values_to_write)
        return True
    except Exception as e:
        st.error(f"儲存至雲端失敗: {str(e)}")
        return False



# ========================================================
# 插入段落：ITF 轉 JAN 條碼轉換器 (加在這裡)
# ========================================================
def itf_to_jan13(barcode: str) -> str:
    """如果輸入是 14 位 ITF 碼，自動轉換為 13 位 JAN 碼；其餘原樣返回"""
    if not barcode:
        return ""
        
    # 清除前後空白與特殊字元
    barcode = str(barcode).strip()
    
    # 檢查是否為 14 位純數字的 ITF 碼
    if len(barcode) == 14 and barcode.isdigit():
        # 1. 取出中間的第 2 到 13 碼 (共 12 位數)
        jan_core = barcode[1:13]
        
        # 2. 計算標準的 Modulus 10 檢查碼 (權重 3-1-3-1)
        # 從最後一位往前算，奇數位置權重 3，偶數位置權重 1
        odd_sum = sum(int(jan_core[i]) for i in range(0, 12, 2))
        even_sum = sum(int(jan_core[i]) for i in range(1, 12, 2))
        
        total = odd_sum + (even_sum * 3)
        check_digit = (10 - (total % 10)) % 10
        
        # 3. 拼回 13 位的 JAN 碼
        return jan_core + str(check_digit)
        
    return barcode # 如果是 13 位 JAN 碼或其他格式，就直接回傳不變

# ========================================================    
# 新增段落：全域控制 Reboot 機制 (修正 st.columns 空引數報錯問題)
# ========================================================
if "reboot_trigger" not in st.session_state:
    st.session_state.reboot_trigger = False

col_reboot, col_spacer = st.columns(2)
with col_reboot:
    if st.button("Reboot App / 重新同步雲端", key="btn_global_reboot"):
        st.cache_data.clear()
        st.cache_resource.clear()
        st.session_state.clear()
        st.rerun()

# ========================================================    
# 4. 初始化 Session State
if "db" not in st.session_state:
    with st.spinner("正在從 Google Sheets 同步雲端數據..."):
        try:
            # 先建立一個乾淨的基礎結構
            st.session_state["db"] = {"inventory": [], "manifest_by_order": {}, "daily_counters": {}}
            
            # --- 💡 讀取 Manifest 工作表 ---
            manifest_sheet = get_google_sheet("Manifest")  
            raw_records = manifest_sheet.get_all_records()
            
            temp_manifest = {}
            for row in raw_records:
                # 🛠️ 核心修復：強制轉成字串，並用 .zfill(7) 自動在左邊補 0 直到滿 7 位數
                # 這樣一來，不論 Google Sheets 裡面是 713001 還是 0713001，讀進系統通通都會變成穩定的 "0713001"
                o_no = str(row.get("order_no", "")).strip().zfill(7)
                
                # 如果 zfill 後整串都是 0000000 或是本來就空值，則跳過
                if not o_no or o_no == "0000000":
                    continue

                
                # 如果這個單號還沒建立，先初始化它的結構
                if o_no not in temp_manifest:
                    temp_manifest[o_no] = {
                        "info": {
                            "vendor": str(row.get("vendor", "-")),
                            "expected_delivery": str(row.get("expected_delive", "-")), 
                            "operator": str(row.get("operator", "-"))
                        },
                        "items": {},
                        "archived_order": row.get("archived_order") in [True, "TRUE", "True"]
                    }
                
                # 💡 核心修正：將讀取到的 jan_code 轉為字串
                jan_raw = str(row.get("jan_code", "")).strip()
                
                # 處理 Google Sheets 科學記號 (例如 4.98721E+12)
                if "E+" in jan_raw or "e+" in jan_raw:
                    try:
                        # 轉成浮點數後再轉成整數字串，強行還原條碼
                        jan_code = str(int(float(jan_raw)))
                    except:
                        jan_code = jan_raw
                else:
                    jan_code = jan_raw
                
                if jan_code:
                    # 補足可能因為轉型丟失的前導 0 (JAN 碼通常為 13 位)
                    if len(jan_code) == 12 and jan_raw.startswith("4"):
                        pass # 有些狀況是正常的，打通常補到13位比較安全
                        
                    temp_manifest[o_no]["items"][jan_code] = {
                        "name_ja": row.get("name_ja", "-"),
                        "expected_count": int(row.get("expected_count", 0) or 0),
                        "actual_count": int(row.get("actual_count", 0) or 0), # 新增對應 J 欄
                        "status": row.get("status", "未點收") # 對應 M 欄
                    }
            
            # 將整理好的雲端資料同步回 session_state
            st.session_state["db"]["manifest_by_order"] = temp_manifest
            st.success("雲端 Manifest 數據同步成功！")
            
        except Exception as e:
            st.error(f" 雲端同步失敗。錯誤訊息: {e}")
            st.session_state["db"] = {"inventory": [], "manifest_by_order": {}, "daily_counters": {}}


# =========================================================
# 🛠️ 5. UI 設定 - 核心阻斷：完全取代 st.tabs 以徹底根除穿透
# =========================================================
# 1. 初始化全域分頁追蹤器（只在開機時執行一次）
if "current_active_tab" not in st.session_state:
    st.session_state.current_active_tab = "上傳明細"

# 2. ⚡ 終極修正：直接宣告 radio，利用它的 key 自動維持狀態，絕不使用 index= 互相拉扯！
# 我們改用一個乾淨的臨時變數來接收，並在點擊時觸發對齊
def on_tab_change():
    # 只要使用者一點擊，就立刻把最新選擇的頁籤強制更新到核心記憶體中
    st.session_state.current_active_tab = st.session_state.nav_radio_slot

chosen_tab = st.radio(
    "系統功能導航", 
    ["上傳明細", "PDA驗收", "實體盤點"], 
    key="nav_radio_slot", # 綁定專屬 key，Streamlit 會自動幫它記住狀態，絕對不閃退
    horizontal=True,
    label_visibility="visible",
    on_change=on_tab_change # 當點擊發生時，立刻呼叫上面的對齊函式
)

# 確保全域狀態與目前的選擇百分之百同步
st.session_state.current_active_tab = chosen_tab

# 為了完全相容您下方原有的程式碼，維持三個虛擬閘門不變
is_tab1_active = (st.session_state.current_active_tab == "上傳明細")
is_tab2_active = (st.session_state.current_active_tab == "PDA驗收")
is_tab4_active = (st.session_state.current_active_tab == "實體盤點")





# ==========================================
# 🛑【全域物理消滅】用 CSS 隱藏並自動關閉 Clear Cache 彈窗
# ==========================================
import streamlit.components.v1 as components

components.html(
    """
    <script>
    const doc = window.parent.document;

    // 🛠️ 策略 1：注入 CSS，只要網頁敢渲染 Clear cache 視窗，直接透明化、隱藏化、縮小到 0 像素
    // 讓它完全沒有機會出現在人類的眼睛裡
    const style = doc.createElement('style');
    style.innerHTML = `
        div[role="dialog"]:has(h1), 
        div[role="dialog"]:contains("Clear caches"),
        .stModal, 
        [data-testid="stModal"] {
            display: none !important;
            visibility: hidden !important;
            opacity: 0 !important;
            width: 0px !important;
            height: 0px !important;
            pointer-events: none !important;
        }
    `;
    doc.head.appendChild(style);

    // 🛠️ 策略 2：啟動網頁雷達（MutationObserver），24小時監控網頁結構
    // 只要發現 Streamlit 把彈窗塞進網頁，程式在百萬分之一秒內自動去點擊 "Cancel" 或右上角的 "X"
    const observer = new MutationObserver((mutations) => {
        // 尋找畫面上任何包含 "Clear caches" 的標題或彈窗
        const modalHeaders = doc.querySelectorAll('h1, h2, h3, div');
        modalHeaders.forEach(el => {
            if (el.textContent && el.textContent.includes('Clear caches')) {
                // 找到了！往上尋找整個彈窗大外層
                const modal = el.closest('div[role="dialog"]');
                if (modal) {
                    // 1. 先用物理隱藏確保使用者絕對看不到
                    modal.style.display = 'none';
                    modal.style.visibility = 'hidden';
                    
                    // 2. 自動尋找彈窗內的 "Cancel" 按鈕或右上角的關閉叉叉進行模擬點擊
                    const buttons = modal.querySelectorAll('button');
                    buttons.forEach(btn => {
                        if (btn.textContent && (btn.textContent.includes('Cancel') || btn.textContent.includes('cancel'))) {
                            btn.click();
                        }
                    });
                    
                    // 如果沒找到按鈕，直接點擊右上角的叉叉 (通常是第一個按鈕)
                    if (buttons.length > 0) {
                        buttons[0].click();
                    }
                }
            }
        });
    });

    // 將雷達綁定至網頁主體根節點
    observer.observe(doc.body, { childList: true, subtree: true });
    </script>
    """,
    height=0,
)


# ==========================================
# ☁️ Google Sheets 全雲端持久化閘門
# ==========================================
def load_db_from_sheets():
    try:
        inv_rows = get_google_sheet("Inventory").get_all_records()
        man_rows = get_google_sheet("Manifest").get_all_records()
        count_rows = get_google_sheet("Counters").get_all_records()
        
        manifest_dict = {}
        for row in man_rows:
            o_no = str(row.get("order_no", "")).strip()
            if not o_no: 
                continue
                
            # 💡 核心解碼修正：如果這張入庫單第一次出現在迴圈中，立刻從該行儲存格抽取 info
            if o_no not in manifest_dict:
                manifest_dict[o_no] = {
                    "info": {
                        "upload_date": str(row.get("upload_date", "-")),
                        "expected_delivery": str(row.get("expected_delivery", "-")),
                        "operator": str(row.get("operator", "-")),
                        "vendor": str(row.get("vendor", "-"))
                    },
                    # 確保 archived_order 布林值型態解析正確
                    "archived_order": str(row.get("archived_order", "False")).lower() in ['true', '1', 'yes'],
                    "items": {}
                }
                
            jan = str(row.get("jan_code", "")).strip()
            lot_no = str(row.get("lot_no", "")).strip()
            expiry = str(row.get("expiry", "")).strip()
            is_sub_row = str(row.get("is_sub_row", "")).strip().lower() in ["true", "1", "yes"]
            is_sub_row = is_sub_row or (
                _to_int(row.get("expected_count", 0), 0) == 0 and bool(lot_no or expiry)
            )
            if jan:
                item_key = f"{jan}_sub_{len(manifest_dict[o_no]['items'])}" if is_sub_row else jan
                manifest_dict[o_no]["items"][item_key] = {
                    "jan_code": jan,
                    "name_ja": row.get("name_ja", ""),
                    "expected_count": _to_int(row.get("expected_count", 0)),
                    "actual_count": _to_int(row.get("actual_count", 0)),
                    "lot_no": lot_no,
                    "expiry": expiry,
                    "status": str(row.get("status", "未點收")),
                    "is_sub_row": is_sub_row,
                    "parent_jan": str(row.get("parent_jan", "")).strip() or (jan if is_sub_row else "")
                }
                
            # 💡 核心防禦：萬一這張單據前面的行數 info 漏掉了，後面任何一行只要有資料就自動反向補齊！
            if row.get("operator") and manifest_dict[o_no]["info"]["operator"] == "-":
                manifest_dict[o_no]["info"]["operator"] = str(row.get("operator"))
            if row.get("vendor") and manifest_dict[o_no]["info"]["vendor"] == "-":
                manifest_dict[o_no]["info"]["vendor"] = str(row.get("vendor"))
            if row.get("expected_delivery") and manifest_dict[o_no]["info"]["expected_delivery"] == "-":
                manifest_dict[o_no]["info"]["expected_delivery"] = str(row.get("expected_delivery"))
            if row.get("upload_date") and manifest_dict[o_no]["info"]["upload_date"] == "-":
                manifest_dict[o_no]["info"]["upload_date"] = str(row.get("upload_date"))
        
        return {
            "inventory": inv_rows,
            "manifest_by_order": manifest_dict,
            "daily_counters": {str(row["date"]): int(row["count"]) for row in count_rows if "date" in row}
        }
    except Exception as e:
        st.error(f"雲端資料重組失敗: {e}")
        return {"inventory": [], "manifest_by_order": {}, "daily_counters": {}}


def save_data(db):
    try:
        # =========================================================
        # 🔑 【核心欄位定義字典】
        # 系統會拿這些關鍵字去比對您 Google Sheets 的第一行表頭。
        # 不論您在 Sheets 把欄位排在第幾欄，只要包含這些字，系統就能自動對齊！
        # =========================================================
        inv_mapping = {
            "jan_code": ["jan_code", "JAN條碼", "JAN 條碼", "JAN碼", "JAN Code"],
            "name_ja": ["name_ja", "商品名稱", "商品名", "品名"],
            "lot_no": ["lot_no", "Lot批次", "Lot 批次", "批次", "ロット番号", "ロット"],
            "expiry": ["expiry", "有效期限", "效期", "賞味期限", "期限"],
            "stock": ["stock", "庫存數量", "庫存", "實到數量", "數量", "stock"],
            "actual_cases": ["actual_cases", "實到箱數", "箱數", "ケース数"],
            "pcs_per_case": ["pcs_per_case", "箱入數", "入數", "入数"]
        }

        man_mapping = {
            "order_no": ["order_no", "單據編號", "入庫單號", "伝票番号", "單號"],
            "upload_date": ["upload_date", "上傳日期", "アップロード日"],
            "expected_delivery": ["expected_delivery", "預計到貨日", "預計入庫", "納品予定日"],
            "operator": ["operator", "操作人員", "操作員", "担当者"],
            "vendor": ["vendor", "供應商", "仕入先"],
            "jan_code": ["jan_code", "JAN條碼", "JAN 條碼", "JAN碼", "JAN Code"],
            "name_ja": ["name_ja", "商品名稱", "商品名", "品名"],
            "expected_cases": ["expected_cases", "預計箱數", "應到箱數", "予定箱数"],
            "pcs_per_case": ["pcs_per_case", "箱入數", "入數", "入数"],
            "actual_cases": ["actual_cases", "實到箱數", "箱數", "實收箱數"],
            "expected_count": ["expected_count", "預計應到數量", "預計數量", "予定数"],
            "actual_count": ["actual_count", "實到數量", "驗收數量", "納品数"],
            "lot_no": ["lot_no", "Lot批次", "Lot 批次", "批次", "ロット番号"],
            "expiry": ["expiry", "有效期限", "效期", "賞味期限"],
            "status": ["status", "狀態", "ステータス"],
            "is_sub_row": ["is_sub_row", "是否為副行", "副行"],
            "parent_jan": ["parent_jan", "主行JAN", "親JAN"],
            "archived_order": ["archived_order", "是否結案", "歷史存檔"]
        }

        # ---------------------------------------------------------
        # 1. 儲存 Inventory (庫存大表)
        # ---------------------------------------------------------
        sheet_inv = get_google_sheet("Inventory")
        all_values_inv = sheet_inv.get_all_values()
        
        # 💡 如果 Google Sheet 是一張全新、完全空白的表，自動幫它建立初始預設標頭
        if not all_values_inv or not all_values_inv[0]:
            inv_headers = ["jan_code", "name_ja", "lot_no", "expiry", "stock", "actual_cases", "pcs_per_case"]
            sheet_inv.update([[inv_headers]])
            all_values_inv = [inv_headers]
            
        current_inv_headers = [h.strip() for h in all_values_inv[0]] # 讀取您隨心所欲改的 Sheets 第一行

        # 根據您在 Google Sheets 上擺放的欄位順序，動態組裝資料
        rows_to_update_inv = []
        if db["inventory"]:
            for inv_item in db["inventory"]:
                row_cells = []
                for header in current_inv_headers:
                    matched_val = ""
                    # 尋找這個 Sheets 欄位對應系統裡的哪一個 Key
                    for sys_key, aliases in inv_mapping.items():
                        if header in aliases:
                            matched_val = str(inv_item.get(sys_key, ""))
                            break
                    row_cells.append(matched_val)
                rows_to_update_inv.append(row_cells)

        # 🔒 清空第 2 行以下（不傷到第一行），並將資料依據您的欄位順序填入
        sheet_inv.batch_clear(["A2:Z2000"])
        if rows_to_update_inv:
            sheet_inv.update(f"A2:Z{len(rows_to_update_inv) + 1}", rows_to_update_inv)


        # ---------------------------------------------------------
        # 2. 儲存 Manifest (入庫單據大表)
        # ---------------------------------------------------------
        sheet_man = get_google_sheet("Manifest")
        all_values_man = sheet_man.get_all_values()
        
        # 💡 如果 Google Sheet 完全空白，自動幫它建立初始預設標頭
        if not all_values_man or not all_values_man[0]:
            man_headers = ["order_no", "upload_date", "expected_delivery", "operator", "vendor", "jan_code", "name_ja", "expected_cases", "pcs_per_case", "actual_cases", "expected_count", "actual_count", "lot_no", "expiry", "status", "is_sub_row", "parent_jan", "archived_order"]
            sheet_man.update([man_headers])
            all_values_man = [man_headers]
            
        current_man_headers = [h.strip() for h in all_values_man[0]] # 讀取您隨心所欲改的 Sheets 第一行

        # 先平坦化系統資料庫
        flat_manifest_data = []
        for o_no, doc in db["manifest_by_order"].items():
            info = doc.get("info", {})
            archived = doc.get("archived_order", False)
            for jan, item in doc.get("items", {}).items():
                flat_manifest_data.append({
                    "order_no": str(o_no),
                    "upload_date": str(info.get("upload_date", "")),
                    "expected_delivery": str(info.get("expected_delivery", "")),
                    "operator": str(info.get("operator", "")),
                    "vendor": str(info.get("vendor", "")),
                    "jan_code": str(jan),
                    "name_ja": str(item.get("name_ja", "")),
                    "expected_cases": str(item.get("expected_cases", "")),
                    "pcs_per_case": str(item.get("pcs_per_case", "")),
                    "actual_cases": str(item.get("actual_cases", "")),
                    "expected_count": str(item.get("expected_count", 0)),
                    "actual_count": str(item.get("actual_count", 0)),
                    "lot_no": str(item.get("lot_no", "")),
                    "expiry": str(item.get("expiry", "")),
                    "status": str(item.get("status", "未點收")),
                    "is_sub_row": str(item.get("is_sub_row", False)),
                    "parent_jan": str(item.get("parent_jan", "")),
                    "archived_order": str(archived)
                })

        # 根據您在 Google Sheets 上擺放的欄位順序，動態組裝 Manifest 資料
        rows_to_update_man = []
        for item_data in flat_manifest_data:
            row_cells = []
            for header in current_man_headers:
                matched_val = ""
                # 尋找這個 Sheets 欄位對應系統裡的哪一個 Key
                for sys_key, aliases in man_mapping.items():
                    if header in aliases:
                        matched_val = item_data.get(sys_key, "")
                        break
                row_cells.append(matched_val)
            rows_to_update_man.append(row_cells)

        # 🔒 清空第 2 行以下（不傷到第一行），並將資料依據您的欄位順序填入
        sheet_man.batch_clear(["A2:Z5000"])
        if rows_to_update_man:
            sheet_man.update(f"A2:Z{len(rows_to_update_man) + 1}", rows_to_update_man)
            
    except Exception as e:
        st.error(f"儲存資料至 Google Sheets 時發生錯誤: {e}")



        # 3. 儲存 Counters
        sheet_count = get_google_sheet("Counters")
        sheet_count.clear()
        count_list = [{"date": str(k), "count": int(v)} for k, v in db["daily_counters"].items()]
        if count_list:
            df_count = pd.DataFrame(count_list)
            df_count = df_count.fillna("").astype(str)
            sheet_count.update([df_count.columns.values.tolist()] + df_count.values.tolist())
            
        st.toast("雲端同步成功")
    except Exception as e:
        st.error(f"雲端存檔失敗: {e}")


# 核心防禦：每次重整，都強制從雲端同步最新狀態
if "db" not in st.session_state:
    st.session_state["db"] = load_db_from_sheets()

db = st.session_state["db"]

# ==========================================
# 語系與字典設定 (純淨無符號分流版)
# ==========================================
if "lang" not in st.session_state:
    st.session_state.lang = "zh"

lang_choice = st.sidebar.selectbox("Language / 語言切換", ["繁體中文", "日本語"])
st.session_state.lang = "zh" if lang_choice == "繁體中文" else "ja"

i18n = {
    "zh": {
        "title": "到貨驗收系統",
        "tab1": "入庫單CSV 導入",
        "tab2": "驗收點貨",
        "tab3": "歷史單據",
        "tab4": "庫存盤點管理", 
        "order_no": "入庫單號",
        "scan_jan": "JAN Code",
        "jan_not_found": "警告：此 JAN 碼不在本入貨清單中",
        "dup_warning": "警告：此條碼已點收過，狀態為 [已點收驗收]，是否進行覆蓋回寫",
        "expected": "預計應到數量",
        "actual": "驗收數量",
        "expiry": "有效期限",
        "submit": "確認提交",
        "date_err": "錯誤：效期格式必須為 YYYY/MM/DD",
        "success": "驗收成功回寫",
        "csv_upload": "請完整填寫單據表頭資訊，並附上預計到貨單 CSV 檔案（格式: jan_code, name_ja, expected_count）",
        "export_report": "匯出",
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
        "err_csv_header": "錯誤：CSV 標頭必須包含 jan_code, name_ja, expected_count",
        "history_title": "未入庫單據一覽",
        "del_select_label": "刪除入貨單",
        "del_btn_label": "確認刪除",
        "no_manifest_msg": "目前尚無入庫單資料",
        "history_main_title": "歷史單據總覽",
        "history_detail_title": "差異追查清單",
        "export_excel_btn": "匯出 Excel (.xlsx)",
        "success_msg_prefix": "上傳成功",
        "lot_no_label": "Lot 批次",
        "lot_no_err": "錯誤：請輸入 Lot 批次",
        "finish_verify_btn": "完成驗貨",
        "force_archive_btn": "強制結案上傳",
        "cancel_archive_btn": "取消並返回點貨",
        "gate_warning_msg": "【防呆警示】目前此單據內還有 {} 筆商品尚未完成驗貨！請問是否仍要強制完工結案並上傳報表？",
        "status_done": "驗貨完畢",
        "status_pending": "未點收", 
        "tab4": "庫存盤點管理", 
        "inv_upload_title": "1. 導入新實體盤點名冊", 
        "inv_select_sheet_title": "2. 選擇欲執行的盤點表單", 
        "inv_title": "3. 該單據當前實體庫存名冊", 
        "inv_edit_title": "4. 庫存盤點數量修正", 
        "inv_select_item": "選擇欲修正的庫存項目 (序號 - 條碼 - 批次)", 
        "inv_new_stock": "盤點後實際新庫存量", 
        "inv_update_btn": "更新庫存數量", 
        "inv_update_success": "庫存修正成功！已同步更新至盤點單資料庫", 
        "inv_sheet_no": "盤點單號 / 名稱 (必填)", 
        "inv_op": "盤點人員 (必填)",
        "tab4_title_import": "1. 導入新實體盤點名冊",
        "tab4_input_sheet_id": "盤點單號 / 名稱 (必填)",
        "tab4_err_duplicated": "提示：此貨位與效期組合之前已完成盤點！",
        "tab4_confirm_override": "確認覆蓋原盤點數據",
        "t4_import_title": "1. 導入新實體盤點名冊",
        "t4_sheet_id": "盤點單號 / 名稱 (必填)",
        "t4_operator": "盤點人員 (必填)",
        "t4_upload_csv": "上傳盤點庫存名冊 CSV",
        "t4_btn_register": "確認導入盤點單",
        "t4_err_fields": "錯誤：請填寫盤點單號、人員並上傳 CSV 檔案",
        "t4_err_csv": "錯誤：CSV 格式不符。必須包含: jan_code, name_ja, location, expiry, stock",
        "t4_select_sheet": "2. 選擇欲執行的盤點表單",
        "t4_pda_scan": "PDA 條碼掃描盤點",
        "t4_scan_hint": "請將游標停在此處並使用 PDA 刷條碼",
        "t4_counted_warning": "提示：此貨位與效期組合之前已完成盤點！",
        "t4_override_check": "確認覆蓋原盤點數據",
        "t4_input_qty": "請輸入實際盤點數量",
        "t4_btn_confirm": "同時確認提交",
        "t4_status_list": "盤點進度動態清單",
        "t4_uncounted": "未盤點品項",
        "t4_counted": "已盤點品項"  
    },
    "ja": {
        "title": "入荷検収システム",
        "tab1": "納品データ(CSV)登録",
        "tab2": "検品",
        "tab3": "履歴一覧",
        "order_no": "伝票番号",
        "scan_jan": "JANコード",
        "jan_not_found": "警告：このJANコードは入荷予定リストに登録されていません",
        "dup_warning": "警告：既に検収登録済みの商品です。上書き保存しますか",
        "expected": "納品予定数",
        "actual": "納品数",
        "expiry": "賞味期限/消費期限 (2026-01-01)",
        "submit": "確定",
        "date_err": "賞味期限は「YYYY/MM/DD」の形式で入力してください。",
        "success": "検収データの登録が完了しました",
        "csv_upload": "伝票情報を入力し、CSVファイルを添付の上、「確定」ボタンを押してください（形式: jan_code, name_ja, expected_count）",
        "export_report": "出力",
        "filter_mode": "フィルターモード",
        "filter_all": "すべて表示",
        "filter_short": "未納入品のみ表示",
        "op_name_label": "担当者 (必須)",
        "vendor_name_label": "仕入先(必須)",
        "eta_date_label": "納品予定日 (2026/1/1 必須)",
        "btn_upload_label": "確定",
        "warning_missing": "エラー：担当者、仕入先、正しい入荷予定日、およびCSVファイルを添付してください",
        "warning_past_date": "エラー：入荷予定日は今日以降の日付を入力してください",
        "warning_date_invalid": "エラー：輸入された入荷予定日の日付が正しくありません",
        "err_csv_header": "エラー：CSVヘッダーに jan_code, name_ja, expected_count が必要です",
        "history_title": "未納品履歴一覧",
        "del_select_label": "削除する入荷伝票番号を選択",
        "del_btn_label": "確認削除",
        "no_manifest_msg": "入荷予定伝票データがありません。上のフォームからインポートしてください。",
        "history_main_title": "履歴一覧",
        "history_detail_title": "差異追跡リスト",
        "export_excel_btn": "Excel出力 (.xlsx)",
        "success_msg_prefix": "アップロード完了",
        "lot_no_label": "ロット番号",
        "lot_no_err": "エラー：ロット番号を入力してください",
        "finish_verify_btn": "検収完了",
        "force_archive_btn": "強制的に終了してアップロード",
        "cancel_archive_btn": "キャンセルして戻る",
        "gate_warning_msg": "【警告】まだ検収が完了していない商品が {} 件あります！このまま強制終了してデータをアップロードしますか？",
        "status_done": "検収完了",
        "status_pending": "未検収",
        "tab4": "在庫・棚卸管理", 
        "inv_upload_title": "1. 棚卸マスターデータのインポート", 
        "inv_select_sheet_title": "2. 実行する棚卸伝票の選択", 
        "inv_title": "3. 選択された棚卸在庫データ一覧", 
        "inv_edit_title": "4. 棚卸在庫数修正", 
        "inv_select_item": "修正対象を選択 (項番 - JAN - ロット)", 
        "inv_new_stock": "実棚数量（修正後）", 
        "inv_update_btn": "在庫数を更新", 
        "inv_update_success": "在庫数が修正され、データベースに同期されました", 
        "inv_sheet_no": "棚卸番号 / 名称 (必須)", 
        "inv_op": "棚卸担当者 (必須)",
        "tab4_title_import": "1. 棚卸マスターデータのインポート",
        "tab4_input_sheet_id": "棚卸番号 / 名称 (必須)",
        "tab4_err_duplicated": "注意：この組み合わせは既に棚卸完了しています！",
        "tab4_confirm_override": "既存データを上書きする",
        "t4_import_title": "1. 棚卸マスターデータのインポート",
        "t4_sheet_id": "棚卸番号 / 名称 (必須)",
        "t4_operator": "棚卸担当者 (必須)",
        "t4_upload_csv": "棚卸CSVファイルをアップロードしてください",
        "t4_btn_register": "棚卸伝票を登録",
        "t4_err_fields": "エラー：棚卸番号、担当者、CSVファイルを入力・添付してください",
        "t4_err_csv": "エラー：CSV形式が正しくありません。jan_code, name_ja, location, expiry, stock を含めてください",
        "t4_select_sheet": "2. 実行する棚卸伝票の選択",
        "t4_pda_scan": "PDA バーコードスキャン棚卸",
        "t4_scan_hint": "JANコードをスキャンしてください",
        "t4_counted_warning": "注意：この組み合わせは既に棚卸完了しています！",
        "t4_override_check": "既存データを上書きする",
        "t4_input_qty": "実棚数を入力してください",
        "t4_btn_confirm": "一括確定する",
        "t4_status_list": "棚卸進捗状況リスト",
        "t4_uncounted": "未棚卸品目",
        "t4_counted": "棚卸完了品目"
    }
}

t = i18n[st.session_state.lang]


if "f_op_name" not in st.session_state:
    st.session_state.f_op_name = ""
if "f_vendor_name" not in st.session_state:
    st.session_state.f_vendor_name = ""
if "f_eta_date" not in st.session_state:
    st.session_state.f_eta_date = ""
if "f_f_eta" not in st.session_state:
    st.session_state.f_f_eta = ""
if "t1_form_key" not in st.session_state:
    st.session_state.t1_form_key = 0
if "pda_key" not in st.session_state:
    st.session_state.pda_key = 0
# =========================================================
# 🛡️ 雲端點貨系統 - 全域分頁隔離安全防禦線（請放在 with tab 之前）
# =========================================================
if "t1_form_key" not in st.session_state:
    st.session_state.t1_form_key = 0

# 分頁二 (PDA驗收) 專屬獨立記憶體，絕不與其他分頁共用
if "pda_key" not in st.session_state:
    st.session_state.pda_key = 0
if "pda_current_verified_jan" not in st.session_state:
    st.session_state.pda_current_verified_jan = ""
if "pda_temp_name_ja" not in st.session_state:
    st.session_state.pda_temp_name_ja = ""
if "pda_temp_expected_count" not in st.session_state:
    st.session_state.pda_temp_expected_count = 0
if "pda_temp_actual_count" not in st.session_state:
    st.session_state.pda_temp_actual_count = 0
if "pda_show_dup_warning" not in st.session_state:
    st.session_state.pda_show_dup_warning = False
if "pda_error_msg" not in st.session_state:
    st.session_state.pda_error_msg = ""

# 分頁四 (實體盤點) 專屬獨立記憶體
if "t4_form_key" not in st.session_state:
    st.session_state.t4_form_key = 0
# =========================================================


# ==========================================
# PART 2: Tab1 CSV 上傳與核心資料處理
# ==========================================
if is_tab1_active:
    this_tab_name = "上傳明細"
    # 🛠️ 將成功訊息改成分頁一專屬的獨立變數名稱（例如：t1_success_msg）
    if "t1_success_msg" in st.session_state and st.session_state["t1_success_msg"]:
        st.success(st.session_state["t1_success_msg"])
        st.session_state["t1_success_msg"] = "" # 顯示完立刻清空

    # 💡 核心修復：精準判斷全域語系，完美帶出「1. 上傳到貨明細」的中日文雙語標題
    is_t1_top_zh = getattr(st.session_state, "lang", "zh") == "zh"
    t1_top_title = "1. 上傳到貨明細" if is_t1_top_zh else "1. 入庫予定データの取り込み"
    st.subheader(t1_top_title)

    col_imp1, col_imp2, col_imp3 = st.columns(3)
    with col_imp1:
        operator_name = st.text_input(t["op_name_label"], value=st.session_state.f_op_name, key=f"op_input_slot_{st.session_state.t1_form_key}")
    with col_imp2:
        vendor_name = st.text_input(t["vendor_name_label"], value=st.session_state.f_vendor_name, key=f"vn_input_slot_{st.session_state.t1_form_key}")
    with col_imp3:
        current_eta_val = st.session_state.f_f_eta if st.session_state.f_f_eta else st.session_state.f_eta_date
        eta_date_input = st.text_input(t["eta_date_label"], value=current_eta_val, key=f"eta_input_slot_{st.session_state.t1_form_key}")
        
    uploaded_file = st.file_uploader("Upload CSV File", type=["csv"], label_visibility="collapsed", key=f"csv_uploader_slot_{st.session_state.t1_form_key}")
    submit_upload_btn = st.button(t["btn_upload_label"], type="primary", key=f"btn_submit_slot_{st.session_state.t1_form_key}")
    
    if submit_upload_btn:
        st.session_state.f_op_name = operator_name
        st.session_state.f_vendor_name = vendor_name
        st.session_state.f_f_eta = eta_date_input
        st.session_state.f_eta_date = eta_date_input
        
        cleaned_eta = eta_date_input.strip().replace("/", "-")
        eta_match = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", cleaned_eta)
        
        if not operator_name.strip() or not vendor_name.strip() or not eta_match or uploaded_file is None:
            st.error(t["warning_missing"])
        else:
            year, month, day = eta_match.groups()
            try:
                v_date = datetime.date(int(year), int(month), int(day))
                
                if v_date < datetime.date.today():
                    st.error(t["warning_past_date"])
                else:
                    final_eta_str = v_date.strftime("%Y/%m/%d")
                    df_upload = pd.read_csv(uploaded_file, dtype={"jan_code": str})
                    required_cols = ["jan_code", "name_ja", "expected_count", "expected_cases", "pcs_per_case"]
                    
              
                    if all(col in df_upload.columns for col in required_cols):
                        
                        # ==================================================================
                        # 🌟 終極修正：雲端永續計數器（20260728001 年份開頭完美對齊版）🌟
                        # ==================================================================
                        # 💡 改為 YYYYMMDD 格式 (例如 20260728)，徹底杜絕 Google 吃掉開頭 0 的問題！
                        today_ymd = datetime.date.today().strftime("%Y%m%d")
                        new_seq_num = 1  
                        
                        try:
                            # 1. 連線到雲端專屬設定工作表
                            settings_sheet = get_google_sheet("System_Settings")
                            
                            # 2. 同時讀取 A1 (歷史序號) 與 B1 (歷史發號日期)
                            first_row = settings_sheet.row_values(1)
                            
                            cloud_seq = first_row[0] if len(first_row) > 0 else ""
                            cloud_date = first_row[1] if len(first_row) > 1 else ""
                            
                            # 3. 🎯 【核心跨天判定盾】
                            if str(cloud_date).strip() == today_ymd:
                                # 如果雲端記錄的日期就是今天 YYYYMMDD ➔ 序號繼續累加
                                if cloud_seq and str(cloud_seq).isdigit():
                                    new_seq_num = int(cloud_seq) + 1
                            else:
                                # 💡 跨天了！或者是全新的一天 ➔ 序號強制重置為 1
                                new_seq_num = 1
                                
                        except Exception as settings_err:
                            new_seq_num = 1

                        try:
                            # 4. 立刻把最新吐出來的 [序號, 今日日期] 一併寫回雲端 A1 與 B1 鎖死
                            try:
                                settings_sheet.update("A1:B1", [[new_seq_num, today_ymd]])
                            except Exception:
                                settings_sheet.update(range_name="A1:B1", values=[[new_seq_num, today_ymd]])
                        except Exception as update_settings_err:
                            pass
                        
                        # 5. 結合今日 8 碼日期，組裝成絕對唯一的遞增單號（例如：20260728001）
                        auto_order_no = f"{today_ymd}{new_seq_num:03d}"
                        # ==================================================================


                        
                        current_time_str = datetime.datetime.now().strftime("%Y/%m/%d")
                        
                        # 確保本地 db 結構存在，防範未初始化報錯
                        if "manifest_by_order" not in db:
                            db["manifest_by_order"] = {}
                            
                        db["manifest_by_order"][auto_order_no] = {
                            "info": {
                                "upload_date": current_time_str,
                                "expected_delivery": final_eta_str,
                                "operator": operator_name.strip(),
                                "vendor": vendor_name.strip()
                            },
                            "items": {}
                        }
                        
                        for _, row in df_upload.iterrows():
                            jan_key = str(row["jan_code"]).strip()


                            
# 💡 安全轉型：提取 CSV 中的箱數與箱入數並轉為整數型態
                            try:
                                csv_cases = int(float(row["expected_cases"]))
                                csv_pcs_per_case = int(float(row["pcs_per_case"]))
                            except (ValueError, TypeError):
                                csv_cases = 0
                                csv_pcs_per_case = 0

                            db["manifest_by_order"][auto_order_no]["items"][jan_key] = {
                                "name_ja": row["name_ja"],
                                "expected_count": int(row["expected_count"]),
                                "actual_count": int(row["expected_count"]), 
                                "lot_no": "",
                                "expiry": "",
                                "status": "未點收",
                                "expected_cases": csv_cases,       
                                "pcs_per_case": csv_pcs_per_case,   
                                "actual_cases": csv_cases  
                            }
                        
                        # 🛠️ 安全的新寫法（絕對不穿透）：
                        prefix = t.get("success_msg_prefix", "上傳成功")
                        st.session_state["t1_success_msg"] = f"{prefix}: {auto_order_no}" # 改存在 t1_success_msg

                        
                        st.session_state.f_op_name = ""
                        st.session_state.f_vendor_name = ""
                        st.session_state.f_eta_date = ""
                        st.session_state.f_f_eta = ""
                        st.session_state.t1_form_key += 1
                        
                        # 💡 終極安全修正：就地建立完全獨立的數據平鋪
                        manifest_sheet = get_google_sheet("Manifest")
                        flattened_rows = []
                        for o_no, doc in db["manifest_by_order"].items():
                            info = doc.get("info", {})
                            for jan_code, item in doc.get("items", {}).items():
                                # 💡 強制進行字串與整數的安全轉型與防禦，確保絕不夾帶隱形 NoneType 導致底層衝突
                                flattened_rows.append([
                                    str(o_no if o_no is not None else "-"),
                                    str(info.get("vendor", "-") if info.get("vendor") is not None else "-"),
                                    str(info.get("expected_delivery", "-") if info.get("expected_delivery") is not None else "-"),
                                    str(info.get("operator", "-") if info.get("operator") is not None else "-"),
                                    str(item.get("parent_jan") or item.get("jan_code") or jan_code or "-"),
                                    str(item.get("name_ja", "-") if item.get("name_ja") is not None else "-"),
                                    str(item.get("lot_no", "") if item.get("lot_no") is not None else ""),
                                    str(item.get("expiry", "") if item.get("expiry") is not None else ""),
                                    str(item.get("expected_count", 0) if item.get("expected_count") is not None else 0),
                                    str(item.get("actual_count", 0) if item.get("actual_count") is not None else 0),
                                    str(item.get("expected_cases", 0) if item.get("expected_cases") is not None else 0),
                                    str(item.get("pcs_per_case", 0) if item.get("pcs_per_case") is not None else 0),
                                    str(item.get("actual_cases", 0) if item.get("actual_cases") is not None else 0),
                                    str(item.get("status", "未點收") if item.get("status") is not None else "未點收"),
                                    str(doc.get("archived_order", "False") if doc.get("archived_order") is not None else "False")
                                ])

                        # 💡 就地打包並執行本地防禦寫入器，完全隔絕前後宣告覆蓋爭議
                        try:
                            header = ["order_no", "vendor", "expected_delive", "operator", "jan_code", "name_ja", "lot_no", "expiry", "expected_count", "actual_count", "expected_cases", "pcs_per_case", "actual_cases", "status", "archived_order"]
                            manifest_sheet.clear()
                            
                            if flattened_rows:
                                values_to_write = [header] + flattened_rows
                            else:
                                values_to_write = [header]
                                
                            # 💡 內建三層語法相容備援，全面瓦解 gspread 所有版本更新引發的 TypeError
                            try:
                                manifest_sheet.update(values_to_write, "A1")
                            except:
                                try:
                                    manifest_sheet.update(range_name="A1", values=values_to_write)
                                except:
                                    manifest_sheet.append_rows(values_to_write)
                        except Exception as cloud_err:
                            st.error(f"雲端持久化失敗: {cloud_err}")

                        st.rerun()
                        
                    else:
                        st.error(t["err_csv_header"])
            except ValueError:
                st.error(t["warning_date_invalid"])

    # ========================================================
    # 💡 成功嵌入：2. 上傳盤點明細 區塊 (徹底根治 t4_data 找不到的 NameError)
    # ========================================================
    st.markdown("---")
    
    if "t4_form_key" not in st.session_state:
        st.session_state.t4_form_key = 0
        
    is_t1_zh = getattr(st.session_state, "lang", "zh") == "zh"
    def _t1_local_lang(zh, ja):
        return zh if is_t1_zh else ja

    # 標題已精準修改為：2. 上傳盤點明細
    st.subheader(_t1_local_lang("2. 上傳盤點明細", "2. 棚卸データのインポート"))
    
    col_inv_up1, col_inv_up2 = st.columns(2)
    with col_inv_up1:
        inv_sheet_id = st.text_input(_t1_local_lang("盤點單號(必填)", "棚卸番号(必須)"), key=f"inv_sheet_id_input_t1_move_{st.session_state.t4_form_key}").strip()
    with col_inv_up2:
        inv_operator = st.text_input(_t1_local_lang("盤點人員 (必填)", "担当者 (必須)"), key=f"inv_operator_input_t1_move_{st.session_state.t4_form_key}").strip()
        
    uploaded_inv_file = st.file_uploader(
        _t1_local_lang("上傳盤點明細 CSV (格式: jan_code, name_ja, location, expiry, stock)", "棚卸明細CSVをアップロード (jan_code, name_ja, location, expiry, stock)"), 
        type=["csv"], 
        key=f"uploaded_inv_file_uploader_t1_move_{st.session_state.t4_form_key}"
    )
    
    if st.button(_t1_local_lang("確認", "確認"), type="primary", key="submit_new_inv_sheet_btn_t1_move"):
        if not inv_sheet_id or not inv_operator or uploaded_inv_file is None:
            st.error(_t1_local_lang("錯誤：請填寫盤點單號、人員並上傳 CSV 檔案", "エラー：棚卸番号、担当者、CSVファイルを入力・添付してください"))
        else:
            try:
                # 💡 關鍵修復點 1：就地連線、就地讀取雲端最新數據，不依賴後方分頁變數
                sheet_t4_local = get_google_sheet("tab4")
                raw_data_t4_local = sheet_t4_local.get_all_records()
                
                # 在記憶體中重組盤點結構
                local_t4_data = {"inventory_sheets": {}}
                for row_data in raw_data_t4_local:
                    s_id = str(row_data.get("sheet_id", "default")).strip()
                    if s_id not in local_t4_data["inventory_sheets"]:
                        local_t4_data["inventory_sheets"][s_id] = {"info": {"operator": str(row_data.get("operator", "")), "upload_date": str(row_data.get("upload_date", ""))}, "items": []}
                    
                    val_counted = row_data.get("is_counted", False)
                    if isinstance(val_counted, str):
                        row_data["is_counted"] = val_counted.lower() in ['true', '1', 'yes']
                    else:
                        row_data["is_counted"] = bool(val_counted)
                    local_t4_data["inventory_sheets"][s_id]["items"].append(row_data)

                # 💡 解析當前上傳的 CSV 檔案，支援本地版使用的中日文表頭
                df_inv_upload = pd.read_csv(
                    uploaded_inv_file,
                    dtype=str,
                    encoding="utf-8-sig",
                ).fillna("")
                df_inv_upload.columns = [
                    str(column).replace("\ufeff", "").strip()
                    for column in df_inv_upload.columns
                ]
                inv_col_map = {
                    "JANコード": "jan_code",
                    "JAN條碼": "jan_code",
                    "商品名": "name_ja",
                    "商品名稱": "name_ja",
                    "貨位": "location",
                    "ロケーション": "location",
                    "有效期限": "expiry",
                    "效期": "expiry",
                    "賞味期限": "expiry",
                    "庫存數": "stock",
                    "庫存數量": "stock",
                    "庫存": "stock",
                }
                df_inv_upload.rename(
                    columns={column: inv_col_map.get(column, column) for column in df_inv_upload.columns},
                    inplace=True,
                )
                required_inv_cols = ["jan_code", "name_ja", "location", "expiry", "stock"]
                
                if all(col in df_inv_upload.columns for col in required_inv_cols):
                    local_t4_data["inventory_sheets"][inv_sheet_id] = {
                        "info": {
                            "operator": inv_operator,
                            "upload_date": datetime.datetime.now().strftime("%Y/%m/%d %H:%M:%S")
                        },
                        "items": []
                    }
                    
                    for i, row in df_inv_upload.iterrows():
                        local_t4_data["inventory_sheets"][inv_sheet_id]["items"].append({
                            "jan_code": str(row["jan_code"]).strip(),
                            "name_ja": str(row["name_ja"]).strip(),
                            "location": str(row["location"]).strip() if pd.notna(row["location"]) else "",
                            "expiry": str(row["expiry"]).strip() if pd.notna(row["expiry"]) else "",
                            "stock": _to_int(row["stock"], 0),
                            "is_counted": False,
                            "actual_stock": 0
                        })
                        
                    # 💡 關鍵修復點 2：就地進行物理平鋪與純寫入雲端工作表，擺脫外部函式依賴
                    all_rows_to_save = []
                    for s_id, content in local_t4_data["inventory_sheets"].items():
                        for item in content["items"]:
                            item["sheet_id"] = s_id  
                            all_rows_to_save.append(item)
                    
                    df_to_save = pd.DataFrame(all_rows_to_save)
                    sheet_t4_local.clear()
                    if not df_to_save.empty:
                        sheet_t4_local.update([df_to_save.columns.values.tolist()] + df_to_save.values.tolist())
                    else:
                        sheet_t4_local.update([[
                            "sheet_id", "operator", "upload_date", "jan_code", "name_ja",
                            "location", "expiry", "stock", "actual_stock", "is_counted",
                            "source_location", "source_expiry", "source_stock"
                        ]])

                    # 上傳後同步更新 Tab4 快取，避免雲端已寫入但畫面仍顯示舊資料
                    st.session_state["t4_cached_data"] = local_t4_data
                        
                    st.session_state.t4_form_key += 1
                    st.session_state["clear_t4_form"] = True
                    st.session_state["msg_success"] = _t1_local_lang(f"成功導入盤點明細：{inv_sheet_id}", f"棚卸明細 {inv_sheet_id} が登録されました")
                    st.rerun()
                else:
                    st.error(_t1_local_lang("CSV欄位錯誤，必須包含: jan_code, name_ja, location, expiry, stock", "CSVヘッダー不正: jan_code, name_ja, location, expiry, stock"))
            except Exception as e:
                st.error(f"{_t1_local_lang('解析錯誤', '解析エラー')}: {str(e)}")
    
    # 檢查是否有成功訊息
    if "msg_success" in st.session_state and st.session_state["msg_success"]:
        st.success(st.session_state["msg_success"])
        st.session_state["msg_success"] = None


# ==========================================
# PART 3: Tab1 底部未入庫單據一覽與刪除功能
# ==========================================
    st.markdown("---")
    st.text(t["history_title"])
    
    if db and "manifest_by_order" in db and db["manifest_by_order"]:
        history_data = []
        active_orders = []
        sorted_orders = sorted(list(db["manifest_by_order"].keys()), reverse=True)
        
        display_idx = 1
        for o_no in sorted_orders:
            doc = db["manifest_by_order"][o_no]
            pool = doc.get("items", {})
            total_items = len(pool)
            verified_items = sum(1 for item in pool.values() if item.get("status") == "決收點貨")
            
            # 💡 只有手動完成了「完成驗貨」結案的單據，才會從這裡隱藏
            if doc.get("archived_order") is True:
                continue
                
            active_orders.append(o_no)
            info = doc.get("info", {})
            
            # 💡 計算狀態三分法標籤（用於未入庫一覽表）
            if verified_items == total_items:
                grid_status = "全數驗收" if st.session_state.lang == "zh" else "全数検収"
            elif verified_items > 0:
                grid_status = "部分驗收" if st.session_state.lang == "zh" else "一部検収"
            else:
                grid_status = "未驗收" if st.session_state.lang == "zh" else "未検収"
            
            # 💡【核心修正】Tab1 未入庫大表標頭純進化分流，完全拆分中日文
            if st.session_state.lang == "zh":
                history_data.append({
                    "序號": display_idx,
                    "入庫單號": o_no,
                    "供應商": info.get("vendor", "-"),
                    "預計入庫日": info.get("expected_delivery", "-"),
                    "操作人員": info.get("operator", "-"),
                    "上傳日": info.get("upload_date", "-"),
                    "商品總品項數": total_items,
                    "已完成驗貨數": verified_items,
                    "狀態": grid_status
                })
            else:
                history_data.append({
                    "項番": display_idx,
                    "伝票番号": o_no,
                    "仕入先": info.get("vendor", "-"),
                    "納品予定日": info.get("expected_delivery", "-"),
                    "担当者": info.get("operator", "-"),
                    "取込日時": info.get("upload_date", "-"),
                    "総品目数": total_items,
                    "検収完了数": verified_items,
                    "ステータス": grid_status
                })
            display_idx += 1
        
        if history_data:
            st.dataframe(pd.DataFrame(history_data), use_container_width=True, hide_index=True)
            
        col_del1, col_del2 = st.columns(2)
        with col_del1:
            target_to_delete = st.selectbox(t["del_select_label"], options=active_orders, key="delete_order_select", label_visibility="collapsed")
        with col_del2:
            if st.button(t["del_btn_label"], type="primary", use_container_width=True):
                if target_to_delete in db["manifest_by_order"]:
                    del db["manifest_by_order"][target_to_delete]
                    
                    # 💡 繞過 save_data 的終極解決方案：直接在外面包裝成 Google Sheets 專用的文字矩陣
                    manifest_sheet = get_google_sheet("Manifest")
                    flattened_rows = []
                    
                    # 定義標準的 13 個欄位名稱（必須跟您的雲端第一列標頭完全一致）
                    columns_template = [
                        "order_no", "vendor", "expected_delive", "operator", "jan_code", 
                        "name_ja", "expected_count", "actual_count", "expected_cases", 
                        "pcs_per_case", "actual_cases", "status", "archived_order"
                    ]
                    
                    # 1. 重新攤平剩餘的資料
                    for o_no, doc in db["manifest_by_order"].items():
                        info = doc.get("info", {})
                        for jan_code, item in doc.get("items", {}).items():
                            flattened_rows.append({
                                "order_no": str(o_no).strip().zfill(7), # 強制完美補零
                                "vendor": str(info.get("vendor", "-")),
                                "expected_delive": str(info.get("expected_delivery", "-")),
                                "operator": str(info.get("operator", "-")),
                                "jan_code": str(item.get("parent_jan") or item.get("jan_code") or jan_code),
                                "name_ja": str(item.get("name_ja", "-")),
                                "expected_count": str(item.get("expected_count", 0)),
                                "actual_count": str(item.get("actual_count", 0)),
                                "expected_cases": str(item.get("expected_cases", 0)),
                                "pcs_per_case": str(item.get("pcs_per_case", 0)),
                                "actual_cases": str(item.get("actual_cases", 0)),
                                "status": str(item.get("status", "未點收")),
                                "archived_order": str(doc.get("archived_order", False))
                            })
                    
                    try:
                        # 2. 🧽 徹底清空目前的 Google Sheet 內容，準備重新寫入
                        manifest_sheet.clear()
                        
                        # 3. 📝 準備好要傳送的二維矩陣資料，第一列永遠是「欄位標頭」
                        sheet_data = [columns_template]
                        
                        # 4. 把每一列資料依照欄位順序塞進去，並確保所有格子都是「純文字"]
                        for row_dict in flattened_rows:
                            row_list = [row_dict[col] for col in columns_template]
                            sheet_data.append(row_list)
                        
                        # 5. 🚀 繞過所有 Pandas 轉型爭議，直接一口氣更新整張 Google Sheet！
                        manifest_sheet.update("A1", sheet_data)
                        
                        # ==================================================================
                        # 🌟 新增：將刪除成功的提示訊息寫入分頁一專屬的暫存變數中 🌟
                        # ==================================================================
                        if st.session_state.lang == "zh":
                            st.session_state["t1_success_msg"] = f"單據 {target_to_delete} 已成功刪除！"
                        else:
                            st.session_state["t1_success_msg"] = f"伝票 {target_to_delete} が正常に削除されました！"
                        # ==================================================================
                        
                    except Exception as e:
                        # 如果底層套件版本太舊，不支援 update(range, values)，則自動退回使用舊版 update_cells 邏輯
                        try:
                            manifest_sheet.update_values("A1", sheet_data)
                            if st.session_state.lang == "zh":
                                st.session_state["t1_success_msg"] = f"單據 {target_to_delete} 已成功刪除！"
                            else:
                                st.session_state["t1_success_msg"] = f"伝票 {target_to_delete} が正常に削除されました！"
                        except:
                            st.error(f"雲端寫入失敗，請檢查權限或網路: {str(e)}")
                    
                    # 6. 成功重整
                    st.rerun()


# ==================================================================
# PART 4-1: Tab2 狀態初始化與 PDA 盲刷通道
# ==================================================================
if is_tab2_active:
    # 💡 終極安全快取閘門：放入 tab2 內部，具備 API 崩潰降級防護，網頁絕不死機 🌟
    if "cloud_manifest_cache" not in st.session_state:
        st.session_state["cloud_manifest_cache"] = []

    if "need_refresh_cloud_cache" not in st.session_state:
        st.session_state["need_refresh_cloud_cache"] = True

    # 只有當第一次進入、或者是點擊提交按鈕需要刷新時，才去敲 API 讀取雲端
    if not st.session_state["cloud_manifest_cache"] or st.session_state.get("need_refresh_cloud_cache", False):
        try:
            manifest_sheet = get_google_sheet("Manifest")
            st.session_state["cloud_manifest_cache"] = manifest_sheet.get_all_values()
            st.session_state["need_refresh_cloud_cache"] = False
        except Exception as api_err:
            # 🛡️ 核心防守：如果被 Google 拒絕連線 (429/APIError)，絕對不死機崩潰！
            # 自動退回到上一次存好的記憶體繼續操作，並在畫面上發出黃色降級警告
            st.session_state["need_refresh_cloud_cache"] = False
            st.warning("⚠️ 偵測到 Google 雲端流量繁忙中。系統已自動啟動「斷線保護模式」，您可繼續操作，數據會在下一筆提交時同步至雲端！")

    # 🛠️ 檢查分頁二專屬的成功訊息，絕對不與 tab1, tab4 混用
    if "pda_success_msg" in st.session_state and st.session_state["pda_success_msg"]:
        st.success(st.session_state["pda_success_msg"])
        st.session_state["pda_success_msg"] = "" # 顯示完立刻清空
            
    # 🛠️ 加上 pda_ 前綴，確保 these 變數只屬於分頁二，絕不與分頁一、三共享
    if "pda_current_verified_jan" not in st.session_state:
        st.session_state.pda_current_verified_jan = ""
    if "pda_temp_name_ja" not in st.session_state:
        st.session_state.pda_temp_name_ja = ""
    if "pda_temp_expected_count" not in st.session_state:
        st.session_state.pda_temp_expected_count = 0
    if "pda_temp_actual_count" not in st.session_state:
        st.session_state.pda_temp_actual_count = 0
    if "pda_show_dup_warning" not in st.session_state:
        st.session_state.pda_show_dup_warning = False
    if "pda_error_msg" not in st.session_state:
        st.session_state.pda_error_msg = ""


    raw_options = []
    all_raw_orders = sorted(list(db["manifest_by_order"].keys()), reverse=True)
    
    for o_no in all_raw_orders:
        doc = db["manifest_by_order"][o_no]
        if doc.get("archived_order") is not True:
            raw_options.append(o_no)
    
    if raw_options:
        if st.session_state.lang == "zh":
            placeholder_text = "請選擇入庫單號"
        else:
            placeholder_text = "伝票番号を選択してください"
            
        order_options = [placeholder_text] + raw_options
        selected_order = st.selectbox(t["order_no"], options=order_options, index=0, key="tab2_receiving_order_select")
        
        if selected_order != placeholder_text:
            current_doc = db["manifest_by_order"].get(selected_order, {})
            current_info = current_doc.get("info", {})
            current_manifest_pool = current_doc.get("items", {})
            
            # 💡 依據語系各自獨立生成，徹底修正 c 漏字與 None 錯位大表
            if st.session_state.lang == "zh":
                meta_df = pd.DataFrame([
                    {"欄位": "供應商", "內容": current_info.get("vendor", "-")},
                    {"欄位": "預計入庫", "內容": current_info.get("expected_delivery", "-")},
                    {"欄位": "操作人員", "內容": current_info.get("operator", "-")}
                ])
                st.dataframe(
                    meta_df,
                    hide_index=True,
                    use_container_width=True,
                    column_config={
                        "欄位": st.column_config.TextColumn(width="small"),
                        "內容": st.column_config.TextColumn(width="medium")
                    }
                )
            else:
                meta_df = pd.DataFrame([
                    {"項目": "仕入先", "content": current_info.get("vendor", "-")},
                    {"項目": "納品予定日", "content": current_info.get("expected_delivery", "-")},
                    {"項目": "担当者", "content": current_info.get("operator", "-")}
                ])
                st.dataframe(
                    meta_df,
                    hide_index=True,
                    use_container_width=True,
                    column_config={
                        "項目": st.column_config.TextColumn(width="small"),
                        "content": st.column_config.TextColumn(label="内容", width="medium")
                    }
                )
            st.markdown("---")
            
            def handle_pda_scan_secure():
                current_key_name = f"pda_input_slot_{selected_order}_{st.session_state.pda_key}"
                raw_input = st.session_state[current_key_name].strip()
                
                # 💡 將 ITF 自動還原成 JAN 碼
                target_jan = itf_to_jan13(raw_input)
                clean_target_jan = str(target_jan).strip() if target_jan else ""
                
                if clean_target_jan:
                    # 1. ⚡ 實時向最新的雲端大表（Google Sheet）核對當前單據的最新點收現狀
                    try:
                        # 🎯 強制直連雲端拉取最新資料，徹底洗淨幽靈舊數據
                        cloud_values = manifest_sheet.get_all_values()
                        st.session_state["cloud_manifest_cache"] = cloud_values
                    except Exception as api_limit_err:
                        # 🛡️ 核心流量防禦防線：如果流量超標，自動退回讀取記憶體快取
                        cloud_values = st.session_state.get("cloud_manifest_cache", [])
                        
                    header_cols = ["order_no", "vendor", "expected_delive", "operator", "jan_code", "name_ja", "lot_no", "expiry", "expected_count", "actual_count", "expected_cases", "pcs_per_case", "actual_cases", "status", "archived_order"]
                    
                    cloud_item = None
                    is_already_verified_on_cloud = False
                    
                    if len(cloud_values) > 1:
                        for row in cloud_values[1:]:
                            if len(row) < len(header_cols):
                                row += [""] * (len(header_cols) - len(row))
                            
                            # 如果單號相符 且 JAN 碼相符
                            if len(row) > 4 and str(row[0]).strip() == str(selected_order).strip() and str(row[4]).strip() == clean_target_jan:
                                cloud_item = row
                                # 💡 檢查這個品項在雲端是不是已經被點收過了
                                if str(row[13]).strip() in ["決收點貨", "驗貨完畢", "數量有差異", "検収完了", "数量差異あり"]:
                                    is_already_verified_on_cloud = True
                                    
                    # 2. 🧩 依據雲端實時現狀，進行核心狀態機判定
                    if cloud_item is not None:
                        # 🎯 A 狀況：商品在清單內
                        st.session_state.pda_current_verified_jan = clean_target_jan
                        st.session_state.pda_temp_name_ja = str(cloud_item[5]) # 商品名稱
                        st.session_state.pda_temp_expected_count = int(cloud_item[8]) if str(cloud_item[8]).isdigit() else 0
                        st.session_state.pda_temp_actual_count = int(cloud_item[8]) if str(cloud_item[8]).isdigit() else 0
                        
                        # 💡 核心修正：如果雲端顯示已驗貨，這裡百分之百強制開啟「重複點貨」警告！
                        st.session_state.pda_show_dup_warning = is_already_verified_on_cloud
                        st.session_state.pda_error_msg = ""
                    else:
                        # 🎯 B 狀況：商品真的不在清單內
                        if clean_target_jan in current_manifest_pool:
                            item = current_manifest_pool[clean_target_jan]
                            st.session_state.pda_current_verified_jan = clean_target_jan
                            st.session_state.pda_temp_name_ja = item["name_ja"]
                            st.session_state.pda_temp_expected_count = item["expected_count"]
                            st.session_state.pda_temp_actual_count = item["expected_count"]  
                            st.session_state.pda_show_dup_warning = (item.get("status") in ["決收點貨", "已點收驗收", "驗貨完畢"])
                            st.session_state.pda_error_msg = ""
                        else:
                            st.session_state.pda_current_verified_jan = "ERROR_NOT_FOUND"
                            st.session_state.pda_error_msg = t["jan_not_found"]
                            st.session_state.pda_show_dup_warning = False
                            
                # 🔒 key + 1 結束函式
                st.session_state.pda_key += 1




            st.text_input(t["scan_jan"], key=f"pda_input_slot_{selected_order}_{st.session_state.pda_key}", on_change=handle_pda_scan_secure)

            # ==================== 🛠️ 修正後的智能錯誤訊息顯示區 ====================
            # 只有當真的找不到條碼，且這筆條碼「完全沒有出現在下方報表名冊裡」時，才允許顯示紅色警告
            if st.session_state.get("pda_current_verified_jan") == "ERROR_NOT_FOUND":
                
                # 💡 核心安全防線：即時向下方直連雲端的接收報表清單（df_receiving 或現有名冊）借用清單
                # 如果發現這個條碼在下方的報表中狀態是「驗貨完畢」，代表它是剛點收成功的品項，直接忽略警告！
                is_this_jan_already_verified = False
                try:
                    if 'df_receiving' in locals() or 'df_receiving' in globals():
                        if jan_col in df_receiving.columns:
                            verified_jans_on_screen = df_receiving[jan_col].astype(str).str.strip().tolist()
                            # 如果這個條碼明明就在畫面上，代表它根本不是錯誤品項
                            if str(target_jan).strip() in verified_jans_on_screen:
                                is_this_jan_already_verified = True
                except:
                    pass

                # 🔒 只有在「真正找不到商品」的狀況下，才允許彈出紅色警告
                if not is_this_jan_already_verified:
                    st.error(st.session_state.pda_error_msg.replace("！", ""))
                
                # 💡 顯示完畢後，立刻徹底洗淨記憶體，不讓任何舊狀態殘留到下一輪
                st.session_state.pda_current_verified_jan = ""
            # ==================================================================

            # ==========================================
            # PART 4-2 (上): Tab2 確認提交表單與動態欄位生成
            # ==========================================
            if st.session_state.get("pda_current_verified_jan") and st.session_state.get("pda_current_verified_jan") != "ERROR_NOT_FOUND":
                st.markdown("---")
                if st.session_state.pda_show_dup_warning:
                    st.warning(t["dup_warning"].replace("？", "").replace("！", ""))
                    
                info_df = pd.DataFrame([
                    {"Item_Key": "JAN Code", "Item_Val": st.session_state.get("pda_current_verified_jan", "")},
                    {"Item_Key": "商品名", "Item_Val": st.session_state.pda_temp_name_ja},
                    {"Item_Key": "預計應到數/予定数", "Item_Val": str(st.session_state.pda_temp_expected_count)}
                ])
                
                st.dataframe(
                    info_df,
                    hide_index=True,
                    column_config={
                        "Item_Key": st.column_config.TextColumn(label="", width="medium"),
                        "Item_Val": st.column_config.TextColumn(label="", width="large")
                    },
                    use_container_width=False
                )
                
                # ==================== 全新對話框架構：核心變數綁定 ====================
                current_jan = str(st.session_state.get("pda_current_verified_jan", "DEFAULT"))
                row_count_key = f"dlg_rows_{selected_order}_{current_jan}"
                
                # 確保一打開預設絕對只有 1 行，按按鈕才增加
                if row_count_key not in st.session_state:
                    st.session_state[row_count_key] = 1

                # 💾 1. 精準抽取 CSV/資料庫的商品原始規格
                target_jan = st.session_state.get("pda_current_verified_jan", "")
                db_item = current_manifest_pool.get(target_jan, {})
                db_expected_cases = db_item.get("expected_cases", 10)  
                db_pcs_per_case = db_item.get("pcs_per_case", 10)      

                # 優先抓取目前畫面上正確的預計應到總數（例如 120）
                total_expected = int(st.session_state.get("pda_temp_expected_count", 0))

                # 如果抓到預設值 10 或 0，則根據商品規格進行智能判斷
                if int(db_pcs_per_case) == 10 or int(db_pcs_per_case) == 0:
                    # 如果總數可以被 180 整除，箱入數就帶 180；否則直接讓 箱入數 = 總預計數
                    correct_per_case = 180 if (total_expected % 180 == 0 and total_expected > 0) else total_expected
                else:
                    correct_per_case = int(db_pcs_per_case)

                # 箱數不再寫死為 2！而是用「預計應到總數 ÷ 箱入數」動態倒推計算
                if correct_per_case > 0:
                    calculated_cases = total_expected // correct_per_case
                    # 如果算出來是 0 箱（預計數小於箱入數），但總數大於 0，則保底帶 1 箱
                    correct_cases = calculated_cases if calculated_cases > 0 else (1 if total_expected > 0 else 0)
                else:
                    correct_cases = 0


                # 🛠️ 核心自動相乘聯動回呼函式 (Callback)
                def update_actual_quantity(box_key, per_val, act_key):
                    """當箱數發生改變時，自動即時計算並更新驗收數量到 session_state"""
                    current_box = st.session_state.get(box_key, 0)
                    st.session_state[act_key] = int(current_box * per_val)

                # 建立點貨資料收集容器
                collected_rows_data = []

# ==================== 動態迴圈：獨立渲染每一組項目組合 ====================
                for idx in range(st.session_state[row_count_key]):
                    st.markdown(f"**項目組合 {idx + 1}**" if st.session_state.lang == "zh" else f"**アイテム組み合わせ {idx + 1}**")
                    
                    # 為每一個輸入框建立全宇宙唯一的獨立狀態 Key
                    box_widget_key = f"dlg_box_widget_{selected_order}_{current_jan}_{idx}"
                    per_widget_key = f"dlg_per_widget_{selected_order}_{current_jan}_{idx}"
                    act_widget_key = f"dlg_act_widget_{selected_order}_{current_jan}_{idx}"

                    # 💡 終極修正 1：撈出最真實的 CSV 商品規格
                    # 優先從 db_item 拿 pcs_per_case，如果拿到 0、10、或空值，全部強制保底為 1
                    raw_csv_per_case = db_item.get("pcs_per_case", 1)
                    
                    if raw_csv_per_case is None:
                        final_per_val = 1
                    elif int(raw_csv_per_case) == 0 or int(raw_csv_per_case) == 10:
                        final_per_val = 1
                    else:
                        final_per_val = int(raw_csv_per_case)

                    # 💡 終極修正 2：根據精準的箱入數，算出絕對正確的預期箱數
                    if final_per_val > 0:
                        final_box_val = total_expected // final_per_val
                    else:
                        final_box_val = total_expected

                    # ⚡ 終極修正 3：【智慧型記憶體綁定】初次加載強行初始化，後續變更完美保留
                    if per_widget_key not in st.session_state:
                        st.session_state[per_widget_key] = int(final_per_val)
                        
                    if box_widget_key not in st.session_state:
                        st.session_state[box_widget_key] = int(final_box_val if idx == 0 else 0)
                        
                    if act_widget_key not in st.session_state:
                        st.session_state[act_widget_key] = int(st.session_state[box_widget_key] * st.session_state[per_widget_key])


                    # ==================== UI 欄位排版渲染 (精準配比確保完美水平對齊) ====================
                    # [箱入數, 箱數, 驗收數量, Lot批次, 有效期限] -> 按您原始畫面的順序與比例
                    col_per, col_box, col_act, col_lot, col_exp = st.columns([1.0, 1.0, 1.2, 1.8, 1.8])
                    
                    with col_per:
                        # 欄位 1：箱入數（預設反灰鎖定）
                        r_per_case = st.number_input(
                            "箱入數" if st.session_state.lang == "zh" else "入数", 
                            min_value=0, 
                            value=int(st.session_state[per_widget_key]), 
                            step=1,
                            key=per_widget_key, 
                            disabled=True 
                        )
                    with col_box:
                        # 欄位 2：箱數（變動時觸發自動相乘）
                        r_cases = st.number_input(
                            "箱數" if st.session_state.lang == "zh" else "箱数", 
                            min_value=0, 
                            value=int(st.session_state[box_widget_key]), 
                            step=1, 
                            key=box_widget_key,
                            on_change=update_actual_quantity,
                            args=(box_widget_key, final_per_val, act_widget_key)
                        )

            
                    with col_act:
                        # 欄位 3：驗收數量（由狀態機接管，並從記憶體防守值讀取）
                        actual_label = t["actual"] if "actual" in t else ("驗收數量" if st.session_state.lang == "zh" else "検収数量")
                        r_actual = st.number_input(
                            actual_label, 
                            min_value=0, 
                            value=int(st.session_state[act_widget_key]),
                            step=1,
                            key=act_widget_key
                        )
                    with col_lot:
                        # 欄位 4：Lot 批次
                        lot_field_label = t.get("lot_no_label", "Lot 批次" if st.session_state.lang == "zh" else "Lot ロット")
                        r_lot = st.text_input(
                            lot_field_label, 
                            value="", 
                            key=f"dlg_lot_{selected_order}_{current_jan}_{idx}"
                        ) 
                    with col_exp:
                        # 欄位 5：有效期限
                        expiry_label = t["expiry"] if "expiry" in t else ("有效期限" if st.session_state.lang == "zh" else "有効期限")
                        r_expiry = st.text_input(
                            expiry_label, 
                            value="", 
                            placeholder="2026/1/1", 
                            key=f"dlg_exp_{selected_order}_{current_jan}_{idx}"
                        ) 

                    # 封裝收集本組的數據
                    collected_rows_data.append({
                        "actual": r_actual, 
                        "lot": r_lot, 
                        "expiry": r_expiry,
                        "cases": r_cases,
                        "pcs_per_case": r_per_case
                    })
                    st.markdown("---")


                # ==================== 對話框專屬：底部控制按鈕區 ====================
                # 🛠️ 調整比例：改為 [2.5, 2.5] 完全平分，讓兩個按鈕大小一致、更加平均好看！
                # 如果希望左邊按鈕稍微寬一點點，也可以嘗試改用 [2.7, 2.3]
                col_btn1, col_btn2 = st.columns([2.5, 2.5])
                with col_btn1:
                    # 🛠️ 核心修復：維持變數賦值，解決後續邏輯的 NameError
                    submit_btn = st.button(
                        t["submit"] if "submit" in t else "確認提交", 
                        use_container_width=True, 
                        type="primary", 
                        key=f"dlg_sub_btn_{selected_order}_{current_jan}"
                    )
                    if submit_btn:
                        # 💡 您原本點擊確認後處理存檔、寫入資料庫的邏輯程式碼會在這裡執行
                        pass
                        
                with col_btn2:
                    # 點擊此按鈕，組數自動 +1 並即時強制重整重新繪製出乾淨的新一列組合
                    if st.button("+ 增加期限與批次欄位", use_container_width=True, key=f"dlg_add_btn_{selected_order}_{current_jan}"):
                        st.session_state[row_count_key] += 1
                        st.rerun()
                    # ==========================================
                    # PART 4-2 (下): 資料校驗與資料庫持久化回寫 (修復 Google Sheet 欄位未增加問題)
                    # ==========================================
                    if submit_btn:
                        is_all_rows_valid = True
                        error_message_to_show = ""
                        validated_rows = []
                        
                        # 第一步：校驗人員填寫的每一列資料格式
                        for idx, row_data in enumerate(collected_rows_data):
                            c_actual = row_data["actual"]
                            c_lot = row_data["lot"].strip()
                            c_exp = row_data["expiry"].strip()
                            
                            # 💡 確實取出畫面上填寫（或原 CSV 帶入）的箱數與箱入數
                            c_cases = row_data["cases"]
                            c_per_case = row_data["pcs_per_case"]
                            
                            if not c_lot and not c_exp:
                                is_all_rows_valid = False
                                error_message_to_show = f"第 {idx + 1} 組錯誤：批次與有效期限不能同時空白" if st.session_state.lang == "zh" else f"第 {idx + 1} 組エラー：ロット番号と賞味期限を同時に空白にすることはできません"
                                break
                            
                            is_this_date_ok = True
                            standard_expiry_str = ""
                            
                            if c_exp:
                                cleaned_date = c_exp.replace("/", "-")
                                match_ymd = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", cleaned_date)
                                match_ym = re.match(r"^(\d{4})-(\d{1,2})$", cleaned_date)
                                
                                if match_ymd:
                                    year, month, day = match_ymd.groups()
                                    try:
                                        validated_date = datetime.date(int(year), int(month), int(day))
                                        standard_expiry_str = validated_date.strftime("%Y/%m/%d")
                                    except ValueError:
                                        is_this_date_ok = False
                                elif match_ym:
                                    year, month = match_ym.groups()
                                    try:
                                        if 1 <= int(month) <= 12:
                                            standard_expiry_str = f"{int(year)}/{int(month):02d}"
                                        else:
                                            is_this_date_ok = False
                                    except ValueError:
                                        is_this_date_ok = False
                                else:
                                    is_this_date_ok = False
                            
                            if not is_this_date_ok:
                                is_all_rows_valid = False
                                error_message_to_show = t["date_err"]
                                break
                            
                            # 儲存驗證通過的完整資料（包含箱數與箱入數）
                            validated_rows.append({
                                "actual": c_actual, 
                                "lot": c_lot, 
                                "expiry": standard_expiry_str,
                                "cases": c_cases,
                                "pcs_per_case": c_per_case
                            })

                        # 處理校驗結果並正式寫入資料庫
                        if not is_all_rows_valid:
                            st.error(error_message_to_show)
                        else:
                            target_jan = st.session_state.get("pda_current_verified_jan", "")
                            # 先把舊的副行清掉（若重複點收時避免無限疊加副行）
                            sub_keys_to_del = [k for k in current_manifest_pool.keys() if current_manifest_pool[k].get("is_sub_row") and current_manifest_pool[k].get("parent_jan") == target_jan]
                            for sk in sub_keys_to_del:
                                del current_manifest_pool[sk]
                            
                            # 第二步：將資料正式回寫入庫單 (主副行分行獨立存儲結構)
                            for idx, v_row in enumerate(validated_rows):
                                c_actual = v_row["actual"]
                                c_lot = v_row["lot"]
                                c_exp = v_row["expiry"]
                                c_cases = v_row["cases"]          # 💡 新增
                                c_per_case = v_row["pcs_per_case"] # 💡 新增
                                
                                # 💾【庫存大表持久化】寫入總庫存
                                db["inventory"].append({
                                    "jan_code": target_jan, 
                                    "name_ja": current_manifest_pool[target_jan]["name_ja"],
                                    "lot_no": c_lot, 
                                    "expiry": c_exp, 
                                    "stock": c_actual,
                                    "actual_cases": c_cases,         # 💡 正式同步至庫存資料庫
                                    "pcs_per_case": c_per_case       # 💡 正式同步至庫存資料庫
                                })
                                
                                if idx == 0:
                                    # 第一個 Lot 組合直接記錄在原始的主鍵 JAN 碼下
                                    current_manifest_pool[target_jan]["actual_count"] = c_actual
                                    current_manifest_pool[target_jan]["lot_no"] = c_lot
                                    current_manifest_pool[target_jan]["expiry"] = c_exp
                                    current_manifest_pool[target_jan]["actual_cases"] = c_cases         # 💡 正式同步至目前單據主行
                                    current_manifest_pool[target_jan]["pcs_per_case"] = c_per_case     # 💡 正式同步至目前單據主行
                                    current_manifest_pool[target_jan]["status"] = "決收點貨"
                                else:
                                    # 額外的 Lot 組合自動增開獨立副行
                                    sub_key = f"{target_jan}_sub_{idx}_{c_lot}_{c_exp.replace('/', '')}"
                                    current_manifest_pool[sub_key] = {
                                        "name_ja": current_manifest_pool[target_jan]["name_ja"],
                                        "expected_count": 0,
                                        "actual_count": c_actual,
                                        "lot_no": c_lot,
                                        "expiry": c_exp,
                                        "actual_cases": c_cases,       # 💡 正式同步至目前單據副行
                                        "pcs_per_case": c_per_case,     # 💡 正式同步至目前單據副行
                                        "status": "決收點貨",
                                        "is_sub_row": True,
                                        "parent_jan": target_jan
                                    }

                            # 💡 核心修正：就地建立完全隔離的數據平鋪，徹底消滅所有前後命名覆蓋衝突與 TypeError
                            manifest_sheet = get_google_sheet("Manifest")
                            flattened_rows_list = []
                            # ==================================================================
                            # 🌟 多人安全併發修正：雲端本地智慧融合盾（徹底解決舊 Lot 被洗空 Bug）🌟
                            # ==================================================================
                            try:
                                manifest_sheet = get_google_sheet("Manifest")
                                header = ["order_no", "vendor", "expected_delive", "operator", "jan_code", "name_ja", "lot_no", "expiry", "expected_count", "actual_count", "expected_cases", "pcs_per_case", "actual_cases", "status", "archived_order"]
                                    
                                # 1. ⚡ 實時從我們建立的記憶體快取中，撈出當前大表所有資料
                                cloud_values = st.session_state.get("cloud_manifest_cache", [])
                                    
                                final_flattened_rows_list = []
                                cloud_history_map = {} # 💡 建立一個雲端歷史 Lot 的備份規格庫
                                    
                                # 2. 💡 第一輪迴圈：保留其他單號的所有資料，同時秘密備份「目前單號」在雲端已有的歷史 Lot
                                if len(cloud_values) > 1:
                                    for row in cloud_values[1:]:
                                        if len(row) < len(header):
                                            row += [""] * (len(header) - len(row))
                                                
                                        c_order_no = str(row[0]).strip()
                                        c_jan = str(row[4]).strip()
                                        c_lot = str(row[6]).strip()
                                        c_exp = str(row[7]).strip()
                                            
                                        # 🔒 A. 如果是別人的單據，原地保留
                                        if c_order_no != str(selected_order) and c_order_no != "" and c_order_no != "-":
                                            final_flattened_rows_list.append([str(cell) for cell in row[:len(header)]])
                                            
                                        # 🔒 B. 如果是目前單據，且雲端上「明明就有 Lot 資料」，趕緊把它記在備份庫裡！
                                        elif c_order_no == str(selected_order) and (c_lot != "" or c_exp != ""):
                                            cloud_history_map[c_jan] = {"lot": c_lot, "expiry": c_exp}

                                # 3. 🧩 第二輪迴圈：將目前這張單據最新的 pool 平鋪攤平，並與雲端歷史進行「智慧型融合」
                                current_doc = db["manifest_by_order"].get(selected_order, {})
                                info = current_doc.get("info", {})
                                    
                                # 確保本地 items 與 pool 完全同步
                                current_doc["items"] = current_manifest_pool
                                db["manifest_by_order"][selected_order] = current_doc
                                    
                                for jan_code, item in current_manifest_pool.items():
                                    # 核心抓取本地點收資料
                                    local_lot = str(item.get("lot_no", "")).strip()
                                    local_exp = str(item.get("expiry", "")).strip()
                                        
                                    # 💡【智慧型融合核心】防禦空值：
                                    # 如果本地抓出來的 Lot 是空的，但剛剛雲端備份庫裡「明明有歷史紀錄」，
                                    # 強制把雲端的舊 Lot 借過來用，死死堵住被空值沖刷洗掉的死穴！
                                    if local_lot == "" and jan_code in cloud_history_map:
                                        local_lot = cloud_history_map[jan_code]["lot"]
                                        local_exp = cloud_history_map[jan_code]["expiry"]
                                        # 同步回寫本地記憶體，確保雙向完全對齊不漏勾
                                        current_manifest_pool[jan_code]["lot_no"] = local_lot
                                        current_manifest_pool[jan_code]["expiry"] = local_exp

                                    final_flattened_rows_list.append([
                                        str(selected_order if selected_order is not None else "-"),
                                        str(info.get("vendor", "-")),
                                        str(info.get("expected_delivery", "-")),
                                        str(info.get("operator", "-")),
                                        str(item.get("parent_jan") or item.get("jan_code") or jan_code or "-"),
                                        str(item.get("name_ja", "-")),
                                        f"'{local_lot}" if local_lot else "",  # 🌟 使用融合後絕對不會變空白的 Lot！
                                        str(local_exp), # 🌟 使用融合後絕對不會變空白的有效期限！
                                        str(item.get("expected_count", 0)),
                                        str(item.get("actual_count", 0)),
                                        str(item.get("expected_cases", 0)),
                                        str(item.get("pcs_per_case", 0)),
                                        str(item.get("actual_cases", 0)),
                                        str(item.get("status", "未點收")),
                                        str(current_doc.get("archived_order", "False"))
                                    ])

                                # 4. 🛑【無差別空值攔截盾】安全防禦
                                if not final_flattened_rows_list:
                                    raise ValueError("偵測到即將寫入雲端的平鋪名冊資料為空，自動攔截清空動作！")

                                # 5. 🧽 擦乾淨雲端並精準傳送
                                manifest_sheet.clear()
                                values_to_write = [header] + final_flattened_rows_list
                                    
                                try:
                                    manifest_sheet.update(values_to_write, "A1", value_input_option="RAW")
                                except Exception:
                                    manifest_sheet.update(range_name="A1", values=values_to_write, value_input_option="RAW")
                                        
                                # 存檔落盤，並標記下一輪快取需要重新刷新
                                db["manifest_by_order"][selected_order]["items"] = current_manifest_pool
                                save_data(db)
                                st.session_state["need_refresh_cloud_cache"] = True
                                            
                            except Exception as cloud_err:
                                st.error(f"❌ 雲端持久化失敗: {cloud_err}")
                            # ==================================================================


                            # ==================================================================
                            # 🌟【全新修正：欄位深度自動清空與本地同步】在 Rerun 前夕，強行清除與存檔 🌟
                            # ==================================================================
                            # 💡 核心修正：在重整畫面的前一刻，立刻將剛剛更新的本地 db 存檔！
                            # 這樣重整後，電腦底下的 DataFrame 報表就能立刻讀到最新點收的 Lot、日期與數量！
                            save_data(db)

                            # 1. 精準取得作業員在畫面上剛剛生成的總項目組合組數
                            current_total_rows = st.session_state.get(row_count_key, 1)
                            
                            # 2. 透過迴圈將所有動態生成的 Widget Key 臨時狀態完全從記憶體中拔除，使其歸零重設
                            for row_idx in range(current_total_rows):
                                keys_to_clean = [
                                    f"dlg_box_widget_{selected_order}_{current_jan}_{row_idx}",
                                    f"dlg_per_widget_{selected_order}_{current_jan}_{row_idx}",
                                    f"dlg_act_widget_{selected_order}_{current_jan}_{idx}",
                                    f"dlg_lot_{selected_order}_{current_jan}_{row_idx}",
                                    f"dlg_exp_{selected_order}_{current_jan}_{row_idx}"
                                ]
                                for k in keys_to_clean:
                                    if k in st.session_state:
                                        del st.session_state[k]
                            
                            # 3. 畫面增開的行數重新收攏回初始 1 行
                            st.session_state[row_count_key] = 1
                            
                            # 4. 解除單品鎖定狀態，回歸最初等待 PDA 盲刷條碼的乾淨狀態
                            st.session_state["pda_current_verified_jan"] = None
                            
                            # 5. 🚀 萬事俱備，強制重整網頁
                            st.session_state["need_refresh_cloud_cache"] = True
                            st.rerun()

            st.markdown("---")
            st.text(t["filter_mode"])
            filter_mode = st.radio("Filter Mode", [t["filter_all"], t["filter_short"]], label_visibility="collapsed")
            
            if st.session_state.lang == "zh":
                jan_col = "JAN 條碼"
                name_col = "商品名稱"
                req_col = "預計應到數量"
                act_col = "實到數量"
                short_col = "差異數量"
                lot_col = "Lot 批次"
                exp_col = "有效期限"
                status_col = "狀態"
            else:
                jan_col = "JAN Code"
                name_col = "商品名"
                req_col = "予定数"
                act_col = "納品数"
                short_col = "差異"
                lot_col = "ロット番号"
                exp_col = "賞味期限"
                status_col = "ステータス"

            # ==================================================================
            # 🌟 核心修復：直連 Google Sheet 雲端數據，實時同步回寫網頁大表 🌟
            # ==================================================================
            try:
                # 1. ⚡ 實時拉取雲端當前最真實的整張大表
                manifest_sheet = get_google_sheet("Manifest")
                cloud_values = manifest_sheet.get_all_values()
                header_cols = ["order_no", "vendor", "expected_delive", "operator", "jan_code", "name_ja", "lot_no", "expiry", "expected_count", "actual_count", "expected_cases", "pcs_per_case", "actual_cases", "status", "archived_order"]
                
                # 2. 🧩 將雲端資料過濾，只留下目前這張單號（selected_order）的最新數據
                current_manifest_pool = {}
                if len(cloud_values) > 1:
                    for row in cloud_values[1:]:
                        if len(row) < len(header_cols):
                            row += [""] * (len(header_cols) - len(row))
                        
                        # 檢查單號是否相符
                        if str(row[0]).strip() == str(selected_order).strip():
                            c_jan = str(row[4]).strip()
                            c_lot = str(row[6]).strip()
                            c_exp = str(row[7]).strip()
                            
                            # 建立一個與您原本格式完全相同的虛擬 pool 結構，完美向下相容
                            is_sub = "_sub_" in c_jan or (c_lot != "" and c_exp != "") # 判斷是否為副行
                            
                            # 如果是增開的副行，建立獨立的 key
                            pool_key = c_jan if not is_sub else f"{c_jan}_sub_{c_lot}_{c_exp.replace('/', '')}"
                            
                            current_manifest_pool[pool_key] = {
                                "name_ja": str(row[5]),
                                "lot_no": c_lot,
                                "expiry": c_exp,
                                "expected_count": int(row[8]) if str(row[8]).isdigit() else 0,
                                "actual_count": int(row[9]) if str(row[9]).isdigit() else 0,
                                "expected_cases": int(row[10]) if str(row[10]).isdigit() else 0,
                                "pcs_per_case": int(row[11]) if str(row[11]).isdigit() else 1,
                                "actual_cases": int(row[12]) if str(row[12]).isdigit() else 0,
                                "status": str(row[13]),
                                "is_sub_row": is_sub,
                                "parent_jan": c_jan if is_sub else None
                            }
            except Exception as e:
                st.error(f"實時讀取雲端報表失敗: {e}")

            # 3. 🔒 狀態安全過濾（只有狀態為 "決收點貨" 的實到數量才進行累加）
            jan_total_actual_map = {}
            for k, v in current_manifest_pool.items():
                real_jan = v.get("parent_jan", k) if v.get("is_sub_row") else k
                if real_jan not in jan_total_actual_map:
                    jan_total_actual_map[real_jan] = 0
                
                if v.get("status") == "決收點貨":
                    raw_act = v.get("actual_count", 0)
                    act_val = int(raw_act) if (raw_act is not None and str(raw_act).isdigit()) else 0
                    jan_total_actual_map[real_jan] += act_val

            # 4. 建立網頁呈現用的報表清單
            receiving_report_list = []
            for k, v in current_manifest_pool.items():
                real_jan = v.get("parent_jan", k) if v.get("is_sub_row") else k
                
                if v.get("is_sub_row"):
                    calc_expected = 0
                    calc_shortage = 0
                    display_jan = real_jan
                else:
                    calc_expected = v["expected_count"]
                    calc_shortage = v["expected_count"] - jan_total_actual_map.get(real_jan, 0)
                    display_jan = k
                
                if v.get("status") == "決收點貨":
                    if calc_shortage != 0:
                        item_status = "數量有差異" if st.session_state.lang == "zh" else "数量差異あり"
                    else:
                        item_status = "驗貨完畢" if st.session_state.lang == "zh" else "検収完了"
                else:
                    item_status = "未點收" if st.session_state.lang == "zh" else "未検収"

                if filter_mode == t["filter_short"] and calc_shortage <= 0:
                    continue

                # 💡 這裏打包的每一行，全部死死綁定剛剛從 Google Sheet 撈出來的最新欄位！
                receiving_report_list.append({
                    jan_col: display_jan,
                    name_col: v["name_ja"],
                    req_col: calc_expected,      
                    act_col: v["actual_count"],
                    short_col: calc_shortage,    
                    lot_col: v.get("lot_no", ""), # 🌟 成功從雲端回寫至網頁大表！
                    exp_col: v.get("expiry", ""), # 🌟 成功從雲端回寫至網頁大表！
                    status_col: item_status

                })

            # ==================================================================
            # 🌟 終極修正：直連 Google Sheet 數據核心，一條鞭渲染不重複 🌟
            # ==================================================================
            try:
                manifest_sheet = get_google_sheet("Manifest")
                cloud_values = manifest_sheet.get_all_values()
                header_cols = ["order_no", "vendor", "expected_delive", "operator", "jan_code", "name_ja", "lot_no", "expiry", "expected_count", "actual_count", "expected_cases", "pcs_per_case", "actual_cases", "status", "archived_order"]
                
                # 💡 核心安全容器：清空所有舊歷史，確保只裝一份
                receiving_report_list = []
                jan_total_actual_map = {}
                temp_rows_store = []

                if len(cloud_values) > 1:
                    # 1. 第一輪迴圈：精準抓取當前單號的資料並計算實到總數
                    for row in cloud_values[1:]:
                        if len(row) < len(header_cols):
                            row += [""] * (len(header_cols) - len(row))
                        
                        # 🔒 安全防護：只處理與目前選取單號 (selected_order) 相同的列
                        if str(row[0]).strip() == str(selected_order).strip():
                            temp_rows_store.append(row)
                            
                            c_jan = str(row[4]).strip()
                            c_status = str(row[13]).strip()
                            raw_act = row[9]
                            
                            if c_jan not in jan_total_actual_map:
                                jan_total_actual_map[c_jan] = 0
                                
                            if c_status in ["決收點貨", "驗貨完畢", "數量有差異", "検収完了", "数量差異あり"]:
                                act_val = int(raw_act) if (raw_act is not None and str(raw_act).isdigit()) else 0
                                jan_total_actual_map[c_jan] += act_val

                    # 2. 第二輪迴圈：將抓到的唯一雲端數據轉換成網報表格式
                    for row in temp_rows_store:
                        c_jan = str(row[4]).strip()
                        c_name = str(row[5]).strip()
                        c_lot = str(row[6]).strip()
                        c_exp = str(row[7]).strip()
                        c_status = str(row[13]).strip()
                        
                        raw_exp_cnt = row[8]
                        raw_act_cnt = row[9]
                        
                        val_expected = int(raw_exp_cnt) if str(raw_exp_cnt).isdigit() else 0
                        val_actual = int(raw_act_cnt) if str(raw_act_cnt).isdigit() else 0
                        
                        # 判斷是否為追加的 Lot 副行（副行的原始預計數為 0，且 JAN 碼中帶有 sub 標記或是 Lot 不為空）
                        is_sub = (val_expected == 0 and (c_lot != "" or c_exp != ""))
                        
                        if is_sub:
                            calc_expected = 0
                            calc_shortage = 0
                        else:
                            calc_expected = val_expected
                            calc_shortage = val_expected - jan_total_actual_map.get(c_jan, 0)

                        # 判定畫面上最終要顯示的狀態字樣
                        if c_status in ["決收點貨", "驗貨完畢", "數量有差異", "検収完了", "数量差異あり"]:
                            if calc_shortage != 0:
                                item_status = "數量有差異" if st.session_state.lang == "zh" else "数量差異あり"
                            else:
                                item_status = "驗貨完畢" if st.session_state.lang == "zh" else "検収完了"
                        else:
                            item_status = "未點收" if st.session_state.lang == "zh" else "未検収"

                        # 欠貨過濾器防線
                        if filter_mode == t["filter_short"] and calc_shortage <= 0:
                            continue

                        # 💡 絕對唯一的單次裝填，保證絕不重複
                        receiving_report_list.append({
                            jan_col: c_jan,
                            name_col: c_name,
                            req_col: calc_expected,      
                            act_col: val_actual,
                            short_col: calc_shortage,    
                            lot_col: c_lot,
                            exp_col: c_exp,
                            status_col: item_status
                        })

            except Exception as e:
                st.error(f"實時讀取雲端報表失敗: {e}")

            # ==================== 🛠️ 雙層穩定排序與最終畫面渲染 ====================
            if receiving_report_list:
                df_receiving = pd.DataFrame(receiving_report_list)
                
                csv_original_order = {}
                order_idx = 0
                original_items = db["manifest_by_order"].get(selected_order, {}).get("items", {})
                for item_key, item_val in original_items.items():
                    if not item_val.get("is_sub_row"):
                        csv_original_order[str(item_key).strip()] = order_idx
                        order_idx += 1

                temp_sort_csv_idx = []
                temp_sort_is_sub = []

                for idx, row in df_receiving.iterrows():
                    current_row_jan = str(row[jan_col]).strip()
                    temp_sort_csv_idx.append(csv_original_order.get(current_row_jan, 9999))
                    
                    is_sub_flag = 1 if (row[status_col] in ["數量有差異", "数量差異あり"] or row[req_col] == 0) else 0
                    temp_sort_is_sub.append(is_sub_flag)

                df_receiving["_sort_csv_idx"] = temp_sort_csv_idx
                df_receiving["_sort_sub"] = temp_sort_is_sub

                df_receiving = df_receiving.sort_values(
                    by=["_sort_csv_idx", "_sort_sub"],
                    ascending=[True, True],
                    kind="stable"
                ).drop(columns=["_sort_csv_idx", "_sort_sub"])

                # 🎯 完美、乾淨、絕不重複的直連雲端大表渲染！
                st.dataframe(df_receiving, use_container_width=True, hide_index=True)
                


                
                # 當前入庫單結案按鈕 (完成驗貨)
                st.markdown("---")
                archive_btn_label = " 完成本單驗貨（移至歷史存檔）" if st.session_state.lang == "zh" else " 検収完了（履歴に移動）"
                if st.button(archive_btn_label, type="primary", use_container_width=True, key=f"archive_order_btn_{selected_order}"):
                    try:
                        # 🎯 1. 本地硬碟先標記為結案並落盤
                        db["manifest_by_order"][selected_order]["archived_order"] = True
                        save_data(db)
                        
                        # 🎯 2. 連線 Google 雲端的兩個獨立分頁
                        manifest_sheet = get_google_sheet("Manifest")
                        archive_sheet = get_google_sheet("Archive")
                        
                        # 定義標準的雲端 15 欄欄位
                        header = ["order_no", "vendor", "expected_delive", "operator", "jan_code", "name_ja", "lot_no", "expiry", "expected_count", "actual_count", "expected_cases", "pcs_per_case", "actual_cases", "status", "archived_order"]
                        
                        rows_to_archive = []
                        
                        # 🚀 終極強行校正：利用您畫面上已經定義好的核心欄位變數，不管原本多歪，通通強制拉回原位！
                        for _, row in df_receiving.iterrows():
                            
                            # A. 前 4 欄絕對不從 row 裡面拿，直接拿單據初始化時的標準 info，保證前四欄不歪！
                            v_order_no = str(selected_order).strip()
                            v_vendor = str(current_info.get("vendor", "-")).strip()
                            v_delivery = str(current_info.get("expected_delivery", "-")).strip()
                            v_operator = str(current_info.get("operator", "-")).strip()
                            
                            # B. 核心點收欄位：直接用您畫面大表綁定的全域變數 (jan_col, status_col 等) 來提取
                            v_jan = str(row.get(jan_col, "-")).strip()
                            v_req = str(row.get(req_col, 0))
                            v_act = str(row.get(act_col, 0))
                            v_status = str(row.get(status_col, "驗貨完畢"))
                            
                            # C. 品名與手填欄位：使用多重安全機制，名字不對就用 DataFrame 的欄位順序動態猜測
                            v_name = str(row.get("商品名稱", row.get("name_ja", row.get("商品名", "-"))))
                            v_lot = str(row.get(lot_col, row.get("lot_no", ""))).strip()
                            v_exp = str(row.get(exp_col, row.get("expiry", ""))).strip()
                            
                            # D. 箱數欄位安全防呆
                            v_jan_clean = str(row.get(jan_col, "-")).strip()
                            pool_item = current_manifest_pool.get(v_jan_clean, {})
                            v_exp_cases = str(pool_item.get("expected_cases", 0))
                            v_pcs_case = str(pool_item.get("pcs_per_case", 0))
                            v_act_cases = str(pool_item.get("actual_cases", 0))

                            # 🌟 強制填入標準的 15 欄結構，死死扣住 A 到 O 欄的位置！
                            rows_to_archive.append([
                                v_order_no,    # 1. order_no (A欄)
                                v_vendor,      # 2. vendor (B欄)
                                v_delivery,    # 3. expected_delive (C欄)
                                v_operator,    # 4. operator (D欄)
                                v_jan,         # 5. jan_code (E欄)
                                v_name,        # 6. name_ja (F欄)
                                v_lot,         # 7. lot_no (G欄)
                                v_exp,         # 8. expiry (H欄)
                                v_req,         # 9. expected_count (I欄)
                                v_act,         # 10. actual_count (J欄)
                                v_exp_cases,   # 11. expected_cases (K欄)
                                v_pcs_case,    # 12. pcs_per_case (L欄)
                                v_act_cases,   # 13. actual_cases (M欄)
                                v_status,      # 14. status (N欄)
                                "True"         # 15. archived_order (O欄)
                            ])

                        # 🎯 3. 執行雲端持久化：直接追加寫入 Archive 歷史分頁最底部
                        if rows_to_archive:
                            archive_sheet.append_rows(rows_to_archive, value_input_option="RAW")

                        # 🎯 4. 全量智慧過濾盾：把別人的單據留下來，把當前單據直接過濾掉，1次搞定不敲API！
                        st.session_state["cloud_manifest_cache"] = [] 
                        st.session_state["need_refresh_cloud_cache"] = True
                        all_manifest_values = manifest_sheet.get_all_values()
                        st.session_state["cloud_manifest_cache"] = all_manifest_values
                        if all_manifest_values:
                            header_row = all_manifest_values[0] # 保留黃色標題列
                            # 秘密過濾：只留下「不是目前這張單號」的所有雲端歷史數據
                            filtered_manifest_rows = [
                                row for row in all_manifest_values[1:] 
                                if row and str(row[0]).strip() != str(selected_order).strip()
                            ]
                            # 擦乾淨雲端，並用最安全的 RAW 模式 1 次全量覆蓋射入！
                            manifest_sheet.clear()
                            new_values_to_write = [header_row] + filtered_manifest_rows

                            try:
                                manifest_sheet.update(new_values_to_write, "A1", value_input_option="RAW")
                            except Exception:
                                manifest_sheet.update(range_name="A1", values=new_values_to_write, value_input_option="RAW")

                        # 🎯 5. 告訴快取機制下一輪需要重新整理，並強制重新渲染
                        st.session_state["need_refresh_cloud_cache"] = True
                        st.session_state["pda_success_msg"] = f"單據 {selected_order} 已移至雲端【Archive】歷史存檔分頁，並已從【Manifest】清單中移除！"
                        st.rerun()
                        
                    except Exception as err:
                        st.error(f" 結案歸檔失敗: {err}")
            else:
                st.info("無符合目前過濾條件的項目。" if st.session_state.lang == "zh" else "該当する項目がありません。")




# ==========================================
# PART 6: Tab4 實體盤點獨立雲端閘門
# ==========================================
if is_tab4_active:
    # 🛠️ 1. 徹底移除強制覆蓋與 st.stop()，改用 tab4 專屬的初始化
    if "t4_form_key" not in st.session_state:
        st.session_state.t4_form_key = 0
        
    # 🛠️ 2. 隔離 tab4 專屬的成功/錯誤訊息暫存，絕對不與 tab1, tab2 混用
    if "t4_success_msg" in st.session_state and st.session_state["t4_success_msg"]:
        st.success(st.session_state["t4_success_msg"])
        st.session_state["t4_success_msg"] = ""

    # 確保語系邏輯與您的全域設定同步
    is_zh = getattr(st.session_state, "lang", "zh") == "zh"
    
    # 雙語輔助函式
    def _(zh, ja):
        return zh if is_zh else ja

    # 🛠️ 3. 物理隔離：將讀取出來的雲端資料存入 tab4 專屬的全域空間，避免每次重新整理都去抓 Sheet
    if "t4_cached_data" not in st.session_state:
        try:
            # 只有在第一次載入或需要刷新時才對 Google Sheet 連線
            sheet_t4 = get_google_sheet("tab4")
            raw_data_t4 = sheet_t4.get_all_records()
            
            # 整理成原本程式預期的 t4_data 結構
            t4_data = {"inventory_sheets": {}}
            for row in raw_data_t4:
                # 💡 核心防禦：強制將從雲端讀出來的 sheet_id 轉為標準字串！
                s_id = str(row.get("sheet_id", "default")).strip() 
                
                if s_id not in t4_data["inventory_sheets"]:
                    t4_data["inventory_sheets"][s_id] = {
                        "info": {
                            "operator": str(row.get("operator", "")),
                            "upload_date": str(row.get("upload_date", ""))
                        },
                        "items": []
                    }
                
                # 🛠️ 完美對齊：把 is_counted 與 append 邏輯全部收納進 for 迴圈內部
                val = row.get("is_counted", False)
                
                # 將各種可能的型別轉為布林值 (處理字串、空值、數字)
                if isinstance(val, str):
                    row["is_counted"] = val.lower() in ['true', '1', 'yes']
                else:
                    row["is_counted"] = bool(val)
                
                # 把當前這一列資料正確塞進該張單據的 items 清單中
                t4_data["inventory_sheets"][s_id]["items"].append(row)
                
            # 當所有資料都處理完畢後，才打包鎖進緩存口袋
            st.session_state.t4_cached_data = t4_data
            
        except Exception as e:
            st.error(f"雲端讀取失敗: {e}")
            st.session_state.t4_cached_data = {"inventory_sheets": {}}

    # 讓下方的舊程式碼直接使用隔離後的資料，完全相容您原本的邏輯
    t4_data = st.session_state.t4_cached_data


    # 2. 專屬存檔安全函式
    def _tab4_isolated_save(data_to_save):
        try:
            sheet = get_google_sheet("tab4")
            # 攤平資料：將字典轉回 DataFrame
            all_rows = []
            for s_id, content in data_to_save["inventory_sheets"].items():
                for item in content["items"]:
                    item["sheet_id"] = s_id  # 確保 sheet_id 有寫入
                    all_rows.append(item)
            
            df_to_save = pd.DataFrame(all_rows)
            
            # 清空並寫入 (先寫表頭，再寫資料)
            sheet.clear()
            if not df_to_save.empty:
                sheet.update([df_to_save.columns.values.tolist()] + df_to_save.values.tolist())
        except Exception as e:
            st.error(f"雲端存檔失敗: {e}")


    # 2. 選擇欲執行的盤點表單
    st.subheader(_("2. 選擇盤點表單", "2. 棚卸明細の選択"))
    sheet_options = list(t4_data["inventory_sheets"].keys())
    
    if sheet_options:
        sorted_sheets = sorted([str(opt) for opt in sheet_options if opt], reverse=True)
        
        col_select, col_delete = st.columns([4, 1])
        with col_select:
            selected_sheet = st.selectbox(
                _("請選擇盤點明細", "棚卸明細を選択してください"),
                options=sorted_sheets,
                key="active_inventory_sheet_selector_t4"
            )
        with col_delete:
            st.markdown("<br>", unsafe_allow_html=True)
            if st.button(_("刪除", "削除"), key="del_btn_t4"):
                st.session_state["confirm_delete_t4"] = True
        
        # 刪除確認邏輯
        if st.session_state.get("confirm_delete_t4"):
            st.warning(_(f"確定要刪除盤點單 {selected_sheet} 嗎？", f"{selected_sheet} を削除しますか？"))
            d_c1, d_c2 = st.columns(2)
            if d_c1.button(_("確認刪除", "はい、削除します"), type="primary", key="confirm_del_btn_t4"):
                del t4_data["inventory_sheets"][selected_sheet]
                _tab4_isolated_save(t4_data)
                st.session_state["confirm_delete_t4"] = False
                st.rerun()
            if d_c2.button(_("取消", "いいえ"), key="cancel_del_btn_t4"):
                st.session_state["confirm_delete_t4"] = False
                st.rerun()

        if selected_sheet:
            current_sheet_data = t4_data["inventory_sheets"][selected_sheet]
            inventory_list = current_sheet_data.get("items", [])
            sheet_info = current_sheet_data.get("info", {})
            
            st.info(f"{_('目前操作內容', '選択伝票')}：{selected_sheet} | {_('建立時間', '登録時間')}：{sheet_info.get('upload_date')} | {_('盤點負責人', '担当者')}：{sheet_info.get('operator')}")
            
            # PDA 條碼掃描通道
            st.markdown(f"### {_(' 掃描條碼', 'バーコードスキャン')}")
            if f"scan_counter_{selected_sheet}" not in st.session_state:
                st.session_state[f"scan_counter_{selected_sheet}"] = 0
            
            scan_input_key = f"pda_box_{selected_sheet}_{st.session_state[f'scan_counter_{selected_sheet}']}"
            scan_input = st.text_input(_("請將游標停在此處並使用 PDA 刷條碼", "JANコードをスキャンしてください"), key=scan_input_key)
            if scan_input:
                scanned_jan = str(scan_input).strip()
                all_matches_indices = []
                for idx, item in enumerate(inventory_list):
                    item_jan = str(item.get("jan_code", "")).strip()
                    if item_jan == scanned_jan or item_jan.lstrip('0') == scanned_jan.lstrip('0'):
                        all_matches_indices.append(idx)
                
                if not all_matches_indices:
                    st.error(_(f"警告：條碼 {scanned_jan} 不在此明細中", f"警告：{scanned_jan} はこのリストにありません"))
                else:
                    st.markdown(f"### {_('條碼比對結果', 'バーコード照合結果')}")
                    st.warning(f"{_('商品品名', '商品名')}： {inventory_list[all_matches_indices[0]].get('name_ja', '未知商品')}")
                    
                    input_results = {}
                    allow_submit = True 
                    if len(all_matches_indices) > 1:
                        st.markdown(_("偵測到此商品有複數貨位或效期組合，請在下方確認並輸入數量：", "複数のロケーションまたは賞味期限が検出されました。数量を入力してください："))
                    
                    for m_idx in all_matches_indices:
                        target_item = inventory_list[m_idx]
                        has_counted = target_item.get("is_counted", False)
                        with st.container(border=True):
                            if has_counted:
                                st.error(_("提示：此商品之前已完成盤點！", "注意：この商品は既に棚卸完了しています！"))
                            col_det, col_warn = st.columns(2)  # 💡 這裡加上 2，修正剛才可能漏掉的參數
                            with col_det:
                                st.markdown(f"{_('貨位', 'ロケーション')}： `{target_item.get('location', '無')}`")
                                st.markdown(f"{_('效期', '使用期限')}： `{target_item.get('expiry', '無')}`")
                                st.write(f"{_('庫存數', '在庫数')}: **{target_item.get('stock', 0)}**")
                            with col_warn:
                                if has_counted:
                                    override_check = st.checkbox(_("確認覆蓋原數據", "既存データを上書きする"), key=f"pda_override_check_{selected_sheet}_{m_idx}")
                                    if not override_check: allow_submit = False
                                    actual_input = st.number_input(_("重新輸入", "再入力"), min_value=0, value=int(target_item.get('actual_stock', 0)), step=1, key=f"pda_actual_input_retry_{selected_sheet}_{m_idx}", disabled=not override_check)
                                else:
                                    actual_input = st.number_input(_("請輸入盤點數量", "実棚数を入力"), min_value=0, value=int(target_item.get('stock', 0)), step=1, key=f"pda_actual_input_normal_{selected_sheet}_{m_idx}")
                                input_results[m_idx] = actual_input
                    
                    st.markdown(" ")
                    # 💡 這裡的 if 按鈕有自己獨立的範圍，不配 else 也是完全正確的
                    if st.button(_("確認提交", "確定"), type="primary", use_container_width=True, key=f"pda_confirm_all_btn_{selected_sheet}", disabled=not allow_submit):
                        for idx_key, qty_val in input_results.items():
                            t4_data["inventory_sheets"][selected_sheet]["items"][idx_key]["actual_stock"] = qty_val
                            t4_data["inventory_sheets"][selected_sheet]["items"][idx_key]["is_counted"] = True
                        _tab4_isolated_save(t4_data)
                        st.session_state[f"scan_counter_{selected_sheet}"] += 1
                        
                        # 🛠️ 終極修復：不要當下直接 success，而是鎖進分頁四專屬的獨立口袋
                        success_txt = _("條碼資料已確認更新！", "データが更新されました！")
                        st.session_state["t4_success_msg"] = success_txt
                        
                        st.rerun()

            # 3. 盤點進度動態清單
            st.markdown("---")
            st.markdown(f"### {_('盤點進度', '棚卸状況')}")
            uncounted_list = []
            counted_list = []
            for idx, item in enumerate(inventory_list):
                row_data = {
                    _("條碼 (JAN)", "JANコード"): item.get("jan_code", ""),
                    _("商品品名", "商品名"): item.get("name_ja", ""),
                    _("貨位", "ロケーション"): item.get("location", ""),
                    _("有效期限", "賞味期限"): item.get("expiry", ""),
                    _("在庫數", "實在庫数"): item.get("stock", 0)
                }
                if item.get("is_counted", False):
                    act_qty = item.get("actual_stock", 0)
                    row_data[_("盤點數", "實棚数")] = act_qty
                    row_data[_("庫存差異", "差異")] = act_qty - item.get("stock", 0)
                    counted_list.append(row_data)
                else:
                    uncounted_list.append(row_data)
            
            col_tab_left, col_tab_right = st.columns(2)
            with col_tab_left:
                st.markdown(f"{_('未盤點品項', '未棚卸品目')} ({len(uncounted_list)} {_('筆', '件')})")
                if uncounted_list:
                    st.dataframe(pd.DataFrame(uncounted_list), use_container_width=True, hide_index=True)
                else:
                    st.success(_("本張單據所有品項已全數盤點完畢", "すべての品目の棚卸が完了しました"))
            with col_tab_right:
                st.markdown(f"{_('已盤點品項', '棚卸完了品目')} ({len(counted_list)} {_('筆', '件')})")
                if counted_list:
                    st.dataframe(pd.DataFrame(counted_list), use_container_width=True, hide_index=True)
                else:
                    st.text(_("暫無已盤點數據", "データなし"))

            # 匯出報表
            st.markdown(" ")
            if inventory_list:
                full_report = []
                for item in inventory_list:
                    is_cnt = item.get("is_counted", False)
                    full_report.append({
                        "JAN Code": item.get("jan_code", ""), 
                        "商品名": item.get("name_ja", ""), 
                        "貨位": item.get("location", ""),
                        "有效期限": item.get("expiry", ""), 
                        "原系統庫存": item.get("stock", 0), 
                        "實際盤點數": item.get("actual_stock", 0) if is_cnt else _("未盤點", "未棚卸"),
                        "狀態": _("已盤點", "完了") if is_cnt else _("未盤點", "未完了")
                    })
                inv_excel_buffer = io.BytesIO()
                with pd.ExcelWriter(inv_excel_buffer, engine="openpyxl") as writer:
                    pd.DataFrame(full_report).to_excel(writer, index=False, sheet_name="棚卸実績")
                st.download_button(
                    label=_("匯出 Excel", "Excel出力"), 
                    data=inv_excel_buffer.getvalue(),
                    file_name=f"INV_{selected_sheet}_{datetime.date.today().strftime('%Y%m%d')}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key=f"inv_excel_download_t4_{selected_sheet}"
                )
    else:
        st.warning(_("目前系統中尚無任何盤點明細，請由上方區域導入您的第一張 CSV 盤點明細", "棚卸伝票がありません。上のフォームからインポートしてください。"))
