"""CLI : `python -m pipeline <commande>`."""

from __future__ import annotations

import csv
import re
import time
from datetime import datetime
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from .discover import Discoverer, Finding, load_seeds, norm
from .fetch import Browser, Fetcher, host_of
from .models import Firm, canonical_url
from .run import CONSULTOR_ONLY_TIERS
from .state import State
from .tracker import LINK_LABEL, Tracker, TrackerError, linkedin_search_links

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TRACKER = ROOT / "data" / "tracker.xlsx"
OUT = ROOT / "out"

app = typer.Typer(add_completion=False, help="Radar de stages conseil (IDF · janv–fév 2027 · 6 mois).")
console = Console()

AUTO_IF_EMPTY_COLUMNS = ("Site carrière", "ATS", "Identifiant ATS", "Mode de recrutement")
CONFIDENCE_ORDER = {"basse": 0, "moyenne": 1, "haute": 2}
CONFIDENCE_STYLE = {"haute": "green", "moyenne": "yellow", "basse": "bold red"}


def found_values(f: Finding) -> dict[str, str | None]:
    return {"Site carrière": f.site_carriere, "ATS": f.ats, "Identifiant ATS": f.identifiant,
            "Mode de recrutement": f.mode}


def tracker_values(firm: Firm) -> dict[str, str | None]:
    return {"Site carrière": firm.site_carriere, "ATS": firm.ats, "Identifiant ATS": firm.identifiant_ats,
            "Mode de recrutement": firm.mode_recrutement}


def dependent_value_allowed(header: str, tracker_ats: str | None, found_ats: str | None, stale: bool) -> bool:
    """Identifiant ATS et Mode n'ont de sens qu'avec leur ATS : on ne les remplit pas si l'ATS du tracker (qui prime)
    diffère de celui trouvé (ex. Mars & Co passé en « none » : jamais de « marscousg » réinscrit)."""
    if header not in ("Identifiant ATS", "Mode de recrutement") or stale:
        return True
    return not tracker_ats or (found_ats or "").lower() == tracker_ats.lower()


def stale_cells(firm: Firm, state: State) -> dict[str, str]:
    """Cellules « AUTO si vide » périmées d'un cabinet RENOMMÉ : valeur écrite par le pipeline pour l'ancien nom
    (gardé en alias, ou même ligne) et que Yanis n'a pas modifiée depuis. Une correction manuelle n'y figure jamais."""
    out = {}
    for header, current in tracker_values(firm).items():
        if not current:
            continue
        for cabinet, row, value in state.auto_writes_for("Cabinets", header):
            renamed = cabinet != firm.name and (cabinet in firm.aliases or row == firm.row)
            if renamed and value == current:
                out[header] = current
    return out


