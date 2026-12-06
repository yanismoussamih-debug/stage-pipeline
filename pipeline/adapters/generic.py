"""ATS « generic » et sites maison : page de la liste d'offres (Site carrière du tracker, ou config/selectors.yaml)
-> liens d'offres (heuristiques de discover, ou sélecteur CSS du cabinet) -> page de chaque offre.

Playwright seulement si la liste est chargée en JavaScript et que l'hôte accepte httpx (voir fetch.Browser).
Couvre aussi Yello (recsolu / yello.co), iCIMS (?in_iframe=1), Flatchr, TalentLink, Eploy, BC Direct…
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from selectolax.parser import HTMLParser

from ..discover import CTA_ONLY, analyse
from ..fetch import Page, absolute, host_of, DETAIL_MAX_AGE
from .base import Context, RawOffer, SourceError, detail_from_page

MAX_DETAILS = 40
TRAILING_CTA = re.compile(r"\s*(?:view more|voir plus|en savoir plus|learn more|read more|je postule|postuler|apply)\s*$",
                          re.IGNORECASE)


def clean_title(text: str) -> str:
    """« Job TitleBusiness Analyst … VIEW MORE » -> « Business Analyst … »."""
    text = re.sub(r"\s+", " ", text or "").strip()
    text = re.sub(r"^(?:job title|intitul[ée] du poste|titre du poste)\s*:?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^\d+\s*-\s*", "", text)  # iCIMS : « 2160 - Intitulé »
    text = re.sub(r"\s*Pertinence\b.*$", "", text)  # Deloitte : « … F/H Pertinence ***** 5 sur 5 Paris »
    text = re.sub(r"\s*expire\s*:.*$", "", text, flags=re.IGNORECASE)  # BC Direct : « … Paris expire: 31/12/2026 »
    return TRAILING_CTA.sub("", text).strip()


def icims_list_url(ident: str) -> str:
    """« icims:early-careers-we-adlittle » -> liste dans l'iframe iCIMS."""
    return f"https://{ident.split(':', 1)[1]}.icims.com/jobs/search?ss=1&in_iframe=1"


def list_urls(ident: str | None, site: str | None, selector: dict) -> list[str]:
    if selector.get("urls"):
        return list(selector["urls"])
    if selector.get("url"):
        return [selector["url"]]
    if ident and ident.startswith("icims:"):
        return [icims_list_url(ident)]
    return [site] if site else []


def offer_links(page: Page, selector: dict) -> list[tuple[str, str]]:
    """[(url, intitulé ou "")] : sélecteur du cabinet si fourni, sinon liens d'offres repérés par discover."""
    if selector.get("offer_link"):
        tree = HTMLParser(page.text)
        out = []
        for a in tree.css(selector["offer_link"]):
            url = absolute(page.final_url, a.attributes.get("href") or "")
            title_node = a.css_first(selector["title"]) if selector.get("title") else None
            if url:
                out.append((url, (title_node or a).text(strip=True)))
        return list(dict.fromkeys(out))
    info = analyse(page)
    texts: dict[str, str] = {}
    for link in info.links:
        url = link.url.split("#")[0]
        if url in info.job_links:
            text = "" if CTA_ONLY.match((link.text or "").strip() or "x") else clean_title(link.text)
            if text and (not texts.get(url) or len(text) > len(texts[url])):
                texts[url] = text
            texts.setdefault(url, "")
    return list(texts.items())


LISTING_TITLE = re.compile(
    r"^(?:internships?(?:\s*(?:&|and|et)\s*programs?)?|stages?|offres? de stages?|nos offres.*|toutes nos offres|"
    r"programs?|programmes?|job offers|all jobs|voir (?:toutes )?les offres)$", re.IGNORECASE)


def job_key(url: str) -> str:
    """Identifiant d'une offre générique : URL sans fragment ni utm_*, paramètres gardés (Deloitte : ?ref=R-9223)."""
    parts = urlsplit(url)
    query = "&".join(p for p in parts.query.split("&") if p and not p.lower().startswith("utm_"))
    return f"{parts.netloc.lower()}{parts.path.rstrip('/')}" + (f"?{query}" if query else "")


