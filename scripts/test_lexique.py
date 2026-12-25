"""Vérifie le lexique (scripts/lexique.py) sur des intitulés réels : python scripts/test_lexique.py
Chaque ligne : intitulé, décision attendue pour une entreprise (Cœur / Adjacent / Vague / None = écarté)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lexique as LX  # noqa: E402
from pipeline import zones as Z  # noqa: E402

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
    # mots-clés demandés le 24/12
    ("Strategy Intern", "Cœur"),
    ("Stage Strategic Planning", "Cœur"),
    ("Chargé de plan stratégique - Stage", "Cœur"),
    ("Stage Business Analyst", "Cœur"),
    ("Consultant stagiaire", "Adjacent"),
    ("Consulting Intern", "Adjacent"),
    ("Stage Conseil", "Adjacent"),
    ("Stage Consultant en management", "Cœur"),                        # Cœur depuis le 25/12 (conseil en management)
    ("STAGE - Project Management Officer H/F", "Adjacent"),
    ("Consultant AI Advisory - Stage de fin d'études Paris - Theodo Data & AI", "Adjacent"),
    # mots ajoutés le 25/12 (« plein d'autres mots »)
    ("Stage Plan de transformation Groupe", "Cœur"),
    ("Stage Schéma directeur et feuille de route", "Cœur"),
    ("Corporate Planning Intern", "Cœur"),
    ("Stage Business Plan & études de marché", "Cœur"),
    ("Stage Prospective et innovation", "Cœur"),
    ("Go-to-Market Intern", "Cœur"),
    ("Stage Business Analysist Medtech H/F", "Cœur"),
    ("Visiting Consultant - Dubai", "Cœur"),
    ("Consultant(e) stagiaire en Supply Chain & Operations - F/H Paris", "Adjacent"),
    ("Stage Consultant Administration publique", "Adjacent"),
    ("Consultant stagiaire Transformation RH", "Adjacent"),
    ("Stage Project Office", "Adjacent"),
    ("Stage Chargé d'analyse et de pilotage", "Adjacent"),
    ("stage charge e de mission amo pantin 6 mois f h", "Adjacent"),    # adresse WTTJ de « chargé·e de mission »
    ("stage chef fe de projet transformation", "Adjacent"),
    ("stage charge e d etudes strategiques", "Cœur"),
    ("stage evaluation de gitlab strategic student program", None),
    ("Stagiaire RH généraliste", None),
    ("Stage Acheteur Supply Chain", None),
    ("Management Trainee Food & Beverage", None),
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


FINANCE_SEULE = [("Private Equity Analyst Intern - Luxembourg", True), ("Fund Accounting Intern", True),
                 ("SaT - Intern - Transaction Services", True), ("IR Advisory Intern", True), ("stage conseil marche des particuliers", True), ("Credit Analyst Internship Geneva", True),
                 ("Strategy Consultant Internship - Private Equity - Lyon", False), ("Strategy& Trainee", False),
                 ("Asset Management Consulting - Strategy and Organisation Intern", False),
                 ("Group Strategy and Development Intern", False), ("Business Analyst Intern", False),
                 ("Consulting Intern - Financial Services", False)]
# lieu -> zone attendue (pipeline/zones.py) ; None : hors zone, ou Île-de-France jugée ailleurs
LIEUX = [("Lyon, 69002, France", "France"), ("Sainte-Croix-en-Plaine", None), ("FRA-Lille", "France"), ("villeurbanne", "France"), ("France", None),
         ("Luxembourg, Luxembourg", "Luxembourg"), ("Arlon, Luxembourg, Belgium", None), ("Brussels, Belgium", "Bruxelles"),
         ("Diegem", "Bruxelles"), ("Geneva, Switzerland", "Genève"), ("Geneva, Illinois, United States", None),
         ("Zürich, Switzerland", None), ("Dubai, United Arab Emirates", "Dubaï"), ("Abu Dhabi", None),
         ("Riyadh, Saudi Arabia", "Riyad"), ("Casablanca, Morocco", "Casablanca"), ("Rabat, Morocco", None),
         ("New York, NY", None), ("Singapore", None), ("Fribourg, FR, Switzerland", None)]


def main() -> int:
    bad = 0
    for title, want in FINANCE_SEULE:
        if LX.finance_seule(title) != want:
            bad += 1
            print(f"ÉCART : finance_seule({title!r}) devrait être {want}")
    for lieu, want in LIEUX:
        got = (Z.zone(lieu) or (None,))[0]
        if got != want:
            bad += 1
            print(f"ÉCART : zone({lieu!r}) -> {got}, attendu {want}")
    for title, want in (("Consultant Internship 2027 - Saudi National", True), ("Internship Middle East 2027", False)):
        if Z.reserve_aux_nationaux(title) != want:
            bad += 1
            print(f"ÉCART : réservé aux nationaux ? {title!r}")
    for title, want in CASES:
        got, why = LX.role(title, "", NAMES.get(title, []))
        if got != want:
            bad += 1
            print(f"ÉCART : {title!r} -> {got} ({why}), attendu {want}")
    for title in STAGE_CASES:
        if not LX.is_stage(title):
            bad += 1
            print(f"ÉCART : {title!r} n'est pas reconnu comme un stage")
    total = len(CASES) + len(STAGE_CASES) + len(FINANCE_SEULE) + len(LIEUX) + 2
    print(f"{total - bad}/{total} cas conformes")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
