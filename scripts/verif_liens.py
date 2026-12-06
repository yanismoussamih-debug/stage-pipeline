"""Revérifie qu'une liste d'offres est toujours en ligne, une page à la fois, avec les mêmes règles que le robot :
User-Agent honnête, robots.txt respecté, au plus 1 requête/s par domaine (2 s sur Workday), aucun contournement.
LinkedIn n'est jamais ouvert. Aucun cache : chaque page est relue le jour même.

Entrée : variable LISTE = JSON [{"id":…, "url":…, "titre":…}], compressé gzip puis base64 (bouton du workflow verif).
Sortie : out/verif.json (artefact du workflow, gardé 1 jour) et sa copie compressée dans le journal (dépôt privé).
"""

from __future__ import annotations

import base64
import gzip
import json
import os
import re
import sys
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.fetch import Fetcher, domain_key  # noqa: E402
from pipeline.state import State  # noqa: E402

SLOW = {"myworkdayjobs.com": 2.0, "myworkdaysite.com": 2.0}

FERMEE = [
    "n'est plus disponible", "n est plus disponible", "plus disponible", "no longer available",
    "no longer accepting applications", "not accepting applications", "this job has expired", "job has expired",
    "offre expiree", "offre a expire", "annonce expiree", "cette offre n'est plus", "cette annonce n'est plus",
    "position has been filled", "poste a ete pourvu", "offre pourvue", "vacancy has now expired",
    "this position is no longer", "this job is closed", "job posting is no longer", "posting has been closed",
    "l'offre que vous recherchez", "l'offre n'existe plus", "offre introuvable", "job not found",
    "the job you are looking for", "this requisition is no longer", "candidatures closes", "candidatures cloturees",
    "applications are closed", "page introuvable", "page not found", "cette page n'existe pas",
]
MOIS = r"(janv\w*|fevr\w*|mars|avr\w*|mai|juin|juil\w*|aout|sept\w*|oct\w*|nov\w*|dec\w*|jan\w*|feb\w*|march|apr\w*|may|june|july|aug\w*|sep\w*)"
DEBUT = re.compile(r"\b(?:date de debut|debut du stage|debut|start date|starting date|starting|a partir de|des le)\b"
                   r"\W{0,6}(?:[a-z]+\W+){0,4}?" + r"(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|(?:\d{1,2}\s+)?" + MOIS + r"\s*(?:\d{4})?)")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = s.replace("’", "'")
    return re.sub(r"\s+", " ", s)


def visible_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript)\b(?![^>]*ld\+json)[^>]*>.*?</\1>", " ", html)
    return re.sub(r"(?s)<[^>]+>", " ", html)


def json_ld(html: str) -> dict | None:
    for m in re.finditer(r'(?is)<script[^>]*application/ld\+json[^>]*>(.*?)</script>', html):
        try:
            data = json.loads(m.group(1).strip())
        except ValueError:
            continue
        for d in (data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []):
            if isinstance(d, dict) and str(d.get("@type", "")).lower() == "jobposting":
                return d
    return None


class VerifFetcher(Fetcher):
    @contextmanager
    def turn(self, url: str):
        key = domain_key(url)
        with self._guard:
            lock = self._domain_locks[key]
        with lock:
            gap = max(self.min_interval, SLOW.get(key, 0.0))
            wait = self._last_hit.get(key, 0.0) + gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                yield
            finally:
                self._last_hit[key] = time.monotonic()


def title_match(titre: str, text: str) -> float:
    mots = [w for w in re.findall(r"[a-z0-9&]{3,}", norm(titre)) if w not in {"stage", "stagiaire", "intern", "internship", "h/f", "f/h"}]
    if not mots:
        return 1.0
    return sum(w in text for w in mots) / len(mots)


def debut_de(text: str) -> str:
    m = DEBUT.search(text)
    return m.group(0)[:60].strip() if m else ""


