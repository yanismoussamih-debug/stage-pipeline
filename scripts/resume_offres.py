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
