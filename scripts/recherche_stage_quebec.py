"""Recherche de stage au Québec pour un profil (config/profil_quebec.yaml), chez les employeurs de config/employeurs_quebec.yaml.

Même socle que scripts/recherche_cdi.py et scripts/extraction_entreprises.py : Fetcher du pipeline (UA honnête,
robots.txt lu selon la RFC 9309, 1 requête/s par domaine, Workday à 2 s, cache local), adapters du pipeline,
détection de la page carrière et du logiciel de recrutement par pipeline.discover. Rien sur LinkedIn ni Indeed, aucun
anti-robot contourné (une source bloquée est notée en échec), aucune candidature, aucun courriel, aucun compte.

1. Détection   page carrière + logiciel de recrutement de chaque employeur, une fois : résultat gardé dans
               data/employeurs_quebec_ats.yaml (corrigeable à la main ; --redetecter pour tout refaire).
2. Collecte    recherches « stagiaire, stage, intern, internship, coop, étudiant, student » sur le logiciel détecté
               (Workday filtré Canada, SmartRecruiters, Phenom, iCIMS, SuccessFactors) ou liste complète (Greenhouse,
               Lever, site maison), + l'annonce donnée dans la colonne careers quand c'en est une ;
               puis les sites d'offres québécois, seulement si robots.txt ET conditions d'utilisation le permettent
               (voir SITES_OFFRES).
3. Filtres     tout vient du profil : stage, intitulés exclus, lieu, session, éligibilité, famille ; note /100.
4. Sortie      out/stages_quebec_<date>.csv et .xlsx (colonnes du tableau de suivi), out/stages_quebec_<date>.md
               (rapport par source). --dry-run : rien n'est écrit dans out/, 10 lignes gardées et 10 exclues affichées.

    python scripts/recherche_stage_quebec.py --dry-run --only "Hitachi Energy"
    python scripts/recherche_stage_quebec.py
    options : --profil, --employeurs, --montrer N, --sans-navigateur, --redetecter, --frais, --sans-sites-offres
    variables : BUDGET_MIN (90 : lecture arrêtée au bout de 90 min, le tableau est écrit), SITE_CAP_MIN (8 min par
                employeur), WORKERS (8 employeurs à la fois)
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import signal
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import yaml  # noqa: E402
from rapidfuzz import fuzz  # noqa: E402
from selectolax.parser import HTMLParser  # noqa: E402

# robots.txt RFC 9309, PoliteFetcher (Workday à 2 s, pause sur 429), pagination des sites maison, lecture d'une offre.
# Importer ce module règle aussi des paramètres des adapters pour les stages en Île-de-France : ils sont remis aux
# valeurs du Québec plus bas (seulement dans ce processus : les recherches de Yanis et de Candidat A ne changent pas).
import base_publique as B  # noqa: E402
import extraction_entreprises as X  # noqa: E402
import lexique as LX  # noqa: E402
from pipeline.adapters import BOARD_ADAPTERS, generic, smartrecruiters, workday, yello  # noqa: E402
from pipeline.adapters.base import Context, RawOffer, SourceError, parse_day  # noqa: E402
from pipeline.discover import JOB_HREF, Discoverer, Seed  # noqa: E402
from pipeline.fetch import DETAIL_MAX_AGE, Browser, Fetcher, Page, absolute, domain_key, host_of  # noqa: E402
from pipeline.models import Firm  # noqa: E402
from pipeline.state import State  # noqa: E402

TODAY = date.today()
START = time.monotonic()
BUDGET_MIN = float(os.environ.get("BUDGET_MIN") or 90)
SITE_CAP_MIN = float(os.environ.get("SITE_CAP_MIN") or 8)
WORKERS = int(os.environ.get("WORKERS") or 8)
CACHE = ROOT / "data" / "employeurs_quebec_ats.yaml"
STATE = ROOT / "data" / "stage_quebec_state.sqlite"
DEFAULT_SEARCHES = ("stagiaire", "stage", "intern", "internship", "coop", "étudiant", "student")
COLUMNS = ["Note /100", "Entreprise", "Poste", "Famille", "Lieu", "Statut de l'offre", "Dates / durée",
           "Éligibilité (étudiant français)", "Pourquoi ça colle à ton CV", "Prochaine action", "Lien",
           "Ma candidature", "Date d'envoi", "Notes"]


def norm(text: str | None) -> str:
    """Intitulé normalisé comme le dit config/profil_quebec.yaml : minuscules, sans accents, ponctuation -> espace."""
    return LX.norm(text)


# --- profil ----------------------------------------------------------------------------------------------------------
NEVER = re.compile(r"(?!x)x")


@dataclass
class Famille:
    nom: str
    note: int
    rx: re.Pattern


@dataclass
class Profil:
    nom: str
    debut: date
    duree: tuple[int, int]
    jours: int
    stage: re.Pattern
    stage_texte: re.Pattern
    pas_stage: re.Pattern
    quebec: re.Pattern
    canada: re.Pattern
    francais: re.Pattern
    ete: re.Pattern
    automne: re.Pattern
    hiver: re.Pattern
    perime: re.Pattern
    exclure_texte: re.Pattern
    securite: re.Pattern
    permis: re.Pattern
    exclure_entreprise: re.Pattern
    familles: list[Famille]
    exclure_intitule: list[re.Pattern]
    competences: list[tuple[re.Pattern, int]]
    competences_max: int
    bonus: list[tuple[str, re.Pattern, int]]
    recherches: tuple[str, ...] = DEFAULT_SEARCHES


def _rx(value: str | None) -> re.Pattern:
    return re.compile(value) if value else NEVER


def load_profil(path: Path) -> Profil:
    p = yaml.safe_load(path.read_text(encoding="utf-8"))
    st, li, se, el = p["stage"], p["lieu"], p["session"], p["eligibilite"]
    fams = [Famille(f["nom"], int(f["note"]), re.compile("|".join(f"(?:{m})" for m in f["motifs"]))) for f in p["familles"]]
    fams.sort(key=lambda f: -f.note)  # à égalité de motif, la famille la mieux notée
    # compétences : motifs du profil cherchés comme des mots entiers du texte normalisé (pluriel accepté), pour que
    # « sap » ne prenne pas « Saputo », ni « excel » « excellente », ni « lean » « clean »
    skills = [(re.compile(rf"(?<![a-z0-9])(?:{k})(?:s|es)?(?![a-z0-9])"), int(v)) for k, v in (p.get("competences") or {}).items()]
    bonus = [(b["nom"], re.compile(b["motif"]), int(b["points"])) for b in p.get("bonus") or []]
    duree = p.get("duree_semaines") or [12, 16]
    return Profil(
        p["nom"], date.fromisoformat(str(p.get("debut_souhaite") or "2027-07-01")), (int(duree[0]), int(duree[-1])),
        int(p.get("publiee_depuis_jours") or 120), _rx(st.get("inclure")),
        _rx(st.get("inclure_texte") or st.get("inclure")), _rx(st.get("exclure_intitule")),
        _rx(li.get("quebec")), _rx(li.get("canada_hors_quebec")), _rx(li.get("francais_exige")),
        _rx(se.get("ete_2027")), _rx(se.get("automne_2027")), _rx(se.get("hiver_2027")), _rx(se.get("perime")),
        _rx(el.get("exclure_texte")), _rx(el.get("signaler_securite")), _rx(el.get("signaler_permis")),
        _rx(p.get("exclure_entreprise")), fams, [re.compile(x) for x in p.get("exclure_intitule") or []], skills,
        int(p.get("bonus_competences_max") or 15), bonus,
        tuple(p.get("recherches_sites_carrieres") or DEFAULT_SEARCHES))


def titre_exclu(prof: Profil, titre: str) -> str | None:
    t = norm(titre)
    for rx in [prof.pas_stage, *prof.exclure_intitule]:
        m = rx.search(t)
        if m:
            return m.group(0).strip()
    return None


def famille_titre(prof: Profil, titre: str) -> Famille | None:
    t = norm(titre)
    return next((f for f in prof.familles if f.rx.search(t)), None)


def famille_texte(prof: Profil, texte: str) -> Famille | None:
    """Intitulé sans famille (« Stagiaire – été 2027 ») : la famille la plus citée dans le début du texte (2 fois au
    moins), la mieux notée à égalité."""
    t = norm((texte or "")[:4000])
    best = max(((len(f.rx.findall(t)), f.note, f) for f in prof.familles), key=lambda x: (x[0], x[1]), default=None)
    return best[2] if best and best[0] >= 2 else None


def prefiltre(prof: Profil, titre: str) -> bool:
    """L'intitulé mérite-t-il qu'on ouvre l'offre ? Pas exclu, et « stage » ou une famille du profil."""
    if not titre or titre_exclu(prof, titre):
        return False
    t = norm(titre)
    return bool(prof.stage.search(t) or famille_titre(prof, titre))


# --- lieu ------------------------------------------------------------------------------------------------------------
# Lecture du champ « lieu » des sites carrières (pas un filtre du profil) : « Laval, France » n'est pas Laval (QC).
ETRANGER = re.compile(r"\b(?:france|fr|usa|us|united states|etats unis|mexico|mexique|india|inde|germany|allemagne"
                      r"|deutschland|uk|united kingdom|royaume uni|spain|espagne|italy|italie|poland|pologne|china"
                      r"|chine|brazil|bresil|morocco|maroc|switzerland|suisse|belgium|belgique|sweden|suede|netherlands"
                      r"|pays bas|australia|australie|singapore|singapour|japan|japon|romania|roumanie|portugal|tunisie"
                      r"|tunisia|czech|tcheque|hungary|hongrie|austria|autriche|ireland|irlande|norway|norvege)\b")
