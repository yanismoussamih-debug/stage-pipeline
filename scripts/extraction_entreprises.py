"""Stages chez ~370 employeurs connus : cabinets de l'onglet Cabinets + config/entreprises.yaml (CAC 40, SBF 120, fonds,
banques d'affaires, grands groupes, luxe, tech, public).

1. Liste       config/entreprises.yaml + onglet Cabinets du tracker (lecture seule, le tracker n'est jamais modifié).
2. Détection   page carrière et logiciel de recrutement de chaque employeur, une seule fois : le résultat est gardé dans
               data/entreprises_ats.yaml (corrigeable à la main ; --redetecter pour tout refaire).
3. Collecte    connecteurs du pipeline (Workday, SmartRecruiters, Greenhouse, Lever, Recruitee, Teamtailor, Ashby,
               Yello, iCIMS, site maison) + Phenom (careers.xxx.com des grands groupes).
4. Tri         stage, Île-de-France, rôle (stratégie, M&A, corporate development, CEO office, investissement, conseil ;
               adjacent : transformation, business development, opérations, business analyst…), plus de 3 mois,
               millésime 2027, début pas encore passé.
5. Lecture     page de chaque offre retenue : début tel qu'écrit, durée, date de publication.
   (base)      + base publique job-board-data (scripts/base_publique.py) : employeurs non lus ce jour-là et entreprises
               hors liste ; copie clonée par le workflow, aucun site visité en plus.
6. Sortie      data/offres_entreprises_AAAA-MM-JJ.xlsx : Offres ciblées (février–avril d'abord), Tous les stages IDF,
               Couverture (ce qui a été lu ou non, et pourquoi), Lisez-moi.

Réseau : Fetcher du pipeline (UA honnête, robots.txt, 1 requête/s par domaine, cache local). Aucun anti-robot contourné,
rien sur LinkedIn ni Welcome to the Jungle.

Usage (depuis le dossier stage-pipeline) :
  .venv/bin/python scripts/extraction_entreprises.py                  tout
  .venv/bin/python scripts/extraction_entreprises.py --test           12 employeurs, pour vérifier que tout marche
  .venv/bin/python scripts/extraction_entreprises.py --only=Ardian    employeurs dont le nom contient « Ardian »
  options : --redetecter (refait la détection), --sans-navigateur (plus rapide, moins complet),
            --frais (ignore le cache HTTP ; sinon une page lue il y a moins de 10 h est réutilisée)
"""

from __future__ import annotations

import json
import queue
import signal
import threading
import re
import sys
import time
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import ref_lib as L  # noqa: E402
import httpx  # noqa: E402
import yaml  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

from pipeline import run as P  # noqa: E402
from pipeline.adapters import BOARD_ADAPTERS, EXCLUDED_ATS, generic, workday  # noqa: E402
from pipeline.adapters.base import Context, RawOffer, SourceError, detail_from_page, load_selectors, parse_day  # noqa: E402
from pipeline.discover import Discoverer, Seed, find_signatures, load_seeds, norm  # noqa: E402
from pipeline.fetch import DETAIL_MAX_AGE, Browser, Fetcher, Page, absolute, domain_key, host_of  # noqa: E402
import base_publique as B  # noqa: E402
import lexique as LX  # noqa: E402
import note_fiche as NF  # noqa: E402
import reprise as R  # noqa: E402
import wttj as W  # noqa: E402
import iagora as I  # noqa: E402
from pipeline.models import Firm  # noqa: E402
from pipeline import zones as Z  # noqa: E402
from pipeline.normalize import idf_place  # noqa: E402
from pipeline.normalize import (cabinet_exclusion, classify_internship, classify_scope, filters, find_term,  # noqa: E402
                                find_term_cs, stale_vintage)
from pipeline.state import State  # noqa: E402

TODAY = date.today()
NOW = datetime.now(timezone.utc).isoformat(timespec="minutes")
ARGS = sys.argv[1:]
TEST = "--test" in ARGS
ONLY = next((a.split("=", 1)[1] for a in ARGS if a.startswith("--only=")), None)
REDETECT = "--redetecter" in ARGS
USE_BROWSER = "--sans-navigateur" not in ARGS
FRESH = "--frais" in ARGS
import os as _os  # noqa: E402
T0 = time.monotonic()
BUDGET_MIN = float(_os.environ.get("BUDGET_MIN") or 0)
DETECT_BUDGET_MIN = float(_os.environ.get("DETECT_BUDGET_MIN") or 0)
DETECT_MAX = int(_os.environ.get("DETECT_MAX") or 0)  # sur GitHub : on s'arrête à temps pour écrire le tableau


SITE_CAP_S = float(_os.environ.get("SITE_CAP_MIN") or 0) * 60  # sur GitHub : au plus 5 min par employeur
STOP = threading.Event()  # arrêt demandé (limite de temps du passage) : on finit vite et on écrit le tableau
SITE = threading.local()  # échéance de l'employeur en cours de lecture, propre à chaque fil


class SiteTimeout(SourceError):
    """Employeur coupé : limite de temps par site atteinte, ou passage arrêté."""


def over_budget() -> bool:
    return STOP.is_set() or (BUDGET_MIN > 0 and (time.monotonic() - T0) / 60 > BUDGET_MIN)


def check_site_deadline() -> None:
    """Appelée avant chaque requête : coupe l'employeur en cours s'il a dépassé sa limite (ou si le passage s'arrête)."""
    deadline = getattr(SITE, "deadline", None)
    if deadline is None:
        return
    if STOP.is_set():
        raise SiteTimeout("passage arrêté : employeur interrompu")
    if time.monotonic() > deadline:
        raise SiteTimeout(f"coupé au bout de {SITE_CAP_S / 60:.0f} min (limite de temps par site)")

CONFIG = ROOT / "config" / "entreprises.yaml"
TRACKER = ROOT / "data" / "tracker.xlsx"
CACHE = ROOT / "data" / "entreprises_ats.yaml"
SEEN = ROOT / "data" / "entreprises_offres_vues.json"
NAV_EMPTY = ROOT / "data" / "navigateur_vides.json"  # sites maison restés vides au navigateur, et quand
NAV_EMPTY_DAYS = 7
NAV_STUCK_MAX = 6  # sites qui bloquent le navigateur : on les saute et on continue avec les autres
LAST_GOOD = ROOT / "data" / "derniere_lecture.json.gz"
WTTJ_LAST = ROOT / "data" / "wttj_dernier.json.gz"
WORKERS = int(_os.environ.get("WORKERS") or 16)
SUFFIX = "_test" if TEST or ONLY else ""
OUT_XLSX = ROOT / "data" / f"offres_entreprises_{TODAY:%Y-%m-%d}{SUFFIX}.xlsx"
OUT_JSON = ROOT / "out" / f"extraction_entreprises_{TODAY:%Y-%m-%d}{SUFFIX}.json"
TEST_NAMES = ["Ardian", "Roland Berger", "Doctolib", "Chanel", "LVMH", "Danone", "Lazard", "Eurazeo", "Alan", "BPCE",
              "Allianz France", "Salesforce"]

# Signal des cabinets : barème du référentiel (base du tier, notes propres aux cabinets cités en exemple)
BAREME = {"MBB": 100, "Tier 2": 82, "Boutique strat": 75, "Corporate strategy": 65, "Management": 55, "Perf & Ops": 45,
          "À classer": 35}
CABINET_SIGNAL = {"Roland Berger": 85, "Oliver Wyman": 85, "Kearney": 85, "Strategy& (PwC)": 80, "EY-Parthenon": 80,
                  "Deloitte (Monitor / Strategy)": 78, "OC&C Strategy Consultants": 78, "Arthur D. Little": 75,
                  "Advancy": 75, "CVA (Corporate Value Associates)": 75, "Simon-Kucher": 75, "Emerton": 72, "Indefi": 70}
ADJACENT_MALUS = 5
ETUDES_LOCALES = re.compile(r"(?:local|saudi|emirati) universit(?:y|ies)|universit(?:y|ies) (?:based )?in (?:the )?(?:kingdom of )?"
                            r"(?:saudi|ksa|uae|united arab emirates)|(?:must be|only|open to) (?:a )?(?:saudi|uae|emirati) national", re.I)
STRAT_TIERS = {"MBB", "Tier 2", "Boutique strat"}
# « 2 months at least », « minimum 2 mois » : une durée minimale, pas un stage court
DUREE_MINI = re.compile(r"(?:at least|minimum(?: of)?|min\.?|au moins|as of|from)\s+\d+\s*(?:mois|months?)"
                        r"|\d+\s*(?:mois|months?)\s+(?:at least|minimum|min\b|or more|ou plus|au moins)", re.I)
BIG_BOARDS = {"workday", "yello", "smartrecruiters", "successfactors", "oleeo", "icims", "eightfold", "phenom", "avature"}
GLOBAL_BOARDS = {"EY-Parthenon", "EY Consulting", "Strategy& (PwC)", "PwC (Advisory)", "Kearney", "Oliver Wyman",
                 "Accenture (Strategy & Consulting)", "KPMG (Advisory)", "Deloitte (Monitor / Strategy)", "Simon-Kucher"}

# --- rôle (entreprises hors cabinets) : voir scripts/lexique.py ------------------------------------------------------
SUMMER = re.compile(r"\bsummer\b|stage d.[ée]t[ée]|\bjob d.[ée]t[ée]\b", re.I)
SPONTANEOUS = re.compile(r"candidature spontan|spontaneous application|open application", re.I)
MONTH_YEAR = re.compile(rf"\b({L.MONTH})\.?\s*(20\d\d)\b", re.I)
GENDER = re.compile(r"\(?\b(?:[hfmwdx]\s*/\s*[hfmwdx](?:\s*/\s*[hfmwdx])?|hf|fh)\b\)?", re.I)


def same_title(a: str, b: str) -> bool:
    """Même offre publiée deux fois (« Stage Stratégie » et « Stage Stratégie (H/F) »)."""
    return L.dup_score(GENDER.sub(" ", a or ""), GENDER.sub(" ", b or "")) >= 92


def role_of(title: str, text: str, cabinet: Firm | None, names: list[str] | None = None,
            categorie: str = "") -> tuple[str | None, str]:
    """(« Cœur » / « Adjacent » / None, motif de rejet). `names` : noms de l'employeur (« Salesforce » n'exclut pas
    une offre de Salesforce)."""
    own = norm(" ".join(names or []))
    prio = [t for t in filters()["perimetre"]["exclude_prioritaire"] if norm(t) not in own]
    if cabinet is not None:  # cabinets : règles validées du pipeline (filters.yaml), puis filtre practice du tracker
        why = classify_scope(title, text) or cabinet_exclusion(cabinet.name, title)
        # cabinet de stratégie, intitulé qui ne dit que « stage » (« Stagiaire » chez Roland Berger Casablanca,
        # « Internship Middle East 2027 » chez Oliver Wyman) : c'est un stage de conseil (25/12/2026)
        if why and why.startswith("hors périmètre (ni conseil") and cabinet.tier in STRAT_TIERS and \
                LX.role(title, "", names or [])[0] == "Vague":
            why = None
        if why:
            return None, why
        if cabinet.filtre_practice and not (find_term(title, cabinet.filtre_practice)
                                            or find_term(text[:3000], cabinet.filtre_practice)):
            return None, "hors practice du cabinet (filtre de l'onglet Cabinets)"
        return "Cœur", ""
    hit = find_term_cs(title, prio) or find_term(title, prio)
    if hit:
        return None, f"hors cible ({hit})"
    # lexique (scripts/lexique.py) : variantes FR/EN, abréviations, écriture inclusive, fautes fréquentes
    role, why = LX.role(title, categorie, names or [])
    if role == "Vague":  # « Intern – Paris », « Analyste », « Visiting Associate » : le texte de l'offre décide
        return LX.role_from_text(text)
    return role, why


