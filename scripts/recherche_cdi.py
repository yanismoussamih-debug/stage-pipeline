"""Recherche de CDI pour un profil donné (config/profils_cdi/<nom>.yaml), en Île-de-France.

Sources, les mêmes règles que le robot des stages (CLAUDE.md) : robots.txt respecté, au plus 1 requête/s par domaine,
identifiant honnête, aucun anti-robot contourné, rien sur LinkedIn.
- Welcome to the Jungle par son plan du site publié pour les robots (scripts/wttj.py) ;
- les sites carrières (Workday, Greenhouse, Lever, Ashby, SmartRecruiters, Teamtailor, Recruitee) des employeurs
  que le robot des stages a déjà détectés (data/entreprises_ats.yaml, repris du cache du robot des stages) ;
- la base publique job-board-data (copie du jour clonée par le workflow dans data/base_publique, aucun site visité) ;
- l'API officielle France Travail « Offres d'emploi v2 », si les identifiants sont dans les secrets GitHub
  (FT_CLIENT_ID, FT_CLIENT_SECRET : compte gratuit sur francetravail.io).

Pour chaque offre dont l'intitulé correspond au profil (familles de postes du YAML), la page est ouverte pour lire
le contrat (CDI ou non), l'expérience demandée et le texte ; l'offre reçoit une note sur 100 pour ce profil.
Résultat : liste lisible dans le journal (« === OFFRES CDI … === »), out/cdi_<nom>.json et data/cdi_<nom>_<date>.xlsx.

    python scripts/recherche_cdi.py --profil config/profils_cdi/data_junior.yaml
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import threading
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import yaml  # noqa: E402

import base_publique as B  # noqa: E402
import lexique as LX  # noqa: E402
import wttj as W  # noqa: E402
from pipeline.adapters.base import RawOffer, html_to_text, jsonld_jobposting, jsonld_location, parse_day  # noqa: E402
from pipeline.fetch import DETAIL_MAX_AGE, USER_AGENT, Fetcher, domain_key, host_of  # noqa: E402
from pipeline.state import State  # noqa: E402

TODAY = date.today()
BUDGET_MIN = float(os.environ.get("BUDGET_MIN", "80"))  # lecture des pages arrêtée au bout de 80 min
MAX_PAGES = int(os.environ.get("MAX_PAGES", "3000"))
START = time.monotonic()


# Île-de-France : Paris, petite et grande couronne (communes où siègent la plupart des employeurs), en plus des
# listes de wttj.py et base_publique.py
IDF_PLUS = re.compile(
    r"\b(?:ile de france|idf|paris|75\d{3}|9[1-5]\d{3}|77\d{3}|78\d{3}|la defense|puteaux|courbevoie|neuilly|levallois"
    r"|boulogne|issy|nanterre|saint denis|la plaine|montrouge|velizy|rueil|clichy|massy|guyancourt|suresnes|pantin|ivry"
    r"|saint ouen|charenton|malakoff|arcueil|cachan|chatillon|meudon|gennevilliers|colombes|asnieres|bagneux|roissy"
    r"|saclay|palaiseau|orsay|gif|les ulis|courtaboeuf|versailles|saint cloud|sevres|chaville|clamart|vanves|vincennes"
    r"|montreuil|bagnolet|romainville|les lilas|aubervilliers|saint mande|fontenay|nogent|joinville|maisons alfort"
    r"|creteil|vitry|villejuif|kremlin|gentilly|rungis|orly|antony|chatenay|sceaux|bourg la reine|le plessis"
    r"|cergy|pontoise|argenteuil|bezons|sartrouville|houilles|chatou|le pecq|saint germain en laye|poissy|le chesnay"
    r"|saint quentin en yvelines|montigny le bretonneux|elancourt|trappes|plaisir|evry|courcouronnes|lisses|corbeil"
    r"|marne la vallee|noisy|champs sur marne|chessy|serris|bussy|torcy|lognes|noisiel|meaux|melun|tremblay"
    r"|villepinte|le bourget|bobigny|rosny|bondy|gonesse|garges|sarcelles|garenne|bois colombes|nogent|chelles"
    r"|wissous|chilly mazarin|morangis|vigneux|savigny|athis|juvisy|draveil|brunoy|yerres|bussy saint georges"
    r"|saint maur|champigny|villiers|le perreux|fresnes|thiais|choisy|alfortville|l hay|cormeilles|eaubonne"
    r"|ermont|franconville|herblay|conflans|mantes|les mureaux|rambouillet|fontainebleau|provins|coulommiers)\b")


def is_idf(*texts: str | None) -> bool:
    t = LX.norm(" ".join(x or "" for x in texts))
    return bool(IDF_PLUS.search(t) or W.IDF.search(t) or B.IDF.search(t))


class CdiFetcher(Fetcher):
    """Fetcher du profil : Workday (domaine partagé par des centaines d'employeurs) espacé de 2 s, comme le robot
    des stages ; les autres domaines à 1 requête/s au plus."""

    SLOW = {"myworkdayjobs.com": 2.0, "myworkdaysite.com": 2.0}

    def turn(self, url: str):
        key = domain_key(url)
        if key in self.SLOW:
            return self._slow_turn(url, self.SLOW[key])
        return super().turn(url)

    from contextlib import contextmanager as _cm

    @_cm
    def _slow_turn(self, url: str, gap: float):
        key = domain_key(url)
        with self._guard:
            lock = self._domain_locks[key]
        with lock:
            wait = self._last_hit.get(key, 0.0) + gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                yield
            finally:
                self._last_hit[key] = time.monotonic()


def over_budget() -> bool:
    return time.monotonic() - START > BUDGET_MIN * 60


def plain(text: str | None) -> str:
    """Minuscules sans accents, ponctuation gardée (pour « > 2 ans », « 3+ years »)."""
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"\s+", " ", t.replace("’", "'"))


# --- profil ----------------------------------------------------------------------------------------------------------
@dataclass
class Family:
    name: str
    base: int
    rx: re.Pattern
    condition: str = ""


@dataclass
class Profile:
    name: str
    families: list[Family]
    exclude: list[re.Pattern]
    skills: list[tuple[str, re.Pattern, int]]
    skills_max: int
    sectors: list[tuple[str, re.Pattern, int]]
    junior: re.Pattern
    junior_bonus: int
    exp_max: int
    days: int
    public: re.Pattern | None = None
    exclude_company: re.Pattern | None = None
    searches: tuple[str, ...] = ()
    ft_keywords: tuple[str, ...] = ()
    ft_romes: tuple[str, ...] = ()


def load_profile(path: Path) -> Profile:
    p = yaml.safe_load(path.read_text(encoding="utf-8"))
    fams = [Family(f["nom"], int(f["note"]), re.compile("|".join(f"(?:{m})" for m in f["motifs"])),
                   f.get("condition", "")) for f in p["familles"]]
    skills = [(k, re.compile(k if k.startswith("\\") or "|" in k else rf"\b{re.escape(k)}", re.I), int(v))
              for k, v in p.get("competences", {}).items()]
    sectors = [(s["nom"], re.compile(s["motif"]), int(s["bonus"])) for s in p.get("secteurs", [])]
    return Profile(p["nom"], fams, [re.compile(x) for x in p.get("exclure_intitule", [])], skills,
                   int(p.get("bonus_competences_max", 15)), sectors, re.compile(p["junior"]["motif"]),
                   int(p["junior"]["bonus"]), int(p.get("experience_max_ans", 3)), int(p.get("publiee_depuis_jours", 60)),
                   re.compile(p["public"]) if p.get("public") else None,
                   re.compile(p["exclure_entreprise"]) if p.get("exclure_entreprise") else None,
                   tuple(p.get("recherches_sites_carrieres") or ("data", "analyst", "analyste")),
                   tuple((p.get("france_travail") or {}).get("mots_cles") or ()),
                   tuple((p.get("france_travail") or {}).get("codes_rome") or ()))


def family_of(prof: Profile, title: str) -> Family | None:
    t = LX.norm(title)
    return next((f for f in prof.families if f.rx.search(t)), None)


def is_public(prof: Profile, company: str, title: str = "") -> bool:
    return bool(prof.public and prof.public.search(LX.norm(f"{company} {title}")))


def condition_fails(prof: Profile, fam: Family, title: str, company: str) -> str | None:
    if prof.exclude_company and prof.exclude_company.search(LX.norm(company)):
        return "employeur exclu par le profil (BTP / ingénierie) : sans « junior »"
    if fam.condition == "junior_ou_public":
        if prof.junior.search(LX.norm(title)) or is_public(prof, company, title):
            return None
        return f"{fam.name} sans « junior » dans l'intitulé"
    return None


def excluded(prof: Profile, title: str) -> str | None:
    t = LX.norm(title)
    for rx in prof.exclude:
        m = rx.search(t)
        if m:
            return m.group(0).strip()
    return None


# --- offres ------------------------------------------------------------------------------------------------------------
@dataclass
class Cand:
    source: str
    url: str
    title: str
    company: str
    location: str
    family: Family
    published: date | None = None
    ats: str = ""
    skill_level: str = ""
    read: str = ""            # « lue », « non lue (motif) »
    text: str = ""
    contract: str = ""
    contract_how: str = ""
    exp_years: int | None = None
    exp_phrase: str = ""
    note: int = 0
    why: str = ""
    reject: str = ""
    extra: dict = field(default_factory=dict)


def wttj_candidates(prof: Profile, fetcher: Fetcher, stats: Counter) -> tuple[list[Cand], str]:
    raw = W.download_gz(fetcher, W.INDEX)
    if raw is None:
        return [], "plan du site WTTJ illisible (refusé ou injoignable) : non contourné"
    maps = [u for u, _ in W.LOC.findall(raw.decode("utf-8", "ignore")) if "job-listings" in u]
    oldest = TODAY - timedelta(days=prof.days)
    seen, out, total, unread = set(), [], 0, 0
    for m in maps:
        body = W.download_gz(fetcher, m)
        if body is None:
            unread += 1
            continue
        for url, lastmod in W.LOC.findall(body.decode("utf-8", "ignore")):
            total += 1
            j = W.JOB.match(url)
            if not j:
                continue
            lang, company, slug = j.groups()
            parts = slug.split("_")
            title = parts[0]
            city = parts[1].replace("-", " ") if len(parts) > 1 else ""
            if not is_idf(city):
                continue
            try:
                if lastmod and datetime.fromisoformat(lastmod.replace("Z", "+00:00")).date() < oldest:
                    continue
            except ValueError:
                pass
            fam = family_of(prof, title)
            if fam is None:
                continue
            why = excluded(prof, title) or condition_fails(prof, fam, title, company.replace("-", " "))
            if why:
                stats[why if " sans " in why else f"intitulé exclu ({why})"] += 1
                continue
            key = (company, slug)
            if key in seen:
                continue
            seen.add(key)
            if lang == "en":
                url = url.replace("/en/companies/", "/fr/companies/", 1)
            shown = LX.norm(title)
            shown = shown[:1].upper() + shown[1:]
            name = re.sub(r"(?: \d+)+$", "", company.replace("-", " ")).title()
            out.append(Cand(W.SOURCE, url, shown, name, city.title(), fam, extra={"lastmod": lastmod}))
    note = (f"plan du site WTTJ : {len(maps) - unread}/{len(maps)} fichiers lus, {total} offres, "
            f"{len(out)} intitulés du profil en Île-de-France (mis à jour depuis moins de {prof.days} jours)")
    return out, note


def base_candidates(prof: Profile, stats: Counter) -> tuple[list[Cand], str]:
    directory = B.DIR
    meta_path = directory / "metadata.json"
    if not meta_path.exists():
        return [], "base publique absente : passage sans elle"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        stamp = datetime.fromisoformat(str(meta.get("last_updated", "")).replace("Z", "+00:00"))
    except (ValueError, OSError) as exc:
        return [], f"base publique illisible ({type(exc).__name__})"
    if (datetime.now(timezone.utc) - stamp).days > B.MAX_AGE_DAYS:
        return [], f"base publique trop ancienne ({stamp.date()}) : passage sans elle"
    oldest = TODAY - timedelta(days=prof.days)
    out, total, idf = [], 0, 0
    for chunk in sorted((directory / "chunks").glob("*.json.gz")):
        try:
            batch = json.load(gzip.open(chunk, "rt", encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for r in batch:
            total += 1
            if not r.get("url") or not is_idf(r.get("location")):
                continue
            idf += 1
            title = r.get("title") or ""
            fam = family_of(prof, title)
            if fam is None:
                continue
            why = excluded(prof, title) or condition_fails(prof, fam, title, B.display_name(r))
            if why:
                stats[why if " sans " in why else f"intitulé exclu ({why})"] += 1
                continue
            seen = B.day_of(r.get("updated_at")) or B.day_of(r.get("first_seen"))
            if seen and seen < oldest:
                stats["base publique : offre ancienne"] += 1
                continue
            out.append(Cand(B.SOURCE, r["url"], title.strip(), B.display_name(r), r.get("location") or "", fam,
                            published=B.day_of(r.get("first_seen")), ats=(r.get("ats") or "").lower(),
                            skill_level=r.get("skill_level") or ""))
    return out, (f"base publique du {stamp.date()} : {total} offres, {idf} en Île-de-France, "
                 f"{len(out)} intitulés du profil")


def keep_title(prof: Profile, title: str, company: str, stats: Counter) -> Family | None:
    fam = family_of(prof, title)
    if fam is None:
        return None
    why = excluded(prof, title) or condition_fails(prof, fam, title, company)
    if why:
        stats[why if " sans " in why else f"intitulé exclu ({why})"] += 1
        return None
    return fam


def employer_boards(prof: Profile, fetcher: Fetcher, stats: Counter, minutes: float) -> tuple[list[Cand], str]:
    """Sites carrières des employeurs déjà détectés par le robot des stages : la liste complète de leurs offres
    (Greenhouse, Lever, Ashby, Teamtailor, Recruitee : une requête) ou leurs recherches (Workday, SmartRecruiters)."""
    from pipeline.adapters import BOARD_ADAPTERS, smartrecruiters, workday
    from pipeline.adapters.base import Context, SourceError
    emps: dict[str, tuple[str, str]] = {}
    cache = ROOT / "data" / "entreprises_ats.yaml"
    if cache.exists():
        for name, c in (yaml.safe_load(cache.read_text(encoding="utf-8")) or {}).items():
            ats = ((c or {}).get("ats") or "").lower()
            if ats in BOARD_ADAPTERS and c.get("identifiant"):
                emps[name] = (ats, str(c["identifiant"]))
    for d in (yaml.safe_load((ROOT / "config" / "cabinets.yaml").read_text(encoding="utf-8")) or {}).get("cabinets") or []:
        ats = (d.get("ats") or "").lower()
        if ats in BOARD_ADAPTERS and d.get("identifiant_ats") and d.get("statut") != "Écarté":
            emps.setdefault(d["name"], (ats, str(d["identifiant_ats"])))
    if not emps:
        return [], "aucun site carrière connu (cache du robot des stages absent) : étape sautée"
    workday.SEARCHES = prof.searches
    workday.MAX_RESULTS = 60
    smartrecruiters.SEARCHES = ("", *prof.searches)
    smartrecruiters.MAX_PAGES = 3
    deadline = time.monotonic() + minutes * 60
    prefilter = lambda t: family_of(prof, t) is not None and excluded(prof, t) is None  # noqa: E731
    out: list[Cand] = []
    done, failed, skipped = Counter(), Counter(), 0
    lock = threading.Lock()

    def one(name: str, ats: str, ident: str) -> None:
        nonlocal skipped
        if time.monotonic() > deadline:
            with lock:
                skipped += 1
            return
        ctx = Context(fetcher, None, lambda m: None, prefilter, {})
        try:
            offers = BOARD_ADAPTERS[ats](ctx, ident, None)
        except (SourceError, ValueError, KeyError, AttributeError, TypeError) as exc:
            with lock:
                failed[ats] += 1
            return
        found = []
        for o in offers:
            title = (o.title or "").strip()
            if not title or not is_idf(o.location, title):
                continue
            fam = keep_title(prof, title, name, stats)
            if fam is None:
                continue
            c = Cand("Site carrière", o.url, title, name, o.location or "", fam, published=o.published, ats=ats,
                     text=o.text or "")
            c.extra["contract_hint"] = o.contract or ""
            found.append(c)
        with lock:
            done[ats] += 1
            out.extend(found)

    order = sorted(emps.items(), key=lambda kv: kv[1][0] == "workday")  # Workday (lent, domaine partagé) en dernier
    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(lambda kv: one(kv[0], *kv[1]), order))
    note = (f"{len(emps)} sites carrières connus : {sum(done.values())} lus {dict(done)}, {sum(failed.values())} en échec "
            f"{dict(failed)}" + (f", {skipped} laissés faute de temps" if skipped else "") +
            f" ; {len(out)} offres du profil en Île-de-France")
    return out, note


FT_TOKEN = "https://entreprise.francetravail.fr/connexion/oauth2/access_token?realm=%2Fpartenaire"
FT_SEARCH = "https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search"


def ft_experience(label: str | None) -> int | None:
    t = plain(label)
    if not t:
        return None
    if "debutant" in t or "mois" in t:
        return 0
    m = re.search(r"(\d+)\s*an", t)
    return int(m.group(1)) if m else None


def france_travail(prof: Profile, stats: Counter) -> tuple[list[Cand], str]:
    """API officielle France Travail (Offres d'emploi v2) : CDI, région Île-de-France (11), moins de 31 jours."""
    cid, secret = os.environ.get("FT_CLIENT_ID"), os.environ.get("FT_CLIENT_SECRET")
    if not (cid and secret):
        return [], ("France Travail : identifiants absents (secrets GitHub FT_CLIENT_ID et FT_CLIENT_SECRET) : "
                    "source non utilisée")
    import httpx
    found: dict[str, dict] = {}
    errors: Counter = Counter()
    with httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT}) as cl:
        r = cl.post(FT_TOKEN, data={"grant_type": "client_credentials", "client_id": cid, "client_secret": secret,
                                    "scope": "api_offresdemploiv2 o2dsoffre"})
        if r.status_code != 200:
            return [], f"France Travail : jeton refusé (HTTP {r.status_code}) : vérifier les identifiants et l'abonnement à l'API"
        head = {"Authorization": f"Bearer {r.json().get('access_token')}", "Accept": "application/json"}
        queries = [("motsCles", k) for k in prof.ft_keywords] + [("codeROME", c) for c in prof.ft_romes]
        for key, val in queries:
            for start in range(0, 1050, 150):
                time.sleep(1.0)  # au plus 1 requête/s (l'API en permet davantage)
                params = {key: val, "region": "11", "typeContrat": "CDI", "publieeDepuis": "31",
                          "range": f"{start}-{start + 149}", "sort": "1"}
                try:
                    r = cl.get(FT_SEARCH, params=params, headers=head)
                except httpx.HTTPError as exc:
                    errors[type(exc).__name__] += 1
                    break
                if r.status_code == 204:
                    break
                if r.status_code not in (200, 206):
                    errors[f"{val} HTTP {r.status_code}"] += 1
                    break
                res = r.json().get("resultats") or []
                for o in res:
                    found.setdefault(str(o.get("id")), o)
                if len(res) < 150:
                    break
    out = []
    for oid, o in found.items():
        title = (o.get("intitule") or "").strip()
        company = ((o.get("entreprise") or {}).get("nom") or "Entreprise non communiquée").strip()
        fam = keep_title(prof, title, company, stats)
        if fam is None:
            continue
        place = (o.get("lieuTravail") or {}).get("libelle") or ""
        url = (o.get("origineOffre") or {}).get("urlOrigine") or f"https://candidat.francetravail.fr/offres/recherche/detail/{oid}"
        c = Cand("France Travail", url, title, company, place, fam, published=parse_day(o.get("dateCreation")),
                 ats="francetravail", text=o.get("description") or "")
        c.read, c.contract, c.contract_how = "lue", "CDI", "France Travail (type de contrat)"
        c.exp_years = ft_experience(o.get("experienceLibelle"))
        c.exp_phrase = o.get("experienceLibelle") or ""
        if c.exp_years is None:
            c.exp_years, c.exp_phrase = experience_of(c.text)
        out.append(c)
    note = f"France Travail : {len(found)} offres CDI en Île-de-France lues, {len(out)} du profil"
    if errors:
        note += f" (erreurs : {dict(errors.most_common(5))})"
    return out, note


