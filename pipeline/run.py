"""`run` : collecte → rattachement au cabinet → normalisation / filtres → dédup → écriture (SPEC phases 2 à 4)."""

from __future__ import annotations

import re
import time
import warnings
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

import yaml
from openpyxl import load_workbook
from rapidfuzz import fuzz

from .adapters import BOARD_ADAPTERS, EXCLUDED_ATS, capgemini, consultor, generic, yello
from .adapters.base import Context, RawOffer, SourceError, load_selectors, looks_like
from .dedup import match_cabinet, same_offer
from .discover import norm
from .fetch import Browser, Fetcher
from .models import Firm, Offer, offer_id
from .normalize import Verdict, cabinet_exclusion, classify, filters, find_term
from .state import State
from .tracker import Tracker

ROOT = Path(__file__).resolve().parents[1]
TIER_ORDER = ["MBB", "Tier 2", "Boutique strat", "Corporate strategy", "Perf & Ops", "Management", "À classer"]
# grands groupes : jamais de collecte sur leur site (trop lourd), leurs offres n'arrivent que par Consultor
CONSULTOR_ONLY_TIERS = {"Corporate strategy"}
PUBLISHED_MODES = {"Offres publiées", "Les deux"}


# --- sources ------------------------------------------------------------------------------------------------------
@dataclass
class Source:
    key: str
    label: str
    kind: str  # consultor · board · generic
    firms: list[Firm] = field(default_factory=list)
    ats: str | None = None
    ident: str | None = None


@dataclass
class SourceResult:
    source: Source
    ok: bool
    raw: list[RawOffer] = field(default_factory=list)
    error: str | None = None
    seconds: float = 0.0


def plan_sources(firms: list[Firm], manual: dict[str, str]) -> tuple[list[Source], dict[str, str]]:
    """Sources à collecter + {cabinet: raison} pour les cabinets sans collecte automatique."""
    sources: dict[str, Source] = {"consultor": Source("consultor", "Consultor", "consultor")}
    skipped: dict[str, str] = {}
    for firm in firms:
        ats = (firm.ats or "").lower()
        if firm.tier in CONSULTOR_ONLY_TIERS:
            skipped[firm.name] = f"{firm.tier} : offres via Consultor seulement, site non collecté"
        elif firm.name in manual:
            skipped[firm.name] = f"vérification manuelle : {manual[firm.name]}"
        elif ats in BOARD_ADAPTERS and firm.identifiant_ats:
            key = f"{ats}:{firm.identifiant_ats.lower()}"
            src = sources.setdefault(key, Source(key, f"{ats} {firm.identifiant_ats}", "board", ats=ats,
                                                 ident=firm.identifiant_ats))
            src.firms.append(firm)
        elif ats == "generic":
            ident = (firm.identifiant_ats or "").lower()
            shared = ":" in ident  # même compte sur le même outil (ex. yello:eyglobal) : une seule source
            key = f"generic:{ident}" if shared else f"generic:{firm.name}"
            src = sources.setdefault(key, Source(key, f"generic {firm.identifiant_ats or ''}".strip(), "generic",
                                                 ats="generic", ident=firm.identifiant_ats))
            src.firms.append(firm)
        elif ats in EXCLUDED_ATS:
            skipped[firm.name] = EXCLUDED_ATS[ats]
        else:
            skipped[firm.name] = "ATS inconnu ou identifiant manquant (onglet Cabinets)"
    return list(sources.values()), skipped


