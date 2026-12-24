import re, httpx, time, pathlib, tempfile, gzip
import extraction_entreprises as X
f = X.PoliteFetcher(X.State(pathlib.Path(tempfile.mkdtemp()) / "s.sqlite"))
u = "https://www.welcometothejungle.com/robots.txt"
c = f._client_for(u)
print("UA", c.headers.get("user-agent"))
for u in (u, "https://www.welcometothejungle.com/sitemaps/index.xml.gz"):
    try:
        r = c.get(u)
        print(u, r.status_code, dict((k, v) for k, v in r.headers.items() if k.lower() in ("server", "content-type", "retry-after", "x-cache", "via", "x-amzn-waf-action", "cf-mitigated", "x-datadome", "location")), len(r.text), re.sub(r"\s+", " ", r.text[:600]) if "gz" not in u else "")
    except Exception as e:
        print(u, type(e).__name__, str(e)[:200])
    time.sleep(3)
