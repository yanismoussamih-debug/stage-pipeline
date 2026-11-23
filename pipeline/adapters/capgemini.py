"""Capgemini : API publique de recherche d'offres utilisée par capgemini.com (« jobstream »).

GET https://cg-jobstream-api.azurewebsites.net/api/job-search?page=N&size=50&country_code=fr-fr&brand=…&contract_type=…
Filtres réglés dans config/selectors.yaml (ex. Capgemini Invent + Stage). Description complète dans la réponse.
"""

from __future__ import annotations

import json
from urllib.parse import urlencode, urlsplit, urlunsplit

from .base import Context, RawOffer, SourceError, html_to_text, parse_day

API = "https://cg-jobstream-api.azurewebsites.net/api/job-search"
PAGE_SIZE = 50
MAX_PAGES = 20


def offer_url(job: dict) -> str:
    """Page publique de l'offre ; lien de candidature sans paramètres de suivi (utm_*, tcsource) à défaut."""
    if job.get("wp_url"):
        return job["wp_url"]
    parts = urlsplit(job.get("apply_job_url") or "")
    query = "&".join(q for q in parts.query.split("&") if q and not q.lower().startswith(("utm_", "tcsource")))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def parse(data: dict) -> list[RawOffer]:
    offers = []
    for job in data.get("data") or []:
        url = offer_url(job)
        offers.append(RawOffer(
            source="Site cabinet", title=(job.get("title") or "").strip(), url=url, company=job.get("brand"),
            location=job.get("location"), text=job.get("description_stripped") or html_to_text(job.get("description")),
            published=parse_day(job.get("updated_at")), ats="generic", job_id=f"capgemini:{job.get('id')}",
            contract=job.get("contract_type"), extra={"department": job.get("professional_communities") or job.get("department")},
        ))
    return offers


def collect(ctx: Context, filters: dict) -> list[RawOffer]:
    offers: list[RawOffer] = []
    for page_no in range(1, MAX_PAGES + 1):
        query = {"page": page_no, "size": PAGE_SIZE, **filters}
        page = ctx.fetcher.get(f"{API}?{urlencode(query)}")
        if not page.ok:
            raise SourceError(f"Capgemini jobstream : {page.describe()}")
        data = json.loads(page.text)
        batch = parse(data)
        offers += batch
        if not batch or len(offers) >= int(data.get("total") or 0):
            break
    return offers
