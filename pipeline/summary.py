"""Rapports de `run` : bilan par cabinet (a), offres gardées / rejetées (b), résumé de run (SPEC §7)."""

from __future__ import annotations

import csv
import time
from datetime import datetime
from pathlib import Path

from .models import Firm
from .run import PUBLISHED_MODES, Candidate, RunReport, score, score_table

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"
NOT_IDF_INTERNSHIP = ("pas un stage", "contrat exclu", "hors Île-de-France", "intitulé sans stage", "hors practice",
                      "cabinet écarté")


def is_idf_internship(c: Candidate) -> bool:
    """Stage en Île-de-France (ou « France à vérifier »), quels que soient périmètre, début et durée."""
    return c.verdict is not None and not any(r.startswith(NOT_IDF_INTERNSHIP) for r in c.reasons)


def decision(c: Candidate) -> str:
    if c.duplicate_of:
        return "doublon"
    return "gardée" if c.kept else "rejetée"


def firm_rows(report: RunReport) -> list[dict]:
    """(a) une ligne par cabinet non écarté, + cabinets nouveaux vus sur Consultor."""
    by_source = {r.source.key: r for r in report.results}
    rows = []
    names = [f.name for f in report.firms if f.statut != "Écarté"]
    extra = sorted({c.cabinet for c in report.candidates if c.new_cabinet and c.kept})
    firms = {f.name: f for f in report.firms}
    for name in names + extra:
        firm: Firm | None = firms.get(name)
        mine = [c for c in report.candidates if c.cabinet == name]
        sources = sorted({c.source_key.split(":")[0] if c.source_key != "consultor" else "Consultor" for c in mine})
        own = [r for r in report.results if firm and firm in r.source.firms]
        errors = [r.error for r in own if not r.ok]
        idf = [c for c in mine if is_idf_internship(c)]
        kept = [c for c in mine if c.kept]
        alert = ""
        if name in report.skipped:
            alert = report.skipped[name]
        if errors:
            alert = "source en échec : " + errors[0]
        if firm and firm.mode_recrutement in PUBLISHED_MODES and not idf and not errors:
            alert = ("⚠ « " + firm.mode_recrutement + " » mais 0 stage IDF" + (" — " + alert if alert else ""))
        rows.append({
            "cabinet": name + (" (nouveau)" if firm is None else ""),
            "tier": firm.tier if firm else "À classer",
            "mode": firm.mode_recrutement if firm else "—",
            "sources": ", ".join(sources) or ("—" if not own else own[0].source.ats or "—"),
            "collectees": len(mine), "stages_idf": len(idf), "gardees": len(kept), "alerte": alert,
        })
    return rows


def offer_rows(report: RunReport) -> list[dict]:
    rows = []
    for c in report.candidates:
        v = c.verdict
        rows.append({
            "decision": decision(c), "cabinet": c.cabinet or "", "source": c.raw.source, "intitule": c.raw.title,
            "lieu": (v.lieu if v and v.lieu else c.raw.location) or "", "debut": v.debut if v else "",
            "duree": v.duree if v else "", "motif": " ; ".join(c.reasons) or (f"doublon de {c.duplicate_of}" if c.duplicate_of else ""),
            "practice": " ; ".join(x for x in [c.practice_note] + (v.notes if v else []) if x),
            "lu": "oui" if c.raw.detail_read else "non", "lien": c.raw.url,
        })
    order = {"gardée": 0, "doublon": 1, "rejetée": 2}
    return sorted(rows, key=lambda r: (order[r["decision"]], r["cabinet"], r["intitule"]))