PROBE_HOSTS = ("www.apec.fr", "www.hellowork.com", "www.cadremploi.fr", "choisirleservicepublic.gouv.fr",
               "www.meteojob.com", "www.monster.fr", "www.indeed.fr")


def probe_boards(fetcher: Fetcher) -> None:
    """Relevé, pour plus tard, de ce que d'autres sites d'offres permettent aux robots (robots.txt) : rien n'est collecté."""
    print("ÉTAPE autres sites d'offres : robots.txt relevé (rien n'est collecté)", flush=True)
    for host in PROBE_HOSTS:
        page = fetcher.get(f"https://{host}/robots.txt", check_robots=False)
        if not page.ok:
            print(f"  {host} : robots.txt {page.describe()}", flush=True)
            continue
        lines = [l.strip() for l in page.text.splitlines()]
        maps = [l.split(":", 1)[1].strip() for l in lines if l.lower().startswith("sitemap:")]
        dis = [l for l in lines if l.lower().startswith("disallow:") and re.search(r"offre|emploi|job|annonce|recherche", l, re.I)]
        star = any(l.lower().startswith("user-agent: *") for l in lines)
        print(f"  {host} : {len(lines)} lignes, user-agent * {'présent' if star else 'absent'}, plans du site "
              f"{maps[:4]}, interdits liés aux offres {dis[:6]}", flush=True)


