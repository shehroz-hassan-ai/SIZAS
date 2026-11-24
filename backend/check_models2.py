import time
from google import genai
from google.genai import types
from app.core.config import get_settings

c = genai.Client(api_key=get_settings().gemini_api_key.strip())

tool = types.Tool(function_declarations=[types.FunctionDeclaration(
    name="list_files",
    description="List files in the project",
    parameters={"type": "object", "properties": {}},
)])

models = ["gemini-flash-latest", "gemini-3.5-flash", "gemini-3.6-flash",
          "gemini-3.7-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]

for m in models:
    t = time.time()
    try:
        r = c.models.generate_content(model=m, contents="Say OK")
        text_ok = "OK"
    except Exception as e:
        print(m, "-> TEXT FAIL:", str(e)[:70])
        continue
    try:
        r2 = c.models.generate_content(
            model=m,
            contents="List the project files using the tool.",
            config=types.GenerateContentConfig(tools=[tool]),
        )
        calls = [p.function_call.name for p in r2.candidates[0].content.parts if p.function_call]
        tool_ok = "TOOL OK" if calls else "no tool call"
    except Exception as e:
        tool_ok = "TOOL FAIL: " + str(e)[:50]
    print(m, "->", text_ok, "|", tool_ok, "|", round(time.time() - t, 1), "sec")