def write_run_files(report: RunReport, prefix: str) -> list[Path]:
    OUT.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    firms, offers = firm_rows(report), offer_rows(report)
    csv_firms, csv_offers, md = (OUT / f"{prefix}_{stamp}_cabinets.csv", OUT / f"{prefix}_{stamp}_offres.csv",
                                 OUT / f"{prefix}_{stamp}.md")
    for path, rows in ((csv_firms, firms), (csv_offers, offers)):
        with path.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["vide"], delimiter=";")
            writer.writeheader()
            writer.writerows(rows)
    lines = [f"# {prefix} — {stamp.replace('_', ' ')}", "", "## (a) Par cabinet", "",
             "| Cabinet | Tier | Mode | Sources | Collectées | Stages IDF | Gardées | Alerte |", "|---|---|---|---|---|---|---|---|"]
    for r in firms:
        lines.append(f"| {r['cabinet']} | {r['tier']} | {r['mode']} | {r['sources']} | {r['collectees']} | "
                     f"{r['stages_idf']} | {r['gardees']} | {r['alerte']} |")
    lines += ["", "## (b) Offres", "", "| Décision | Cabinet | Intitulé | Source | Lieu | Début | Durée | Motif | Practice |",
              "|---|---|---|---|---|---|---|---|---|"]
    for r in offers:
        lines.append("| " + " | ".join(str(r[k]).replace("|", "/") for k in (
            "decision", "cabinet", "intitule", "source", "lieu", "debut", "duree", "motif", "practice")) + " |")
    lines += ["", "## Sources", ""] + [
        f"- {r.source.label} : {'ok' if r.ok else 'ÉCHEC — ' + str(r.error)} ({len(r.raw)} offres, {r.seconds:.0f} s)"
        for r in report.results]
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return [md, csv_firms, csv_offers]


def run_summary(report: RunReport, tracker_path: Path, tracker_offers: list[dict], contacts: dict[str, int]) -> Path:
    """Résumé de run (SPEC §7) : nouvelles offres par score, disparues, À postuler < 2 contacts, relances, erreurs."""
    params = score_table(tracker_path)
    firms = {f.name: f for f in report.firms}
    new_ids = set(report.written.get("nouvelles", []))
    new = [c for c in report.candidates if c.kept and c.offer_id in new_ids]
    new.sort(key=lambda c: -score(c, firms.get(c.cabinet), params, report.today))
    lines = [f"# Résumé du run — {report.today.strftime('%d/%m/%Y')} {time.strftime('%H:%M')}"
             + (f" (--only {report.only})" if getattr(report, "only", None) else ""), "",
             f"## Nouvelles offres ({len(new)})", "", "| Score | Cabinet | Tier | Intitulé | Début | Durée | Lien |",
             "|---|---|---|---|---|---|---|"]
    for c in new:
        lines.append(f"| {score(c, firms.get(c.cabinet), params, report.today)} | {c.cabinet} | {c.tier} | "
                     f"{c.raw.title} | {c.verdict.debut} | {c.verdict.duree} | {c.raw.url} |")
    lines += ["", f"## Offres disparues ({len(report.offline)})", ""] + [f"- {oid}" for oid in report.offline]
    lines += ["", f"## Déjà au tracker, toujours publiées, désormais écartées par un filtre ({len(report.filtered_out)})",
              "", "Ni supprimées ni marquées hors ligne : passe-les en « Hors cible » si tu es d'accord.", ""] + [
        f"- {oid} — {title} ({reason})" for oid, title, reason in report.filtered_out]
    to_apply = [o for o in tracker_offers if o.get("Statut") == "À postuler" and contacts.get(o.get("Cabinet"), 0) < 2]
    lines += ["", f"## « À postuler » avec moins de 2 contacts ({len(to_apply)})", ""] + [
        f"- {o['Cabinet']} — {o['Intitulé']} ({contacts.get(o['Cabinet'], 0)} contact)" for o in to_apply]
    due = [o for o in tracker_offers if o.get("Statut") == "Postulé" and hasattr(o.get("Date candidature"), "year")
           and (report.today - o["Date candidature"]).days >= params["relance_offre"]]
    lines += ["", f"## Relances dues ({len(due)})", ""] + [f"- {o['Cabinet']} — {o['Intitulé']}" for o in due]
    errors = [r for r in report.results if not r.ok]
    lines += ["", f"## Sources en erreur ({len(errors)})", ""] + [f"- {r.source.label} : {r.error}" for r in errors]
    lines += ["", f"Durée du run : {time.monotonic() - report.started:.0f} s"]
    OUT.mkdir(exist_ok=True)
    path = OUT / f"resume_{report.today.isoformat()}.md"
    # plusieurs runs le même jour : le résumé s'ajoute à la suite, le précédent n'est jamais écrasé
    previous = path.read_text(encoding="utf-8") + "\n---\n\n" if path.exists() else ""
    path.write_text(previous + "\n".join(lines) + "\n", encoding="utf-8")
    return path
