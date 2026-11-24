import time
from google import genai
from google.genai import types
from app.core.config import get_settings

c = genai.Client(
    api_key=get_settings().gemini_api_key.strip(),
    http_options=types.HttpOptions(timeout=15000),
)

models = [
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.7-flash",
    "gemini-2.5-pro",
]

for m in models:
    t = time.time()
    try:
        c.models.generate_content(model=m, contents="Say OK")
        print(m, "-> OK", round(time.time() - t, 1), "sec", flush=True)
    except Exception as e:
        print(m, "-> FAIL:", str(e)[:60], flush=True)