def collect(source: Source, ctx: Context) -> SourceResult:
    started = time.monotonic()
    # mots-clés practice de la source (tous les cabinets en ont un) : l'adapter peut éviter d'ouvrir le reste
    keywords = [k for f in source.firms for k in f.filtre_practice]
    ctx.practice_keywords = keywords if source.firms and all(f.filtre_practice for f in source.firms) else []
    api = next(((ctx.selectors.get(f.name) or {}).get("api") for f in source.firms
                if (ctx.selectors.get(f.name) or {}).get("api")), None)
    try:
        if source.kind == "consultor":
            raw = consultor.collect(ctx)
        elif api == "capgemini-jobstream":
            firm = next(f for f in source.firms if (ctx.selectors.get(f.name) or {}).get("api"))
            raw = capgemini.collect(ctx, dict((ctx.selectors[firm.name] or {}).get("filtres") or {}))
        elif source.kind == "generic" and (source.ident or "").lower().startswith("yello:"):
            raw = yello.collect(ctx, source.ident, source.firms[0].site_carriere)
        elif source.kind == "generic":
            firm = next((f for f in source.firms if f.name in ctx.selectors), source.firms[0])
            raw = generic.collect(ctx, firm.identifiant_ats, firm.site_carriere, firm.name)
        elif any((ctx.selectors.get(f.name) or {}).get("url") or (ctx.selectors.get(f.name) or {}).get("urls")
                 for f in source.firms):
            # liste propre au cabinet (config/selectors.yaml), ex. Wavestone France : lue comme un site maison
            firm = next(f for f in source.firms if (ctx.selectors.get(f.name) or {}).get("url")
                        or (ctx.selectors.get(f.name) or {}).get("urls"))
            raw = generic.collect(ctx, source.ident, firm.site_carriere, firm.name)
            for offer in raw:
                offer.ats = source.ats
        else:
            raw = BOARD_ADAPTERS[source.ats](ctx, source.ident, source.firms[0].site_carriere)
        return SourceResult(source, True, raw, seconds=time.monotonic() - started)
    except SourceError as exc:
        return SourceResult(source, False, error=str(exc), seconds=time.monotonic() - started)
    except Exception as exc:  # une source en échec n'arrête pas le run (SPEC §3.3)
        return SourceResult(source, False, error=f"{type(exc).__name__} : {exc}", seconds=time.monotonic() - started)


# --- rattachement, classification -----------------------------------------------------------------------------------
@dataclass
class Candidate:
    raw: RawOffer
    source_key: str
    cabinet: str | None = None
    new_cabinet: bool = False
    tier: str | None = None
    verdict: Verdict | None = None
    reasons: list[str] = field(default_factory=list)
    practice_note: str | None = None
    exempt: list[str] = field(default_factory=list)  # exclusions levées pour cette offre (config/rattachements.yaml)
    duplicate_of: str | None = None
    offer_id: str | None = None

    @property
    def kept(self) -> bool:
        return not self.reasons and self.duplicate_of is None


def tier_rank(firm: Firm) -> int:
    return TIER_ORDER.index(firm.tier) if firm.tier in TIER_ORDER else len(TIER_ORDER)


def practice_keywords(firm: Firm, proposals: dict[str, str]) -> tuple[list[str], bool]:
    """(mots-clés, proposition ?) : la cellule du tracker prime ; sinon une proposition en attente de validation
    (config/filtre_practice_propositions.yaml, absent une fois les valeurs validées et recopiées dans le tracker)."""
    if firm.filtre_practice:
        return firm.filtre_practice, False
    raw = proposals.get(firm.name)
    return ([k.strip() for k in raw.split(";") if k.strip()], True) if raw else ([], False)


def assign_board_offer(raw: RawOffer, firms: list[Firm], proposals: dict[str, str]) -> tuple[Firm | None, str]:
    """Board partagé ou très gros board : cabinet dont le filtre practice correspond dans l'intitulé, sinon dans les
    champs structurés (entité, département) — jamais dans la description, trop large (« Strategy » y figure partout) —
    puis tier le plus élevé. Renvoie (cabinet, note)."""
    fields = " ".join([raw.company or "", " ".join(str(v) for v in raw.extra.values() if v and not isinstance(v, list))])
    context = fields
    options = []
    for firm in firms:
        keywords, proposal = practice_keywords(firm, proposals)
        tag = " (proposition)" if proposal else ""
        if not keywords:
            options.append((3, tier_rank(firm), firm, ""))
        elif find_term(raw.title, keywords):
            options.append((1, tier_rank(firm), firm, f"practice « {find_term(raw.title, keywords)} »{tag}"))
        elif find_term(context, keywords):
            options.append((2, tier_rank(firm), firm, f"practice « {find_term(context, keywords)} » (entité / département){tag}"))
    if not options:
        wanted = " / ".join("; ".join(practice_keywords(f, proposals)[0]) for f in firms)
        return None, f"hors practice (filtre : {wanted})"
    level, _, firm, note = min(options, key=lambda o: (o[0], o[1]))
    return firm, note


