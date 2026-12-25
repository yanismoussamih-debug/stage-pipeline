"""Normalisation et filtres (SPEC §4, mots-clés dans config/filters.yaml).

Comparaisons insensibles à la casse et aux accents, sur mots entiers. Précisions retenues (à valider par Yanis sur le
rapport du --dry-run, car un filtre appliqué au texte entier rejette trop d'offres valides) :
- exclusions de contrat (alternance, CDI…) et de périmètre (marketing, data…) : cherchées dans l'INTITULÉ et le type
  de contrat structuré, pas dans la description (« possibilité de CDI à l'issue », « stratégie marketing ») ;
- début et durée : dates et durées lues dans l'intitulé, puis dans la description seulement dans un contexte de
  démarrage (« à partir de », « start »…) ou de durée (« stage de 6 mois », « durée : »…), jamais dans un contexte
  d'expérience (« une première expérience de 3 mois »).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml

from .discover import norm
from .zones import zone

ROOT = Path(__file__).resolve().parents[1]

DEBUT_CIBLE, DEBUT_FLEX, DEBUT_MARS, DEBUT_AUTRE = "Janv-Fév 2027", "Flexible / non précisé", "Mars 2027", "Autre"
DUREE_6, DUREE_NP, DUREE_45, DUREE_AUTRE = "6 mois", "Non précisée", "4-5 mois", "Autre"
LIEU_A_VERIFIER = "France (à vérifier)"


@lru_cache(maxsize=1)
def filters() -> dict:
    return yaml.safe_load((ROOT / "config" / "filters.yaml").read_text(encoding="utf-8"))


INCLUSIVE = re.compile(r"(?<=[a-z])\((?:e|es|s|ne|le)\)s?(?![a-z])")  # « référent(e) », « consultant(e)s » -> radical


def find_term(text: str, terms: list[str]) -> str | None:
    """Premier terme présent en mot entier (casse, accents et écriture inclusive « (e) » ignorés)."""
    t = f" {INCLUSIVE.sub('', norm(text))} "
    for term in terms:
        if re.search(rf"(?<![a-z0-9]){re.escape(norm(term))}(?![a-z0-9])", t):
            return term
    return None


def find_term_cs(text: str, terms: list[str]) -> str | None:
    for term in terms:
        if re.search(rf"(?<![A-Za-z0-9.]){re.escape(term)}(?![A-Za-z0-9])", text or ""):
            return term
    return None


# --- lieu ---------------------------------------------------------------------------------------------------------
IDF_POSTCODE = re.compile(r"(?<!\d)(75|77|78|91|92|93|94|95)\d{3}(?!\d)")


def idf_place(text: str) -> str | None:
    """Commune (ou libellé IDF) trouvée dans le texte, sinon None."""
    if not text:
        return None
    f = filters()["lieu"]
    commune = find_term(text, f["communes"])
    if commune:
        return commune
    if IDF_POSTCODE.search(text):
        code = IDF_POSTCODE.search(text).group(0)
        return "Paris" if code.startswith("75") else f"Île-de-France ({code[:2]})"
    label = find_term(text, f["labels_region"])
    if label:
        return "Île-de-France"
    return None


def location_may_be_idf(where: str | None) -> bool:
    """Pré-filtre avant de lire une offre : lieu vide, IDF, France, remote, lieux multiples, ou une des zones ajoutées
    le 25/12/2026 (pipeline/zones.py : reste de la France, Luxembourg, Bruxelles, Genève, Dubaï, Riyad, Casablanca)."""
    if not where or not where.strip():
        return True
    if zone(where):
        return True
    if idf_place(where) or find_term(where, filters()["lieu"]["a_verifier"]):
        return True
    return bool(re.search(r"\d+\s+(?:locations|lieux|sites)", where, re.I))


def classify_location(location: str | None, title: str, text: str) -> tuple[str | None, str | None]:
    """(Lieu, motif de rejet)."""
    f = filters()["lieu"]
    for source in (location or "", title):
        place = idf_place(source)
        if place:
            return place, None
    elsewhere = find_term(title, f.get("hors_idf", []))
    if location and location.strip():
        if find_term(location, f["a_verifier"]) and not elsewhere:
            return LIEU_A_VERIFIER, None
        return None, f"hors Île-de-France ({location.strip()[:60]})"
    if elsewhere:
        return None, f"hors Île-de-France ({elsewhere} dans l'intitulé)"
    place = idf_place(text[:3000])
    return (place, None) if place else (LIEU_A_VERIFIER, None)


# --- début ----------------------------------------------------------------------------------------------------------
MONTHS = {
    "janvier": 1, "janv": 1, "january": 1, "jan": 1, "fevrier": 2, "fevr": 2, "fev": 2, "february": 2, "feb": 2,
    "mars": 3, "march": 3, "mar": 3, "avril": 4, "avr": 4, "april": 4, "apr": 4, "mai": 5, "may": 5,
    "juin": 6, "june": 6, "jun": 6, "juillet": 7, "juil": 7, "july": 7, "jul": 7, "aout": 8, "august": 8, "aug": 8,
    "septembre": 9, "sept": 9, "september": 9, "sep": 9, "octobre": 10, "october": 10, "oct": 10,
    "novembre": 11, "november": 11, "nov": 11, "decembre": 12, "december": 12, "dec": 12,
}
MONTH_RE = "|".join(sorted(MONTHS, key=len, reverse=True))
YEAR_RE = r"(20\d{2}|'?\d{2})"
START_CONTEXT = re.compile(
    r"(debut|demarr|start|starting|commenc|a partir d|a compter d|des |from |prise de poste|beginning|disponib|"
    r"availability|date d.entree|rentree|as of|periode|period|stage de|internship)", re.I)
SEMESTER_1 = re.compile(r"\b(?:s1|h1|1er semestre|premier semestre|first semester|semestre 1)\s*(20\d{2})\b")
SEASON = re.compile(r"\b(hiver|winter|printemps|spring)\s*(20\d{2})\b")


def _year(raw: str) -> int:
    raw = raw.strip("'")
    return int(raw) if len(raw) == 4 else 2000 + int(raw)


def _dates(text: str, today: date) -> list[tuple[int, int, int]]:
    """[(position, année, mois)] des débuts datés trouvés dans un texte déjà normalisé."""
    out = []
    for m in re.finditer(rf"\b({MONTH_RE})\.?\s*(?:(?:a|au|-|–|to|/)\s*(?:{MONTH_RE})\.?\s*)?{YEAR_RE}\b", text):
        start = MONTHS[m.group(1)]
        year = _year(m.group(2))
        end_match = re.search(rf"(?:a|au|-|–|to|/)\s*({MONTH_RE})", m.group(0)[len(m.group(1)):])
        if end_match and MONTHS[end_match.group(1)] < start:
            year -= 1  # « novembre à avril 2027 » -> novembre 2026
        out.append((m.start(), year, start))
    for m in re.finditer(r"(?<![\d/.])(0?[1-9]|1[0-2])\s*[/.-]\s*(20\d{2})\b", text):  # pas « 15/07/2026 »
        out.append((m.start(), int(m.group(2)), int(m.group(1))))
    for m in re.finditer(r"\b(20\d{2})-(0[1-9]|1[0-2])\b", text):
        out.append((m.start(), int(m.group(1)), int(m.group(2))))
    for m in SEMESTER_1.finditer(text):
        out.append((m.start(), int(m.group(1)), 1))
    for m in SEASON.finditer(text):
        out.append((m.start(), int(m.group(2)), 1 if m.group(1) in ("hiver", "winter") else 3))
    for m in re.finditer(rf"\b(?:a partir d[e'u]|des|debut|start(?:ing)?(?: in| from)?|from)\s+({MONTH_RE})\b(?!\.?\s*{YEAR_RE})", text):
        month = MONTHS[m.group(1)]
        year = today.year if month >= today.month else today.year + 1
        out.append((m.start(), year, month))
    return sorted(set(out))


def classify_start(title: str, text: str, today: date) -> tuple[str, str | None, str | None]:
    """(Début, motif de rejet, date retenue « AAAA-MM »)."""
    f = filters()["debut"]
    window = f["fenetre_explicite"]
    found = [(y, m) for _, y, m in _dates(norm(title), today)]
    t = norm(text)
    for pos, y, m in _dates(t, today):
        if START_CONTEXT.search(t[max(0, pos - 60):pos + 15]):
            found.append((y, m))
    if not found:
        return DEBUT_FLEX, None, None
    keys = [f"{y:04d}-{m:02d}" for y, m in found]
    inside = sorted(k for k in keys if window[0] <= k <= window[1])
    if not inside:
        return DEBUT_AUTRE, f"début explicite hors fenêtre ({keys[0]})", keys[0]
    key = inside[0]
    if key in f["cible"]:
        return DEBUT_CIBLE, None, key
    if key in f["tardif"]:
        return DEBUT_MARS, None, key
    return DEBUT_AUTRE, None, key


# --- durée ----------------------------------------------------------------------------------------------------------
NUMBERS = {"un": 1, "une": 1, "one": 1, "deux": 2, "two": 2, "trois": 3, "three": 3, "quatre": 4, "four": 4,
           "cinq": 5, "five": 5, "six": 6, "sept": 7, "seven": 7, "huit": 8, "eight": 8, "neuf": 9, "nine": 9,
           "dix": 10, "ten": 10, "douze": 12, "twelve": 12}
NUM_RE = r"(\d{1,2}|" + "|".join(NUMBERS) + r")"
DURATION = re.compile(rf"\b{NUM_RE}\s*(?:(?:a|-|–|to|ou|or)\s*{NUM_RE}\s*)?[- ]?(?:mois|months?)\b")
DURATION_CONTEXT = re.compile(r"(duree|duration|stage de|stage d.une|internship of|mois de stage|month internship|"
                              r"months? internship|pour une periode|for a period|pendant|for\s*$|periode de)")
EXPERIENCE_CONTEXT = re.compile(r"(experience|essai|preavis|anciennete|depuis|il y a|previous|prior|deja|minimum)")


def _num(raw: str | None) -> int | None:
    if raw is None:
        return None
    return int(raw) if raw.isdigit() else NUMBERS.get(raw)


def _durations(text: str, contextual: bool) -> list[tuple[int, int]]:
    out = []
    for m in DURATION.finditer(text):
        low, high = _num(m.group(1)), _num(m.group(2))
        if low is None:
            continue
        high = high or low
        before, after = text[max(0, m.start() - 50):m.start()], text[m.end():m.end() + 30]
        if EXPERIENCE_CONTEXT.search(before[-30:] + " " + after):
            continue
        if contextual and not (DURATION_CONTEXT.search(before) or re.match(r"\s*(de stage|internship|stage)", after)):
            continue
        out.append((min(low, high), max(low, high)))
    return out


def classify_duration(title: str, text: str) -> tuple[str, str | None]:
    """(Durée, motif de rejet)."""
    limit = filters()["duree"]["exclure_si_max_inferieur_ou_egal"]
    t = norm(text)
    found = _durations(norm(title), False) or _durations(t, True) or _durations(t, False)
    if not found:
        return DUREE_NP, None
    if any(lo <= 6 <= hi for lo, hi in found):
        return DUREE_6, None
    if all(hi <= limit for lo, hi in found):
        return DUREE_AUTRE, f"durée ≤ {limit} mois ({found[0][1]} mois)"
    if any(4 <= lo and hi <= 5 for lo, hi in found):
        return DUREE_45, None
    return DUREE_AUTRE, None


# --- stage et périmètre -----------------------------------------------------------------------------------------
# Sans « stage / intern » dans l'intitulé, le texte doit DIRE que l'offre est un stage (et pas seulement citer un
# « premier stage réussi » dans le profil recherché).
INTERNSHIP_TEXT = re.compile(
    r"\b(offre de stage|convention de stage|stage (?:de|d.une duree de|d.une duree d.environ) "
    r"(?:\d{1,2}|quatre|cinq|six) mois|stage a pourvoir|ce stage|cette offre de stage|en tant que stagiaire|"
    r"stagiaire [(]?[hf]/[hf]|(?:\d{1,2}|six)[- ]months? internship|internship (?:of|for) (?:\d{1,2}|six)|"
    r"this internship|internship (?:position|opportunity|programme|program)|off-cycle internship)\b")
EXPERIENCE_BEFORE = re.compile(r"(experience|parcours|premier emploi|alternance ou|vous avez (?:deja )?(?:effectue|realise))")


def text_says_internship(text: str) -> bool:
    """Le texte dit que l'offre est un stage (pas seulement « une première expérience (stage…) »)."""
    t = norm(text)
    return any(not EXPERIENCE_BEFORE.search(t[max(0, m.start() - 60):m.start()]) for m in INTERNSHIP_TEXT.finditer(t))


