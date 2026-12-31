"""Vérifie ce qui empêche le robot de perdre une source en silence : reprise de la dernière bonne lecture, contrôle de
santé, pauses après un « ralentissez » : python scripts/test_robustesse.py (aucun accès réseau)."""

from __future__ import annotations

import sys
import tempfile
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.argv = sys.argv[:1]
import httpx  # noqa: E402
import extraction_entreprises as X  # noqa: E402
import sante as S  # noqa: E402
from pipeline.adapters.base import RawOffer  # noqa: E402

faux = []


def verifie(nom: str, ok: bool) -> None:
    print(("ok   " if ok else "FAUX ") + nom)
    if not ok:
        faux.append(nom)


tmp = Path(tempfile.mkdtemp())
X.LAST_GOOD = tmp / "last.json.gz"
E1, E2 = X.Employer("Alpha", "Grand groupe", 70), X.Employer("Beta", "Grand groupe", 70)
offre = lambda n: RawOffer("Site", f"Stage stratégie {n}", f"https://a.fr/{n}", text="x" * 400, published=X.TODAY)  # noqa: E731
raw, cov = [(E1, offre(1)), (E1, offre(2)), (E2, offre(3))], {"Alpha": {"statut": "lu", "annonces": 2}, "Beta": {"statut": "lu", "annonces": 1}}
X.carry_over([E1, E2], raw, cov)
raw, cov = [(E2, offre(4))], {"Alpha": {"statut": "non lu", "erreur": "429"}, "Beta": {"statut": "lu", "annonces": 1}}
X.carry_over([E1, E2], raw, cov)
verifie("site en panne : ses 2 offres sont reprises", sorted(o.url for e, o in raw if e is E1) == ["https://a.fr/1", "https://a.fr/2"])
verifie("site en panne : marqué « repris »", X.have(cov["Alpha"]) and cov["Alpha"]["statut"].startswith("repris"))
verifie("site lu : seule la lecture du jour compte", [o.url for e, o in raw if e is E2] == ["https://a.fr/4"])
last = X.R.charger(X.LAST_GOOD)
last["Alpha"]["jour"] = (X.TODAY - timedelta(days=9)).isoformat()
X.R.ecrire(X.LAST_GOOD, last)
raw, cov = [], {"Alpha": {"statut": "non lu"}, "Beta": {"statut": "non lu"}}
X.carry_over([E1, E2], raw, cov)
verifie("lecture de plus de 7 jours : pas reprise", not [1 for e, _ in raw if e is E1])
X.LAST_GOOD.write_bytes(b"abime")
verifie("fichier abîmé : on repart sans planter", X.R.charger(X.LAST_GOOD) == {})

base = {"employeurs_lus": 260, "annonces": 10000, "offres_retenues": 850, "wttj": 700, "base_publique": 600,
        "lus": ["Alpha", "Beta"], "repris": []}
hist = [{**base, "jour": f"2026-12-{d}"} for d in range(15, 22)]
verifie("jour normal : aucune alerte", S.juger(dict(base), hist) == [])
al = S.juger({**base, "wttj": 0, "offres_retenues": 254, "lus": ["Beta"]}, hist)
verifie("pannes du 22/12 : vues le jour même", any("Welcome" in a for a in al) and any("retenues" in a for a in al)
        and any("Alpha" in a for a in al))

X.PAUSES_429, X.SLOW_DOMAINS = (0, 0), {"myworkdayjobs.com": 0.01}
vus = {"n": 0}


def serveur(req: httpx.Request) -> httpx.Response:
    vus["n"] += 1
    return httpx.Response(429 if vus["n"] == 2 else 200, json={})


f = X.PoliteFetcher(X.State(tmp / "s.sqlite"), max_age=timedelta(hours=1), refresh=False, extra_ca={})
f.client, f.min_interval = httpx.Client(transport=httpx.MockTransport(serveur)), 0.0
f._robots["https://a.wd3.myworkdayjobs.com"] = None
rep = [f.post_json("https://a.wd3.myworkdayjobs.com/jobs", {"i": i}).status for i in range(3)]
verifie("« ralentissez » une fois : on attend et on continue", rep == [200, 200, 200] and not f.throttled)