CANADA = re.compile(r"\bcanada\b|\bcan\b")
MULTI = re.compile(r"\d+\s+(?:locations|lieux|sites|emplacements)", re.I)


# « Alma, MI », « Granby, CO » : codes d'État américains après une virgule (CA laissé de côté : Canada ou Californie)
US_STATE = re.compile(r",\s*(?:AL|AK|AZ|AR|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ"
                      r"|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\b(?!\s*,?\s*(?:Canada|CAN)\b)")


def parties(where: str | None) -> list[str]:
    """« Montréal, QC ; Paris, France » -> deux lieux (texte brut)."""
    return [x.strip() for x in re.split(r"[;|\n]|\s/\s|\s+(?:or|ou|et|and)\s+", where or "") if norm(x)]


def sans_adresse(raw: str) -> str:
    """« Chicago, 190 South LaSalle Street » -> « Chicago » : une rue n'est pas une ville (LaSalle, arrondissement de
    Montréal, est aussi une rue de Chicago)."""
    return ", ".join(x for x in raw.split(",") if not re.match(r"\s*\d", x))


def au_quebec(prof: Profil, raw: str) -> bool:
    return bool(prof.quebec.search(norm(sans_adresse(raw))))


def etranger(raw: str) -> bool:
    p = norm(raw)
    return (bool(ETRANGER.search(p)) or bool(US_STATE.search(raw))) and not CANADA.search(p)


def lieu_possible(prof: Profil, where: str | None) -> bool:
    """Pré-filtre avant d'ouvrir une offre : faux seulement si tous les lieux donnés sont hors du Canada."""
    ps = parties(where)
    return not ps or bool(MULTI.search(where or "")) or not all(etranger(p) for p in ps)


def lieu_de(prof: Profil, where: str | None, titre: str, texte: str) -> tuple[str | None, bool, str]:
    """(lieu affiché ou None si exclu, hors Québec avec français exigé, motif d'exclusion)."""
    shown = re.sub(r"\s+", " ", where or "").strip()
    raw_ps = [p for p in parties(where) if not etranger(p)]
    ps = [norm(p) for p in raw_ps]
    if any(au_quebec(prof, p) for p in raw_ps):
        return shown, False, ""
    if parties(where) and not ps:
        return None, False, f"hors Canada ({shown[:60]})"
    if any(prof.canada.search(p) for p in ps):
        if prof.francais.search(norm(texte)):
            return shown, True, ""
        return None, False, f"hors Québec, français non exigé ({shown[:60]})"
    if prof.quebec.search(norm(f"{titre} {(texte or '')[:5000]}")):
        return (shown + " ; " if shown else "") + "Québec (lu dans l'annonce)", False, ""
    if any(CANADA.search(p) for p in ps):
        return None, False, f"Canada sans province précisée ({shown[:60]}) : à vérifier"
    if not ps or MULTI.search(where or ""):
        return None, False, "lieu non indiqué"
    return None, False, f"lieu hors Québec ou inconnu ({shown[:60]})"


# --- session ---------------------------------------------------------------------------------------------------------
def session_de(prof: Profil, titre: str, texte: str) -> tuple[str, str, str]:
    """(code : ete / automne / aucune / hiver / perime, où c'est écrit, passage)."""
    for zone, where in ((norm(titre), "intitulé"), (norm(texte), "annonce")):
        found = {code: rx.search(zone) for code, rx in
                 (("ete", prof.ete), ("automne", prof.automne), ("hiver", prof.hiver), ("perime", prof.perime))}
        for code in ("ete", "automne", "hiver", "perime"):  # l'intitulé tranche ; dans le texte, été/automne gagnent
            m = found[code]
            if m:
                return code, where, zone[max(0, m.start() - 40):m.end() + 40].strip()
    return "aucune", "", ""


# --- décision sur une offre ------------------------------------------------------------------------------------------
@dataclass
class Verdict:
    garde: bool
    categorie: str = ""        # intitulé, stage, employeur, lieu, session, ancienne, éligibilité, famille
    raison: str = ""
    famille: Famille | None = None
    famille_source: str = ""   # « intitulé » ou « texte »
    lieu: str = ""
    hors_qc: bool = False
    session: str = "aucune"
    session_ou: str = ""
    session_passage: str = ""
    remarques: list[str] = field(default_factory=list)
    securite: str = ""
    permis: str = ""


def juger(prof: Profil, titre: str, entreprise: str, lieu: str | None, texte: str, publiee: date | None = None,
          contrat: str | None = None, texte_lu: bool = True, today: date | None = None) -> Verdict:
    today = today or TODAY
    t_titre = norm(titre)
    why = titre_exclu(prof, titre)
    if why:
        return Verdict(False, "intitulé", f"intitulé exclu (« {why} »)")
    if prof.exclure_entreprise.search(norm(entreprise)) or prof.exclure_entreprise.search(t_titre):
        return Verdict(False, "employeur", "employeur exclu (université canadienne exigée)")
    t_texte = norm(f"{texte} {contrat or ''}")
    if not (prof.stage.search(t_titre) or prof.stage_texte.search(t_texte)):
        return Verdict(False, "stage", "pas un stage (ni l'intitulé ni le texte)" if texte_lu else
                       "pas de « stage » dans l'intitulé (texte non lu)")
    place, hors_qc, why = lieu_de(prof, lieu, titre, texte)
    if place is None:
        return Verdict(False, "lieu", why)
    code, where, passage = session_de(prof, titre, texte)
    if code == "hiver":
        return Verdict(False, "session", f"session hiver 2027 ({where})")
    if code == "perime":
        return Verdict(False, "session", f"session passée ou hors créneau ({where} : « {passage[:60]} »)")
    if publiee and (today - publiee).days > prof.jours:
        return Verdict(False, "ancienne", f"publiée le {publiee.isoformat()}, il y a plus de {prof.jours} jours")
    zone = f"{t_titre} {t_texte}"
    m = prof.exclure_texte.search(zone)
    if m:
        return Verdict(False, "éligibilité", f"éligibilité : « {m.group(0)} »")
    fam, src = famille_titre(prof, titre), "intitulé"
    if fam is None:
        fam, src = famille_texte(prof, texte), "texte"
    if fam is None:
        return Verdict(False, "famille", "aucune famille du profil (intitulé ni texte)" if texte_lu else
                       "intitulé sans famille du profil (texte non lu)")
    v = Verdict(True, famille=fam, famille_source=src, lieu=place, hors_qc=hors_qc, session=code, session_ou=where,
                session_passage=passage)
    s, p = prof.securite.search(zone), prof.permis.search(zone)
    v.securite, v.permis = (s.group(0) if s else ""), (p.group(0) if p else "")
    if not texte_lu:
        v.remarques.append("texte de l'annonce non lu par le robot : session et éligibilité à vérifier")
    return v


# --- note ------------------------------------------------------------------------------------------------------------
@dataclass
class Note:
    total: int
    base: int
    base_de: str
    competences: list[str]
    points_competences: int
    bonus: list[tuple[str, int]]

    def detail(self) -> str:
        parts = [f"{self.base_de} {self.base}"]
        if self.points_competences:
            parts.append(f"compétences +{self.points_competences}")
        parts += [f"{n} +{p}" for n, p in self.bonus]
        return " + ".join(parts) + f" = {self.total}"


def noter(prof: Profil, v: Verdict, titre: str, entreprise: str, texte: str, signal_employeur: int | None) -> Note:
    """Note /100 = note de la famille (ou signal de l'employeur s'il est plus haut) + compétences (plafond) + bonus."""
    base, base_de = v.famille.note, f"famille {v.famille.nom}"
    if signal_employeur is not None and signal_employeur > base:
        base, base_de = signal_employeur, "signal de l'employeur"
    zone = norm(f"{titre} {texte}")
    got, pts = [], 0
    for rx, n in prof.competences:
        m = rx.search(zone)
        if m:
            word = m.group(0)
            got.append(word.upper() if len(word) <= 5 else word)
            pts += n
    pts = min(pts, prof.competences_max)
    ctx = norm(f"{titre} {entreprise} {texte}")
    bonus = [(name, n) for name, rx, n in prof.bonus if rx.search(ctx)]
    total = max(0, min(100, base + pts + sum(n for _, n in bonus)))
    return Note(total, base, base_de, got, pts, bonus)


# --- colonnes du tableau ---------------------------------------------------------------------------------------------
DUREE = re.compile(r"\b(\d{1,2})(?:\s*(?:a|-|to)\s*(\d{1,2}))?\s*(semaines|weeks|mois|months)\b")
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre",
        "décembre"]
SESSION_LABEL = {"ete": "Été 2027", "automne": "Automne 2027", "aucune": "Session non écrite"}


def duree_de(texte: str) -> str:
    m = DUREE.search(norm(texte))
    if not m:
        return ""
    unit = {"weeks": "semaines", "months": "mois"}.get(m.group(3), m.group(3))
    return f"{m.group(1)}{'-' + m.group(2) if m.group(2) else ''} {unit}"


