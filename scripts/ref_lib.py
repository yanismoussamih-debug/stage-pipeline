"""Outils du référentiel d'offres (balayages du 29/10 et du 07/11/2026) : texte de l'offre, intitulé affiché,
champs « tels qu'écrits » (début, durée), colonnes déduites du texte, lieu cible.

Réseau : uniquement via le Fetcher du pipeline (UA honnête, robots.txt, 1 req/s par domaine, cache local).
"""

from __future__ import annotations

import html
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from rapidfuzz import fuzz  # noqa: E402
from selectolax.parser import HTMLParser  # noqa: E402

from pipeline.adapters.base import html_to_text, jsonld_jobposting, jsonld_location, parse_day  # noqa: E402,F401
from pipeline.discover import norm  # noqa: E402
from pipeline.normalize import idf_place  # noqa: E402

TODAY = date.today()


# --- texte et intitulé -------------------------------------------------------------------------------------------
def node_text(node) -> str:
    """Texte visible d'un nœud : sans scripts ni styles, et sans le contenu des attributs (props JSON)."""
    for bad in node.css("script, style, noscript, template"):
        bad.decompose()
    return re.sub(r"\s+", " ", node.text(separator=" ", strip=True)).strip()


def visible_text(page_html: str) -> str:
    tree = HTMLParser(page_html)
    root = tree.body or tree.root
    return node_text(root) if root is not None else ""


OFFER_WORDS = re.compile(r"\b(stage|stagiaire|intern|internship|missions?|profil|profile|qualifications|requirements"
                         r"|mois|months|semaines|weeks|début|start|durée|duration|responsibilit\w*)\b", re.I)


def offer_text(page_html: str) -> str:
    """Texte de l'offre seule : description JSON-LD, sinon le bloc le plus complet parmi les plus denses en vocabulaire
    d'offre (évite menus, pieds de page et autres offres listées sur la même page)."""
    posting = jsonld_jobposting(page_html) or {}
    desc = html_to_text(posting.get("description"))
    if len(desc) >= 300:
        return desc
    tree = HTMLParser(page_html)
    blocks = []
    for node in tree.css("main, article, section, div"):
        label = f"{node.attributes.get('class') or ''} {node.attributes.get('id') or ''}"
        if node.tag == "div" and not re.search(r"descr|content|job|offer|posting|detail|requisition|vacanc|position", label, re.I):
            continue
        sub = HTMLParser(node.html)
        text = node_text(sub.body or node)
        if not 300 <= len(text) <= 40000:
            continue
        if sum(len(a.text(strip=True)) for a in sub.css("a")) > 0.4 * len(text):
            continue  # liste de liens (autres offres, menus)
        hits = len(OFFER_WORDS.findall(text))
        if hits >= 3:
            blocks.append((text, hits, hits / (len(text) / 1000)))
    if not blocks:
        return visible_text(page_html)
    top = max(d for _, _, d in blocks)
    return max((b for b in blocks if b[2] >= 0.5 * top), key=lambda b: b[1])[0]


def displayed_titles(page_html: str) -> list[str]:
    out = []
    posting = jsonld_jobposting(page_html) or {}
    if posting.get("title"):
        out.append(html.unescape(str(posting["title"])).strip())
    tree = HTMLParser(page_html)
    out += [n.text(strip=True) for n in tree.css("h1") if n.text(strip=True)][:3]
    og = tree.css_first('meta[property="og:title"]')
    if og is not None and (og.attributes.get("content") or "").strip():
        out.append(html.unescape(og.attributes["content"]).strip())
    return out


REF_CODE = re.compile(r"\(?\b(REF\w+|R-\d+|\d{5,})\b\)?", re.I)


def clean_for_compare(title: str) -> str:
    return REF_CODE.sub(" ", re.sub(r"^\s*(job|offre|poste)\s*:\s*", "", title or "", flags=re.I))


def title_score(a: str, b: str) -> float:
    a, b = norm(clean_for_compare(a)), norm(clean_for_compare(b))
    if not a or not b:
        return 0.0
    return max(fuzz.token_set_ratio(a, b), fuzz.partial_ratio(a, b) if min(len(a), len(b)) >= 20 else 0)


def displayed_title(page_html: str, hint: str = "") -> str:
    titles = displayed_titles(page_html)
    if not titles:
        return ""
    return max(titles, key=lambda t: title_score(t, hint)) if hint else titles[0]