def load_attachments(path: Path | None = None) -> dict[str, dict]:
    """Exceptions offre par offre (config/rattachements.yaml) : URL sans paramètres -> {cabinet, exclusions_levees}.
    Valeur simple « Cabinet » = rattachement seul."""
    path = path or ROOT / "config" / "rattachements.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None
    out = {}
    for url, value in (data or {}).items():
        value = value if isinstance(value, dict) else {"cabinet": value}
        out[url_key(str(url))] = {"cabinet": str(value.get("cabinet") or ""),
                                  "exclusions_levees": [str(t) for t in value.get("exclusions_levees") or []]}
    return out


def url_key(url: str) -> str:
    return url.split("?")[0].split("#")[0].rstrip("/").lower()


def title_prefilter(title: str) -> bool:
    """L'intitulé (et le slug d'URL qu'on y ajoute) évoque-t-il un stage ? Sert à décider de lire l'offre."""
    words = filters()["stage"]["include"] + ["trainee", "stagiaires", "stages", "internships", "interns"]
    squashed = re.sub(r"[^a-z]", "", norm(title))
    return looks_like(title, words) or any(w in squashed for w in ("internship", "stagiaire", "intern", "stage"))


def evaluate(candidates: list[Candidate], today: date) -> None:
    for c in candidates:
        if c.reasons:
            continue
        raw = c.raw
        if not raw.detail_read and not title_prefilter(raw.title):
            c.reasons.append("intitulé sans stage / intern (offre non lue)")
            continue
        c.verdict = classify(raw.title, raw.text, raw.location, raw.contract, today, c.exempt)
        c.reasons.extend(c.verdict.reasons)
        why = cabinet_exclusion(c.cabinet, raw.title, c.exempt)
        if why:
            c.reasons.append(why)


def dedup(candidates: list[Candidate]) -> None:
    """Même ID = même offre ; même offre sur Consultor et sur le site du cabinet -> on garde le site du cabinet."""
    by_id: dict[str, Candidate] = {}
    for c in candidates:
        if not c.kept:
            continue
        c.offer_id = Offer(cabinet=c.cabinet or "", intitule=c.raw.title, lien=c.raw.url, source=c.raw.source,
                           ats=c.raw.ats, job_id=c.raw.job_id).id
        if c.offer_id in by_id and fuzz.token_set_ratio(norm(c.raw.title), norm(by_id[c.offer_id].raw.title)) < 90:
            # même identifiant mais intitulés différents : ce ne sont pas des doublons -> identifiant distinct
            c.raw.job_id = f"{c.raw.job_id}#{norm(c.raw.title)[:80]}"
            c.offer_id = Offer(cabinet=c.cabinet or "", intitule=c.raw.title, lien=c.raw.url, source=c.raw.source,
                               ats=c.raw.ats, job_id=c.raw.job_id).id
        if c.offer_id in by_id:
            c.duplicate_of = c.offer_id
        else:
            by_id[c.offer_id] = c
    kept = [c for c in candidates if c.kept]
    for c in kept:
        if c.raw.source != "Consultor":
            continue
        for other in kept:
            if other is not c and other.raw.source != "Consultor" and same_offer(
                    c.cabinet, c.raw.title, c.verdict.lieu, other.cabinet, other.raw.title, other.verdict.lieu):
                c.duplicate_of = other.offer_id
                other.raw.extra.setdefault("autres_liens", []).append(c.raw.url)
                break


# --- run complet ----------------------------------------------------------------------------------------------------
@dataclass
class RunReport:
    started: float
    today: date
    results: list[SourceResult]
    skipped: dict[str, str]
    candidates: list[Candidate]
    firms: list[Firm]
    written: dict[str, list[str]] = field(default_factory=dict)
    offline: list[str] = field(default_factory=list)
    filtered_out: list[tuple[str, str, str]] = field(default_factory=list)  # (ID, intitulé, motif) déjà au tracker
    dry_run: bool = True
    only: str | None = None


