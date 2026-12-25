"""Base publique job-board-data (github.com/Feashliaa/job-board-data, produite chaque jour par job-board-aggregator) :
~1,2 million d'offres lues sur Greenhouse, Lever, Ashby, Workday, Join, BambooHR, iCIMS, Paylocity, Workable.

Ajoutée en complément de notre collecte, jamais à sa place :
- un employeur de notre liste que notre robot n'a pas pu lire ce jour-là reçoit les offres que la base a pour lui ;
- les entreprises absentes de notre liste deviennent des employeurs « Hors liste (à classer) ».
Notre robot ne visite aucun site de plus : on lit une copie de la base, clonée par le workflow dans data/base_publique.
Absente ou vieille de plus de 3 jours : on continue sans.

Licence des données : usage non commercial seulement (CC BY-NC, voir le dépôt). Pour la recherche de stage : oui.
Pour un produit commercial : non, sans l'accord de l'auteur.
"""

from __future__ import annotations

import gzip
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import lexique as LX
from pipeline import zones as Z

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "data" / "base_publique" / "data"
MAX_AGE_DAYS = 3
CATEGORIE = "Hors liste (à classer)"  # entreprises absentes de notre liste (base publique, JobTeaser)
SIGNAL = 50
SOURCE = "Base publique"
SITE = "https://github.com/Feashliaa/job-board-data"

# premier tri, large (le lieu exact est ensuite jugé par place_of) : Paris et la petite / grande couronne
IDF = re.compile(
    r"\b(paris|ile[- ]de[- ]france|la defense|neuilly|courbevoie|puteaux|levallois|boulogne|issy|nanterre|saint[- ]denis"
    r"|montrouge|velizy|rueil|clichy|massy|guyancourt|suresnes|pantin|ivry|saint[- ]ouen|charenton|malakoff|arcueil"
    r"|chatillon|meudon|gennevilliers|colombes|bagneux|roissy|les ulis|saclay|versailles|saint[- ]cloud|vincennes"
    r"|montreuil|aubervilliers|cergy|evry|marne[- ]la[- ]vallee|noisy|creteil|antony|sevres|garenne)\b")
APPRENTI = re.compile(r"\b(alternan\w*|apprenti\w*|apprentice\w*|work[- ]study)\b")

# identifiants de la base -> nom de notre liste (ou nom lisible pour une entreprise hors liste)
NAMES = {
    "workday:pwc/global_strategyand_careers": "Strategy& (PwC)",
    "workday:pwc/global_campus_careers": "PwC (Advisory)",
    "workday:fina": "Deloitte (Monitor / Strategy)",
    "workday:cc": "Chanel",
    "workday:mdlz": "Mondelez",
    "workday:mufgub": "MUFG",
    "workday:nrf": "Norton Rose Fulbright",
    "workday:ing": "ING",
    "workday:parissaintgermain": "Paris Saint-Germain",
    "workday:pernodricard": "Pernod Ricard",
    "workday:diptyqueparis": "Diptyque",
    "workday:roche": "Roche",
    "workday:lfb": "LFB",
    "workday:pvh": "PVH",
    "workday:galileo": "Galileo Global Education",
    "workday:swarovski": "Swarovski",
    "workday:gevernova": "GE Vernova",
    "greenhouse:artefact": "Artefact",
    "greenhouse:artefactjobs": "Artefact",
    "greenhouse:artefactlinkedin": "Artefact",
    "greenhouse:bursonglobalcareers": "Burson",
    "greenhouse:wppmedia": "WPP Media",
    "greenhouse:vmlenterprisesolutions": "VML",
    "greenhouse:wundermanthompson": "VML",
    "greenhouse:sonymusicentertainment": "Sony Music",
    "greenhouse:herbertsmithfreehills": "Herbert Smith Freehills",
    "greenhouse:hellofresh": "HelloFresh",
    "greenhouse:celonis": "Celonis",
    "greenhouse:mirakl": "Mirakl",
    "greenhouse:landor": "Landor",
    "lever:blablacar": "BlaBlaCar",
    "lever:safran-ai": "Safran.AI (ex Preligens)",
    "lever:heetch": "Heetch",
    "lever:malt": "Malt",
    "lever:veepee": "Veepee",
    "lever:theodo": "Theodo",
    "lever:palantir": "Palantir",
    "lever:biggie": "Biggie Group",
    "lever:kpler": "Kpler",
    "lever:scaleway": "Scaleway",
    "ashby:backmarket": "Back Market",
    "ashby:voodoo": "Voodoo",
    "ashby:bitstack": "Bitstack",
    "ashby:marble": "Marble",
    "ashby:alan": "Alan",
    "bamboohr:data4": "Data4",
}


