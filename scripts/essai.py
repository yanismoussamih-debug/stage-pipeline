"""Essai : pourquoi les fiches Welcome to the Jungle ne sont pas lues, et le plan du site Workday répond-il ?"""
import re, sys, tempfile, pathlib
from datetime import timedelta
import extraction_entreprises as X
f = X.PoliteFetcher(X.State(pathlib.Path(tempfile.mkdtemp()) / "s.sqlite"), max_age=timedelta(hours=1))
W = "https://www.welcometothejungle.com/fr/companies/"
for u in (W + "macif/jobs/coordinateur-strategie-et-performance-f-h-stage-h-f_issy-les-moulineaux",
          W + "hello-tomorrow/jobs/deep-tech-innovation-consulting-intern_paris_HT_85L5zp7",
          W + "thales/jobs/stage-organisation-processus-et-pilotage-de-l-activite-de-conseil-h-f_meudon"):
    p = f.get(u)
    t = p.text or ""
    print("WTTJ", p.status, p.ok, p.describe(), len(t), "ld+json" in t, "JobPosting" in t, "__INITIAL" in t, "__NEXT" in t)
    print("   tête :", re.sub(r"\s+", " ", t[:300]))
    if p.ok:
        d = X.detail_from_page(p)
        print("   lu :", d["title"], d["location"], d["published"], len(d["text"] or ""), "|", X.extrait(d["text"] or "", 300))
        print("   début :", X.start_columns(d["title"] or "", d["text"] or "")["depart"])
for u in ("https://airliquidehr.wd3.myworkdayjobs.com/AirLiquideExternalCareer/siteMap.xml",
          "https://eiffage.wd3.myworkdayjobs.com/eiffage_careers/siteMap.xml"):
    ok = f.allowed(u)
    c = f._client_for(u)
    with f.turn(u):
        r = c.get(u)
    locs = re.findall(r"<loc>([^<]+)</loc>", r.text)
    print("WORKDAY", ok, r.status_code, r.headers.get("content-type"), len(r.text), len(locs), locs[:2])
