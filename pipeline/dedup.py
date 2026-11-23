"""Rapprochement des noms de cabinets (SPEC §2.2) et dédoublonnage des offres (SPEC §5)."""

from __future__ import annotations

import re

from rapidfuzz import fuzz

from .discover import norm
from .models import Firm

TRAILING = re.compile(r"(?:\s+(?:sas|sa|france|paris|group|groupe))+$")
LEADING = re.compile(r"^(?:le\s+)?(?:groupe|group)\s+")
SEGMENT = re.compile(r"\s+[-–—|/]\s+|\s*\(")  # « EDF - Direction de la Stratégie », « Arthur D. Little (ADL) »


def clean_name(name: str) -> str:
    text = re.sub(r"[^a-z0-9 ]+", " ", norm(name))
    text = re.sub(r"\s+", " ", text).strip()
    return LEADING.sub("", TRAILING.sub("", text).strip()).strip()


def match_cabinet(raw: str | None, firms: list[Firm]) -> Firm | None:
    """Nom brut -> cabinet : égalité avec le nom ou un alias (les plus longs d'abord), sinon rapidfuzz
    token_set_ratio ≥ 92 (avec au moins 5 caractères en commun, pour ne pas confondre « EY » et « EY Machin »)."""
    if not raw:
        return None
    target = clean_name(raw)
    names = sorted(((clean_name(n), f) for f in firms for n in f.all_names), key=lambda x: -len(x[0]))
    # nom complet, puis la partie avant « - » ou « ( » (employeur suivi d'une direction, d'un sigle…)
    head = clean_name(SEGMENT.split(raw, maxsplit=1)[0])
    for candidate in (target, head):
        for name, firm in names:
            if name and name == candidate:
                return firm
    best, best_score = None, 0.0
    for name, firm in names:
        if not name:
            continue
        common = set(name.split()) & set(target.split())
        if sum(len(w) for w in common) < 5:
            continue
        score = fuzz.token_set_ratio(name, target)
        if score >= 92 and score > best_score:
            best, best_score = firm, score
    return best


def same_offer(a_cabinet: str, a_title: str, a_lieu: str | None, b_cabinet: str, b_title: str, b_lieu: str | None) -> bool:
    """Même offre publiée sur deux sources : même cabinet, intitulés proches (≥ 90), même lieu, et pas deux années
    différentes dans les intitulés (« Business Analyst Intern 2026 » ≠ « … 2027 »)."""
    years_a, years_b = set(re.findall(r"\b20\d\d\b", a_title or "")), set(re.findall(r"\b20\d\d\b", b_title or ""))
    if years_a and years_b and years_a != years_b:
        return False
    return (a_cabinet == b_cabinet and fuzz.token_set_ratio(norm(a_title), norm(b_title)) >= 90
            and norm(a_lieu or "") == norm(b_lieu or ""))
