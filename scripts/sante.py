"""Contrôle de santé du passage : compare ce qui a été lu aujourd'hui à ce que le robot lit d'habitude.

Écrit « SANTÉ : BON » ou « SANTÉ : PROBLÈME » dans le journal, le détail dans out/sante.json, et garde l'historique
dans data/sante.json. Une source qui s'éteint se voit donc le jour même, au lieu de passer inaperçue pendant des
semaines (Workday du 06/12 au 24/12, relecture navigateur coupée par Hermès du 20/12 au 24/12).
"""

from __future__ import annotations

import glob
import json
import os
import statistics
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HIST = ROOT / "data" / "sante.json"
SORTIE = ROOT / "out" / "sante.json"
REFERENCE = json.loads((ROOT / "config" / "sante_reference.json").read_text(encoding="utf-8"))
GARDE = 30  # passages gardés
SEUILS = {"employeurs_lus": 0.85, "annonces": 0.8, "offres_retenues": 0.75, "wttj": 0.7, "base_publique": 0.7}
NOMS = {"employeurs_lus": "entreprises lues", "annonces": "annonces lues", "offres_retenues": "offres retenues",
        "wttj": "stages Welcome to the Jungle", "base_publique": "stages de la base centrale"}


def mesurer(data: dict) -> dict:
    cov = data.get("couverture") or {}
    emp = {k: c for k, c in cov.items() if c.get("categorie") != "Source"}
    lus = sorted(k for k, c in emp.items() if c.get("statut") == "lu" and c.get("annonces"))
    def source(debut: str) -> int:
        return next((int(c.get("annonces") or 0) for k, c in cov.items()
                     if k.startswith(debut) and c.get("statut") == "lu"), 0)
    return {"jour": date.today().isoformat(), "employeurs_lus": len(lus),
            "annonces": sum(int(c.get("annonces") or 0) for c in emp.values()),
            "offres_retenues": len(data.get("offres") or []), "wttj": source("Welcome to the Jungle"),
            "base_publique": source("Base publique"),
            "repris": sorted(k for k, c in cov.items() if str(c.get("statut")).startswith("repris")),
            "workday_lus": sum((c.get("ats") or "") == "workday" for k, c in emp.items() if k in lus),
            "workday_total": sum((c.get("ats") or "") == "workday" for c in emp.values()), "lus": lus}


def juger(m: dict, hist: list[dict]) -> list[str]:
    """Phrases qui disent ce qui ne va pas ; liste vide si tout va bien."""
    alertes = []
    for cle, seuil in SEUILS.items():
        avant = [h[cle] for h in hist[-7:] if h.get(cle)]
        if len(avant) < 3:  # historique perdu ou trop court : chiffres d'un jour normal, gardés dans config/
            avant = [REFERENCE[cle]] * 3
        if m[cle] == 0:
            alertes.append(f"{NOMS[cle]} : 0 aujourd'hui")
        elif m[cle] < seuil * statistics.median(avant):
            alertes.append(f"{NOMS[cle]} : {m[cle]} aujourd'hui, {statistics.median(avant):.0f} d'habitude")
    if len(hist) >= 3:
        compte: dict[str, int] = {}
        for h in hist[-7:]:
            for e in h.get("lus") or []:
                compte[e] = compte.get(e, 0) + 1
        mini = max(3, len(hist[-7:]) // 2 + 1)
        perdus = sorted(e for e, n in compte.items() if n >= mini and e not in set(m["lus"]))
        if perdus:
            alertes.append(f"{len(perdus)} entreprise(s) lue(s) d'habitude, pas aujourd'hui : " + ", ".join(perdus[:25]))
    return alertes


def main() -> None:
    files = sorted(glob.glob(str(ROOT / "out" / "extraction_entreprises_*.json")))
    if not files:
        print("SANTÉ : PROBLÈME\n  aucun tableau écrit : le passage a échoué avant la fin")
        SORTIE.parent.mkdir(exist_ok=True)
        SORTIE.write_text(json.dumps({"etat": "PROBLÈME", "alertes": ["aucun tableau écrit"]}, ensure_ascii=False))
        raise SystemExit(1)
    m = mesurer(json.loads(Path(files[-1]).read_text(encoding="utf-8")))
    hist = json.loads(HIST.read_text(encoding="utf-8")) if HIST.exists() else []
    alertes = juger(m, [h for h in hist if h.get("jour") != m["jour"]])
    etat = "PROBLÈME" if alertes else "BON"
    resume = [f"SANTÉ : {etat}",
              f"  {m['employeurs_lus']} entreprises lues, {m['annonces']} annonces, {m['offres_retenues']} offres retenues, "
              f"{m['wttj']} stages Welcome to the Jungle, {m['base_publique']} de la base centrale",
              f"  Workday : {m['workday_lus']}/{m['workday_total']} lues par le robot (le reste se lit dans Chrome)"]
    if m["repris"]:
        resume.append(f"  repris de leur dernière bonne lecture : {', '.join(m['repris'][:40])}")
    resume += [f"  ALERTE {a}" for a in alertes]
    print("\n".join(resume), flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("\n".join(resume) + "\n")
    SORTIE.write_text(json.dumps({"etat": etat, "alertes": alertes, **m}, ensure_ascii=False, indent=1), encoding="utf-8")
    hist = [h for h in hist if h.get("jour") != m["jour"]] + [m]
    HIST.write_text(json.dumps(hist[-GARDE:], ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
