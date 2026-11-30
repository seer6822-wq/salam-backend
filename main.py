import os
import json
import socket
import time
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from typing import Optional
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="Salam Backend")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    question: str
    context: str = ""
    image_base64: Optional[str] = None
    mime_type: str = "image/jpeg"


def call_gemini(prompt: str, image_base64: Optional[str] = None, mime_type: str = "image/jpeg"):
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return "", "GEMINI_API_KEY is missing in Vercel Environment Variables."

    parts = [{"text": prompt}]
    if image_base64:
        clean_b64 = image_base64.split(",", 1)[1] if "," in image_base64 else image_base64
        parts.append({
            "inlineData": {
                "mimeType": mime_type,
                "data": clean_b64,
            }
        })

    payload = json.dumps({"contents": [{"parts": parts}]}).encode("utf-8")
    models = ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]
    last_error = ""

    for model in models:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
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
                candidates = data.get("candidates") or []
                if candidates:
                    resp_parts = candidates[0].get("content", {}).get("parts", [])
                    text = "".join(p.get("text", "") for p in resp_parts).strip()
                    if text:
                        return text, ""
                last_error = f"Empty response from {model}: {json.dumps(data)[:200]}"
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            last_error = f"Gemini HTTP {e.code} ({model}): {err_body[:300]}"
            if e.code in (401, 403):
                break
        except Exception as e:
            last_error = f"Server error ({model}): {str(e)}"

    return "", last_error


@app.get("/")
@app.get("/api/health")
def health():
    has_key = bool((os.environ.get("GEMINI_API_KEY") or "").strip())
    return {
        "status": "ok",
        "service": "salam-backend",
        "gemini_key_configured": has_key,
    }


@app.post("/api/chat")
def chat(req: ChatRequest):
    prompt = f"{req.question}\n\n{req.context}".strip() if req.context else req.question
    answer, error = call_gemini(prompt, req.image_base64, req.mime_type)
    return {"answer": answer, "error": error}


ALLOWED_PROXIES = [
    {
        "name": "سيرفر سلام الرسمي (فرنسا)",
        "host": "193.42.60.231",
        "port": 443,
        "country": "FR",
    }
]


def _check_one_proxy(item: dict):
    host = str(item.get("host") or "").strip()
    port = int(item.get("port") or 443)
    if not host:
        return None
    t0 = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=2.0):
            ms = int((time.monotonic() - t0) * 1000)
            return {**item, "host": host, "port": port, "rtt_ms": ms, "alive": True}
    except Exception:
        return None


@app.get("/api/check-proxies")
@app.post("/api/check-proxies")
def check_proxies(payload: Optional[dict] = None):
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [r for r in pool.map(_check_one_proxy, ALLOWED_PROXIES) if r is not None]
    results.sort(key=lambda x: x["rtt_ms"])
    return {"alive": results, "checked": len(ALLOWED_PROXIES)}
