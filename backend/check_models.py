from google import genai
from app.core.config import get_settings
c = genai.Client(api_key=get_settings().gemini_api_key.strip())
for m in ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-3.8-flash"]:
    try:
        r = c.models.generate_content(model=m, contents="Say OK")
        print(m, "-> OK:", r.text.strip()[:40])
    except Exception as e:
        print(m, "-> FAIL:", str(e)[:90])
