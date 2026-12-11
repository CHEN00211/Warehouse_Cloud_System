/**
 * 零外部套件依賴的 Google Sheets API v4 存取層（Node 18+ 內建 crypto + fetch）。
 * 完全沿用既有的 Inventory_DB 結構，採用局部列 batchUpdate / append 與軟刪除，絕不整表清空。
 */

const crypto = require("crypto");
const {
  VERIFIED_STATUSES,
  cleanCellText,
  getTodayJstYmd,
  isDeletedFlag,
  isInactiveOrderFlag,
  normalizeJan,
  normalizeOrderNo,
  toBool,
  toInt,
} = require("./utils");

const SPREADSHEET_NAME = process.env.SPREADSHEET_NAME || "Inventory_DB";
const DELETED_TAB4_PREFIX = "__DELETED__";

const DEFAULT_MANIFEST_HEADERS = [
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
];

const DEFAULT_ARCHIVE_HEADERS = [...DEFAULT_MANIFEST_HEADERS];

const DEFAULT_TAB4_HEADERS = [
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
];

const MANIFEST_HEADER_ALIASES = {
  order_no: ["order_no", "單據編號", "入庫單號", "伝票番号", "單號"],
  upload_date: ["upload_date", "上傳日期", "アップロード日"],
  expected_delivery: [
    "expected_delive",
    "expected_delivery",
    "預計到貨日",
    "預計入庫",
    "納品予定日",
    "入荷予定日",
  ],
  operator: ["operator", "操作人員", "操作員", "担当者"],
  vendor: ["vendor", "供應商", "仕入先"],
  jan_code: ["jan_code", "JAN條碼", "JAN 條碼", "JAN碼", "JAN Code", "JANコード"],
  name_ja: ["name_ja", "商品名稱", "商品名", "品名"],
  lot_no: ["lot_no", "Lot批次", "Lot 批次", "批次", "ロット番号"],
  expiry: ["expiry", "有效期限", "效期", "賞味期限", "有効期限"],
  expected_count: ["expected_count", "預計應到數量", "預計數量", "予定数"],
  actual_count: ["actual_count", "實到數量", "驗收數量", "納品数", "検収数"],
  expected_cases: ["expected_cases", "預計箱數", "應到箱數", "予定箱数"],
  pcs_per_case: ["pcs_per_case", "箱入數", "入數", "入数"],
  actual_cases: ["actual_cases", "實到箱數", "箱數", "實收箱數"],
  status: ["status", "狀態", "ステータス"],
  is_sub_row: ["is_sub_row", "是否為副行", "副行"],
  parent_jan: ["parent_jan", "主行JAN", "親JAN"],
  archived_order: ["archived_order", "是否結案", "歷史存檔"],
};

const TAB4_HEADER_ALIASES = {
  sheet_id: ["sheet_id", "盤點單號", "棚卸番号", "明細番号"],
  operator: ["operator", "盤點人員", "操作人員", "担当者"],
  upload_date: ["upload_date", "上傳日期", "建立時間", "登録時間", "登録日時"],
  jan_code: ["jan_code", "JAN條碼", "JAN 條碼", "JAN碼", "JANコード"],
  name_ja: ["name_ja", "商品名稱", "商品名", "品名"],
  location: ["location", "貨位", "ロケーション"],
  expiry: ["expiry", "有效期限", "效期", "賞味期限", "有効期限"],
  stock: ["stock", "庫存數", "庫存數量", "在庫数", "システム在庫"],
  actual_stock: ["actual_stock", "實際盤點數", "盤點數", "実棚数"],
  is_counted: ["is_counted", "是否已盤點", "盤點狀態"],
};

const MANIFEST_REQUIRED_COLUMNS = [
  ["order_no", "order_no"],
  ["vendor", "vendor"],
  ["expected_delivery", "expected_delive"],
  ["operator", "operator"],
  ["jan_code", "jan_code"],
  ["name_ja", "name_ja"],
  ["lot_no", "lot_no"],
  ["expiry", "expiry"],
  ["expected_count", "expected_count"],
  ["actual_count", "actual_count"],
  ["expected_cases", "expected_cases"],
  ["pcs_per_case", "pcs_per_case"],
  ["actual_cases", "actual_cases"],
  ["status", "status"],
  ["archived_order", "archived_order"],
];

const TAB4_REQUIRED_COLUMNS = [
  ["sheet_id", "sheet_id"],
  ["operator", "operator"],
  ["upload_date", "upload_date"],
  ["jan_code", "jan_code"],
  ["name_ja", "name_ja"],
  ["location", "location"],
  ["expiry", "expiry"],
  ["stock", "stock"],
  ["actual_stock", "actual_stock"],
  ["is_counted", "is_counted"],
];

let cachedToken = null;
let cachedTokenExpiry = 0;
let cachedSpreadsheetId = null;