SITEMAP_PROBES = ("https://www.apec.fr/sitemap_offres_search_engine.xml.gz", "https://choisirleservicepublic.gouv.fr/sitemapindex.xml")


def _locs(fetcher: Fetcher, url: str) -> tuple[str, list[tuple[str, str]]]:
    body = W.download_gz(fetcher, url) if url.endswith(".gz") else None
    if body is None and not url.endswith(".gz"):
        page = fetcher.get(url)
        body = page.text.encode() if page.ok else None
    if body is None:
        return "illisible", []
    text = body.decode("utf-8", "ignore")
    kind = "index" if "<sitemapindex" in text[:2000] else "liste"
    return kind, W.LOC.findall(text)


def probe_sitemaps2(fetcher: Fetcher) -> None:
    """Deuxième relevé : robots.txt respecté pour chaque adresse (une adresse interdite n'est pas demandée)."""
    print("ÉTAPE relevé 2", flush=True)
    for url in ("https://www.apec.fr/sitemap_offres_search_engine.xml.gz", "https://www.apec.fr/sitemap_seo4ajax.xml"):
        ok = fetcher.allowed(url)
        print(f"  {url} : autorisé par robots.txt : {ok}", flush=True)
        if not ok:
            continue
        page = fetcher.get(url)
        print(f"    {page.describe()}, type {page.content_type}, {len(page.text or '')} caractères, début "
              f"{(page.text or '')[:300]!r}", flush=True)
    for url in ("https://choisirleservicepublic.gouv.fr/sitemap-pages-html-V1.xml",
                "https://choisirleservicepublic.gouv.fr/sitemap-pages-html-V2.xml"):
        kind, locs = _locs(fetcher, url)
        segs = Counter(l.split("/")[3] if l.count("/") > 3 else "" for l, _ in locs)
        print(f"  {url} : {len(locs)} adresses, segments {segs.most_common(8)}", flush=True)
        for seg, _ in segs.most_common(4):
            ex = [l for l, _ in locs if l.count("/") > 3 and l.split("/")[3] == seg][:4]
            print(f"    {seg} : {ex}", flush=True)
        offers = [l for l, m in locs if re.search(r"/offre-emploi/|/nos-offres/[^f]", l)]
        print(f"    offres repérées : {len(offers)} ; exemples {offers[:5]}", flush=True)
        if offers:
            page = fetcher.get(offers[0], max_age=DETAIL_MAX_AGE)
            posting = jsonld_jobposting(page.text) if page.ok else None
            info = {k: posting.get(k) for k in ("title", "employmentType", "datePosted")} if posting else {}
            print(f"    page {offers[0]} : {page.describe()}, JobPosting {'oui' if posting else 'non'} {info} ; "
                  f"texte : {html_to_text(page.text)[:600]!r}", flush=True)


