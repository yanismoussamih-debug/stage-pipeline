"""Consultor (consultor.fr › Carrières › offres d'emploi) : source prioritaire, spécialisée conseil (SPEC §3.2).

Liste paginée (?start=15, 30…), une carte par offre (intitulé, cabinet, lieu, date) ; fiche lue (JSON-LD JobPosting)
seulement si l'intitulé évoque un stage.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin

from selectolax.parser import HTMLParser

from ..fetch import DETAIL_MAX_AGE
from .base import Context, RawOffer, SourceError, detail_from_page, jsonld_jobposting, parse_day

LIST_URL = "https://www.consultor.fr/carrieres/offre-d-emploi"
PAGE_SIZE = 15
MAX_PAGES = 12


def parse_list(page_html: str) -> list[dict]:
    tree = HTMLParser(page_html)
    cards = []
    for li in tree.css("li.ps-seb-offres-emploi__1offre"):
        link = li.css_first(".ps-seb-offre-emploi-title a")
        if link is None:
            continue

        def text(selector: str) -> str | None:
            node = li.css_first(selector)
            return node.text(strip=True) if node else None

        cards.append({
            "title": link.text(strip=True),
            "url": urljoin(LIST_URL, link.attributes.get("href") or ""),
            "company": text(".ps-seb-offre-emploi-cabinet"),
            "location": text(".ps-seb-offre-emploi-lieu"),
            "published": parse_day(text(".ps-seb-offre-emploi-date-publication")),
        })
    return cards


def collect(ctx: Context) -> list[RawOffer]:
    offers, seen = [], set()
    for page_no in range(MAX_PAGES):
        url = LIST_URL if page_no == 0 else f"{LIST_URL}?start={page_no * PAGE_SIZE}"
        page = ctx.fetcher.get(url)
        if not page.ok:
            if page_no == 0:
                raise SourceError(f"Consultor : {page.describe()}")
            break
        cards = [c for c in parse_list(page.text) if c["url"] not in seen]
        if not cards:
            break
        for card in cards:
            seen.add(card["url"])
            offer = RawOffer(source="Consultor", title=card["title"], url=card["url"], company=card["company"],
                             location=card["location"], published=card["published"], ats="consultor",
                             job_id=card["url"].rstrip("/").rsplit("/", 1)[-1], detail_read=False)
            if ctx.title_prefilter(f"{card['title']} {offer.job_id.replace('-', ' ')}"):  # slug : « consultant-stagiaire »
                detail = ctx.fetcher.get(card["url"], max_age=DETAIL_MAX_AGE)
                if detail.ok:
                    d = detail_from_page(detail)
                    posting = jsonld_jobposting(detail.text) or {}
                    offer.text = d["text"]
                    offer.location = d["location"] or offer.location
                    offer.published = offer.published or d["published"]
                    org = posting.get("hiringOrganization")
                    offer.company = offer.company or (org.get("name") if isinstance(org, dict) else org)
                    offer.detail_read = True
            offers.append(offer)
    return offers
