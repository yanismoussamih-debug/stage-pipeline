"""SmartRecruiters : page publique https://jobs.smartrecruiters.com/{company} puis chaque offre (JSON-LD).

L'API api.smartrecruiters.com interdit les robots dans son robots.txt : on ne l'utilise pas.
La page publique n'affiche qu'une vingtaine d'offres par page, triées par ville (Paris arrive tard chez les grands
groupes). On interroge donc la recherche de la page publique (?search=…&page=N) pour quelques requêtes ciblées, page
par page, jusqu'à ce qu'une page n'apporte plus rien (sonde Roland Berger du 17/11/2026 : page 0 = Aachen…Berlin,
Paris absent ; ?search=Paris -> « Stagiaire Consultant(e) (F/H) - 2027 »).
"""

from __future__ import annotations

import re

from selectolax.parser import HTMLParser

from ..fetch import DETAIL_MAX_AGE
from .base import Context, RawOffer, detail_from_page


def parse_list(page_html: str, company: str) -> list[tuple[str, str, str]]:
    """[(url, intitulé, étiquette)] des cartes d'offres de la page publique."""
    tree = HTMLParser(page_html)
    out, seen = [], set()
    for a in tree.css("a.js-job-ad-link, a[href*='jobs.smartrecruiters.com/']"):
        href = (a.attributes.get("href") or "").split("?")[0]
        if not re.search(rf"smartrecruiters\.com/{re.escape(company)}/\d+", href, re.I) or href in seen:
            continue
        seen.add(href)
        title_node = a.css_first(".job-title") or a
        desc = a.css_first(".job-desc")
        out.append((href, title_node.text(strip=True), desc.text(strip=True) if desc else ""))
    return out


SEARCHES = ("", "stage", "stagiaire", "intern", "internship", "Paris")
MAX_PAGES = 10


def list_cards(ctx: Context, ident: str) -> list[tuple[str, str, str]]:
    """Cartes de la page publique pour chaque recherche, page par page, sans doublon."""
    base = f"https://jobs.smartrecruiters.com/{ident}"
    cards: dict[str, tuple[str, str, str]] = {}
    first = True
    for query in SEARCHES:
        previous: set[str] = set()
        for n in range(MAX_PAGES):
            url = base if not query and n == 0 else f"{base}?search={query}&page={n}"
            page = ctx.get_ok(url) if first else ctx.fetcher.get(url)
            first = False
            if not page.ok:
                break
            found = parse_list(page.text, ident)
            urls = {c[0] for c in found}
            if not found or urls == previous:  # page vide, ou page ignorée par le site (même contenu)
                break
            previous = urls
            for c in found:
                cards.setdefault(c[0], c)
            if not query:  # la liste complète sert de premier passage : une page suffit, les recherches font le reste
                break
    return list(cards.values())


def collect(ctx: Context, ident: str, site: str | None = None) -> list[RawOffer]:
    offers = []
    for url, title, label in list_cards(ctx, ident):
        job_id = re.search(r"/(\d+)", url.split(ident, 1)[-1]).group(1)
        offer = RawOffer(source="Site cabinet", title=title, url=url, ats="smartrecruiters", job_id=job_id,
                         contract=label or None, detail_read=False)
        if ctx.title_prefilter(f"{title} {label} {url.rsplit('/', 1)[-1].replace('-', ' ')}"):
            page = ctx.fetcher.get(url, max_age=DETAIL_MAX_AGE)
            if page.ok:
                d = detail_from_page(page)
                offer.title = d["title"] or title
                offer.location, offer.text, offer.published = d["location"], d["text"], d["published"]
                offer.contract = d["contract"] or offer.contract
                offer.detail_read = True
        offers.append(offer)
    return offers