@app.command()
def discover(
    dry_run: bool = typer.Option(False, "--dry-run", help="N'écrit rien dans le tracker."),
    only: str = typer.Option(None, "--only", help="Limiter à un cabinet (nom ou fragment)."),
    no_browser: bool = typer.Option(False, "--no-browser", help="Pas de repli Playwright."),
    refresh: bool = typer.Option(False, "--refresh", help="Ignorer le cache HTTP local."),
    tracker_path: Path = typer.Option(DEFAULT_TRACKER, "--tracker", help="Chemin du tracker."),
) -> None:
    """Explore chaque cabinet (hors Écarté), remplit Site carrière / ATS / Identifiant ATS / Mode de recrutement
    quand ils sont vides, et imprime un rapport complet (valeurs du tracker, trouvailles, écarts, confiance, accès).
    Les valeurs déjà présentes dans le tracker priment toujours."""
    started = time.monotonic()
    tracker = Tracker(tracker_path)
    try:
        firms = tracker.read().firms()
    except TrackerError as exc:
        console.print(f"[bold red]{exc}[/]")
        raise typer.Exit(1)
    # grands groupes (Corporate strategy) : jamais explorés, leurs offres n'arrivent que par Consultor
    todo = [f for f in firms if f.statut != "Écarté" and f.tier not in CONSULTOR_ONLY_TIERS]
    if only:
        todo = [f for f in todo if norm(only) in norm(f.name) or any(norm(only) in norm(a) for a in f.aliases)]
    if not todo:
        console.print("Aucun cabinet à explorer (nom introuvable ou cabinets écartés).")
        return

    seeds = load_seeds(ROOT / "config" / "sites.yaml")
    extra_ca = {host_of(s.site): ROOT / s.tls_intermediaire for s in seeds.values() if s.tls_intermediaire and s.site}
    state = State(ROOT / "data" / "state.sqlite")
    stale = {f.name: cells for f in todo if (cells := stale_cells(f, state))}
    for name, cells in stale.items():
        console.print(f"  {name} : cabinet renommé, valeurs périmées du pipeline à redécouvrir ({', '.join(cells)})")
    console.print(f"discover : {len(todo)} cabinet(s) à explorer…")
    fetcher = Fetcher(state, refresh=refresh, extra_ca=extra_ca)
    browser = None if no_browser else Browser(fetcher)
    try:
        engine = Discoverer(fetcher, browser, seeds, log=console.print, stale=set(stale))
        findings = engine.run(todo, use_browser=not no_browser)
    finally:
        if browser is not None:
            browser.close()
        fetcher.close()

    written: dict[str, list[str]] = {}
    final = {f.firm.name: tracker_values(f.firm) for f in findings}
    if not dry_run:
        try:
            with tracker.edit() as t:
                rows = {f.name: f.row for f in t.firms()}
                pending: list[tuple[str, str, int, str]] = []
                for f in findings:
                    row = rows.get(f.firm.name)
                    if row is None:
                        continue
                    done = []
                    for header, value in found_values(f).items():
                        link = value if header == "Site carrière" else None
                        old = stale.get(f.firm.name, {}).get(header)
                        if not value:
                            continue
                        if not dependent_value_allowed(header, final[f.firm.name].get("ATS"), f.ats, old is not None):
                            continue
                        if old is not None and value != old:
                            ok = t.replace_pipeline_value("Cabinets", row, header, old, value, hyperlink=link)
                        else:
                            ok = t.fill_if_empty("Cabinets", row, header, value, hyperlink=link)
                        if ok:
                            done.append(header)
                            final[f.firm.name][header] = value
                            pending.append((f.firm.name, header, row, value))
                    if f.positionnement and t.fill_if_empty("Cabinets", row, "Positionnement", f.positionnement):
                        done.append("Positionnement")
                    if f.firm.name in stale:  # liens de recherche LinkedIn (AUTO) au nouveau nom
                        alumni, rh = linkedin_search_links(re.sub(r"\s*\(.*?\)", "", f.firm.name).strip())
                        t.set_auto("Cabinets", row, "Recherche alumni", LINK_LABEL, hyperlink=alumni)
                        t.set_auto("Cabinets", row, "Recherche RH", LINK_LABEL, hyperlink=rh)
                        done.append("Recherche alumni/RH")
                    for header in stale.get(f.firm.name, {}):
                        if header not in done:
                            f.raisons.append(f"{header} : valeur de l'ancien nom conservée faute de mieux (à vider si fausse)")
                    written[f.firm.name] = done
            for name, header, row, value in pending:  # historique enregistré seulement après une sauvegarde réussie
                state.record_auto_write("Cabinets", name, header, row, value)
        except TrackerError as exc:
            console.print(f"[bold red]{exc}[/]")
            raise typer.Exit(1)
        finally:
            state.close()
    else:
        state.close()

    report_paths = write_report(findings, written, final, dry_run)
    print_report(findings, final)
    stats = {c: sum(1 for f in findings if f.confiance == c) for c in ("haute", "moyenne", "basse")}
    n_blocked = sum(1 for f in findings if f.blocked_hosts)
    console.print(
        f"\nConfiance : [green]{stats['haute']} haute[/] · [yellow]{stats['moyenne']} moyenne[/] · "
        f"[bold red]{stats['basse']} basse[/] — {n_blocked} cabinet(s) bloqué(s) par un anti-robot — "
        f"{fetcher.network_requests} requête(s) réseau, {browser.renders if browser else 0} rendu(s) navigateur, "
        f"{time.monotonic() - started:.0f} s."
    )
    if dry_run:
        console.print("[yellow]--dry-run : rien n'a été écrit dans le tracker.[/]")
    else:
        n = sum(len(v) for v in written.values())
        console.print(f"Tracker : {n} écriture(s) ; aucune valeur existante modifiée (hors valeurs périmées du pipeline).")
    console.print("Rapport : " + " · ".join(str(p.relative_to(ROOT)) for p in report_paths))


