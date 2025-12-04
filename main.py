from dotenv import load_dotenv
load_dotenv()
import re
from datetime import datetime
from fastapi import FastAPI, UploadFile, File, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

# Import from modules
from core.ocr import ocr_image_from_bytes, ocr_pdf_from_bytes
from core.heuristics import heuristic_extract
from core.deepseek import call_deepseek_for_structured
from gst_helper import verify_gstin

# Database imports
from database import SessionLocal, engine, Base
from models import Receipt

# Create database tables
Base.metadata.create_all(bind=engine)

app = FastAPI(title="Receipt Tracker Backend")

# Allow FE local dev
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Database dependency
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@app.get("/")
def root():
    return {"message": "Receipt Tracker Backend Running 🚀"}


@app.post("/process")
async def process_receipt(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """
    Accepts uploaded image/pdf, performs OCR + heuristics + DeepSeek parsing +
    GST verification + fraud & duplicate checks, saves to database.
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

    # ----- GST Verification -----
    gst_number = heur.get("gst_number")

    if gst_number:
        gst_result = verify_gstin(gst_number)
    else:
        gst_result = {"valid": False, "message": "GST number not found in receipt"}

    merged["gst_verification"] = gst_result
    merged["gst_number_extracted"] = gst_number

    # Add GST flags
    flags = []
    if gst_result.get("valid") == True:
        flags.append("VALID_GST")
    elif gst_result.get("valid") == False:
        flags.append("INVALID_GST")

    # ----- Fraud Checks -----
    amount_raw = merged.get("total") or ""
    if isinstance(amount_raw, (int, float)):
        amount_value = float(amount_raw)
    else:
        cleaned = re.sub(r"[^\d.]", "", str(amount_raw))
        try:
            amount_value = float(cleaned)
        except:
            amount_value = 0.0
    
    # Check for high amount
    if amount_value > 10000:
        flags.append("high_amount")
    
    merged["fraud_flags"] = flags

    # ----- Save to Database -----
    # Normalize merchant
    merchant_clean = re.sub(r"\s+", " ", (merged.get("merchant") or "").strip()).lower()
    
    # Normalize total
    total_raw = merged.get("total") or ""
    if isinstance(total_raw, (int, float)):
        total_value = round(float(total_raw), 2)
    else:
        cleaned = re.sub(r"[^\d.]", "", str(total_raw))
        try:
            total_value = round(float(cleaned), 2)
        except:
            total_value = 0.00
    
    # Normalize date
    date_raw = (merged.get("date") or "").strip()
    receipt_date = None
    for fmt in ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y"]:
        try:
            receipt_date = datetime.strptime(date_raw, fmt).date()
            break
        except:
            continue
    
    if not receipt_date:
        receipt_date = datetime.today().date()
    
    # Build unique key
    receipt_number = heur.get("receipt_number")
    time = heur.get("time")
    
    if receipt_number:
        unique_key = f"{merchant_clean}|{receipt_number}"
    elif time:
        unique_key = f"{merchant_clean}|{receipt_date}|{time}|{total_value}"
    else:
        unique_key = f"{merchant_clean}|{receipt_date}|{total_value}"
    
    # Check for existing duplicate in database
    existing = db.query(Receipt).filter_by(unique_key=unique_key).first()
    
    # Create new record
    new_receipt = Receipt(
        merchant=merchant_clean,
        receipt_date=receipt_date,
        total=total_value,
        category=merged.get("category") or "",
        payment_method=merged.get("payment_method") or "",
        fraud_flags=",".join(flags),
        unique_key=unique_key,
        gst_number=gst_number,
        is_duplicate=bool(existing),
        duplicate_of=existing.id if existing else None,
        status="Pending Review" if existing else "Approved"
    )
    
    db.add(new_receipt)
    db.commit()
    db.refresh(new_receipt)
    
    return {
        "id": new_receipt.id,
        "duplicate": bool(existing),
        "duplicate_of": existing.id if existing else None,
        "status": new_receipt.status,
        "fraud_flags": flags,
        "result": merged
    }



@app.get("/receipts")
def get_all_receipts(db: Session = Depends(get_db)):
    """Get all receipts from database"""
    receipts = db.query(Receipt).all()
    return {
        "count": len(receipts),
        "data": [
            {
                "id": r.id,
                "merchant": r.merchant,
                "date": str(r.receipt_date),
                "total": r.total,
                "category": r.category,
                "payment_method": r.payment_method,
                "fraud_flags": r.fraud_flags.split(",") if r.fraud_flags else [],
                "gst_number": r.gst_number,
                "is_duplicate": bool(r.is_duplicate),
                "duplicate_of": r.duplicate_of,
                "status": r.status
            }
            for r in receipts
        ]
    }





@app.get("/duplicate-pair/{id}")
def get_duplicate_pair(id: int, db: Session = Depends(get_db)):
    """View duplicate receipt alongside its original"""
    dup = db.query(Receipt).filter(Receipt.id == id).first()
    if not dup:
        return {"error": "Receipt not found"}
    
    if not dup.is_duplicate:
        return {"error": "This receipt is not marked as duplicate"}
    
    original = db.query(Receipt).filter(Receipt.id == dup.duplicate_of).first()
    if not original:
        return {"error": "Original receipt not found"}
    
    return {
        "duplicate": {
            "id": dup.id,
            "merchant": dup.merchant,
            "date": str(dup.receipt_date),
            "total": dup.total,
            "category": dup.category,
            "payment_method": dup.payment_method,
            "fraud_flags": dup.fraud_flags.split(",") if dup.fraud_flags else [],
            "gst_number": dup.gst_number,
            "status": dup.status
            
        },
        "original": {
            "id": original.id,
            "merchant": original.merchant,
            "date": str(original.receipt_date),
            "total": original.total,
            "category": original.category,
            "payment_method": original.payment_method,
            "fraud_flags": original.fraud_flags.split(",") if original.fraud_flags else [],
            "gst_number": original.gst_number,
            "status": original.status
            
        }
    }


@app.post("/approve/{id}")
def approve_duplicate(id: int, db: Session = Depends(get_db)):
    """Approve a duplicate receipt"""
    receipt = db.query(Receipt).filter(Receipt.id == id).first()
    if not receipt:
        return {"error": "Receipt not found"}
    
    receipt.status = "Approved"
    db.commit()
    return {"status": "success", "message": "Receipt approved"}


@app.post("/reject/{id}")
def reject_duplicate(id: int, db: Session = Depends(get_db)):
    """Reject a receipt as fraud"""
    receipt = db.query(Receipt).filter(Receipt.id == id).first()
    if not receipt:
        return {"error": "Receipt not found"}
    
    receipt.status = "Rejected - Fraud"
    db.commit()
    return {"status": "success", "message": "Receipt flagged as fraud"}


@app.delete("/clear")
def clear_all(db: Session = Depends(get_db)):
    """Clear all data"""
    db.query(Receipt).delete()
    db.commit()
    return {"message": "All data cleared"}
@app.get("/receipt/{id}")
def get_receipt(id: int, db: Session = Depends(get_db)):
    r = db.query(Receipt).filter(Receipt.id == id).first()
    if not r:
        return {"error": "Receipt not found"}

    return {
        "result": {
            "id": r.id,
            "merchant": r.merchant,
            "date": str(r.receipt_date),
            "total": r.total,
            "category": r.category,
            "payment_method": r.payment_method,
            "fraud_flags": r.fraud_flags.split(",") if r.fraud_flags else [],
            "gst_number": r.gst_number,
            "status": r.status
        }
    }


@app.get("/receipts/all")
def get_all_receipts_complete(db: Session = Depends(get_db)):
    """Fetch all receipts with complete schema fields"""
    receipts = db.query(Receipt).all()
    
    return {
        "count": len(receipts),
        "data": [
            {
                "id": r.id,
                "merchant": r.merchant,
                "receipt_date": str(r.receipt_date) if r.receipt_date else None,
                "total": float(r.total) if r.total else 0.0,
                "category": r.category,
                "payment_method": r.payment_method,
                "is_duplicate": bool(r.is_duplicate),
                "fraud_flags": r.fraud_flags.split(",") if r.fraud_flags else [],
                "unique_key": r.unique_key,
                "duplicate_of": r.duplicate_of,
                "status": r.status,
                "admin_comment": r.admin_comment,
                "gst_number": r.gst_number
            }
            for r in receipts
        ]
    }
 