def dup_score(a: str, b: str) -> float:
    """Même offre ? Comparaison stricte, et deux années différentes dans les intitulés = deux offres."""
    ya, yb = set(re.findall(r"\b20\d\d\b", a or "")), set(re.findall(r"\b20\d\d\b", b or ""))
    if ya and yb and ya != yb:
        return 0.0
    return fuzz.token_sort_ratio(norm(clean_for_compare(a)), norm(clean_for_compare(b)))


# --- champs « tels qu'écrits » et colonnes déduites du texte -----------------------------------------------------
def sentence(text: str, match: re.Match, limit: int = 220) -> str:
    start = max(text.rfind(c, 0, match.start()) for c in ".!?•\n|") + 1
    ends = [i for i in (text.find(c, match.end()) for c in ".!?•\n|") if i != -1]
    end = min(ends) + 1 if ends else len(text)
    s = re.sub(r"\s+", " ", text[start:end]).strip(" -–:;")
    if len(s) > limit:
        mid = match.start() - start
        s = ("…" if mid > limit // 2 else "") + s[max(0, mid - limit // 2): max(0, mid - limit // 2) + limit] + "…"
    return s


MONTH = (r"janv\w*|f[ée]vr\w*|mars|avr\w*|mai|juin|juil\w*|ao[uû]t|sept\w*|oct\w*|nov\w*|d[ée]c\w*|january|february"
         r"|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec")
START_KW = re.compile(
    rf"((?:date de )?d[ée]but|d[ée]marr\w*|commenc\w*|à partir d|a partir d|à compter d|d[èée]s (?:que possible|{MONTH}|le)"
    rf"|p[ée]riode (?:souhait[ée]e|du stage|de stage)|dates? (?:souhait[ée]es?|du stage)|(?:à|a) pourvoir (?:en|d[èe]s|au|le)"
    rf"|start(?:ing|s)? (?:date|in|from|on|as)|start date|from (?:{MONTH})|beginning|prise de poste|disponibilit[ée]|asap"
    rf"|as soon as possible)", re.I)
FLEX = re.compile(
    r"(dates? (?:de (?:début|démarrage) )?(?:sont |est )?flexibles?|flexible start|start dates? (?:are|is) flexible"
    r"|tous les mois|chaque mois|every month|any month|toute l.année|tout au long de l.année|all year|year[- ]round"
    r"|on a rolling|à tout moment|at any time|plusieurs dates de début|several start dates)", re.I)
ASAP = re.compile(r"(d[èée]s que possible|asap|as soon as possible|imm[ée]diat\w*|d[èée]s maintenant)", re.I)
DURATION = re.compile(
    r"(\b\d{1,2}\s*(?:à|a|-|–|to|ou|or)\s*\d{1,2}\s*(?:mois|months?|semaines|weeks)\b|\b\d{1,2}\s*(?:mois|months?|semaines|weeks)\b"
    r"|\b(?:six|six-month|6-month|six mois)\b[^.]{0,20}?(?:mois|months?|internship|stage)?)", re.I)
CONTINUOUS = re.compile(
    r"(recrutement en continu|recrutons en continu|candidatures? (?:sont |est )?(?:étudiées?|examinées?|traitées?|ouvertes?) "
    r"(?:toute l.année|tout au long de l.année|en continu)|toute l.année|tout au long de l.année|rolling basis|on a rolling"
    r"|year[- ]round|all year round|tous les mois|chaque mois|every month|any month|throughout the year)", re.I)
GAP = re.compile(r"(c[ée]sure|gap[- ]year|stage de (?:2e|deuxi[èe]me|seconde) partie)", re.I)
MONTHS_NUM = {"jan": 1, "f": 2, "feb": 2, "mar": 3, "avr": 4, "apr": 4, "mai": 5, "may": 5, "juin": 6, "jun": 6,
              "juil": 7, "jul": 7, "ao": 8, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "d": 12, "dec": 12}
MONTH_NAME = {1: "janvier", 2: "février", 3: "mars", 4: "avril", 5: "mai", 6: "juin", 7: "juillet", 8: "août",
              9: "septembre", 10: "octobre", 11: "novembre", 12: "décembre"}
NUM_DATE = re.compile(r"\b\d{1,2}[/.-]\d{1,2}[/.-]20\d\d\b|\b\d{1,2}/20\d\d\b")


def month_num(token: str) -> int | None:
    t = norm(token)
    for key in ("juil", "juin", "jan", "feb", "mar", "avr", "apr", "mai", "may", "jun", "jul", "ao", "aug", "sep", "oct",
                "nov", "dec", "f", "d"):
        if t.startswith(key):
            return MONTHS_NUM[key]
    return None


def start_phrase(text: str) -> str | None:
    """Phrase qui annonce le début : une date précise prime sur « dès que possible » (souvent précisée plus loin)."""
    dated = flex = asap = other = None
    for m in START_KW.finditer(text):
        s = sentence(text, m)
        if dated is None and (re.search(rf"\b({MONTH})\b", s, re.I) or NUM_DATE.search(s)):
            dated = s
        elif flex is None and FLEX.search(s):
            flex = s
        elif asap is None and ASAP.search(s):
            asap = s
        elif other is None and re.search(r"20\d\d", s):
            other = s
    if dated or flex:
        return dated or flex
    m = FLEX.search(text)
    if m:
        return sentence(text, m)
    return asap or other


def duration_phrase(text: str) -> str | None:
    for m in DURATION.finditer(text):
        before, around = text[max(0, m.start() - 60):m.start()], text[max(0, m.start() - 80):m.end() + 40]
        if re.search(r"exp[ée]rience|exchange|échange|ancienneté", before + text[m.end():m.end() + 25], re.I):
            continue
        if re.search(r"stage|intern|durée|duration|lasts?|pendant|for \d|pour une|de \d+ mois|internship", around, re.I):
            return sentence(text, m)
    return None


def depart(start: str | None, text: str) -> tuple[str, str]:
    """Oui : début annoncé en février, mars ou avril 2027, ou dates flexibles ; Non : tout autre mois annoncé ou date
    passée ; Inconnu : pas de date, ou « dès que possible » sans précision (à négocier)."""
    if not start:
        m = FLEX.search(text)
        if m and START_KW.search(sentence(text, m)):
            return "Oui", "dates flexibles / chaque mois"
        return "Inconnu", "pas de date de début dans l'offre"
    if FLEX.search(start):
        return "Oui", "dates flexibles / chaque mois"
    dated = [(month_num(mo), int(y)) for mo, y in re.findall(rf"\b({MONTH})\.?\s+(20\d\d)\b", start, re.I)]
    dated = [(mo, y) for mo, y in dated if mo]
    dated += [(int(mo), int(y)) for _, mo, y in re.findall(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](20\d\d)\b", start) if 1 <= int(mo) <= 12]
    dated += [(int(mo), int(y)) for mo, y in re.findall(r"(?<![\d/.-])(\d{1,2})[/.-](20\d\d)\b", start) if 1 <= int(mo) <= 12]
    months = [x for x in (month_num(t) for t in re.findall(rf"\b({MONTH})\b", start, re.I)) if x]
    if dated or months:
        if any(mo in (2, 3, 4) and y == 2027 for mo, y in dated) or (not dated and any(mo in (2, 3, 4) for mo in months)):
            return "Oui", "début annoncé entre février et avril"
        if dated and all((y, mo) < (TODAY.year, TODAY.month) for mo, y in dated):
            mo, y = dated[0]
            return "Non", f"début annoncé en {MONTH_NAME[mo]} {y}, déjà passé"
        mo = dated[0][0] if dated else months[0]
        label = f"{MONTH_NAME[mo]} {dated[0][1]}" if dated else MONTH_NAME[mo]
        return "Non", f"début annoncé en {label} (hors février–avril)"
    if ASAP.search(start):
        return "Inconnu", "« dès que possible » sans date précise : à négocier"
    return "Inconnu", "date de début non précisée"


def text_columns(text: str) -> dict:
    start, dur = start_phrase(text), duration_phrase(text)
    dep, why = depart(start, text)
    cont, gap = CONTINUOUS.search(text), GAP.search(text)
    return {"debut_tel_quel": start or "", "duree_telle_quelle": dur or "", "depart": dep, "depart_raison": why,
            "continu": "Oui" if cont else "Inconnu", "cesure": "Oui" if gap else "Inconnu"}


# --- lieu ------------------------------------------------------------------------------------------------------------
CASA = re.compile(r"casablanca|maroc|morocco", re.I)


def target_place(*texts: str | None) -> str | None:
    for t in texts:
        if not t:
            continue
        if CASA.search(t):
            return "Casablanca"
        place = idf_place(t)
        if place:
            return place
    return None


def dump(obj, path: Path) -> None:
    def default(o):
        return o.isoformat() if isinstance(o, date) else (o.__dict__ if hasattr(o, "__dict__") else str(o))
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=default), encoding="utf-8")
