"""Yello (recsolu.com / yello.co) : board public paginé en JSON (défilement infini du site).

GET https://{hôte}/job_boards/{board}/search?locale=fr&query=&filters=&page_number=N -> {"html", "more_requisitions"}
Toutes les pages sont lues (jusqu'à MAX_PAGES) ; une offre n'est ouverte que si son intitulé évoque un stage et, quand
les cabinets du board ont un filtre practice, s'il contient l'un de leurs mots-clés (sur Yello, le rattachement ne peut
se faire que sur l'intitulé).

Lieu : pas de JSON-LD sur Yello. Il figure dans les <span> sous l'intitulé, dans la liste (Kearney : « Full-time »,
« Europe », « Paris ») ou seulement sur la page de l'offre (EY : « 1727983 », « SGP-Singapore »).
"""

from __future__ import annotations

import html
import json
import re
from urllib.parse import urljoin, urlsplit

from selectolax.parser import HTMLParser

from ..normalize import find_term, location_may_be_idf
from ..fetch import DETAIL_MAX_AGE
from .base import Context, RawOffer, SourceError, detail_from_page
from .generic import job_key

MAX_PAGES = 120
ITEM = re.compile(r'<a class="search-results__req_title"[^>]*href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a class="search-results__req_title"|$)', re.S)
SPAN = re.compile(r"<span>(.*?)</span>", re.S)


def board_from_site(site: str) -> tuple[str, str]:
    """« https://eyglobal.yello.co/job_boards/c1riT…?locale=fr » -> (hôte, identifiant du board)."""
    parts = urlsplit(site or "")
    match = re.search(r"/job_boards/([^/?#]+)", parts.path)
    if not parts.netloc or not match:
        raise SourceError(f"Yello : Site carrière sans /job_boards/… ({site})")
    return parts.netloc, match.group(1)


CONTRACT = re.compile(r"(?i)^(?:full|part)[- ]?time$|intern|trainee|temporary|contract|freelance")
REGIONS = {"europe", "americas", "asia pacific", "middle east & africa", "emea", "apac", "global"}


def place(spans: list[str]) -> str | None:
    """Lieu parmi les <span> d'une offre : numéro de réquisition, type de contrat et grande région ignorés
    (« Full-time », « Europe », « Paris » -> « Paris ») ; région seule -> lieu inconnu."""
    spans = [html.unescape(re.sub(r"<[^>]+>", "", s)).strip() for s in spans]
    spans = [s for s in spans if s and not s.isdigit() and not CONTRACT.search(s) and s.lower() not in REGIONS]
    return spans[-1] if spans else None


def header_location(page_html: str) -> str | None:
    return place([n.html or "" for n in HTMLParser(page_html).css(".details-top__title > span")])


def parse_page(payload: str, base: str) -> tuple[list[tuple[str, str, str | None]], bool]:
    """([(url, intitulé, lieu affiché dans la liste)], encore des pages ?)."""
    data = json.loads(payload)
    items = [(urljoin(base, html.unescape(href)), html.unescape(re.sub(r"<[^>]+>", "", title)).strip(),
              place(SPAN.findall(rest)))
             for href, title, rest in ITEM.findall(data.get("html") or "")]
    return items, bool(data.get("more_requisitions"))


def collect(ctx: Context, ident: str | None, site: str | None) -> list[RawOffer]:
    host, board = board_from_site(site)
    base = f"https://{host}"
    offers, seen = [], set()
    for page_no in range(1, MAX_PAGES + 1):
        page = ctx.fetcher.get(f"{base}/job_boards/{board}/search?locale=fr&query=&filters=&page_number={page_no}")
        if not page.ok:
            if page_no == 1:
                raise SourceError(f"Yello {host} : {page.describe()}")
            break
        items, more = parse_page(page.text, base)
        for url, title, where in items:
            key = url.split("?")[0]
            if key in seen:
                continue
            seen.add(key)
            # même identifiant que l'adapter générique : les offres Yello déjà au tracker gardent leur ID
            offer = RawOffer(source="Site cabinet", title=title, url=url, location=where, ats="generic",
                             job_id=job_key(url), detail_read=False)
            wanted = ctx.title_prefilter(title) and location_may_be_idf(where) and \
                (not ctx.practice_keywords or find_term(title, ctx.practice_keywords))
            if wanted:
                detail = ctx.fetcher.get(url, max_age=DETAIL_MAX_AGE)
                if detail.ok:
                    d = detail_from_page(detail)
                    offer.text, offer.published = d["text"], d["published"]
                    offer.location = d["location"] or header_location(detail.text) or where
                    offer.detail_read = True
            offers.append(offer)
        if not more or not items:
            break
    return offers
