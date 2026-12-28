"""Note d'une offre (0–100) d'après le TEXTE de la fiche, pas d'après l'intitulé.

note_fiche(entreprise, intitulé, texte) -> Note(note, etat, priorite, pourquoi)
  etat « lue »    : fiche lue, note donnée ;
  etat « à lire » : fiche non lue : AUCUNE note (note = None), seulement une priorité de lecture (1 = d'abord).
                    Une offre dont on n'a pas lu la fiche n'est jamais écartée pour sa note.

Grille simple : base de l'entreprise (poids du nom sur un CV), puis ajustement selon les missions réelles.
  - on compte les familles de missions de stratégie trouvées dans la fiche : ce sont les meilleures missions qui comptent,
    pas les tâches secondaires (réunions, communication, événements), qui n'enlèvent rien quand de vraies missions existent ;
  - une fiche sans aucune mission de stratégie descend, quel que soit le mot « stratégie » dans l'intitulé ;
  - un vrai métier hors cible (marketing, vente, code, comptabilité…) descend aussi.
La note sert à ordonner la lecture ; la décision se prend en ouvrant la fiche.
"""

from __future__ import annotations

import re
from typing import NamedTuple

from signal_mbb import firm, n, score2, SMALLSTRAT, MGMT, SUPPORT_IN_FIRM

TEXTE_MIN = 300  # en dessous, la page n'a pas vraiment été lue

BASE = {"MBB": 92, "T2": 84, "EYP": 82, "SK": 78, "RESTRUCT": 78, "BOUTIQUE": 76, "BIG4": 62, "AUDIT2": 56, "GENERALIST": 56,
        "ECON": 58, "FIN_ADV": 58, "IB_ELITE": 66, "IB_MIDTOP": 64, "IB": 60, "PE_TOP": 66, "PE_MID": 60, "SMALLFUND": 54,
        "AM": 54, "BPI": 62, "FLAGSHIP": 60, "LARGE": 56, "PUBLIC": 52, "ETI": 50, "UNKNOWN": 46, "STARTUP": 44}
CONSEIL = {"MBB", "T2", "EYP", "SK", "RESTRUCT", "BOUTIQUE", "SMALLSTRAT", "MGMT", "BIG4", "AUDIT2", "GENERALIST", "ECON", "FIN_ADV"}
PLAFOND = {"UNKNOWN": 60, "STARTUP": 60}  # une entreprise que personne ne connaît ne dépasse pas 60


def _rx(*p: str) -> re.Pattern:
    return re.compile("|".join(p))


