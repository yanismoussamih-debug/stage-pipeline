"""Teamtailor : flux RSS https://{site}/jobs.rss (SPEC §3.1), domaine Teamtailor ou domaine du cabinet."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from .base import Context, RawOffer, SourceError, html_to_text, parse_day

TT = "{https://teamtailor.com/locations}"


def parse(rss: str) -> list[RawOffer]:
    try:
        root = ET.fromstring(rss)
    except ET.ParseError as exc:
        raise SourceError(f"flux Teamtailor illisible ({exc})") from exc
    offers = []
    for item in root.iter("item"):
        def text(tag: str) -> str:
            node = item.find(tag)
            return (node.text or "").strip() if node is not None else ""

        places = []
        for loc in item.iter(f"{TT}location"):
            city = loc.findtext(f"{TT}city") or loc.findtext(f"{TT}name") or ""
            parts = [city, loc.findtext(f"{TT}zip") or "", loc.findtext(f"{TT}country") or ""]
            places.append(", ".join(p for p in parts if p))
        if (item.findtext("remoteStatus") or "") in ("fully", "remote"):
            places.append("Remote")
        link = text("link")
        offers.append(RawOffer(
            source="Site cabinet", title=text("title"), url=link, location=" ; ".join(p for p in places if p) or None,
            text=html_to_text(text("description")), published=parse_day(text("pubDate")), ats="teamtailor",
            job_id=link.rstrip("/").rsplit("/", 1)[-1].split("-", 1)[0] or text("guid"),
            contract=item.findtext(f"{TT}role"), extra={"department": item.findtext(f"{TT}department")},
        ))
    return offers


def collect(ctx: Context, ident: str, site: str | None = None) -> list[RawOffer]:
    return parse(ctx.get_ok(f"https://{ident}/jobs.rss").text)