# --- lieu ------------------------------------------------------------------------------------------------------------
LIEU = filters()["lieu"]
# communes d'Île-de-France absentes de filters.yaml mais fréquentes dans les offres (sièges, centres techniques)
EXTRA_IDF = ["Arcueil", "Châtillon", "Montigny-le-Bretonneux", "Fontenay-sous-Bois", "Limeil-Brévannes", "Guyancourt",
             "Saint-Quentin-en-Yvelines", "Vélizy-Villacoublay", "Élancourt", "Elancourt", "Trappes", "Plaisir", "Cergy",
             "Évry", "Evry", "Corbeil-Essonnes", "Les Ulis", "Orsay", "Gif-sur-Yvette", "Bezons", "Rungis", "Créteil",
             "Noisy-le-Grand", "Marne-la-Vallée", "Chessy", "Serris", "Villepinte", "Roissy", "Tremblay-en-France",
             "Le Bourget", "Saint-Germain-en-Laye", "Poissy", "Flins", "Flins-sur-Seine", "Lardy", "Aubergenville",
             "Mantes-la-Jolie", "Ivry", "Vitry-sur-Seine", "Villejuif", "Le Kremlin-Bicêtre", "Gentilly", "Malakoff",
             "Vanves", "La Garenne-Colombes", "Bois-Colombes", "Bagneux", "Antony", "Le Plessis-Robinson", "Chaville",
             "Châtenay-Malabry", "Fontainebleau", "Magny-les-Hameaux", "Réau", "Moissy-Cramayel", "Massy", "Saclay",
             "Boulogne", "Issy", "Neuilly", "Levallois", "Rueil", "Saint-Ouen-sur-Seine", "Saint-Denis"]
EXTRA_HORS_IDF = ["Rotterdam", "Gosselies", "Tournai", "Diegem", "Antwerpen", "Antwerp", "Anvers", "Liège", "Gent", "Ghent",
                  "Namur", "Utrecht", "Eindhoven", "Cologne", "Köln", "Stuttgart", "Hambourg", "Toulouse", "Nantes",
                  "Rennes", "Grenoble", "Lille", "Lyon", "Marseille", "Bordeaux", "Nice", "Strasbourg", "Montpellier"]
ZONE_SUR = "autre zone de recherche"
MULTI = re.compile(r"\d+\s+(?:locations|lieux|sites|emplacements)", re.I)
IDF_DEPTS = re.compile(r"hauts[- ]de[- ]seine|seine[- ]saint[- ]denis|val[- ]de[- ]marne|yvelines|essonne|val[- ]d.oise"
                       r"|seine[- ]et[- ]marne", re.I)


def place_of(o: RawOffer) -> tuple[str | None, str]:
    """(lieu affiché ou None si hors des zones cherchées, comment c'est su). Zones : Île-de-France d'abord, puis reste de
    la France, Luxembourg, Bruxelles, Genève, Dubaï, Riyad, Casablanca (pipeline/zones.py)."""
    where = (o.location or "").strip()
    if where and not MULTI.search(where):
        p = idf_place(where) or idf_place(where.replace(" ", "-")) or find_term(where.replace(" ", "-"), EXTRA_IDF)
        if p:
            return p, "lieu de l'offre"
        if IDF_DEPTS.search(where):
            return "Île-de-France", "lieu de l'offre"
        z = Z.zone(where)
        if z:
            return z[1], ZONE_SUR
        rest = re.sub(r"[\W\d_]+", " ", where)
        for term in LIEU["a_verifier"] + ["FR", "France métropolitaine", "Europe", "EMEA", "Multiple", "Plusieurs"]:
            rest = re.sub(rf"\b{re.escape(term)}\b", " ", rest, flags=re.I)
        if rest.strip():
            return None, f"hors zone ({where[:60]})"
        return "France (à vérifier)", "lieu de l'offre"
    p = idf_place(o.title)
    if p:
        return p, "intitulé ou texte de l'offre"
    z = Z.zone(o.title, strict=True)
    if z:
        return z[1], ZONE_SUR
    if find_term(o.title, LIEU["hors_idf"] + EXTRA_HORS_IDF):
        return None, "hors zone (intitulé)"
    p = idf_place(o.text[:2500]) if o.text else None
    if p:
        return p, "intitulé ou texte de l'offre"
    return "non indiqué", "lieu non donné par la liste"


# --- employeurs ------------------------------------------------------------------------------------------------------
@dataclass
class Employer:
    name: str
    categorie: str
    signal: int
    aliases: list[str] = field(default_factory=list)
    site: str | None = None
    careers: str | None = None
    ats: str | None = None
    ident: str | None = None
    site_carriere: str | None = None
    detection: str = ""
    confiance: str = ""
    cabinet: Firm | None = None
    listes: list[str] = field(default_factory=list)
    selecteur: str | None = None


def origin(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}/"


def load_employers() -> list[Employer]:
    cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    cats = cfg.get("categories") or {}
    out: list[Employer] = []
    for name, e in (cfg.get("entreprises") or {}).items():
        e = e or {}
        out.append(Employer(name=name, categorie=e.get("categorie", "Grand groupe"),
                            signal=int(e.get("signal") or cats.get(e.get("categorie"), 65)), aliases=e.get("aliases") or [],
                            site=e.get("site"), careers=e.get("careers"), listes=e.get("listes") or [],
                            selecteur=e.get("selecteur")))
    names = {e.name for e in out}
    if TRACKER.exists():
        from pipeline.tracker import Tracker  # lecture seule
        firms = Tracker(TRACKER).read().firms()
    else:  # GitHub : pas de tracker, liste des cabinets exportée dans config/cabinets.yaml
        from pipeline.models import Firm as _Firm
        rows = (yaml.safe_load((ROOT / "config" / "cabinets.yaml").read_text(encoding="utf-8")) or {}).get("cabinets") or []
        firms = [_Firm(row=i + 2, **d) for i, d in enumerate(rows)]
    for f in firms:
        if f.statut == "Écarté" or f.name in names:
            continue
        out.append(Employer(name=f.name, categorie=f"Cabinet ({f.tier or 'À classer'})",
                            signal=CABINET_SIGNAL.get(f.name, BAREME.get(f.tier or "À classer", 35)), aliases=f.aliases,
                            ats=(f.ats or "").lower() or None, ident=f.identifiant_ats, site_carriere=f.site_carriere,
                            detection="onglet Cabinets du tracker", confiance="tracker", cabinet=f))
    if TEST:
        out = [e for e in out if e.name in TEST_NAMES]
    if ONLY:
        out = [e for e in out if ONLY.lower() in e.name.lower()]
    return out


def ats_from_url(url: str | None) -> tuple[str, str] | None:
    if not url:
        return None
    for s in find_signatures([url], url, "lien"):
        if s.ats in BOARD_ADAPTERS and s.ident:
            return s.ats, s.ident
    return None


def detect(emps: list[Employer], fetcher: Fetcher, browser: Browser | None) -> None:
    cache = (yaml.safe_load(CACHE.read_text(encoding="utf-8")) or {}) if CACHE.exists() else {}
    todo: list[Employer] = []
    for e in emps:
        if e.cabinet is not None:
            continue
        c = cache.get(e.name)
        if e.listes:
            SELECTORS[e.name] = {**(SELECTORS.get(e.name) or {}), "urls": e.listes}
            if e.selecteur:
                SELECTORS[e.name]["offer_link"] = e.selecteur
        # page carrière changée dans config/entreprises.yaml depuis la dernière détection -> on redétecte
        if c and "careers_cfg" in c:
            moved = (c.get("careers_cfg") or None) != (e.careers or None)
        else:  # cache d'avant le 18/11 : page carrière ajoutée à un employeur resté sans logiciel connu
            moved = bool(c and e.careers and (c.get("ats") or "none") == "none")
        if c and not REDETECT and not e.listes and not moved:
            e.ats, e.ident, e.site_carriere = c.get("ats"), c.get("identifiant"), c.get("site_carriere")
            e.detection, e.confiance = c.get("detection") or "", c.get("confiance") or ""
            continue
        direct = ats_from_url(e.careers)
        if e.listes:
            e.ats, e.ident, e.site_carriere = "generic", None, e.listes[0]
            e.detection, e.confiance = "listes d'offres données dans config/entreprises.yaml", "haute"
        elif direct:
            e.ats, e.ident, e.site_carriere = direct[0], direct[1], e.careers
            e.detection, e.confiance = "page carrière connue : lien direct vers le logiciel", "haute"
        else:
            todo.append(e)
    pending: set[str] = set()
    now = {e.name for e in todo} | {e.name for e in emps if e.cabinet is None and e.confiance == "haute"
                                        and e.detection.startswith("page carrière connue") and e.name not in cache}
    if DETECT_MAX and len(todo) > DETECT_MAX:  # sur GitHub : un paquet par passage, la lecture des offres passe d'abord
        for e in todo[DETECT_MAX:]:
            pending.add(e.name)
            e.ats, e.detection, e.confiance = None, "détection pas encore faite (prochain passage)", ""
        print(f"  détection limitée à {DETECT_MAX} employeur(s) ce passage ; {len(todo) - DETECT_MAX} au prochain", flush=True)
        todo = todo[:DETECT_MAX]
    if todo:
        print(f"ÉTAPE détection : {len(todo)} employeur(s) à explorer (une seule fois, résultat gardé dans "
              f"{CACHE.relative_to(ROOT)})", flush=True)
        seeds = {e.name: Seed(site=e.site or origin(e.careers), careers=e.careers) for e in todo}
        disc = Discoverer(fetcher, browser, seeds, lambda m: print(m, flush=True))
        # par paquets de 24, avec le cache écrit après chaque paquet : un passage coupé garde ce qui est trouvé,
        # et sur GitHub la détection s'arrête à DETECT_BUDGET_MIN pour laisser le temps de lire les offres
        for i in range(0, len(todo), 24):
            if STOP.is_set() or (DETECT_BUDGET_MIN and (time.monotonic() - T0) / 60 > DETECT_BUDGET_MIN):
                rest = todo[i:]
                for e in rest:
                    pending.add(e.name)
                    e.ats, e.detection, e.confiance = None, "détection pas encore faite (prochain passage)", ""
                print(f"  temps de détection écoulé : {len(rest)} employeur(s) gardés pour le prochain passage", flush=True)
                break
            batch = todo[i:i + 24]
            firms = [Firm(row=0, name=e.name, tier=e.categorie, aliases=e.aliases, site_carriere=e.careers) for e in batch]
            for e, f in zip(batch, disc.run(firms, use_browser=browser is not None, workers=6)):
                e.ats, e.ident = f.ats, f.identifiant
                e.site_carriere = f.site_carriere or e.careers
                e.confiance = f.confiance
                e.detection = " ; ".join([r for r in f.raisons if r][:4] + ([f"accès : {f.acces}"] if f.acces != "ok" else []))
            save_cache(emps, cache, now, pending | {x.name for x in todo[i + 24:]})
            print(f"  détection : {min(i + 24, len(todo))}/{len(todo)} ({(time.monotonic() - T0) / 60:.0f} min depuis le début)",
                  flush=True)
    save_cache(emps, cache, now, pending)


def save_cache(emps: list[Employer], cache: dict, now: set[str], skip: set[str]) -> None:
    for e in emps:
        if e.cabinet is None and e.name not in skip:
            cache[e.name] = {"ats": e.ats, "identifiant": e.ident, "site_carriere": e.site_carriere,
                             "careers_cfg": e.careers, "confiance": e.confiance, "detection": e.detection,
                             "detecte_le": TODAY.isoformat() if e.name in now else (cache.get(e.name) or {}).get("detecte_le")}
    head = ("# Logiciel de recrutement de chaque employeur de config/entreprises.yaml, trouvé par "
            "scripts/extraction_entreprises.py.\n# Corrigeable à la main (ats, identifiant, site_carriere) : la correction "
            "est gardée tant que --redetecter n'est pas utilisé.\n")
    CACHE.write_text(head + yaml.safe_dump(dict(sorted(cache.items())), allow_unicode=True, sort_keys=False, width=160),
                     encoding="utf-8")