def load_proposals() -> dict[str, str]:
    path = ROOT / "config" / "filtre_practice_propositions.yaml"
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}


def execute(tracker: Tracker, *, dry_run: bool, only: str | None, use_browser: bool, refresh: bool,
            extra_ca: dict[str, Path], log: Callable[[str], None]) -> RunReport:
    started, today = time.monotonic(), date.today()
    firms_all = tracker.read().firms()
    firms = [f for f in firms_all if f.statut != "Écarté"]
    selectors = load_selectors()
    manual = {name: (cfg or {}).get("verification_manuelle") for name, cfg in selectors.items()
              if (cfg or {}).get("verification_manuelle")}
    sources, skipped = plan_sources(firms, manual)
    if only:
        wanted = norm(only)
        sources = [s for s in sources if s.kind == "consultor" or any(wanted in norm(f.name) for f in s.firms)]
    proposals = load_proposals()
    state = State(ROOT / "data" / "state.sqlite")
    fetcher = Fetcher(state, refresh=refresh, extra_ca=extra_ca)
    browser = Browser(fetcher) if use_browser else None
    ctx = Context(fetcher, browser, log, title_prefilter, selectors)
    results = []
    try:
        for i, source in enumerate(sources, 1):
            log(f"  [{i}/{len(sources)}] {source.label} ({', '.join(f.name for f in source.firms) or 'tous cabinets'})")
            result = collect(source, ctx)
            log(f"      -> {len(result.raw)} offre(s)" if result.ok else f"      -> ÉCHEC : {result.error}")
            results.append(result)
    finally:
        if browser is not None:
            browser.close()
        fetcher.close()

    candidates: list[Candidate] = []
    by_name = {f.name: f for f in firms_all}
    attachments = load_attachments()
    for result in results:
        for raw in result.raw:
            c = Candidate(raw, result.source.key)
            if result.source.kind == "consultor":
                firm = match_cabinet(raw.company, firms_all)
                if firm is None:
                    c.cabinet, c.new_cabinet, c.tier = (raw.company or "Inconnu").strip(), True, "À classer"
                else:
                    c.cabinet, c.tier = firm.name, firm.tier
                    if firm.statut == "Écarté":
                        c.reasons.append("cabinet écarté")
            elif (attachments.get(url_key(raw.url)) or {}).get("cabinet") in by_name:
                # rattachement décidé par Yanis (ex. description qui cite l'équipe, intitulé muet) : prime sur le filtre
                firm = by_name[attachments[url_key(raw.url)]["cabinet"]]
                c.cabinet, c.tier, c.practice_note = firm.name, firm.tier, "rattachement manuel (config/rattachements.yaml)"
            else:
                firm, note = assign_board_offer(raw, result.source.firms, proposals)
                if firm is None:
                    c.cabinet = result.source.firms[0].name if len(result.source.firms) == 1 else \
                        " / ".join(f.name for f in result.source.firms)
                    c.reasons.append(note)
                else:
                    c.cabinet, c.tier, c.practice_note = firm.name, firm.tier, note or None
            c.exempt = (attachments.get(url_key(raw.url)) or {}).get("exclusions_levees", [])
            candidates.append(c)
    evaluate(candidates, today)
    dedup(candidates)
    report = RunReport(started, today, results, skipped, candidates, firms_all, dry_run=dry_run, only=only)
    if not dry_run:
        write(tracker, report, state, by_name)
    state.close()
    return report