def slug_words(url: str) -> str:
    """Derniers segments d'URL en mots (« final-year-internship-consultant » -> intitulé approché)."""
    path = urlsplit(url).path.rstrip("/")
    return " ".join(re.split(r"[-_/.]+", path.rsplit("/", 2)[-1] + " " + path.rsplit("/", 1)[-1]))


def page_titles(page: Page) -> list[str]:
    """Intitulés « (H/F) » affichés sans lien individuel (ex. cartes dépliables)."""
    return sorted(analyse(page).job_titles)


def fetch_listing(ctx: Context, url: str, selector: dict) -> Page:
    page = ctx.fetcher.get(url)
    if page.ok and not selector.get("render") and (offer_links(page, selector) or page_titles(page)):
        return page
    if ctx.browser is not None:
        rendered = ctx.browser.render(url)
        if rendered.ok:
            return rendered
        if not page.ok:
            raise SourceError(f"{url} : {rendered.describe()}")
    if not page.ok:
        raise SourceError(f"{url} : {page.describe()}")
    return page


def read_detail(ctx: Context, url: str) -> dict | None:
    page = ctx.fetcher.get(url, max_age=DETAIL_MAX_AGE)
    if page.ok:
        detail = detail_from_page(page)
        if len(detail["text"]) >= 200 or ctx.browser is None:
            return detail
    if ctx.browser is not None:
        rendered = ctx.browser.render(url, max_age=DETAIL_MAX_AGE)
        if rendered.ok:
            return detail_from_page(rendered)
    return detail_from_page(page) if page.ok else None


def collect(ctx: Context, ident: str | None, site: str | None, firm_name: str = "") -> list[RawOffer]:
    selector = ctx.selectors.get(firm_name, {}) or {}
    urls = list_urls(ident, site, selector)
    if not urls:
        raise SourceError("ni Site carrière ni URL de liste dans config/selectors.yaml")
    offers: dict[str, RawOffer] = {}
    details = 0
    for url in urls:
        page = fetch_listing(ctx, url, selector)
        listing_path = urlsplit(page.final_url).path.rstrip("/")
        for link_url, title in offer_links(page, selector):
            if link_url in offers or urlsplit(link_url).path.rstrip("/") == listing_path:
                continue  # la liste elle-même, ou un filtre de la liste (« Offres de stage »)
            if LISTING_TITLE.match(title):
                continue  # « Internships & Programs », « Offres de stage » : une page, pas une offre
            offer = RawOffer(source="Site cabinet", title=title, url=link_url, ats="generic",
                             job_id=job_key(link_url), detail_read=False)
            if (not title or ctx.title_prefilter(f"{title} {slug_words(link_url)}")) and details < MAX_DETAILS:
                details += 1
                d = read_detail(ctx, link_url)
                if d:
                    detail_title = clean_title(d["title"])
                    # lien = étiquette de catégorie (« Consulting »), ou intitulé suivi d'étiquettes de la page
                    # (KPMG : « … F/H Conseil Business Transfo … Courbevoie Stage ») : l'intitulé de l'offre prime
                    tagged = detail_title and len(title) > len(detail_title) and title.lower().startswith(detail_title.lower())
                    if detail_title and (not title or len(title.split()) <= 2 or tagged):
                        offer.title = detail_title
                    offer.location, offer.text, offer.published, offer.contract = (
                        d["location"], d["text"], d["published"], d["contract"])
                    offer.detail_read = True
            offers[link_url] = offer
        known_titles = {clean_title(o.title).lower() for o in offers.values()}
        for title in page_titles(page):
            if clean_title(title).lower() in known_titles or any(
                    t and (t in clean_title(title).lower() or clean_title(title).lower() in t) for t in known_titles):
                continue  # déjà lue par son lien
            key = f"{page.final_url}#{re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-')}"
            offers.setdefault(key, RawOffer(source="Site cabinet", title=title, url=page.final_url, ats="generic",
                                            job_id=key, detail_read=False))
    return list(offers.values())
