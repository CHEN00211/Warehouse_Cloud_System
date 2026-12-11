const { sendJsonError, verifyPin } = require("./_lib/auth");
const {
  loadTab4Sheets,
  softDeleteTab4Sheet,
  updateTab4Counts,
  uploadTab4Sheet,
} = require("./_lib/googleSheets");
const { normalizeJan, toInt } = require("./_lib/utils");

module.exports = async function handler(req, res) {
  res.setHeader("Cache-Control", "no-store");
  if (!verifyPin(req, res)) return;

  try {
    if (req.method === "GET") {
      const sheets = await loadTab4Sheets();
      return res.status(200).json({ ok: true, sheets });
    }

    const body = typeof req.body === "string" ? JSON.parse(req.body || "{}") : req.body || {};

    // POST: 導入新盤點明細
    if (req.method === "POST") {
      const sheetId = String(body.sheet_id || "").trim();
      const operator = String(body.operator || "").trim();
      const rawItems = Array.isArray(body.items) ? body.items : [];
      if (!sheetId || !operator || rawItems.length === 0) {
        return sendJsonError(res, 400, "請填寫盤點單號、負責人並上傳有效 CSV");
      }

      const items = [];
      for (const r of rawItems) {
        const jan = normalizeJan(r.jan_code);
        if (!jan) continue;
        items.push({
          jan_code: jan,
          name_ja: String(r.name_ja || "").trim(),
          location: String(r.location || "").trim(),
          expiry: String(r.expiry || "").trim(),
          stock: toInt(r.stock, 0),
        });
      }
      if (items.length === 0) {
        return sendJsonError(res, 400, "CSV 中沒有有效的盤點項目");
      }

      await uploadTab4Sheet({ sheet_id: sheetId, operator, items });
      const sheets = await loadTab4Sheets();
      return res.status(200).json({ ok: true, sheet_id: sheetId, sheets });
    }

    // PATCH: 更新指定列的實盤數
    if (req.method === "PATCH") {
      const sheetId = String(body.sheet_id || "").trim();
      const updates = Array.isArray(body.updates) ? body.updates : [];
      if (!sheetId || updates.length === 0) {
        return sendJsonError(res, 400, "缺少盤點單號或更新項目");
      }
      const updatedCount = await updateTab4Counts({ sheet_id: sheetId, updates });
      const sheets = await loadTab4Sheets();
      return res.status(200).json({ ok: true, updated_count: updatedCount, sheets });
    }

    // DELETE: 軟刪除盤點表單
    if (req.method === "DELETE") {
      const sheetId = String(body.sheet_id || (req.query && req.query.sheet_id) || "").trim();
      if (!sheetId) {
        return sendJsonError(res, 400, "缺少 sheet_id");
      }
      const affected = await softDeleteTab4Sheet(sheetId);
      const sheets = await loadTab4Sheets();
      return res.status(200).json({ ok: true, deleted_rows: affected, sheets });
    }

    return sendJsonError(res, 405, "Method Not Allowed");
  } catch (err) {
    return sendJsonError(res, 500, err && err.message ? err.message : String(err));
  }
};
