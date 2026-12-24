import re, httpx, time, pathlib, tempfile
import extraction_entreprises as X
f = X.PoliteFetcher(X.State(pathlib.Path(tempfile.mkdtemp()) / "s.sqlite"))
c = f._client_for("https://www.welcometothejungle.com/robots.txt")
W = "https://www.welcometothejungle.com/fr/companies/"
for u0 in ("https://www.welcometothejungle.com/robots.txt", W + "macif/jobs/coordinateur-strategie-et-performance-f-h-stage-h-f_issy-les-moulineaux"):
    u = u0
    for i in range(4):
        r = c.get(u, follow_redirects=False)
        print(i, u[:140], r.status_code, {k: v[:160] for k, v in r.headers.items() if k.lower() in ("server", "content-type", "location", "x-cache", "set-cookie", "x-amzn-waf-action", "vary", "retry-after")}, len(r.text))
        print("    ", re.sub(r"\s+", " ", r.text[:300]))
        time.sleep(3)
        if "location" not in r.headers:
            break
        u = str(httpx.URL(u).join(r.headers["location"]))
