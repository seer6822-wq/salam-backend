import io
import os
import json
import base64
import urllib.request
import urllib.error
import fitz  # PyMuPDF
from fastapi import FastAPI, File, Form, UploadFile, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel
from docx import Document
from docx.shared import Pt, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

app = FastAPI(title="Salam Academic Platform Backend")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class ChatRequest(BaseModel):
    question: str
    context: str


def set_paragraph_rtl(paragraph, is_rtl: bool):
    pPr = paragraph._p.get_or_add_pPr()
    bidi = OxmlElement("w:bidi")
    bidi.set(qn("w:val"), "1" if is_rtl else "0")
    pPr.append(bidi)
    paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT if is_rtl else WD_ALIGN_PARAGRAPH.LEFT


def ai_generate(prompt: str, image_bytes: bytes = None) -> str:
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise ValueError("GEMINI_API_KEY is missing on server.")

    parts = [{"text": prompt}]
    if image_bytes:
        parts.append({
            "inline_data": {
                "mime_type": "image/png",
                "data": base64.b64encode(image_bytes).decode("utf-8"),
            }
        })

    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    payload = json.dumps({"contents": [{"parts": parts}]}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data["candidates"][0]["content"]["parts"][0]["text"]
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Gemini HTTP {e.code}: {err_body[:200]}")


@app.post("/api/convert")
async def convert_pdf(
    file: UploadFile = File(...),
    route: str = Form("en2en"),
    domain: str = Form("engineering"),
):
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files supported.")

    pdf_doc = fitz.open(stream=await file.read(), filetype="pdf")
    word_doc = Document()
    is_rtl = route in ("en2ar", "ar2ar")

    for idx, page in enumerate(pdf_doc, start=1):
        text = page.get_text("text").strip()
        if not text:
            try:
                pix = page.get_pixmap(dpi=150)
                text = ai_generate(f"Extract all text accurately from this scanned page ({domain}).", pix.tobytes("png"))
            except Exception:
                pass

        if route in ("en2ar", "ar2en") and text:
            target = "Arabic" if route == "en2ar" else "English"
            try:
                text = ai_generate(f"Translate this {domain} academic page to {target}. Keep code/equations intact:\n\n{text}") or text
            except Exception:
                pass

        for para_text in [p for p in text.split("\n\n") if p.strip()]:
            p = word_doc.add_paragraph(para_text)
            set_paragraph_rtl(p, is_rtl)
            for run in p.runs:
                run.font.name = "Arial" if is_rtl else "Times New Roman"
                run.font.size = Pt(12)

        try:
            for tab in page.find_tables():
                rows = tab.extract()
                if rows:
                    w_table = word_doc.add_table(rows=len(rows), cols=len(rows[0]))
                    w_table.style = "Table Grid"
                    for r_i, row in enumerate(rows):
                        for c_i, cell_val in enumerate(row):
                            w_table.cell(r_i, c_i).text = str(cell_val or "")
        except Exception:
            pass

        for img_info in page.get_images(full=True):
            try:
                base_img = pdf_doc.extract_image(img_info[0])
                word_doc.add_picture(io.BytesIO(base_img["image"]), width=Inches(5.0))
            except Exception:
                pass

        if idx < len(pdf_doc):
            word_doc.add_page_break()

    out = io.BytesIO()
    word_doc.save(out)
    out.seek(0)
    return StreamingResponse(
        out,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename=converted_{route}.docx"},
    )


@app.post("/api/chat")
async def chat_pdf(req: ChatRequest):
    try:
        ans = ai_generate(f"{req.question}\n\nText:\n{req.context}")
        return JSONResponse({"answer": ans})
    except Exception as e:
        return JSONResponse({"answer": "", "error": str(e)}, status_code=200)