function base64UrlEncode(input) {
  return Buffer.from(input)
    .toString("base64")
    .replace(/=/g, "")
    .replace(/\+/g, "-")
    .replace(/\//g, "_");
}

function getServiceAccountCreds() {
  const rawJson = (process.env.GCP_SERVICE_ACCOUNT_JSON || "").trim();
  if (rawJson) {
    const parsed = JSON.parse(rawJson);
    if (parsed.private_key) {
      parsed.private_key = String(parsed.private_key).replace(/\\n/g, "\n");
    }
    return parsed;
  }
  const email = (process.env.GCP_CLIENT_EMAIL || "").trim();
  const key = (process.env.GCP_PRIVATE_KEY || "").trim().replace(/\\n/g, "\n");
  if (email && key) {
    return { client_email: email, private_key: key };
  }
  throw new Error(
    "尚未設定 GCP_SERVICE_ACCOUNT_JSON 環境變數，請至 Vercel 專案 Settings → Environment Variables 新增。"
  );
}

async function getAccessToken() {
  const nowSec = Math.floor(Date.now() / 1000);
  if (cachedToken && cachedTokenExpiry - nowSec > 180) {
    return cachedToken;
  }

  const creds = getServiceAccountCreds();
  const header = base64UrlEncode(JSON.stringify({ alg: "RS256", typ: "JWT" }));
  const claim = base64UrlEncode(
    JSON.stringify({
      iss: creds.client_email,
      scope:
        "https://www.googleapis.com/auth/spreadsheets https://www.googleapis.com/auth/drive.readonly",
      aud: "https://oauth2.googleapis.com/token",
      iat: nowSec,
      exp: nowSec + 3600,
    })
  );

  const signingInput = `${header}.${claim}`;
  const signer = crypto.createSign("RSA-SHA256");
  signer.update(signingInput);
  signer.end();
  const signature = signer
    .sign(creds.private_key)
    .toString("base64")
    .replace(/=/g, "")
    .replace(/\+/g, "-")
    .replace(/\//g, "_");

  const jwt = `${signingInput}.${signature}`;
  const resp = await fetch("https://oauth2.googleapis.com/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: `grant_type=${encodeURIComponent(
      "urn:ietf:params:oauth:grant-type:jwt-bearer"
    )}&assertion=${encodeURIComponent(jwt)}`,
  });

  const data = await resp.json();
  if (!resp.ok || !data.access_token) {
    throw new Error(`Google OAuth 驗證失敗: ${data.error_description || data.error || resp.status}`);
  }

  cachedToken = data.access_token;
  cachedTokenExpiry = nowSec + (data.expires_in || 3600);
  return cachedToken;
}

async function googleFetchJson(url, options = {}, retries = 3) {
  let lastErr = null;
  for (let attempt = 0; attempt < retries; attempt++) {
    try {
      const token = await getAccessToken();
      const resp = await fetch(url, {
        ...options,
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
          ...(options.headers || {}),
        },
      });
      const text = await resp.text();
      let data = {};
      try {
        data = text ? JSON.parse(text) : {};
      } catch (_) {
        data = { raw: text };
      }

      if (resp.ok) return data;

      const retryable = resp.status === 429 || resp.status >= 500;
      const errMsg = (data.error && data.error.message) || text || `HTTP ${resp.status}`;
      lastErr = new Error(`Google API (${resp.status}): ${errMsg}`);
      if (!retryable || attempt === retries - 1) throw lastErr;

      await new Promise((r) => setTimeout(r, 1200 * Math.pow(2, attempt)));
    } catch (err) {
      lastErr = err;
      if (attempt === retries - 1) throw err;
      await new Promise((r) => setTimeout(r, 1200 * Math.pow(2, attempt)));
    }
  }
  throw lastErr;
}

async function resolveSpreadsheetId() {
  const envId = (process.env.SPREADSHEET_ID || "").trim();
  if (envId) return envId;
  if (cachedSpreadsheetId) return cachedSpreadsheetId;

  const q = `name='${SPREADSHEET_NAME.replace(/'/g, "\\'")}' and mimeType='application/vnd.google-apps.spreadsheet' and trashed=false`;
  const url = `https://www.googleapis.com/drive/v3/files?q=${encodeURIComponent(
    q
  )}&fields=files(id,name)&pageSize=5`;
  const data = await googleFetchJson(url);
  if (data.files && data.files.length > 0) {
    cachedSpreadsheetId = data.files[0].id;
    return cachedSpreadsheetId;
  }
  throw new Error(
    `找不到試算表 "${SPREADSHEET_NAME}"，建議於 Vercel 環境變數直接設定 SPREADSHEET_ID。`
  );
}

function colToA1(colIndex1Based) {
  let result = "";
  let num = colIndex1Based;
  while (num > 0) {
    const rem = (num - 1) % 26;
    result = String.fromCharCode(65 + rem) + result;
    num = Math.floor((num - 1) / 26);
  }
  return result;
}