def classify_internship(title: str, text: str, contract: str | None) -> tuple[str | None, str | None]:
    """(motif de rejet, note) : motif None si c'est bien un stage."""
    f = filters()["stage"]
    head = f"{title} {contract or ''}"
    bad = find_term(head, f["exclude"]) or find_term_cs(head, f["exclude_case_sensitive"])
    mixable = f.get("exclude_si_seul", [])
    if bad:
        if find_term(head, f["include"]) and (find_term(bad, mixable) or find_term_cs(bad, mixable)):
            return None, f"intitulé mixte (stage + {bad}) : à vérifier"
        return f"contrat exclu dans l'intitulé ({bad})", None
    if find_term(head, f["include"]) or text_says_internship(text):
        return None, None
    return "pas un stage (ni l'intitulé ni le texte ne le disent)", None


def classify_scope(title: str, text: str, exempt: list[str] | None = None) -> str | None:
    """Motif de rejet, ou None si l'offre est dans le périmètre conseil stratégie / management.
    `exempt` : exclusions levées pour CETTE offre (config/rattachements.yaml, décision de Yanis)."""
    f = filters()["perimetre"]
    lifted = {norm(t) for t in exempt or []}
    priority = [t for t in f.get("exclude_prioritaire", []) if norm(t) not in lifted]
    blocking = find_term_cs(title, priority) or find_term(title, priority)
    if blocking:
        return f"hors périmètre ({blocking} dans l'intitulé, exclusion prioritaire)"
    if find_term(title, f["strong"]):
        return None
    bad = find_term(title, [t for t in f["exclude"] if norm(t) not in lifted])
    if bad:
        return f"hors périmètre ({bad} dans l'intitulé)"
    if find_term(title, f["weak"]) or find_term(text, f["weak"]):
        return None
    return "hors périmètre (ni conseil, ni stratégie, ni management)"


