import os
import io
import json
import re
import hashlib
from typing import Optional
from dotenv import load_dotenv
from fastapi import FastAPI, UploadFile, File, Query
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image
import pytesseract
from pdf2image import convert_from_bytes
import requests

# Load env
load_dotenv()
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
DEEPSEEK_URL = os.getenv("DEEPSEEK_URL", "https://api.deepseek.com/v1/chat/completions")

app = FastAPI(title="Expense Categorizer (OCR + DeepSeek)")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Simple in-memory stores for demo
STORE = {}         # id -> parsed result
DUP_CHECK = set()  # set of hashes for duplicate detection

# -------- OCR helpers --------
def ocr_image_from_bytes(img_bytes: bytes) -> str:
    img = Image.open(io.BytesIO(img_bytes))
    # Preprocess: convert to grayscale
    try:
        img = img.convert("L")
    except Exception:
        pass
    text = pytesseract.image_to_string(img)
    return text

def ocr_pdf_from_bytes(pdf_bytes: bytes) -> str:
    pages = convert_from_bytes(pdf_bytes)
    text_all = ""
    for p in pages:
        text_all += pytesseract.image_to_string(p) + "\n"
    return text_all

# -------- Heuristic extraction (fast fallback) --------
def heuristic_extract(text: str) -> dict:
    # amount: first currency-like number
    amount_match = re.search(r"\b(?:₹|\$|€)?\s*\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2})\b", text)
    date_match = re.search(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b", text)
    merchant = text.splitlines()[0].strip() if text.strip() else ""
    card_match = re.search(r"(VISA|MASTERCARD|MAESTRO|AMEX|DISCOVER)[^0-9]*([0-9]{2,4})", text, re.I)
    card_last4 = card_match.group(2) if card_match else ""
    return {
        "merchant_heur": merchant,
        "amount_heur": amount_match.group(0) if amount_match else "",
        "date_heur": date_match.group(0) if date_match else "",
        "card_last4": card_last4
    }

# -------- DeepSeek call --------
def call_deepseek_for_structured(text: str, timeout: int = 20) -> dict:
    """
    Sends prompt to DeepSeek and parses JSON. Expects the model to return a JSON object.
    """
    if not DEEPSEEK_API_KEY:
        raise RuntimeError("DEEPSEEK_API_KEY not configured in environment.")

    prompt = f"""
You are a precise extractor for expense receipts. Given OCR text from a receipt, extract the following fields and return valid JSON (ONLY JSON):

{{
  "merchant": string,
  "address": string (if available or empty),
  "date": string (ISO or human readable),
  "time": string (if available or empty),
  "subtotal": string or number,
  "tax": string or number,
  "total": string or number,
  "currency": string (e.g. USD, INR) or empty,
  "payment_method": string (e.g. VISA ending 1234) or empty,
  "category": string (one of: Food, Travel, Lodging, Fuel, Office Supplies, Entertainment, Misc),
  "fraud": "yes" or "no",
  "fraud_reason": string (explain why flagged or empty),
  "confidence": number (0-100)
}}

OCR TEXT:
\"\"\"{text}\"\"\"

Return strictly valid JSON. No additional commentary.
"""

    headers = {
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
        "Content-Type": "application/json"
    }
    body = {
        "model": "deepseek-chat",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 600,
        "temperature": 0.7
    }
    resp = requests.post(DEEPSEEK_URL, json=body, headers=headers, timeout=timeout)
    resp.raise_for_status()
    d = resp.json()
    # Navigate to the content text
    # DeepSeek response format: { choices: [{ message: { content: "..." } }] }
    content = d["choices"][0]["message"]["content"]
    # The model should return JSON. Try to parse JSON from content.
    try:
        parsed = json.loads(content)
        return parsed
    except Exception:
        # attempt to extract JSON block inside response
        m = re.search(r"(\{[\s\S]*\})", content)
        if m:
            try:
                return json.loads(m.group(1))
            except Exception as e:
                return {"_error": "deepseek_json_parse_error", "raw": content}
        else:
            return {"_error": "deepseek_no_json", "raw": content}

# -------- Fraud & duplicate checks --------
def fraud_and_duplicate_checks(parsed: dict, heur: dict, raw_text: str) -> dict:
    flags = []
    # total check
    total = parsed.get("total") or heur.get("amount_heur") or ""
    # normalize numeric
    amt_clean = None
    if total:
        amt_clean = re.sub(r"[^\d.]", "", str(total))
        try:
            if float(amt_clean) == 0.0:
                flags.append("zero_total")
        except:
            flags.append("amount_parse_error")
    else:
        flags.append("missing_total")

    # Duplicate detection: merchant+date+amount
    key = f"{parsed.get('merchant','') or heur.get('merchant_heur','')}|{parsed.get('date','') or heur.get('date_heur','')}|{amt_clean or ''}"
    digest = hashlib.sha256(key.encode()).hexdigest()
    duplicate = digest in DUP_CHECK
    if duplicate:
        flags.append("duplicate")
    else:
        DUP_CHECK.add(digest)

    # simple policy anomaly example: large amount
    try:
        if amt_clean and float(amt_clean) > 10000:  # threshold currency units
            flags.append("high_amount")
    except:
        pass

    return {"flags": flags, "duplicate": duplicate}

# -------- API endpoints --------

@app.post("/process")
async def process_receipt(file: UploadFile = File(...)):
    """
    Accepts uploaded image/pdf, returns OCR + DeepSeek parsed structured data + flags.
    """
    content = await file.read()
    # OCR
    if file.filename.lower().endswith(".pdf"):
        ocr_text = ocr_pdf_from_bytes(content)
    else:
        ocr_text = ocr_image_from_bytes(content)

    heur = heuristic_extract(ocr_text)
    deepseek_parsed = {}
    try:
        deepseek_parsed = call_deepseek_for_structured(ocr_text)
    except Exception as e:
        deepseek_parsed = {"_error": "deepseek_call_failed", "message": str(e)}

    # Merge heuristics and deepseek result (deepseek wins when present)
    merged = {
        "merchant": deepseek_parsed.get("merchant") or heur.get("merchant_heur"),
        "date": deepseek_parsed.get("date") or heur.get("date_heur"),
        "total": deepseek_parsed.get("total") or heur.get("amount_heur"),
        "category": deepseek_parsed.get("category") or "",
        "payment_method": deepseek_parsed.get("payment_method") or heur.get("card_last4"),
        "raw_text": ocr_text,
        "deepseek_raw": deepseek_parsed
    }

    checks = fraud_and_duplicate_checks(merged, heur, ocr_text)
    merged["fraud_flags"] = checks["flags"]
    merged["duplicate"] = checks["duplicate"]

    rid = str(len(STORE) + 1)
    STORE[rid] = merged
    return {"id": rid, "result": merged}

@app.get("/process-local")
async def process_local(path: str = Query(...)):
    """
    Developer helper: process a local file path (useful for the uploaded file in /mnt/data).
    Example: /process-local?path=/mnt/data/3fdfb304-80e2-432d-bb07-a0967754b9df.png
    """
    if not os.path.exists(path):
        return {"error": "file not found", "path": path}
    with open(path, "rb") as f:
        content = f.read()

    # reuse logic
    if path.lower().endswith(".pdf"):
        ocr_text = ocr_pdf_from_bytes(content)
    else:
        ocr_text = ocr_image_from_bytes(content)

    heur = heuristic_extract(ocr_text)
    deepseek_parsed = {}
    try:
        deepseek_parsed = call_deepseek_for_structured(ocr_text)
    except Exception as e:
        deepseek_parsed = {"_error": "deepseek_call_failed", "message": str(e)}

    merged = {
        "merchant": deepseek_parsed.get("merchant") or heur.get("merchant_heur"),
        "date": deepseek_parsed.get("date") or heur.get("date_heur"),
        "total": deepseek_parsed.get("total") or heur.get("amount_heur"),
        "category": deepseek_parsed.get("category") or "",
        "payment_method": deepseek_parsed.get("payment_method") or heur.get("card_last4"),
        "raw_text": ocr_text,
        "deepseek_raw": deepseek_parsed
    }
    checks = fraud_and_duplicate_checks(merged, heur, ocr_text)
    merged["fraud_flags"] = checks["flags"]
    merged["duplicate"] = checks["duplicate"]

    rid = str(len(STORE) + 1)
    STORE[rid] = merged
    return {"id": rid, "result": merged}

@app.get("/receipt/{rid}")
async def get_receipt(rid: str):
    if rid not in STORE:
        return {"error": "not found"}
    return {"id": rid, "result": STORE[rid]}

@app.post("/feedback")
async def feedback(payload: dict):
    # Append corrections to a file for later retraining
    with open("feedback_queue.jsonl", "a") as f:
        f.write(json.dumps(payload) + "\n")
    return {"status": "saved"}