vus["n"] = 0
f.client = httpx.Client(transport=httpx.MockTransport(lambda r: (vus.__setitem__("n", vus["n"] + 1), httpx.Response(403))[1]))
f._robots["https://www.refus.fr"] = None
fiches = [X.RawOffer(source="essai", title="Stage stratégie", url=f"https://www.refus.fr/o/{i}") for i in range(12)]
for o in fiches:
    X.enrich(o, f)
verifie("site qui refuse ses fiches : 5 demandes, pas 12, et la raison est écrite",
        vus["n"] == X.REFUS_MAX and "refuse le robot" in fiches[-1].extra["page"])

import memoire as M  # noqa: E402
verifie("passage annulé ou coupé : la mémoire n'est pas remplacée",
        not M.assez_bon(None)[0] and not M.assez_bon({"etat": "PROBLÈME", "alertes": []})[0])
verifie("50 entreprises lues au lieu de 172 : la mémoire n'est pas remplacée", not M.assez_bon({"employeurs_lus": 50})[0])
verifie("passage normal : la mémoire est mise à jour", M.assez_bon({"employeurs_lus": 172})[0])
verifie("le passage complet du 24/12 est jugé bon",
        S.juger({"employeurs_lus": 172, "annonces": 8882, "offres_retenues": 857, "wttj": 697, "base_publique": 633,
                 "lus": [], "repris": []}, []) == [])
verifie("historique perdu : une lecture trop basse est quand même vue",
        any("entreprises lues" in a for a in S.juger({**base, "employeurs_lus": 50, "lus": []}, [])))

W = "https://www.welcometothejungle.com"
f.client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(301, headers={"location": str(r.url)})),
                        follow_redirects=True)
verifie("robots.txt en panne chez Welcome to the Jungle : ses règles connues restent appliquées",
        f.allowed(W + "/sitemaps/index.xml.gz") and f.allowed(W + "/fr/companies/a/jobs/b")
        and not f.allowed(W + "/fr/jobs?query=stage") and not f.allowed(W + "/me/profil"))
# iAgora : listes par ville, fiches, règles robots.txt (25/12/2026)
import iagora as I  # noqa: E402

LISTE = ("<html><body>" + "".join(
    f'<div><a href="/work/fr/offre/{t}-luxembourg-consulting/{i}"><h3>{n}</h3></a><span>Entreprise non montrée</span></div>'
    for i, (t, n) in enumerate([("stage", "Strategy& Trainee"), ("stage", "Private Equity Intern"), ("emploi", "Consultant"),
                                ("stage", "Business Analyst Intern"), ("stage", "Stage Juriste")], 100)) + "</body></html>")
FICHE = ('<html><head><title>Strategy& Trainee chez PwC - Stage - Luxembourg</title></head><body><h1>Strategy& Trainee</h1><p>'
         + "Six-month internship, start date March 2027. " * 12 + "</p></body></html>")


def iagora(req: httpx.Request) -> httpx.Response:
    if "/offre/" in req.url.path:
        return httpx.Response(200, text=FICHE, headers={"content-type": "text/html"})
    ok = req.url.path.endswith("luxembourg-city") and "offset" not in str(req.url)
    return httpx.Response(200 if ok else 404, text=LISTE, headers={"content-type": "text/html"})


f.client = httpx.Client(transport=httpx.MockTransport(iagora))
f._robots["https://www.iagora.com"] = None
lu = I.collect(f, X.detail_from_page)
verifie("iAgora : garde stratégie et business analyst, pas la finance, ni les emplois, ni les juristes",
        sorted(o["title"] for o in lu.offres) == ["Business Analyst Intern", "Strategy& Trainee"])
verifie("iAgora : nom de l'entreprise lu sur la fiche", {o["company"] for o in lu.offres} == {"PwC"})
raw, cov = [], {}
X.add_iagora([], raw, cov, f)
lignes = [X.verdict(e, o)[0] for e, o in raw]
verifie("iAgora : offres retenues avec leur ville et leur début", all(l and l["lieu"] == "Luxembourg" and l["depart"] == "Oui"
                                                                       for l in lignes) and len(lignes) == 2)
interdit = X._fetch.parse_robots(200, "text/plain", "User-agent: *\nDisallow: /work/")
f._robots["https://www.iagora.com"] = interdit
verifie("iAgora : interdit par robots.txt, rien n'est lu", not I.collect(f, X.detail_from_page).offres)

