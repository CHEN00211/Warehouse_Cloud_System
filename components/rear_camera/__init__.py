"""強制喚起手機後鏡頭即時預覽的 Streamlit 自訂元件（支援 iPhone Safari / Chrome / Android）。"""

from __future__ import annotations

import base64
import io
import json
import os
from typing import Optional, Tuple

import streamlit.components.v1 as components

_CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
_FRONTEND_DIR = os.path.join(_CURRENT_DIR, "frontend")

_rear_camera_component = components.declare_component(
    "rear_camera_input",
    path=_FRONTEND_DIR,
)


def rear_camera_input(
    label: str,
    hint: str = "",
    processing_text: str = "辨識中...",
    flip_label: str = "切換鏡頭",
    key: Optional[str] = None,
) -> Optional[Tuple[io.BytesIO, str]]:
    """
    渲染預設開啟後鏡頭（environment）的網頁內即時相機預覽元件。
    成功拍照並回傳時，回傳 `(BytesIO 影像檔, 唯一 capture_id)`；尚未拍照回傳 `None`。
    """
    result = _rear_camera_component(
        label=label,
        hint=hint,
        processing_text=processing_text,
        flip_label=flip_label,
        default=None,
        key=key,
    )
    if result is None:
        return None

    if isinstance(result, str):
        try:
            result = json.loads(result)
        except Exception:
            return None

    if not isinstance(result, dict):
        return None

    data_url = result.get("data_url")
    capture_id = str(result.get("capture_id", "")).strip()
    if not data_url or not capture_id or "," not in str(data_url):
        return None

    try:
        _, b64_payload = str(data_url).split(",", 1)
        raw_bytes = base64.b64decode(b64_payload)
        buf = io.BytesIO(raw_bytes)
        buf.seek(0)
        return buf, capture_id
    except Exception:
        return None

