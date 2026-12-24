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
print(f"{len(faux)} erreur(s)")
raise SystemExit(bool(faux))
