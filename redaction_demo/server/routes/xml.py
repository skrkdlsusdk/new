# server/routes/xml.py
from fastapi import APIRouter, UploadFile, File, Form, Response, HTTPException
from typing import Literal
import tempfile, os, urllib.parse

from ..xml.docx_redaction import redact_docx
from ..xml.pptx_redaction import redact_pptx
from ..xml.xlsx_redaction import redact_xlsx
from ..xml.hwpx_redaction import redact_hwpx

router = APIRouter()

_FMT_FUNC = {
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", redact_docx, ".docx"),
    "pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", redact_pptx, ".pptx"),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", redact_xlsx, ".xlsx"),
    "hwpx": ("application/haansoft-hwpx", redact_hwpx, ".hwpx"),
}

def _ascii_fallback(name: str) -> str:
    """HTTP 헤더는 ASCII만 허용 → 비ASCII는 '_'로 치환"""
    safe = []
    for ch in name:
        code = ord(ch)
        if 32 <= code < 127 and ch not in ['"', "\\"]:
            safe.append(ch)
        else:
            safe.append("_")
    out = "".join(safe)
    return out or "download"

def _download_headers(filename_utf8: str) -> dict:
    """
    RFC 5987 형식으로 안전한 파일명 헤더 생성
    - filename: ASCII fallback
    - filename*: UTF-8 percent-encoded
    """
    ascii_name = _ascii_fallback(filename_utf8)
    quoted = urllib.parse.quote(filename_utf8, safe="")  # UTF-8 → % 인코딩
    value = f"attachment; filename={ascii_name}; filename*=UTF-8''{quoted}"
    return {"Content-Disposition": value}

@router.post("/xml/{fmt}/apply", response_class=Response)
async def apply_xml_redaction(
    fmt: Literal["docx", "pptx", "xlsx", "hwpx"],
    file: UploadFile = File(...),
    mask: str = Form("*"),
):
    if fmt not in _FMT_FUNC:
        raise HTTPException(status_code=400, detail=f"Unsupported format: {fmt}")

    media_type, func, ext = _FMT_FUNC[fmt]

    # 업로드 이름
    orig_name = (file.filename or f"document{ext}")
    base_only = orig_name.rsplit(".", 1)[0] if "." in orig_name else orig_name
    download_name = f"{base_only}_redacted{ext}"

    with tempfile.TemporaryDirectory() as td:
        in_path = os.path.join(td, f"in{ext}")
        out_path = os.path.join(td, f"out{ext}")
        with open(in_path, "wb") as fobj:
            fobj.write(await file.read())

        try:
            func(in_path, out_path, (mask or "*"))
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"redaction failed: {e}")

        with open(out_path, "rb") as fobj:
            data = fobj.read()

    headers = _download_headers(download_name)
    return Response(content=data, media_type=media_type, headers=headers)
