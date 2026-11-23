"""Ashby : GET https://api.ashbyhq.com/posting-api/job-board/{org} (SPEC §3.1)."""

from __future__ import annotations

import json

from .base import Context, RawOffer, SourceError, html_to_text, parse_day


def parse(data: dict) -> list[RawOffer]:
    offers = []
    for job in data.get("jobs", []):
        if job.get("isListed") is False:
            continue
        places = [job.get("location")] + [s.get("location") for s in job.get("secondaryLocations") or []]
        offers.append(RawOffer(
            source="Site cabinet", title=(job.get("title") or "").strip(), url=job.get("jobUrl", ""),
            location=", ".join(p for p in places if p) or None,
            text=job.get("descriptionPlain") or html_to_text(job.get("descriptionHtml")),
            published=parse_day(job.get("publishedAt")), ats="ashby", job_id=str(job.get("id")),
            contract=job.get("employmentType"), extra={"department": job.get("department")},
        ))
    return offers


def collect(ctx: Context, ident: str, site: str | None = None) -> list[RawOffer]:
    page = ctx.get_ok(f"https://api.ashbyhq.com/posting-api/job-board/{ident}")
    try:
        return parse(json.loads(page.text))
    except ValueError as exc:
        raise SourceError(f"Ashby {ident} : réponse illisible ({exc})") from exc
