const { sendJsonError, verifyPin } = require("./_lib/auth");
const {
  archiveManifestOrder,
  loadManifestOrders,
  saveReceivingVerification,
} = require("./_lib/googleSheets");
const { parseExpiryDate, toInt } = require("./_lib/utils");

module.exports = async function handler(req, res) {
  res.setHeader("Cache-Control", "no-store");
  if (!verifyPin(req, res)) return;

  try {
    const body = typeof req.body === "string" ? JSON.parse(req.body || "{}") : req.body || {};

    // POST: 單一品項驗收提交（支援多 Lot / 效期）
    if (req.method === "POST") {
      const orderNo = String(body.order_no || "").trim();
      const janCode = String(body.jan_code || "").trim();
      const rows = Array.isArray(body.rows) ? body.rows : [];

      if (!orderNo || !janCode || rows.length === 0) {
        return sendJsonError(res, 400, "缺少單號、條碼或驗收列資料");
      }

      const validatedRows = [];
      for (let i = 0; i < rows.length; i++) {
        const r = rows[i] || {};
        const lot = String(r.lot || "").trim();
        const expRaw = String(r.expiry || "").trim();
        if (!lot && !expRaw) {
          return sendJsonError(res, 400, `第 ${i + 1} 組批次與有效期限不能同時空白`);
        }
        const parsedExp = parseExpiryDate(expRaw);
        if (!parsedExp.ok) {
          return sendJsonError(res, 400, `第 ${i + 1} 組有效期限格式錯誤（須為 YYYY/MM/DD 或 YYYY/MM）`);
        }
        validatedRows.push({
          actual: Math.max(0, toInt(r.actual, 0)),
          lot,
          expiry: parsedExp.value,
          cases: Math.max(0, toInt(r.cases, 0)),
          pcs_per_case: Math.max(0, toInt(r.pcs_per_case, 0)),
        });
      }

      await saveReceivingVerification({
        order_no: orderNo,
        jan_code: janCode,
        validated_rows: validatedRows,
      });

      const orders = await loadManifestOrders();
      return res.status(200).json({ ok: true, orders });
    }

    // PUT: 完成本單驗貨並歸檔至 Archive
    if (req.method === "PUT") {
      const orderNo = String(body.order_no || "").trim();
      if (!orderNo) {
        return sendJsonError(res, 400, "缺少 order_no");
      }
      const archivedRows = await archiveManifestOrder(orderNo);
      const orders = await loadManifestOrders();
      return res.status(200).json({ ok: true, archived_rows: archivedRows, orders });
    }

    return sendJsonError(res, 405, "Method Not Allowed");
  } catch (err) {
    return sendJsonError(res, 500, err && err.message ? err.message : String(err));
  }
};
