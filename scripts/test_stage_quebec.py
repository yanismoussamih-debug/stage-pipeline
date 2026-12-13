"""Vérifie le filtrage de scripts/recherche_stage_quebec.py avec le profil config/profil_quebec.yaml :
    python scripts/test_stage_quebec.py
Chaque cas : intitulé, employeur, lieu, texte, attendu (gardé, ou catégorie d'exclusion) et, si gardé, famille ou
session attendue. Stage oui/non, Québec/hors Québec, été/hiver 2027, « université canadienne »."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import recherche_stage_quebec as S  # noqa: E402

PROF = S.load_profil(ROOT / "config" / "profil_quebec.yaml")
TODAY = date(2026, 12, 13)

# (intitulé, employeur, lieu, texte, attendu, précision)
#   attendu : "gardé" ou catégorie d'exclusion (intitulé, stage, lieu, session, éligibilité, employeur, famille)
#   précision : famille attendue (gardé), session attendue (« ete », « automne », « aucune ») ou None
CASES = [
    # offres citées dans config/employeurs_quebec.yaml (stages publiés au Québec en 2026)
    ("Stagiaire – Ingénierie méthodes et outillages", "GE Vernova", "Saint-Laurent, QC, Canada", "", "gardé",
     "Méthodes & industrialisation"),
    ("Stagiaire en maintenance, fiabilité et maintenance préventive", "Emballages Mitchel-Lincoln",
     "Drummondville, Québec, Canada", "Stage d'été 2027 de 16 semaines.", "gardé", "Maintenance & fiabilité"),
    ("Candidature spontanée", "Chantier Davie", "Lévis, QC", "Déposez votre CV pour nos postes de soudeur.", "stage", None),
    # stage ou non
    ("Planificateur de maintenance", "Hitachi Energy", "Varennes, QC", "Poste permanent à temps plein.", "stage", None),
    ("Logistic Support Analysis (LSA) engineer (Design for Maintenance)", "Alstom", "Saint-Bruno, QC, CA",
     "You will propose design improvements during the design stage.", "stage", None),        # « stage » anglais
    ("Stagiaire Ingénieur(e) de données numériques (Janvier 2027)", "Alstom", "Saint-Bruno, QC, CA",
     "Plus qu'un stage, une mission : 12 mois à partir de janvier 2027.", "session", None),     # début en janvier
    ("Co-op Student – Reliability Engineering", "Rio Tinto", "Saguenay, QC, Canada", "", "gardé", "Maintenance & fiabilité"),
    ("Stagiaire en logiciel embarqué", "CAE", "Montréal, QC", "", "intitulé", None),
    ("Stagiaire technicien en électromécanique", "Cascades", "Kingsey Falls, QC", "", "intitulé", None),
    # Québec / hors Québec
    ("Stagiaire en amélioration continue", "Kruger", "Toronto, ON, Canada", "Internship, summer 2027.", "lieu", None),
    ("Stagiaire en amélioration continue", "Cascades", "Moncton, NB, Canada",
     "Stage été 2027. Le français courant est requis.", "gardé", "Amélioration continue & process"),
    ("Manufacturing Engineering Intern", "Alstom", "Laval, France", "", "lieu", None),       # Laval homonyme
    ("Stagiaire en génie industriel", "Prevost", "Saint-Georges-de-Beauce, QC", "", "gardé", "aucune"),
    ("Student Intern – Maintenance", "Gratiot Health", "Alma, MI", "", "lieu", None),       # Alma (Michigan)
    ("Stagiaire en maintenance", "Fournier et Fils", "Val-d'Or, Quebec", "", "gardé", "Maintenance & fiabilité"),
    # session
    ("Stagiaire en génie industriel – Hiver 2027", "Bombardier", "Mirabel, QC", "", "session", None),
    ("Stagiaire méthodes – Été 2026", "Safran Landing Systems", "Mirabel, QC", "", "session", None),
    ("Stagiaire méthodes", "Safran Landing Systems", "Mirabel, QC", "Stage de septembre à décembre 2027.", "gardé", "automne"),
    ("Stagiaire méthodes – Été 2027", "Safran Landing Systems", "Mirabel, QC", "Comme à l'hiver 2027…", "gardé", "ete"),
    # éligibilité d'un étudiant français
    ("Manufacturing Engineering Intern – Summer 2027", "Bombardier", "Dorval, QC",
     "Applicants must be enrolled at a Canadian university.", "éligibilité", None),
    ("Stagiaire en planification de la production", "Agropur", "Granby, QC",
     "Être inscrit dans un établissement d'enseignement québécois.", "éligibilité", None),
    ("Stagiaire méthodes", "Pratt & Whitney Canada", "Longueuil, QC", "", "employeur", None),
    # famille lue dans le texte quand l'intitulé n'en dit rien
    ("Stagiaire – Été 2027", "Alcoa", "Bécancour, QC",
     "Tu participeras à la maintenance préventive et à la fiabilité des équipements (GMAO, SAP PM).", "gardé",
     "Maintenance & fiabilité"),
    # intitulés et lieux réels, tels que relevés lors des passages du 13/12/2026 (sites carrières, base publique,
    # données ouvertes du Guichet-Emplois)
    ("Stagiaire méthodes et outils 1", "Alstom", "Saint-Bruno, QC, CA", "", "gardé", "Méthodes & industrialisation"),
    # gardé au passage grâce au texte de l'annonce ; l'intitulé seul ne dit pas la famille
    ("Stagiaire d'été 2027 - Varennes/2027 Summer Intern - Varennes", "Hitachi Energy", "Varennes, Quebec, Canada", "",
     "famille", None),
    ("Stagiaire en Génie Manufacturier", "Hitachi Energy", "Quebec, Quebec, Canada", "", "gardé",
     "Méthodes & industrialisation"),
    ("Stagiaire ingénierie d'usine", "GE Aerospace", "Bromont", "", "gardé", "Maintenance & fiabilité"),
    ("Stagiaire en maintenance- Fiabilité et maintenance préventive", S.GUICHET_EMPLOYEUR, "Drummondville, Québec", "",
     "gardé", "Maintenance & fiabilité"),
    ("Stagiaire, Analyste Qualité (Hiver 2027)", "Bombardier", "Dorval, QC, CAN", "", "session", None),
    ("Intern, Project Management - Production Support (Winter 2027)", "Bombardier", "Pointe-Claire, QC, CAN", "",
     "session", None),
    ("Stagiaire en fiabilité maintenance- Hiver 2027", "Alcoa", "Canada, QC, Deschambault", "", "session", None),
    ("STAGE (6 MOIS) - Stagiaire maintenance - F/H (BAC+5)", "Alstom", "Le Creusot, I, FR", "", "lieu", None),
    ("Stage - 6 mois - Cybersécurité projets de signalisation ferroviaire H/F", "Alstom", "", "", "intitulé", None),
    ("Ingénieur / Technicien – Génie industriel", "Hitachi Energy", "Quebec, Quebec, Canada", "", "intitulé", None),
    ("Technologist, Quality Assurance, Receipt", "Bombardier", "Dorval, QC, CAN", "", "stage", None),
    ("Manoeuvre agricole en production maraîchère (La Shop à Légumes coop)", S.GUICHET_EMPLOYEUR,
     "Saint-Esprit, Québec", "", "intitulé", None),                                        # « coop » = coopérative
    ("Intern, Airworthiness (Summer 2027)", "Bombardier", "St-Laurent, QC, CAN", "", "famille", None),
    ("Stage - Hiver 2027 - Spécialiste Qualité / Internship - Winter 2027 - Quality Specialist",
     "Pratt & Whitney Canada (RTX)", "CA-QC-SAINT HUBERT-H05 ~ 7007 Chemin De La Savane", "", "employeur", None),
    ("Industrialization Engineer Intern (Summer 2027)", "Lyft", "Longueuil, Canada", "", "gardé", "ete"),
    ("Intern, Security Analyst - Winter Semester 2027", "Alayacare", "Montréal, Quebec, Canada", "", "session", None),
    ("Intern, GenAI and Digital Workplace (January – April 2027)", "Investpsp", "Montreal", "", "session", None),
    ("Intern Analyst Model Validation - Winter term", "Tmx", "Montreal - 1190 av. des Canadiens-de-Montreal", "",
     "session", None),
    ("Data Analyst Summer Internship Program 2028", "Barclays", "Montréal, QC", "", "session", None),  # variante d'un intitulé réel : 2028, trop tard
    ("Banking Analyst Summer Internship Program 2028 Chicago", "Barclays", "Chicago, 190 South LaSalle Street", "",
     "intitulé", None),
    ("Stagiaire en Outillages", "Barclays", "Chicago, 190 South LaSalle Street", "", "lieu", None),  # LaSalle : une rue
]


def check() -> int:
    bad = 0
    for title, company, where, text, want, detail in CASES:
        v = S.juger(PROF, title, company, where, text, texte_lu=bool(text), today=TODAY)
        got = "gardé" if v.garde else v.categorie
        ok = got == want
        if ok and v.garde and detail:
            ok = detail in (v.famille.nom, v.session)
        if not ok:
            bad += 1
            print(f"ÉCART : {title!r} ({where}) -> {got} [{v.raison or (v.famille.nom if v.famille else '')}, "
                  f"session {v.session}], attendu {want} {detail or ''}")
    # compétences : mots entiers (« Saputo » n'est pas SAP, « excellente » n'est pas Excel)
    v = S.juger(PROF, "Stagiaire en maintenance", "Saputo", "Saint-Hyacinthe, QC", "Stage été 2027 chez Saputo.",
                today=TODAY)
    n = S.noter(PROF, v, "Stagiaire en maintenance", "Saputo", "Excellente communication. Stage chez Saputo.", None)
    skill_cases = 1
    if n.competences:
        bad += 1
        print(f"ÉCART : compétences trouvées à tort : {n.competences}")
    # note : famille (ou signal de l'employeur s'il est plus haut) + compétences plafonnées + bonus
    v = S.juger(PROF, "Stagiaire en maintenance", "Seqens", "Saint-Jean-sur-Richelieu, QC", "Stage été 2027.", today=TODAY)
    n = S.noter(PROF, v, "Stagiaire en maintenance", "Seqens",
                "SAP PM, GMAO, 5S, Kaizen, CATIA, usinage, AMDEC, analyse vibratoire, pièces de rechange.", 90)
    skill_cases += 1
    if (n.base, n.points_competences, n.total) != (90, 15, 100):
        bad += 1
        print(f"ÉCART : note Seqens {n.detail()}, attendu signal 90 + compétences 15 (plafond) + bonus = 100")
    total = len(CASES) + skill_cases
    print(f"{total - bad}/{total} cas conformes")
    return 1 if bad else 0


def test_filtrage() -> None:  # pour pytest
    assert check() == 0


if __name__ == "__main__":
    sys.exit(check())
