"""Greenhouse : GET https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true (SPEC §3.1)."""

from __future__ import annotations

import json

from .base import Context, RawOffer, SourceError, html_to_text, parse_day


def parse(data: dict) -> list[RawOffer]:
    offers = []
    for job in data.get("jobs", []):
        offers.append(RawOffer(
            source="Site cabinet", title=job.get("title", "").strip(), url=job.get("absolute_url", ""),
            company=job.get("company_name"), location=(job.get("location") or {}).get("name"),
            text=html_to_text(job.get("content")), published=parse_day(job.get("first_published") or job.get("updated_at")),
            ats="greenhouse", job_id=str(job.get("id")),
            extra={"departments": [d.get("name") for d in job.get("departments") or []]},
        ))
    return offers


def collect(ctx: Context, ident: str, site: str | None = None) -> list[RawOffer]:
    page = ctx.get_ok(f"https://boards-api.greenhouse.io/v1/boards/{ident}/jobs?content=true")
    try:
        return parse(json.loads(page.text))
    except ValueError as exc:
        raise SourceError(f"Greenhouse {ident} : réponse illisible ({exc})") from exc
