/* 倉庫到貨驗收與實體盤點 PWA（嚴格 ES5 相容語法，支援 iOS 12+ / Android / Desktop） */
(function () {
  "use strict";

  var VERIFIED_MAP = {
    "決收點貨": true,
    "驗收點貨": true,
    "驗貨完畢": true,
    "數量有差異": true,
    "已點收驗收": true,
    "検収完了": true,
    "数量差異あり": true
  };

  var MANIFEST_CSV_ALIASES = {
    "JANコード": "jan_code",
    "JAN條碼": "jan_code",
    "JAN 條碼": "jan_code",
    "JAN碼": "jan_code",
    "JAN Code": "jan_code",
    "商品名": "name_ja",
    "商品名稱": "name_ja",
    "品名": "name_ja",
    "預計應到數量": "expected_count",
    "預計數量": "expected_count",
    "予定数": "expected_count",
    "預計箱數": "expected_cases",
    "應到箱數": "expected_cases",
    "予定箱数": "expected_cases",
    "箱入數": "pcs_per_case",
    "入數": "pcs_per_case",
    "入数": "pcs_per_case"
  };

  var INV_CSV_ALIASES = {
    "JANコード": "jan_code",
    "JAN條碼": "jan_code",
    "JAN 條碼": "jan_code",
    "JAN碼": "jan_code",
    "JAN Code": "jan_code",
    "商品名": "name_ja",
    "商品名稱": "name_ja",
    "品名": "name_ja",
    "貨位": "location",
    "ロケーション": "location",
    "有效期限": "expiry",
    "效期": "expiry",
    "賞味期限": "expiry",
    "有効期限": "expiry",
    "庫存數": "stock",
    "庫存數量": "stock",
    "庫存": "stock",
    "在庫数": "stock",
    "システム在庫": "stock"
  };

  var state = {
    lang: localStorage.getItem("wh_lang") || "zh",
    pin: localStorage.getItem("wh_pin") || "",
    activeTab: "upload",
    uploadSubTab: "manifest",
    orders: {},
    ordersLoaded: false,
    selectedOrder: "",
    receivingFilter: "all",
    invSheets: {},
    invLoaded: false,
    selectedInvSheet: "",
    invFilter: "uncounted",
    invSearch: "",
    manifestFile: null,
    invFile: null,
    formOp: "",
    formVendor: "",
    formEta: "",
    formInvSheetId: "",
    formInvOp: "",
    busy: false,
    activeScanner: null,
    scannerTarget: null,
    scannerLibLoaded: false,
    modalCancelable: true
  };

  var toastTimer = null;

  // =====================================================================
  // 工具函式
  // =====================================================================

  function t(key, vars) {
    var dict = (window.APP_I18N && window.APP_I18N[state.lang]) || window.APP_I18N.zh;
    var text = dict[key] !== undefined ? dict[key] : key;
    if (vars) {
      for (var k in vars) {
        if (Object.prototype.hasOwnProperty.call(vars, k)) {
          text = text.split("{" + k + "}").join(String(vars[k]));
        }
      }
    }
    return text;
  }

  function escHtml(str) {
    return String(str === null || str === undefined ? "" : str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toInt(val, def) {
    if (def === undefined) def = 0;
    if (val === null || val === undefined) return def;
    var s = String(val).replace(/,/g, "").trim();
    if (!s) return def;
    var n = Number(s);
    return isFinite(n) ? Math.floor(n) : def;
  }

  function getTodayInputDate() {
    var d = new Date();
    var y = d.getFullYear();
    var m = ("0" + (d.getMonth() + 1)).slice(-2);
    var day = ("0" + d.getDate()).slice(-2);
    return y + "-" + m + "-" + day;
  }

  function normalizeJan(val) {
    var raw = String(val === null || val === undefined ? "" : val).trim();
    if (!raw || raw === "-") return "";
    if (raw.charAt(0) === "'") raw = raw.slice(1).trim();
    return raw;
  }

  function itfToJan13(barcode) {
    if (!barcode) return "";
    var cleaned = String(barcode).trim();
    if (/^\d{14}$/.test(cleaned)) {
      var core = cleaned.slice(1, 13);
      var oddSum = 0;
      var evenSum = 0;
      for (var i = 0; i < 12; i++) {
        var digit = parseInt(core.charAt(i), 10);
        if (i % 2 === 0) oddSum += digit;
        else evenSum += digit;
      }
      var check = (10 - ((oddSum + evenSum * 3) % 10)) % 10;
      return core + String(check);
    }
    return cleaned;
  }

  function isValidExpiryText(raw) {
    var s = String(raw || "").trim();
    if (!s) return { ok: true, value: "" };
    var c = s.replace(/\//g, "-");
    var mYmd = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(c);
    if (mYmd) {
      var y = parseInt(mYmd[1], 10);
      var m = parseInt(mYmd[2], 10);
      var d = parseInt(mYmd[3], 10);
      var dt = new Date(Date.UTC(y, m - 1, d));
      if (dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d) {
        return {
          ok: true,
          value: y + "/" + ("0" + m).slice(-2) + "/" + ("0" + d).slice(-2)
        };
      }
      return { ok: false, value: "" };
    }
    var mYm = /^(\d{4})-(\d{1,2})$/.exec(c);
    if (mYm) {
      var yy = parseInt(mYm[1], 10);
      var mm = parseInt(mYm[2], 10);
      if (mm >= 1 && mm <= 12) {
        return { ok: true, value: yy + "/" + ("0" + mm).slice(-2) };
      }
    }
    return { ok: false, value: "" };
  }

  function playBeep() {
    try {
      if (navigator.vibrate) navigator.vibrate(70);
    } catch (_) {}
    try {
      var AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      var ctx = new AudioCtx();
      var osc = ctx.createOscillator();
      var gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = 1040;
      gain.gain.value = 0.12;
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      setTimeout(function () {
        osc.stop();
        if (ctx.close) ctx.close();
      }, 110);
    } catch (_) {}
  }

  function showToast(msg, type) {
    var el = document.getElementById("toast");
    if (!el) return;
    el.className = "toast show" + (type ? " toast-" + type : "");
    el.textContent = msg;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      el.className = "toast";
    }, 3000);
  }

  function setLoading(flag) {
    state.busy = flag;
    var bar = document.getElementById("loadingBar");
    if (bar) {
      bar.className = flag ? "loading-bar show" : "loading-bar";
    }
  }

  // RFC 4180 CSV 解析器（支援引號內逗號、換行、UTF-8 BOM）
  function parseCsvText(text, aliasMap) {
    var content = String(text || "");
    if (content.charCodeAt(0) === 0xfeff) {
      content = content.slice(1);
    }
    var rows = [];
    var currentRow = [];
    var currentCell = "";
    var inQuotes = false;

    for (var i = 0; i < content.length; i++) {
      var ch = content.charAt(i);
      if (inQuotes) {
        if (ch === '"') {
          if (i + 1 < content.length && content.charAt(i + 1) === '"') {
            currentCell += '"';
            i++;
          } else {
            inQuotes = false;
          }
        } else {
          currentCell += ch;
        }
      } else {
        if (ch === '"') {
          inQuotes = true;
        } else if (ch === ",") {
          currentRow.push(currentCell);
          currentCell = "";
        } else if (ch === "\r") {
          if (i + 1 < content.length && content.charAt(i + 1) === "\n") i++;
          currentRow.push(currentCell);
          rows.push(currentRow);
          currentRow = [];
          currentCell = "";
        } else if (ch === "\n") {
          currentRow.push(currentCell);
          rows.push(currentRow);
          currentRow = [];
          currentCell = "";
        } else {
          currentCell += ch;
        }
      }
    }
    if (currentCell.length > 0 || currentRow.length > 0) {
      currentRow.push(currentCell);
      rows.push(currentRow);
    }

    // 移除全空列
    var cleanRows = [];
    for (var r = 0; r < rows.length; r++) {
      var nonEmpty = false;
      for (var c = 0; c < rows[r].length; c++) {
        if (String(rows[r][c] || "").trim() !== "") {
          nonEmpty = true;
          break;
        }
      }
      if (nonEmpty) cleanRows.push(rows[r]);
    }
    if (cleanRows.length === 0) return { headers: [], records: [] };

    var headers = [];
    for (var h = 0; h < cleanRows[0].length; h++) {
      var rawHeader = String(cleanRows[0][h] || "").replace(/\ufeff/g, "").trim();
      headers.push(aliasMap[rawHeader] || rawHeader);
    }

    var records = [];
    for (var idx = 1; idx < cleanRows.length; idx++) {
      var obj = {};
      for (var col = 0; col < headers.length; col++) {
        obj[headers[col]] = col < cleanRows[idx].length ? String(cleanRows[idx][col]).trim() : "";
      }
      records.push(obj);
    }
    return { headers: headers, records: records };
  }

  function readFileAsText(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function (e) {
        resolve(e.target.result);
      };
      reader.onerror = function () {
        reject(new Error("檔案讀取失敗"));
      };
      reader.readAsText(file, "UTF-8");
    });
  }

  // =====================================================================
  // API 請求封裝
  // =====================================================================

  function apiRequest(path, method, body) {
    setLoading(true);
    var headers = { "Content-Type": "application/json" };
    if (state.pin) {
      headers["X-App-Pin"] = state.pin;
    }
    var opts = { method: method || "GET", headers: headers };
    if (body !== undefined && body !== null) {
      opts.body = JSON.stringify(body);
    }

    return fetch(path, opts)
      .then(function (resp) {
        return resp.json().then(function (data) {
          setLoading(false);
          if (resp.status === 401 && data && data.code === "PIN_REQUIRED") {
            openPinModal();
            throw new Error(t("pin_error"));
          }
          if (!resp.ok || !data.ok) {
            throw new Error((data && data.error) || "HTTP " + resp.status);
          }
          return data;
        });
      })
      .catch(function (err) {
        setLoading(false);
        throw err;
      });
  }

  function loadOrders(silent) {
    return apiRequest("/api/manifest", "GET")
      .then(function (data) {
        state.orders = data.orders || {};
        state.ordersLoaded = true;
        if (!silent) render();
      })
      .catch(function (err) {
        showToast(err.message, "error");
      });
  }

  function loadInvSheets(silent) {
    return apiRequest("/api/inventory", "GET")
      .then(function (data) {
        state.invSheets = data.sheets || {};
        state.invLoaded = true;
        var keys = Object.keys(state.invSheets).sort().reverse();
        if (keys.length > 0 && (!state.selectedInvSheet || !state.invSheets[state.selectedInvSheet])) {
          state.selectedInvSheet = keys[0];
        } else if (keys.length === 0) {
          state.selectedInvSheet = "";
        }
        if (!silent) render();
      })
      .catch(function (err) {
        showToast(err.message, "error");
      });
  }

  // =====================================================================
  // Modal 控制
  // =====================================================================

  function openModal(title, bodyHtml, footerHtml, cancelable) {
    state.modalCancelable = cancelable !== false;
    document.getElementById("modalTitle").textContent = title;
    document.getElementById("modalBody").innerHTML = bodyHtml;
    document.getElementById("modalFooter").innerHTML = footerHtml || "";
    var closeBtn = document.getElementById("modalCloseBtn");
    closeBtn.textContent = t("close_btn");
    closeBtn.style.display = state.modalCancelable ? "inline-block" : "none";
    document.getElementById("modalBackdrop").className = "modal-backdrop open";
  }

  function closeModal() {
    stopScanner();
    document.getElementById("modalBackdrop").className = "modal-backdrop";
    document.getElementById("modalBody").innerHTML = "";
    document.getElementById("modalFooter").innerHTML = "";
  }

  function openPinModal() {
    var body =
      '<div class="field">' +
      '<label>' + escHtml(t("pin_title")) + "</label>" +
      '<input id="pinInput" class="input" type="password" inputmode="numeric" placeholder="' + escHtml(t("pin_placeholder")) + '" />' +
      "</div>" +
      '<div id="pinErrBox" class="alert alert-danger hidden"></div>';
    var footer =
      '<button id="pinSubmitBtn" class="btn btn-primary btn-block" type="button">' + escHtml(t("pin_submit")) + "</button>";
    openModal(t("pin_title"), body, footer, false);

    function submitPin() {
      var val = String(document.getElementById("pinInput").value || "").trim();
      state.pin = val;
      apiRequest("/api/ping?check=1", "GET")
        .then(function () {
          localStorage.setItem("wh_pin", val);
          closeModal();
          loadOrders();
          loadInvSheets(true);
        })
        .catch(function () {
          var box = document.getElementById("pinErrBox");
          if (box) {
            box.textContent = t("pin_error");
            box.className = "alert alert-danger";
          }
        });
    }

    document.getElementById("pinSubmitBtn").onclick = submitPin;
    document.getElementById("pinInput").onkeydown = function (e) {
      if (e.key === "Enter" || e.keyCode === 13) submitPin();
    };
  }

  // =====================================================================
  // 後鏡頭即時條碼掃描（自動對準辨識 JAN-13 / ITF-14）
  // =====================================================================

  function loadScannerLib() {
    return new Promise(function (resolve, reject) {
      if (window.Html5Qrcode) {
        state.scannerLibLoaded = true;
        resolve();
        return;
      }
      var script = document.createElement("script");
      script.src = "https://unpkg.com/html5-qrcode@2.3.8/html5-qrcode.min.js";
      script.onload = function () {
        state.scannerLibLoaded = true;
        resolve();
      };
      script.onerror = function () {
        reject(new Error("無法載入條碼掃描元件，請確認網路連線"));
      };
      document.head.appendChild(script);
    });
  }

  function stopScanner() {
    if (state.activeScanner) {
      var sc = state.activeScanner;
      state.activeScanner = null;
      try {
        sc.stop()
          .then(function () {
            try { sc.clear(); } catch (_) {}
          })
          .catch(function () {
            try { sc.clear(); } catch (_) {}
          });
      } catch (_) {}
    }
  }

  function openCameraScanner(onDecoded) {
    var body =
      '<div class="alert alert-info">' + escHtml(t("scanner_hint")) + "</div>" +
      '<div id="scannerReader"></div>' +
      '<div id="scannerStatus" class="empty-state">...</div>';
    openModal(t("scanner_title"), body, "", true);

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      var stEl = document.getElementById("scannerStatus");
      if (stEl) {
        stEl.className = "alert alert-warn";
        stEl.textContent = t("scanner_unsupported");
      }
      return;
    }

    loadScannerLib()
      .then(function () {
        var readerEl = document.getElementById("scannerReader");
        if (!readerEl) return;
        var formats = [];
        if (window.Html5QrcodeSupportedFormats) {
          var F = window.Html5QrcodeSupportedFormats;
          if (F.EAN_13 !== undefined) formats.push(F.EAN_13);
          if (F.EAN_8 !== undefined) formats.push(F.EAN_8);
          if (F.ITF !== undefined) formats.push(F.ITF);
          if (F.UPC_A !== undefined) formats.push(F.UPC_A);
          if (F.CODE_128 !== undefined) formats.push(F.CODE_128);
        }

        var html5Qr = new window.Html5Qrcode("scannerReader", {
          formatsToSupport: formats.length > 0 ? formats : undefined,
          verbose: false
        });
        state.activeScanner = html5Qr;

        var config = {
          fps: 10,
          qrbox: { width: 220, height: 90 },
          aspectRatio: 1.6
        };

        var stEl = document.getElementById("scannerStatus");
        if (stEl) stEl.textContent = "";

        return html5Qr.start(
          { facingMode: "environment" },
          config,
          function (decodedText) {
            if (!decodedText) return;
            playBeep();
            var cleaned = normalizeJan(itfToJan13(decodedText));
            closeModal();
            onDecoded(cleaned);
          },
          function () {}
        );
      })
      .catch(function (err) {
        var stEl = document.getElementById("scannerStatus");
        if (stEl) {
          stEl.className = "alert alert-danger";
          stEl.textContent = t("scanner_err") + " (" + (err && err.message ? err.message : String(err)) + ")";
        }
      });
  }

  // =====================================================================
  // 業務計算輔助
  // =====================================================================

  function getActiveOrderKeys() {
    var keys = Object.keys(state.orders).sort().reverse();
    var res = [];
    for (var i = 0; i < keys.length; i++) {
      var doc = state.orders[keys[i]];
      if (doc && !doc.archived_order) {
        var hasMain = false;
        var rows = doc.rows || [];
        for (var j = 0; j < rows.length; j++) {
          if (!rows[j].is_sub_row) {
            hasMain = true;
            break;
          }
        }
        if (hasMain) res.push(keys[i]);
      }
    }
    return res;
  }

  function summarizeOrder(doc) {
    var rows = (doc && doc.rows) || [];
    var janActual = {};
    var janGroups = {};
    var janOrder = [];

    for (var i = 0; i < rows.length; i++) {
      var r = rows[i];
      var jan = normalizeJan(r.jan_code);
      if (!janGroups[jan]) {
        janGroups[jan] = { main: null, subs: [] };
        janOrder.push(jan);
      }
      if (!r.is_sub_row && !janGroups[jan].main) {
        janGroups[jan].main = r;
      } else {
        janGroups[jan].subs.push(r);
      }
      if (VERIFIED_MAP[r.status]) {
        janActual[jan] = (janActual[jan] || 0) + toInt(r.actual_count, 0);
      }
    }

    var items = [];
    var verifiedCount = 0;
    var diffCount = 0;
    for (var k = 0; k < janOrder.length; k++) {
      var cJan = janOrder[k];
      var grp = janGroups[cJan];
      var main = grp.main || grp.subs[0];
      if (!main) continue;
      var exp = toInt(main.expected_count, 0);
      var isVer = Boolean(VERIFIED_MAP[main.status]);
      var totAct = janActual[cJan] || 0;
      var diff = exp - totAct;
      var statusType = "pending";
      if (isVer) {
        verifiedCount++;
        if (diff !== 0) {
          statusType = "diff";
          diffCount++;
        } else {
          statusType = "done";
        }
      }
      var allLots = [];
      if (main.lot_no || main.expiry) {
        allLots.push({ lot: main.lot_no, expiry: main.expiry, actual: toInt(main.actual_count, 0), cases: toInt(main.actual_cases, 0) });
      }
      for (var s = 0; s < grp.subs.length; s++) {
        var sub = grp.subs[s];
        if (sub.lot_no || sub.expiry || toInt(sub.actual_count, 0) > 0) {
          allLots.push({ lot: sub.lot_no, expiry: sub.expiry, actual: toInt(sub.actual_count, 0), cases: toInt(sub.actual_cases, 0) });
        }
      }
      items.push({
        jan_code: cJan,
        name_ja: main.name_ja || "-",
        expected_count: exp,
        total_actual: totAct,
        diff: diff,
        pcs_per_case: toInt(main.pcs_per_case, 0),
        expected_cases: toInt(main.expected_cases, 0),
        is_verified: isVer,
        statusType: statusType,
        lots: allLots,
        mainRow: main
      });
    }

    return {
      items: items,
      total: items.length,
      verified: verifiedCount,
      remaining: Math.max(0, items.length - verifiedCount),
      diffCount: diffCount
    };
  }

  // =====================================================================
  // Tab 1：明細登録（上傳到貨明細 / 上傳盤點明細 / 未入庫清單）
  // =====================================================================

  function renderUploadTab(container) {
    if (!state.formEta) state.formEta = getTodayInputDate();

    var html =
      '<div class="segmented">' +
      '<button id="subManifestBtn" class="seg-btn' + (state.uploadSubTab === "manifest" ? " active" : "") + '" type="button">' + escHtml(t("sub_upload_manifest")) + "</button>" +
      '<button id="subInvBtn" class="seg-btn' + (state.uploadSubTab === "inventory" ? " active" : "") + '" type="button">' + escHtml(t("sub_upload_inv")) + "</button>" +
      "</div>";

    if (state.uploadSubTab === "manifest") {
      html +=
        '<div class="card">' +
        '<div class="field"><label>' + escHtml(t("op_label")) + '</label><input id="uOp" class="input" type="text" value="' + escHtml(state.formOp) + '" /></div>' +
        '<div class="field"><label>' + escHtml(t("vendor_label")) + '</label><input id="uVendor" class="input" type="text" value="' + escHtml(state.formVendor) + '" /></div>' +
        '<div class="field"><label>' + escHtml(t("eta_label")) + '</label><input id="uEta" class="input" type="date" value="' + escHtml(state.formEta) + '" /></div>' +
        '<div class="field"><label>' + escHtml(t("csv_manifest_label")) + "</label>" +
        '<div class="file-picker-box">' +
        '<button id="btnPickManifestCsv" class="btn btn-secondary btn-sm" type="button">' + escHtml(t("choose_csv")) + "</button>" +
        '<input id="inputManifestCsv" type="file" accept=".csv,text/csv" class="hidden" />' +
        '<div id="manifestFileName" class="file-name">' + escHtml(state.manifestFile ? state.manifestFile.name : t("no_file")) + "</div>" +
        "</div></div>" +
        '<button id="btnSubmitManifest" class="btn btn-primary btn-block mt-8" type="button">' + escHtml(t("btn_register")) + "</button>" +
        "</div>";
    } else {
      html +=
        '<div class="card">' +
        '<div class="field"><label>' + escHtml(t("inv_sheet_id_label")) + '</label><input id="uInvId" class="input" type="text" value="' + escHtml(state.formInvSheetId) + '" /></div>' +
        '<div class="field"><label>' + escHtml(t("inv_op_label")) + '</label><input id="uInvOp" class="input" type="text" value="' + escHtml(state.formInvOp) + '" /></div>' +
        '<div class="field"><label>' + escHtml(t("csv_inv_label")) + "</label>" +
        '<div class="file-picker-box">' +
        '<button id="btnPickInvCsv" class="btn btn-secondary btn-sm" type="button">' + escHtml(t("choose_csv")) + "</button>" +
        '<input id="inputInvCsv" type="file" accept=".csv,text/csv" class="hidden" />' +
        '<div id="invFileName" class="file-name">' + escHtml(state.invFile ? state.invFile.name : t("no_file")) + "</div>" +
        "</div></div>" +
        '<button id="btnSubmitInv" class="btn btn-primary btn-block mt-8" type="button">' + escHtml(t("btn_register_inv")) + "</button>" +
        "</div>";
    }

    // 未入庫單據一覽
    var activeKeys = getActiveOrderKeys();
    html +=
      '<div class="section-header">' +
      '<div class="section-title">' + escHtml(t("active_orders_title")) + " (" + activeKeys.length + ")</div>" +
      "</div>";

    if (activeKeys.length === 0) {
      html += '<div class="card empty-state">' + escHtml(t("no_active_orders")) + "</div>";
    } else {
      for (var i = 0; i < activeKeys.length; i++) {
        var oNo = activeKeys[i];
        var doc = state.orders[oNo];
        var sum = summarizeOrder(doc);
        var info = doc.info || {};
        var badgeCls = "badge-pending";
        var badgeTxt = t("status_unverified");
        var cardCls = "";
        if (sum.verified === sum.total && sum.total > 0) {
          badgeCls = "badge-done";
          badgeTxt = t("status_full");
          cardCls = " status-done";
        } else if (sum.verified > 0) {
          badgeCls = "badge-partial";
          badgeTxt = t("status_partial");
        }
        html +=
          '<div class="item-card' + cardCls + '" data-open-order="' + escHtml(oNo) + '">' +
          '<div class="item-card-top">' +
          '<div><div class="item-name">' + escHtml(oNo) + '</div><div class="item-sub">' + escHtml(info.vendor || "-") + " · " + escHtml(info.expected_delivery || "-") + " · " + escHtml(info.operator || "-") + "</div></div>" +
          '<span class="badge ' + badgeCls + '">' + escHtml(badgeTxt) + "</span>" +
          "</div>" +
          '<div class="row-flex mt-8">' +
          '<div class="col item-sub">' + escHtml(sum.verified + " / " + sum.total) + "</div>" +
          '<div class="col-auto"><button class="btn btn-danger-outline btn-sm" type="button" data-del-order="' + escHtml(oNo) + '">' + escHtml(t("delete_order_btn")) + "</button></div>" +
          "</div></div>";
      }
    }

    container.innerHTML = html;

    document.getElementById("subManifestBtn").onclick = function () {
      state.uploadSubTab = "manifest";
      render();
    };
    document.getElementById("subInvBtn").onclick = function () {
      state.uploadSubTab = "inventory";
      render();
    };

    if (state.uploadSubTab === "manifest") {
      var uOp = document.getElementById("uOp");
      var uVendor = document.getElementById("uVendor");
      var uEta = document.getElementById("uEta");
      uOp.oninput = function () { state.formOp = uOp.value; };
      uVendor.oninput = function () { state.formVendor = uVendor.value; };
      uEta.onchange = function () { state.formEta = uEta.value; };

      var fileInput = document.getElementById("inputManifestCsv");
      document.getElementById("btnPickManifestCsv").onclick = function () { fileInput.click(); };
      fileInput.onchange = function () {
        state.manifestFile = fileInput.files && fileInput.files[0] ? fileInput.files[0] : null;
        document.getElementById("manifestFileName").textContent = state.manifestFile ? state.manifestFile.name : t("no_file");
      };

      document.getElementById("btnSubmitManifest").onclick = function () {
        var op = String(uOp.value || "").trim();
        var vn = String(uVendor.value || "").trim();
        var eta = String(uEta.value || "").trim();
        if (!op || !vn || !eta || !state.manifestFile) {
          showToast(t("err_missing_fields"), "error");
          return;
        }
        if (eta < getTodayInputDate()) {
          showToast(t("err_past_date"), "error");
          return;
        }
        var etaSlash = eta.replace(/-/g, "/");
        readFileAsText(state.manifestFile)
          .then(function (txt) {
            var parsed = parseCsvText(txt, MANIFEST_CSV_ALIASES);
            var req = ["jan_code", "name_ja", "expected_count", "expected_cases", "pcs_per_case"];
            for (var r = 0; r < req.length; r++) {
              if (parsed.headers.indexOf(req[r]) === -1) {
                throw new Error(t("err_csv_manifest_cols"));
              }
            }
            if (parsed.records.length === 0) throw new Error(t("err_csv_empty"));
            return apiRequest("/api/manifest", "POST", {
              operator: op,
              vendor: vn,
              expected_delivery: etaSlash,
              items: parsed.records
            });
          })
          .then(function (data) {
            state.orders = data.orders || {};
            state.formOp = "";
            state.formVendor = "";
            state.formEta = getTodayInputDate();
            state.manifestFile = null;
            showToast(t("uploaded_ok") + ": " + data.order_no, "success");
            render();
          })
          .catch(function (err) {
            showToast(err.message, "error");
          });
      };
    } else {
      var uInvId = document.getElementById("uInvId");
      var uInvOp = document.getElementById("uInvOp");
      uInvId.oninput = function () { state.formInvSheetId = uInvId.value; };
      uInvOp.oninput = function () { state.formInvOp = uInvOp.value; };

      var invInput = document.getElementById("inputInvCsv");
      document.getElementById("btnPickInvCsv").onclick = function () { invInput.click(); };
      invInput.onchange = function () {
        state.invFile = invInput.files && invInput.files[0] ? invInput.files[0] : null;
        document.getElementById("invFileName").textContent = state.invFile ? state.invFile.name : t("no_file");
      };

      document.getElementById("btnSubmitInv").onclick = function () {
        var sid = String(uInvId.value || "").trim();
        var iop = String(uInvOp.value || "").trim();
        if (!sid || !iop || !state.invFile) {
          showToast(t("err_missing_fields"), "error");
          return;
        }
        readFileAsText(state.invFile)
          .then(function (txt) {
            var parsed = parseCsvText(txt, INV_CSV_ALIASES);
            var req = ["jan_code", "name_ja", "location", "expiry", "stock"];
            for (var r = 0; r < req.length; r++) {
              if (parsed.headers.indexOf(req[r]) === -1) {
                throw new Error(t("err_csv_inv_cols"));
              }
            }
            if (parsed.records.length === 0) throw new Error(t("err_csv_empty"));
            return apiRequest("/api/inventory", "POST", {
              sheet_id: sid,
              operator: iop,
              items: parsed.records
            });
          })
          .then(function (data) {
            state.invSheets = data.sheets || {};
            state.invLoaded = true;
            state.selectedInvSheet = sid;
            state.formInvSheetId = "";
            state.formInvOp = "";
            state.invFile = null;
            showToast(t("uploaded_ok") + ": " + sid, "success");
            render();
          })
          .catch(function (err) {
            showToast(err.message, "error");
          });
      };
    }

    // 綁定卡片點擊（直接進 PDA 驗收）與刪除按鈕
    var cards = container.querySelectorAll("[data-open-order]");
    for (var c = 0; c < cards.length; c++) {
      cards[c].onclick = function (e) {
        if (e.target && e.target.getAttribute && e.target.getAttribute("data-del-order")) return;
        var targetOrder = this.getAttribute("data-open-order");
        state.selectedOrder = targetOrder;
        state.activeTab = "receiving";
        render();
      };
    }

    var delBtns = container.querySelectorAll("[data-del-order]");
    for (var d = 0; d < delBtns.length; d++) {
      delBtns[d].onclick = function (e) {
        e.stopPropagation();
        var delOrderNo = this.getAttribute("data-del-order");
        openConfirmModal(
          t("delete_order_btn"),
          t("delete_order_confirm", { id: delOrderNo }),
          function () {
            apiRequest("/api/manifest?order_no=" + encodeURIComponent(delOrderNo), "DELETE", { order_no: delOrderNo })
              .then(function (data) {
                state.orders = data.orders || {};
                if (state.selectedOrder === delOrderNo) state.selectedOrder = "";
                closeModal();
                showToast(t("deleted_ok") + ": " + delOrderNo, "success");
                render();
              })
              .catch(function (err) {
                showToast(err.message, "error");
              });
          },
          true
        );
      };
    }
  }

  // =====================================================================
  // Tab 2：PDA 驗收
  // =====================================================================

  function renderReceivingTab(container) {
    var activeKeys = getActiveOrderKeys();
    if (activeKeys.length === 0) {
      container.innerHTML = '<div class="card empty-state">' + escHtml(t("no_active_orders")) + "</div>";
      return;
    }

    if (state.selectedOrder && activeKeys.indexOf(state.selectedOrder) === -1) {
      state.selectedOrder = "";
    }

    var optionsHtml = '<option value="">' + escHtml(t("select_order_placeholder")) + "</option>";
    for (var i = 0; i < activeKeys.length; i++) {
      var o = activeKeys[i];
      var sel = state.selectedOrder === o ? " selected" : "";
      optionsHtml += '<option value="' + escHtml(o) + '"' + sel + ">" + escHtml(o) + "</option>";
    }

    var html =
      '<div class="card">' +
      '<div class="field" style="margin-bottom:0;"><label>' + escHtml(t("select_order")) + '</label>' +
      '<select id="recvOrderSelect" class="select">' + optionsHtml + "</select></div>" +
      "</div>";

    if (!state.selectedOrder) {
      container.innerHTML = html;
      document.getElementById("recvOrderSelect").onchange = function () {
        state.selectedOrder = this.value;
        render();
      };
      return;
    }

    var doc = state.orders[state.selectedOrder];
    var info = (doc && doc.info) || {};
    var sum = summarizeOrder(doc);
    var pct = sum.total > 0 ? Math.round((sum.verified / sum.total) * 100) : 0;

    html +=
      '<div class="card">' +
      '<div class="summary-chips">' +
      '<span class="summary-chip"><strong>' + escHtml(t("vendor")) + "：</strong>" + escHtml(info.vendor || "-") + "</span>" +
      '<span class="summary-chip"><strong>' + escHtml(t("eta")) + "：</strong>" + escHtml(info.expected_delivery || "-") + "</span>" +
      '<span class="summary-chip"><strong>' + escHtml(t("operator")) + "：</strong>" + escHtml(info.operator || "-") + "</span>" +
      "</div>" +
      '<div class="progress-wrap">' +
      '<div class="progress-label"><span>' + escHtml(t("progress_recv", { done: sum.verified, total: sum.total, rem: sum.remaining })) + "</span><span>" + pct + "%</span></div>" +
      '<div class="progress-bar"><div class="progress-fill' + (pct === 100 ? " done" : "") + '" style="width:' + pct + '%;"></div></div>' +
      "</div>" +
      '<div class="row-flex">' +
      '<div class="col"><input id="pdaScanInput" class="input" type="text" inputmode="numeric" placeholder="' + escHtml(t("scan_placeholder")) + '" /></div>' +
      '<div class="col-auto"><button id="btnRecvCamera" class="btn btn-primary" type="button">' + escHtml(t("camera_scan")) + "</button></div>" +
      "</div>" +
      "</div>";

    // 快速篩選膠囊
    html +=
      '<div class="segmented">' +
      '<button class="seg-btn' + (state.receivingFilter === "all" ? " active" : "") + '" type="button" data-rfilter="all">' + escHtml(t("filter_all")) + " (" + sum.total + ")</button>" +
      '<button class="seg-btn' + (state.receivingFilter === "pending" ? " active" : "") + '" type="button" data-rfilter="pending">' + escHtml(t("filter_pending")) + " (" + sum.remaining + ")</button>" +
      '<button class="seg-btn' + (state.receivingFilter === "diff" ? " active" : "") + '" type="button" data-rfilter="diff">' + escHtml(t("filter_diff")) + " (" + sum.diffCount + ")</button>" +
      "</div>";

    // 商品卡片清單
    var shown = 0;
    for (var j = 0; j < sum.items.length; j++) {
      var item = sum.items[j];
      if (state.receivingFilter === "pending" && item.is_verified) continue;
      if (state.receivingFilter === "diff" && item.statusType !== "diff") continue;
      shown++;

      var badgeCls = item.statusType === "done" ? "badge-done" : (item.statusType === "diff" ? "badge-diff" : "badge-pending");
      var badgeLabel = item.statusType === "done" ? t("status_done") : (item.statusType === "diff" ? t("status_diff") : t("status_pending"));
      var cardStatusCls = item.statusType === "done" ? " status-done" : (item.statusType === "diff" ? " status-diff" : "");

      var lotSummary = "";
      if (item.lots.length > 0) {
        var lotParts = [];
        for (var l = 0; l < item.lots.length; l++) {
          var lt = item.lots[l];
          var txt = (lt.lot || "-") + (lt.expiry ? " / " + lt.expiry : "");
          if (item.lots.length > 1) txt += " (" + lt.actual + ")";
          lotParts.push(escHtml(txt));
        }
        lotSummary = '<div class="item-sub mt-8">Lot: ' + lotParts.join(" ｜ ") + "</div>";
      }

      html +=
        '<div class="item-card' + cardStatusCls + '" data-recv-jan="' + escHtml(item.jan_code) + '">' +
        '<div class="item-card-top">' +
        '<div><div class="item-name">' + escHtml(item.name_ja) + '</div><div class="item-sub">' + escHtml(item.jan_code) + "</div></div>" +
        '<span class="badge ' + badgeCls + '">' + escHtml(badgeLabel) + "</span>" +
        "</div>" +
        '<div class="item-metrics">' +
        '<span class="metric-tag">' + escHtml(t("expected_short")) + ": <strong>" + item.expected_count + "</strong></span>" +
        '<span class="metric-tag">' + escHtml(t("actual_short")) + ": <strong>" + item.total_actual + "</strong></span>" +
        (item.is_verified && item.diff !== 0
          ? '<span class="metric-tag diff-bad">' + escHtml(t("diff_short")) + ": " + item.diff + "</span>"
          : "") +
        "</div>" +
        lotSummary +
        "</div>";
    }

    if (shown === 0) {
      html += '<div class="card empty-state">-</div>';
    }

    html +=
      '<div class="mt-12">' +
      '<button id="btnArchiveOrder" class="btn btn-success btn-block" type="button">' + escHtml(t("archive_btn")) + "</button>" +
      "</div>";

    container.innerHTML = html;

    document.getElementById("recvOrderSelect").onchange = function () {
      state.selectedOrder = this.value;
      render();
    };

    function triggerScanLookup(rawCode) {
      var targetJan = normalizeJan(itfToJan13(rawCode));
      if (!targetJan) return;
      var found = null;
      for (var m = 0; m < sum.items.length; m++) {
        if (sum.items[m].jan_code === targetJan) {
          found = sum.items[m];
          break;
        }
      }
      if (!found) {
        showToast(t("jan_not_found") + " (" + targetJan + ")", "error");
        return;
      }
      openReceivingItemModal(state.selectedOrder, found);
    }

    var scanInput = document.getElementById("pdaScanInput");
    scanInput.onkeydown = function (e) {
      if (e.key === "Enter" || e.keyCode === 13) {
        var val = scanInput.value;
        scanInput.value = "";
        triggerScanLookup(val);
      }
    };

    document.getElementById("btnRecvCamera").onclick = function () {
      openCameraScanner(function (decodedJan) {
        triggerScanLookup(decodedJan);
      });
    };

    var filterBtns = container.querySelectorAll("[data-rfilter]");
    for (var f = 0; f < filterBtns.length; f++) {
      filterBtns[f].onclick = function () {
        state.receivingFilter = this.getAttribute("data-rfilter");
        render();
      };
    }

    var itemCards = container.querySelectorAll("[data-recv-jan]");
    for (var ic = 0; ic < itemCards.length; ic++) {
      itemCards[ic].onclick = function () {
        var jan = this.getAttribute("data-recv-jan");
        triggerScanLookup(jan);
      };
    }

    document.getElementById("btnArchiveOrder").onclick = function () {
      var confirmMsg = sum.remaining > 0
        ? t("archive_confirm_unverified", { rem: sum.remaining })
        : t("archive_confirm_all", { total: sum.total });
      openConfirmModal(
        t("archive_btn"),
        confirmMsg,
        function () {
          var targetOrder = state.selectedOrder;
          apiRequest("/api/receiving", "PUT", { order_no: targetOrder })
            .then(function (data) {
              state.orders = data.orders || {};
              state.selectedOrder = "";
              closeModal();
              showToast(t("archived_ok") + " (" + targetOrder + ")", "success");
              render();
            })
            .catch(function (err) {
              showToast(err.message, "error");
            });
        },
        false
      );
    };
  }

  function openReceivingItemModal(orderNo, item) {
    var rawPcs = toInt(item.pcs_per_case, 0);
    var rawExpCases = toInt(item.expected_cases, 0);
    var pcs = rawPcs;
    var defaultCases = 0;

    if (rawPcs > 0) {
      defaultCases = rawExpCases > 0 ? rawExpCases : Math.floor(item.expected_count / rawPcs);
    } else if (rawExpCases > 0) {
      defaultCases = rawExpCases;
      if (item.expected_count > 0 && item.expected_count % rawExpCases === 0) {
        pcs = Math.floor(item.expected_count / rawExpCases);
      }
    }

    var lotRows = [];

    if (item.is_verified && item.lots.length > 0) {
      for (var i = 0; i < item.lots.length; i++) {
        lotRows.push({
          cases: item.lots[i].cases,
          actual: item.lots[i].actual,
          lot: item.lots[i].lot || "",
          expiry: item.lots[i].expiry || ""
        });
      }
    } else {
      lotRows.push({
        cases: defaultCases,
        actual: item.expected_count,
        lot: "",
        expiry: ""
      });
    }

    function renderModalContent() {
      var body =
        '<div class="mb-8">' +
        '<div class="item-name">' + escHtml(item.name_ja) + "</div>" +
        '<div class="item-sub">JAN: ' + escHtml(item.jan_code) + " ｜ " + escHtml(t("expected_short")) + ": <strong>" + item.expected_count + "</strong> ｜ " + escHtml(t("pcs_per_case")) + ": <strong>" + pcs + "</strong></div>" +
        "</div>";

      if (item.is_verified) {
        body += '<div class="alert alert-warn">' + escHtml(t("dup_warning")) + "</div>";
      }

      body += '<div id="recvModalErr" class="alert alert-danger hidden"></div>';

      for (var idx = 0; idx < lotRows.length; idx++) {
        var r = lotRows[idx];
        var dateInputVal = /^\d{4}\/\d{2}\/\d{2}$/.test(r.expiry) ? r.expiry.replace(/\//g, "-") : "";
        body +=
          '<div class="lot-box" data-lot-idx="' + idx + '">' +
          '<div class="lot-box-header">' +
          "<span>" + escHtml(t("lot_group")) + " " + (idx + 1) + "</span>" +
          (idx > 0 ? '<button class="btn btn-danger-outline btn-sm" type="button" data-rm-lot="' + idx + '">' + escHtml(t("remove_lot")) + "</button>" : "") +
          "</div>" +
          '<div class="row-flex mb-8">' +
          '<div class="col"><div class="field" style="margin-bottom:0;"><label>' + escHtml(t("cases")) + "</label>" +
          '<div class="stepper">' +
          '<button class="stepper-btn" type="button" data-step-cases="-1" data-idx="' + idx + '">−</button>' +
          '<input class="input stepper-input" type="number" min="0" inputmode="numeric" data-field="cases" data-idx="' + idx + '" value="' + r.cases + '" />' +
          '<button class="stepper-btn" type="button" data-step-cases="1" data-idx="' + idx + '">+</button>' +
          "</div></div></div>" +
          '<div class="col"><div class="field" style="margin-bottom:0;"><label>' + escHtml(t("actual_qty")) + "</label>" +
          '<div class="stepper">' +
          '<button class="stepper-btn" type="button" data-step-act="-1" data-idx="' + idx + '">−</button>' +
          '<input class="input stepper-input" type="number" min="0" inputmode="numeric" data-field="actual" data-idx="' + idx + '" value="' + r.actual + '" />' +
          '<button class="stepper-btn" type="button" data-step-act="1" data-idx="' + idx + '">+</button>' +
          "</div></div></div>" +
          "</div>" +
          '<div class="field"><label>' + escHtml(t("lot_no")) + '</label><input class="input" type="text" data-field="lot" data-idx="' + idx + '" value="' + escHtml(r.lot) + '" placeholder="' + escHtml(t("lot_placeholder")) + '" /></div>' +
          '<div class="field" style="margin-bottom:0;"><label>' + escHtml(t("expiry")) + "</label>" +
          '<div class="row-flex">' +
          '<div class="col"><input class="input" type="text" data-field="expiry" data-idx="' + idx + '" value="' + escHtml(r.expiry) + '" placeholder="' + escHtml(t("expiry_placeholder")) + '" /></div>' +
          '<div class="col-auto"><input class="input" style="width:136px;padding:6px 8px;" type="date" data-date-picker="' + idx + '" value="' + escHtml(dateInputVal) + '" /></div>' +
          "</div></div>" +
          "</div>";
      }

      body += '<button id="btnAddLotRow" class="btn btn-secondary btn-block" type="button">' + escHtml(t("add_lot")) + "</button>";

      var footer =
        '<button id="btnSaveRecvItem" class="btn btn-primary btn-block" type="button">' + escHtml(t("save_btn")) + "</button>";

      openModal(t("nav_receiving"), body, footer, true);

      // 綁定輸入同步
      var modalBody = document.getElementById("modalBody");
      var inputs = modalBody.querySelectorAll("[data-field]");
      for (var k = 0; k < inputs.length; k++) {
        inputs[k].oninput = function () {
          var rowIdx = parseInt(this.getAttribute("data-idx"), 10);
          var field = this.getAttribute("data-field");
          if (field === "cases") {
            var cVal = Math.max(0, toInt(this.value, 0));
            lotRows[rowIdx].cases = cVal;
            if (pcs > 0) {
              lotRows[rowIdx].actual = cVal * pcs;
              var actEl = modalBody.querySelector('[data-field="actual"][data-idx="' + rowIdx + '"]');
              if (actEl) actEl.value = lotRows[rowIdx].actual;
            }
          } else if (field === "actual") {
            lotRows[rowIdx].actual = Math.max(0, toInt(this.value, 0));
          } else {
            lotRows[rowIdx][field] = this.value;
          }
        };
      }

      // 原生日期選單快速填入 YYYY/MM/DD
      var pickers = modalBody.querySelectorAll("[data-date-picker]");
      for (var p = 0; p < pickers.length; p++) {
        pickers[p].onchange = function () {
          var rowIdx = parseInt(this.getAttribute("data-date-picker"), 10);
          if (this.value) {
            var formatted = this.value.replace(/-/g, "/");
            lotRows[rowIdx].expiry = formatted;
            var expEl = modalBody.querySelector('[data-field="expiry"][data-idx="' + rowIdx + '"]');
            if (expEl) expEl.value = formatted;
          }
        };
      }

      // Stepper 按鈕
      var caseBtns = modalBody.querySelectorAll("[data-step-cases]");
      for (var cb = 0; cb < caseBtns.length; cb++) {
        caseBtns[cb].onclick = function () {
          var rowIdx = parseInt(this.getAttribute("data-idx"), 10);
          var delta = parseInt(this.getAttribute("data-step-cases"), 10);
          var nextC = Math.max(0, toInt(lotRows[rowIdx].cases, 0) + delta);
          lotRows[rowIdx].cases = nextC;
          var cEl = modalBody.querySelector('[data-field="cases"][data-idx="' + rowIdx + '"]');
          if (cEl) cEl.value = nextC;
          if (pcs > 0) {
            lotRows[rowIdx].actual = nextC * pcs;
            var aEl = modalBody.querySelector('[data-field="actual"][data-idx="' + rowIdx + '"]');
            if (aEl) aEl.value = lotRows[rowIdx].actual;
          }
        };
      }

      var actBtns = modalBody.querySelectorAll("[data-step-act]");
      for (var ab = 0; ab < actBtns.length; ab++) {
        actBtns[ab].onclick = function () {
          var rowIdx = parseInt(this.getAttribute("data-idx"), 10);
          var delta = parseInt(this.getAttribute("data-step-act"), 10);
          var nextA = Math.max(0, toInt(lotRows[rowIdx].actual, 0) + delta);
          lotRows[rowIdx].actual = nextA;
          var aEl = modalBody.querySelector('[data-field="actual"][data-idx="' + rowIdx + '"]');
          if (aEl) aEl.value = nextA;
        };
      }

      var rmBtns = modalBody.querySelectorAll("[data-rm-lot]");
      for (var rb = 0; rb < rmBtns.length; rb++) {
        rmBtns[rb].onclick = function () {
          var rowIdx = parseInt(this.getAttribute("data-rm-lot"), 10);
          lotRows.splice(rowIdx, 1);
          renderModalContent();
        };
      }

      document.getElementById("btnAddLotRow").onclick = function () {
        lotRows.push({ cases: 0, actual: 0, lot: "", expiry: "" });
        renderModalContent();
      };

      document.getElementById("btnSaveRecvItem").onclick = function () {
        var errBox = document.getElementById("recvModalErr");
        var payloadRows = [];
        for (var v = 0; v < lotRows.length; v++) {
          var lr = lotRows[v];
          var lotStr = String(lr.lot || "").trim();
          var expStr = String(lr.expiry || "").trim();
          if (!lotStr && !expStr) {
            errBox.textContent = t("lot_exp_empty_err", { n: v + 1 });
            errBox.className = "alert alert-danger";
            return;
          }
          var parsedExp = isValidExpiryText(expStr);
          if (!parsedExp.ok) {
            errBox.textContent = t("date_format_err", { n: v + 1 });
            errBox.className = "alert alert-danger";
            return;
          }
          payloadRows.push({
            actual: Math.max(0, toInt(lr.actual, 0)),
            cases: Math.max(0, toInt(lr.cases, 0)),
            pcs_per_case: pcs,
            lot: lotStr,
            expiry: parsedExp.value
          });
        }

        errBox.className = "alert alert-danger hidden";
        var saveBtn = document.getElementById("btnSaveRecvItem");
        saveBtn.disabled = true;

        apiRequest("/api/receiving", "POST", {
          order_no: orderNo,
          jan_code: item.jan_code,
          rows: payloadRows
        })
          .then(function (data) {
            state.orders = data.orders || {};
            closeModal();
            showToast(t("saved_ok") + " (" + item.jan_code + ")", "success");
            render();
          })
          .catch(function (err) {
            saveBtn.disabled = false;
            errBox.textContent = err.message;
            errBox.className = "alert alert-danger";
          });
      };
    }

    renderModalContent();
  }

  // =====================================================================
  // Tab 4：實體盤點
  // =====================================================================

  function renderInventoryTab(container) {
    var sheetKeys = Object.keys(state.invSheets).sort().reverse();
    if (sheetKeys.length === 0) {
      container.innerHTML = '<div class="card empty-state">' + escHtml(t("no_inv_sheets")) + "</div>";
      return;
    }

    if (!state.selectedInvSheet || !state.invSheets[state.selectedInvSheet]) {
      state.selectedInvSheet = sheetKeys[0];
    }

    var optionsHtml = "";
    for (var i = 0; i < sheetKeys.length; i++) {
      var sid = sheetKeys[i];
      var sel = state.selectedInvSheet === sid ? " selected" : "";
      optionsHtml += '<option value="' + escHtml(sid) + '"' + sel + ">" + escHtml(sid) + "</option>";
    }

    var sheet = state.invSheets[state.selectedInvSheet];
    var info = sheet.info || {};
    var items = sheet.items || [];
    var total = items.length;
    var counted = 0;
    for (var c = 0; c < items.length; c++) {
      if (items[c].is_counted) counted++;
    }
    var uncounted = Math.max(0, total - counted);
    var pct = total > 0 ? Math.round((counted / total) * 100) : 0;

    var html =
      '<div class="card">' +
      '<div class="field"><label>' + escHtml(t("select_inv_sheet")) + '</label><select id="invSheetSelect" class="select">' + optionsHtml + "</select></div>" +
      '<div class="summary-chips">' +
      '<span class="summary-chip"><strong>' + escHtml(t("sheet_id")) + "：</strong>" + escHtml(state.selectedInvSheet) + "</span>" +
      '<span class="summary-chip"><strong>' + escHtml(t("created_at")) + "：</strong>" + escHtml(info.upload_date || "-") + "</span>" +
      '<span class="summary-chip"><strong>' + escHtml(t("operator")) + "：</strong>" + escHtml(info.operator || "-") + "</span>" +
      "</div>" +
      '<div class="progress-wrap">' +
      '<div class="progress-label"><span>' + escHtml(t("progress_inv", { done: counted, total: total, rem: uncounted })) + "</span><span>" + pct + "%</span></div>" +
      '<div class="progress-bar"><div class="progress-fill' + (pct === 100 ? " done" : "") + '" style="width:' + pct + '%;"></div></div>' +
      "</div>" +
      '<div class="row-flex mb-8">' +
      '<div class="col"><input id="invScanInput" class="input" type="text" inputmode="numeric" placeholder="' + escHtml(t("scan_placeholder")) + '" /></div>' +
      '<div class="col-auto"><button id="btnInvCamera" class="btn btn-primary" type="button">' + escHtml(t("camera_scan")) + "</button></div>" +
      "</div>" +
      '<input id="invSearchInput" class="input" type="text" value="' + escHtml(state.invSearch) + '" placeholder="' + escHtml(t("search_placeholder")) + '" />' +
      "</div>";

    html +=
      '<div class="segmented">' +
      '<button class="seg-btn' + (state.invFilter === "uncounted" ? " active" : "") + '" type="button" data-ifilter="uncounted">' + escHtml(t("filter_uncounted")) + " (" + uncounted + ")</button>" +
      '<button class="seg-btn' + (state.invFilter === "counted" ? " active" : "") + '" type="button" data-ifilter="counted">' + escHtml(t("filter_counted")) + " (" + counted + ")</button>" +
      '<button class="seg-btn' + (state.invFilter === "all" ? " active" : "") + '" type="button" data-ifilter="all">' + escHtml(t("filter_all")) + " (" + total + ")</button>" +
      "</div>";

    var keyword = String(state.invSearch || "").trim().toLowerCase();
    var shown = 0;
    for (var idx = 0; idx < items.length; idx++) {
      var it = items[idx];
      if (state.invFilter === "uncounted" && it.is_counted) continue;
      if (state.invFilter === "counted" && !it.is_counted) continue;
      if (keyword) {
        var hay = (String(it.jan_code || "") + " " + String(it.name_ja || "") + " " + String(it.location || "")).toLowerCase();
        if (hay.indexOf(keyword) === -1) continue;
      }
      shown++;

      var diff = toInt(it.actual_stock, 0) - toInt(it.stock, 0);
      var cardCls = it.is_counted ? (diff !== 0 ? " status-diff" : " status-done") : "";
      var badgeCls = it.is_counted ? (diff !== 0 ? "badge-diff" : "badge-done") : "badge-pending";
      var badgeTxt = it.is_counted ? t("filter_counted") : t("filter_uncounted");

      html +=
        '<div class="item-card' + cardCls + '" data-inv-jan="' + escHtml(it.jan_code) + '">' +
        '<div class="item-card-top">' +
        '<div><div class="item-name">' + escHtml(it.name_ja || "-") + '</div><div class="item-sub">' + escHtml(t("location")) + ": <strong>" + escHtml(it.location || t("empty_val")) + "</strong> ｜ " + escHtml(it.jan_code) + "</div></div>" +
        '<span class="badge ' + badgeCls + '">' + escHtml(badgeTxt) + "</span>" +
        "</div>" +
        '<div class="item-metrics">' +
        '<span class="metric-tag">' + escHtml(t("expiry")) + ": " + escHtml(it.expiry || t("empty_val")) + "</span>" +
        '<span class="metric-tag">' + escHtml(t("system_stock")) + ": <strong>" + toInt(it.stock, 0) + "</strong></span>" +
        (it.is_counted
          ? '<span class="metric-tag' + (diff !== 0 ? " diff-bad" : "") + '">' + escHtml(t("actual_stock")) + ": <strong>" + toInt(it.actual_stock, 0) + "</strong> (" + (diff >= 0 ? "+" : "") + diff + ")</span>"
          : "") +
        "</div></div>";
    }

    if (shown === 0) {
      html += '<div class="card empty-state">-</div>';
    }

    html +=
      '<div class="row-flex mt-12">' +
      '<div class="col"><button id="btnExportInv" class="btn btn-secondary btn-block" type="button">' + escHtml(t("export_csv")) + "</button></div>" +
      '<div class="col-auto"><button id="btnDeleteInvSheet" class="btn btn-danger-outline" type="button">' + escHtml(t("delete_sheet_btn")) + "</button></div>" +
      "</div>";

    container.innerHTML = html;

    document.getElementById("invSheetSelect").onchange = function () {
      state.selectedInvSheet = this.value;
      render();
    };

    var searchEl = document.getElementById("invSearchInput");
    searchEl.oninput = function () {
      state.invSearch = searchEl.value;
      render();
      var fresh = document.getElementById("invSearchInput");
      if (fresh) {
        fresh.focus();
        fresh.selectionStart = fresh.selectionEnd = fresh.value.length;
      }
    };

    function triggerInvScan(rawCode) {
      var targetJan = normalizeJan(itfToJan13(rawCode));
      if (!targetJan) return;
      var strippedTarget = targetJan.replace(/^0+/, "");
      var matched = [];
      for (var m = 0; m < items.length; m++) {
        var j = normalizeJan(items[m].jan_code);
        if (j && (j === targetJan || j.replace(/^0+/, "") === strippedTarget)) {
          matched.push(items[m]);
        }
      }
      if (matched.length === 0) {
        showToast(t("inv_jan_not_found", { jan: targetJan }), "error");
        return;
      }
      openInventoryCountModal(state.selectedInvSheet, targetJan, matched);
    }

    var invScanEl = document.getElementById("invScanInput");
    invScanEl.onkeydown = function (e) {
      if (e.key === "Enter" || e.keyCode === 13) {
        var v = invScanEl.value;
        invScanEl.value = "";
        triggerInvScan(v);
      }
    };

    document.getElementById("btnInvCamera").onclick = function () {
      openCameraScanner(function (decodedJan) {
        triggerInvScan(decodedJan);
      });
    };

    var ifilterBtns = container.querySelectorAll("[data-ifilter]");
    for (var fb = 0; fb < ifilterBtns.length; fb++) {
      ifilterBtns[fb].onclick = function () {
        state.invFilter = this.getAttribute("data-ifilter");
        render();
      };
    }

    var invCards = container.querySelectorAll("[data-inv-jan]");
    for (var ic = 0; ic < invCards.length; ic++) {
      invCards[ic].onclick = function () {
        triggerInvScan(this.getAttribute("data-inv-jan"));
      };
    }

    document.getElementById("btnExportInv").onclick = function () {
      exportInventoryCsv(state.selectedInvSheet, items);
    };

    document.getElementById("btnDeleteInvSheet").onclick = function () {
      var delSid = state.selectedInvSheet;
      openConfirmModal(
        t("delete_sheet_btn"),
        t("delete_sheet_confirm", { id: delSid }),
        function () {
          apiRequest("/api/inventory?sheet_id=" + encodeURIComponent(delSid), "DELETE", { sheet_id: delSid })
            .then(function (data) {
              state.invSheets = data.sheets || {};
              state.selectedInvSheet = "";
              closeModal();
              showToast(t("deleted_ok") + ": " + delSid, "success");
              render();
            })
            .catch(function (err) {
              showToast(err.message, "error");
            });
        },
        true
      );
    };
  }

  function openInventoryCountModal(sheetId, scannedJan, matchedItems) {
    var draft = [];
    for (var i = 0; i < matchedItems.length; i++) {
      var it = matchedItems[i];
      draft.push({
        item: it,
        override: !it.is_counted,
        qty: it.is_counted ? toInt(it.actual_stock, 0) : toInt(it.stock, 0)
      });
    }

    function renderInvModal() {
      var body =
        '<div class="mb-8">' +
        '<div class="item-name">' + escHtml(matchedItems[0].name_ja || "-") + "</div>" +
        '<div class="item-sub">JAN: ' + escHtml(scannedJan) + "</div>" +
        "</div>";

      var canSubmit = true;
      for (var idx = 0; idx < draft.length; idx++) {
        var d = draft[idx];
        var it = d.item;
        if (it.is_counted && !d.override) canSubmit = false;
        body +=
          '<div class="lot-box">' +
          (it.is_counted ? '<div class="alert alert-warn">' + escHtml(t("already_counted_warn")) + "</div>" : "") +
          '<div class="item-sub mb-8">' +
          escHtml(t("location")) + ": <strong>" + escHtml(it.location || t("empty_val")) + "</strong> ｜ " +
          escHtml(t("expiry")) + ": <strong>" + escHtml(it.expiry || t("empty_val")) + "</strong> ｜ " +
          escHtml(t("system_stock")) + ": <strong>" + toInt(it.stock, 0) + "</strong>" +
          "</div>" +
          (it.is_counted
            ? '<div class="field"><label style="display:flex;align-items:center;cursor:pointer;"><input type="checkbox" style="width:20px;height:20px;margin-right:8px;" data-ov-idx="' + idx + '"' + (d.override ? " checked" : "") + " /><span>" + escHtml(t("override_check")) + "</span></label></div>"
            : "") +
          '<div class="field" style="margin-bottom:0;"><label>' + escHtml(t("actual_stock")) + "</label>" +
          '<div class="stepper">' +
          '<button class="stepper-btn" type="button" data-inv-step="-1" data-idx="' + idx + '"' + (!d.override ? " disabled" : "") + ">−</button>" +
          '<input class="input stepper-input" type="number" min="0" inputmode="numeric" data-inv-qty="' + idx + '" value="' + d.qty + '"' + (!d.override ? " disabled" : "") + " />" +
          '<button class="stepper-btn" type="button" data-inv-step="1" data-idx="' + idx + '"' + (!d.override ? " disabled" : "") + ">+</button>" +
          "</div></div></div>";
      }

      var footer =
        '<button id="btnSaveInvCount" class="btn btn-primary btn-block" type="button"' + (!canSubmit ? " disabled" : "") + ">" + escHtml(t("save_inv_btn")) + "</button>";

      openModal(t("nav_inventory"), body, footer, true);

      var modalBody = document.getElementById("modalBody");
      var ovBoxes = modalBody.querySelectorAll("[data-ov-idx]");
      for (var o = 0; o < ovBoxes.length; o++) {
        ovBoxes[o].onchange = function () {
          var rowIdx = parseInt(this.getAttribute("data-ov-idx"), 10);
          draft[rowIdx].override = this.checked;
          renderInvModal();
        };
      }

      var qtyInputs = modalBody.querySelectorAll("[data-inv-qty]");
      for (var q = 0; q < qtyInputs.length; q++) {
        qtyInputs[q].oninput = function () {
          var rowIdx = parseInt(this.getAttribute("data-inv-qty"), 10);
          draft[rowIdx].qty = Math.max(0, toInt(this.value, 0));
        };
      }

      var stepBtns = modalBody.querySelectorAll("[data-inv-step]");
      for (var s = 0; s < stepBtns.length; s++) {
        stepBtns[s].onclick = function () {
          var rowIdx = parseInt(this.getAttribute("data-idx"), 10);
          var delta = parseInt(this.getAttribute("data-inv-step"), 10);
          draft[rowIdx].qty = Math.max(0, toInt(draft[rowIdx].qty, 0) + delta);
          var qEl = modalBody.querySelector('[data-inv-qty="' + rowIdx + '"]');
          if (qEl) qEl.value = draft[rowIdx].qty;
        };
      }

      document.getElementById("btnSaveInvCount").onclick = function () {
        var btn = this;
        btn.disabled = true;
        var updates = [];
        for (var u = 0; u < draft.length; u++) {
          var ref = draft[u].item;
          updates.push({
            row_number: ref.row_number,
            jan_code: ref.jan_code,
            location: ref.location,
            expiry: ref.expiry,
            actual_stock: Math.max(0, toInt(draft[u].qty, 0))
          });
        }
        apiRequest("/api/inventory", "PATCH", { sheet_id: sheetId, updates: updates })
          .then(function (data) {
            state.invSheets = data.sheets || {};
            closeModal();
            showToast(t("count_saved_ok") + " (" + scannedJan + ")", "success");
            render();
          })
          .catch(function (err) {
            btn.disabled = false;
            showToast(err.message, "error");
          });
      };
    }

    renderInvModal();
  }

  function exportInventoryCsv(sheetId, items) {
    var headers = state.lang === "ja"
      ? ["JANコード", "商品名", "ロケーション", "有効期限", "システム在庫", "実棚数", "差異", "ステータス"]
      : ["JAN條碼", "商品名稱", "貨位", "有效期限", "原系統庫存", "實際盤點數", "差異", "狀態"];

    function csvCell(v) {
      var s = String(v === null || v === undefined ? "" : v);
      if (s.indexOf(",") !== -1 || s.indexOf('"') !== -1 || s.indexOf("\n") !== -1) {
        return '"' + s.replace(/"/g, '""') + '"';
      }
      return s;
    }

    var lines = [headers.map(csvCell).join(",")];
    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      var sys = toInt(it.stock, 0);
      var act = it.is_counted ? toInt(it.actual_stock, 0) : "";
      var diff = it.is_counted ? (toInt(it.actual_stock, 0) - sys) : "";
      var stTxt = it.is_counted
        ? (state.lang === "ja" ? "完了" : "已盤點")
        : (state.lang === "ja" ? "未完了" : "未盤點");
      lines.push(
        [it.jan_code, it.name_ja, it.location, it.expiry, sys, act, diff, stTxt].map(csvCell).join(",")
      );
    }

    var blob = new Blob(["\ufeff" + lines.join("\r\n")], { type: "text/csv;charset=utf-8;" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = "INV_" + sheetId + "_" + getTodayInputDate().replace(/-/g, "") + ".csv";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  function openConfirmModal(title, message, onConfirm, isDanger) {
    var body = '<div class="alert ' + (isDanger ? "alert-danger" : "alert-warn") + '">' + escHtml(message) + "</div>";
    var footer =
      '<div class="row-flex">' +
      '<div class="col"><button id="confirmCancelBtn" class="btn btn-secondary btn-block" type="button">' + escHtml(t("cancel_btn")) + "</button></div>" +
      '<div class="col"><button id="confirmOkBtn" class="btn ' + (isDanger ? "btn-danger" : "btn-primary") + ' btn-block" type="button">' + escHtml(t("confirm_yes")) + "</button></div>" +
      "</div>";
    openModal(title, body, footer, true);
    document.getElementById("confirmCancelBtn").onclick = closeModal;
    document.getElementById("confirmOkBtn").onclick = function () {
      this.disabled = true;
      onConfirm();
    };
  }

  // =====================================================================
  // 主渲染與初始化
  // =====================================================================

  function render() {
    document.getElementById("headerTitle").textContent = t("title");
    document.getElementById("btnRefresh").textContent = t("refresh");
    document.getElementById("btnLang").textContent = t("lang_switch");

    var navUpload = document.getElementById("navUpload");
    var navReceiving = document.getElementById("navReceiving");
    var navInventory = document.getElementById("navInventory");
    navUpload.textContent = t("nav_upload");
    navReceiving.textContent = t("nav_receiving");
    navInventory.textContent = t("nav_inventory");

    navUpload.className = "nav-item" + (state.activeTab === "upload" ? " active" : "");
    navReceiving.className = "nav-item" + (state.activeTab === "receiving" ? " active" : "");
    navInventory.className = "nav-item" + (state.activeTab === "inventory" ? " active" : "");

    var main = document.getElementById("appMain");
    if (state.activeTab === "upload") {
      renderUploadTab(main);
    } else if (state.activeTab === "receiving") {
      renderReceivingTab(main);
    } else {
      if (!state.invLoaded) {
        main.innerHTML = '<div class="card empty-state">...</div>';
        loadInvSheets();
      } else {
        renderInventoryTab(main);
      }
    }
  }

  function init() {
    document.getElementById("btnLang").onclick = function () {
      state.lang = state.lang === "zh" ? "ja" : "zh";
      localStorage.setItem("wh_lang", state.lang);
      render();
    };

    document.getElementById("btnRefresh").onclick = function () {
      if (state.activeTab === "inventory") {
        loadInvSheets().then(function () { showToast(t("refresh") + " OK", "success"); });
      } else {
        loadOrders().then(function () { showToast(t("refresh") + " OK", "success"); });
      }
    };

    document.getElementById("modalCloseBtn").onclick = function () {
      if (state.modalCancelable) closeModal();
    };

    document.getElementById("modalBackdrop").onclick = function (e) {
      if (e.target === this && state.modalCancelable) closeModal();
    };

    var navBtns = document.querySelectorAll(".nav-item");
    for (var i = 0; i < navBtns.length; i++) {
      navBtns[i].onclick = function () {
        state.activeTab = this.getAttribute("data-tab");
        window.scrollTo(0, 0);
        render();
      };
    }

    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(function () {});
    }

    render();

    // 啟動檢查 PIN 並載入雲端資料
    apiRequest("/api/ping", "GET")
      .then(function (info) {
        if (info.pinEnabled) {
          return apiRequest("/api/ping?check=1", "GET").then(function () {
            loadOrders();
          });
        }
        loadOrders();
      })
      .catch(function () {});
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