def check_workday(f: Fetcher, o: dict) -> dict:
    parts = urlsplit(o["url"])
    segs = parts.path.strip("/").split("/")
    if segs and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", segs[0]):  # /fr-FR/site/job/…
        segs = segs[1:]
    if len(segs) < 3 or "job" not in segs:
        return check_page(f, o)
    i = segs.index("job")
    site = segs[i - 1]
    tenant = parts.netloc.split(".")[0]
    if parts.netloc.endswith("myworkdaysite.com") and i >= 2 and segs[0] == "recruiting":
        tenant = segs[1]
    rest = "/" + "/".join(segs[i:])
    api = f"https://{parts.netloc}/wday/cxs/{tenant}/{site}{rest}"
    page = f.get(api)
    if page.status in (404, 410):
        return {"statut": "fermée", "preuve": f"Workday : offre retirée (HTTP {page.status})"}
    if not page.ok:
        return {"statut": "non lisible", "preuve": "Workday : " + page.describe()}
    try:
        info = json.loads(page.text).get("jobPostingInfo") or {}
    except ValueError:
        info = {}
    if not info:
        return {"statut": "fermée", "preuve": "Workday : plus de fiche pour cette offre"}
    txt = norm(visible_text(info.get("jobDescription", "")))
    out = {"statut": "en ligne", "preuve": "Workday : fiche présente", "publiee": info.get("postedOn", ""),
           "debut": info.get("startDate", "") or debut_de(txt), "titre_lu": info.get("title", "")}
    if info.get("canApply") is False:
        out.update(statut="fermée", preuve="Workday : candidatures fermées")
    return out


def check_page(f: Fetcher, o: dict) -> dict:
    page = f.get(o["url"])
    if page.status in (404, 410):
        return {"statut": "fermée", "preuve": f"page retirée (HTTP {page.status})"}
    if not page.ok:
        return {"statut": "non lisible", "preuve": page.describe()}
    html = page.text
    ld = json_ld(html)
    text = norm(visible_text(html))
    out = {"debut": debut_de(text)}
    if ld:
        out["titre_lu"] = str(ld.get("title", ""))[:150]
        out["publiee"] = str(ld.get("datePosted", ""))[:10]
        vt = str(ld.get("validThrough", ""))[:10]
        if vt:
            out["valable_jusqu"] = vt
            try:
                if datetime.strptime(vt, "%Y-%m-%d").date() < date.today():
                    return {**out, "statut": "fermée", "preuve": f"date limite dépassée ({vt})"}
            except ValueError:
                pass
    head = text[:200000]
    for marker in FERMEE:
        if norm(marker) in head:
            return {**out, "statut": "fermée", "preuve": f"la page indique « {marker} »"}
    final = urlsplit(page.final_url)
    asked = urlsplit(o["url"])
    last = asked.path.rstrip("/").split("/")[-1]
    if final.path.rstrip("/") != asked.path.rstrip("/") and last and last not in page.final_url:
        return {**out, "statut": "fermée", "preuve": "redirigée vers une autre page (offre retirée)"}
    score = title_match(o.get("titre", ""), text)
    if ld or score >= 0.5:
        return {**out, "statut": "en ligne", "preuve": "page de l'offre lue" + (" (fiche JobPosting)" if ld else "")}
    return {**out, "statut": "incertaine", "preuve": "page lue mais l'intitulé n'y figure pas"}


def check(f: Fetcher, o: dict) -> dict:
    host = (urlsplit(o["url"]).hostname or "").lower()
    if not o.get("url"):
        res = {"statut": "sans lien", "preuve": ""}
    elif "linkedin." in host:
        res = {"statut": "linkedin", "preuve": "LinkedIn jamais ouvert"}
    elif "myworkdayjobs.com" in host or "myworkdaysite.com" in host:
        res = check_workday(f, o)
    else:
        res = check_page(f, o)
    return {"id": o["id"], **res}


def main() -> None:
    raw = os.environ.get("LISTE", "").strip()
    offres = json.loads(gzip.decompress(base64.b64decode(raw)))
    f = VerifFetcher(State(Path("/tmp/verif.sqlite")), refresh=True, timeout=25.0)
    t0 = time.monotonic()
    try:
        with ThreadPoolExecutor(max_workers=24) as pool:
            results = list(pool.map(lambda o: _safe(f, o), offres))
    finally:
        f.close()
    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    (out / "verif.json").write_text(json.dumps(results, ensure_ascii=False, indent=0), encoding="utf-8")
    # dépôt privé : le résultat est aussi recopié dans le journal, compressé (les artefacts ne sont pas lisibles partout)
    blob = base64.b64encode(gzip.compress(json.dumps(results, ensure_ascii=False).encode())).decode()
    print("RESULTAT-DEBUT")
    for i in range(0, len(blob), 4000):
        print(blob[i:i + 4000])
    print("RESULTAT-FIN", flush=True)
    c = Counter(r["statut"] for r in results)
    print(f"{len(results)} offres revérifiées en {time.monotonic() - t0:.0f} s : "
          + ", ".join(f"{k} {v}" for k, v in c.most_common()), flush=True)


def _safe(f: Fetcher, o: dict) -> dict:
    try:
        return check(f, o)
    except Exception as exc:  # une page bizarre ne doit pas arrêter les autres
        return {"id": o["id"], "statut": "non lisible", "preuve": f"erreur {type(exc).__name__}"}


if __name__ == "__main__":
    main()
