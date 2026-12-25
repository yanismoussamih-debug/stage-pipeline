"""Welcome to the Jungle par son plan du site, publié pour les robots.

robots.txt de WTTJ (vérifié le 06/12/2026) : seules les adresses avec « ? » (recherche) sont interdites ; les pages
/fr/companies/<entreprise>/jobs/<offre> sont autorisées, et le fichier annonce le plan du site
https://www.welcometothejungle.com/sitemaps/index.xml.gz (job-listings.0 … job-listings.N, avec <lastmod>).

Le robot lit ce plan (une dizaine de fichiers), garde les offres dont l'adresse dit stage + Île-de-France + rôle du
périmètre (lexique), mises à jour depuis moins de 45 jours, puis ouvre leurs pages comme les autres offres (cache de
14 jours). Ni moteur de recherche, ni API cachée, ni contournement : si le site refuse le robot, rien n'est forcé.
"""

from __future__ import annotations

import gzip
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import lexique as LX
from pipeline import zones as Z

INDEX = "https://www.welcometothejungle.com/sitemaps/index.xml.gz"
SOURCE = "Welcome to the Jungle"
MAX_AGE_DAYS = 45
LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>(?:\s*<lastmod>\s*([^<\s]+)\s*</lastmod>)?")
JOB = re.compile(r"^https://www\.welcometothejungle\.com/(fr|en)/companies/([^/]+)/jobs/([^/?#]+)$")
IDF = re.compile(
    r"\b(paris|ile de france|la defense|puteaux|courbevoie|neuilly|levallois|boulogne|issy|nanterre|saint denis"
    r"|montrouge|velizy|rueil|clichy|massy|guyancourt|suresnes|pantin|ivry|saint ouen|charenton|malakoff|arcueil"
    r"|chatillon|meudon|gennevilliers|colombes|bagneux|roissy|saclay|versailles|saint cloud|vincennes|montreuil"
    r"|aubervilliers|cergy|evry|noisy|creteil|antony|sevres|garenne|maisons alfort|bezons|rungis|orsay|palaiseau"
    r"|paris \d+\w*|paris \d+e?me|levallois perret|boulogne billancourt|issy les moulineaux|rueil malmaison)\b")


@dataclass
class Found:
    note: str
    offers: list[dict] = field(default_factory=list)  # {url, lang, company_slug, title, city, lastmod}
    ecartes: list[str] = field(default_factory=list)  # intitulés de stages dont aucun mot n'est connu du lexique


WHY = {"motif": ""}  # raison du dernier échec, écrite dans le journal


def download_gz(fetcher, url: str, pauses: tuple[int, ...] = (20, 60)) -> bytes | None:
    """Fichier .gz du plan du site : robots.txt et 1 requête/s par domaine respectés (verrou du Fetcher). Panne ou
    « ralentissez » : deux nouveaux essais espacés. Un refus net (401, 403, 404) n'est pas réessayé."""
    if not fetcher.allowed(url):
        origin = "/".join(url.split("/")[:3])
        WHY["motif"] = ("robots.txt injoignable, aucune copie récente" if origin in fetcher.robots_unreachable
                        else "interdit par robots.txt")
        return None
    client = fetcher._client_for(url)
    resp = None
    for pause in (*pauses, None):
        with fetcher.turn(url):
            fetcher.network_requests += 1
            try:
                resp = client.get(url)
                WHY["motif"] = f"HTTP {resp.status_code}"
            except Exception as exc:  # noqa: BLE001 — réseau : nouvel essai, puis on s'arrête sur ce fichier
                resp = None
                WHY["motif"] = f"erreur réseau ({type(exc).__name__})"
        if (resp is not None and resp.status_code not in (429, 500, 502, 503, 504)) or pause is None:
            break
        time.sleep(pause)
    if resp is None or resp.status_code != 200:
        return None
    data = resp.content
    try:
        return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data
    except OSError:
        return None


def split_slug(slug: str) -> tuple[str, str]:
    """« stage-analyste-strategie-h-f_paris_AMF_xyz » -> (« stage analyste strategie h f », « paris »)."""
    parts = slug.split("_")
    title = parts[0].replace("-", " ")
    city = parts[1].replace("-", " ") if len(parts) > 1 else ""
    return title, city


def collect(fetcher, today: date | None = None) -> Found:
    today = today or date.today()
    raw = download_gz(fetcher, INDEX)
    if raw is None:
        return Found(f"plan du site WTTJ illisible ({WHY['motif'] or 'refusé ou injoignable'}) : non contourné")
    text = raw.decode("utf-8", "ignore")
    maps = [u for u, _ in LOC.findall(text) if "job-listings" in u]
    if not maps:
        return Found("plan du site WTTJ sans fichier d'offres")
    seen, out, total, unread, ecartes = set(), [], 0, 0, []
    oldest = today - timedelta(days=MAX_AGE_DAYS)
    for m in maps:
        body = download_gz(fetcher, m)
        if body is None:
            unread += 1
            continue
        for url, lastmod in LOC.findall(body.decode("utf-8", "ignore")):
            total += 1
            j = JOB.match(url)
            if not j:
                continue
            lang, company, slug = j.groups()
            title, city = split_slug(slug)
            idf = bool(IDF.search(LX.norm(city)))
            if not idf and not Z.zone(city):
                continue
            try:
                if lastmod and datetime.fromisoformat(lastmod.replace("Z", "+00:00")).date() < oldest:
                    continue
            except ValueError:
                pass
            if not LX.is_stage(title):
                continue
            role, why = LX.role(title, "", [company.replace("-", " ")])
            if role not in ("Cœur", "Adjacent"):
                if why.startswith("rôle hors") and lang == "fr":
                    ecartes.append(f"{title} | {company} | {city}")
                continue
            if not idf and LX.finance_seule(title):
                continue
            key = (company, slug)
            if key in seen:  # même offre en /fr et /en
                continue
            seen.add(key)
            if lang == "en":
                url = url.replace("/en/companies/", "/fr/companies/", 1)
            out.append({"url": url, "company_slug": company, "title": title, "city": city, "lastmod": lastmod})
    note = (f"plan du site WTTJ : {len(maps) - unread}/{len(maps)} fichiers lus, {total} offres, "
            f"{len(out)} stages du périmètre en Île-de-France et dans les autres zones "
            f"(mis à jour depuis moins de {MAX_AGE_DAYS} jours)")
    return Found(note, out, ecartes)