# --- politesse réseau : Workday espacé à 2 s, et un « 429 trop de requêtes » fait attendre tout le domaine ----------
SLOW_DOMAINS = {"myworkdayjobs.com": 3.0, "myworkdaysite.com": 3.0}
# Pauses après un 429, de plus en plus longues ; l'espacement double aussi. On ne laisse le domaine de côté que s'il
# refuse encore après la dernière. Avant le 24/12, un seul 2e refus faisait perdre tous les employeurs Workday du
# passage (3 lus sur une trentaine, contre 21 fin novembre).
PAUSES_429 = (60, 120, 240)
SPACING_MAX = 12.0


class PoliteFetcher(Fetcher):
    """Fetcher du pipeline, avec deux règles de plus : certains domaines partagés par des centaines d'employeurs
    (Workday) sont espacés de 2 s, et une réponse 429 (« ralentissez ») met tout le domaine en pause 30 s avant un
    seul nouvel essai ; s'il répond encore 429, le domaine est laissé de côté pour le reste du passage."""

    @contextmanager
    def turn(self, url: str):
        check_site_deadline()  # limite par site : pas de nouvelle requête pour un employeur qui a dépassé son temps
        key = domain_key(url)
        with self._guard:
            lock = self._domain_locks[key]
        # domaine partagé (Workday, Greenhouse…) occupé par d'autres employeurs : on attend par tranches de 2 s en
        # revérifiant la limite, au lieu d'attendre sans fin (Houlihan Lokey : 642 s pour 1 offre au passage #18)
        while not lock.acquire(timeout=2):
            check_site_deadline()
        try:
            gap = max(self.min_interval, SLOW_DOMAINS.get(key, 0.0))
            wait = self._last_hit.get(key, 0.0) + gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                yield
            finally:
                self._last_hit[key] = max(self._last_hit.get(key, 0.0), time.monotonic())
        finally:
            lock.release()

    throttled: set[str] = set()  # domaines qui répondent encore 429 après une pause : laissés pour ce passage

    def _load_robots(self, origin: str):
        """robots.txt injoignable aujourd'hui : dernière copie lue (30 jours au plus), comme le prévoit la RFC 9309
        (§2.4) ; jamais de copie : l'hôte reste interdit pour ce passage."""
        parser = super()._load_robots(origin)
        if origin not in self.robots_unreachable:
            return parser
        old = self.state.cache_get(f"GET {origin}/robots.txt", timedelta(days=30))
        if old is not None:
            self.robots_unreachable.discard(origin)
            return _fetch.parse_robots(old.status, old.content_type, old.body)
        copie = ROOT / "config" / "robots_secours" / f"{host_of(origin)}.txt"
        if copie.exists():  # règles du site recopiées à la main (adresse robots.txt en panne chez lui) : appliquées telles quelles
            self.robots_unreachable.discard(origin)
            return _fetch.parse_robots(200, "text/plain", copie.read_text(encoding="utf-8"))
        return parser

    def _download(self, url: str, payload: dict | None = None) -> Page:
        key = domain_key(url)
        slow = key in SLOW_DOMAINS
        for pause in (*(PAUSES_429 if slow else (30,)), None):
            if key in self.throttled:
                return Page(url, url, 0, error="trop de requêtes (429) : domaine mis de côté pour ce passage")
            page = self._once(url, payload)
            if page.status != 429:
                return page
            if pause is None or STOP.is_set() or over_budget():
                break
            if slow:  # le site demande de ralentir : tout le domaine attend, puis repart plus lentement
                SLOW_DOMAINS[key] = min(SPACING_MAX, SLOW_DOMAINS[key] * 1.5)
                print(f"  {key} demande de ralentir (429) : pause de {pause} s, puis une requête toutes les "
                      f"{SLOW_DOMAINS[key]:.0f} s", flush=True)
            with self._guard:
                self._last_hit[key] = time.monotonic() + pause
            if getattr(SITE, "deadline", None) is not None:
                SITE.deadline += pause + 5  # l'attente demandée par le site n'est pas comptée à l'employeur
            STOP.wait(pause)
        with self._guard:
            if key not in self.throttled:
                self.throttled.add(key)
                print(f"  {key} refuse encore après toutes les pauses : domaine laissé de côté pour ce passage", flush=True)
        return page

    def _once(self, url: str, payload: dict | None) -> Page:
        """Une seule requête pour les domaines partagés (un 429 se règle par une vraie pause, pas par 3 essais serrés)."""
        if domain_key(url) not in SLOW_DOMAINS:
            return super()._download(url, payload)
        with self.turn(url):
            self.network_requests += 1
            try:
                client = self._client_for(url)
                resp = client.get(url) if payload is None else client.post(url, json=payload, headers={"Accept": "application/json"})
            except httpx.HTTPError as exc:
                return Page(url, url, 0, error=f"erreur réseau ({type(exc).__name__})")
        ctype = resp.headers.get("content-type", "").lower()
        text = resp.text if any(t in ctype for t in _fetch.TEXT_TYPES) else ""
        return Page(url, str(resp.url), resp.status_code, text, ctype)


# --- collecte --------------------------------------------------------------------------------------------------------
SELECTORS = load_selectors()
workday.SEARCHES = ("stage", "stagiaire", "internship", "intern")  # moins de requêtes : Workday limite le débit
workday.MAX_RESULTS = 400
workday.idf_place = lambda _text: None  # Workday : n'ouvrir que les offres dont l'intitulé est dans le périmètre
generic.MAX_DETAILS = 80  # plusieurs pages de liste : plus d'offres du périmètre à ouvrir
import pipeline.fetch as _fetch  # noqa: E402
_fetch.MAX_BODY = 20_000_000  # les boards Ashby de Mistral ou Pennylane dépassent 3 Mo : JSON tronqué, illisible
_split_ident = workday.split_ident


def _split_ident_site(ident: str) -> tuple[str, str, str]:
    """« wd3.myworkdaysite.com/recruiting/edenpeople/Edenred_Careers » -> (hôte, tenant, site) ; sinon comme avant."""
    host, _, rest = ident.partition("/")
    parts = rest.split("/")
    if len(parts) == 3 and parts[0] == "recruiting":
        return host, parts[1], parts[2]
    return _split_ident(ident)


workday.split_ident = _split_ident_site


class RFC9309Robots:
    """robots.txt lu selon la RFC 9309 : jokers « * » et « $ », règle la plus longue gagnante, Allow l'emporte à
    égalité. Le lecteur de la bibliothèque standard ignore les jokers et prend la première règle venue : sur
    jobs.totalenergies.com (« Allow: /*/careers » puis « Disallow: / ») il interdisait des pages que le site autorise."""

    def __init__(self, text: str):
        self.groups: list[tuple[list[str], list[tuple[bool, str]]]] = []
        agents: list[str] = []
        rules: list[tuple[bool, str]] = []
        in_agents = False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            key, value = (x.strip() for x in line.split(":", 1))
            key = key.lower()
            if key == "user-agent":
                if not in_agents and agents:
                    self.groups.append((agents, rules))
                    agents, rules = [], []
                agents.append(value.lower())
                in_agents = True
            elif key in ("allow", "disallow"):
                in_agents = False
                if agents and value:
                    rules.append((key == "allow", value))
            elif key != "sitemap":
                in_agents = False
        if agents:
            self.groups.append((agents, rules))

    @staticmethod
    def _regex(pattern: str) -> re.Pattern:
        from urllib.parse import unquote
        pattern = unquote(pattern)
        end = pattern.endswith("$")
        body = re.escape(pattern[:-1] if end else pattern).replace(r"\*", ".*")
        return re.compile(body + ("$" if end else ""))

    def can_fetch(self, useragent: str, url: str) -> bool:
        from urllib.parse import unquote
        token = useragent.split("/")[0].lower()
        own = [r for a, r in self.groups if any(x != "*" and x in token for x in a)]
        chosen = own or [r for a, r in self.groups if "*" in a]
        parts = urlsplit(url)
        path = unquote((parts.path or "/") + (f"?{parts.query}" if parts.query else ""))
        best: tuple[int, bool] | None = None
        for group in chosen:
            for allow, pattern in group:
                if self._regex(pattern).match(path):
                    cand = (len(pattern), allow)
                    if best is None or cand[0] > best[0] or (cand[0] == best[0] and allow):
                        best = cand
        return True if best is None else best[1]


def _parse_robots_rfc(status: int, content_type: str, text: str):
    if status >= 400 or "html" in content_type:
        return None
    return RFC9309Robots(text)


_fetch.parse_robots = _parse_robots_rfc

# --- pagination des sites maison : pages 2, 3… d'une liste d'offres ------------------------------------------------
PAGE_PARAM = re.compile(r"(?:^|&)(page|p|pg|paged|pagenum|pagenumber|pageindex|currentpage|offset|start|startrow|from"
                        r"|index|pagination)=(\d+)", re.I)
PATH_PAGE = re.compile(r"/(?:page|p)/(\d+)/?$", re.I)
NEXT_TEXT = re.compile(r"^\W*(?:suivant\w*|page suivante|next(?: page)?|\d{1,2})\W*$", re.I)
MAX_LIST_PAGES = 8


def page_links(page: Page) -> list[str]:
    """Liens de pagination d'une liste d'offres : même hôte, même chemin (ou /page/N), un numéro de page ou un
    décalage dans l'adresse, et un lien qui ressemble à une pagination (« Suivant », « 2 », rel=next, classe pagination)."""
    from selectolax.parser import HTMLParser
    base = urlsplit(page.final_url)
    base_path = PATH_PAGE.sub("", base.path).rstrip("/")
    out: dict[str, int] = {}
    for a in HTMLParser(page.text).css("a[href]"):
        url = absolute(page.final_url, a.attributes.get("href") or "")
        if not url:
            continue
        u = urlsplit(url)
        if u.netloc != base.netloc or PATH_PAGE.sub("", u.path).rstrip("/") != base_path:
            continue
        m, pm = PAGE_PARAM.search(u.query), PATH_PAGE.search(u.path)
        if not (m or pm):
            continue
        around = " ".join(filter(None, [a.attributes.get("class"), a.attributes.get("rel"), a.attributes.get("aria-label"),
                                        (a.parent.attributes.get("class") if a.parent is not None else None)])).lower()
        if not (NEXT_TEXT.match(a.text(strip=True) or "") or "next" in around or "pag" in around or "suiv" in around):
            continue
        out.setdefault(url.split("#")[0], int((m or pm).group(2 if m else 1)))
    here = page.final_url.split("#")[0].rstrip("/")
    return [u for u, _ in sorted(out.items(), key=lambda kv: kv[1]) if u.rstrip("/") != here]


def all_list_pages(ctx: Context, first: str) -> list[str]:
    """La liste et ses pages suivantes (au plus MAX_LIST_PAGES), en suivant la pagination de proche en proche."""
    pages, todo, seen = [first], [first], {first.rstrip("/")}
    while todo and len(pages) < MAX_LIST_PAGES:
        url = todo.pop(0)
        page = ctx.fetcher.get(url)
        if (not page.ok or not page_links(page)) and ctx.browser is not None and url == first:
            page = ctx.browser.render(url)
        if not page.ok:
            continue
        for nxt in page_links(page):
            if nxt.rstrip("/") not in seen and len(pages) < MAX_LIST_PAGES:
                seen.add(nxt.rstrip("/"))
                pages.append(nxt)
                todo.append(nxt)
    return pages



def in_scope_title(title: str, categorie: str = "", names: list[str] | None = None) -> bool:
    """Entreprises : l'intitulé évoque un rôle du périmètre, ou ne dit rien du rôle (« Intern – Paris ») : on ouvre."""
    return LX.worth_reading(title or "", categorie, names or [])


def cabinet_prefilter(title: str) -> bool:
    """Cabinets : intitulé « stage / intern » (règle du pipeline) ou poste junior sans le mot (« Strategy Analyst »)."""
    return P.title_prefilter(title or "") or LX.cabinet_worth_reading(title or "")


def make_ctx(fetcher: Fetcher, browser: Browser | None, e: "Employer") -> Context:
    prefilter = cabinet_prefilter if e.cabinet is not None else (lambda t: in_scope_title(t, e.categorie, [e.name, *e.aliases]))
    return Context(fetcher, browser, lambda m: None, prefilter, SELECTORS)


