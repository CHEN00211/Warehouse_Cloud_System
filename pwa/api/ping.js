const { isPinEnabled, verifyPin } = require("./_lib/auth");

module.exports = async function handler(req, res) {
  res.setHeader("Cache-Control", "no-store");
  if (req.method !== "GET") {
    return res.status(405).json({ ok: false, error: "Method Not Allowed" });
  }
  const pinEnabled = isPinEnabled();
  if (pinEnabled && req.query && req.query.check === "1") {
    if (!verifyPin(req, res)) return;
    return res.status(200).json({ ok: true, pinEnabled: true, authenticated: true });
  }
  return res.status(200).json({ ok: true, pinEnabled });
};
