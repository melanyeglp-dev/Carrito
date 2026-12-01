import requests, time
for i in range(10):
    t = time.time()
    try: print(i, requests.get("http://10.254.231.236/cmd", params={"d": "S"}, timeout=5).text, f"{time.time()-t:.2f}s")
    except Exception as e: print(i, type(e).__name__, f"{time.time()-t:.2f}s")