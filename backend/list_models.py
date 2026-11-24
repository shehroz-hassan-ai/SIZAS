from google import genai
from app.core.config import get_settings
c = genai.Client(api_key=get_settings().gemini_api_key.strip())
for m in c.models.list():
    acts = getattr(m, "supported_actions", None) or []
    if "generateContent" in acts:
        print(m.name)
