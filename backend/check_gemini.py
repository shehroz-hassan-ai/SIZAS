from google import genai
from app.core.config import get_settings

s = get_settings()
key = s.gemini_api_key.strip()
print("key length:", len(key), "| starts with:", key[:3])
print("generation model:", s.gemini_model)
print("embedding model:", s.gemini_embedding_model)
client = genai.Client(api_key=key)

try:
    r = client.models.generate_content(
        model=s.gemini_model,
        contents="Reply with exactly: SIZAS GEMINI CONNECTION SUCCESS",
    )
    print("GENERATE -> OK:", r.text)
except Exception as e:
    print("GENERATE -> FAIL:", type(e).__name__, str(e)[:300])

try:
    e = client.models.embed_content(
        model=s.gemini_embedding_model,
        contents="hello",
        config={"output_dimensionality": 768},
    )
    print("EMBED -> OK, vector length:", len(e.embeddings[0].values))
except Exception as ex:
    print("EMBED -> FAIL:", type(ex).__name__, str(ex)[:300])