def colonnes(prof: Profil, v: Verdict, n: Note, o: "Offre") -> dict:
    lo, hi = prof.duree
    debut = f"{'1er' if prof.debut.day == 1 else prof.debut.day} {MOIS[prof.debut.month - 1]} {prof.debut.year}"
    dates = [SESSION_LABEL.get(v.session, v.session) + (f" ({v.session_ou})" if v.session_ou else "")]
    d = duree_de(o.texte)
    if d:
        dates.append(d)
    if v.session == "ete":
        dates.append(f"à négocier pour un début au {debut} ({lo}-{hi} semaines)")
    elif v.session == "automne":
        dates.append(f"à négocier : avancer le début au {debut} ({lo}-{hi} semaines)")
    else:
        dates.append(f"vérifier si un début au {debut} ({lo}-{hi} semaines) est possible")
    elig = ["Permis Stage coop international (EIC) à obtenir"]
    if v.permis:
        elig.append(f"l'annonce demande l'autorisation de travailler au Canada (« {v.permis} ») : le permis la donne")
    if v.securite:
        elig.append(f"vérification de sécurité (« {v.securite} ») : délai long, admissibilité à confirmer avec le recruteur")
    if v.hors_qc:
        elig.append("hors Québec, français requis")
    if not o.texte_lu:
        elig.append("texte non lu : restrictions à vérifier sur l'annonce")
    elif not (v.permis or v.securite):
        elig.append("aucune restriction écrite")
    why = f"{v.famille.nom} (note {v.famille.note}" + (", famille lue dans le texte)" if v.famille_source == "texte" else ")")
    if n.competences:
        why += f", l'offre cite {', '.join(n.competences[:6])}"
    if n.bonus:
        why += f" ; {', '.join(name for name, _ in n.bonus)}"
    if not o.texte_lu:
        action = "Ouvrir l'annonce (texte non lu) : vérifier session et éligibilité, puis postuler"
    elif v.securite:
        action = "Demander au recruteur si un étudiant français (permis Stage coop) est admissible, puis postuler"
    elif v.hors_qc:
        action = "Vérifier le lieu et l'exigence du français, puis postuler"
    elif v.session == "ete":
        action = f"Postuler en proposant un début au {debut}"
    elif v.session == "automne":
        action = f"Postuler en proposant d'avancer le début au {debut}"
    else:
        action = f"Vérifier les dates sur l'annonce, puis postuler en proposant un début au {debut}"
    notes = [x for x in [o.employeur.remarque if o.employeur else "", *v.remarques] if x]
    notes.append(f"note : {n.detail()}")
    notes.append(f"source : {o.source}" + (f", publiée le {o.publiee.isoformat()}" if o.publiee else ""))
    return {
        "Note /100": n.total, "Entreprise": o.entreprise, "Poste": o.titre, "Famille": v.famille.nom, "Lieu": v.lieu,
        "Statut de l'offre": "Ouverte – été 2027" if v.session == "ete" else "Ouverte – session à confirmer",
        "Dates / durée": " ; ".join(dates), "Éligibilité (étudiant français)": " ; ".join(elig),
        "Pourquoi ça colle à ton CV": why, "Prochaine action": action, "Lien": o.url, "Ma candidature": "À envoyer",
        "Date d'envoi": "", "Notes": " ; ".join(notes),
    }


# --- employeurs ------------------------------------------------------------------------------------------------------
@dataclass
class Employeur:
    nom: str
    categorie: str
    note_categorie: int
    signal: int | None
    aliases: list[str] = field(default_factory=list)
    site: str | None = None
    careers: str | None = None
    remarque: str = ""
    ats: str | None = None
    ident: str | None = None
    site_carriere: str | None = None
    detection: str = ""
    confiance: str = ""

    @property
    def noms(self) -> list[str]:
        return [self.nom, *self.aliases]


# Sites d'offres : leurs annonces ne sont lues que si robots.txt ET conditions d'utilisation le permettent.
# « conditions » : None = non lu (aucune annonce de ce site n'est ouverte) ; « releve » : ce qui a été constaté à la main
# le 13/12/2026. À chaque passage, seule la page d'accueil est redemandée (UA honnête) pour voir si l'accès a changé.
SITES_OFFRES = {
    "Jobillico": {"hosts": ("www.jobillico.com", "jobillico.com"), "conditions": None,
                  "releve": "page d'accueil, robots.txt et conditions d'utilisation derrière un défi anti-robot "
                            "Cloudflare (« Just a moment... », HTTP 403) : non contourné"},
    "Guichet-Emplois": {"hosts": ("www.guichetemplois.gc.ca", "www.jobbank.gc.ca", "guichetemplois.gc.ca",
                                  "jobbank.gc.ca"), "conditions": None, "sans_requete": True,
                        "releve": "robots.txt l'autorise (Crawl-delay 5) mais les conditions d'utilisation "
                                  "(jobbank.gc.ca/termsofuseseeker) l'interdisent : « Job Bank prohibits the use of any "
                                  "script, robot, spider, Web crawler, screen scraper, automated query program […] to "
                                  "access its services » ; ses données ouvertes mensuelles (open.canada.ca, licence du "
                                  "gouvernement ouvert – Canada) sont lues à la place"},
    "Workopolis": {"hosts": ("www.workopolis.com", "workopolis.com"), "conditions": None,
                   "releve": "page d'accueil, robots.txt et conditions d'utilisation derrière un défi anti-robot "
                             "Cloudflare (« Just a moment... », HTTP 403) : non contourné"},
    "LinkedIn": {"hosts": ("www.linkedin.com", "linkedin.com", "ca.linkedin.com", "fr.linkedin.com"),
                 "conditions": None, "sans_requete": True,
                 "releve": "robots.txt : « User-agent: * / Disallow: / » (« If you would like to crawl LinkedIn, please "
                           "email whitelist-crawl@linkedin.com to apply for white listing ») ; le brief l'exclut aussi : "
                           "jamais lu par le robot, recherches LinkedIn à ouvrir toi-même plus bas"},
    "HelloWork": {"hosts": ("www.hellowork.com", "hellowork.com"), "conditions": None, "sans_requete": True,
                  "releve": "conditions d'utilisation (hellowork-group.com/fr/legal/cgu-hellowork, version du "
                            "27/03/2025), art. 9.2 : « l'utilisation de systèmes automatisés ou de logiciels pour "
                            "extraire des données du Site […] à quelques fins que ce soit, commerciales ou non, est "
                            "strictement interdite » ; robots.txt interdit aussi ses pages de recherche ; site surtout "
                            "tourné vers la France : à consulter toi-même"},
}
JAMAIS = ("linkedin.", "indeed.")  # jamais lus, même si une adresse y mène
ANNONCE = re.compile(r"/details?/|/job/|/jobs/\d|offre-d-emploi/|/job-offer/|viewjob|/jobposting/|/posting/", re.I)
# … sauf les listes d'offres (« jobs.seqens.com/job/list-of-jobs.aspx » est la liste, pas une annonce)
LISTE = re.compile(r"list-of-jobs|job-?list|vacanc(?:y|ies)-list|/search|recherche|/liste", re.I)


def est_annonce(url: str) -> bool:
    path = urlsplit(url).path + "?" + urlsplit(url).query
    return bool(ANNONCE.search(path)) and not LISTE.search(path)


def site_offres(url: str | None) -> str | None:
    host = host_of(url or "")
    return next((name for name, s in SITES_OFFRES.items() if host in s["hosts"]), None)


def jamais(url: str | None) -> bool:
    return any(x in host_of(url or "") for x in JAMAIS)


def page_carriere(e: Employeur) -> str | None:
    """Colonne careers, si c'est une page de l'employeur (pas un site d'offres ni une annonce isolée)."""
    c = e.careers
    if not c or site_offres(c) or jamais(c) or est_annonce(c):
        return None
    return c


def load_employeurs(path: Path) -> list[Employeur]:
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    cats = cfg.get("categories") or {}
    out = []
    for name, e in (cfg.get("entreprises") or {}).items():
        e = e or {}
        out.append(Employeur(name, e.get("categorie", ""), int(cats.get(e.get("categorie"), 60)),
                             int(e["signal"]) if e.get("signal") is not None else None, list(e.get("aliases") or []),
                             e.get("site"), e.get("careers"), e.get("note") or ""))
    return out


def detecter(emps: list[Employeur], fetcher: Fetcher, browser: Browser | None, redetect: bool) -> None:
    """Page carrière et logiciel de recrutement (pipeline.discover), une seule fois par employeur (cache)."""
    cache = (yaml.safe_load(CACHE.read_text(encoding="utf-8")) or {}) if CACHE.exists() else {}
    todo = []
    for e in emps:
        careers = page_carriere(e)
        c = cache.get(e.nom)
        if c and not redetect and (c.get("careers_cfg") or None) == (careers or None) and (c.get("site_cfg") or None) == (e.site or None):
            e.ats, e.ident, e.site_carriere = c.get("ats"), c.get("identifiant"), c.get("site_carriere")
            e.detection, e.confiance = c.get("detection") or "", c.get("confiance") or ""
            continue
        direct = X.ats_from_url(careers)
        if direct:
            e.ats, e.ident, e.site_carriere = direct[0], direct[1], careers
            e.detection, e.confiance = "page carrière connue : lien direct vers le logiciel", "haute"
        elif not (e.site or careers):
            e.detection = "ni site officiel ni page carrière d'employeur dans employeurs_quebec.yaml"
        else:
            todo.append(e)
    if todo:
        print(f"ÉTAPE détection : {len(todo)} employeur(s) à explorer (résultat gardé dans {CACHE.relative_to(ROOT)})",
              flush=True)
        seeds = {e.nom: Seed(site=e.site or X.origin(page_carriere(e)), careers=page_carriere(e)) for e in todo}
        disc = Discoverer(fetcher, browser, seeds, lambda m: print(m, flush=True))
        firms = [Firm(row=0, name=e.nom, tier=e.categorie, aliases=e.aliases, site_carriere=page_carriere(e)) for e in todo]
        for e, f in zip(todo, disc.run(firms, use_browser=browser is not None, workers=6)):
            e.ats, e.ident = f.ats, f.identifiant
            e.site_carriere = f.site_carriere or page_carriere(e)
            e.confiance = f.confiance
            e.detection = " ; ".join([r for r in f.raisons if r][:4] + ([f"accès : {f.acces}"] if f.acces != "ok" else []))
    for e in emps:
        if not (e.ats or e.site_carriere):  # rien trouvé (site injoignable, refusé…) : refait au prochain passage
            cache.pop(e.nom, None)
            continue
        cache[e.nom] = {"ats": e.ats, "identifiant": e.ident, "site_carriere": e.site_carriere,
                        "careers_cfg": page_carriere(e), "site_cfg": e.site, "confiance": e.confiance,
                        "detection": e.detection,
                        "detecte_le": TODAY.isoformat() if e in todo else (cache.get(e.nom) or {}).get("detecte_le")}
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text("# Logiciel de recrutement des employeurs de config/employeurs_quebec.yaml, trouvé par "
                     "scripts/recherche_stage_quebec.py.\n# Corrigeable à la main (ats, identifiant, site_carriere) ; "
                     "--redetecter pour tout refaire.\n"
                     + yaml.safe_dump(dict(sorted(cache.items())), allow_unicode=True, sort_keys=False, width=160),
                     encoding="utf-8")