PAGE = ("Accueil Stage Entreprises Description du poste: " + "Join our strategy team for real client work. " * 9
        + "Publié: 27 Oct 2026 (vérifié le 25 Déc 2026) Durée d'emploi: 6 mois Début d'emploi: Feb 2027 Langues: Anglais")
verifie("iAgora : la date de publication n'est pas prise pour la date de début",
        X.start_columns("Technology Strategy Intern", I.nettoie(PAGE))["depart"] == "Oui"
        and "Publié" not in I.nettoie(PAGE))
verifie("début écrit dans l'intitulé : il prime sur le texte",
        X.start_columns("Internship as of February 2027", "Internship start date: October 2026.")["depart"] == "Oui"
        and X.start_columns("Internship - Strategy", "Internship start date: September 2027.")["depart"] == "Non")
# site vide une seule fois au navigateur, et fiche découpée en plusieurs blocs
hier, vieux = (X.TODAY - timedelta(days=1)).isoformat(), (X.TODAY - timedelta(days=9)).isoformat()
verifie("site lu d'habitude, vide une fois : rouvert au navigateur", not X.nav_a_sauter(hier, {"jour": hier, "offres": []}))
verifie("site toujours vide : laissé une semaine, puis revu", X.nav_a_sauter(hier, None) and not X.nav_a_sauter(vieux, None))
verifie("site qui fige le navigateur : laissé une semaine même s'il a été lu",
        X.nav_a_sauter(X.NAV_BLOQUE + hier, {"jour": hier, "offres": []}))
BLOCS = ("<html><body><h1>Stage transformation</h1>" + "".join(f'<span itemprop="description"><p>{t}</p></span>' for t in (
    "Who we are. " * 30, "Missions : construire le plan de transformation. " * 8)) + "</body></html>")
f.client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=BLOCS, headers={"content-type": "text/html"})))
f._robots["https://blocs.fr"] = None
verifie("fiche en plusieurs blocs : les missions sont lues, pas seulement la présentation",
        "plan de transformation" in X.detail_from_page(f.get("https://blocs.fr/o/1"))["text"])
# zones de recherche
ligne = lambda titre, lieu, cab=None: X.verdict(  # noqa: E731
    X.Employer("Oliver Wyman", "Conseil", 80, cabinet=cab), RawOffer("Site", titre, "https://o.fr/1", location=lieu, text="x" * 400))
verifie("zones : Bruxelles, Riyad, Casablanca, Lyon gardées", all(ligne("Strategy Consulting Intern", v)[0] for v in (
    "Brussels, Belgium", "Riyadh, Saudi Arabia", "Casablanca, Morocco", "Lyon, France", "Dubai, United Arab Emirates",
    "Geneva, Switzerland", "Luxembourg")))
verifie("zones : Madrid, Singapour écartés", not any(ligne("Strategy Consulting Intern", v)[0] for v in ("Madrid, Spain", "Singapore")))
verifie("zones : finance hors Île-de-France écartée, gardée à Paris",
        ligne("Private Equity Analyst Intern", "Luxembourg")[0] is None and ligne("Private Equity Analyst Intern", "Paris")[0])
RB = X.Firm(row=0, name="Roland Berger", tier="Tier 2")
verifie("cabinet de stratégie : « Stagiaire » à Casablanca et « 2 months at least » à Bruxelles gardés",
        X.verdict(X.Employer("Roland Berger", "Cabinet (Tier 2)", 85, cabinet=RB),
                  RawOffer("Site", "Stagiaire", "https://o.fr/2", location="Casablanca, Morocco"))[0]
        and X.verdict(X.Employer("Roland Berger", "Cabinet (Tier 2)", 85, cabinet=RB),
                      RawOffer("Site", "Consulting Intern (all genders)", "https://o.fr/3", location="Brussels, Belgium",
                               text="We offer internships as of 2 months at least for Master students. " * 9))[0])
verifie("zones : programme réservé aux Saoudiens écarté",
        ligne("CONSULTANT INTERNSHIP 2027 – SAUDI NATIONAL", "Riyadh, Saudi Arabia")[0] is None)
print(f"{len(faux)} erreur(s)")
raise SystemExit(bool(faux))