def probe_sitemaps(fetcher: Fetcher) -> None:
    """Relevé de la forme des plans du site de l'APEC et de Choisir le service public (pour les brancher ensuite)."""
    print("ÉTAPE relevé des plans du site APEC / Choisir le service public (rien n'est collecté)", flush=True)
    for url in SITEMAP_PROBES:
        kind, locs = _locs(fetcher, url)
        print(f"  {url} : {kind}, {len(locs)} adresses ; premières : {[l for l, _ in locs[:6]]}", flush=True)
        if kind == "index":
            kids = [l for l, _ in locs if re.search(r"offre|emploi|job|annonce", l, re.I)] or [l for l, _ in locs]
            for kid in kids[:3]:
                k2, l2 = _locs(fetcher, kid)
                print(f"    {kid} : {k2}, {len(l2)} adresses ; exemples : {[l for l, _ in l2[:5]]} ; lastmod {[m for _, m in l2[:2]]}",
                      flush=True)
                if l2 and k2 == "liste":
                    locs = l2
                    break
        sample = [l for l, _ in locs if re.search(r"offre|emploi|detail", l, re.I)][:1]
        for u in sample:
            page = fetcher.get(u, max_age=DETAIL_MAX_AGE)
            posting = jsonld_jobposting(page.text) if page.ok else None
            t = re.search(r"<title>(.*?)</title>", page.text or "", re.S)
            print(f"    page exemple {u} : {page.describe()}, {len(page.text or '')} caractères, JobPosting "
                  f"{'oui' if posting else 'non'}, titre « {(t.group(1).strip()[:120] if t else '')} », "
                  f"contrat {posting.get('employmentType') if posting else None}", flush=True)