# --- collecte --------------------------------------------------------------------------------------------------------
def regler_adapters(prof: Profil) -> None:
    """Paramètres des adapters pour le Québec (dans ce processus seulement)."""
    workday.SEARCHES = prof.recherches
    workday.MAX_RESULTS = 200
    workday.COUNTRY = re.compile(r"^(?:canada|ca)$", re.I)      # facette « pays » du site : Canada au lieu de France
    workday.location_may_be_idf = lambda where: lieu_possible(prof, where)
    workday.idf_place = lambda _text: None                      # n'ouvrir que les intitulés du profil
    smartrecruiters.SEARCHES = ("", *prof.recherches)
    smartrecruiters.MAX_PAGES = 5
    generic.MAX_DETAILS = 80


SELECTORS: dict[str, dict] = X.SELECTORS


def liens_offres(page: Page, css: str | None, keep) -> list[tuple[str, str]]:
    """[(url, intitulé)] d'une liste d'offres : sélecteur CSS s'il est donné, liens repérés par discover, et liens
    d'annonce dont le texte est un stage du profil (« Étudiant(e) – Été 2027 », « Co-op Student » que discover ignore)."""
    found = dict(generic.offer_links(page, {"offer_link": css})) if css else {}
    if not found:
        found = dict(generic.offer_links(page, {}))
    for a in HTMLParser(page.text).css("a[href]"):
        url = absolute(page.final_url, a.attributes.get("href") or "")
        text = generic.clean_title(a.text(separator=" ", strip=True))
        if url and JOB_HREF.search(url) and 6 <= len(text) <= 180 and keep(text):
            found.setdefault(url.split("#")[0], text)
    return list(found.items())


def lister(ctx: Context, urls: list[str], css: str | None, keep, nom: str) -> list[RawOffer]:
    """Site maison / iCIMS / SuccessFactors : pages de liste -> annonces ; les intitulés du profil sont ouverts."""
    offers: dict[str, RawOffer] = {}
    errors, details = [], 0
    for url in urls:
        try:
            page = generic.fetch_listing(ctx, url, {})
        except SourceError as exc:
            errors.append(str(exc))
            continue
        here = urlsplit(page.final_url).path.rstrip("/")
        for link, title in liens_offres(page, css, keep):
            if link in offers or urlsplit(link).path.rstrip("/") == here or generic.LISTING_TITLE.match(title or ""):
                continue
            o = RawOffer(source="Site carrière", title=title, url=link, company=nom, ats="generic",
                         job_id=generic.job_key(link), detail_read=False)
            if (not title or ctx.title_prefilter(f"{title} {generic.slug_words(link)}")) and details < generic.MAX_DETAILS:
                details += 1
                d = generic.read_detail(ctx, link)
                if d:
                    if d["title"] and (not title or len(title.split()) <= 2):
                        o.title = generic.clean_title(d["title"])
                    o.location, o.text, o.published, o.contract = d["location"], d["text"], d["published"], d["contract"]
                    o.detail_read = True
            offers[link] = o
    if not offers and errors and len(errors) == len(urls):
        raise SourceError(" ; ".join(dict.fromkeys(errors))[:300])
    return list(offers.values())


def phenom(ctx: Context, url: str, nom: str, prof: Profil) -> list[RawOffer] | None:
    """Sites carrière Phenom (careers.xxx.com) : recherches du profil dans les données de la page (phApp.ddo).
    Même lecture que extraction_entreprises.phenom, avec les mots du profil au lieu de « stage Paris ». None si ce
    n'est pas un site Phenom."""
    import json
    page = ctx.fetcher.get(url)
    if not page.ok or "phApp.ddo" not in page.text:
        return None
    parts = urlsplit(page.final_url)
    prefix = "/".join(parts.path.split("/")[:3])
    search = f"{parts.scheme}://{parts.netloc}{prefix}/search-results"
    jobs: dict[str, dict] = {}
    for kw in prof.recherches:
        start = 0
        while start < 200:
            p = ctx.fetcher.get(f"{search}?keywords={quote(kw)}&from={start}&s=1")
            if not p.ok or "phApp.ddo = " not in p.text:
                break
            i = p.text.find("phApp.ddo = ")
            try:
                data = json.JSONDecoder().raw_decode(p.text[i + len("phApp.ddo = "):])[0]
            except ValueError:
                break
            res = data.get("eagerLoadRefineSearch") or {}
            batch = (res.get("data") or {}).get("jobs") or []
            for j in batch:
                if j.get("jobId"):
                    jobs[str(j["jobId"])] = j
            start += len(batch)
            if not batch or start >= int(res.get("totalHits") or 0):
                break
    out = []
    for jid, j in jobs.items():
        slug = re.sub(r"[^a-z0-9]+", "-", (j.get("title") or "").lower()).strip("-")
        out.append(RawOffer(source="Site carrière", title=j.get("title") or "", company=nom,
                            location=j.get("cityStateCountry") or j.get("location") or "",
                            url=f"{parts.scheme}://{parts.netloc}{prefix}/job/{jid}/{slug}",
                            published=parse_day(j.get("postedDate")), contract=j.get("type"), ats="phenom",
                            job_id=jid, detail_read=False, text=j.get("descriptionTeaser") or ""))
    return out


def rmk_recherches(ctx: Context, page_url: str, prof: Profil) -> list[str] | None:
    """SuccessFactors « Recruiting Marketing » (jobs.xxx.com/search/?q=…) : pages de recherche du profil et leurs
    pages suivantes. None si la page n'est pas un site de ce type."""
    page = ctx.fetcher.get(page_url)
    if not page.ok or not ("jobTitle-link" in page.text or "rmkcdn" in page.text or "/search/?q=" in page.text):
        return None
    base = f"{urlsplit(page.final_url).scheme}://{urlsplit(page.final_url).netloc}"
    urls = []
    for kw in prof.recherches:
        urls += X.all_list_pages(ctx, f"{base}/search/?q={quote(kw)}&locationsearch=&searchResultView=LIST")
    return list(dict.fromkeys(urls))


def collecter(e: Employeur, ctx: Context, prof: Profil) -> tuple[list[RawOffer], str]:
    """(annonces brutes, comment elles ont été lues). SourceError si rien n'a pu être lu."""
    ats = (e.ats or "").lower()
    keep = ctx.title_prefilter
    tries: list[tuple[str, str | None, str | None]] = []
    if ats in BOARD_ADAPTERS and e.ident:
        tries.append((ats, e.ident, e.site_carriere))
    elif ats == "generic" and e.ident and e.ident != "site maison":
        tries.append(("generic", e.ident, e.site_carriere))
    for page in dict.fromkeys(u for u in (page_carriere(e), e.site_carriere) if u):
        if not (site_offres(page) or jamais(page) or "welcometothejungle" in page):
            tries.append(("maison", None, page))
    if not tries:
        raise SourceError("page carrière introuvable" + (f" ({e.detection})" if e.detection else ""))
    errors = []
    for kind, ident, page in tries:
        try:
            if kind in BOARD_ADAPTERS:
                offers, how = BOARD_ADAPTERS[kind](ctx, ident, page), kind
            elif kind == "generic" and ident.lower().startswith("yello:"):
                offers, how = yello.collect(ctx, ident, page), "Yello"
            elif kind == "generic" and ident.lower().startswith("icims:"):
                host = f"{ident.split(':', 1)[1]}.icims.com"
                urls = [f"https://{host}/jobs/search?ss=1&searchKeyword={quote(kw)}&in_iframe=1" for kw in prof.recherches]
                offers, how = lister(ctx, urls, "a.iCIMS_Anchor", keep, e.nom), f"iCIMS ({host})"
            elif kind == "generic":
                # éditeur sans connecteur (SuccessFactors, Taleo, Avature…) : sa page lue comme un site maison
                kind, ident = "maison", None
                if not page:
                    raise SourceError(f"{e.ident} détecté sans page de liste")
            if kind == "maison":
                offers = phenom(ctx, page, e.nom, prof)
                how = "Phenom"
                if offers is None:
                    urls = rmk_recherches(ctx, page, prof)
                    if urls:
                        offers, how = lister(ctx, urls, "a.jobTitle-link", keep, e.nom), "SuccessFactors (recherche)"
                    else:
                        offers, how = lister(ctx, X.all_list_pages(ctx, page), None, keep, e.nom), "site maison"
            if offers:
                how += f" via {page}" if kind == "maison" else ""
                if errors:  # un essai précédent a échoué (Workday refusé…) : dit dans le rapport
                    how += " (avant : " + " ; ".join(dict.fromkeys(errors))[:200] + ")"
                return offers, how
            errors.append(f"aucune annonce sur {page or ident}")
        except SourceError as exc:
            errors.append(str(exc))
        except Exception as exc:  # noqa: BLE001 — une source en échec n'arrête pas le passage
            errors.append(f"{type(exc).__name__} : {exc}"[:200])
    if all(x.startswith("aucune annonce") for x in errors):
        return [], "aucune annonce publiée"
    wd_host = host_of(f"https://{e.ident}") if e.ident else ""
    if ats == "workday" and (domain_key(f"https://{wd_host}") in getattr(ctx.fetcher, "throttled", set())
                             or wd_host in ctx.fetcher.refused_hosts
                             or any(re.search(r"429|bloqué|anti-robot", x) for x in errors)):
        raise SourceError(WORKDAY_MSG)
    raise SourceError(" ; ".join(dict.fromkeys(errors))[:400])