def sorted_findings(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda f: (CONFIDENCE_ORDER[f.confiance], f.firm.row))


def same(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return not a and not b
    if a.startswith("http") and b.startswith("http"):
        return canonical_url(a) == canonical_url(b)
    return a.strip().lower() == b.strip().lower()


def divergences(f: Finding, final: dict[str, str | None]) -> list[str]:
    """Colonnes où le tracker (qui prime) diffère de ce que discover vient de trouver."""
    out = []
    for header, found in found_values(f).items():
        kept = final.get(header)
        if kept and found and not same(kept, found):
            out.append(f"{header} : tracker « {kept} » conservé, trouvé « {found} »")
        elif kept and not found:
            out.append(f"{header} : tracker « {kept} » conservé, rien trouvé aujourd'hui")
    return out


def remarks(f: Finding, final: dict[str, str | None] | None = None) -> str:
    parts = list(dict.fromkeys(f.raisons))
    if final is not None:
        parts += divergences(f, final)
    if f.autres:
        parts.append("autres signatures : " + ", ".join(f.autres[:4]))
    if f.used_browser:
        parts.append("repli navigateur")
    return " ; ".join(parts)


def print_report(findings: list[Finding], final: dict[str, dict[str, str | None]]) -> None:
    table = Table(title="discover — rapport (valeurs du tracker après écriture)", expand=True)
    for col in ("Cabinet", "Site carrière", "ATS", "Identifiant", "Mode", "Confiance", "Accès", "Remarques"):
        table.add_column(col, overflow="fold")
    for f in sorted_findings(findings):
        v = final[f.firm.name]
        conf = f"[{CONFIDENCE_STYLE[f.confiance]}]{f.confiance}[/]"
        acces = f.acces if f.acces == "ok" else f"[bold red]{f.acces}[/]"
        table.add_row(f.firm.name, v["Site carrière"] or "—", v["ATS"] or "—", v["Identifiant ATS"] or "—",
                      v["Mode de recrutement"] or "—", conf, acces, remarks(f, v))
    console.print(table)


def write_report(findings: list[Finding], written: dict[str, list[str]], final: dict[str, dict[str, str | None]],
                 dry_run: bool) -> list[Path]:
    OUT.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")  # un rapport par run, jamais écrasé
    md_path, csv_path = OUT / f"discover_{stamp}.md", OUT / f"discover_{stamp}.csv"
    header = ["Cabinet", "Tier", "Site carrière", "ATS", "Identifiant ATS", "Mode de recrutement", "Confiance",
              "Accès", "Écrit dans le tracker", "Remarques"]
    rows = []
    for f in sorted_findings(findings):
        v = final[f.firm.name]
        done = ", ".join(written.get(f.firm.name, [])) or ("(dry-run)" if dry_run else "rien (déjà rempli ou non trouvé)")
        rows.append([f.firm.name, f.firm.tier or "", v["Site carrière"] or "", v["ATS"] or "", v["Identifiant ATS"] or "",
                     v["Mode de recrutement"] or "", f.confiance, f.acces, done, remarks(f, v)])
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(header)
        writer.writerows(rows)
    lines = [f"# discover — {stamp.replace('_', ' ')}", "", "Valeurs = contenu du tracker après écriture (le tracker prime sur les trouvailles).",
             "", "| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for r in rows:
        lines.append("| " + " | ".join(str(c).replace("|", "/") for c in r) + " |")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return [md_path, csv_path]


@app.command("migrate-validations")
def migrate_validations_cmd(
    tracker_path: Path = typer.Option(DEFAULT_TRACKER, "--tracker", help="Chemin du tracker."),
) -> None:
    """Migration unique : listes déroulantes -> plages nommées (L_Statut…), forme qu'Excel ne réécrit pas en x14."""
    tracker = Tracker(tracker_path)
    try:
        changes = tracker.migrate_validations()
    except TrackerError as exc:
        console.print(f"[bold red]{exc}[/]")
        raise typer.Exit(1)
    if not changes:
        console.print("Déjà migré : toutes les listes déroulantes pointent vers des plages nommées.")
        return
    for line in changes:
        console.print(f"  {line}")
    console.print(f"[green]Migration faite ({len(changes)} changement(s)) ; sauvegarde dans data/backups/, intégrité vérifiée.[/]")


def _later(phase: str) -> None:
    console.print(f"[yellow]Pas encore implémenté ({phase}).[/]")
    raise typer.Exit(2)


@app.command()
def run(
    dry_run: bool = typer.Option(False, "--dry-run", help="Collecte et filtre sans rien écrire."),
    only: str = typer.Option(None, "--only", help="Limiter aux sources d'un cabinet (Consultor toujours lu)."),
    llm: bool = typer.Option(False, "--llm", help="Classification LLM des cas ambigus (non activée)."),
    no_browser: bool = typer.Option(False, "--no-browser", help="Pas de repli Playwright."),
    refresh: bool = typer.Option(False, "--refresh", help="Ignorer le cache HTTP local."),
    tracker_path: Path = typer.Option(DEFAULT_TRACKER, "--tracker", help="Chemin du tracker."),
) -> None:
    """Collecte (Consultor puis boards des cabinets) → normalise → filtre → dédup → écrit + résumé."""
    from .run import execute
    from .summary import firm_rows, offer_rows, run_summary, write_run_files

    if llm:
        console.print("[yellow]--llm : pas encore activé (optionnel, SPEC §4) ; run sans LLM.[/]")
    tracker = Tracker(tracker_path)
    if not dry_run:
        problems = tracker.preservation_problems()
        if problems:
            console.print("[bold red]Écriture impossible : " + " ; ".join(problems) + "[/]")
            raise typer.Exit(1)
        try:
            tracker.check_not_open()
        except TrackerError as exc:
            console.print(f"[bold red]{exc}[/]")
            raise typer.Exit(1)
    seeds = load_seeds(ROOT / "config" / "sites.yaml")
    extra_ca = {host_of(s.site): ROOT / s.tls_intermediaire for s in seeds.values() if s.tls_intermediaire and s.site}
    console.print("run" + (" --dry-run" if dry_run else "") + " : collecte…")
    try:
        report = execute(tracker, dry_run=dry_run, only=only, use_browser=not no_browser, refresh=refresh,
                         extra_ca=extra_ca, log=console.print)
    except TrackerError as exc:
        console.print(f"[bold red]{exc}[/]")
        raise typer.Exit(1)
    paths = write_run_files(report, "run_dryrun" if dry_run else "run")
    table = Table(title="(a) Stages en Île-de-France par cabinet", expand=True)
    for col in ("Cabinet", "Mode", "Sources", "Collectées", "Stages IDF", "Gardées", "Alerte"):
        table.add_column(col, overflow="fold")
    for r in firm_rows(report):
        alert = f"[bold red]{r['alerte']}[/]" if r["alerte"].startswith("⚠") else r["alerte"]
        table.add_row(r["cabinet"], r["mode"], r["sources"], str(r["collectees"]), str(r["stages_idf"]),
                      str(r["gardees"]), alert)
    console.print(table)
    kept = [r for r in offer_rows(report) if r["decision"] == "gardée"]
    table = Table(title=f"(b) Offres gardées ({len(kept)})", expand=True)
    for col in ("Cabinet", "Intitulé", "Source", "Lieu", "Début", "Durée", "Practice"):
        table.add_column(col, overflow="fold")
    for r in kept:
        table.add_row(r["cabinet"], r["intitule"], r["source"], r["lieu"], r["debut"], r["duree"], r["practice"])
    console.print(table)
    errors = [r for r in report.results if not r.ok]
    console.print(f"Sources : {len(report.results) - len(errors)} ok, {len(errors)} en échec ; "
                  f"{len(report.candidates)} offre(s) examinée(s), {len(kept)} gardée(s).")
    if not dry_run:
        edit = tracker.read()
        summary = run_summary(report, tracker_path, edit.offer_records(), edit.contact_counts())
        paths.append(summary)
        console.print(f"Tracker : {len(report.written.get('nouvelles', []))} nouvelle(s), "
                      f"{len(report.written.get('mises à jour', []))} mise(s) à jour, {len(report.offline)} hors ligne, "
                      f"nouveaux cabinets : {', '.join(report.written.get('nouveaux cabinets', [])) or 'aucun'}.")
    console.print("Rapports : " + " · ".join(str(p.relative_to(ROOT)) for p in paths))


@app.command("waalaxy-sync")
def waalaxy_sync() -> None:
    """Ingère les CSV de inbox/waalaxy/ dans l'onglet Contacts (phase 5)."""
    _later("phase 5")


@app.command("waalaxy-export")
def waalaxy_export() -> None:
    """Un CSV d'import par liste Waalaxy pour les contacts saisis à la main (phase 5)."""
    _later("phase 5")


@app.command()
def doctor(tracker_path: Path = typer.Option(DEFAULT_TRACKER, "--tracker", help="Chemin du tracker.")) -> None:
    """Vérifie en-têtes, formules, listes déroulantes et extensions du tracker + santé de chaque source."""
    import warnings

    from openpyxl import load_workbook

    from .tracker import FORMULE, defined_names, parse_range_ref

    checks: list[tuple[str, bool, str]] = []
    tracker = Tracker(tracker_path)
    try:
        edit = tracker.read()
        checks.append(("en-têtes des onglets Offres / Cabinets / Contacts", True, "ok"))
    except TrackerError as exc:
        console.print(f"[bold red]{exc}[/]")
        raise typer.Exit(1)
    problems = tracker.preservation_problems()
    checks.append(("éléments conservables par openpyxl", not problems, " ; ".join(problems) or "ok"))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = load_workbook(tracker_path)
    names = defined_names(wb)
    direct = [f"{ws.title} {dv.sqref}" for ws in wb.worksheets for dv in ws.data_validations.dataValidation
              if parse_range_ref(dv.formula1)]
    missing = [n for n in names if n.startswith("L_") and not parse_range_ref(names[n])]
    checks.append(("listes déroulantes sur plages nommées L_…", not direct and not missing,
                   f"{len([n for n in names if n.startswith('L_')])} noms ; "
                   + (f"non migrées : {', '.join(direct)}" if direct else "toutes migrées")))
    holes = []
    for sheet_name, sh in edit.sheets.items():
        for row in sh.data_rows():
            for header in sh.schema:
                if sh.kind(header) == FORMULE and header in sh.cols and not str(sh.get(row, header) or "").startswith("="):
                    holes.append(f"{sheet_name}!{header} l.{row}")
    checks.append(("formules présentes sur les lignes remplies", not holes, ", ".join(holes[:8]) or "ok"))
    firm_names = {f.name for f in edit.firms()}
    orphans = [r["Cabinet"] for r in edit.offer_records() if r.get("Cabinet") and r["Cabinet"] not in firm_names]
    checks.append(("cabinets des offres présents dans l'onglet Cabinets", not orphans, ", ".join(orphans[:8]) or "ok"))
    state = State(ROOT / "data" / "state.sqlite")
    runs = state.last_source_runs()
    state.close()
    failing = {k: v for k, v in runs.items() if not v[1]}
    checks.append(("santé des sources (dernier run)", not failing,
                   (f"{len(runs)} source(s) suivie(s)" if runs else "aucun run enregistré")
                   + ("".join(f" ; {k} : {v[3]}" for k, v in failing.items()))))
    table = Table(title="doctor", expand=True)
    for col in ("Contrôle", "État", "Détail"):
        table.add_column(col, overflow="fold")
    for name, ok, detail in checks:
        table.add_row(name, "[green]ok[/]" if ok else "[bold red]à corriger[/]", detail)
    console.print(table)
    if not all(ok for _, ok, _ in checks):
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
