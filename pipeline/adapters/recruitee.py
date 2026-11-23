"""Recruitee : GET https://{company}.recruitee.com/api/offers/ (SPEC §3.1)."""

from __future__ import annotations

import json

from .base import Context, RawOffer, SourceError, html_to_text, parse_day


def parse(data: dict) -> list[RawOffer]:
    offers = []
    for job in data.get("offers", []):
        places = [loc.get("name") or ", ".join(x for x in (loc.get("city"), loc.get("country")) if x)
                  for loc in job.get("locations") or []]
        location = " ; ".join(p for p in places if p) or ", ".join(
            x for x in (job.get("city"), job.get("postal_code"), job.get("country")) if x) or job.get("location")
        offers.append(RawOffer(
            source="Site cabinet", title=(job.get("title") or "").strip(), url=job.get("careers_url", ""),
            company=job.get("company_name"), location=location,
            text=" ".join(html_to_text(job.get(k)) for k in ("description", "requirements") if job.get(k)),
            published=parse_day(job.get("published_at")), ats="recruitee", job_id=str(job.get("id")),
            contract=job.get("employment_type_code"), extra={"department": job.get("department")},
        ))
    return offers


def collect(ctx: Context, ident: str, site: str | None = None) -> list[RawOffer]:
    page = ctx.get_ok(f"https://{ident}/api/offers/")
    try:
        return parse(json.loads(page.text))
    except ValueError as exc:
        raise SourceError(f"Recruitee {ident} : réponse illisible ({exc})") from exc
