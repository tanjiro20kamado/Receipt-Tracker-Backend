import re

def heuristic_extract(text: str) -> dict:
    amount = re.search(r"\b(?:₹|\$|€)?\s*\d+(?:[.,]\d+)?\b", text)
    date = re.search(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b", text)
    merchant = text.split("\n")[0].strip() if text else ""

    card = re.search(r"(VISA|MASTERCARD|AMEX).*?(\d{4})", text, re.I)
    card_last4 = card.group(2) if card else ""

    # Extract GST number (15 characters: 2 digits + 10 alphanumeric + 1 letter + 1 digit + 1 alphanumeric)
    # More flexible pattern to handle OCR errors
    gst = re.search(r"GSTIN?\s*:?\s*([0-9]{2}[A-Z0-9]{13})", text, re.I)
    gst_number = gst.group(1).upper() if gst else None

    # Extract receipt/bill number
    receipt_no = re.search(r"(?:Receipt|Bill|Invoice)\s*(?:No|#|Number)?\s*:?\s*([A-Z0-9]+)", text, re.I)
    receipt_number = receipt_no.group(1) if receipt_no else None

    # Extract time
    time_match = re.search(r"\b(\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?)\b", text, re.I)
    time = time_match.group(1) if time_match else None

    return {
        "merchant_heur": merchant,
        "amount_heur": amount.group(0) if amount else "",
        "date_heur": date.group(0) if date else "",
        "card_last4": card_last4,
        "gst_number": gst_number,
        "receipt_number": receipt_number,
        "time": time,
    }