@dataclass
class Verdict:
    keep: bool
    reasons: list[str] = field(default_factory=list)
    lieu: str | None = None
    debut: str = DEBUT_FLEX
    duree: str = DUREE_NP
    debut_date: str | None = None
    notes: list[str] = field(default_factory=list)


FISCAL_YEAR = re.compile(r"\bfy\s?-?(20\d{2}|\d{2})\b")


def stale_vintage(title: str) -> str | None:
    """Année de promotion ou exercice fiscal antérieur à `debut.millesime_min` dans l'intitulé (« Business Analyst
    Intern 2026 », « 2026 - … Internship », « 2026.2 », « FY26 ») -> motif. Non concernés : une année précédée d'un mois
    (« décembre 2026 », règle du début) et un intitulé qui cite aussi une année récente (« … 2027 », « FY27 »)."""
    minimum = int(filters()["debut"].get("millesime_min", 2027))
    t = norm(title)
    years = [(m.start(), int(m.group(1)), m.group(0)) for m in re.finditer(r"(?<!\d)(20\d{2})(?!\d)", t)
             if not t[max(0, m.start() - 3):m.start()].rstrip(" -").endswith("fy")]
    fiscal = [(m.start(), _year(m.group(1)), m.group(0).upper().replace(" ", "")) for m in FISCAL_YEAR.finditer(t)]
    if not years + fiscal or any(y >= minimum for _, y, _ in years + fiscal):
        return None
    for pos, year, label in fiscal:
        return f"millésime périmé ({label} dans l'intitulé)"
    for pos, year, label in years:
        if not re.search(rf"\b(?:{MONTH_RE})\.?\s*$", t[max(0, pos - 12):pos]):
            return f"millésime périmé ({year} dans l'intitulé)"
    return None


