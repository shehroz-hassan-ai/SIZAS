import time
import email.utils
import requests
from google.auth.transport.requests import Request as GoogleRequest

# 1. Computer ki clock Google ke time se kitni alag hai
try:
    r = requests.head("https://www.google.com", timeout=10)
    google_time = email.utils.parsedate_to_datetime(r.headers["Date"]).timestamp()
    print("clock offset vs Google (seconds):", round(time.time() - google_time, 1))
except Exception as e:
    print("CLOCK CHECK FAIL:", type(e).__name__, str(e)[:200])

# 2. Google ki signing certificates wahi tareeqe se download karna jo google-auth karta hai
url = "https://www.googleapis.com/oauth2/v1/certs"
try:
    resp = GoogleRequest()(url, method="GET", timeout=10)
    print("certs fetch -> status:", resp.status, "| bytes:", len(resp.data))
except Exception as e:
    print("CERTS FETCH FAIL:", type(e).__name__, str(e)[:200])