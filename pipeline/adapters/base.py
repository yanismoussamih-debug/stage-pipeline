"""Brique commune des adapters : offre brute, erreurs, outils d'extraction (JSON-LD, HTML -> texte, dates)."""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

import yaml
from dateutil import parser as dateparser
from selectolax.parser import HTMLParser

from ..discover import norm
from ..fetch import Browser, Fetcher, Page

ROOT = Path(__file__).resolve().parents[2]


class SourceError(Exception):
    """Source en échec : signalée dans le résumé, ses offres ne sont pas marquées hors ligne (SPEC §3.3)."""


@dataclass
class RawOffer:
    source: str  # « Site cabinet » ou « Consultor »
    title: str
    url: str
    company: str | None = None  # nom tel que publié (Consultor, board partagé)
    location: str | None = None
    text: str = ""
    published: date | None = None
    ats: str | None = None
    job_id: str | None = None
    contract: str | None = None  # type de contrat structuré si la source le donne (intern, CDI…)
    detail_read: bool = True  # False : texte de l'offre non lu (intitulé écarté avant)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Context:
    fetcher: Fetcher
    browser: Browser | None
    log: Callable[[str], None]
    title_prefilter: Callable[[str], bool]  # l'intitulé mérite-t-il la lecture de l'offre ?
    selectors: dict[str, dict[str, Any]] = field(default_factory=dict)
    practice_keywords: list[str] = field(default_factory=list)  # mots-clés practice des cabinets de la source

    def get_ok(self, url: str) -> Page:
        page = self.fetcher.get(url)
        if not page.ok:
            raise SourceError(f"{url} : {page.describe()}")
        return page


def load_selectors(path: Path = ROOT / "config" / "selectors.yaml") -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def html_to_text(fragment: str | None) -> str:
    if not fragment:
        return ""
    fragment = html.unescape(fragment) if "&lt;" in fragment else fragment
    tree = HTMLParser(fragment)
    for node in tree.css("script, style, noscript"):
        node.decompose()
    root = tree.body or tree.root
    text = root.text(separator=" ", strip=True) if root else ""
    return re.sub(r"\s+", " ", text).strip()


def parse_day(value: Any) -> date | None:
    if not value:
        return None
    if isinstance(value, (int, float)) and value > 10**11:  # millisecondes epoch
        return datetime.fromtimestamp(value / 1000).date()
    try:
        return dateparser.parse(str(value), dayfirst="/" in str(value)).date()
    except (ValueError, OverflowError, TypeError):
        return None


def json_unescape(text: str) -> str:
    """Échappements JSON (\\u00e9, \\/, \\n…) sans abîmer l'UTF-8 déjà présent."""
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), text)
    return text.replace("\\/", "/").replace('\\"', '"').replace("\\n", " ").replace("\\t", " ").replace("\\r", " ")


def lenient_jobposting(raw: str) -> dict[str, Any] | None:
    """JobPosting au JSON invalide (ex. Consultor : guillemets non échappés dans la description HTML) :
    champs simples extraits par motif, description jusqu'au prochain « ","clé": »."""
    if '"JobPosting"' not in raw:
        return None

    def field_value(key: str) -> str | None:
        m = re.search(rf'"{key}"\s*:\s*"((?:[^"\\]|\\.)*)"', raw)
        return m.group(1) if m else None

    desc = re.search(r'"description"\s*:\s*"(.*?)"\s*,\s*"[A-Za-z@]+"\s*:', raw, re.S) or \
        re.search(r'"description"\s*:\s*"(.*)"\s*}', raw, re.S)
    org = re.search(r'"hiringOrganization"\s*:\s*(?:"([^"]*)"|\{[^}]*"name"\s*:\s*"([^"]*)")', raw)
    locality = field_value("addressLocality")
    return {"@type": "JobPosting", "title": field_value("title"), "datePosted": field_value("datePosted"),
            "employmentType": field_value("employmentType"),
            "hiringOrganization": (org.group(1) or org.group(2)) if org else None,
            "jobLocation": {"address": {"addressLocality": locality}} if locality else None,
            "description": json_unescape(desc.group(1)) if desc else None}


def jsonld_jobposting(page_html: str) -> dict[str, Any] | None:
    """Premier objet schema.org JobPosting de la page (y compris dans un @graph)."""
    tree = HTMLParser(page_html)
    for node in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(node.text(strip=True) or "null")
        except ValueError:
            lenient = lenient_jobposting(node.text() or "")
            if lenient:
                return lenient
            continue
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                kind = item.get("@type")
                if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
                    return item
                stack.extend(v for k, v in item.items() if k == "@graph")
    return None


def jsonld_location(posting: dict[str, Any]) -> str | None:
    places = posting.get("jobLocation") or []
    places = places if isinstance(places, list) else [places]
    names = []
    for place in places:
        address = place.get("address") if isinstance(place, dict) else None
        if isinstance(address, dict):
            parts = [address.get("addressLocality"), address.get("postalCode"), address.get("addressRegion"),
                     address.get("addressCountry") if isinstance(address.get("addressCountry"), str) else None]
            names.append(", ".join(str(p) for p in parts if p))
        elif isinstance(address, str):
            names.append(address)
    if posting.get("jobLocationType") == "TELECOMMUTE":
        names.append("Remote")
    return " ; ".join(n for n in names if n) or None


def microdata(tree: HTMLParser, prop: str) -> str | None:
    """Valeur schema.org en microdonnées (itemprop), attribut content d'abord."""
    node = tree.css_first(f'[itemprop="{prop}"]')
    if node is None:
        return None
    value = node.attributes.get("content") or node.text(separator=" ", strip=True)
    return value.strip() or None


def microdata_description(tree: HTMLParser) -> str:
    """Tous les blocs « description » de la fiche : certains sites (SuccessFactors) la découpent, et le premier bloc ne
    contient que la présentation de l'entreprise, pas les missions."""
    blocs: list[str] = []
    for node in tree.css('[itemprop="description"]'):
        texte = (node.attributes.get("content") or html_to_text(node.html) or "").strip()
        if texte and not any(texte in b for b in blocs):
            blocs = [b for b in blocs if b not in texte] + [texte]
    return "\n".join(blocs)


def detail_from_page(page: Page) -> dict[str, Any]:
    """Titre, lieu, date, contrat et texte d'une page d'offre : JSON-LD, sinon microdonnées, sinon HTML."""
    posting = jsonld_jobposting(page.text) or {}
    tree = HTMLParser(page.text)
    h1 = next((n.text(strip=True) for n in tree.css("h1") if n.text(strip=True)), "")
    contract = posting.get("employmentType") or microdata(tree, "employmentType")
    if isinstance(contract, list):
        contract = ", ".join(contract)
    location = jsonld_location(posting) if posting else None
    if not location:
        parts = [microdata(tree, p) for p in ("addressLocality", "postalCode", "addressRegion", "addressCountry")]
        location = ", ".join(p for p in parts if p) or None
    description = html_to_text(posting.get("description")) or microdata_description(tree)
    return {
        "title": html.unescape(str(posting.get("title") or microdata(tree, "title") or h1)).strip(),
        "location": location,
        "published": parse_day(posting.get("datePosted") or microdata(tree, "datePosted")),
        "contract": contract,
        "text": description if len(description) >= 200 else html_to_text(page.text),
    }


def looks_like(title: str, words: list[str]) -> bool:
    t = f" {norm(title)} "
    return any(re.search(rf"(?<![a-z0-9]){re.escape(norm(w))}(?![a-z0-9])", t) for w in words)