def cabinet_exclusion(cabinet: str | None, title: str, exempt: list[str] | None = None) -> str | None:
    """Exclusion prioritaire propre à un cabinet (`perimetre.exclude_prioritaire_par_cabinet`)."""
    lifted = {norm(t) for t in exempt or []}
    terms = [t for t in (filters()["perimetre"].get("exclude_prioritaire_par_cabinet") or {}).get(cabinet or "", [])
             if norm(t) not in lifted]
    hit = find_term(title, terms) if terms else None
    return f"hors périmètre ({hit} dans l'intitulé, exclusion propre à {cabinet})" if hit else None


def classify(title: str, text: str = "", location: str | None = None, contract: str | None = None,
             today: date | None = None, exempt: list[str] | None = None) -> Verdict:
    today = today or date.today()
    reasons, notes = [], []
    internship, note = classify_internship(title, text, contract)
    for check in (internship, classify_scope(title, text, exempt), stale_vintage(title)):
        if check:
            reasons.append(check)
    if note:
        notes.append(note)
    lieu, why = classify_location(location, title, text)
    if why:
        reasons.append(why)
    debut, why, debut_date = classify_start(title, text, today)
    if why:
        reasons.append(why)
    duree, why = classify_duration(title, text)
    if why:
        reasons.append(why)
    return Verdict(not reasons, reasons, lieu, debut, duree, debut_date, notes)