function sheetA1(sheetName, a1Range) {
  const safeName = String(sheetName).replace(/'/g, "''");
  return `'${safeName}'!${a1Range}`;
}

async function getSheetValues(sheetName, range = "A:Z") {
  const spreadsheetId = await resolveSpreadsheetId();
  const fullRange = sheetA1(sheetName, range);
  const url = `https://sheets.googleapis.com/v4/spreadsheets/${encodeURIComponent(
    spreadsheetId
  )}/values/${encodeURIComponent(fullRange)}?majorDimension=ROWS&valueRenderOption=FORMATTED_VALUE`;
  const data = await googleFetchJson(url);
  return Array.isArray(data.values) ? data.values : [];
}

async function batchUpdateSheet(sheetName, updates) {
  if (!updates || updates.length === 0) return;
  const spreadsheetId = await resolveSpreadsheetId();
  const url = `https://sheets.googleapis.com/v4/spreadsheets/${encodeURIComponent(
    spreadsheetId
  )}/values:batchUpdate`;
  const body = {
    valueInputOption: "RAW",
    data: updates.map((u) => ({
      range: sheetA1(sheetName, u.range),
      values: u.values.map((row) =>
        row.map((cell) => String(cell === null || cell === undefined ? "" : cell))
      ),
    })),
  };
  await googleFetchJson(url, { method: "POST", body: JSON.stringify(body) });
}

async function appendSheetRows(sheetName, rows) {
  if (!rows || rows.length === 0) return;
  const spreadsheetId = await resolveSpreadsheetId();
  const fullRange = sheetA1(sheetName, "A1");
  const url = `https://sheets.googleapis.com/v4/spreadsheets/${encodeURIComponent(
    spreadsheetId
  )}/values/${encodeURIComponent(
    fullRange
  )}:append?valueInputOption=RAW&insertDataOption=INSERT_ROWS`;
  const cleanRows = rows.map((row) =>
    row.map((cell) => String(cell === null || cell === undefined ? "" : cell))
  );
  await googleFetchJson(url, {
    method: "POST",
    body: JSON.stringify({ values: cleanRows }),
  });
}

function buildHeaderIndex(headers, aliases) {
  const stripped = headers.map((h) => String(h || "").trim());
  const mapping = {};
  for (const [canonical, candidates] of Object.entries(aliases)) {
    for (let i = 0; i < stripped.length; i++) {
      if (candidates.includes(stripped[i])) {
        mapping[canonical] = i;
        break;
      }
    }
  }
  return mapping;
}

async function ensureHeaders(sheetName, allValues, defaultHeaders, aliases, requiredCols) {
  if (!allValues || allValues.length === 0 || !allValues[0].some((c) => String(c || "").trim())) {
    await batchUpdateSheet(sheetName, [{ range: "A1", values: [defaultHeaders] }]);
    return {
      headers: [...defaultHeaders],
      colMap: buildHeaderIndex(defaultHeaders, aliases),
    };
  }

  const headers = allValues[0].map((h) => String(h || "").trim());
  let colMap = buildHeaderIndex(headers, aliases);

  if (requiredCols) {
    const missing = [];
    for (const [canonical, defaultName] of requiredCols) {
      if (colMap[canonical] === undefined) {
        missing.push(defaultName);
      }
    }
    if (missing.length > 0) {
      const startCol = headers.length + 1;
      headers.push(...missing);
      await batchUpdateSheet(sheetName, [
        { range: `${colToA1(startCol)}1`, values: [missing] },
      ]);
      colMap = buildHeaderIndex(headers, aliases);
    }
  }

  return { headers, colMap };
}

function cell(row, colMap, key, defaultVal = "") {
  const idx = colMap[key];
  if (idx === undefined || idx >= row.length) return defaultVal;
  return String(row[idx] === null || row[idx] === undefined ? defaultVal : row[idx]);
}

function dictToSheetRow(record, headers, colMap, existingRow = null) {
  const width = headers.length;
  const out = new Array(width);
  for (let i = 0; i < width; i++) {
    out[i] =
      existingRow && i < existingRow.length && existingRow[i] !== undefined
        ? String(existingRow[i])
        : "";
  }
  for (const [canonical, val] of Object.entries(record)) {
    const idx = colMap[canonical];
    if (idx !== undefined && idx < width) {
      out[idx] = String(val === null || val === undefined ? "" : val);
    }
  }
  return out;
}

// =====================================================================
// Manifest 業務邏輯
// =====================================================================

async function loadManifestOrders() {
  const allValues = await getSheetValues("Manifest");
  const { colMap } = await ensureHeaders(
    "Manifest",
    allValues,
    DEFAULT_MANIFEST_HEADERS,
    MANIFEST_HEADER_ALIASES,
    MANIFEST_REQUIRED_COLUMNS
  );

  const orders = {};
  const seenMainJan = {};

  for (let i = 1; i < allValues.length; i++) {
    const rawRow = allValues[i];
    const sheetRowNum = i + 1;
    const oNo = normalizeOrderNo(cell(rawRow, colMap, "order_no"));
    if (!oNo) continue;

    const archivedRaw = cleanCellText(cell(rawRow, colMap, "archived_order", "False"));
    if (isDeletedFlag(archivedRaw)) continue;

    const janRaw = normalizeJan(cell(rawRow, colMap, "jan_code"));
    const parentJanRaw = normalizeJan(cell(rawRow, colMap, "parent_jan"));
    let janClean = "";
    let explicitSub = false;
    if (janRaw.includes("_sub_")) {
      janClean = janRaw.split("_sub_")[0].trim();
      explicitSub = true;
    } else {
      janClean = parentJanRaw || janRaw;
    }
    if (!janClean) continue;

    if (!orders[oNo]) {
      orders[oNo] = {
        order_no: oNo,
        info: {
          order_no: oNo,
          vendor: cleanCellText(cell(rawRow, colMap, "vendor", "-")) || "-",
          expected_delivery:
            cleanCellText(cell(rawRow, colMap, "expected_delivery", "-")) || "-",
          operator: cleanCellText(cell(rawRow, colMap, "operator", "-")) || "-",
          upload_date: cleanCellText(cell(rawRow, colMap, "upload_date", "-")) || "-",
        },
        archived_order: false,
        rows: [],
      };
      seenMainJan[oNo] = new Set();
    }

    const info = orders[oNo].info;
    for (const field of ["vendor", "expected_delivery", "operator", "upload_date"]) {
      const v = cleanCellText(cell(rawRow, colMap, field, ""));
      if (v && v !== "-" && info[field] === "-") {
        info[field] = v;
      }
    }

    const expCnt = toInt(cell(rawRow, colMap, "expected_count", "0"), 0);
    const actCnt = toInt(cell(rawRow, colMap, "actual_count", "0"), 0);
    const expCases = toInt(cell(rawRow, colMap, "expected_cases", "0"), 0);
    const pcsPerCase = toInt(cell(rawRow, colMap, "pcs_per_case", "0"), 0);
    const actCases = toInt(cell(rawRow, colMap, "actual_cases", "0"), 0);
    const lotNo = cleanCellText(cell(rawRow, colMap, "lot_no", ""));
    const expiry = cleanCellText(cell(rawRow, colMap, "expiry", ""));
    const status = cleanCellText(cell(rawRow, colMap, "status", "未點收")) || "未點收";

    const isSubCol = toBool(cell(rawRow, colMap, "is_sub_row", ""));
    const isSub =
      explicitSub ||
      isSubCol ||
      (expCnt === 0 && (seenMainJan[oNo].has(janClean) || Boolean(lotNo || expiry)));
    if (!isSub) {
      seenMainJan[oNo].add(janClean);
    }

    orders[oNo].rows.push({
      row_number: sheetRowNum,
      jan_code: janClean,
      name_ja: cleanCellText(cell(rawRow, colMap, "name_ja", "-")),
      lot_no: lotNo,
      expiry,
      expected_count: expCnt,
      actual_count: actCnt,
      expected_cases: expCases,
      pcs_per_case: pcsPerCase,
      actual_cases: actCases,
      status,
      is_sub_row: isSub,
      archived_order: archivedRaw || "False",
    });
  }

  for (const doc of Object.values(orders)) {
    doc.archived_order =
      doc.rows.length > 0 && doc.rows.every((r) => isInactiveOrderFlag(r.archived_order));
  }

  return orders;
}

async function generateNextOrderNo(existingManifestValues, colMap) {
  const { ymd: todayYmd } = getTodayJstYmd();

  let maxSeqInManifest = 0;
  for (let i = 1; i < existingManifestValues.length; i++) {
    const oNo = normalizeOrderNo(cell(existingManifestValues[i], colMap, "order_no"));
    if (oNo.startsWith(todayYmd) && oNo.length === todayYmd.length + 3) {
      const suffix = oNo.slice(todayYmd.length);
      if (/^\d+$/.test(suffix)) {
        maxSeqInManifest = Math.max(maxSeqInManifest, Number(suffix));
      }
    }
  }

  let maxSeqInSettings = 0;
  let settingsAvailable = false;
  try {
    const sVals = await getSheetValues("System_Settings", "A1:B1");
    settingsAvailable = true;
    const firstRow = sVals[0] || [];
    const cloudSeq = String(firstRow[0] || "").trim();
    const cloudDate = String(firstRow[1] || "").trim();
    if (cloudDate === todayYmd && /^\d+$/.test(cloudSeq)) {
      maxSeqInSettings = Number(cloudSeq);
    }
  } catch (_) {
    settingsAvailable = false;
  }

  const nextSeq = Math.max(maxSeqInManifest, maxSeqInSettings) + 1;

  if (settingsAvailable) {
    try {
      await batchUpdateSheet("System_Settings", [
        { range: "A1:B1", values: [[String(nextSeq), todayYmd]] },
      ]);
    } catch (_) {}
  }

  return `${todayYmd}${String(nextSeq).padStart(3, "0")}`;
}

async function createManifestOrder({ operator, vendor, expected_delivery, items }) {
  const allValues = await getSheetValues("Manifest");
  const { headers, colMap } = await ensureHeaders(
    "Manifest",
    allValues,
    DEFAULT_MANIFEST_HEADERS,
    MANIFEST_HEADER_ALIASES,
    MANIFEST_REQUIRED_COLUMNS
  );

  const orderNo = await generateNextOrderNo(allValues, colMap);
  const { slashDate } = getTodayJstYmd();

  const rowsToAppend = items.map((item) =>
    dictToSheetRow(
      {
        order_no: orderNo,
        upload_date: slashDate,
        vendor: String(vendor || "-").trim(),
        expected_delivery: String(expected_delivery || "-").trim(),
        operator: String(operator || "-").trim(),
        jan_code: normalizeJan(item.jan_code),
        name_ja: String(item.name_ja || "-").trim(),
        lot_no: "",
        expiry: "",
        expected_count: toInt(item.expected_count, 0),
        actual_count: 0,
        expected_cases: toInt(item.expected_cases, 0),
        pcs_per_case: toInt(item.pcs_per_case, 0),
        actual_cases: 0,
        status: "未點收",
        is_sub_row: "False",
        parent_jan: "",
        archived_order: "False",
      },
      headers,
      colMap
    )
  );

  await appendSheetRows("Manifest", rowsToAppend);
  return orderNo;
}

async function softDeleteManifestOrder(orderNo) {
  const allValues = await getSheetValues("Manifest");
  const { colMap } = await ensureHeaders(
    "Manifest",
    allValues,
    DEFAULT_MANIFEST_HEADERS,
    MANIFEST_HEADER_ALIASES,
    MANIFEST_REQUIRED_COLUMNS
  );

  const archivedColLetter = colToA1(colMap.archived_order + 1);
  const targetOrder = normalizeOrderNo(orderNo);
  const updates = [];

  for (let i = 1; i < allValues.length; i++) {
    if (normalizeOrderNo(cell(allValues[i], colMap, "order_no")) === targetOrder) {
      updates.push({ range: `${archivedColLetter}${i + 1}`, values: [["DELETED"]] });
    }
  }

  await batchUpdateSheet("Manifest", updates);
  return updates.length;
}

async function saveReceivingVerification({ order_no, jan_code, validated_rows }) {
  if (!Array.isArray(validated_rows) || validated_rows.length === 0) {
    throw new Error("驗收資料不可為空");
  }

  const targetOrder = normalizeOrderNo(order_no);
  const targetJan = normalizeJan(jan_code);

  const allValues = await getSheetValues("Manifest");
  const { headers, colMap } = await ensureHeaders(
    "Manifest",
    allValues,
    DEFAULT_MANIFEST_HEADERS,
    MANIFEST_HEADER_ALIASES,
    MANIFEST_REQUIRED_COLUMNS
  );

  const matchingRows = [];
  for (let i = 1; i < allValues.length; i++) {
    const rawRow = allValues[i];
    if (normalizeOrderNo(cell(rawRow, colMap, "order_no")) !== targetOrder) continue;
    const archivedRaw = cleanCellText(cell(rawRow, colMap, "archived_order", "False"));
    if (isDeletedFlag(archivedRaw)) continue;

    let rowJan = normalizeJan(cell(rawRow, colMap, "jan_code"));
    const rowParentJan = normalizeJan(cell(rawRow, colMap, "parent_jan"));
    if (rowJan.includes("_sub_")) rowJan = rowJan.split("_sub_")[0].trim();
    const effectiveJan = rowParentJan || rowJan;
    if (effectiveJan === targetJan) {
      matchingRows.push({ rowNum: i + 1, rawRow });
    }
  }

  if (matchingRows.length === 0) {
    throw new Error(`在雲端 Manifest 找不到單號 ${targetOrder} 的條碼 ${targetJan}`);
  }

  let mainIdx = 0;
  for (let idx = 0; idx < matchingRows.length; idx++) {
    const { rawRow } = matchingRows[idx];
    const expCnt = toInt(cell(rawRow, colMap, "expected_count", "0"), 0);
    const isSubCol = toBool(cell(rawRow, colMap, "is_sub_row", ""));
    if (expCnt > 0 && !isSubCol) {
      mainIdx = idx;
      break;
    }
  }

  const mainPair = matchingRows[mainIdx];
  const existingSubRows = matchingRows.filter((_, idx) => idx !== mainIdx);

  const mainExpectedCount = toInt(cell(mainPair.rawRow, colMap, "expected_count", "0"), 0);
  const totalActual = validated_rows.reduce((acc, v) => acc + toInt(v.actual, 0), 0);
  const finalStatus = totalActual === mainExpectedCount ? "驗貨完畢" : "數量有差異";

  const lastColLetter = colToA1(headers.length);
  const archivedColLetter = colToA1(colMap.archived_order + 1);

  const batchUpdates = [];
  const rowsToAppend = [];

  // 1. 更新主列
  const first = validated_rows[0];
  const updatedMain = dictToSheetRow(
    {
      jan_code: targetJan,
      lot_no: String(first.lot || "").trim(),
      expiry: String(first.expiry || "").trim(),
      actual_count: toInt(first.actual, 0),
      pcs_per_case: toInt(first.pcs_per_case, 0),
      actual_cases: toInt(first.cases, 0),
      status: finalStatus,
      is_sub_row: "False",
      parent_jan: "",
      archived_order: "False",
    },
    headers,
    colMap,
    mainPair.rawRow
  );
  batchUpdates.push({
    range: `A${mainPair.rowNum}:${lastColLetter}${mainPair.rowNum}`,
    values: [updatedMain],
  });

  // 2. 更新 / 軟刪除 / 追加副列
  const baseInfo = {
    order_no: targetOrder,
    upload_date: cleanCellText(cell(mainPair.rawRow, colMap, "upload_date", "")),
    vendor: cleanCellText(cell(mainPair.rawRow, colMap, "vendor", "-")),
    expected_delivery: cleanCellText(cell(mainPair.rawRow, colMap, "expected_delivery", "-")),
    operator: cleanCellText(cell(mainPair.rawRow, colMap, "operator", "-")),
    jan_code: targetJan,
    name_ja: cleanCellText(cell(mainPair.rawRow, colMap, "name_ja", "-")),
  };

  const extraLots = validated_rows.slice(1);
  for (let subI = 0; subI < extraLots.length; subI++) {
    const subData = extraLots[subI];
    const subRecord = {
      ...baseInfo,
      lot_no: String(subData.lot || "").trim(),
      expiry: String(subData.expiry || "").trim(),
      expected_count: 0,
      actual_count: toInt(subData.actual, 0),
      expected_cases: 0,
      pcs_per_case: toInt(subData.pcs_per_case, 0),
      actual_cases: toInt(subData.cases, 0),
      status: finalStatus,
      is_sub_row: "True",
      parent_jan: targetJan,
      archived_order: "False",
    };

    if (subI < existingSubRows.length) {
      const slot = existingSubRows[subI];
      batchUpdates.push({
        range: `A${slot.rowNum}:${lastColLetter}${slot.rowNum}`,
        values: [dictToSheetRow(subRecord, headers, colMap, slot.rawRow)],
      });
    } else {
      rowsToAppend.push(dictToSheetRow(subRecord, headers, colMap));
    }
  }

  for (let k = extraLots.length; k < existingSubRows.length; k++) {
    batchUpdates.push({
      range: `${archivedColLetter}${existingSubRows[k].rowNum}`,
      values: [["DELETED"]],
    });
  }

  await batchUpdateSheet("Manifest", batchUpdates);
  if (rowsToAppend.length > 0) {
    await appendSheetRows("Manifest", rowsToAppend);
  }
}

async function archiveManifestOrder(orderNo) {
  const targetOrder = normalizeOrderNo(orderNo);
  const allValues = await getSheetValues("Manifest");
  const { colMap } = await ensureHeaders(
    "Manifest",
    allValues,
    DEFAULT_MANIFEST_HEADERS,
    MANIFEST_HEADER_ALIASES,
    MANIFEST_REQUIRED_COLUMNS
  );

  const orderRows = [];
  const janTotalActual = {};

  for (let i = 1; i < allValues.length; i++) {
    const rawRow = allValues[i];
    if (normalizeOrderNo(cell(rawRow, colMap, "order_no")) !== targetOrder) continue;
    const archivedRaw = cleanCellText(cell(rawRow, colMap, "archived_order", "False"));
    if (isInactiveOrderFlag(archivedRaw)) continue;

    orderRows.push({ rowNum: i + 1, rawRow });

    let cJan = normalizeJan(cell(rawRow, colMap, "jan_code"));
    if (cJan.includes("_sub_")) cJan = cJan.split("_sub_")[0].trim();
    const cStatus = cleanCellText(cell(rawRow, colMap, "status", "未點收"));
    if (VERIFIED_STATUSES.has(cStatus)) {
      janTotalActual[cJan] =
        (janTotalActual[cJan] || 0) + toInt(cell(rawRow, colMap, "actual_count", "0"), 0);
    }
  }

  if (orderRows.length === 0) return 0;

  const archiveValues = await getSheetValues("Archive");
  const { headers: archiveHeaders, colMap: archiveColMap } = await ensureHeaders(
    "Archive",
    archiveValues,
    DEFAULT_ARCHIVE_HEADERS,
    MANIFEST_HEADER_ALIASES
  );

  const rowsToArchive = [];
  const archivedColLetter = colToA1(colMap.archived_order + 1);
  const manifestUpdates = [];

  for (const { rowNum, rawRow } of orderRows) {
    let cJan = normalizeJan(cell(rawRow, colMap, "jan_code"));
    if (cJan.includes("_sub_")) cJan = cJan.split("_sub_")[0].trim();
    const expCnt = toInt(cell(rawRow, colMap, "expected_count", "0"), 0);
    const actCnt = toInt(cell(rawRow, colMap, "actual_count", "0"), 0);
    const rawStatus = cleanCellText(cell(rawRow, colMap, "status", "未點收"));
    const lotNo = cleanCellText(cell(rawRow, colMap, "lot_no", ""));
    const expiry = cleanCellText(cell(rawRow, colMap, "expiry", ""));
    const isSub = toBool(cell(rawRow, colMap, "is_sub_row", "")) || (expCnt === 0 && Boolean(lotNo || expiry));

    let finalStatus = "未點收";
    if (VERIFIED_STATUSES.has(rawStatus)) {
      finalStatus = !isSub && expCnt !== (janTotalActual[cJan] || 0) ? "數量有差異" : "驗貨完畢";
    }

    rowsToArchive.push(
      dictToSheetRow(
        {
          order_no: targetOrder,
          upload_date: cleanCellText(cell(rawRow, colMap, "upload_date", "-")),
          vendor: cleanCellText(cell(rawRow, colMap, "vendor", "-")),
          expected_delivery: cleanCellText(cell(rawRow, colMap, "expected_delivery", "-")),
          operator: cleanCellText(cell(rawRow, colMap, "operator", "-")),
          jan_code: cJan,
          name_ja: cleanCellText(cell(rawRow, colMap, "name_ja", "-")),
          lot_no: lotNo,
          expiry,
          expected_count: expCnt,
          actual_count: actCnt,
          expected_cases: toInt(cell(rawRow, colMap, "expected_cases", "0"), 0),
          pcs_per_case: toInt(cell(rawRow, colMap, "pcs_per_case", "0"), 0),
          actual_cases: toInt(cell(rawRow, colMap, "actual_cases", "0"), 0),
          status: finalStatus,
          archived_order: "True",
        },
        archiveHeaders,
        archiveColMap
      )
    );

    manifestUpdates.push({ range: `${archivedColLetter}${rowNum}`, values: [["True"]] });
  }

  await appendSheetRows("Archive", rowsToArchive);
  await batchUpdateSheet("Manifest", manifestUpdates);
  return orderRows.length;
}

// =====================================================================
// Tab4 實體盤點業務邏輯
// =====================================================================

async function loadTab4Sheets() {
  const allValues = await getSheetValues("tab4");
  const { colMap } = await ensureHeaders(
    "tab4",
    allValues,
    DEFAULT_TAB4_HEADERS,
    TAB4_HEADER_ALIASES,
    TAB4_REQUIRED_COLUMNS
  );

  const inventorySheets = {};
  for (let i = 1; i < allValues.length; i++) {
    const rawRow = allValues[i];
    const rowNum = i + 1;
    const sId = cleanCellText(cell(rawRow, colMap, "sheet_id", ""));
    if (!sId || sId.startsWith(DELETED_TAB4_PREFIX)) continue;

    const operator = cleanCellText(cell(rawRow, colMap, "operator", ""));
    const uploadDate = cleanCellText(cell(rawRow, colMap, "upload_date", ""));

    if (!inventorySheets[sId]) {
      inventorySheets[sId] = {
        sheet_id: sId,
        info: { operator, upload_date: uploadDate },
        items: [],
      };
    } else {
      if (operator && !inventorySheets[sId].info.operator) {
        inventorySheets[sId].info.operator = operator;
      }
      if (uploadDate && !inventorySheets[sId].info.upload_date) {
        inventorySheets[sId].info.upload_date = uploadDate;
      }
    }

    inventorySheets[sId].items.push({
      row_number: rowNum,
      sheet_id: sId,
      operator,
      upload_date: uploadDate,
      jan_code: normalizeJan(cell(rawRow, colMap, "jan_code", "")),
      name_ja: cleanCellText(cell(rawRow, colMap, "name_ja", "")),
      location: cleanCellText(cell(rawRow, colMap, "location", "")),
      expiry: cleanCellText(cell(rawRow, colMap, "expiry", "")),
      stock: toInt(cell(rawRow, colMap, "stock", "0"), 0),
      actual_stock: toInt(cell(rawRow, colMap, "actual_stock", "0"), 0),
      is_counted: toBool(cell(rawRow, colMap, "is_counted", "False")),
    });
  }

  return inventorySheets;
}

async function uploadTab4Sheet({ sheet_id, operator, items }) {
  const cleanSheetId = String(sheet_id || "").trim();
  const allValues = await getSheetValues("tab4");
  const { headers, colMap } = await ensureHeaders(
    "tab4",
    allValues,
    DEFAULT_TAB4_HEADERS,
    TAB4_HEADER_ALIASES,
    TAB4_REQUIRED_COLUMNS
  );

  const sidColLetter = colToA1(colMap.sheet_id + 1);
  const deleteUpdates = [];
  for (let i = 1; i < allValues.length; i++) {
    if (cleanCellText(cell(allValues[i], colMap, "sheet_id", "")) === cleanSheetId) {
      deleteUpdates.push({
        range: `${sidColLetter}${i + 1}`,
        values: [[`${DELETED_TAB4_PREFIX}${cleanSheetId}`]],
      });
    }
  }
  if (deleteUpdates.length > 0) {
    await batchUpdateSheet("tab4", deleteUpdates);
  }

  const { slashDateTime } = getTodayJstYmd();
  const rowsToAppend = items.map((item) =>
    dictToSheetRow(
      {
        sheet_id: cleanSheetId,
        operator: String(operator || "").trim(),
        upload_date: slashDateTime,
        jan_code: normalizeJan(item.jan_code),
        name_ja: String(item.name_ja || "").trim(),
        location: String(item.location || "").trim(),
        expiry: String(item.expiry || "").trim(),
        stock: toInt(item.stock, 0),
        actual_stock: 0,
        is_counted: "FALSE",
      },
      headers,
      colMap
    )
  );

  await appendSheetRows("tab4", rowsToAppend);
}

async function updateTab4Counts({ sheet_id, updates }) {
  if (!Array.isArray(updates) || updates.length === 0) return 0;

  const cleanSheetId = String(sheet_id || "").trim();
  const allValues = await getSheetValues("tab4");
  const { colMap } = await ensureHeaders(
    "tab4",
    allValues,
    DEFAULT_TAB4_HEADERS,
    TAB4_HEADER_ALIASES,
    TAB4_REQUIRED_COLUMNS
  );

  const actColLetter = colToA1(colMap.actual_stock + 1);
  const cntColLetter = colToA1(colMap.is_counted + 1);
  const batchUpdates = [];

  for (const upd of updates) {
    let targetRowNum = null;
    const hintRowNum = Number(upd.row_number);
    const targetJan = normalizeJan(upd.jan_code);
    const targetLoc = cleanCellText(upd.location);
    const targetExp = cleanCellText(upd.expiry);

    if (Number.isInteger(hintRowNum) && hintRowNum >= 2 && hintRowNum <= allValues.length) {
      const candidate = allValues[hintRowNum - 1];
      if (
        cleanCellText(cell(candidate, colMap, "sheet_id", "")) === cleanSheetId &&
        normalizeJan(cell(candidate, colMap, "jan_code", "")) === targetJan
      ) {
        targetRowNum = hintRowNum;
      }
    }

    if (targetRowNum === null) {
      for (let i = 1; i < allValues.length; i++) {
        const rawRow = allValues[i];
        if (
          cleanCellText(cell(rawRow, colMap, "sheet_id", "")) === cleanSheetId &&
          normalizeJan(cell(rawRow, colMap, "jan_code", "")) === targetJan &&
          cleanCellText(cell(rawRow, colMap, "location", "")) === targetLoc &&
          cleanCellText(cell(rawRow, colMap, "expiry", "")) === targetExp
        ) {
          targetRowNum = i + 1;
          break;
        }
      }
    }

    if (targetRowNum !== null) {
      batchUpdates.push({
        range: `${actColLetter}${targetRowNum}`,
        values: [[String(toInt(upd.actual_stock, 0))]],
      });
      batchUpdates.push({
        range: `${cntColLetter}${targetRowNum}`,
        values: [["TRUE"]],
      });
    }
  }

  await batchUpdateSheet("tab4", batchUpdates);
  return Math.floor(batchUpdates.length / 2);
}

async function softDeleteTab4Sheet(sheetId) {
  const cleanSheetId = String(sheetId || "").trim();
  const allValues = await getSheetValues("tab4");
  const { colMap } = await ensureHeaders(
    "tab4",
    allValues,
    DEFAULT_TAB4_HEADERS,
    TAB4_HEADER_ALIASES,
    TAB4_REQUIRED_COLUMNS
  );

  const sidColLetter = colToA1(colMap.sheet_id + 1);
  const updates = [];
  for (let i = 1; i < allValues.length; i++) {
    if (cleanCellText(cell(allValues[i], colMap, "sheet_id", "")) === cleanSheetId) {
      updates.push({
        range: `${sidColLetter}${i + 1}`,
        values: [[`${DELETED_TAB4_PREFIX}${cleanSheetId}`]],
      });
    }
  }

  await batchUpdateSheet("tab4", updates);
  return updates.length;
}

module.exports = {
  loadManifestOrders,
  createManifestOrder,
  softDeleteManifestOrder,
  saveReceivingVerification,
  archiveManifestOrder,
  loadTab4Sheets,
  uploadTab4Sheet,
  updateTab4Counts,
  softDeleteTab4Sheet,
};
