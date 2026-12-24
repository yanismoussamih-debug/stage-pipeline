"""Mémoire du robot, gardée dans la branche « memoire » du dépôt.

Avant le 24/12/2026 elle vivait dans le cache de GitHub : un passage annulé y a écrit une mémoire presque vide, et le
passage suivant a oublié les sites carrières de 295 employeurs (91 lus au lieu de 259). Maintenant :
  python scripts/memoire.py lire     avant le passage : remet la dernière bonne mémoire dans data/
  python scripts/memoire.py garder   après le passage : ne remplace la mémoire que si le passage est complet
Rien de personnel : adresses de sites carrières, offres publiques, chiffres de lecture.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FICHIERS = ("entreprises_ats.yaml", "entreprises_offres_vues.json", "navigateur_vides.json", "derniere_lecture.json.gz",
            "wttj_dernier.json.gz", "sante.json")
BRANCHE = "memoire"
PART_MINI = 0.7  # part de la lecture habituelle sous laquelle un passage ne remplace pas la mémoire


def git(*args: str, entree: bytes | None = None, env: dict | None = None) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, input=entree, check=True, stdout=subprocess.PIPE,
                          env={**os.environ, **(env or {})}).stdout


def reference() -> dict:
    return json.loads((ROOT / "config" / "sante_reference.json").read_text(encoding="utf-8"))


def assez_bon(sante: dict | None) -> tuple[bool, str]:
    """Un passage coupé, annulé ou qui a lu trop peu d'entreprises ne doit pas effacer ce que le robot sait."""
    if not sante or "employeurs_lus" not in sante:
        return False, "passage sans résultat"
    lus, normal = sante["employeurs_lus"], reference()["employeurs_lus"]
    if lus < PART_MINI * normal:
        return False, f"{lus} entreprises lues, {normal} d'habitude"
    return True, f"{lus} entreprises lues"


def lire() -> None:
    try:
        git("fetch", "--quiet", "--depth", "1", "origin", BRANCHE)
    except subprocess.CalledProcessError:
        print("MÉMOIRE : branche absente, le robot repart de zéro", flush=True)
        return
    (ROOT / "data").mkdir(exist_ok=True)
    repris = []
    for nom in FICHIERS:
        try:
            contenu = git("cat-file", "blob", f"FETCH_HEAD:{nom}")
        except subprocess.CalledProcessError:
            continue
        (ROOT / "data" / nom).write_bytes(contenu)
        repris.append(f"{nom} ({len(contenu) // 1024} Ko)")
    print(f"MÉMOIRE : reprise, {', '.join(repris)}", flush=True)


def ecrire(message: str) -> None:
    """Un seul commit, remplacé à chaque fois : la branche ne grossit pas."""
    index = {"GIT_INDEX_FILE": str(ROOT / ".git" / "index-memoire")}
    Path(index["GIT_INDEX_FILE"]).unlink(missing_ok=True)
    for nom in FICHIERS:
        f = ROOT / "data" / nom
        if f.exists() and f.stat().st_size:
            sha = git("hash-object", "-w", str(f)).decode().strip()
            git("update-index", "--add", "--cacheinfo", f"100644,{sha},{nom}", env=index)
    arbre = git("write-tree", env=index).decode().strip()
    qui = {f"GIT_{r}_{c}": v for r in ("AUTHOR", "COMMITTER")
           for c, v in (("NAME", "robot"), ("EMAIL", "robot@users.noreply.github.com"))}
    commit = git("commit-tree", arbre, "-m", message, env=qui).decode().strip()
    git("push", "--quiet", "--force", "origin", f"{commit}:refs/heads/{BRANCHE}")


def garder() -> bool:
    f = ROOT / "out" / "sante.json"
    ok, pourquoi = assez_bon(json.loads(f.read_text(encoding="utf-8")) if f.exists() else None)
    if ok:
        ecrire(f"Mémoire du passage : {pourquoi}")
        print(f"MÉMOIRE : remplacée ({pourquoi})", flush=True)
    else:
        print(f"MÉMOIRE : l'ancienne est gardée ({pourquoi})", flush=True)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as s:
            s.write(f"bon={'oui' if ok else 'non'}\n")
    return ok


if __name__ == "__main__":
    {"lire": lire, "garder": garder}[sys.argv[1]]()