# familles de missions de stratégie (texte sans accents, en minuscules) : (nom, points, motif)
FAMILLES = [
    ("plan stratégique", 5, _rx(r"plans? strategiques?", r"strategic plan", r"feuilles? de route strateg", r"strategic roadmap",
                                r"planification strategique", r"plan (?:a )?moyen terme", r"strategie a (?:moyen|long) terme",
                                r"strategy (?:definition|formulation)", r"orientations? strategiques?",
                                r"(?:elabor\w+|definition|construction|construire|definir)[^.]{0,40}strategie")),
    ("marché et concurrence", 4, _rx(r"etudes? de marches?", r"analyses? (?:de |du |des )?marches?", r"market (?:research|stud|analys|intelligence|sizing)",
                                     r"concurren(?:ce|ts?|tiel\w*)", r"competit(?:or|ors|ive)\b", r"benchmark", r"veille (?:strateg|marche|sector)",
                                     r"etudes? (?:strategiques?|sectorielles?|prospectives?)", r"tendances? d[eu]s? marches?", r"industry trends")),
    ("dirigeants", 4, _rx(r"\bcomex\b", r"\bcodir\b", r"comites? (?:executif|de direction|strategique)", r"directions? generales?",
                          r"executive committee", r"\bc-level\b", r"senior (?:management|leadership)", r"steering committee",
                          r"top management", r"comites? de pilotage", r"\bceo\b")),
    ("cas d'affaires et chiffres", 4, _rx(r"business (?:case|plan)s?", r"modelis\w+", r"modeli[sz]ation", r"financial model", r"\brentabilite\b",
                                          r"\broi\b", r"chiffrage", r"analyses? (?:financieres?|economiques?|quantitatives?)", r"quantitative")),
    ("recommandations", 4, _rx(r"recomman?dation", r"recommendations?", r"aide a la decision", r"decision.making", r"problem.solving",
                               r"diagnostics?", r"insights", r"analyses? strategiques?", r"strategic analys", r"leviers?", r"\blevers\b")),
    ("croissance et deals", 4, _rx(r"\bm ?& ?a\b", r"acquisitions? (?!client|de client|de talents)", r"due diligence", r"nouveaux marches", r"market entry",
                                   r"nouve(?:lles?|aux) (?:opportunites|axes de developpement|business models?)", r"growth (?:strateg|opportunit|initiative)",
                                   r"business models?", r"partenariats? strategiques?", r"expansion")),
    ("transformation", 3, _rx(r"projets? (?:de )?(?:transformation|strategiques?)", r"programmes? (?:de transformation|strategiques?)",
                              r"plan de transformation", r"transformation (?:projects?|programs?|initiatives?|office)", r"strategic (?:projects?|initiatives?)",
                              r"initiatives? (?:de transformation|strategiques?)", r"operating model", r"modele operationnel",
                              r"excellence operationnelle", r"optimis\w+ des process")),
    ("rattachement stratégie ou direction", 4, _rx(r"(?:direction|equipe|pole|departement|service) (?:de la )?strategi\w+",
                                                   r"(?:corporate|group|company) strategy", r"strategie (?:du |de )?groupe", r"strategy (?:team|department|office)",
                                                   r"(?:conseil|consulting) interne", r"consultants? internes?", r"internal consulting", r"ceo office",
                                                   r"rattache\w* (?:au|a la) (?:directeur general|direction generale|ceo|dg)\b")),
]
# le métier de la fiche est ailleurs : (nom, points retirés, motif, nombre de citations à partir duquel ça compte)
HORS = [
    ("marketing / communication", 12, _rx(r"campagnes?", r"reseaux sociaux", r"social media", r"community", r"branding", r"newsletters?",
                                          r"\bseo\b", r"plans? marketing", r"plan media", r"influenceurs?", r"merchandising"), 3),
    ("vente", 14, _rx(r"prospection", r"cold call", r"\bsdr\b", r"\bbdr\b", r"portefeuille clients?", r"closing", r"rendez-vous commerciaux",
                      r"lead generation", r"negociations? commerciales?"), 2),
    ("tech", 14, _rx(r"\bpython\b", r"\bjava\b", r"\bjavascript\b", r"developpement (?:logiciel|informatique|web)", r"\bdevops\b", r"\bkubernetes\b",
                     r"machine learning", r"\bpentest", r"\bc\+\+", r"ingenierie logicielle"), 3),
    ("comptabilité / back office", 12, _rx(r"comptab\w+", r"rapprochements?", r"facturation", r"saisie", r"back.?office", r"reglement.livraison",
                                           r"tresorerie", r"declarations? fiscales?"), 3),
    ("outils et support", 8, _rx(r"\bmoa\b", r"\bamoa\b", r"recette", r"specifications? fonctionnelles?", r"tickets?", r"support (?:utilisateurs?|aux utilisateurs)",
                                 r"power automate", r"sharepoint", r"\bteams\b", r"cahiers? de tests?"), 3),
    ("terrain / production", 12, _rx(r"\bchantiers?\b(?! data| strat| de transfo)", r"conducteur de travaux", r"soudage", r"atelier de production", r"ligne de production",
                                     r"maintenance"), 3),
]
INGENIEUR = _rx(r"(?:diplome|formation|ecole|profil|etudiant\w*)[^.]{0,40}ingenieur")
AUTRE_ECOLE = _rx(r"ecoles? de commerce", r"business school", r"universit", r"sciences po", r"\biae\b", r"\bmaster\b", r"management")