# --- lecture d'une offre ---------------------------------------------------------------------------------------------
TOKENS = re.compile(r"\b(CDI|CDD|VIE|V\.I\.E)\b|\b(Stage|Alternance|Freelance|Temps partiel|Intérim|Interim)\b")
WTTJ_CONTRACT = re.compile(r'contract_type\\?"\s*:\s*\\?"([a-z_]+)')
CDI_TXT = re.compile(r"\bcdi\b|contrat a duree indeterminee|permanent (?:contract|position|role|employment)"
                     r"|full[- ]time,? permanent|type de contrat\s*:?\s*cdi")
CDD_TXT = re.compile(r"\bcdd\b|contrat a duree determinee|fixed[- ]term|temporary contract|\bmission de \d+ mois\b")
ALT_TXT = re.compile(r"en alternance|contrat d'apprentissage|contrat de professionnalisation|rythme (?:d'|de )?alternance")
STAGE_TXT = re.compile(r"\b(?:offre de stage|convention de stage|ce stage|stage de fin d'etudes de \d|en tant que stagiaire"
                       r"|this internship|internship (?:position|of \d))\b")
FREEL_TXT = re.compile(r"\b(?:mission freelance|en freelance|tjm|taux journalier)\b")
CONTRACT_MAP = {"cdi": "CDI", "cdd": "CDD", "vie": "VIE", "v.i.e": "VIE", "stage": "stage", "alternance": "alternance",
                "freelance": "freelance", "temps partiel": "temps partiel", "intérim": "intérim", "interim": "intérim",
                "full_time": "CDI", "temporary": "CDD", "internship": "stage", "apprenticeship": "alternance",
                "part_time": "temps partiel", "graduate_program": "programme jeunes diplômés", "other": "autre",
                "volunteer": "bénévolat", "idv": "VIE"}
