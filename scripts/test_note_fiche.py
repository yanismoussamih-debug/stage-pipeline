"""Vérifie la note d'après la fiche (scripts/note_fiche.py) : python scripts/test_note_fiche.py
Textes résumés de vraies fiches lues le 26/12/2026 : l'intitulé ne suffit pas, la fiche décide."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from note_fiche import note_fiche, page_de_liste  # noqa: E402

REMPLI = " Stage conventionné de six mois au siège, gratification selon le niveau d'études, restaurant d'entreprise, équipe à taille humaine." * 3
CASES = [  # entreprise, intitulé, texte, note mini, note maxi
    ("Schneider Electric", "Stage - Analyse stratégique industrielle (F/H)",
     "Participer aux analyses stratégiques et études de marché sur les logiciels industriels, contribuer aux plans d'action des programmes "
     "stratégiques, suivre les initiatives et produire des reportings. Ecole de commerce.", 66, 80),
    ("Schneider Electric", "Stage - Intelligence stratégique",
     "L'équipe de Veille Stratégique analyse le marché et la concurrence, produit des études et recommandations et prépare des synthèses pour la "
     "direction générale. Master école de commerce.", 68, 82),
    ("Carrefour", "Stagiaire chargé de projet de transformation",
     "Cadrage des chantiers stratégiques, planning et risques ; ateliers ; analyses quantitatives pour repérer des leviers d'optimisation ; "
     "projets de transformation. Ecole de commerce.", 62, 75),
    ("Carrefour", "Analyste stratégie & performance",
     "Pilotage de projets stratégiques : cadrer des initiatives de transformation et préparer des supports pour le Comex. Analyser les KPI.", 60, 74),
    ("Crédit Agricole", "Stage chef de projet innovation et partenariats",
     "Due diligence pour des acquisitions et de nouveaux partenariats, identification d'opportunités de marché, business plan, échanges avec la "
     "direction générale.", 64, 80),
    # l'intitulé promet, la fiche dément
    ("Macif", "Coordinateur stratégie et performance",
     "Organisation des réunions de coordination, organisation d'événements, newsletters, supports d'animation de la direction.", 0, 55),
    ("AXA", "Chargé de projets stratégiques",
     "Mise en place d'un CRM et d'une nouvelle plateforme, fiabilisation des données, ateliers et modes opératoires.", 0, 58),
    ("BPCE", "Stage consultant organisation efficacité",
     "Promouvoir Teams, SharePoint, Planner et Power Automate, support aux utilisateurs, automatiser des flux avec Power Automate.", 0, 58),
    # une entreprise inconnue ne dépasse pas 60, même avec de belles missions
    ("Boîte Inconnue", "Bras droit du CEO",
     "Plan stratégique, étude de marché, business plan, recommandations au comité de direction, levée de fonds, expansion.", 50, 60),
    ("Simon-Kucher", "Praktikant Office Management - Empfang (m/w/d)", "Empfang und Office Management im Büro.", 0, 44),
]


def main() -> int:
    bad = 0
    for d, e, texte, lo, hi in CASES:
        r = note_fiche(d, e, texte + REMPLI)
        if r.note is None or not lo <= r.note <= hi:
            bad += 1
            print(f"ÉCHEC {d} | {e} -> {r.note} (attendu {lo}–{hi}) : {r.pourquoi}")
    # une fiche non lue n'a jamais de note, donc ne peut pas être écartée pour une note basse
    for d, e in (("Boîte Inconnue", "stage strategie h f"), ("Carrefour", "charge de mission"), ("Hermès", "stage projets divers")):
        r = note_fiche(d, e, "")
        if r.note is not None or r.etat != "à lire":
            bad += 1
            print(f"ÉCHEC fiche non lue : {d} | {e} a reçu la note {r.note}")
    if note_fiche("Boîte Inconnue", "stage strategie h f", "").priorite != 1:
        bad += 1
        print("ÉCHEC : un intitulé de stratégie non lu doit être à lire d'abord")
    # page d'accueil d'un site carrière : ce n'est pas la fiche
    liens = (("https://amf-career.talent-soft.com/accueil.aspx", True), ("https://cnp-recrute.talent-soft.com/accueil.aspx/", True),
             ("https://afd.csod.com/ux/ats/careersite/5/home?c=afd", True),
             ("https://amf-career.talent-soft.com/offre-de-emploi/emploi-stage-direction_847.aspx", False),
             ("https://afd.csod.com/ux/ats/careersite/5/home/requisition/123?c=afd", False))
    for lien, attendu in liens:
        if page_de_liste(lien) != attendu:
            bad += 1
            print(f"ÉCHEC page de liste : {lien}")
    total = len(CASES) + 4 + len(liens)
    print(f"{total - bad}/{total} cas conformes")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