ZONE_SEARCHES = ("internship Luxembourg", "internship Brussels", "internship Geneva", "internship Dubai",
                 "internship Riyadh", "stage Casablanca")


def phenom(fetcher: Fetcher, url: str, company: str, search_url: str | None = None,
           browser: Browser | None = None) -> list[RawOffer] | None:
    """Sites carrière Phenom (careers.axa.com, jobs.sanofi.com…) : recherche « stage / stagiaire / intern / internship »
    dans les données de la page (phApp.ddo). None si la page n'est pas un site Phenom.
    `browser` (2e passage, sites que httpx ne lit pas) : pages rendues par Playwright, recherches parisiennes seulement
    (AXA : 10 annonces au passage #18, la liste sans recherche)."""
    def fetch(u: str) -> Page:
        page = fetcher.get(u)
        if browser is not None and (not page.ok or "phApp.ddo" not in page.text):
            rendered = browser.render(u)
            if rendered.ok and "phApp.ddo" in rendered.text:
                return rendered
        return page
    if search_url is None:
        page = fetch(url)
        if not page.ok or "phApp.ddo" not in page.text:
            return None
        parts = urlsplit(page.final_url)
        prefix = "/".join(parts.path.split("/")[:3])
        search_url = f"{parts.scheme}://{parts.netloc}{prefix}/search-results"
    parts = urlsplit(search_url)
    prefix = "/".join(parts.path.split("/")[:3])
    jobs: dict[str, dict] = {}
    cut = False
    # Paris d'abord : si la limite de temps par site coupe la lecture, les stages parisiens sont déjà là
    # (« intern » / « internship » seuls ramenaient 500 annonces du monde entier : Thales, MSD, P&G à 9 min chacun)
    keywords = ("stage Paris", "internship Paris", "intern Paris", "stage", "stagiaire", "internship France",
                "intern France", *ZONE_SEARCHES)
    if browser is not None:  # Playwright : quelques secondes par page, on se limite à Paris
        keywords = keywords[:3]
    for kw in keywords:
        if cut:
            break
        start = 0
        while start < (100 if browser is not None else 20 if kw in ZONE_SEARCHES else 300):
            sep = "&" if "?" in search_url else "?"
            try:
                page = fetch(f"{search_url}{sep}keywords={quote(kw)}&from={start}&s=1")
            except SiteTimeout:
                cut = True  # on garde ce qui est déjà lu
                SITE.partial = True
                break
            if not page.ok or "phApp.ddo = " not in page.text:
                break
            i = page.text.find("phApp.ddo = ")
            try:
                data = json.JSONDecoder().raw_decode(page.text[i + len("phApp.ddo = "):])[0]
            except ValueError:
                break
            res = data.get("eagerLoadRefineSearch") or {}
            batch = (res.get("data") or {}).get("jobs") or []
            for j in batch:
                if j.get("jobId"):
                    jobs[str(j["jobId"])] = j
            start += len(batch)
            if not batch or start >= int(res.get("totalHits") or 0):
                break
    out = []
    for jid, j in jobs.items():
        slug = re.sub(r"[^a-z0-9]+", "-", (j.get("title") or "").lower()).strip("-")
        out.append(RawOffer(source="Site entreprise", title=j.get("title") or "", company=company,
                            location=j.get("cityStateCountry") or j.get("location") or "",
                            url=f"{parts.scheme}://{parts.netloc}{prefix}/job/{jid}/{slug}",
                            published=parse_day(j.get("postedDate")), contract=j.get("type"), ats="phenom",
                            job_id=jid, detail_read=False, text=j.get("descriptionTeaser") or ""))
    return out


def collect_occ(ctx: Context) -> list[RawOffer]:
    seen, out = set(), []
    for site in ("https://careers-fr.occstrategy.com/vacancies/vacancy-search-results.aspx",
                 "https://careers.occstrategy.com/vacancies/vacancy-search-results.aspx"):
        host = site.split("/")[2]
        for o in generic.collect(ctx, "eploy:" + host, site, "OC&C Strategy Consultants"):
            m = re.search(r"VacancyID=(\d+)", o.url)
            if not m or m.group(1) in seen:
                continue
            seen.add(m.group(1))
            slug = re.sub(r"[^a-z0-9]+", "-", o.title.lower()).strip("-")
            o.url, o.job_id = f"https://{host}/vacancies/{m.group(1)}/{slug}.html", m.group(1)
            out.append(o)
    return out


CUSTOM = {
    "Oliver Wyman": lambda ctx: phenom(ctx.fetcher, "", "Oliver Wyman",
                                       "https://careers.marsh.com/global/en/oliver-wyman-search") or [],
    "OC&C Strategy Consultants": collect_occ,
}


def firm_of(e: Employer) -> Firm:
    return e.cabinet or Firm(row=0, name=e.name, tier=e.categorie, aliases=e.aliases, site_carriere=e.site_carriere,
                             ats=e.ats, identifiant_ats=e.ident)


def collect_employer(e: Employer, fetcher: Fetcher, browser: Browser | None) -> tuple[list[RawOffer], str]:
    """(annonces, comment elles ont été lues). Essaie le logiciel détecté, puis la page carrière connue, puis la page
    trouvée par la détection, lues comme un site maison (Phenom reconnu au passage). SourceError si rien n'a pu être lu."""
    ctx = make_ctx(fetcher, browser, e)
    if e.name in CUSTOM:
        return CUSTOM[e.name](ctx), "connecteur propre au cabinet"
    ats = (e.ats or "").lower()
    if ats == "wttj" and "welcometothejungle" in (e.site_carriere or "welcometothejungle"):
        raise SourceError("Welcome to the Jungle : offres lues par le plan du site WTTJ (étape dédiée)")
    if ats == "consultor":
        raise SourceError(EXCLUDED_ATS[ats])
    tries: list[tuple[str, str | None, str | None]] = []  # (ats, identifiant, page)
    if ats in BOARD_ADAPTERS and e.ident:
        tries.append((ats, e.ident, e.site_carriere))
    elif ats == "generic" and e.ident and e.ident != "site maison":
        tries.append(("generic", e.ident, e.site_carriere))
    for page in dict.fromkeys(u for u in (e.careers, e.site_carriere) if u):
        if "welcometothejungle" not in page:
            tries.append(("generic", None, page))
    if not tries:
        raise SourceError("page carrière introuvable depuis le site officiel" + (f" ({e.detection})" if e.detection else ""))
    errors: list[str] = []
    for kind, ident, page in tries:
        try:
            if kind == "generic" and ident is None:
                offers = phenom(fetcher, page, e.name, browser=browser)
                if offers:
                    return offers, "Phenom"
            firm = firm_of(e).model_copy(update={"site_carriere": page, "ats": kind, "identifiant_ats": ident})
            key = f"{kind}:{ident.lower()}" if ident else f"generic:{e.name}:{page}"
            own = SELECTORS.get(e.name)
            paged = kind == "generic" and ident is None and not (own and (own.get("url") or own.get("urls")))
            if paged:  # site maison : toutes les pages de la liste, pas seulement la première
                pages = all_list_pages(ctx, page)
                if len(pages) > 1:
                    SELECTORS[e.name] = {**(own or {}), "urls": pages}
            try:
                res = P.collect(P.Source(key, f"{kind} {ident or page}", "board" if kind in BOARD_ADAPTERS else "generic",
                                         [firm], kind, ident), ctx)
            finally:
                if paged:
                    if own is None:
                        SELECTORS.pop(e.name, None)
                    else:
                        SELECTORS[e.name] = own
            if not res.ok:
                errors.append(res.error or "erreur inconnue")
                continue
            if res.raw:
                how = kind if kind in BOARD_ADAPTERS else f"site maison{' (' + ident + ')' if ident else ''}"
                return res.raw, how + ("" if page == e.site_carriere or kind in BOARD_ADAPTERS else f" via {page}")
            errors.append(f"aucune annonce sur {page or ident}")
        except SourceError as exc:
            errors.append(str(exc))
    if all(x.startswith("aucune annonce") for x in errors):
        return [], "aucune annonce publiée"
    raise SourceError(" ; ".join(dict.fromkeys(errors))[:400])


# --- JobTeaser : offres publiées par les employeurs de la liste (Chanel, Eurazeo, Bouygues… y publient) ----------------
JT_QUERIES = ["stratégie", "strategy", "conseil en stratégie", "M&A", "fusions acquisitions", "corporate development",
              "transaction services", "due diligence", "corporate finance", "chief of staff", "bras droit",
              "founder associate", "business analyst", "private equity", "venture capital", "investissement",
              "relations investisseurs", "family office", "transformation", "consultant", "conseil", "business development",
              "projets stratégiques", "chargé de mission"]
JT_PAGES = 3


