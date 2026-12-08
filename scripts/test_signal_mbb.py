"""Vérifie la note des offres (scripts/signal_mbb.py) : python scripts/test_signal_mbb.py
Chaque cas : entreprise, intitulé, note minimale, note maximale. Les cas viennent de la renotation au cas par cas du 08/12/2026."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from signal_mbb import score2  # noqa: E402

CASES = [
    # conseil en stratégie
    ("Boston Consulting Group (BCG)", "Visiting Associate, Internship, France", 95, 95),
    ("Kearney", "Kearney Business Analyst Intern 2027", 86, 86),
    ("Oliver Wyman", "Oliver Wyman - Intern - Operations – Paris (France)", 76, 80),
    ("EY-Parthenon", "Consultant stagiaire fin d'études en stratégie - H/F", 86, 86),
    ("EY-Parthenon", "Consultant(e) Stagiaire Private Equity & Deal Origination - Janvier/Mars 2027 - F/H", 78, 82),
    ("Advancy", "Paris - Strategy Consultant Intern (End-of-studies) (H/F)", 78, 82),
    ("KPMG France", "Consultant Stagiaire Corporate Strategy", 70, 76),
    ("KPMG (Advisory)", "Consultant Stagiaire Transaction Services F/H", 60, 66),
    ("BearingPoint", "Consultant stagiaire \"Biodiversité\" (H/F)", 0, 50),
    ("Aon", "Stagiaire Consultant / PMO – Stratégie et Transformation H/F", 0, 52),
    # banques : le M&A en haut, le reste en bas, quel que soit le mot de l'intitulé
    ("Goldman Sachs", "2027 | EMEA | Paris | Investment Banking, Classic | Seasonal/Off Cycle Internship", 86, 90),
    ("Rothschild & Co", "Long Term Internship – Dutch Coverage Team – 2027", 86, 90),
    ("Natixis CIB", "Stage - 6 mois - Analyste - Healthcare Sector F/H", 80, 84),
    ("ING", "Stagiaire Corporate Sector Coverage H/F/X", 80, 84),
    ("ING", "Stagiaire Leveraged Finance H/F/X", 72, 76),
    ("MUFG", "6-month Internship – Global Corporate & Investment Banking Analyst - Coverage, Large French Groups", 60, 66),
    ("Natixis CIB", "stage data analyst valuation risk equity correlation f h", 0, 50),
    ("ING", "Stage ING Transaction Services Sales France H/F/X", 0, 50),
    ("Natixis CIB", "stage 6 mois rates strategist assistant f h", 0, 50),
    ("Natixis CIB", "Stage 6 mois syndication financements immobiliers f h", 0, 54),
    ("ING", "Stagiaire Corporate Lending - Origination & Execution / Credit Analyst", 0, 54),
    ("Crédit Agricole", "stage analyste financement middle office peres h f", 0, 50),
    ("La Banque Postale", "stage gestionnaire middle office financements structures h f", 0, 50),
    ("Natixis CIB", "Stage - 6 mois - Equity and Debt advisory F/H", 74, 78),
    ("Standard Chartered", "Intern DCM", 52, 58),
    ("Lazard", "Junior Analyst LazardNext", 84, 88),
    ("Tikehau Capital", "Internship - Special Opportunities (H/F)", 82, 86),
    ("La Poste Groupe", "Stagiaire Stratégie, Études et Développement Sectoriel H/F", 60, 70),
    # M&A en entreprise : un groupe phare au niveau d'une banque CIB
    ("Chanel", "Stage - Analyste Acquisitions et Investissements (H/F/X) – Mode – Mars 2027", 80, 82),
    ("Air Liquide", "Stage - Siège social - Analyste M&A H/F", 80, 82),
    ("Worldline", "Stage - M&A Intern F/H", 72, 76),
    ("Coface", "Stage m a corporate finance h f", 70, 76),
    ("Ardian", "Private Equity Semiconductor Stage - Mars 2027 I Paris (H/F)", 82, 86),
    # stratégie en entreprise
    ("Bouygues", "Corporate Strategy Intern W/M", 76, 80),
    ("Thales", "Strategy Analyst F/H", 72, 76),
    ("Ipsen", "Stagiaire Stratégie et Transformation", 68, 72),       # « formation » n'est pas dans « Transformation »
    ("Carrefour", "Chargé de mission - Stratégie Offre PGC - en stage", 54, 62),
    # rôles hors cible
    ("Carrefour", "stagiaire chef de projet acquisition app f h", 0, 48),  # acquisition = marketing ici
    ("HelloFresh", "Growth Strategy Data Analyst - Intern (M/F/N)", 0, 50),
    ("Palantir", "Deployment Strategist, Internship", 0, 54),
    ("Siemens", "stage fpga automation flow optimization f m strategic student program", 0, 48),
    ("Atexo", "bras droit drh organisation et strategie stage paris", 0, 54),
    ("Ovrsea", "internship bras droit cto ovrsea", 0, 54),
    ("Ipsos", "stage consultant marketing strategy3 f h nb", 0, 50),
    # bras droit en start-up : au seuil, pas au-dessus
    ("Walter Learning", "bras droit du ceo en stage f h", 55, 55),
]

# ordres à respecter
ORDER = [
    (("Chanel", "Stage - Analyste Acquisitions et Investissements (H/F/X) – Mode – Mars 2027"),
     ("Natixis CIB", "stage data analyst valuation risk equity correlation f h")),
    (("Air Liquide", "Stage - Siège social - Analyste M&A H/F"), ("ING", "Stage ING Transaction Services Sales France H/F/X")),
    (("Natixis CIB", "Stage - 6 mois - Analyste - Healthcare Sector F/H"), ("Natixis CIB", "stage 6 mois rates strategist assistant f h")),
]


def main() -> int:
    bad = 0
    for d, e, lo, hi in CASES:
        note, why = score2(d, e)
        if not lo <= note <= hi:
            bad += 1
            print(f"ÉCHEC {d} | {e} -> {note} (attendu {lo}–{hi}) : {why}")
    for (a, b) in ORDER:
        na, nb = score2(*a)[0], score2(*b)[0]
        if not na > nb:
            bad += 1
            print(f"ÉCHEC ordre : {a[0]} ({na}) devrait passer devant {b[0]} ({nb})")
    print(f"{len(CASES) + len(ORDER) - bad}/{len(CASES) + len(ORDER)} cas conformes")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
