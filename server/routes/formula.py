"""
公式识别路由 — 手写公式图片 → LaTeX + PDF 预览
"""

import uuid
from pathlib import Path

from fastapi import APIRouter, UploadFile, File, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from server import TASKS_DIR as _ROOT  # WORK_DIR needs project root, not tasks/

router = APIRouter()

# 显式定位项目根，不依赖 TASKS_DIR 的父目录推断（弱耦合）
ROOT = Path(__file__).resolve().parent.parent.parent

MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MiB


class FormulaResult(BaseModel):
    status: str
    latex: str | None = None
    pdf_url: str | None = None
    message: str = ""


@router.post("/recognize", response_model=FormulaResult)
async def recognize_formula(file: UploadFile = File(...)):
    from server.services.formula_svc import recognize_formula as do_recognize, compile_formula

    upload_dir = ROOT / "cache" / "formula" / "upload"
    upload_dir.mkdir(parents=True, exist_ok=True)

    ext = Path(file.filename).suffix if file.filename else ".png"
    if ext.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(400, f"不支持的格式: {ext}（支持 png/jpg/webp）")

    img_path = upload_dir / f"{uuid.uuid4().hex}{ext.lower()}"
    size = 0
    with open(img_path, "wb") as f:
        while chunk := file.file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                f.close()
                img_path.unlink(missing_ok=True)
                raise HTTPException(413, "图片不能超过 20 MiB")
            f.write(chunk)

    latex, error = do_recognize(str(img_path))
    if error:
        return FormulaResult(status="error", message=error)
    if not latex:
        return FormulaResult(status="error", message="识别结果为空")

    comp = compile_formula(latex, ROOT)
    if comp["status"] != "ok":
        return FormulaResult(status="ok", latex=latex, message=f"编译失败:\n{comp.get('log', '')}")
    return FormulaResult(status="ok", latex=latex, pdf_url="/formula/pdf")


@router.get("/pdf")
async def get_formula_pdf():
    pdf = ROOT / "cache" / "formula" / "build" / "formula.pdf"
    if pdf.exists():
        return FileResponse(pdf, media_type="application/pdf")
    raise HTTPException(404, "PDF 未找到")
