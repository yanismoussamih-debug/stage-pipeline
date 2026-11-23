"""Modèles de données partagés (pydantic)."""

from __future__ import annotations

import hashlib
from datetime import date
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, Field

TRACKING_PARAMS = {"gh_src", "source", "ref", "trk"}


def canonical_url(url: str) -> str:
    """URL canonique (SPEC §5) : https, hôte en minuscules, sans fragment, sans suivi, sans slash final."""
    parts = urlsplit(url.strip())
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    path = parts.path.rstrip("/")
    return urlunsplit(("https", parts.netloc.lower(), path, urlencode(query), ""))


def offer_id(ats: str | None, job_id: str | None, url: str) -> str:
    """ID stable d'une offre : `OF-` + 10 hex du sha1 de "{ats}:{job_id}", sinon de l'URL canonique."""
    key = f"{ats}:{job_id}" if ats and job_id else canonical_url(url)
    return "OF-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]


class Firm(BaseModel):
    """Une ligne de l'onglet Cabinets."""

    row: int
    name: str
    tier: str | None = None
    positionnement: str | None = None
    presence_golfe: str | None = None
    aliases: list[str] = Field(default_factory=list)
    site_carriere: str | None = None
    ats: str | None = None
    identifiant_ats: str | None = None
    mode_recrutement: str | None = None
    statut: str | None = None
    filtre_practice: list[str] = Field(default_factory=list)  # mots-clés (« ; ») qu'une offre doit contenir

    @property
    def all_names(self) -> list[str]:
        return [self.name, *self.aliases]


class Offer(BaseModel):
    """Une offre retenue, prête à être écrite dans l'onglet Offres."""

    cabinet: str
    intitule: str
    lien: str
    source: str
    ats: str | None = None
    job_id: str | None = None
    debut: str | None = None
    duree: str | None = None
    lieu: str | None = None
    publiee_le: date | None = None

    @property
    def id(self) -> str:
        return offer_id(self.ats, self.job_id, self.lien)


class Contact(BaseModel):
    """Une ligne de l'onglet Contacts (utilisé à partir de la phase 5)."""

    cabinet: str
    prenom: str | None = None
    nom: str | None = None
    poste: str | None = None
    type: str | None = None
    lien_commun: str | None = None
    url_linkedin: str | None = None
    email: str | None = None
