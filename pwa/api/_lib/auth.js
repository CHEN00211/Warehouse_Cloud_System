/**
 * 可選團隊通行碼驗證（若 Vercel 未設定 APP_PIN，直接放行）
 */

function isPinEnabled() {
  return Boolean((process.env.APP_PIN || "").trim());
}

function verifyPin(req, res) {
  const expected = (process.env.APP_PIN || "").trim();
  if (!expected) return true;

  const provided = String(req.headers["x-app-pin"] || "").trim();
  if (provided === expected) return true;

  res.status(401).json({
    ok: false,
    code: "PIN_REQUIRED",
    error: "請輸入正確的團隊通行碼 / パスコードを入力してください",
  });
  return false;
}

function sendJsonError(res, status, message, extra = {}) {
  res.status(status).json({ ok: false, error: String(message || "Unknown error"), ...extra });
}

module.exports = {
  isPinEnabled,
  verifyPin,
  sendJsonError,
};
