"""Dernière bonne lecture de chaque source, gardée d'un passage à l'autre.

Un site en panne un matin ne fait plus disparaître ses offres : on reprend sa dernière bonne lecture (7 jours au plus),
marquée « repris du JJ/MM ». Dès que le site répond, la lecture du jour la remplace.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path

from pipeline.adapters.base import RawOffer

MAX_JOURS = 7
TEXTE_MAX = 8000


def charger(path: Path) -> dict:
    try:
        return json.loads(gzip.decompress(path.read_bytes()).decode("utf-8"))
    except (OSError, ValueError, EOFError):
        return {}


def ecrire(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")))
    tmp.replace(path)  # jamais un fichier à moitié écrit


def recente(entree: dict | None, today: date) -> bool:
    try:
        return entree is not None and today - date.fromisoformat(entree["jour"]) <= timedelta(days=MAX_JOURS)
    except (KeyError, TypeError, ValueError):
        return False


def vers_dict(o: RawOffer) -> dict:
    d = asdict(o)
    d["text"] = (d.get("text") or "")[:TEXTE_MAX]
    d["published"] = o.published.isoformat() if o.published else None
    d["extra"] = {k: v for k, v in (o.extra or {}).items() if isinstance(v, (str, int, float, bool))}
    return d


def vers_offre(d: dict, jour: str) -> RawOffer:
    d = dict(d)
    d["published"] = date.fromisoformat(d["published"]) if d.get("published") else None
    d["extra"] = {**(d.get("extra") or {}), "repris_du": jour}
    return RawOffer(**d)