# intitulé d'une fiche NON LUE : par quoi commencer. Large exprès : au pire on ouvre une fiche pour rien.
PRIO1 = _rx(r"strat[ea]g\w*", r"startegy", r"chief of staff", r"bras droit", r"right hand", r"founder.?s? associate", r"conseil", r"consult\w*",
            r"transformation", r"business analy\w*", r"\bintelligence\b", r"prospective", r"organisation", r"charge\w* (?:e )?(?:de|d) (?:mission|etude|projet)s?",
            r"projets? transverses?", r"gouvernance", r"performance", r"etudes? de marche", r"market analy\w*", r"change management", r"innovation",
            r"developpement international", r"participations", r"\bpmo\b", r"operations? (?:strategy|excellence)", r"excellence operationnelle",
            r"pilotage", r"plan", r"\bveille\b", r"visiting associate", r"\btrainee\b", r"direction generale")


# adresse d'une page d'accueil ou d'une liste d'offres : le texte lu est celui du site, pas celui de la fiche
PAGE_LISTE = _rx(r"/accueil\.aspx/?(?:\?|$)", r"/careersite/\d+/home/?(?:\?|$)")


def page_de_liste(lien: str | None) -> bool:
    """Vrai si le lien mène à la page d'accueil du site carrière (Talentsoft, Cornerstone), commune à toutes ses offres."""
    return bool(PAGE_LISTE.search((lien or "").lower()))


class Note(NamedTuple):
    note: int | None
    etat: str       # « lue » ou « à lire »
    priorite: int   # 1 = à lire d'abord, 2 = ensuite (sans objet si la fiche est lue)
    pourquoi: str


def base(entreprise: str) -> tuple[int, str]:
    f = firm(entreprise)
    k = n(entreprise)
    if f == "SMALLSTRAT":
        return SMALLSTRAT[k], f
    if f == "MGMT":
        return MGMT[k], f
    return BASE.get(f, BASE["UNKNOWN"]), f


def note_fiche(entreprise: str, intitule: str, texte: str | None) -> Note:
    b, f = base(entreprise)
    if re.search(r"strategy ?&", intitule or "", re.I) and "pwc" in n(entreprise):  # branche stratégie de PwC
        b, f = BASE["T2"], "T2"
    if len((texte or "").strip()) < TEXTE_MIN:
        prio = 1 if PRIO1.search(n(intitule)) or f in CONSEIL else 2
        return Note(None, "à lire", prio, "fiche non lue : pas de note")
    t = n(f"{intitule}. {texte}")
    trouve = [(nom, pts) for nom, pts, rx in FAMILLES if rx.search(t)]
    gain = min(sum(p for _, p in trouve), 20)
    raisons = [f"base {b}"]
    note = b
    if f in CONSEIL and b >= 74:      # vrai cabinet de stratégie : le métier est connu, la fiche ne fait qu'ajuster
        note += min(gain, 6)
    elif len(trouve) >= 2:
        note += gain
    else:
        note -= 8
        raisons.append("presque aucune mission de stratégie dans la fiche")
    if trouve:
        raisons.append("+ " + ", ".join(nom for nom, _ in trouve))
    for nom, malus, rx, seuil in HORS:
        vus = len(rx.findall(t))
        # de vraies missions de stratégie (4 familles et plus) l'emportent sur des tâches secondaires
        if vus >= seuil and (len(trouve) < 4 or vus >= 3 * seuil):
            note -= malus
            raisons.append(f"- {nom} ({vus} mentions)")
    if f in CONSEIL and (score2(entreprise, intitule)[0] <= 44 or re.search(r"office manage|empfang|accueil", n(intitule))
                         or (SUPPORT_IN_FIRM.search(intitule or "") and not re.search(r"consult", n(intitule)))):
        note = min(note, 44)          # support interne d'un cabinet, stage réservé aux MBA ou basé aux États-Unis
        raisons.append("- pas un poste de conseil ouvert (support interne, MBA, États-Unis)")
    if INGENIEUR.search(t) and not AUTRE_ECOLE.search(t):
        note -= 15
        raisons.append("- profil ingénieur exigé")
    if f in PLAFOND:
        note = min(note, PLAFOND[f])
    return Note(max(0, min(100, note)), "lue", 0, " ; ".join(raisons))
