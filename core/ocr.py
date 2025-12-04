import os
import base64
import requests

OCR_API_KEY = os.getenv("OCR_API_KEY", "K87899142388957")
OCR_SPACE_URL = "https://api.ocr.space/parse/image"

def ocr_image_from_bytes(img_bytes: bytes) -> str:
    """Extract text from image using OCR.space API"""
    try:
        encoded_image = base64.b64encode(img_bytes).decode('utf-8')
        
        payload = {
            "base64Image": f"data:image/png;base64,{encoded_image}",
            "language": "eng",
            "isOverlayRequired": False,
            "detectOrientation": True,
            "scale": True,
            "OCREngine": 2
        }
        
        headers = {"apikey": OCR_API_KEY}
        
        response = requests.post(OCR_SPACE_URL, data=payload, headers=headers)
        response.raise_for_status()
        
        result = response.json()
        
        if result.get("IsErroredOnProcessing") == False:
            parsed_results = result.get("ParsedResults", [])
            if parsed_results:
                return parsed_results[0].get("ParsedText", "")
        else:
            error_msg = result.get("ErrorMessage", ["Unknown error"])
            return f"[OCR_ERROR] {error_msg[0] if isinstance(error_msg, list) else error_msg}"
        
        return ""
    except Exception as e:
        return f"[OCR_ERROR] {str(e)}"

def ocr_pdf_from_bytes(pdf_bytes: bytes) -> str:
    """Extract text from PDF using OCR.space API (supports PDF directly)"""
    try:
        encoded_pdf = base64.b64encode(pdf_bytes).decode('utf-8')
        
        payload = {
            "base64Image": f"data:application/pdf;base64,{encoded_pdf}",
            "language": "eng",
            "isOverlayRequired": False,
            "detectOrientation": True,
            "scale": True,
            "OCREngine": 2,
            "filetype": "PDF"
        }
        
        headers = {"apikey": OCR_API_KEY}
        
        response = requests.post(OCR_SPACE_URL, data=payload, headers=headers)
        response.raise_for_status()
        
        result = response.json()
        
        if result.get("IsErroredOnProcessing") == False:
            parsed_results = result.get("ParsedResults", [])
            text = ""
            for page_result in parsed_results:
                text += page_result.get("ParsedText", "") + "\n"
            return text
        else:
            error_msg = result.get("ErrorMessage", ["Unknown error"])
            return f"[OCR_PDF_ERROR] {error_msg[0] if isinstance(error_msg, list) else error_msg}"
        
    except Exception as e:
        return f"[OCR_PDF_ERROR] {str(e)}"