KEEP = {"CDI", "CDI probable", "CDI ou CDD (à vérifier)", "Non précisé", "programme jeunes diplômés"}

EXP_PATTERNS = [
    re.compile(r"experience\s*:\s*(<|>|plus de|moins de|≥|≤)?\s*(\d{1,2})\s*(ans?|mois|years?|months?)"),
    re.compile(r"(\d{1,2})\s*(?:a|à|-|–|to|ou)\s*(\d{1,2})\s*(?:ans|years)\s*(?:minimum\s*)?(?:d'|de |d )?\s*(?:experience|exp\b|of experience)"),
    re.compile(r"(?:minimum|au moins|at least|plus de|more than|>|≥|min\.?)\s*(?:de\s*)?(\d{1,2})\s*\+?\s*(?:ans|an|years?)\b"
               r"(?=[^.]{0,60}(?:experience|exp\b))"),
    re.compile(r"(\d{1,2})\s*\+?\s*(?:ans|an|years?)\s*(?:minimum\s*)?(?:d'|de |d |of )?\s*(?:experience|exp\b)"),
    re.compile(r"(?:experience|exp\.?) (?:de|d'au moins|minimum de|of)\s*(\d{1,2})\s*\+?\s*(?:ans|an|years?)"),
]


def experience_of(text: str) -> tuple[int | None, str]:
    s = plain(text)
    best = None
    for i, rx in enumerate(EXP_PATTERNS):
        m = rx.search(s)
        if m and (best is None or m.start() < best[1].start()):
            best = (i, m)
    if best is None:
        return None, ""
    i, m = best
    phrase = s[max(0, m.start() - 20):m.end() + 15].strip()
    if i == 0:
        sign, num, unit = m.group(1) or "", int(m.group(2)), m.group(3)
        if unit.startswith(("mois", "month")):
            return 0, phrase
        return (max(0, num - 1) if sign in ("<", "moins de", "≤") else num), phrase
    return int(m.group(1)), phrase


def org_name(posting: dict) -> str:
    org = posting.get("hiringOrganization")
    if isinstance(org, dict):
        return str(org.get("name") or "").strip()
    return str(org or "").strip()


def classify_contract(c: Cand, html: str, posting: dict, text: str) -> tuple[str, str]:
    title_l = plain(c.title)
    if re.search(r"\bcdi\b", title_l):
        return "CDI", "intitulé"
    if c.source == W.SOURCE:
        full = html_to_text(html)
        idx = full.find((posting.get("title") or c.title)[:40]) if (posting.get("title") or c.title) else -1
        window = full[idx: idx + 700] if idx >= 0 else full[:2500]
        m = TOKENS.search(window)
        if m:
            return CONTRACT_MAP[(m.group(1) or m.group(2)).lower()], "fiche WTTJ"
        m = WTTJ_CONTRACT.search(html)
        if m and m.group(1) in CONTRACT_MAP:
            return CONTRACT_MAP[m.group(1)], "fiche WTTJ (données)"
    t = plain(text)
    if STAGE_TXT.search(t):
        return "stage", "texte"
    if ALT_TXT.search(t) and not CDI_TXT.search(t):
        return "alternance", "texte"
    if FREEL_TXT.search(t) and not CDI_TXT.search(t):
        return "freelance", "texte"
    cdi, cdd = bool(CDI_TXT.search(t)), bool(CDD_TXT.search(t))
    if cdi and not cdd:
        return "CDI", "texte"
    if cdd and not cdi:
        return "CDD", "texte"
    if cdi and cdd:
        return "CDI ou CDD (à vérifier)", "texte"
    et = posting.get("employmentType")
    et = " ".join(et) if isinstance(et, list) else str(et or "")
    et = et.upper()
    if "INTERN" in et:
        return "stage", "données de la page"
    if "TEMPORARY" in et:
        return "CDD", "données de la page"
    if "CONTRACTOR" in et:
        return "freelance", "données de la page"
    if "FULL_TIME" in et or "PERMANENT" in et:
        return "CDI probable", "données de la page (temps plein)"
    return "Non précisé", ""


def read_offer(c: Cand, fetcher: Fetcher) -> None:
    if over_budget():
        c.read = "non lue (temps de lecture écoulé)"
        return
    from pipeline.fetch import host_of
    if host_of(c.url) in fetcher.refused_hosts:  # site qui a refusé le robot : on n'insiste pas (non contourné)
        c.read = "non lue (site qui refuse les robots)"
        return
    html, posting = "", {}
    if len(c.text or "") >= 300:  # texte déjà donné par le site carrière : pas de page à ouvrir
        c.read = "lue"
        hint = str(c.extra.get("contract_hint") or "")
        c.contract, c.contract_how = classify_contract(c, "", {"employmentType": hint}, c.text)
        c.exp_years, c.exp_phrase = experience_of(c.text)
        return
    if c.ats == "workday" and "/wday/cxs/" not in c.url:
        o = RawOffer(source=c.source, title=c.title, url=c.url, location=c.location, ats="workday", detail_read=False)
        try:
            ok = B.workday_detail(o, fetcher)
        except Exception:  # noqa: BLE001 — une page illisible n'arrête pas le passage
            ok = False
        if not ok:
            c.read = "non lue (Workday)"
            return
        c.text, c.location = o.text or "", o.location or c.location
        c.published = c.published or o.published
        posting = {"employmentType": o.contract or ""}
    else:
        page = fetcher.get(c.url, max_age=DETAIL_MAX_AGE)
        if not page.ok:
            c.read = f"non lue ({page.describe()})"
            return
        html = page.text
        posting = jsonld_jobposting(html) or {}
        desc = html_to_text(posting.get("description")) if posting.get("description") else ""
        c.text = desc if len(desc) >= 200 else html_to_text(html)
        if posting.get("title") and len(str(posting["title"])) > 3:
            c.title = str(posting["title"]).strip()
        c.company = org_name(posting) or c.company
        c.location = jsonld_location(posting) or c.location if posting else c.location
        c.published = parse_day(posting.get("datePosted")) or c.published
    c.read = "lue"
    meta = html_to_text(html)[:4000] if c.source == W.SOURCE and html else ""
    c.contract, c.contract_how = classify_contract(c, html, posting, c.text)
    c.exp_years, c.exp_phrase = experience_of((meta + " " + c.text) if meta else c.text)


