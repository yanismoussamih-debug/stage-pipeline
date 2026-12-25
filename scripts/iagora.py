"""iAgora (iagora.com) : stages par ville, pour les zones que Welcome to the Jungle couvre mal (ajouté le 25/12/2026).

Le robot lit les listes publiques « stages à <ville> », garde les intitulés conseil / stratégie / business analyst…
(lexique, sans la finance), puis ouvre leurs fiches pour le nom de l'entreprise, le début et la durée. robots.txt
respecté à chaque adresse (Fetcher), 1 requête/s ; s'il interdit ou si le site refuse, rien n'est forcé. La candidature
demande souvent un compte iAgora : mieux vaut postuler sur le site de l'entreprise.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from selectolax.parser import HTMLParser

import lexique as LX
from pipeline import zones as Z
from pipeline.fetch import DETAIL_MAX_AGE

SOURCE = "iAgora"
BASE = "https://www.iagora.com"
LISTES = {
    "Luxembourg": ("/work/fr/stages/luxembourg/luxembourg-city", 3),
    "Bruxelles": ("/work/fr/stages/belgique/bruxelles", 4),
    "Genève": ("/work/fr/stages/suisse/geneve", 4),
    "Dubaï": ("/work/en/internships/united-arab-emirates/dubai", 3),
    "Riyad": ("/work/en/internships/saudi-arabia/riyadh", 2),
    "Casablanca": ("/work/fr/stages/maroc/casablanca", 3),
}
PAR_PAGE = 50
FICHES_MAX = 120
OFFRE = re.compile(r"/work/(?:fr|en)/(?:offre|offer)/(stage|internship)-[a-z0-9-]+/(\d+)")
CHEZ = re.compile(r"\b(?:chez|at)\s+([A-Z0-9][^|–\n]{1,60}?)\s*(?:[-–|(]|\bStage\b|\bInternship\b|$)")
INCONNUE = re.compile(r"entreprise non montr|company not shown|not disclosed|confidentiel", re.I)


@dataclass
class Lu:
    note: str
    offres: list[dict] = field(default_factory=list)  # {url, id, title, zone, company, text, published, location, duree}


def cartes(html: str) -> dict[str, tuple[str, str]]:
    """{identifiant: (adresse, intitulé)} : premier texte court des liens qui mènent à l'offre."""
    out: dict[str, tuple[str, str]] = {}
    for a in HTMLParser(html).css("a"):
        href = a.attributes.get("href") or ""
        m = OFFRE.search(href)
        if not m:
            continue
        head = a.css_first("h1, h2, h3, h4, strong")
        text = re.sub(r"\s+", " ", (head or a).text(separator=" ", strip=True) or a.attributes.get("title") or "").strip()
        if not 5 <= len(text) <= 180:
            continue
        url = href if href.startswith("http") else BASE + href
        out.setdefault(m.group(2), (url.split("?")[0].split("#")[0], text))
    return out


def entreprise(html: str) -> str | None:
    """Nom de l'employeur : données structurées de la fiche, sinon « <intitulé> chez <entreprise> » dans le titre."""
    tree = HTMLParser(html)
    for s in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(s.text() or "")
        except ValueError:
            continue
        for d in data if isinstance(data, list) else [data]:
            org = d.get("hiringOrganization") if isinstance(d, dict) else None
            name = org.get("name") if isinstance(org, dict) else org
            if isinstance(name, str) and name.strip() and not INCONNUE.search(name):
                return name.strip()
    title = tree.css_first("title")
    m = CHEZ.search(title.text(strip=True)) if title else None
    return m.group(1).strip() if m and not INCONNUE.search(m.group(1)) else None


DEBUT = re.compile(r"(?:D[ée]but d.emploi|Job start(?:ing)?(?: date)?|Start date)\s*:\s*([A-Za-zÀ-ÿ]{3,9}\.?\s+20\d\d)", re.I)


def nettoie(text: str) -> str:
    """Texte de l'annonce seul : sans le menu du site ni la date de publication, prise à tort pour la date de début
    (« Publié: 27 Oct 2026 » faisait écarter un stage « as of February 2027 », vu le 25/12/2026)."""
    debut = DEBUT.search(text)
    m = re.search(r"Description du poste\s*:|Job Description\s*:", text)
    corps = text[m.end():] if m else text
    fin = re.search(r"\b(?:Publi[ée]|Posted on)\s*:\s*\d", corps)
    corps = corps[:fin.start()] if fin and fin.start() > 200 else re.sub(
        r"\b(?:Publi[ée]|Posted on)\s*:[^)]{0,60}\)?", " ", corps)
    return (f"Date de début : {debut.group(1)}. " if debut else "") + corps.strip()


def voulu(title: str) -> bool:
    return (LX.role(title)[0] in ("Cœur", "Adjacent") and not LX.finance_seule(title)
            and not Z.reserve_aux_nationaux(title))


def collect(fetcher, detail) -> Lu:
    """`detail` : lecture d'une page d'offre (pipeline.adapters : titre, texte, lieu, date)."""
    offres, vues, notes, raisons = [], {}, [], []
    for zone, (chemin, pages) in LISTES.items():
        n = 0
        for i in range(pages):
            page = fetcher.get(BASE + chemin + (f"?offset={i * PAR_PAGE}" if i else ""))
            if not page.ok:
                if i == 0:
                    raisons.append(f"{zone} : {page.describe()}")
                break
            lues = cartes(page.text)
            nouvelles = {k: v for k, v in lues.items() if k not in vues}
            for k, (url, title) in nouvelles.items():
                vues[k] = {"url": url, "id": k, "title": title, "zone": zone}
            n += len(nouvelles)
            if len(lues) < PAR_PAGE // 2 or not nouvelles:
                break
        notes.append(f"{zone} {n}")
    for o in [o for o in vues.values() if voulu(o["title"])][:FICHES_MAX]:
        page = fetcher.get(o["url"], max_age=DETAIL_MAX_AGE)
        d = detail(page) if page.ok else {}
        lieu = d.get("location")
        offres.append({**o, "company": entreprise(page.text) if page.ok else None, "text": nettoie(d.get("text") or ""),
                       "published": d.get("published"), "lu": page.ok,
                       "location": lieu if lieu and (Z.zone(lieu) or (None,))[0] == o["zone"] else o["zone"]})
    note = f"iAgora : {len(vues)} stages lus ({', '.join(notes)}), {len(offres)} conseil / stratégie / business analyst"
    if raisons:
        note += " ; non lus : " + " ; ".join(r[:120] for r in raisons)
    return Lu(note, offres)
