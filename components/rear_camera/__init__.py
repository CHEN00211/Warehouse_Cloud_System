"""後鏡頭相機輸入封裝：使用官方 SDK 編譯的 streamlit-back-camera-input，並自動相容回傳型別。"""

from __future__ import annotations

import base64
import hashlib
import importlib
import inspect
import io
from typing import Any, Optional, Tuple

import streamlit as st

try:
    _pkg_back_camera_input = importlib.import_module("streamlit_back_camera_input").back_camera_input
except Exception:
    _pkg_back_camera_input = None


def _normalize_image_bytes(raw: Any) -> Optional[bytes]:
    """將不同相機元件回傳格式（BytesIO / UploadedFile / bytes / base64 字串）統一轉為 bytes。"""
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        return bytes(raw)
    if hasattr(raw, "getvalue"):
        try:
            data = raw.getvalue()
            if isinstance(data, (bytes, bytearray)):
                return bytes(data)
        except Exception:
            pass
    if hasattr(raw, "read"):
        try:
            if hasattr(raw, "seek"):
                raw.seek(0)
            data = raw.read()
            if isinstance(data, (bytes, bytearray)):
                return bytes(data)
        except Exception:
            pass
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        payload = text.split(",", 1)[1] if "," in text else text
        try:
            return base64.b64decode(payload)
        except Exception:
            return None
    return None


def rear_camera_input(
    label: str = "拍照掃碼",
    hint: str = "",
    processing_text: str = "辨識中...",
    flip_label: str = "切換鏡頭",
    key: Optional[str] = None,
    width: int = 320,
    height: int = 220,
) -> Optional[Tuple[io.BytesIO, str]]:
    """
    渲染預設開啟後鏡頭的精簡即時相機輸入。
    成功取得影像時回傳 `(BytesIO, md5_capture_id)`；尚未拍照回傳 `None`。
    """
    _ = (processing_text, flip_label)
    if hint:
        st.caption(hint)

    if _pkg_back_camera_input is not None:
        kwargs: dict[str, Any] = {}
        try:
            sig = inspect.signature(_pkg_back_camera_input)
            params = sig.parameters
            if "key" in params:
                kwargs["key"] = key
            if "width" in params:
                kwargs["width"] = width
            if "height" in params:
                kwargs["height"] = height
        except Exception:
            if key is not None:
                kwargs["key"] = key
        raw_result = _pkg_back_camera_input(**kwargs)
    else:
        lang = st.session_state.get("lang", "zh")
        st.info(
            "尚未安裝 streamlit-back-camera-input，暫時使用內建相機。"
            if lang == "zh"
            else "背面カメラ拡張が未導入のため、標準カメラを使用します。"
        )
        raw_result = st.camera_input(label, key=f"{key}_fallback" if key else None)

    img_bytes = _normalize_image_bytes(raw_result)
    if not img_bytes:
        return None

    capture_id = hashlib.md5(img_bytes).hexdigest()
    buf = io.BytesIO(img_bytes)
    buf.seek(0)
    return buf, capture_id