# --- note -----------------------------------------------------------------------------------------------------------
def score(c: Cand, prof: Profile) -> None:
    parts = [f"{c.family.name} {c.family.base}"]
    n = c.family.base
    head = LX.norm(f"{c.title} {c.company}")
    body = LX.norm(c.text)
    if prof.junior.search(head) or prof.junior.search(body) or c.skill_level == "entry" or (c.exp_years is not None and c.exp_years <= 1):
        n += prof.junior_bonus
        parts.append(f"débutant accepté +{prof.junior_bonus}")
    got, bonus = [], 0
    low = c.text.lower()
    for name, rx, pts in prof.skills:
        if rx.search(low):
            got.append(name.split("|")[0].replace("\\b", "").replace("?", "").strip())
            bonus += pts
    bonus = min(bonus, prof.skills_max)
    if bonus:
        n += bonus
        parts.append(f"compétences +{bonus} ({', '.join(got[:5])})")
    zone = LX.norm(f"{c.title} {c.company} {c.text[:800]}")
    for name, rx, pts in prof.sectors:
        if rx.search(zone):
            n += pts
            parts.append(f"{name} +{pts}")
    if c.exp_years is not None and c.exp_years >= prof.exp_max:
        n -= 12
        parts.append(f"{c.exp_years} ans demandés -12")
    if c.contract == "CDI":
        n += 3
        parts.append("CDI écrit +3")
    elif c.contract in ("Non précisé", "") and c.read == "lue":
        n -= 5
        parts.append("contrat non précisé -5")
    elif c.contract == "CDI ou CDD (à vérifier)":
        n -= 3
        parts.append("CDI ou CDD -3")
    c.note = max(0, min(100, n))
    c.why = " ; ".join(parts) + f" = {c.note}"
    notes = []
    if c.read != "lue":
        notes.append("contrat et expérience à vérifier sur l'annonce (page non lisible par le robot)")
    if is_public(prof, c.company, c.title):
        notes.append("employeur public : souvent un poste de contractuel (CDD de 3 ans, puis CDI)")
    c.extra["remarque"] = " ; ".join(notes)


def reject_reason(c: Cand, prof: Profile) -> str:
    if c.read != "lue":
        return ""
    if c.contract and c.contract not in KEEP:
        return f"contrat : {c.contract}"
    if c.exp_years is not None and c.exp_years > prof.exp_max:
        return f"{c.exp_years} ans d'expérience demandés"
    if c.title:
        fam = family_of(prof, c.title)
        if fam is None and c.source == W.SOURCE:
            pass  # intitulé de la page plus long que l'adresse : la famille de l'adresse reste valable
        why = excluded(prof, c.title)
        if why:
            return f"intitulé exclu ({why})"
    return ""


def dedupe(cands: list[Cand]) -> list[Cand]:
    best: dict[tuple[str, str], Cand] = {}
    for c in cands:
        t = re.sub(r"\b(h f|f h|m f|f m|h f x|f h x|m w|w m|x)\b", " ", LX.norm(c.title))
        key = (B.squash(c.company)[:12], " ".join(t.split()))
        cur = best.get(key)
        if cur is None or (cur.read != "lue" and c.read == "lue") or (c.read == cur.read and c.note > cur.note):
            best[key] = c
    return list(best.values())


def clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("|", "/")).strip()


