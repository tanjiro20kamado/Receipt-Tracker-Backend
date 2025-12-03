from dotenv import load_dotenv
load_dotenv()
import os
from fastapi import FastAPI, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware

# Import from modules
from core.ocr import ocr_image_from_bytes, ocr_pdf_from_bytes
from core.heuristics import heuristic_extract
from core.deepseek import call_deepseek_for_structured
from core.fraud_checks import fraud_and_duplicate_checks
from gst_helper import verify_gstin   
from storage.memory_store import STORE


app = FastAPI(title="Receipt Tracker Backend")

# Allow FE local dev
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def root():
    return {"message": "Receipt Tracker Backend Running 🚀"}


@app.post("/process")
async def process_receipt(file: UploadFile = File(...)):
    """
    Accepts uploaded image/pdf, performs OCR + heuristics + DeepSeek parsing +
    fraud & duplicate checks, returns structured result.
    """
    content = await file.read()

    # ----- OCR -----
    if file.filename.lower().endswith(".pdf"):
        ocr_text = ocr_pdf_from_bytes(content)
    else:
        ocr_text = ocr_image_from_bytes(content)

    # ----- Quick Heuristics -----
    heur = heuristic_extract(ocr_text)

    # ----- AI Parsing (DeepSeek) -----
    try:
        deepseek_parsed = call_deepseek_for_structured(ocr_text)
    except Exception as e:
        deepseek_parsed = {
            "_error": "deepseek_call_failed",
            "message": str(e)
        }

    # ----- Merge AI + Heuristics -----
    merged = {
        "merchant": deepseek_parsed.get("merchant") or heur.get("merchant_heur"),
        "date": deepseek_parsed.get("date") or heur.get("date_heur"),
        "total": deepseek_parsed.get("total") or heur.get("amount_heur"),
        "category": deepseek_parsed.get("category") or "",
        "payment_method": deepseek_parsed.get("payment_method") or heur.get("card_last4"),
        "raw_text": ocr_text,
        "deepseek_raw": deepseek_parsed,
    }

    # ----- GST Verification (NEW) -----
    gst_number = heur.get("gst_number")

    if gst_number:
        gst_result = verify_gstin(gst_number)
    else:
        gst_result = {"valid": False, "message": "GST number not found in receipt"}

    merged["gst_verification"] = gst_result
    merged["gst_number_extracted"] = gst_number  # Show what was extracted

    # Add GST flags
    flags = []
    if gst_result.get("valid") == True:
        flags.append("VALID_GST")
    elif gst_result.get("valid") == False:
        flags.append("INVALID_GST")

    # ----- Fraud / Duplicate Checks -----
    checks = fraud_and_duplicate_checks(merged, heur, ocr_text)
    merged["fraud_flags"] = flags + checks["flags"]
    merged["duplicate"] = checks["duplicate"]

    # ----- Store in-memory -----
    rid = str(len(STORE) + 1)
    STORE.append({**merged, "id": rid})

    return {
        "id": rid,
        "result": merged
    }


@app.get("/receipts")
def get_all_receipts():
    return {"count": len(STORE), "data": STORE}


@app.delete("/clear")
def clear_all():
    STORE.clear()
    return {"message": "STORE cleared"}
