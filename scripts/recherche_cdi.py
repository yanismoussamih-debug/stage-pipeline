"""Recherche de CDI pour un profil donné (config/profils_cdi/<nom>.yaml), en Île-de-France.

Sources, les mêmes règles que le robot des stages (CLAUDE.md) : robots.txt respecté, au plus 1 requête/s par domaine,
identifiant honnête, aucun anti-robot contourné, rien sur LinkedIn.
- Welcome to the Jungle par son plan du site publié pour les robots (scripts/wttj.py) ;
- la base publique job-board-data (copie du jour clonée par le workflow dans data/base_publique, aucun site visité).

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
from pipeline.fetch import DETAIL_MAX_AGE, Fetcher  # noqa: E402
from pipeline.state import State  # noqa: E402

TODAY = date.today()
BUDGET_MIN = float(os.environ.get("BUDGET_MIN", "80"))  # lecture des pages arrêtée au bout de 80 min
MAX_PAGES = int(os.environ.get("MAX_PAGES", "3000"))
START = time.monotonic()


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
                   re.compile(p["exclure_entreprise"]) if p.get("exclure_entreprise") else None)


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
    oldest = TODAY - timedelta(days=W.MAX_AGE_DAYS)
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
            if not W.IDF.search(LX.norm(city)):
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
            f"{len(out)} intitulés du profil en Île-de-France (mis à jour depuis moins de {W.MAX_AGE_DAYS} jours)")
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
            if not r.get("url") or not B.IDF.search(B.norm(r.get("location"))):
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
    fetcher = Fetcher(State(ROOT / "data" / "cdi_state.sqlite"), max_age=timedelta(hours=10))

    print("ÉTAPE base publique : copie du jour de job-board-data (aucun site visité en plus)", flush=True)
    base, note = base_candidates(prof, stats)
    print(f"  {note}", flush=True)
    print("ÉTAPE Welcome to the Jungle : plan du site publié pour les robots", flush=True)
    try:
        wttj, note = wttj_candidates(prof, fetcher, stats)
    except Exception as exc:  # noqa: BLE001
        wttj, note = [], f"erreur {type(exc).__name__} : {exc}"
    print(f"  {note}", flush=True)

    cands = base + wttj
    cands.sort(key=lambda c: str(c.extra.get("lastmod") or (c.published.isoformat() if c.published else "")), reverse=True)
    cands.sort(key=lambda c: (-c.family.base, c.source != B.SOURCE))  # tri stable : familles proches d'abord
    cands = cands[:MAX_PAGES]
    print(f"ÉTAPE lecture : {len(cands)} page(s) d'offres à ouvrir (contrat, expérience, texte)", flush=True)
    done = [0]
    lock = threading.Lock()

    def work(c: Cand) -> None:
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
