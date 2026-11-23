"""Lever : GET https://api.lever.co/v0/postings/{company}?mode=json (SPEC §3.1)."""

from __future__ import annotations

import json

from .base import Context, RawOffer, SourceError, html_to_text, parse_day


def parse(data: list) -> list[RawOffer]:
    offers = []
    for job in data:
        cat = job.get("categories") or {}
        lists = " ".join(f"{item.get('text', '')} {item.get('content', '')}" for item in job.get("lists") or [])
        text = " ".join(x for x in (job.get("descriptionPlain"), html_to_text(lists), job.get("additionalPlain")) if x)
        offers.append(RawOffer(
            source="Site cabinet", title=(job.get("text") or "").strip(), url=job.get("hostedUrl", ""),
            location=cat.get("location") or ", ".join(cat.get("allLocations") or []) or None, text=text,
            published=parse_day(job.get("createdAt")), ats="lever", job_id=str(job.get("id")),
            contract=cat.get("commitment"), extra={"team": cat.get("team")},
        ))
    return offers


def collect(ctx: Context, ident: str, site: str | None = None) -> list[RawOffer]:
    page = ctx.get_ok(f"https://api.lever.co/v0/postings/{ident}?mode=json")
    try:
        return parse(json.loads(page.text))
    except ValueError as exc:
        raise SourceError(f"Lever {ident} : réponse illisible ({exc})") from exc
