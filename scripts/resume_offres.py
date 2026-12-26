"""Affiche dans le journal GitHub les offres retenues par l'extraction du jour (nouvelles d'abord)."""
import glob, json

files = sorted(glob.glob("out/extraction_entreprises_*.json"))
if not files:
    print("Pas de résultat aujourd'hui.")
    raise SystemExit(0)
data = json.load(open(files[-1], encoding="utf-8"))
offres, today = data.get("offres") or [], files[-1].rsplit("_", 1)[-1][:10]
order = {"Oui": 0, "Inconnu": 1, "Non": 2}
offres.sort(key=lambda r: (r.get("vue_le") != today, order.get(r.get("depart"), 3), -(r.get("signal") or 0)))
print(f"=== {len(offres)} offres retenues ; nouvelles aujourd'hui : {sum(r.get('vue_le') == today for r in offres)} ===")
import collections, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import zones as Z
zones = collections.Counter((Z.zone(r.get("lieu")) or ("Île-de-France ou à vérifier",))[0] for r in offres)
print("PAR ZONE : " + ", ".join(f"{z} {n}" for z, n in zones.most_common()))
print("NOUVELLE | SIGNAL | RÔLE | DÉBUT FÉV–AVR | ENTREPRISE | INTITULÉ | LIEU | LIEN")
for r in offres:
    print(" | ".join(str(x) for x in (
        "oui" if r.get("vue_le") == today else "", r.get("signal", ""), r.get("role", ""), r.get("depart", ""),
        r.get("entreprise", ""), (r.get("intitule") or "")[:110], (r.get("lieu") or "")[:40], r.get("lien", ""))))

# Fiches à trier : ce que dit l'annonce (missions, début, durée), pour les offres dont le début n'exclut pas février-avril
print("FICHE | PREMIÈRE VUE (UTC) | DÉBUT FÉV–AVR | DÉBUT ÉCRIT | DURÉE | PUBLIÉE | ENTREPRISE | INTITULÉ | LIEN | EXTRAIT")
fiches = [r for r in offres if r.get("depart") != "Non"]
print(f"=== FICHES : {len(fiches)} ===")
for r in fiches:
    print("FICHE | " + " | ".join(str(x) for x in (
        r.get("vue_a") or r.get("vue_le") or "", r.get("depart", ""), r.get("debut_tel_quel") or "", r.get("duree") or "",
        r.get("publiee") or "", r.get("entreprise", ""), (r.get("intitule") or "")[:110], r.get("lien", ""),
        r.get("extrait") or "(fiche non lue par le robot : ouvrir le lien)")))

# Note d'après la fiche (scripts/note_fiche.py). Une fiche non lue n'a PAS de note : elle est « à lire », jamais écartée.
from urllib.parse import urlsplit

COPIES = ("iagora.com", "freehire.me", "simplyhired.", "talent.com", "jooble.", "ziprecruiter.", "stage.fr")


def vu_ou(r):
    """D'où vient le lien : l'employeur, Welcome to the Jungle (publié par l'employeur) ou une copie à remonter."""
    h = urlsplit(r.get("lien") or "").netloc
    if r.get("repris_du"):
        return f"pas revu aujourd'hui (lecture du {r['repris_du']})"
    if any(c in h for c in COPIES):
        return "COPIE : trouver la page de l'employeur"
    return "Welcome to the Jungle, présent aujourd'hui" if "welcometothejungle" in h else "site de l'employeur, présent aujourd'hui"


def ligne(tag, *champs):
    print(tag + " | " + " | ".join(str(c) for c in champs))


lues = sorted((r for r in fiches if r.get("note_etat") == "lue"), key=lambda r: -(r.get("note_fiche") or 0))
a_lire = sorted((r for r in fiches if r.get("note_etat") != "lue"),
                key=lambda r: (r.get("note_priorite") or 2, tuple(-ord(c) for c in str(r.get("vue_a") or r.get("vue_le") or "")[:16])))
print(f"=== NOTES : {len(lues)} fiches lues et notées, {len(a_lire)} à lire (sans note) ===")
print("NOTE | NOTE SUR 100 | PREMIÈRE VUE | ENTREPRISE | INTITULÉ | LIEN | OÙ | POURQUOI")
for r in lues:
    ligne("NOTE", r.get("note_fiche"), r.get("vue_a") or r.get("vue_le") or "", r.get("entreprise", ""),
          (r.get("intitule") or "")[:110], r.get("lien", ""), vu_ou(r), r.get("note_pourquoi", ""))
print("À LIRE | PRIORITÉ | PREMIÈRE VUE | ENTREPRISE | INTITULÉ | LIEN | OÙ")
for r in a_lire:
    ligne("À LIRE", r.get("note_priorite") or 2, r.get("vue_a") or r.get("vue_le") or "", r.get("entreprise", ""),
          (r.get("intitule") or "")[:110], r.get("lien", ""), vu_ou(r))

ecartees = data.get("ecartees") or []
print(f"=== ÉCARTÉES SUR L'INTITULÉ, FICHE NON LUE : {len(ecartees)} ===")
print("ÉCARTÉE | MOTIF | ENTREPRISE | INTITULÉ | LIEN")
for r in ecartees[:1500]:
    ligne("ÉCARTÉE", r.get("selection", "")[6:], r.get("entreprise", ""), (r.get("intitule") or "")[:110], r.get("lien", ""))
