"""Vérifie le lexique (scripts/lexique.py) sur des intitulés réels : python scripts/test_lexique.py
Chaque ligne : intitulé, décision attendue pour une entreprise (Cœur / Adjacent / Vague / None = écarté)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lexique as LX  # noqa: E402

CASES = [
    # variantes d'écriture d'un rôle du périmètre
    ("Stage - Conseil en Stratgie F/H", "Cœur"),                      # accent perdu dans l'adresse Workday
    ("STRATEGIE - Analyste en charge de projets stratégiques", "Cœur"),
    ("Startegy Intern - Paris", "Cœur"),                               # faute de frappe
    ("Stage Stratégie & Business Analyst", "Cœur"),
    ("Analyste M et A H/F - Paris", "Cœur"),
    ("Stage M & A / Corporate Development", "Cœur"),
    ("Stage Fusions-Acquisitions", "Cœur"),
    ("Corp Dev Intern", "Cœur"),
    ("Stage Transaction Services - F/H", "Cœur"),
    ("Stagiaire Evaluation et modélisation financière", "Cœur"),
    ("Stage Restructuring / Turnaround", "Cœur"),
    ("SAVANA STAGE - Chief of Staff / Stagiaire Bras Droit CEO", "Cœur"),
    ("Stage Bras droit du CEO – Seetch (groupe Heetch)", "Cœur"),       # « droit » n'est pas juridique ici
    ("Bras droit - Direction générale - Stage - Paris (H/F)", "Cœur"),
    ("Chargé(e) de mission stagiaire auprès du Secrétaire Général", "Cœur"),
    ("Stagiaire au sein de la Présidence", "Cœur"),
    ("Founder's Associate - PFE 2027", "Cœur"),
    ("Visiting Associate, Internship, France", "Cœur"),
    ("Consultant.e Stagiaire - Stratégie Data", "Cœur"),               # écriture inclusive
    ("Stage - Business Data Analyst Intern – Corporate Strategy", "Cœur"),
    ("Analyste VC (stage) - début 2027", "Cœur"),
    ("Stage – Analyste Participations France - F/H", "Cœur"),
    ("Intern | Competition Practice | Paris", "Cœur"),
    ("BALENCIAGA - Stagiaire Business Analysis – Mars 2027 (F/H)", "Cœur"),
    ("Intern Technology & Management Consulting (Value Engineering)", "Cœur"),
    # mots cités par Yanis le 24/12
    ("Strategy Intern", "Cœur"),
    ("Stage Strategic Planning", "Cœur"),
    ("Chargé de plan stratégique - Stage", "Cœur"),
    ("Stage Business Analyst", "Cœur"),
    ("Consultant stagiaire", "Adjacent"),
    ("Consulting Intern", "Adjacent"),
    ("Stage Conseil", "Adjacent"),
    ("Stage Consultant en management", "Adjacent"),
    ("STAGE - Project Management Officer H/F", "Adjacent"),
    ("Consultant AI Advisory - Stage de fin d'études Paris - Theodo Data & AI", "Adjacent"),
    # rôles voisins, y compris stratégie appliquée à un thème
    ("Stage - Consultant Transformation Digitale", "Adjacent"),
    ("Chargé de projets RSE (F/H) en stage", "Adjacent"),
    ("Stage – Business developer (navire de moins de 100 m)", "Adjacent"),
    ("Revenue Manager - Stage (F/H/X)", "Adjacent"),
    ("Stage : Prix Produit", "Adjacent"),
    ("Chargé d’innovation - Génie Civil - Stage PFE F/H", "Adjacent"),   # apostrophe typographique
    ("STAGIAIRE BUSINESS DEVELOPPER - FEVRIER 2027", "Adjacent"),     # « developper » : faute fréquente
    ("Stagiaire Etudes de marchés & Intelligence Artificielle H/F", "Adjacent"),
    ("Expansion Intern (German-speaking)", "Adjacent"),
    ("International Business Analytics Internship (H/F)", "Adjacent"),
    ("Stage Mars Petcare - Amélioration Continue / Mars Supply Excellence", "Adjacent"),
    ("Stage Family Office - Juillet 2027", "Cœur"),
    ("Stage - Private Markets Analyst", "Cœur"),
    ("Stage Chef de cabinet du Président", "Cœur"),
    # intitulés vagues : la page est lue
    ("Oliver Wyman - Intern - Paris", "Vague"),
    ("Analyst (6-month internship)", "Vague"),
    ("Stage 6 mois (Janvier à Juin)", "Vague"),
    # hors cible
    ("Stage – Juriste M&A", None),
    ("Stage Droit Social – Janvier 2027", None),
    ("INTERNSHIP - EQUITY RESEARCH ANALYST AUTOS & UTILITIES", None),
    ("Stagiaire administration des ventes", None),
    ("Actuaire ALM & Modélisation - Stage 6 mois", None),
    ("Stage - Chef de Produit Eplontersen/Amylose (H/F)", None),
    ("Stage Ingénieur Full Stack IA for Audit - F/H", None),
    ("Data Consultant Intern", None),                                  # thème seul sans conseil / transformation…
]
NAMES = {"Oliver Wyman - Intern - Paris": ["Oliver Wyman"]}
STAGE_CASES = ["Intership - Global Business Controller", "Founder's Associate - PFE 2027", "Stage de fin d’études",
               "Off-cycle internship", "Traineeship Strategy", "Gap Year Program (F/H) - 2027", "SFE – Consultant"]


def main() -> int:
    bad = 0
    for title, want in CASES:
        got, why = LX.role(title, "", NAMES.get(title, []))
        if got != want:
            bad += 1
            print(f"ÉCART : {title!r} -> {got} ({why}), attendu {want}")
    for title in STAGE_CASES:
        if not LX.is_stage(title):
            bad += 1
            print(f"ÉCART : {title!r} n'est pas reconnu comme un stage")
    print(f"{len(CASES) + len(STAGE_CASES) - bad}/{len(CASES) + len(STAGE_CASES)} cas conformes")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