WORKDAY_MSG = ("Workday refuse le robot depuis cette machine (défi anti-robot Cloudflare, non contourné) : "
               "offres de ce Workday prises dans la base publique")
WORKDAY_REFUSE = re.compile(r"Workday refuse le robot")


def annonce_connue(e: Employeur) -> str | None:
    """Colonne careers qui est une annonce (Jobillico, Workopolis, page de détail) : lue à part, si permis."""
    c = e.careers
    if not c or jamais(c):
        return None
    return c if est_annonce(c) else None


def site_offres_permis(name: str, fetcher: Fetcher, url: str) -> str | None:
    """None si le site d'offres peut être lu pour cette adresse, sinon le motif."""
    s = SITES_OFFRES[name]
    if not s["conditions"]:
        return f"{name} non utilisé : {s['releve']}"
    if not fetcher.allowed(url):
        return f"{name} : adresse interdite par robots.txt"
    return None


# --- offres ----------------------------------------------------------------------------------------------------------
@dataclass
class Offre:
    source: str
    entreprise: str
    titre: str
    url: str
    lieu: str = ""
    texte: str = ""
    publiee: date | None = None
    contrat: str = ""
    texte_lu: bool = False
    employeur: Employeur | None = None
    verdict: Verdict | None = None
    note: Note | None = None
    doublon_de: str = ""


# « Dorval, QC, CAN, H4S 2A3 » : lieu écrit dans la page quand elle ne le donne pas en données structurées (SuccessFactors)
PLACE = re.compile(r"\b([A-ZÀ-Ý][\w'’.\- ]{1,40}?),\s*(?:QC|Qu[ée]bec|ON|Ontario|NB|NS|BC|AB|MB|SK|PE|NL)\b"
                   r"(?:,\s*(?:CA|CAN|Canada)\b)?")


def lire(o: RawOffer, fetcher: Fetcher, browser: Browser | None) -> None:
    """Texte de l'annonce (API Workday, JSON-LD, sinon HTML ; navigateur en repli), et lieu lu dans la page s'il manque."""
    if jamais(o.url) or (site_offres(o.url) and SITES_OFFRES[site_offres(o.url)]["conditions"] is None):
        return
    if not (o.detail_read and len(o.text or "") >= 300):
        X.enrich(o, fetcher, None)
        if browser is not None and len(o.text or "") < 300 and o.ats not in ("workday",):
            X.enrich(o, fetcher, browser)
    if not (o.location or "").strip() and o.ats not in ("workday",):
        from pipeline.adapters.base import html_to_text
        page = fetcher.get(o.url, max_age=DETAIL_MAX_AGE)
        m = PLACE.search(html_to_text(page.text)) if page.ok else None
        if m:
            o.location = m.group(0).strip()


def over_budget() -> bool:
    return X.STOP.is_set() or (time.monotonic() - START) / 60 > BUDGET_MIN


@dataclass
class Bilan:
    source: str
    statut: str = "lu"
    comment: str = ""
    annonces: int = 0
    examinees: int = 0
    gardees: int = 0
    exclues: Counter = field(default_factory=Counter)
    secondes: float = 0.0
    offres: list = field(default_factory=list)
    pertinentes: int = 0      # annonces dont l'intitulé est un stage ou une famille du profil


def traiter_employeur(e: Employeur, prof: Profil, fetcher: Fetcher, browser: Browser | None,
                      offres: list[Offre], lock: threading.Lock) -> Bilan:
    b = Bilan(e.nom)
    t0 = time.monotonic()
    if over_budget():
        b.statut, b.comment = "non lu", "laissé faute de temps (BUDGET_MIN)"
        return b
    X.SITE.deadline = time.monotonic() + SITE_CAP_MIN * 60
    try:
        _traiter(e, prof, fetcher, browser, b)
    finally:
        X.SITE.deadline = None
    b.secondes = time.monotonic() - t0
    with lock:
        offres.extend(b.offres)
    return b


def examiner(r: RawOffer, e: Employeur, prof: Profil, fetcher: Fetcher, browser: Browser | None, b: "Bilan") -> Offre:
    """Une annonce : intitulé et lieu d'abord (sans ouvrir la page), puis lecture du texte et décision complète."""
    source = r.source if r.source != "Site cabinet" else "Site carrière"
    title = (r.title or "").strip()
    if title:
        why = titre_exclu(prof, title)
        v = (Verdict(False, "intitulé", f"intitulé exclu (« {why} »)") if why else
             Verdict(False, "lieu", f"hors Canada ({r.location[:60]})") if r.location and not lieu_possible(prof, r.location) else
             Verdict(False, "stage", "intitulé sans « stage » ni famille du profil") if not prefiltre(prof, title) else None)
        if v is not None:  # pas besoin d'ouvrir l'annonce
            b.exclues[v.categorie] += 1
            return Offre(source, e.nom, title, r.url, r.location or "", publiee=r.published, verdict=v, employeur=e)
    try:
        lire(r, fetcher, browser)
    except SourceError:
        pass
    except Exception as exc:  # noqa: BLE001
        r.extra["page"] = f"erreur {type(exc).__name__}"
    title = (r.title or "").strip() or "(intitulé non lu)"
    text = r.text or ""
    if not (r.title or "").strip() and len(text) < 200:  # annonce connue dont la page n'a pas pu être lue
        b.exclues["non lue"] += 1
        return Offre(source, e.nom, title, r.url, r.location or "", employeur=e, verdict=Verdict(
            False, "non lue", f"annonce non lue ({r.extra.get('page') or 'page vide'})"))
    o = Offre(source, e.nom, title, r.url, r.location or "", text, r.published, r.contract or "", len(text) >= 200, e)
    o.verdict = juger(prof, title, e.nom, o.lieu, text, o.publiee, o.contrat, o.texte_lu)
    o.verdict = famille_hors_liste(o.verdict, e)
    if o.verdict.garde:
        o.note = noter(prof, o.verdict, title, e.nom, text, e.signal)
        b.gardees += 1
    else:
        b.exclues[o.verdict.categorie] += 1
    return o


def famille_hors_liste(v: Verdict, e: Employeur) -> Verdict:
    """Employeur hors de la liste (base publique) ou inconnu (Guichet-Emplois) : la famille doit se lire dans
    l'intitulé ; lue seulement dans le texte (« AI », « design » chez un studio de jeu ou une firme de trading), on écarte."""
    if v.garde and v.famille_source == "texte" and e.categorie in (HORS_LISTE, "Guichet-Emplois"):
        return Verdict(False, "famille", f"employeur hors de ta liste : famille « {v.famille.nom} » lue seulement dans "
                                         "le texte, pas dans l'intitulé")
    return v


def _traiter(e: Employeur, prof: Profil, fetcher: Fetcher, browser: Browser | None, b: "Bilan") -> None:
    ctx = Context(fetcher, browser, lambda m: None, lambda t: prefiltre(prof, t), SELECTORS)
    raw: list[RawOffer] = []
    try:
        raw, b.comment = collecter(e, ctx, prof)
    except SourceError as exc:
        b.statut, b.comment = "en échec", str(exc)
    known = annonce_connue(e)
    if known and not any(r.url.rstrip("/") == known.rstrip("/") for r in raw):
        board = site_offres(known)
        refus = site_offres_permis(board, fetcher, known) if board else None
        if refus:
            b.comment += f" ; annonce connue non lue ({refus})"
        else:
            raw.append(RawOffer(source=board or "Site carrière", title="", url=known, company=e.nom, detail_read=False))
    b.annonces = len(raw)
    b.pertinentes = sum(1 for r in raw if not r.title or prefiltre(prof, r.title))
    found = []
    for r in raw:
        try:
            X.check_site_deadline()
        except SourceError:
            b.comment += " ; coupé par la limite de temps par employeur"
            break
        found.append(examiner(r, e, prof, fetcher, browser, b))
    b.examinees = len(found)
    b.offres = found


# --- base publique job-board-data ----------------------------------------------------------------------------------
# Comptes de la base dont l'identifiant ne dit pas le nom de l'employeur
BASE_NOMS = {"workday:ag": "Airbus Canada", "workday:globalhr": "Pratt & Whitney Canada (RTX)",
             "workday:geaerospace": "GE Aerospace", "workday:gea": "GEA", "workday:jci": "Johnson Controls",
             "workday:firstquality": "First Quality", "workday:flir": "Teledyne FLIR"}
HORS_LISTE = "Hors liste (base publique)"