def jobteaser(fetcher: Fetcher, emps: list[Employer]) -> tuple[list[tuple[Employer, RawOffer]], str]:
    """Recherche JobTeaser (stages, Île-de-France) par mots-clés ; chaque carte est rattachée à un employeur de la liste
    par son nom (égalité ou proximité forte), sinon à une entreprise « hors liste ». Page refusée (anti-robot) : rien
    n'est contourné.
    Adresse dans la forme que le robots.txt de JobTeaser autorise : « ?locale=fr » en premier, « page » en dernier
    (« Allow: /*/job-offers?locale=* », « Disallow: /*/job-offers?locale=*&page=*&* ») ; l'ancienne forme (« ?q=… »)
    tombait sous « Disallow: /*?* » : c'est pour ça que JobTeaser était refusé jusqu'au 06/12/2026."""
    from selectolax.parser import HTMLParser
    from pipeline.dedup import match_cabinet
    firms = [Firm(row=i, name=e.name, aliases=e.aliases) for i, e in enumerate(emps)]
    by_row = {i: e for i, e in enumerate(emps)}
    out, seen, refused, pages = [], set(), 0, 0
    outside: dict[str, Employer] = {}
    for q in JT_QUERIES:
        for n in range(1, JT_PAGES + 1):
            url = (f"https://www.jobteaser.com/fr/job-offers?locale=fr&q={quote(q)}&contract=internship"
                   f"&localized_location={quote('Île-de-France')}" + (f"&page={n}" if n > 1 else ""))
            page = fetcher.get(url)
            pages += 1
            if not page.ok:
                refused += 1
                break
            found = 0
            for a in HTMLParser(page.text).css("a"):
                href = a.attributes.get("href") or ""
                if not re.search(r"/job-offers/[0-9a-f]{8}-", href):
                    continue
                full = href if href.startswith("http") else "https://www.jobteaser.com" + href.split("?")[0]
                if full in seen:
                    continue
                seen.add(full)
                found += 1
                title = a.text(separator=" ", strip=True)
                card, text = a, ""
                for _ in range(7):  # remonter jusqu'à la carte (un seul « il y a », sinon on déborde sur la voisine)
                    card = card.parent
                    if card is None:
                        break
                    candidate = card.text(separator=" ", strip=True)
                    if candidate.count("il y a") > 1:
                        break
                    text = candidate
                    if "il y a" in text:
                        break
                company = text.split(title, 1)[0].strip() if title and title in text else ""
                half = company[: len(company) // 2].strip()
                company = half if half and company.replace(half, "", 1).strip() == half else company
                firm = match_cabinet(company, firms) if company else None
                if firm is None:  # entreprise hors liste : gardée, notée « à classer »
                    key = company or "?"
                    e_out = outside.get(key) or outside.setdefault(key, Employer(
                        name=company or "Entreprise non lue (JobTeaser)", categorie=B.CATEGORIE, signal=B.SIGNAL,
                        ats="jobteaser", detection="JobTeaser", listes=["jobteaser"]))
                after = text.split(title, 1)[1] if title and title in text else text
                ago = re.search(r"il y a (\d+) (heures?|jours?|semaines?|mois)", text)
                published = None
                if ago:
                    k, unit = int(ago.group(1)), ago.group(2)
                    published = TODAY - timedelta(days=0 if unit.startswith("heure") else
                                                  k * (7 if unit.startswith("semaine") else 30 if unit == "mois" else 1))
                loc = re.search(r"mois\s+(.+?)\s+(?:Candidature simplifiée\s+)?il y a", after)
                dur = re.search(r"Stage\s+([\d à]+mois)", after)
                out.append((by_row[firm.row] if firm is not None else e_out, RawOffer(
                    source="JobTeaser", title=title, url=full, company=company, location=loc.group(1) if loc else None,
                    published=published, contract=f"Stage {dur.group(1)}" if dur else "Stage", ats="jobteaser",
                    job_id=full.rsplit("/", 1)[-1][:36], detail_read=False)))
            if not found:
                break
    mine = sum(1 for e, _ in out if e.categorie != B.CATEGORIE)
    note = (f"{pages} page(s) de recherche lues : {mine} offre(s) d'employeurs de la liste, {len(out) - mine} "
            f"chez {len(outside)} entreprise(s) hors liste")
    if refused and refused == len(JT_QUERIES):
        note = "recherche JobTeaser refusée (anti-robot ou robots.txt), non contournée"
    return out, note


# --- lecture d'une offre ---------------------------------------------------------------------------------------------
REFUS_MAX = 5  # après 5 refus nets (401, 403) d'affilée, on n'ouvre plus les fiches de ce site pendant ce passage
REFUS: dict[str, int] = {}


def site_refuse(url: str) -> bool:
    """Welcome to the Jungle sert son plan du site au robot, mais refuse ses fiches (403, vérifié le 24/12/2026) : on ne
    redemande pas 600 fois. L'offre reste dans la liste avec son titre et son lien, la fiche se lit dans un navigateur."""
    return REFUS.get(host_of(url), 0) >= REFUS_MAX


def enrich(o: RawOffer, fetcher: Fetcher, browser: Browser | None = None) -> None:
    """Texte, lieu et date de publication depuis la page de l'offre (JSON-LD, sinon HTML)."""
    if o.detail_read and len(o.text or "") >= 300:
        return
    if o.ats == "workday" and "/wday/cxs/" not in o.url and B.workday_detail(o, fetcher):
        return  # page Workday publique = coquille JavaScript : l'API du même site donne le texte
    if site_refuse(o.url):
        o.extra["page"] = "le site refuse le robot (403) : fiche à lire dans un navigateur"
        return
    page = browser.render(o.url, max_age=DETAIL_MAX_AGE) if browser is not None else fetcher.get(o.url, max_age=DETAIL_MAX_AGE)
    if page.status in (401, 403):
        REFUS[host_of(o.url)] = REFUS.get(host_of(o.url), 0) + 1
    elif page.ok:
        REFUS.pop(host_of(o.url), None)
    if not page.ok:
        o.extra["page"] = page.describe()
        return
    d = detail_from_page(page)
    # WTTJ (plan du site) : l'intitulé provisoire vient de l'adresse, sans accents : celui de la page le remplace
    if d["title"] and len(d["title"]) > 3 and (not o.title or len(o.title.split()) <= 2 or o.ats == "wttj"):
        o.title = d["title"]
    o.location = o.location or d["location"]
    o.published = o.published or d["published"]
    o.contract = o.contract or d["contract"]
    if len(d["text"] or "") > len(o.text or ""):
        o.text = d["text"]
    o.detail_read = True


def start_columns(title: str, text: str) -> dict:
    cols = L.text_columns(text or "")
    # « … as of February 2027 » dans l'intitulé : il prime sur une autre date lue dans le texte
    if cols["depart"] == "Non" and any(int(y) == 2027 and L.month_num(mo) in (2, 3, 4) for mo, y in MONTH_YEAR.findall(title or "")):
        cols.update(depart="Oui", depart_raison="début annoncé entre février et avril (intitulé)", debut_tel_quel=f"intitulé : {title}"[:160])
    if cols["depart"] == "Inconnu":  # « Stage Stratégie – Mars 2027 » : le mois de l'intitulé compte
        for mo, y in MONTH_YEAR.findall(title or ""):
            m = L.month_num(mo)
            if not m:
                continue
            cols["debut_tel_quel"] = cols["debut_tel_quel"] or f"intitulé : {mo} {y}"
            if (int(y), m) < (TODAY.year, TODAY.month):
                cols["depart"], cols["depart_raison"] = "Non", f"début annoncé en {L.MONTH_NAME[m]} {y}, déjà passé"
            elif int(y) == 2027 and m in (2, 3, 4):
                cols["depart"], cols["depart_raison"] = "Oui", "début annoncé entre février et avril (intitulé)"
            else:
                cols["depart"], cols["depart_raison"] = "Non", f"début annoncé en {L.MONTH_NAME[m]} {y} (intitulé)"
            break
    return cols


MISSIONS = re.compile(r"(?:vos|tes|les|nos)?\s*(?:principales\s+)?missions?\b|votre r[ôo]le|ton r[ôo]le|au quotidien|"
                      r"what you.ll do|what you will do|your role|responsibilities|vous serez amen|vous participerez", re.I)


def extrait(text: str, taille: int = 900) -> str:
    """Le passage de l'annonce qui dit ce qu'on fait (missions), pour trier sans rouvrir chaque page."""
    t = re.sub(r"\s+", " ", text or "").strip()
    m = MISSIONS.search(t, min(200, len(t) // 4)) or MISSIONS.search(t)
    start = m.start() if m else 0
    return t[start:start + taille]


def verdict(e: Employer, o: RawOffer) -> tuple[dict | None, str]:
    """(ligne de l'onglet Offres ciblées, ou None + motif)."""
    o.title = re.sub(r"^\s*(?:ajouter aux|supprimer des) favoris\s*:\s*", "", o.title or "", flags=re.I)
    title, text = o.title.strip(), o.text or ""
    if SPONTANEOUS.search(title):
        return None, "candidature spontanée"
    why, note = classify_internship(title, text, o.contract)
    if why:
        return None, why
    if SUMMER.search(title):
        return None, "stage d'été (court)"
    why = stale_vintage(title)
    if why:
        return None, why
    role, why = role_of(title, text, e.cabinet, [e.name, *e.aliases], e.categorie)
    if role is None:
        return None, why
    lieu, how = place_of(o)
    if lieu is None:
        return None, how
    if Z.reserve_aux_nationaux(title):
        return None, "réservé aux ressortissants du pays (Saudi / UAE nationals)"
    if ETUDES_LOCALES.search(text):
        return None, "réservé aux étudiants d'une université locale (Golfe)"
    if how == ZONE_SUR:  # hors Île-de-France : conseil, stratégie, business analyst… mais pas la finance (Yanis, 25/12)
        if LX.finance_seule(title):
            return None, "finance hors Île-de-France (pas demandé)"
        if e.cabinet is not None and LX.role(title, "", [e.name, *e.aliases])[0] is None:
            return None, "hors cible hors Île-de-France (cabinet)"
    if lieu == "non indiqué" and e.name in GLOBAL_BOARDS and not re.search(r"paris|france", title, re.I):
        return None, "lieu non indiqué sur un site carrière mondial"
    dur = L.duration_phrase(text) or (o.contract or "")
    months = [int(x) for x in re.findall(r"\b(\d{1,2})\s*(?:mois|months?)", dur)]
    weeks = [int(x) for x in re.findall(r"\b(\d{1,2})\s*(?:semaines|weeks)", dur)]
    if ((months and max(months) <= 3) or (weeks and max(weeks) <= 13)) and not DUREE_MINI.search(text):
        return None, "stage de 3 mois ou moins"
    for mo, y in MONTH_YEAR.findall(title):
        m = L.month_num(mo)
        if m and (int(y), m) < (TODAY.year, TODAY.month):
            return None, f"début daté dans l'intitulé déjà passé ({mo} {y})"
    cols = start_columns(title, text)
    if cols["depart"] == "Non" and "déjà passé" in cols["depart_raison"]:
        return None, cols["depart_raison"]
    signal = max(0, min(100, e.signal - (ADJACENT_MALUS if role == "Adjacent" else 0)))
    lu = "" if NF.page_de_liste(o.url) else text  # le texte d'une page d'accueil n'est pas celui de la fiche : pas de note
    nf = NF.note_fiche(e.name, title, lu)
    return {"note_fiche": nf.note, "note_etat": nf.etat, "note_priorite": nf.priorite, "note_pourquoi": nf.pourquoi,
            "repris_du": (o.extra or {}).get("repris_du") or "",
            "entreprise": e.name, "categorie": e.categorie, "signal": signal, "role": role, "intitule": title,
            "lieu": lieu if lieu != "non indiqué" else "non indiqué (à vérifier)", "publiee": o.published, "lien": o.url,
            "ats": o.ats or e.ats or "", "texte_lu": bool(lu.strip()), "note": note or "", "duree": dur,
            "extrait": extrait(lu), **cols}, ""


def add_wttj(emps: list[Employer], raw: list[tuple[Employer, RawOffer]], coverage: dict[str, dict], fetcher) -> None:
    """Welcome to the Jungle par son plan du site (scripts/wttj.py) : offres rattachées à un employeur de la liste
    par le nom de l'entreprise, sinon « hors liste »."""
    print("ÉTAPE Welcome to the Jungle : plan du site publié pour les robots", flush=True)
    try:
        found = W.collect(fetcher, TODAY)
    except Exception as exc:  # noqa: BLE001 — WTTJ en panne n'arrête pas l'extraction
        found = W.Found(f"erreur {type(exc).__name__} : {exc}")
    print(f"  {found.note}", flush=True)
    if found.ecartes:  # pour élargir le lexique : stages dont aucun mot n'est connu, sur la page des journaux
        uniques = sorted(set(found.ecartes))
        print(f"INTITULÉS SANS MOT CONNU : {len(uniques)} (400 au plus)", flush=True)
        for t in uniques[:: max(1, len(uniques) // 400)][:400]:
            print(f"  ? {t}", flush=True)
    status = "lu" if found.offers else "non lu"
    old = R.charger(WTTJ_LAST)
    if found.offers and not (TEST or ONLY):
        R.ecrire(WTTJ_LAST, {"jour": TODAY.isoformat(), "offres": found.offers})
    elif not found.offers and R.recente(old, TODAY):
        found.offers = old["offres"]
        status = f"repris du {old['jour'][8:]}/{old['jour'][5:7]}"
        print(f"  {len(found.offers)} offre(s) reprises de la dernière bonne lecture ({old['jour']})", flush=True)
    coverage["Welcome to the Jungle (plan du site)"] = {
        "statut": status, "categorie": "Source", "comment": found.note,
        "erreur": "" if found.offers else found.note, "annonces": len(found.offers), "site": W.INDEX}
    keys: dict[str, Employer] = {}
    for e in emps:
        for n in [e.name, *e.aliases]:
            keys.setdefault(B.squash(n), e)
    pseudo: dict[str, Employer] = {}
    mine: dict[str, int] = {}
    for f in found.offers:
        slug = re.sub(r"^(?:groupe|group|le-groupe)-", "", f["company_slug"])
        sq = re.sub(r"(?:-?\d+|-france|-fr|-group|-groupe)+$", "", slug).replace("-", "")
        e = keys.get(sq) or next((x for k, x in keys.items() if len(k) >= 5 and len(sq) >= 5
                                  # « rocher » n'est pas Roche : au moins 3 lettres d'écart (« sncfconnecttech »)
                                  and abs(len(k) - len(sq)) >= 3 and (sq.startswith(k) or k.startswith(sq))), None)
        name = e.name if e else f["company_slug"].replace("-", " ").title()
        o = RawOffer(source=W.SOURCE, title=f["title"], url=f["url"], company=name, location=f["city"], ats="wttj",
                     job_id=f["url"].rsplit("/", 1)[-1][:80], detail_read=False)
        if e is None:
            e = pseudo.get(name) or pseudo.setdefault(name, Employer(
                name=name, categorie=B.CATEGORIE, signal=B.SIGNAL, ats="wttj", detection="WTTJ", listes=["wttj"]))
        else:
            mine[e.name] = mine.get(e.name, 0) + 1
        raw.append((e, o))
    for name, n in mine.items():
        c = coverage.setdefault(name, {"statut": "non lu", "comment": "", "erreur": "", "annonces": 0})
        c["comment"] = (c.get("comment") or "") + f" + {n} via WTTJ"
        if not have(c):
            c["statut"] = "WTTJ seul"
    print(f"  {sum(mine.values())} offre(s) d'employeurs de la liste, "
          f"{len(found.offers) - sum(mine.values())} chez {len(pseudo)} entreprise(s) hors liste", flush=True)


def add_iagora(emps: list[Employer], raw: list[tuple[Employer, RawOffer]], coverage: dict[str, dict], fetcher) -> None:
    """iAgora : stages à Luxembourg, Bruxelles, Genève, Dubaï, Riyad et Casablanca (scripts/iagora.py)."""
    print("ÉTAPE iAgora : stages par ville hors de France", flush=True)
    try:
        lu = I.collect(fetcher, detail_from_page)
    except Exception as exc:  # noqa: BLE001 — iAgora en panne n'arrête pas l'extraction
        lu = I.Lu(f"erreur {type(exc).__name__} : {exc}")
    print(f"  {lu.note}", flush=True)
    coverage["iAgora (stages par ville)"] = {"statut": "lu" if lu.offres else "non lu", "categorie": "Source",
                                             "comment": lu.note, "erreur": "" if lu.offres else lu.note,
                                             "annonces": len(lu.offres), "site": I.BASE}
    keys = {B.squash(n): e for e in reversed(emps) for n in [e.name, *e.aliases]}
    pseudo: dict[str, Employer] = {}
    for f in lu.offres:
        name = f["company"] or "Entreprise non montrée (iAgora)"
        if "oliver wyman" in f["title"].lower():  # publié par sa maison mère (Marsh McLennan, MMC)
            name = "Oliver Wyman"
        name = {"Ernst and Young": "EY Consulting", "Lombardodier": "Lombard Odier"}.get(name, name)
        e = keys.get(B.squash(name)) or pseudo.setdefault(name, Employer(
            name=name, categorie=B.CATEGORIE, signal=B.SIGNAL, ats="iagora", detection="iAgora", listes=["iagora"]))
        raw.append((e, RawOffer(source=I.SOURCE, title=f["title"], url=f["url"], company=name, location=f["location"],
                                text=f["text"], published=f["published"], contract="Stage", ats="iagora",
                                job_id=f["id"], detail_read=f["lu"])))


def have(c: dict) -> bool:
    """Employeur lu aujourd'hui, ou repris de sa dernière bonne lecture."""
    return c.get("statut") == "lu" or str(c.get("statut")).startswith("repris")


def carry_over(emps: list[Employer], raw: list[tuple[Employer, RawOffer]], coverage: dict[str, dict]) -> None:
    """Employeur non lu aujourd'hui : ses offres de la dernière bonne lecture (7 jours au plus) ; employeur lu : sa
    lecture du jour devient la dernière bonne."""
    last = R.charger(LAST_GOOD)
    today = {}
    for e, o in raw:
        today.setdefault(e.name, []).append(o)
    kept = []
    for e in emps:
        c = coverage.get(e.name) or {}
        if c.get("statut") == "lu" and today.get(e.name):
            last[e.name] = {"jour": TODAY.isoformat(), "offres": [R.vers_dict(o) for o in today[e.name]]}
        elif (R.recente(last.get(e.name), TODAY) and not today.get(e.name)
              # non lu, ou lu mais vide alors qu'il avait encore plusieurs annonces ces derniers jours (site en panne)
              and (c.get("statut") == "non lu" or len(last[e.name]["offres"]) >= 5)):
            day = last[e.name]["jour"]
            back = [R.vers_offre(d, day) for d in last[e.name]["offres"]]
            raw.extend((e, o) for o in back)
            c.update({"statut": f"repris du {day[8:]}/{day[5:7]}", "annonces": len(back)})
            kept.append(f"{e.name} ({day[8:]}/{day[5:7]})")
    if not (TEST or ONLY):
        R.ecrire(LAST_GOOD, {k: v for k, v in last.items() if R.recente(v, TODAY)})
    if kept:
        print(f"ÉTAPE reprise : {len(kept)} employeur(s) non lus aujourd'hui, repris de leur dernière bonne lecture : "
              + ", ".join(kept[:30]), flush=True)


def recent(day: str | None, days: int) -> bool:
    try:
        return bool(day) and (TODAY - date.fromisoformat(day)).days < days
    except ValueError:
        return False


NAV_BLOQUE = "bloqué "  # devant la date : le site a figé le navigateur, il n'était pas seulement vide


def nav_a_sauter(note: str | None, derniere: dict | None) -> bool:
    """Site à ne pas rouvrir au navigateur pendant quelques jours. Un site lu avec succès ces derniers jours est rouvert
    même s'il a répondu vide une fois : une seule réponse vide faisait perdre une semaine de lecture."""
    if (note or "").startswith(NAV_BLOQUE):
        return recent(note[len(NAV_BLOQUE):], NAV_EMPTY_DAYS)
    return recent(note, NAV_EMPTY_DAYS) and not R.recente(derniere, TODAY)


def add_public_base(emps: list[Employer], raw: list[tuple[Employer, RawOffer]], coverage: dict[str, dict]) -> None:
    """Base publique job-board-data (voir scripts/base_publique.py) : offres des employeurs de la liste que notre robot
    n'a pas pu lire aujourd'hui, et offres des entreprises absentes de la liste. Aucune requête réseau."""
    print("ÉTAPE base publique : copie du jour de job-board-data (aucun site visité en plus)", flush=True)
    base = B.load(today=TODAY)
    print(f"  {base.note}", flush=True)
    coverage["Base publique (job-board-data)"] = {"statut": "lu" if base.ok else "non lu", "categorie": "Source",
                                                  "erreur": "" if base.ok else base.note, "comment": base.note,
                                                  "annonces": len(base.records), "site": B.SITE}
    if not base.records:
        return
    by_key: dict[str, Employer] = {}
    by_name: dict[str, Employer] = {}
    for e in emps:
        for k in B.keys_of_employer(e.ats, e.ident):
            by_key.setdefault(k, e)
        for n in [e.name, *e.aliases]:
            by_name.setdefault(B.squash(n), e)
    pseudo: dict[str, Employer] = {}
    fallback: dict[str, int] = {}
    skipped = 0
    for r in base.records:
        name = B.display_name(r)
        # le nom (table NAMES, précise au site Workday près) d'abord, puis l'identifiant du logiciel détecté
        e = by_name.get(B.squash(name)) or next((by_key[k] for k in B.keys_of_record(r) if k in by_key), None)
        o = RawOffer(source=B.SOURCE, title=r.get("title") or "", url=r["url"], company=name,
                     location=r.get("location"), ats=(r.get("ats") or "").lower() or None,
                     job_id=r["url"].rstrip("/").rsplit("/", 1)[-1][:80], published=B.day_of(r.get("updated_at")),
                     detail_read=False, extra={"base_vue_le": (r.get("first_seen") or "")[:10]})
        if e is not None:
            c = coverage.get(e.name) or {}
            if c.get("statut") == "lu" and c.get("annonces"):
                skipped += 1  # notre lecture de cet employeur a marché : elle prime (texte complet, filtres du cabinet)
                continue
            fallback[e.name] = fallback.get(e.name, 0) + 1
            raw.append((e, o))
            continue
        pe = pseudo.get(name)
        if pe is None:
            pe = pseudo[name] = Employer(name=name, categorie=B.CATEGORIE, signal=B.SIGNAL, ats=o.ats,
                                         site_carriere=None, detection="base publique", listes=["base publique"])
        raw.append((pe, o))
    for name, n in fallback.items():
        c = coverage.setdefault(name, {"statut": "non lu", "comment": "", "erreur": "", "annonces": 0})
        c["comment"] = (c.get("comment") or "") + f" + {n} via la base publique"
        if not have(c):
            c["statut"] = "base publique seule"
    print(f"  {sum(fallback.values())} offre(s) pour {len(fallback)} employeur(s) de la liste non lus aujourd'hui, "
          f"{sum(1 for _ in raw if _[0].categorie == B.CATEGORIE)} chez {len(pseudo)} entreprise(s) hors liste ; "
          f"{skipped} déjà couvertes par notre lecture", flush=True)


# --- run -------------------------------------------------------------------------------------------------------------
def _on_stop(signum, frame) -> None:  # noqa: ARG001
    """Signal de la limite de temps (timeout --signal=INT) : au premier, on arrête de lire et on écrit le tableau avec
    ce qui est collecté ; au second, arrêt immédiat."""
    if STOP.is_set():
        raise KeyboardInterrupt
    STOP.set()
    print("ARRÊT DEMANDÉ (limite de temps du passage) : lecture arrêtée, le tableau est écrit avec ce qui est collecté",
          flush=True)


def main() -> None:
    signal.signal(signal.SIGINT, _on_stop)
    started = time.monotonic()
    emps = load_employers()
    print(f"ÉTAPE liste : {len(emps)} employeur(s) ({sum(e.cabinet is not None for e in emps)} cabinets du tracker). "
          "Pages d'offres déjà lues gardées 14 jours : seules les nouvelles sont ouvertes.", flush=True)
    seeds = load_seeds(ROOT / "config" / "sites.yaml")
    extra_ca = {host_of(s.site): ROOT / s.tls_intermediaire for s in seeds.values()
                if s.tls_intermediaire and s.site and (ROOT / s.tls_intermediaire).exists()}
    for s in seeds.values():
        if s.tls_intermediaire and s.site and not (ROOT / s.tls_intermediaire).exists():
            print(f"  (certificat {s.tls_intermediaire} absent : {host_of(s.site)} lu sans lui, il peut échouer)")
    fetcher = PoliteFetcher(State(ROOT / "data" / "state.sqlite"), max_age=timedelta(hours=10), refresh=FRESH, extra_ca=extra_ca)
    browser = Browser(fetcher) if USE_BROWSER else None
    coverage: dict[str, dict] = {}
    raw: list[tuple[Employer, RawOffer]] = []
    try:
        detect(emps, fetcher, browser)

        print(f"ÉTAPE collecte : {len(emps)} employeur(s)", flush=True)
        retry: list[Employer] = []

        def one(e: Employer, br: Browser | None) -> tuple[Employer, list[RawOffer], str, str | None]:
            t0 = time.monotonic()
            if over_budget():
                return e, [], "", "temps du passage écoulé (repris au prochain passage)"
            if (e.detection or "").startswith("détection pas encore faite"):
                return e, [], "", "site carrière pas encore détecté (prochain passage)"
            cap = SITE_CAP_S * (3 if (e.ats or "").lower() == "workday" else 1)  # Workday va moins vite
            SITE.deadline = t0 + cap if cap else None
            SITE.partial = False
            try:
                offers, how = collect_employer(e, fetcher, br)
                if getattr(SITE, "partial", False):
                    how += f", liste partielle (coupé à {SITE_CAP_S / 60:.0f} min)"
                return e, offers, f"{how} ({time.monotonic() - t0:.0f} s)", None
            except SourceError as exc:
                return e, [], "", str(exc)
            except Exception as exc:  # un employeur en échec n'arrête pas le balayage
                return e, [], "", f"{type(exc).__name__} : {exc}"
            finally:
                SITE.deadline = None

        def record(e: Employer, offers: list[RawOffer], how: str, err: str | None, n: int, total: int) -> None:
            coverage[e.name] = {"statut": "lu" if err is None else "non lu", "comment": how, "erreur": err or "",
                                "annonces": len(offers)}
            raw.extend((e, o) for o in offers)
            print(f"  [{n}/{total}] {e.name} : " + (f"{len(offers)} annonce(s), {how}" if err is None else f"non lu ({err})"),
                  flush=True)

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:  # 1 requête/s par domaine quel que soit le nombre de fils
            shared = [e for e in emps if (e.ats or "").lower() == "workday"]
            futures = [pool.submit(one, e, None) for e in emps if e not in shared]
            line = ThreadPoolExecutor(max_workers=1)  # Workday : une seule file pour tous ses employeurs
            futures += [line.submit(one, e, None) for e in shared]
            print(f"  {len(shared)} employeur(s) Workday lus l'un après l'autre, à part", flush=True)
            for n, fut in enumerate(as_completed(futures), 1):
                e, offers, how, err = fut.result()
                generic_like = (e.ats or "generic") in ("generic", "none") and e.name not in CUSTOM
                if browser is not None and generic_like and e.site_carriere and (err is not None or not offers):
                    retry.append(e)
                record(e, offers, how, err, n, len(emps))
        nav_empty = json.loads(NAV_EMPTY.read_text(encoding="utf-8")) if NAV_EMPTY.exists() else {}
        last_good = R.charger(LAST_GOOD)
        skipped = [e for e in retry if nav_a_sauter(nav_empty.get(e.name), last_good.get(e.name))]
        retry = [e for e in retry if e not in skipped]
        if skipped:
            print(f"  navigateur : {len(skipped)} site(s) restés vides au navigateur il y a moins de {NAV_EMPTY_DAYS} jours, "
                  "non rouverts (revus chaque semaine)", flush=True)
        if retry:
            print(f"ÉTAPE navigateur : {len(retry)} site(s) maison relus avec Playwright", flush=True)
            # relecture dans un fil à part, avec son propre Chromium (Playwright est lié au fil qui l'a lancé) : un
            # appel Playwright bloqué ne retient plus le passage (passage du 16/12 : bloqué 4 h 30 sur un site, puis
            # tué sans tableau). Au-delà de la limite par site + 2 min, l'étape est abandonnée et le passage continue.
            nav_wait = (SITE_CAP_S or 600) + 120
            todo_nav, n, stuck = list(retry), 0, 0

            def nav_worker(sites: list[Employer], results: queue.Queue, quit_nav: threading.Event) -> None:
                br = Browser(fetcher)
                try:
                    for e in sites:
                        if quit_nav.is_set() or over_budget():
                            break
                        results.put(("début", e, None))
                        try:
                            res = one(e, br)
                        except BaseException as exc:  # noqa: BLE001
                            res = (e, [], "", f"{type(exc).__name__} : {exc}")
                        results.put(("fin", e, res))
                finally:
                    results.put(("fini", None, None))
                    try:
                        br.close()
                    except Exception:  # noqa: BLE001
                        pass

            while todo_nav and not over_budget():
                # un fil et un Chromium neufs après chaque blocage : du 20/12 au 24/12, Hermès bloqué faisait perdre
                # chaque jour la relecture des 56 sites suivants
                results: queue.Queue = queue.Queue()
                quit_nav = threading.Event()
                threading.Thread(target=nav_worker, args=(list(todo_nav), results, quit_nav), name="navigateur",
                                 daemon=True).start()
                current, blocked = None, False
                while True:
                    try:
                        kind, e, res = results.get(timeout=nav_wait)
                    except queue.Empty:
                        quit_nav.set()
                        blocked = True
                        break
                    if kind == "fini":
                        break
                    if kind == "début":
                        current = e
                        if STOP.is_set():
                            quit_nav.set()
                        continue
                    n += 1
                    todo_nav = [x for x in todo_nav if x is not e]
                    e2, offers, how, err = res
                    if offers:
                        nav_empty.pop(e.name, None)
                    elif not (err and "anti-robot" in err):
                        nav_empty[e.name] = TODAY.isoformat()
                    if offers or err is None:
                        raw[:] = [(x, o) for x, o in raw if x is not e]
                        record(e2, offers, how + " (navigateur)", err, n, len(retry))
                    else:
                        print(f"  [{n}/{len(retry)}] {e.name} : toujours rien ({err})", flush=True)
                if not blocked or current is None:
                    break
                stuck += 1
                nav_empty[current.name] = NAV_BLOQUE + TODAY.isoformat()  # revu dans une semaine
                todo_nav = [x for x in todo_nav if x is not current]
                print(f"  navigateur bloqué plus de {nav_wait / 60:.0f} min sur {current.name} : site sauté, "
                      f"{len(todo_nav)} site(s) encore à relire", flush=True)
                if stuck >= NAV_STUCK_MAX:
                    print(f"  {stuck} blocages : relecture navigateur arrêtée pour ce passage", flush=True)
                    break
        if not (TEST or ONLY):
            NAV_EMPTY.write_text(json.dumps(nav_empty, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")

        # coupure réseau passagère : robots.txt « injoignable » interdit tout l'hôte pour le reste du passage ; on
        # oublie ces robots.txt et on réessaie une fois les employeurs concernés, après une pause
        net = ("erreur réseau", "injoignable", "Timeout")
        again = [e for e in emps if coverage.get(e.name, {}).get("statut") == "non lu"
                 and any(k in (coverage[e.name].get("erreur") or "") for k in net)]
        if again and not over_budget():
            print(f"ÉTAPE nouvel essai : {len(again)} employeur(s) en erreur réseau, après 60 s de pause", flush=True)
            time.sleep(60)
            for origin in list(fetcher.robots_unreachable):
                fetcher._robots.pop(origin, None)
            fetcher.robots_unreachable.clear()
            with ThreadPoolExecutor(max_workers=4) as pool:
                futures = [pool.submit(one, e, None) for e in again]
                for n, fut in enumerate(as_completed(futures), 1):
                    e, offers, how, err = fut.result()
                    if err is None or offers:
                        raw[:] = [(x, o) for x, o in raw if x is not e]
                        record(e, offers, how + " (2e essai)", err, n, len(again))
                    else:
                        print(f"  [{n}/{len(again)}] {e.name} : toujours non lu ({err[:150]})", flush=True)

        carry_over(emps, raw, coverage)
        add_public_base(emps, raw, coverage)
        if not over_budget():
            add_wttj(emps, raw, coverage, fetcher)
        if not over_budget():
            add_iagora(emps, raw, coverage, fetcher)

        print("ÉTAPE JobTeaser : offres publiées par ces employeurs sur JobTeaser", flush=True)
        try:
            jt, jt_note = jobteaser(fetcher, emps) if not over_budget() else ([], "sautée : temps du passage écoulé")
        except Exception as exc:  # noqa: BLE001 — JobTeaser en panne n'arrête pas l'extraction
            jt, jt_note = [], f"erreur {type(exc).__name__} : {exc}"
        print(f"  {jt_note}", flush=True)
        raw.extend(jt)
        for e, _ in jt:
            if e.categorie == B.CATEGORIE:
                continue
            c = coverage.setdefault(e.name, {"statut": "non lu", "comment": "", "erreur": "", "annonces": 0})
            c["jobteaser"] = c.get("jobteaser", 0) + 1
        for c in coverage.values():
            if c.get("jobteaser"):
                c["comment"] = (c.get("comment") or "") + f" + {c['jobteaser']} via JobTeaser"
                if not have(c):
                    c["statut"] = "JobTeaser seul"

        print(f"ÉTAPE tri : {len(raw)} annonce(s)", flush=True)
        seen_keys: set[str] = set()
        uniq: list[tuple[Employer, RawOffer]] = []
        for e, o in raw:
            key = P.url_key(o.url) + ("#" + (o.job_id or "") if "?" in o.url or o.ats == "generic" else "")
            if o.url and key not in seen_keys:
                seen_keys.add(key)
                uniq.append((e, o))
        # offres à lire : intitulé dans le périmètre, lieu possiblement IDF, texte pas encore lu
        def worth_reading(e: Employer, o: RawOffer) -> bool:
            lieu = place_of(o)[0]
            if lieu is None:
                return False
            # grands boards mondiaux (Workday, Yello…) : sans lieu en Île-de-France, n'ouvrir que les vrais stages
            if o.ats in BIG_BOARDS and lieu in ("non indiqué", "France (à vérifier)") and not LX.is_stage(o.title or ""):
                return False
            return True
        to_read = [(e, o) for e, o in uniq
                   if (cabinet_prefilter(o.title) if e.cabinet is not None else in_scope_title(o.title, e.categorie, [e.name, *e.aliases]))
                   and worth_reading(e, o) and not (o.detail_read and len(o.text or "") >= 300)]
        print(f"ÉTAPE lecture : {len(to_read)} page(s) d'offres à ouvrir (le compteur avance par 50)", flush=True)
        done = [0]
        t_read = time.monotonic()

        def read_one(eo):
            if over_budget():
                return
            # limite du passage aussi pendant la lecture : une page bloquée (domaine lent, 429) ne retient plus le
            # passage au-delà du budget, et le tableau est écrit avant la limite dure (passage #20 : rien d'écrit)
            SITE.deadline = T0 + BUDGET_MIN * 60 if BUDGET_MIN > 0 else None
            try:
                enrich(eo[1], fetcher)
            except SiteTimeout:
                return
            finally:
                SITE.deadline = None
            with progress_lock:
                done[0] += 1
                if done[0] % 50 == 0 or done[0] == len(to_read):
                    print(f"  lecture : {done[0]}/{len(to_read)} ({(time.monotonic() - t_read) / 60:.0f} min)", flush=True)
        progress_lock = threading.Lock()
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            list(pool.map(read_one, to_read))
        if browser is not None:
            empty = [o for _, o in to_read if len(o.text or "") < 300 and "anti-robot" not in o.extra.get("page", "")
                     and not site_refuse(o.url)][:80]
            for o in empty:
                if over_budget():
                    break
                try:
                    enrich(o, fetcher, browser)
                except Exception:  # noqa: BLE001 — page illisible : l'offre reste avec ce qu'on sait
                    pass

        # pages d'offres non lues, par site et par raison : sans ça, 600 fiches Welcome to the Jungle sont restées sans
        # texte ni date de début du 06/12 au 24/12 sans que rien ne le dise
        missed: dict[tuple[str, str], int] = {}
        for _, o in to_read:
            if len(o.text or "") < 300:
                why = o.extra.get("page") or ("texte trop court" if o.detail_read else "pas ouverte (temps écoulé)")
                missed[(host_of(o.url), str(why)[:90])] = missed.get((host_of(o.url), str(why)[:90]), 0) + 1
        if missed:
            print(f"ÉTAPE fiches non lues : {sum(missed.values())}/{len(to_read)}", flush=True)
            for (host, why), n in sorted(missed.items(), key=lambda kv: -kv[1])[:15]:
                print(f"  {n} sur {host} : {why}", flush=True)
        coverage["Fiches ouvertes"] = {"statut": "lu", "categorie": "Source", "annonces": len(to_read) - sum(missed.values()),
                                       "comment": f"{sum(missed.values())} fiche(s) non lue(s) sur {len(to_read)}"}

        rows, everything, reasons = [], [], {}
        for e, o in uniq:
            row, why = verdict(e, o)
            internship = classify_internship(o.title or "", o.text or "", o.contract)[0] is None
            lieu, _ = place_of(o)
            if row is not None:
                rows.append(row)
            if internship and lieu is not None:
                everything.append({"entreprise": e.name, "categorie": e.categorie, "intitule": o.title, "lieu": lieu,
                                   "publiee": o.published, "lien": o.url,
                                   "selection": "Oui" if row is not None else f"Non : {why}", "texte_lu": bool((o.text or "").strip())})
            c = coverage.setdefault(e.name, {"annonces": 0}) if e.categorie != B.CATEGORIE else {}
            c["stages_idf"] = c.get("stages_idf", 0) + int(internship and lieu is not None)
            c["retenues"] = c.get("retenues", 0) + int(row is not None)
            reasons[why or "retenue"] = reasons.get(why or "retenue", 0) + 1

        # doublons dans une même entreprise (même offre publiée deux fois) : la plus renseignée reste
        order = {"Oui": 0, "Non": 1, "Inconnu": 2}
        final: list[dict] = []
        for r in sorted(rows, key=lambda r: (order[r["depart"]], not r["texte_lu"])):
            if any(f["entreprise"] == r["entreprise"] and same_title(f["intitule"], r["intitule"]) for f in final):
                continue
            final.append(r)

        seen = json.loads(SEEN.read_text(encoding="utf-8")) if SEEN.exists() else {}
        global FIRST_RUN
        FIRST_RUN = not seen
        for r in final:
            k = P.url_key(r["lien"])
            # heure de la première vue (UTC) : le message du matin prend les 24 dernières heures, sans trou ni doublon
            # quand il y a deux passages par jour ; les anciennes entrées n'ont que le jour
            r["vue_a"] = seen.get(k) or NOW
            r["vue_le"] = r["vue_a"][:10]
            if not (TEST or ONLY):
                seen.setdefault(k, NOW)
        if not (TEST or ONLY):
            SEEN.write_text(json.dumps(seen, ensure_ascii=False, indent=0), encoding="utf-8")

        for e in emps:
            c = coverage.setdefault(e.name, {"statut": "non lu", "erreur": "non traité", "annonces": 0})
            c.update({"categorie": e.categorie, "signal": e.signal, "ats": e.ats or "", "ident": e.ident or "",
                      "site": e.site_carriere or e.careers or e.site or "", "confiance": e.confiance,
                      "detection": e.detection})
        print("MOTIFS", dict(sorted(reasons.items(), key=lambda kv: -kv[1])), flush=True)
    finally:
        if browser is not None:
            browser.close()
        fetcher.close()

    write_xlsx(final, everything, coverage)
    # stages écartés sur leur intitulé, sans que la fiche ait été lue : écrits dans le journal, pour voir les trous du filet
    ecartees = [r for r in everything if not r.get("texte_lu") and re.match(
        r"Non : (?:rôle hors|hors périmètre|hors practice|hors cible|intitulé vague)", r["selection"])]
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps({"offres": final, "couverture": coverage, "ecartees": ecartees}, ensure_ascii=False, default=str, indent=1),
                        encoding="utf-8")
    lus = sum(c.get("statut") in ("lu", "JobTeaser seul", "WTTJ seul", "base publique seule")
              or str(c.get("statut")).startswith("repris") for c in coverage.values())
    feb_apr = sum(r["depart"] == "Oui" for r in final)
    print(f"TERMINÉ en {(time.monotonic() - started) / 60:.0f} min : {lus}/{len(coverage)} employeurs lus, "
          f"{len(final)} offres ciblées dont {feb_apr} avec un début février–avril -> {OUT_XLSX.relative_to(ROOT)}",
          flush=True)


# --- Excel -----------------------------------------------------------------------------------------------------------
HEAD_FILL = PatternFill("solid", fgColor="1F3864")
LINK = Font(color="0563C1", underline="single")


def sheet(wb: Workbook, title: str, cols: list[tuple[str, int]], first: bool = False):
    ws = wb.active if first else wb.create_sheet()
    ws.title = title
    ws.append([c for c, _ in cols])
    for j, (_, w) in enumerate(cols, 1):
        cell = ws.cell(1, j)
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), HEAD_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = "A2"
    return ws


def clean(values: list) -> list:
    return [ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in values]


def link(ws, row: int, col: int, url: str) -> None:
    if url and url.startswith("http"):
        ws.cell(row, col).hyperlink = url
        ws.cell(row, col).font = LINK


FIRST_RUN = False
OFFER_COLS = [
    ("Début février–avril", 11), ("Pourquoi", 32), ("Signal MBB /100", 9), ("Entreprise", 24), ("Catégorie", 18),
    ("Intitulé", 52), ("Rôle", 10), ("Début (tel qu'écrit)", 46), ("Durée (telle qu'écrite)", 32), ("Lieu", 20),
    ("Publiée le", 11), ("Vue la 1re fois le", 11), ("Accepte césure", 9), ("Lien", 40), ("Logiciel", 14)]
FILLS = {"Oui": PatternFill("solid", fgColor="E2F0D9"), "Non": PatternFill("solid", fgColor="FBE5D6")}


def offer_rows(ws, rows: list[dict]) -> None:
    for r in rows:
        ws.append(clean([r["depart"], r["depart_raison"], r["signal"], r["entreprise"], r["categorie"], r["intitule"],
                         r["role"], r["debut_tel_quel"], r["duree_telle_quelle"], r["lieu"], r["publiee"],
                         date.fromisoformat(r["vue_le"]), r["cesure"], r["lien"], r["ats"]]))
        i = ws.max_row
        for j in (11, 12):
            ws.cell(i, j).number_format = "dd/mm/yyyy"
        link(ws, i, 14, r["lien"])
        if r["depart"] in FILLS:
            ws.cell(i, 1).fill = FILLS[r["depart"]]
        for j in (2, 6, 8, 9):
            ws.cell(i, j).alignment = Alignment(wrap_text=True, vertical="top")
    ws.auto_filter.ref = f"A1:O{max(ws.max_row, 1)}"


def plain_problem(c: dict) -> str:
    err = (c.get("erreur") or c.get("comment") or "") + " " + (c.get("detection") or "")
    for pattern, text in [
        (r"anti-robot|HTTP 403|bloqué \(", "Le site bloque les robots : ouvre-le toi-même (un humain passe)"),
        (r"robots\.txt", "Le site interdit la lecture automatique (robots.txt) : ouvre-le toi-même"),
        (r"429|erreur réseau|Timeout|injoignable", "Erreur réseau ou trop de requêtes ce jour-là : réessayé au prochain passage"),
        (r"certificat TLS", "Certificat du site refusé : ouvre-le toi-même"),
        (r"page carrière introuvable", "Page carrière introuvable depuis le site officiel"),
        (r"aucune annonce", "Le robot ne voit aucune offre (site en JavaScript ou recherche obligatoire)"),
    ]:
        if re.search(pattern, err, re.I):
            return text
    return (c.get("erreur") or "")[:120] or "Rien de lisible"


def search_links(name: str) -> list[str]:
    return [f"https://www.google.com/search?q={quote(name + ' stage stratégie 2027')}",
            f"https://www.linkedin.com/jobs/search/?keywords={quote(name + ' stage')}&location=France",
            f"https://www.welcometothejungle.com/fr/jobs?query={quote(name + ' stage')}",
            f"https://www.jobteaser.com/fr/job-offers?q={quote(name)}"]


def write_xlsx(rows: list[dict], everything: list[dict], coverage: dict[str, dict]) -> None:
    wb = Workbook()
    order = {"Oui": 0, "Inconnu": 1, "Non": 2}
    rows = sorted(rows, key=lambda r: (order[r["depart"]], -r["signal"], -(r["publiee"].toordinal() if r["publiee"] else 0)))
    new = [r for r in rows if r["vue_le"] == TODAY.isoformat()] if not FIRST_RUN else []
    first = True
    if new:
        ws = sheet(wb, "Nouveautés du jour", OFFER_COLS, first=True)
        offer_rows(ws, new)
        first = False
    ws = sheet(wb, "Offres ciblées", OFFER_COLS, first=first)
    offer_rows(ws, rows)
    fills = FILLS

    ws = sheet(wb, "À voir à la main", [("Signal de base", 9), ("Entreprise", 26), ("Catégorie", 18), ("Problème", 52),
                                         ("Site", 40), ("Google", 12), ("LinkedIn", 12), ("Welcome to the Jungle", 14),
                                         ("JobTeaser", 12)])
    todo = [(n, c) for n, c in coverage.items()
            if c.get("statut") != "lu" or (not c.get("annonces") and (c.get("signal") or 0) >= 65)]
    for name, c in sorted(todo, key=lambda kv: (-(kv[1].get("signal") or 0), kv[0])):
        ws.append(clean([c.get("signal"), name, c.get("categorie"), plain_problem(c), c.get("site") or "",
                         "chercher", "chercher", "chercher", "chercher"]))
        i = ws.max_row
        link(ws, i, 5, c.get("site") or "")
        for j, u in zip((6, 7, 8, 9), search_links(name)):
            link(ws, i, j, u)
        ws.cell(i, 4).alignment = Alignment(wrap_text=True, vertical="top")
    ws.auto_filter.ref = f"A1:I{max(ws.max_row, 1)}"

    ws = sheet(wb, "Tous les stages IDF", [("Entreprise", 24), ("Catégorie", 18), ("Intitulé", 60), ("Lieu", 20),
                                           ("Publiée le", 11), ("Dans « Offres ciblées »", 45), ("Lien", 40)])
    for r in sorted(everything, key=lambda r: (r["entreprise"], r["intitule"] or "")):
        ws.append(clean([r["entreprise"], r["categorie"], r["intitule"], r["lieu"], r["publiee"], r["selection"], r["lien"]]))
        ws.cell(ws.max_row, 5).number_format = "dd/mm/yyyy"
        link(ws, ws.max_row, 7, r["lien"])
    ws.auto_filter.ref = f"A1:G{ws.max_row}"

    ws = sheet(wb, "Couverture", [("Entreprise", 26), ("Catégorie", 18), ("Signal de base", 9), ("Statut", 9),
                                  ("Annonces lues", 9), ("Stages IDF", 9), ("Retenues", 9), ("Logiciel", 14),
                                  ("Identifiant", 30), ("Page carrière", 45), ("Comment / pourquoi", 70)])
    for name, c in sorted(coverage.items(), key=lambda kv: (kv[1].get("statut") == "lu", kv[1].get("categorie", ""), kv[0])):
        why = c.get("erreur") or c.get("comment") or ""
        if c.get("detection") and c.get("confiance") not in ("tracker", "haute"):
            why = f"{why} | détection ({c.get('confiance')}) : {c['detection']}".strip(" |")
        ws.append(clean([name, c.get("categorie"), c.get("signal"), c.get("statut"), c.get("annonces", 0),
                         c.get("stages_idf", 0), c.get("retenues", 0), c.get("ats"), c.get("ident"), c.get("site"), why]))
        link(ws, ws.max_row, 10, c.get("site") or "")
        ws.cell(ws.max_row, 11).alignment = Alignment(wrap_text=True, vertical="top")
        if c.get("statut") != "lu":
            ws.cell(ws.max_row, 4).fill = fills["Non"]
    ws.auto_filter.ref = f"A1:K{ws.max_row}"

    ws = wb.create_sheet("Lisez-moi")
    ws.column_dimensions["A"].width = 130
    for line in [
        f"Extraction du {TODAY:%d/%m/%Y} : sites carrière de {len(coverage)} employeurs (config/entreprises.yaml + "
        "onglet Cabinets du tracker).",
        "",
        "Offres ciblées : stages en Île-de-France, reste de la France, Luxembourg, Bruxelles, Genève, Dubaï, Riyad et Casablanca, rôle stratégie / M&A / corporate development / CEO office / "
        "investissement / conseil (Cœur) ou transformation, business development, opérations, business analyst (Adjacent).",
        "Début février–avril : Oui = février, mars ou avril 2027 écrit dans l'offre, ou dates flexibles ; Inconnu = rien "
        "d'écrit ou « dès que possible » ; Non = autre mois écrit (souvent janvier : à négocier).",
        f"Signal MBB /100 : note de base de l'employeur (prestige, modifiable dans config/entreprises.yaml), -{ADJACENT_MALUS} si le rôle "
        "est adjacent. Estimation, pas une donnée.",
        "Vue la 1re fois le : date à laquelle l'extraction a vu l'offre pour la première fois (les nouvelles du jour "
        "portent la date du jour).",
        "Tous les stages IDF : tous les stages trouvés en Île-de-France chez ces employeurs, retenus ou non, avec le "
        "motif. Rien n'est jeté sans trace.",
        "Nouveautés du jour : offres ciblées jamais vues lors des passages précédents.",
        "À voir à la main : employeurs que le robot n'a pas pu lire (ou où il ne voit aucune offre), du plus prestigieux au "
        "moins, avec le problème en clair et des liens de recherche Google, LinkedIn, Welcome to the Jungle et JobTeaser à "
        "ouvrir toi-même.",
        "Couverture : employeurs non lus en premier, avec la raison (anti-robot, page carrière introuvable, robots.txt…). "
        "Pour ceux-là : alertes email ou vérification à la main.",
        "",
        "Réseau : user-agent honnête, robots.txt respecté, 1 requête par seconde par domaine, aucun anti-robot contourné, "
        "rien sur LinkedIn ni Welcome to the Jungle. Le tracker n'est pas modifié.",
    ]:
        ws.append([line])
        ws.cell(ws.max_row, 1).alignment = Alignment(wrap_text=True)
    OUT_XLSX.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT_XLSX)


if __name__ == "__main__":
    main()
