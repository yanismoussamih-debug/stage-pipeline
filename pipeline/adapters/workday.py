"""Workday : POST https://{host}/wday/cxs/{tenant}/{site}/jobs (recherches « stage » puis « intern »), détail
GET https://{host}/wday/cxs/{tenant}/{site}{externalPath} (SPEC §3.1).

Garde-fou robots.txt : si la page publique du site (/{site}/) est interdite aux robots, la source n'est pas collectée
(ex. Workday de Marsh McLennan, /MMC/), même si l'API cxs n'est pas listée : on respecte l'intention du site.
"""

from __future__ import annotations

import json
import re

from ..normalize import idf_place, location_may_be_idf
from ..fetch import DETAIL_MAX_AGE
from .base import Context, RawOffer, SourceError, html_to_text, parse_day

SEARCHES = ("stage", "intern")
PAGE = 20
MAX_RESULTS = 200


def split_ident(ident: str) -> tuple[str, str, str]:
    host, _, site = ident.partition("/")
    return host, host.split(".")[0], site


def parse_search(data: dict) -> list[dict]:
    return list(data.get("jobPostings") or [])


def job_key(path: str) -> str:
    """Identifiant stable : dernier segment du chemin (contient la référence, ex. …_763389WD)."""
    return path.rstrip("/").rsplit("/", 1)[-1]


def parse_detail(data: dict, host: str, site: str, path: str = "") -> RawOffer:
    info = data.get("jobPostingInfo") or {}
    places = [info.get("location")] + list(info.get("additionalLocations") or [])
    return RawOffer(
        source="Site cabinet", title=(info.get("title") or "").strip(),
        url=info.get("externalUrl") or f"https://{host}/{site}",
        company=(data.get("hiringOrganization") or {}).get("name"),
        location=" ; ".join(p for p in places if p) or None, text=html_to_text(info.get("jobDescription")),
        published=parse_day(info.get("startDate")), ats="workday",
        job_id=job_key(path) if path else (info.get("jobPostingId") or info.get("jobReqId")),
        contract=info.get("timeType"),
    )


COUNTRY = re.compile(r"^(?:france|fr|frankreich|francia|luxembourg|belgium|belgique|switzerland|suisse|united arab emirates"
                     r"|[ée]mirats arabes unis|saudi arabia|arabie saoudite|morocco|maroc)$", re.I)


def france_facet(data: dict) -> dict[str, list[str]]:
    """Filtre « pays » (France et pays des zones de recherche) proposé par le site lui-même (facettes de la réponse), s'il existe : les grands
    sites Workday (Accenture, Thales, banques) renvoient sinon des centaines d'offres du monde entier par recherche.
    Facettes imbriquées gérées (locationMainGroup > locationCountry). {} si aucune facette pays « France »."""
    found: dict[str, list[str]] = {}

    def walk(facets: list, parent: str | None = None) -> None:
        for f in facets or []:
            param = f.get("facetParameter") or parent
            for v in f.get("values") or []:
                if v.get("values"):  # groupe imbriqué
                    walk([v], v.get("facetParameter") or param)
                    continue
                if param and "country" in param.lower() and COUNTRY.match((v.get("descriptor") or "").strip()) and v.get("id"):
                    found.setdefault(param, []).append(v["id"])
    walk(data.get("facets") or [])
    return found


def collect(ctx: Context, ident: str, site_url: str | None = None) -> list[RawOffer]:
    host, tenant, site = split_ident(ident)
    if not ctx.fetcher.allowed(f"https://{host}/{site}/"):
        if f"https://{host}" in ctx.fetcher.robots_unreachable:  # pas une interdiction : le site n'a pas répondu
            raise SourceError(f"robots.txt injoignable sur {host} (débit limité ou panne) : source non lue ce jour-là")
        raise SourceError(f"robots.txt de {host} interdit /{site}/ aux robots : source non collectée")
    api = f"https://{host}/wday/cxs/{tenant}/{site}"
    postings: dict[str, dict] = {}
    facets: dict[str, list[str]] | None = None  # filtre France, lu dans la première réponse
    for query in SEARCHES:
        offset, total = 0, None
        while total is None or (offset < total and offset < MAX_RESULTS):
            page = ctx.fetcher.post_json(f"{api}/jobs", {"appliedFacets": facets or {}, "limit": PAGE,
                                                          "offset": offset, "searchText": query})
            if not page.ok:
                raise SourceError(f"Workday {ident} : {page.describe()}")
            data = json.loads(page.text)
            if facets is None:
                facets = france_facet(data)
                if facets:  # on recommence cette recherche avec le filtre France
                    continue
            total = data.get("total", 0) if total is None else total
            for posting in parse_search(data):
                postings.setdefault(posting.get("externalPath", ""), posting)
            offset += PAGE
            if not data.get("jobPostings"):
                break
    offers = []
    for path, posting in postings.items():
        title, where = posting.get("title", ""), posting.get("locationsText", "")
        city = path.split("/")[2].replace("-", " ") if path.count("/") >= 3 else ""  # /job/<ville>/<intitulé>
        place = where if not re.match(r"\d+\s+\w+$", where.strip()) else city  # « 3 Locations » : ville du chemin
        worth = ctx.title_prefilter(title) or bool(idf_place(place))
        if not path or not worth or not location_may_be_idf(place):
            offers.append(RawOffer(source="Site cabinet", title=title, url=f"https://{host}/{site}{path}",
                                   location=where, ats="workday", job_id=job_key(path), detail_read=False))
            continue
        page = ctx.fetcher.get(f"{api}{path}", max_age=DETAIL_MAX_AGE)  # détail : relu au plus toutes les 2 semaines
        if not page.ok:
            offers.append(RawOffer(source="Site cabinet", title=title, url=f"https://{host}/{site}{path}",
                                   location=where, ats="workday", job_id=job_key(path), detail_read=False))
            continue
        offers.append(parse_detail(json.loads(page.text), host, site, path))
    return offers