def write_xlsx(rows: list[Cand], path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    wb = Workbook()
    ws = wb.active
    ws.title = "Offres CDI"
    head = ["Note", "Pourquoi", "Famille", "Entreprise", "Intitulé", "Contrat", "Expérience demandée", "Lieu",
            "Publiée le", "Source", "Lien"]
    ws.append(head)
    for c in rows:
        vals = [c.note, c.why, c.family.name, c.company, c.title, c.contract,
                "" if c.exp_years is None else f"{c.exp_years} an(s)", c.location,
                c.published.isoformat() if c.published else "", c.source, c.url]
        ws.append([ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in vals])
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profil", default=str(ROOT / "config" / "profils_cdi" / "data_junior.yaml"))
    args = ap.parse_args()
    prof = load_profile(Path(args.profil))
    slug = B.squash(prof.name) or "profil"
    print(f"ÉTAPE profil : {prof.name}, {len(prof.families)} familles de postes, CDI en Île-de-France, "
          f"{prof.exp_max} ans d'expérience au plus", flush=True)
    stats: Counter = Counter()
    (ROOT / "data").mkdir(exist_ok=True)
    fetcher = CdiFetcher(State(ROOT / "data" / "cdi_state.sqlite"), max_age=timedelta(hours=10))
    if os.environ.get("SONDE_SEULE"):  # relevé seul (bouton « sonde » du workflow)
        probe_sitemaps2(fetcher)
        return

    print("ÉTAPE base publique : copie du jour de job-board-data (aucun site visité en plus)", flush=True)
    base, note = base_candidates(prof, stats)
    print(f"  {note}", flush=True)
    print("ÉTAPE Welcome to the Jungle : plan du site publié pour les robots", flush=True)
    try:
        wttj, note = wttj_candidates(prof, fetcher, stats)
    except Exception as exc:  # noqa: BLE001
        wttj, note = [], f"erreur {type(exc).__name__} : {exc}"
    print(f"  {note}", flush=True)
    print("ÉTAPE sites carrières des employeurs connus du robot des stages", flush=True)
    try:
        boards, note = employer_boards(prof, fetcher, stats, float(os.environ.get("BOARDS_MIN", "40")))
    except Exception as exc:  # noqa: BLE001
        boards, note = [], f"erreur {type(exc).__name__} : {exc}"
    print(f"  {note}", flush=True)
    print("ÉTAPE France Travail : API officielle Offres d'emploi v2", flush=True)
    try:
        ft, note = france_travail(prof, stats)
    except Exception as exc:  # noqa: BLE001
        ft, note = [], f"France Travail : erreur {type(exc).__name__} : {exc}"
    print(f"  {note}", flush=True)


    cands = base + wttj + boards + ft
    cands.sort(key=lambda c: str(c.extra.get("lastmod") or (c.published.isoformat() if c.published else "")), reverse=True)
    cands.sort(key=lambda c: (-c.family.base, c.source == W.SOURCE))  # tri stable : familles proches d'abord
    cands = cands[:MAX_PAGES]
    print(f"ÉTAPE lecture : {len(cands)} page(s) d'offres à ouvrir (contrat, expérience, texte)", flush=True)
    done = [0]
    lock = threading.Lock()

    def work(c: Cand) -> None:
        if c.read == "lue":  # France Travail : contrat et expérience déjà donnés par l'API
            return
        try:
            read_offer(c, fetcher)
        except Exception as exc:  # noqa: BLE001
            c.read = f"non lue (erreur {type(exc).__name__})"
        with lock:
            done[0] += 1
            if done[0] % 100 == 0:
                print(f"  lecture : {done[0]}/{len(cands)} ({(time.monotonic() - START) / 60:.0f} min)", flush=True)

    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(work, cands))

    kept, refused = [], Counter()
    for c in cands:
        why = reject_reason(c, prof)
        if why:
            refused[why.split(" (")[0] if why.startswith("intitulé") else why] += 1
            continue
        if c.read != "lue":
            c.contract = c.contract or "À vérifier"
        score(c, prof)
        kept.append(c)
    kept = dedupe(kept)
    kept.sort(key=lambda c: (-c.note, c.company))
    reads = Counter("lue" if c.read == "lue" else "non lue" for c in cands)
    contracts = Counter(c.contract or "?" for c in cands if c.read == "lue")
    print(f"PAGES {dict(reads)} ; CONTRATS LUS {dict(contracts)}", flush=True)
    print(f"ÉCARTÉES {dict(refused.most_common(30))}", flush=True)
    print(f"INTITULÉS EXCLUS AVANT LECTURE {dict(stats.most_common(25))}", flush=True)
    hosts = sorted(fetcher.refused_hosts.items())
    if hosts:
        print(f"SITES QUI REFUSENT LE ROBOT (non contournés) : {hosts[:20]}", flush=True)
    sample = [c for c in cands if c.read == "lue" and c.source == W.SOURCE][:3]
    for c in sample:
        print(f"  exemple WTTJ : {c.title} -> contrat {c.contract} ({c.contract_how}), expérience "
              f"{c.exp_years} « {c.exp_phrase} »", flush=True)

    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    (out / f"cdi_{slug}.json").write_text(json.dumps([{
        "note": c.note, "pourquoi": c.why, "famille": c.family.name, "entreprise": c.company, "intitule": c.title,
        "contrat": c.contract, "experience_ans": c.exp_years, "experience_phrase": c.exp_phrase, "lieu": c.location,
        "publiee": c.published.isoformat() if c.published else None, "source": c.source, "lien": c.url,
        "lue": c.read, "remarque": c.extra.get("remarque", "")} for c in kept], ensure_ascii=False, indent=1), encoding="utf-8")
    write_xlsx(kept, ROOT / "data" / f"cdi_{slug}_{TODAY.isoformat()}.xlsx")
    minutes = (time.monotonic() - START) / 60
    print(f"TERMINÉ en {minutes:.0f} min : {len(kept)} offre(s) CDI retenue(s) pour {prof.name}", flush=True)
    print(f"=== OFFRES CDI POUR {prof.name.upper()} : {len(kept)} ===", flush=True)
    print("NOTE | FAMILLE | CONTRAT | EXPÉRIENCE | ENTREPRISE | INTITULÉ | LIEU | PUBLIÉE | SOURCE | LIEN | POURQUOI | REMARQUE")
    for c in kept:
        exp = "" if c.exp_years is None else f"{c.exp_years} an(s)"
        print(" | ".join([str(c.note), clean(c.family.name), clean(c.contract), exp, clean(c.company), clean(c.title),
                          clean(c.location)[:60], c.published.isoformat() if c.published else "", c.source, c.url,
                          clean(c.why), clean(c.extra.get("remarque"))]), flush=True)
    fetcher.close()


if __name__ == "__main__":
    main()
