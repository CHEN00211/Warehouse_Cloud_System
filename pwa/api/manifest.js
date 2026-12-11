const { sendJsonError, verifyPin } = require("./_lib/auth");
const {
  createManifestOrder,
  loadManifestOrders,
  softDeleteManifestOrder,
} = require("./_lib/googleSheets");
const { normalizeJan, toInt } = require("./_lib/utils");

module.exports = async function handler(req, res) {
  res.setHeader("Cache-Control", "no-store");
  if (!verifyPin(req, res)) return;

  try {
    if (req.method === "GET") {
      const orders = await loadManifestOrders();
      return res.status(200).json({ ok: true, orders });
    }

    if (req.method === "POST") {
      const body = typeof req.body === "string" ? JSON.parse(req.body || "{}") : req.body || {};
      const operator = String(body.operator || "").trim();
      const vendor = String(body.vendor || "").trim();
      const expectedDelivery = String(body.expected_delivery || "").trim();
      const rawItems = Array.isArray(body.items) ? body.items : [];

      if (!operator || !vendor || !expectedDelivery || rawItems.length === 0) {
        return sendJsonError(res, 400, "缺少必填欄位或明細商品為空");
      }

      const itemsByJan = new Map();
      for (const row of rawItems) {
        const jan = normalizeJan(row.jan_code);
        if (!jan) continue;
        itemsByJan.set(jan, {
          jan_code: jan,
          name_ja: String(row.name_ja || "-").trim() || "-",
          expected_count: toInt(row.expected_count, 0),
          expected_cases: toInt(row.expected_cases, 0),
          pcs_per_case: toInt(row.pcs_per_case, 0),
        });
      }

      const items = Array.from(itemsByJan.values());
      if (items.length === 0) {
        return sendJsonError(res, 400, "CSV 中沒有有效的 JAN 條碼資料");
      }

      const orderNo = await createManifestOrder({
        operator,
        vendor,
        expected_delivery: expectedDelivery,
        items,
      });
      const orders = await loadManifestOrders();
      return res.status(200).json({ ok: true, order_no: orderNo, orders });
    }

    if (req.method === "DELETE") {
      const body = typeof req.body === "string" ? JSON.parse(req.body || "{}") : req.body || {};
      const orderNo = String(body.order_no || (req.query && req.query.order_no) || "").trim();
      if (!orderNo) {
        return sendJsonError(res, 400, "缺少 order_no");
      }
      const affected = await softDeleteManifestOrder(orderNo);
      const orders = await loadManifestOrders();
      return res.status(200).json({ ok: true, deleted_rows: affected, orders });
    }

    return sendJsonError(res, 405, "Method Not Allowed");
  } catch (err) {
    return sendJsonError(res, 500, err && err.message ? err.message : String(err));
  }
};
