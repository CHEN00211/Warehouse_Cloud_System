/**
 * 共用資料正規化與條碼處理工具（與 Python utils.py 保持完全一致）
 */

const VERIFIED_STATUSES = new Set([
  "決收點貨",
  "驗收點貨",
  "驗貨完畢",
  "數量有差異",
  "已點收驗收",
  "検収完了",
  "数量差異あり",
]);

function toInt(value, defaultVal = 0) {
  if (value === null || value === undefined) return defaultVal;
  const text = String(value).trim().replace(/,/g, "");
  if (!text || text.toLowerCase() === "nan" || text.toLowerCase() === "none" || text === "-") {
    return defaultVal;
  }
  const num = Number(text);
  return Number.isFinite(num) ? Math.trunc(num) : defaultVal;
}

function toBool(value) {
  if (typeof value === "boolean") return value;
  if (value === null || value === undefined) return false;
  const s = String(value).trim().toLowerCase();
  return s === "true" || s === "1" || s === "yes";
}

function isDeletedFlag(value) {
  return String(value || "").trim().toUpperCase() === "DELETED";
}

function isInactiveOrderFlag(value) {
  const s = String(value || "").trim().toLowerCase();
  return s === "true" || s === "1" || s === "yes" || s === "deleted";
}

function cleanCellText(value) {
  let text = String(value === null || value === undefined ? "" : value).trim();
  if (text.startsWith("'")) {
    text = text.slice(1).trim();
  }
  return text;
}

function normalizeJan(value) {
  let raw = cleanCellText(value);
  if (!raw || raw === "-") return "";
  if (raw.toLowerCase().includes("e+")) {
    const n = Number(raw);
    if (Number.isFinite(n)) {
      raw = Math.trunc(n).toString();
    }
  } else if (raw.endsWith(".0") && /^\d+$/.test(raw.slice(0, -2))) {
    raw = raw.slice(0, -2);
  }
  return raw;
}

function normalizeOrderNo(value) {
  let raw = cleanCellText(value);
  if (!raw || raw === "-") return "";
  if (raw.endsWith(".0") && /^\d+$/.test(raw.slice(0, -2))) {
    raw = raw.slice(0, -2);
  }
  if (/^\d+$/.test(raw) && raw.length < 7) {
    raw = raw.padStart(7, "0");
  }
  if (/^0+$/.test(raw)) return "";
  return raw;
}

function itfToJan13(barcode) {
  if (!barcode) return "";
  const cleaned = String(barcode).trim();
  if (cleaned.length === 14 && /^\d{14}$/.test(cleaned)) {
    const janCore = cleaned.slice(1, 13);
    let oddSum = 0;
    let evenSum = 0;
    for (let i = 0; i < 12; i++) {
      const digit = Number(janCore[i]);
      if (i % 2 === 0) oddSum += digit;
      else evenSum += digit;
    }
    const total = oddSum + evenSum * 3;
    const checkDigit = (10 - (total % 10)) % 10;
    return janCore + String(checkDigit);
  }
  return cleaned;
}

function parseExpiryDate(dateText) {
  const raw = String(dateText || "").trim();
  if (!raw) return { value: "", ok: true };

  const cleaned = raw.replace(/\//g, "-");
  const ymd = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(cleaned);
  if (ymd) {
    const y = Number(ymd[1]);
    const m = Number(ymd[2]);
    const d = Number(ymd[3]);
    const dt = new Date(Date.UTC(y, m - 1, d));
    if (
      dt.getUTCFullYear() === y &&
      dt.getUTCMonth() === m - 1 &&
      dt.getUTCDate() === d
    ) {
      return {
        value: `${y}/${String(m).padStart(2, "0")}/${String(d).padStart(2, "0")}`,
        ok: true,
      };
    }
    return { value: null, ok: false };
  }

  const ym = /^(\d{4})-(\d{1,2})$/.exec(cleaned);
  if (ym) {
    const y = Number(ym[1]);
    const m = Number(ym[2]);
    if (m >= 1 && m <= 12) {
      return { value: `${y}/${String(m).padStart(2, "0")}`, ok: true };
    }
  }

  return { value: null, ok: false };
}

function getTodayJstYmd() {
  // 以日本時間（UTC+9）計算單號與日期，避免 Vercel UTC 時差導致半夜跳日
  const now = new Date(Date.now() + 9 * 60 * 60 * 1000);
  const y = now.getUTCFullYear();
  const m = String(now.getUTCMonth() + 1).padStart(2, "0");
  const d = String(now.getUTCDate()).padStart(2, "0");
  const hh = String(now.getUTCHours()).padStart(2, "0");
  const mm = String(now.getUTCMinutes()).padStart(2, "0");
  const ss = String(now.getUTCSeconds()).padStart(2, "0");
  return {
    ymd: `${y}${m}${d}`,
    slashDate: `${y}/${m}/${d}`,
    slashDateTime: `${y}/${m}/${d} ${hh}:${mm}:${ss}`,
  };
}

module.exports = {
  VERIFIED_STATUSES,
  toInt,
  toBool,
  isDeletedFlag,
  isInactiveOrderFlag,
  cleanCellText,
  normalizeJan,
  normalizeOrderNo,
  itfToJan13,
  parseExpiryDate,
  getTodayJstYmd,
};
