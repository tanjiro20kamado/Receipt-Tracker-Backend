import hashlib
import re
from storage.memory_store import DUP_CHECK

def safe_to_string(val):
    if val is None:
        return ""
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, dict):
        # Try common deepseek formats
        if "value" in val:
            return str(val["value"])
        return ""
    return str(val)

def fraud_and_duplicate_checks(data, heur: dict, raw_text: str):
    flags = []

    amount_raw = safe_to_string(data.get("total"))
    amount_clean = re.sub(r"[^\d.]", "", amount_raw)
    # HIGH AMOUNT
    try:
        if amount_clean and float(amount_clean) > 10000:
            flags.append("high_amount")
    except:
        flags.append("amount_invalid")

    # DUPLICATE RECEIPT - Use multiple unique identifiers
    # Priority: receipt_number > time+items > merchant+date+amount
    receipt_number = heur.get("receipt_number")
    time = heur.get("time")
    
    if receipt_number:
        # If receipt number exists, use it as primary identifier
        key = f"{data.get('merchant')}|{receipt_number}"
    elif time:
        # If time exists, use merchant+date+time+amount (more specific)
        key = f"{data.get('merchant')}|{data.get('date')}|{time}|{amount_clean}"
    else:
        # Fallback: use a hash of the raw text (catches exact duplicates only)
        text_hash = hashlib.sha256(raw_text.encode()).hexdigest()[:16]
        key = f"{data.get('merchant')}|{data.get('date')}|{amount_clean}|{text_hash}"
    
    hashkey = hashlib.sha256(key.encode()).hexdigest()

    duplicate = hashkey in DUP_CHECK
    if duplicate:
        flags.append("duplicate")
    else:
        DUP_CHECK.add(hashkey)

    return {"flags": flags, "duplicate": duplicate}
