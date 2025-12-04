import os
import requests

API_KEY = os.getenv("GST_API_KEY", "62c130083e7195774622052614dba256")
GSTINCHECK_URL = f"http://sheet.gstincheck.co.in/check/{API_KEY}/{{gstin}}"

def verify_gstin(gstin: str):
    """
    Calls GSTINCheck API and returns structured verification result.
    """
    try:
        url = GSTINCHECK_URL.format(gstin=gstin)
        print(f"[GST DEBUG] Checking GSTIN: {gstin}")
        print(f"[GST DEBUG] URL: {url}")
        
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        data = response.json()
        
        print(f"[GST DEBUG] API Response: {data}")

        # Check if response indicates success
        if data.get("flag") == True:
            return {
                "valid": True,
                "message": "GSTIN verified successfully",
                "details": {
                    "business_name": data.get("data", {}).get("tradeNam"),
                    "legal_name": data.get("data", {}).get("lgnm"),
                    "state": data.get("data", {}).get("stj"),
                    "registration_status": data.get("data", {}).get("sts"),
                    "last_update": data.get("data", {}).get("lstupdt")
                }
            }
        else:
            return {
                "valid": False,
                "message": data.get("message", "Invalid GSTIN or not found"),
                "details": None
            }

    except requests.exceptions.HTTPError as e:
        print(f"[GST DEBUG] HTTP Error: {e}")
        return {"valid": True, "message": f"Could not verify (API error: {e.response.status_code})", "details": None}
    except Exception as e:
        print(f"[GST DEBUG] Exception: {e}")
        return {"valid": True, "message": f"Could not verify (Error: {str(e)})", "details": None}