def norm(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def squash(text: str | None) -> str:
    return norm(text).replace(" ", "")


@dataclass
class Base:
    ok: bool
    note: str
    day: str = ""
    records: list[dict] = field(default_factory=list)


def load(directory: Path = DIR, today: date | None = None) -> Base:
    """Offres de la base situées en Île-de-France dont l'intitulé dit « stage / intern… » (hors alternance)."""
    today = today or date.today()
    meta_path = directory / "metadata.json"
    if not meta_path.exists():
        return Base(False, "base publique absente (copie du jour non clonée) : passage sans elle")
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        stamp = datetime.fromisoformat(str(meta.get("last_updated", "")).replace("Z", "+00:00"))
    except (ValueError, OSError) as exc:
        return Base(False, f"base publique illisible ({type(exc).__name__}) : passage sans elle")
    age = (datetime.now(timezone.utc) - stamp.astimezone(timezone.utc)).days
    day = stamp.date().isoformat()
    if age > MAX_AGE_DAYS:
        return Base(False, f"base publique trop ancienne (copie du {day}) : passage sans elle", day)
    records, total = [], 0
    for chunk in sorted((directory / "chunks").glob("*.json.gz")):
        try:
            batch = json.load(gzip.open(chunk, "rt", encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for r in batch:
            total += 1
            title = norm(r.get("title"))
            if not r.get("url"):
                continue
            idf = bool(IDF.search(norm(r.get("location"))))
            if not idf and not Z.zone(r.get("location")):
                continue
            if APPRENTI.search(title):
                continue
            # intitulé sans le mot « stage » mais rôle du périmètre et poste junior (Ardian « Relations Investisseurs –
            # Janvier 2027 », « Founder's Associate – CEO office ») : la page est ouverte, le texte dit si c'est un stage
            # hors Île-de-France : seulement les vrais stages, et pas la finance
            if not LX.is_stage(title) and not (idf and junior_core(r.get("title") or "", r.get("company") or "")):
                continue
            if not idf and LX.finance_seule(r.get("title") or ""):
                continue
            records.append(r)
    return Base(True, f"base publique du {day} : {total} offres, {len(records)} stages en Île-de-France et dans les autres zones", day, records)


NOT_INTERN = re.compile(r"\b(?:cdi|cdd|freelance|vie|account executive|executive|volunteer|benevole|responsable|expert"
                        r"|specialist|staff|officer|engineer|ingenieur)\b|^(?:ceo|cto|cfo|coo|cmo)\b")


def junior_core(title: str, company: str) -> bool:
    t = norm(title)
    return (LX.role(title, "", [company])[0] == "Cœur" and not LX.SENIOR.search(t) and not NOT_INTERN.search(t))


def keys_of_record(r: dict) -> list[str]:
    """Clés d'identification, de la plus précise à la plus large : « workday:pwc/global_campus_careers », « workday:pwc »."""
    ats = (r.get("ats") or "").lower()
    slug = (r.get("company") or "").lower()
    if ats == "workday":
        parts = urlsplit(r["url"])
        site = parts.path.strip("/").split("/")[0].lower()
        tenant = parts.netloc.split(".")[0].lower()
        return [f"workday:{tenant}/{site}", f"workday:{tenant}"]
    return [f"{ats}:{slug}"]


def keys_of_employer(ats: str | None, ident: str | None) -> list[str]:
    """Mêmes clés pour un employeur de notre liste dont le logiciel a été détecté (Workday : « hôte/site »)."""
    ats, ident = (ats or "").lower(), (ident or "").strip().lower()
    if not ats or not ident:
        return []
    if ats == "workday":
        host, _, site = ident.partition("/")
        tenant = host.split(".")[0]
        site = site.strip("/").split("/")[-1] if site else ""
        return [f"workday:{tenant}/{site}"] if site else [f"workday:{tenant}"]
    if ats in ("greenhouse", "lever", "ashby"):
        return [f"{ats}:{ident.split('/')[-1]}"]
    return []


def display_name(r: dict) -> str:
    for k in keys_of_record(r):
        if k in NAMES:
            return NAMES[k]
    slug = r.get("company") or "?"
    if (r.get("ats") or "").lower() == "join":  # Join donne déjà le nom de l'entreprise
        return slug
    return slug.replace("-", " ").title() if slug.islower() else slug


def day_of(text: str | None) -> date | None:
    try:
        return date.fromisoformat(str(text)[:10]) if text else None
    except ValueError:
        return None


def workday_detail(o, fetcher) -> bool:
    """Offre Workday venue de la base (page publique = coquille JavaScript) : texte lu par l'API du même site
    (même chemin que notre connecteur Workday, robots.txt et cache respectés). True si le texte a été lu."""
    from pipeline.adapters import workday
    from pipeline.fetch import DETAIL_MAX_AGE
    parts = urlsplit(o.url)
    segs = parts.path.strip("/").split("/")
    if len(segs) < 3 or segs[1] != "job":
        return False
    host, site, tenant = parts.netloc, segs[0], parts.netloc.split(".")[0]
    rest = "/" + "/".join(segs[1:])
    page = fetcher.get(f"https://{host}/wday/cxs/{tenant}/{site}{rest}", max_age=DETAIL_MAX_AGE)
    if not page.ok:
        return False
    try:
        d = workday.parse_detail(json.loads(page.text), host, site, rest)
    except (ValueError, AttributeError):
        return False
    o.location = d.location or o.location
    o.published = o.published or d.published
    o.contract = o.contract or d.contract
    if len(d.text or "") > len(o.text or ""):
        o.text = d.text
    o.detail_read = True
    return True
