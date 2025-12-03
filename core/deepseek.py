import os
import json
import re
import requests

DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
DEEPSEEK_URL = os.getenv("DEEPSEEK_URL")

def call_deepseek_for_structured(text: str):
    if not DEEPSEEK_API_KEY:
        return {"_error": "missing_api_key"}

    prompt = f"""
Extract receipt details from the text below and return ONLY a valid JSON object with these fields:
- merchant: business/restaurant name
- date: date in YYYY-MM-DD format
- total: total amount as a number
- category: one of [Food & Dining, Groceries, Transportation, Shopping, Entertainment, Healthcare, Utilities, Travel, Other]
- payment_method: payment type if mentioned (cash, card, UPI, etc.)

Analyze the items and merchant to determine the most appropriate category.

Text:
\"\"\"{text}\"\"\"

Return only the JSON object, no explanation.
"""

    body = {
        "model": "deepseek-chat",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.1,
        "max_tokens": 500,
    }

    headers = {
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
        "Content-Type": "application/json",
    }

    try:
        r = requests.post(DEEPSEEK_URL, json=body, headers=headers)
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"]
    except Exception as e:
        return {"_error": "deepseek_call_failed", "message": str(e)}

    try:
        return json.loads(content)
    except Exception:
        m = re.search(r"\{[\s\S]+\}", content)
        if m:
            try:
                return json.loads(m.group(0))
            except:
                pass
        
        return {"_error": "bad_json", "raw": content}