def write(tracker: Tracker, report: RunReport, state: State, by_name: dict[str, Firm]) -> None:
    today = report.today
    kept = [c for c in report.candidates if c.kept]
    ok_sources = {r.source.key for r in report.results if r.ok}
    known = state.known_offers()
    with tracker.edit() as t:
        t.adopt_manual_offers(today)
        rows = t.offer_rows()
        new_cabinets: set[str] = set()
        seen: set[str] = set()
        kept_ids = {c.offer_id for c in kept}
        for c in kept:
            oid = c.offer_id
            # « déjà suivie sous un autre ID » : jamais une offre elle-même vue dans ce run (deux offres distinctes)
            match = next((k for k in known.values() if k["id"] != oid and k["id"] not in kept_ids and same_offer(
                c.cabinet, c.raw.title, c.verdict.lieu, k["cabinet"], k["title"], k["lieu"])), None)
            if oid not in rows and match is not None and match["id"] in rows:
                oid = match["id"]  # déjà suivie sous un autre ID (autre source)
            seen.add(oid)
            fields = {"Intitulé": c.raw.title, "Lieu": c.verdict.lieu, "Début": c.verdict.debut,
                      "Durée": c.verdict.duree, "Publiée le": c.raw.published}
            previous = known.get(oid, {}).get("values", {})
            if oid in rows:
                changed = {h: v for h, v in fields.items() if v is not None and str(v) != previous.get(h)}
                t.update_offer(rows[oid], {"Vue le": today, "En ligne": "Oui", **changed})
                report.written.setdefault("mises à jour", []).append(oid)
            else:
                if c.new_cabinet and c.cabinet not in by_name and c.cabinet not in new_cabinets:
                    t.add_cabinet(c.cabinet)
                    new_cabinets.add(c.cabinet)
                offer = Offer(cabinet=c.cabinet, intitule=c.raw.title, lien=c.raw.url, source=c.raw.source,
                              ats=c.raw.ats, job_id=c.raw.job_id, debut=c.verdict.debut, duree=c.verdict.duree,
                              lieu=c.verdict.lieu, publiee_le=c.raw.published)
                rows[oid] = t.add_offer(offer, today)
                report.written.setdefault("nouvelles", []).append(oid)
            state.pending_offer(oid, c.source_key, c.cabinet, c.raw.title, c.verdict.lieu, c.raw.url,
                                {h: (str(v) if v is not None else None) for h, v in fields.items()},
                                c.raw.extra.get("autres_liens", []))
        # toujours publiée mais désormais écartée par un filtre : pas « hors ligne » ; signalée dans le résumé
        still_published = {offer_id(c.raw.ats, c.raw.job_id, c.raw.url): c for c in report.candidates
                           if c.reasons and c.duplicate_of is None}
        for oid, info in known.items():
            if oid in still_published and oid in rows and oid not in seen:
                report.filtered_out.append((oid, info["title"], "; ".join(still_published[oid].reasons)))
                continue
            if oid in seen or info["source_key"] not in ok_sources or oid not in rows:
                continue
            missed = info["missed"] + 1
            state.pending_missed(oid, missed)
            if missed >= 2:
                t.update_offer(rows[oid], {"En ligne": "Non"})
                report.offline.append(oid)
        report.written["nouveaux cabinets"] = sorted(new_cabinets)
    state.commit_run(today, [(r.source.key, r.ok, len(r.raw), r.error) for r in report.results])


# --- score (même calcul que la formule Score du tracker) -------------------------------------------------------------
def score_table(path: Path) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ws = load_workbook(path, read_only=True)["Paramètres"]
    cells = {(r, c): ws.cell(row=r, column=c).value for r in range(1, 16) for c in range(1, 15)}

    def table(label_col: int, points_col: int, rows: range) -> dict:
        return {cells[(r, label_col)]: cells[(r, points_col)] or 0 for r in rows if cells[(r, label_col)]}

    return {"tier": table(1, 2, range(5, 12)), "debut": table(4, 5, range(5, 9)), "duree": table(7, 8, range(5, 9)),
            "golfe": table(10, 11, range(5, 8)),
            "fraicheur": [(cells[(5, 13)], cells[(5, 14)]), (cells[(6, 13)], cells[(6, 14)]), (None, cells[(7, 14)])],
            "relance_offre": cells[(14, 2)] or 10, "relance_contact": cells[(15, 2)] or 5}


def score(c: Candidate, firm: Firm | None, params: dict, today: date) -> int:
    total = params["tier"].get(c.tier or "À classer", 0) + params["debut"].get(c.verdict.debut, 0)
    total += params["duree"].get(c.verdict.duree, 0) + params["golfe"].get(firm.presence_golfe if firm else "À vérifier", 0)
    age = (today - (c.raw.published or today)).days
    for limit, points in params["fraicheur"]:
        if limit is None or age <= limit:
            total += points or 0
            break
    return total
