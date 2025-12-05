from dotenv import load_dotenv
load_dotenv()
import os
import re
import json
import requests
from datetime import datetime
from collections import defaultdict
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
        gst_result = {"valid": None, "message": "GST number not found in receipt"}

    merged["gst_verification"] = gst_result
    merged["gst_number_extracted"] = gst_number

    # Add GST flags
    flags = []
    if gst_result.get("valid") == True:
        flags.append("VALID_GST")
    elif gst_result.get("valid") == False:
        flags.append("INVALID_GST")
    # If valid is None, don't add any GST flag (GST not present)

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
    
    # If duplicate found, don't store - return for admin approval
    if existing:
        return {
            "duplicate": True,
            "duplicate_of": existing.id,
            "status": "pending_review",
            "message": "Duplicate receipt detected. Requires admin approval.",
            "fraud_flags": flags,
            "result": merged,
            "pending_data": {
                "merchant": merchant_clean,
                "receipt_date": str(receipt_date),
                "total": total_value,
                "category": merged.get("category") or "",
                "payment_method": merged.get("payment_method") or "",
                "fraud_flags": ",".join(flags),
                "unique_key": unique_key,
                "gst_number": gst_number,
                "duplicate_of": existing.id
            }
        }
    
    # Not a duplicate - store directly
    new_receipt = Receipt(
        merchant=merchant_clean,
        receipt_date=receipt_date,
        total=total_value,
        category=merged.get("category") or "",
        payment_method=merged.get("payment_method") or "",
        fraud_flags=",".join(flags),
        unique_key=unique_key,
        gst_number=gst_number,
        is_duplicate=False,
        duplicate_of=None,
        status="Approved"
    )
    
    db.add(new_receipt)
    db.commit()
    db.refresh(new_receipt)
    
    return {
        "id": new_receipt.id,
        "duplicate": False,
        "status": "Approved",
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
    """Approve a duplicate receipt that's already in DB"""
    receipt = db.query(Receipt).filter(Receipt.id == id).first()
    if not receipt:
        return {"error": "Receipt not found"}
    
    receipt.status = "Approved"
    db.commit()
    return {"status": "success", "message": "Receipt approved"}


@app.post("/approve-pending")
def approve_pending_duplicate(pending_data: dict, db: Session = Depends(get_db)):
    """Approve and store a pending duplicate receipt"""
    try:
        # Parse date
        date_str = pending_data.get("receipt_date")
        receipt_date = None
        for fmt in ["%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y"]:
            try:
                receipt_date = datetime.strptime(date_str, fmt).date()
                break
            except:
                continue
        
        if not receipt_date:
            receipt_date = datetime.today().date()
        
        # Create new receipt with Pending Review status
        new_receipt = Receipt(
            merchant=pending_data.get("merchant"),
            receipt_date=receipt_date,
            total=pending_data.get("total"),
            category=pending_data.get("category", ""),
            payment_method=pending_data.get("payment_method", ""),
            fraud_flags=pending_data.get("fraud_flags", ""),
            unique_key=pending_data.get("unique_key"),
            gst_number=pending_data.get("gst_number"),
            is_duplicate=True,
            duplicate_of=pending_data.get("duplicate_of"),
            status="Pending Review"
        )
        
        db.add(new_receipt)
        db.commit()
        db.refresh(new_receipt)
        
        return {
            "status": "success",
            "message": "Duplicate receipt sent for admin review",
            "id": new_receipt.id
        }
    except Exception as e:
        return {"error": f"Failed to store receipt: {str(e)}"}


@app.post("/reject/{id}")
def reject_duplicate(id: int, db: Session = Depends(get_db)):
    """Reject a receipt as fraud"""
    receipt = db.query(Receipt).filter(Receipt.id == id).first()
    if not receipt:
        return {"error": "Receipt not found"}
    
    receipt.status = "Rejected - Fraud"
    db.commit()
    return {"status": "success", "message": "Receipt flagged as fraud"}


@app.post("/cancel-pending")
def cancel_pending_duplicate():
    """Cancel a pending duplicate receipt (don't store it)"""
    return {
        "status": "success",
        "message": "Duplicate receipt cancelled. Not stored in database."
    }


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


@app.get("/analytics/spending")
def get_spending_analytics(db: Session = Depends(get_db)):
    """Analyze spending patterns and get AI-powered insights"""
    
    receipts = db.query(Receipt).filter(Receipt.status == "Approved").all()
    
    if not receipts:
        return {"error": "No approved receipts found"}
    
    # Calculate category-wise spending
    category_spending = defaultdict(float)
    total_spending = 0.0
    
    for r in receipts:
        amount = float(r.total) if r.total else 0.0
        category = r.category or "Other"
        category_spending[category] += amount
        total_spending += amount
    
    # Sort by spending (highest first)
    sorted_categories = sorted(category_spending.items(), key=lambda x: x[1], reverse=True)
    
    # Prepare data for AI analysis
    spending_summary = "\n".join([
        f"- {cat}: ₹{amount:.2f} ({(amount/total_spending*100):.1f}%)"
        for cat, amount in sorted_categories
    ])
    
    # Call DeepSeek for insights
    prompt = f"""
You are a financial analyst. Analyze this company's spending data and provide actionable insights.

Total Spending: ₹{total_spending:.2f}
Number of Receipts: {len(receipts)}

Category-wise Breakdown:
{spending_summary}

Provide:
1. Top 3 categories where money is flowing most
2. Potential areas of overspending or concern
3. 3-5 specific cost-saving suggestions
4. Any spending patterns that need attention

Format your response as a JSON object with these keys:
- top_categories: array of top 3 spending categories with amounts
- concerns: array of potential issues or overspending areas
- suggestions: array of 3-5 actionable cost-saving recommendations
- insights: brief overall analysis (2-3 sentences)

Return only valid JSON.
"""

    deepseek_key = os.getenv('DEEPSEEK_API_KEY')
    deepseek_url = os.getenv('DEEPSEEK_URL')
    
    headers = {
        "Authorization": f"Bearer {deepseek_key}",
        "Content-Type": "application/json",
    }
    
    body = {
        "model": "deepseek-chat",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
        "max_tokens": 1000,
    }
    
    try:
        response = requests.post(deepseek_url, json=body, headers=headers, timeout=30)
        response.raise_for_status()
        result = response.json()
        ai_content = result["choices"][0]["message"]["content"]
        
        # Try to extract JSON from response
        ai_content = ai_content.strip()
        if ai_content.startswith("```json"):
            ai_content = ai_content[7:]
        if ai_content.startswith("```"):
            ai_content = ai_content[3:]
        if ai_content.endswith("```"):
            ai_content = ai_content[:-3]
        ai_content = ai_content.strip()
        
        # Parse AI response
        ai_insights = json.loads(ai_content)
    except requests.exceptions.RequestException as e:
        ai_insights = {
            "error": f"API request failed: {str(e)}",
            "top_categories": [{"category": cat, "amount": round(amt, 2)} for cat, amt in sorted_categories[:3]],
            "concerns": ["Unable to generate AI analysis - API error"],
            "suggestions": ["Review spending manually", "Check API configuration"],
            "insights": "AI analysis unavailable due to API error"
        }
    except json.JSONDecodeError as e:
        ai_insights = {
            "error": f"Failed to parse AI response: {str(e)}",
            "top_categories": [{"category": cat, "amount": round(amt, 2)} for cat, amt in sorted_categories[:3]],
            "concerns": ["Unable to parse AI response"],
            "suggestions": ["Review spending manually"],
            "insights": "AI analysis unavailable due to parsing error"
        }
    except Exception as e:
        ai_insights = {
            "error": f"Unexpected error: {str(e)}",
            "top_categories": [{"category": cat, "amount": round(amt, 2)} for cat, amt in sorted_categories[:3]],
            "concerns": [],
            "suggestions": [],
            "insights": "Unable to generate AI insights"
        }
    
    return {
        "total_spending": round(total_spending, 2),
        "receipt_count": len(receipts),
        "category_breakdown": [
            {
                "category": cat,
                "amount": round(amount, 2),
                "percentage": round((amount/total_spending*100), 1)
            }
            for cat, amount in sorted_categories
        ],
        "ai_insights": ai_insights
    }
 