def traiter_base(prof: Profil, emps: list[Employeur], fetcher: Fetcher, offres: list[Offre], lock: threading.Lock,
                 hors_liste: bool) -> Bilan:
    """Copie du jour de github.com/Feashliaa/job-board-data (aucun site visité pour la liste) : stages au Québec des
    employeurs de la liste (Workday surtout, illisible d'ici) et, en passage complet, des entreprises hors liste."""
    b = Bilan("Base publique (job-board-data)")
    t0 = time.monotonic()
    base = B.DIR
    try:
        meta = __import__("json").loads((base / "metadata.json").read_text(encoding="utf-8"))
        day = str(meta.get("last_updated", ""))[:10]
        if (TODAY - date.fromisoformat(day)).days > B.MAX_AGE_DAYS:
            b.statut, b.comment = "non lu", f"base publique trop ancienne (copie du {day})"
            return b
    except (OSError, ValueError) as exc:
        b.statut, b.comment = "non lu", f"base publique absente ou illisible ({type(exc).__name__}) : " \
                                        "git clone --depth 1 https://github.com/Feashliaa/job-board-data data/base_publique"
        return b
    by_key = {k: e for e in emps for k in B.keys_of_employer(e.ats, e.ident)}
    by_name = {B.squash(n): e for e in emps for n in e.noms}
    pseudo: dict[str, Employeur] = {}
    raws: list[tuple[Employeur, RawOffer]] = []
    total = 0
    import gzip
    import json
    for chunk in sorted((base / "chunks").glob("*.json.gz")):
        try:
            batch = json.load(gzip.open(chunk, "rt", encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for r in batch:
            total += 1
            title, where = (r.get("title") or "").strip(), r.get("location") or ""
            if not r.get("url") or not title or jamais(r["url"]):
                continue
            ps = [x for x in parties(where) if not etranger(x)]
            if not any(au_quebec(prof, x) for x in ps):  # Québec seulement : pas de texte pour vérifier le français
                continue
            keys = B.keys_of_record(r)
            name = next((BASE_NOMS[k] for k in keys if k in BASE_NOMS), None) or B.display_name(r)
            e = next((by_key[k] for k in keys if k in by_key), None) or by_name.get(B.squash(name))
            if e is None and not (hors_liste and prof.stage.search(norm(title))):
                continue
            if e is None:
                e = pseudo.get(name) or pseudo.setdefault(name, Employeur(
                    name, HORS_LISTE, 0, None, remarque="Hors de ta liste d'employeurs (trouvé dans la base publique)"))
            raws.append((e, RawOffer(source="Base publique", title=title, url=r["url"], company=name, location=where,
                                     ats=(r.get("ats") or "").lower() or None, published=B.day_of(r.get("first_seen")),
                                     detail_read=False)))
    b.annonces = len(raws)
    found = []
    for e, r in raws:
        if over_budget():
            b.comment = "lecture arrêtée par BUDGET_MIN ; "
            break
        found.append(examiner(r, e, prof, fetcher, None, b))
    b.examinees, b.offres = len(found), found
    b.comment += (f"copie du {day} : {total} offres, {len(raws)} au Québec pour {len({e.nom for e, _ in raws})} "
                  f"employeur(s) dont {len(pseudo)} hors liste")
    b.secondes = time.monotonic() - t0
    with lock:
        offres.extend(found)
    return b


# --- sites d'offres --------------------------------------------------------------------------------------------------
def traiter_sites_offres(prof: Profil, fetcher: Fetcher, offres: list[Offre], lock: threading.Lock) -> list[Bilan]:
    """Jobillico, Guichet-Emplois, Workopolis : seulement si conditions d'utilisation ET robots.txt le permettent.
    Aucun ne le permet au 13/12/2026 : on note pourquoi, et le Guichet-Emplois passe par ses données ouvertes."""
    out = []
    for name, s in SITES_OFFRES.items():
        b = Bilan(name)
        t0 = time.monotonic()
        if s.get("sans_requete"):  # conditions lues : le site n'est pas interrogé du tout
            b.statut, b.comment = "non utilisé", s["releve"]
        else:
            home = f"https://{s['hosts'][0]}/"
            try:
                page = fetcher.get(home, max_age=timedelta(hours=10))
            except Exception as exc:  # noqa: BLE001
                page = Page(home, home, 0, error=f"{type(exc).__name__}: {exc}")
            refus = fetcher.refused_hosts.get(host_of(home))
            if page.blocked or refus:
                b.statut, b.comment = "en échec", f"{s['releve']} (encore ce jour : HTTP {page.status})"
            elif not page.ok:
                b.statut, b.comment = "en échec", f"page d'accueil illisible ({page.error or page.status}) ; {s['releve']}"
            else:
                b.statut = "non utilisé"
                b.comment = ("le site répond de nouveau au robot : relire robots.txt et les conditions d'utilisation "
                             "avant d'écrire un connecteur (relevé précédent : " + s["releve"] + ")")
        b.secondes = time.monotonic() - t0
        out.append(b)
        print(f"  {name} : {b.statut} ({clean(b.comment)[:200]})", flush=True)
    b = traiter_guichet_donnees(prof, fetcher, offres, lock)
    out.append(b)
    print(f"  {b.source} : {b.statut}, {b.comment} ; {b.gardees} gardée(s), exclues {dict(b.exclues) or 0} "
          f"({b.secondes:.0f} s)", flush=True)
    return out


# --- Guichet-Emplois : données ouvertes ------------------------------------------------------------------------------
# Toutes les offres du Guichet-Emplois, un fichier par mois (open.canada.ca, licence du gouvernement ouvert – Canada).
# Ni nom d'employeur ni adresse d'annonce dans ces fichiers : le lien est une recherche Guichet-Emplois (intitulé + ville)
# que la personne ouvre elle-même ; le site n'est jamais interrogé par le script.
GUICHET_SOURCE = "Guichet-Emplois (données ouvertes)"
GUICHET_API = "https://open.canada.ca/data/api/action/package_show?id=ea639e28-c0fc-48bf-b5dd-b8899bd43072"
GUICHET_DIR = ROOT / "data" / "guichet_emplois"
GUICHET_EMPLOYEUR = "Employeur non publié (Guichet-Emplois)"
GUICHET_RECHERCHE = "https://www.jobbank.gc.ca/jobsearch/jobsearch?searchstring={q}&locationstring={ou}"


def guichet_fichiers(fetcher: Fetcher, depuis: date) -> list[tuple[str, str]]:
    """(nom, adresse) des fichiers mensuels en français mis en ligne depuis « depuis » (les plus anciens ne contiennent
    que des offres publiées avant la fenêtre de publiee_depuis_jours)."""
    import json
    page = fetcher.get(GUICHET_API, max_age=timedelta(hours=12))
    if not page.ok:
        raise SourceError(f"catalogue open.canada.ca illisible ({page.error or 'HTTP ' + str(page.status)})")
    out = []
    for r in json.loads(page.text)["result"]["resources"]:
        url, created = r.get("url") or "", (r.get("created") or "")[:10]
        if "fr" in (r.get("language") or []) and url.endswith(".csv") and created and \
                date.fromisoformat(created) >= depuis:
            out.append((r.get("name") or Path(urlsplit(url).path).name, url))
    return out


def guichet_telecharger(fetcher: Fetcher, url: str) -> Path:
    """Fichier mensuel en cache sous data/guichet_emplois (il ne change plus une fois publié)."""
    path = GUICHET_DIR / Path(urlsplit(url).path).name
    if path.exists() and path.stat().st_size > 0:
        return path
    if not fetcher.allowed(url):
        raise SourceError(f"téléchargement interdit par robots.txt ({host_of(url)})")
    GUICHET_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    fetcher.network_requests += 1
    with fetcher.client.stream("GET", url, timeout=300) as r:
        if r.status_code != 200:
            raise SourceError(f"{path.name} : HTTP {r.status_code}")
        with tmp.open("wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
    tmp.replace(path)
    return path


def guichet_lignes(path: Path):
    """Lignes du fichier : UTF-16 et tabulations jusqu'ici, UTF-8 et virgules acceptés au cas où."""
    head = path.open("rb").read(4)
    enc = "utf-16" if head[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    with path.open(encoding=enc, newline="", errors="replace") as f:
        first = f.readline()
        f.seek(0)
        yield from csv.DictReader(f, delimiter="\t" if "\t" in first else ",")


def _champ(row: dict, debut: str) -> str:
    """Valeur d'une colonne dont on connaît le début du nom (apostrophes droites ou courbes selon les mois)."""
    v = next((v for k, v in row.items() if k and k.replace("’", "'").startswith(debut)), "") or ""
    return "" if v.strip() in ("NA", "N/A") else v.strip()


def _jour(s: str) -> date | None:
    try:
        return date(*map(int, s.replace("-", "/").split("/")[:3]))
    except (ValueError, TypeError):
        return None


def traiter_guichet_donnees(prof: Profil, fetcher: Fetcher, offres: list[Offre], lock: threading.Lock) -> Bilan:
    b = Bilan(GUICHET_SOURCE)
    t0 = time.monotonic()
    depuis = TODAY - timedelta(days=prof.jours)
    emp = Employeur(GUICHET_EMPLOYEUR, "Guichet-Emplois", 0, None,
                    remarque="nom de l'employeur absent des données ouvertes : il est sur l'annonce (lien = recherche "
                             "Guichet-Emplois par intitulé et ville)")
    try:
        fichiers = guichet_fichiers(fetcher, depuis)
        paths = [guichet_telecharger(fetcher, url) for _, url in fichiers]
    except SourceError as exc:
        b.statut, b.comment, b.secondes = "en échec", str(exc), time.monotonic() - t0
        return b
    except Exception as exc:  # noqa: BLE001
        b.statut, b.comment = "en échec", f"données ouvertes illisibles ({type(exc).__name__}: {exc})"
        b.secondes = time.monotonic() - t0
        return b
    qc = recentes = 0
    vues: dict[tuple[str, str], tuple[date, dict]] = {}
    for path in paths:
        for row in guichet_lignes(path):
            if not prof.quebec.search(norm(_champ(row, "Provinces/Territoires"))):
                continue  # Québec seulement : sans le texte de l'annonce, l'exigence du français ne se vérifie pas
            qc += 1
            publiee = _jour(_champ(row, "Date initiale affichage"))
            if publiee is None or publiee < depuis:
                continue
            recentes += 1
            title = _champ(row, "Appellation affichée") or _champ(row, "Appellation d'emploi")
            if not prof.stage.search(norm(title)):
                continue
            key = (cle_titre(title), norm(_champ(row, "Ville")))
            if key not in vues or publiee > vues[key][0]:  # même intitulé, même ville : republication, on garde la dernière
                vues[key] = (publiee, row)
    for publiee, row in vues.values():
        title = _champ(row, "Appellation affichée") or _champ(row, "Appellation d'emploi")
        ville = _champ(row, "Ville")
        lieu = f"{ville}, {_champ(row, 'Provinces/Territoires')}".strip(", ")
        debut = _jour(_champ(row, "Date de début"))
        # le peu que le fichier dit de l'offre, en phrases, pour que les motifs de session du profil s'y appliquent
        texte = " ".join(x for x in [
            f"Début le {debut.day} {MOIS[debut.month - 1]} {debut.year}." if debut else "",
            f"Profession : {_champ(row, 'Code CNP21 nom')}." if _champ(row, "Code CNP21 nom") else "",
            f"Langue : {_champ(row, 'Langue officielle')}." if _champ(row, "Langue officielle") else ""] if x)
        contrat = " ".join(x for x in (_champ(row, "Conditions d'emploi"), _champ(row, "Période d'emploi")) if x)
        url = GUICHET_RECHERCHE.format(q=quote(title), ou=quote(f"{ville}, QC" if ville else "QC"))
        o = Offre(GUICHET_SOURCE, emp.nom, title, url, lieu, texte, publiee, contrat, False, emp)
        o.verdict = juger(prof, title, emp.nom, lieu, texte, publiee, contrat, False)
        o.verdict = famille_hors_liste(o.verdict, emp)
        if o.verdict.garde:
            if debut:
                o.verdict.remarques.append(f"début indiqué sur le Guichet-Emplois : {debut:%d/%m/%Y}")
            o.note = noter(prof, o.verdict, title, emp.nom, texte, None)
            b.gardees += 1
        else:
            b.exclues[o.verdict.categorie] += 1
        b.offres.append(o)
    b.annonces = b.examinees = len(b.offres)
    b.comment = (f"{len(paths)} fichier(s) mensuel(s) ({', '.join(n.split(' Job Postings')[0] for n, _ in fichiers)}) : "
                 f"{qc} offres au Québec, {recentes} publiées depuis {prof.jours} jours, {len(b.offres)} avec un mot "
                 f"de stage dans l'intitulé (republications regroupées) ; ces fichiers effacent les années des intitulés "
                 f"(« Stage … (Été ) ») : la session vient de la date de début quand elle est donnée")
    b.secondes = time.monotonic() - t0
    with lock:
        offres.extend(b.offres)
    return b


# --- dédoublonnage ---------------------------------------------------------------------------------------------------
GENDER = re.compile(r"\b(?:h f|f h|m f|f m|h f x|f h x|m w|w m|x)\b")


def cle_titre(t: str) -> str:
    return " ".join(GENDER.sub(" ", norm(t)).split())


def dedoublonner(gardees: list[Offre]) -> list[tuple[Offre, Offre]]:
    """Même offre vue deux fois (site carrière et site d'offres, ou deux recherches) : la mieux lue reste."""
    pairs = []
    rank = lambda o: (o.source == "Site carrière", o.texte_lu, o.note.total if o.note else 0)  # noqa: E731
    kept: list[Offre] = []
    for o in sorted(gardees, key=rank, reverse=True):
        twin = next((k for k in kept if (k.url.rstrip("/") == o.url.rstrip("/")) or (
            (k.entreprise == o.entreprise or GUICHET_EMPLOYEUR in (k.entreprise, o.entreprise))
            and fuzz.token_sort_ratio(cle_titre(k.titre), cle_titre(o.titre)) >= 92
            and norm(k.lieu)[:12] == norm(o.lieu)[:12])), None)
        if twin is None:
            kept.append(o)
        else:
            o.doublon_de = twin.url
            pairs.append((twin, o))
    return pairs


# --- sorties ---------------------------------------------------------------------------------------------------------
def clean(s) -> str:
    return re.sub(r"\s+", " ", str(s if s is not None else "")).strip()


LINKEDIN_RECHERCHE = "https://www.linkedin.com/jobs/search/?keywords={q}&location={ou}"


def liens_linkedin(prof: Profil) -> list[tuple[str, str]]:
    """Recherches LinkedIn à ouvrir soi-même, connecté à son compte : « stagiaire » + chaque famille du profil, puis
    les mots de stage du profil seuls, au Québec. Le script ne les ouvre jamais."""
    tetes = [re.split(r"\s+[&/]\s+", f.nom)[0] for f in prof.familles]  # « Maintenance & fiabilité » -> « Maintenance »
    mots = [f"stagiaire {t}" for t in tetes]
    mots += [m for m in prof.recherches if m not in mots]
    return [(m, LINKEDIN_RECHERCHE.format(q=quote(m), ou=quote("Québec, Canada"))) for m in mots]


def write_outputs(rows: list[dict], exclues: list[Offre], bilans: list[Bilan], doublons, stem: Path, prof: Profil,
                  examinees: int, minutes: float, refus: list[tuple[str, str]]) -> None:
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Font, PatternFill
    stem.parent.mkdir(parents=True, exist_ok=True)
    with stem.with_suffix(".csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(COLUMNS)
        for r in rows:
            w.writerow([clean(r[c]) for c in COLUMNS])
    wb = Workbook()
    ws = wb.active
    ws.title = "Stages Québec"
    widths = [9, 26, 48, 26, 28, 26, 48, 48, 60, 48, 50, 16, 13, 70]
    ws.append(COLUMNS)
    for i, wdt in enumerate(widths, 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = wdt
        ws.cell(1, i).font = Font(bold=True, color="FFFFFF")
        ws.cell(1, i).fill = PatternFill("solid", fgColor="1F3864")
    for r in rows:
        ws.append([ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in (r[c] for c in COLUMNS)])
        link = ws.cell(ws.max_row, COLUMNS.index("Lien") + 1)
        link.hyperlink, link.font = link.value, Font(color="0563C1", underline="single")
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "C2"
    ws.auto_filter.ref = ws.dimensions
    ex = wb.create_sheet("Exclues")
    ex.append(["Entreprise", "Poste", "Lieu", "Motif", "Raison", "Source", "Lien"])
    for o in exclues:
        ex.append([ILLEGAL_CHARACTERS_RE.sub("", clean(v)) for v in
                   (o.entreprise, o.titre, o.lieu, o.verdict.categorie, o.verdict.raison, o.source, o.url)])
    li = wb.create_sheet("À chercher toi-même")
    li.append(["Site", "Recherche", "Lien", "Pourquoi le robot n'y va pas"])
    for q, url in liens_linkedin(prof):
        li.append(["LinkedIn", q, url, "robots.txt l'interdit à tout robot ; à ouvrir connecté à ton compte"])
    li.append(["HelloWork", "stage + Québec", "https://www.hellowork.com/fr-fr/",
               "conditions d'utilisation : extraction automatisée interdite, liens profonds soumis à autorisation"])
    so = wb.create_sheet("Sources")
    so.append(["Source", "Statut", "Annonces collectées", "Examinées", "Gardées", "Exclues", "Comment"])
    for b in bilans:
        so.append([b.source, b.statut, b.annonces, b.examinees, b.gardees, ", ".join(f"{k} {v}" for k, v in b.exclues.most_common()),
                   ILLEGAL_CHARACTERS_RE.sub("", clean(b.comment))])
    wb.save(stem.with_suffix(".xlsx"))

    md = [f"# Stages au Québec pour {prof.nom} : passage du {TODAY.isoformat()}", "",
          f"{examinees} annonces examinées, {len(rows)} gardées, {len(doublons)} doublon(s) retiré(s), en {minutes:.0f} min.",
          "", "## Par source", "",
          "| Source | Statut | Collectées | Examinées | Gardées | Exclues (pourquoi) | Remarque |",
          "|---|---|---:|---:|---:|---|---|"]
    for b in bilans:
        md.append(f"| {b.source} | {b.statut} | {b.annonces} | {b.examinees} | {b.gardees} | "
                  f"{', '.join(f'{k} {v}' for k, v in b.exclues.most_common()) or '-'} | {clean(b.comment).replace('|', '/')[:220]} |")
    failed = [b for b in bilans if b.statut not in ("lu",)]
    md += ["", "## Sources en échec ou non utilisées", ""]
    md += [f"- **{b.source}** ({b.statut}) : {clean(b.comment)}" for b in failed] or ["Aucune."]
    md += ["", "## LinkedIn et HelloWork : à consulter toi-même", "",
           "Le robot n'y va pas (raisons ci-dessus). Recherches LinkedIn prêtes, à ouvrir connecté à ton compte :", ""]
    md += [f"- [{q}]({url})" for q, url in liens_linkedin(prof)]
    md += ["", "HelloWork : ses conditions n'autorisent un lien que vers sa page d'accueil "
               "(https://www.hellowork.com/fr-fr/) ; y chercher « stage » avec le lieu « Québec ». La plupart des "
               "offres publiées sur LinkedIn le sont aussi sur le site carrière de l'employeur, déjà lu ci-dessus."]
    total = Counter()
    for b in bilans:
        total.update(b.exclues)
    md += ["", "## Exclusions, tous sites confondus", ""]
    md += [f"- {k} : {v}" for k, v in total.most_common()] or ["Aucune."]
    details = Counter(o.verdict.raison for o in exclues if o.verdict.categorie in ("éligibilité", "session", "lieu"))
    if details:
        md += ["", "Détail (lieu, session, éligibilité) :", ""] + [f"- {k} : {v}" for k, v in details.most_common(25)]
    md += ["", "## Dédoublonnage", ""]
    md += [f"- {a.entreprise} — {a.titre} : gardée depuis {a.source} ({a.url}), doublon depuis {b.source} ({b.url})"
           for a, b in doublons] or ["Aucun doublon."]
    if refus:
        md += ["", "## Sites qui refusent le robot (non contournés)", ""] + [f"- {h} : {why}" for h, why in refus]
    md += ["", "## Top 15", "", "| Note | Entreprise | Poste | Lieu | Statut |", "|---:|---|---|---|---|"]
    statut = "Statut de l'offre"
    md += [f"| {r['Note /100']} | {r['Entreprise']} | {clean(r['Poste']).replace('|', '/')} | {clean(r['Lieu'])[:40]} | "
           f"{r[statut]} |" for r in rows[:15]]
    stem.with_suffix(".md").write_text("\n".join(md) + "\n", encoding="utf-8")


# --- passage ---------------------------------------------------------------------------------------------------------
def main() -> None:
    X.SITE_CAP_S = SITE_CAP_MIN * 60
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--profil", default=str(ROOT / "config" / "profil_quebec.yaml"))
    ap.add_argument("--employeurs", default=str(ROOT / "config" / "employeurs_quebec.yaml"))
    ap.add_argument("--only", help="employeurs (ou site d'offres) dont le nom contient ce texte")
    ap.add_argument("--dry-run", action="store_true", help="rien n'est écrit dans out/ : lignes gardées et exclues affichées")
    ap.add_argument("--montrer", type=int, default=10, help="lignes gardées / exclues affichées en --dry-run")
    ap.add_argument("--sans-navigateur", action="store_true")
    ap.add_argument("--redetecter", action="store_true")
    ap.add_argument("--frais", action="store_true", help="ignore le cache HTTP")
    ap.add_argument("--sans-sites-offres", action="store_true")
    args = ap.parse_args()

    prof = load_profil(Path(args.profil))
    regler_adapters(prof)
    emps = load_employeurs(Path(args.employeurs))
    if args.only:
        key = norm(args.only)
        emps = [e for e in emps if any(key in norm(n) for n in e.noms)]
    boards = not args.sans_sites_offres and (not args.only or any(norm(args.only) in norm(n) for n in SITES_OFFRES))
    print(f"ÉTAPE profil : {prof.nom}, stage de {prof.duree[0]} à {prof.duree[1]} semaines dès le {prof.debut:%d/%m/%Y}, "
          f"{len(prof.familles)} familles ; {len(emps)} employeur(s){' + sites d’offres' if boards else ''}", flush=True)
    signal.signal(signal.SIGINT, X._on_stop)
    (ROOT / "data").mkdir(exist_ok=True)
    fetcher = X.PoliteFetcher(State(STATE), max_age=timedelta(hours=10), refresh=args.frais)
    browser = None if args.sans_navigateur else Browser(fetcher)
    offres: list[Offre] = []
    bilans: list[Bilan] = []
    lock = threading.Lock()
    try:
        detecter(emps, fetcher, browser, args.redetecter)
        print(f"ÉTAPE sites carrières : {len(emps)} employeur(s), {WORKERS} à la fois, {SITE_CAP_MIN:.0f} min au plus chacun",
              flush=True)
        done = [0]

        def one(e: Employeur) -> Bilan:
            b = traiter_employeur(e, prof, fetcher, browser if WORKERS == 1 else None, offres, lock)
            with lock:
                done[0] += 1
                print(f"  [{done[0]}/{len(emps)}] {e.nom} : {b.statut}, {b.annonces} annonce(s), {b.gardees} gardée(s), "
                      f"exclues {dict(b.exclues) or 0} ({b.secondes:.0f} s) — {clean(b.comment)[:160]}", flush=True)
            return b

        # le navigateur (Playwright) n'est pas partagé entre fils : employeurs lus sans lui, puis une 2e passe avec
        # lui pour ceux dont la page n'a rien donné en httpx
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            bilans = list(pool.map(one, emps))
        if browser is not None:
            retry = [i for i, b in enumerate(bilans) if not WORKDAY_REFUSE.search(b.comment) and (
                b.statut == "en échec" or (b.pertinentes == 0 and b.comment.startswith(("site maison", "aucune annonce"))))]
            retry = [i for i in retry if emps[i].site_carriere or page_carriere(emps[i])]
            if retry:
                print(f"ÉTAPE navigateur : {len(retry)} employeur(s) relus avec Playwright (pages chargées en JavaScript)",
                      flush=True)
            for i in retry:
                if over_budget():
                    break
                e = emps[i]
                with lock:
                    offres[:] = [o for o in offres if o.employeur is not e]
                b = traiter_employeur(e, prof, fetcher, browser, offres, lock)
                b.comment = (b.comment + " (navigateur)").strip()
                if b.pertinentes > bilans[i].pertinentes or (bilans[i].statut != "lu" and b.statut == "lu"):
                    bilans[i] = b
                else:  # rien de mieux au navigateur : on garde la première lecture
                    with lock:
                        offres[:] = [o for o in offres if o.employeur is not e] + bilans[i].offres
                print(f"  {e.nom} (navigateur) : {b.statut}, {b.annonces} annonce(s), {b.gardees} gardée(s) — "
                      f"{clean(b.comment)[:160]}", flush=True)
        print("ÉTAPE base publique : copie du jour de job-board-data (aucun site visité pour la liste)", flush=True)
        b = traiter_base(prof, emps, fetcher, offres, lock, hors_liste=not args.only)
        bilans.append(b)
        print(f"  {b.statut} : {b.comment} ; {b.gardees} gardée(s), exclues {dict(b.exclues) or 0} ({b.secondes:.0f} s)",
              flush=True)
        if boards:
            print("ÉTAPE sites d'offres québécois (robots.txt et conditions d'utilisation)", flush=True)
            bilans += traiter_sites_offres(prof, fetcher, offres, lock)
    finally:
        if browser is not None:
            browser.close()

    gardees = [o for o in offres if o.verdict and o.verdict.garde]
    exclues = [o for o in offres if o.verdict and not o.verdict.garde]
    doublons = dedoublonner(gardees)
    gardees = sorted((o for o in gardees if not o.doublon_de), key=lambda o: (-o.note.total, o.entreprise, o.titre))
    rows = [colonnes(prof, o.verdict, o.note, o) for o in gardees]
    minutes = (time.monotonic() - START) / 60
    refus = sorted(fetcher.refused_hosts.items())
    print(f"TERMINÉ en {minutes:.0f} min : {len(offres)} annonce(s) examinée(s), {len(rows)} gardée(s), "
          f"{len(exclues)} exclue(s), {len(doublons)} doublon(s)", flush=True)
    if refus:
        print(f"SITES QUI REFUSENT LE ROBOT (non contournés) : {refus[:20]}", flush=True)

    if args.dry_run:
        print(f"=== {min(args.montrer, len(rows))} GARDÉES (sur {len(rows)}) ===")
        for r in rows[:args.montrer]:
            print(" | ".join(clean(r[c])[:90] for c in ("Note /100", "Entreprise", "Poste", "Famille", "Lieu",
                                                         "Statut de l'offre", "Éligibilité (étudiant français)", "Lien")))
            print(f"      pourquoi : {clean(r['Pourquoi ça colle à ton CV'])} ; {clean(r['Notes'])[:200]}")
        print(f"=== {min(args.montrer, len(exclues))} EXCLUES (sur {len(exclues)}) ===")
        # un peu de chaque motif, pour voir les règles à l'œuvre
        by_cat: dict[str, list[Offre]] = {}
        for o in exclues:
            by_cat.setdefault(o.verdict.categorie, []).append(o)
        sample, i = [], 0
        while len(sample) < min(args.montrer, len(exclues)):
            for cat in by_cat.values():
                if i < len(cat) and len(sample) < args.montrer:
                    sample.append(cat[i])
            i += 1
        for o in sample:
            print(f"{o.entreprise} | {clean(o.titre)[:80]} | {clean(o.lieu)[:40]} | {o.verdict.categorie} : "
                  f"{clean(o.verdict.raison)[:110]} | {o.url}")
        print("(--dry-run : rien n'est écrit dans out/)")
    else:
        stem = ROOT / "out" / f"stages_quebec_{TODAY.isoformat()}{'_partiel' if args.only else ''}"
        write_outputs(rows, exclues, bilans, doublons, stem, prof, len(offres), minutes, refus)
        print(f"Écrit : {stem.with_suffix('.csv').relative_to(ROOT)}, .xlsx, .md", flush=True)
        print("=== TOP 15 ===")
        for r in rows[:15]:
            print(" | ".join(clean(r[c])[:80] for c in ("Note /100", "Entreprise", "Poste", "Lieu", "Statut de l'offre",
                                                         "Lien")))
    fetcher.close()


if __name__ == "__main__":
    main()
