"""Seul module qui lit et écrit `data/tracker.xlsx`.

Garanties (CLAUDE.md, SPEC §1.5) :
- colonnes repérées par libellé d'en-tête, jamais par position ;
- Excel ouvert (`~$tracker.xlsx`) -> arrêt sans rien écrire ; sinon backup horodaté dans `data/backups/` ;
- écriture openpyxl uniquement, formules conservées (jamais `data_only=True`) ;
- après sauvegarde : rechargement et contrôle que chaque cellule MANUEL / FORMULE préexistante est identique ;
  en cas d'écart, le backup est restauré et une erreur est levée.
"""

from __future__ import annotations

import re
import shutil
import unicodedata
import uuid
import warnings
import xml.etree.ElementTree as ET
import zipfile
from contextlib import contextmanager
from copy import copy
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote

from openpyxl import load_workbook
from openpyxl.formula.translate import Translator
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet.cell_range import CellRange
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.worksheet import Worksheet

from .models import Firm, Offer

# --- Types de colonnes -------------------------------------------------------------------------------------------
AUTO = "AUTO"  # écrit librement par le pipeline
AUTO_IF_EMPTY = "AUTO si vide"  # écrit seulement dans une cellule vide ; une correction manuelle est définitive
MANUEL = "MANUEL"  # jamais modifié sur une ligne existante
MANUEL_IF_EMPTY = "MANUEL (complété si vide)"  # complété seulement si vide (ou s'il vaut le marqueur « À compléter »)
FORMULE = "FORMULE"  # formule posée si absente, jamais écrasée

SCHEMA: dict[str, dict[str, str]] = {
    "Offres": {
        "ID": AUTO,
        "Cabinet": AUTO,
        "Tier": FORMULE,
        "Intitulé": AUTO,
        "Score": FORMULE,
        "Statut": MANUEL,
        "Date candidature": MANUEL,
        "Relance le": FORMULE,
        "Contacts": FORMULE,
        "Referral": MANUEL,
        "Début": AUTO,
        "Durée": AUTO,
        "Lieu": AUTO,
        "Présence Golfe": FORMULE,
        "Lien": AUTO,
        "Source": AUTO,
        "Publiée le": AUTO,
        "Détectée le": AUTO,
        "Vue le": AUTO,
        "En ligne": AUTO,
        "Notes": MANUEL,
    },
    "Cabinets": {
        "Cabinet": MANUEL,
        "Tier": MANUEL,
        "Positionnement": MANUEL_IF_EMPTY,
        "Présence Golfe": MANUEL,
        "Alias": MANUEL,
        "Site carrière": AUTO_IF_EMPTY,
        "ATS": AUTO_IF_EMPTY,
        "Identifiant ATS": AUTO_IF_EMPTY,
        "Mode de recrutement": AUTO_IF_EMPTY,
        "Offres en ligne": FORMULE,
        "Contacts": FORMULE,
        "Statut cabinet": MANUEL,
        "Recherche alumni": AUTO,
        "Recherche RH": AUTO,
        "Notes": MANUEL,
        "Filtre practice": MANUEL,
    },
    "Contacts": {
        "Cabinet": MANUEL,
        "ID offre": MANUEL,
        "Prénom": MANUEL,
        "Nom": MANUEL,
        "Poste": MANUEL,
        "Type": MANUEL,
        "Lien commun": MANUEL,
        "URL LinkedIn": MANUEL,
        "Email": MANUEL_IF_EMPTY,
        "Liste Waalaxy": FORMULE,
        "Exporté Waalaxy le": AUTO,
        "Invitation LinkedIn": AUTO,
        "Message LinkedIn": AUTO,
        "Email (statut)": AUTO,
        "Dernier contact le": MANUEL_IF_EMPTY,
        "Relance le": FORMULE,
        "Échange (date)": MANUEL,
        "Referral": MANUEL,
        "Notes": MANUEL,
    },
}

# Colonnes ajoutées après la création du classeur : lues si présentes, jamais exigées.
OPTIONAL_HEADERS: set[tuple[str, str]] = {("Cabinets", "Filtre practice")}

# Valeur « vide » conventionnelle : `discover` peut la remplacer (SPEC §1.2).
PLACEHOLDERS: dict[tuple[str, str], str] = {("Cabinets", "Positionnement"): "À compléter"}

DATE_COLUMNS: dict[str, set[str]] = {
    "Offres": {"Date candidature", "Relance le", "Publiée le", "Détectée le", "Vue le"},
    "Contacts": {"Exporté Waalaxy le", "Dernier contact le", "Relance le", "Échange (date)"},
    "Cabinets": set(),
}

# Dernière ligne couverte par les validations de données à l'origine (SPEC §1.5 point 7).
VALIDATION_LAST_ROW = {"Offres": 1002, "Contacts": 1002, "Cabinets": 500}

# Modèles de repli (SPEC §1.4), utilisés seulement quand aucune ligne ne porte encore la formule.
FORMULA_TEMPLATES: dict[tuple[str, str], str] = {
    ("Offres", "Tier"): '=IF($B{r}="","",IFERROR(INDEX(\'Cabinets\'!$B$2:$B$500,MATCH($B{r},\'Cabinets\'!$A$2:$A$500,0)),"À classer"))',
    ("Offres", "Score"): (
        '=IF($B{r}="","",IFERROR(INDEX(\'Paramètres\'!$B$5:$B$11,MATCH($C{r},\'Paramètres\'!$A$5:$A$11,0)),0)'
        "+IFERROR(INDEX('Paramètres'!$E$5:$E$8,MATCH($K{r},'Paramètres'!$D$5:$D$8,0)),0)"
        "+IFERROR(INDEX('Paramètres'!$H$5:$H$8,MATCH($L{r},'Paramètres'!$G$5:$G$8,0)),0)"
        "+IFERROR(INDEX('Paramètres'!$K$5:$K$7,MATCH($N{r},'Paramètres'!$J$5:$J$7,0)),0)"
        '+IF(AND($Q{r}="",$R{r}=""),0,IF(TODAY()-IF($Q{r}<>"",$Q{r},$R{r})<=\'Paramètres\'!$M$5,\'Paramètres\'!$N$5,'
        "IF(TODAY()-IF($Q{r}<>\"\",$Q{r},$R{r})<='Paramètres'!$M$6,'Paramètres'!$N$6,'Paramètres'!$N$7))))"
    ),
    ("Offres", "Relance le"): '=IF(OR($G{r}="",$F{r}<>"Postulé"),"",$G{r}+\'Paramètres\'!$B$14)',
    ("Offres", "Contacts"): '=IF($B{r}="","",COUNTIF(\'Contacts\'!$A$2:$A$2000,$B{r}))',
    ("Offres", "Présence Golfe"): '=IF($B{r}="","",IFERROR(INDEX(\'Cabinets\'!$D$2:$D$500,MATCH($B{r},\'Cabinets\'!$A$2:$A$500,0)),"À vérifier"))',
    ("Cabinets", "Offres en ligne"): "=COUNTIFS('Offres'!$B$2:$B$2000,$A{r},'Offres'!$T$2:$T$2000,\"Oui\")",
    ("Cabinets", "Contacts"): "=COUNTIF('Contacts'!$A$2:$A$2000,$A{r})",
    ("Contacts", "Liste Waalaxy"): (
        '=IF($A{r}="","",IF($F{r}="RH / Recrutement","S27 - RH",IF($F{r}="Manager / Partner","S27 - Managers",'
        'IF($F{r}="Alumni / lien commun","S27 - Alumni - "&IF(OR($G{r}="",$G{r}="Aucun"),"Autre",$G{r}),"S27 - Autres"))))'
    ),
    ("Contacts", "Relance le"): '=IF(OR($O{r}="",$M{r}="Répondu",$N{r}="Répondu",$Q{r}<>""),"",$O{r}+\'Paramètres\'!$B$15)',
}

LINK_LABEL = "Ouvrir ↗"
BASE_FONT = Font(name="Arial", size=10)


# --- Erreurs (messages en français, destinés à Yanis) -------------------------------------------------------------
class TrackerError(Exception):
    """Erreur du tracker : le classeur n'a pas été modifié (ou a été restauré)."""


class ExcelOpenError(TrackerError):
    pass


class HeaderError(TrackerError):
    pass


class IntegrityError(TrackerError):
    pass


# --- Utilitaires ----------------------------------------------------------------------------------------------------
def is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def is_formula(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("=")


def linkedin_search_links(term: str) -> tuple[str, str]:
    """Liens de recherche LinkedIn (SPEC §2.3) : (alumni, RH). Aucune requête n'est faite vers LinkedIn."""
    base = "https://www.linkedin.com/search/results/people/?keywords="
    alumni = f'"{term}" ("Panthéon-Sorbonne" OR ENSTA OR "Institut Polytechnique de Paris" OR INSEAD OR "CAP ESSEC")'
    rh = f'"{term}" (recrutement OR recruiting OR "talent acquisition" OR campus) Paris'
    return base + quote(alumni, safe=""), base + quote(rh, safe="")


def _normalize_for_compare(value: Any) -> Any:
    if isinstance(value, datetime) and value.time() == datetime.min.time():
        return value.date()
    return value


# --- Instantané d'intégrité -----------------------------------------------------------------------------------------
# clé (onglet, ligne, colonne) -> (type, en-tête, valeur, cible d'hyperlien)
Snapshot = dict[tuple[str, int, int], tuple[str, str, Any, str | None]]


def _header_map(ws: Worksheet) -> dict[int, str]:
    """{index de colonne: libellé} pour la ligne 1 (libellé vide -> lettre de colonne)."""
    out = {}
    for cell in ws[1]:
        out[cell.column] = str(cell.value).strip() if not is_empty(cell.value) else f"<{get_column_letter(cell.column)}>"
    return out


def take_snapshot(wb: Workbook) -> Snapshot:
    """Toutes les cellules non AUTO de chaque onglet.

    Les onglets hors SCHEMA (Tableau de bord, Paramètres, Listes…) et la ligne d'en-têtes sont intégralement
    protégés. Une colonne inconnue (insérée par Yanis) est traitée comme MANUEL.
    """
    snap: Snapshot = {}
    for ws in wb.worksheets:
        schema = SCHEMA.get(ws.title)
        headers = _header_map(ws)
        for row in ws.iter_rows(min_row=1, max_row=ws.max_row):
            for cell in row:
                header = headers.get(cell.column, f"<{get_column_letter(cell.column)}>")
                kind = MANUEL if schema is None or cell.row == 1 else schema.get(header, MANUEL)
                if kind == AUTO:
                    continue
                link = cell.hyperlink.target if cell.hyperlink is not None else None
                value = None if is_empty(cell.value) else _normalize_for_compare(cell.value)
                snap[(ws.title, cell.row, cell.column)] = (kind, header, value, link)
    return snap


def compare_snapshots(
    before: Snapshot,
    after: Snapshot,
    new_rows: dict[str, set[int]],
    replaced: set[tuple[str, int, str]] | None = None,
    authorized: set[tuple[str, int, str]] | None = None,
) -> list[str]:
    """Liste des violations d'intégrité (vide si tout va bien).

    `replaced` : cellules « AUTO si vide » dont le pipeline a remplacé SA propre valeur périmée (cabinet renommé).
    `authorized` : cellules que Yanis a explicitement demandé de modifier (valeur d'avant vérifiée au moment d'écrire).
    """
    problems: list[str] = []
    replaced = replaced or set()
    authorized = authorized or set()
    for key, (kind, header, old, old_link) in before.items():
        sheet, row, _col = key
        if row in new_rows.get(sheet, set()) or (sheet, row, header) in authorized:
            continue
        if kind == AUTO_IF_EMPTY and (sheet, row, header) in replaced:
            continue
        _, new_header, new, new_link = after.get(key, (kind, header, None, None))
        if (sheet, row, new_header) in authorized:
            continue  # colonne ajoutée à la demande de Yanis : l'en-tête d'avant était vide
        where = f"{sheet} › {header} › ligne {row}"
        if old is None and old_link is None:
            if kind == MANUEL and (new is not None or new_link is not None):
                problems.append(f"{where} (MANUEL) était vide, contient maintenant {new!r}")
            elif kind == FORMULE and new is not None and not is_formula(new):
                problems.append(f"{where} (FORMULE) contient une valeur au lieu d'une formule : {new!r}")
            continue
        if kind in (AUTO_IF_EMPTY, MANUEL_IF_EMPTY) and PLACEHOLDERS.get((sheet, header)) == old:
            continue
        if (old, old_link) != (new, new_link):
            problems.append(f"{where} ({kind}) : {old!r} -> {new!r}")
    for key, (kind, header, new, new_link) in after.items():
        sheet, row, _col = key
        if key in before or row in new_rows.get(sheet, set()) or (new is None and new_link is None):
            continue
        if (sheet, row, header) in authorized:
            continue
        if kind in (MANUEL, FORMULE):
            problems.append(f"{sheet} › {header} › ligne {row} ({kind}) : valeur inattendue {new!r}")
    return problems


# --- Listes déroulantes et extensions Excel qu'openpyxl ne lit pas (SPEC §1.6) --------------------------------------
# Une liste déroulante qui pointe directement vers un autre onglet (Listes!$A$2:$A$11) est réécrite par Excel dans
# l'extension x14 de la feuille, qu'openpyxl ne lit pas et SUPPRIMERAIT à la sauvegarde. Migration unique
# (`python -m pipeline migrate-validations`) : chaque source devient une plage nommée (L_Statut…) et la validation
# pointe vers ce nom, forme qu'Excel conserve en standard. Ensuite, toute extension non conservable (x14 comprise)
# bloque l'écriture avec une explication.
XML_NS = {
    "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "x14": "http://schemas.microsoft.com/office/spreadsheetml/2009/9/main",
    "xm": "http://schemas.microsoft.com/office/excel/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}
X14_DATA_VALIDATIONS = "{CCE6A557-97BC-4b89-ADB6-D9C93CAAB3DF}"
DV_BOOL_ATTRS = {"allowBlank", "showErrorMessage", "showInputMessage", "showDropDown"}
DV_TEXT_ATTRS = {"type", "errorStyle", "errorTitle", "error", "promptTitle", "prompt", "operator", "imeMode"}
UNSUPPORTED_PARTS = ("xl/charts/", "xl/media/", "xl/pivotTables/", "xl/slicers/", "xl/tables/")


def _sheet_parts(z: zipfile.ZipFile) -> dict[str, str]:
    """{nom d'onglet: chemin du XML de la feuille dans l'archive}."""
    workbook = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    targets = {rel.get("Id"): rel.get("Target", "") for rel in rels.findall("rel:Relationship", XML_NS)}
    out = {}
    for sheet in workbook.find("main:sheets", XML_NS):
        target = targets[sheet.get(f"{{{XML_NS['r']}}}id")]
        out[sheet.get("name")] = target.lstrip("/") if target.startswith("/") else "xl/" + target
    return out


def read_extensions(path: Path) -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    """(validations x14 par onglet, autres éléments qu'openpyxl ne conserverait pas)."""
    validations: dict[str, list[dict[str, Any]]] = {}
    unsupported: list[str] = []
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        unsupported += [n for n in names if n.startswith(UNSUPPORTED_PARTS)]
        unsupported += [n for n in names if n.startswith("xl/drawings/") and not n.endswith(".vml") and "/_rels/" not in n]
        for sheet, part in _sheet_parts(z).items():
            root = ET.fromstring(z.read(part))
            for ext in (e for ext_list in root.findall("main:extLst", XML_NS) for e in ext_list):
                uri = ext.get("uri")
                if uri != X14_DATA_VALIDATIONS:
                    unsupported.append(f"onglet « {sheet} » : extension {uri}")
                    continue
                for dv in ext.iter(f"{{{XML_NS['x14']}}}dataValidation"):
                    f1 = dv.find("x14:formula1/xm:f", XML_NS)
                    f2 = dv.find("x14:formula2/xm:f", XML_NS)
                    sqref = dv.find("xm:sqref", XML_NS)
                    validations.setdefault(sheet, []).append({
                        "attrs": {k: v for k, v in dv.attrib.items() if not k.startswith("{")},
                        "formula1": f1.text if f1 is not None else None,
                        "formula2": f2.text if f2 is not None else None,
                        "sqref": sqref.text if sqref is not None else "",
                    })
    return validations, unsupported


RANGE_REF = re.compile(r"^=?(?:'((?:[^']|'')+)'|([^'!]+))!(\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?)$")
LABEL_SKIP = {"libelle", "points", ""}
NAME_STOPWORDS = {"de", "du", "des", "la", "le", "les", "d", "l"}


def _ascii(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def parse_range_ref(formula: str | None) -> tuple[str, str] | None:
    """« Listes!$A$2:$A$11 » ou « 'Paramètres'!$A$5:$A$10 » -> (onglet, plage) ; None si ce n'est pas une plage."""
    m = RANGE_REF.match((formula or "").strip())
    if not m:
        return None
    sheet = m.group(1).replace("''", "'") if m.group(1) is not None else m.group(2)
    return sheet, m.group(3)


def normalize_source(formula: str | None, names: dict[str, str]) -> str:
    """Source d'une liste, noms résolus : « L_Statut » et « Listes!$A$2:$A$11 » donnent la même chaîne."""
    formula = (formula or "").strip().lstrip("=")
    formula = names.get(formula, formula)
    ref = parse_range_ref(formula)
    return f"{ref[0]}!{ref[1]}" if ref else formula


def sheet_ref(sheet: str) -> str:
    """Nom d'onglet tel qu'Excel l'écrit dans une formule : sans apostrophes s'il n'en a pas besoin."""
    return sheet if re.fullmatch(r"[^\W\d]\w*", sheet) else "'" + sheet.replace("'", "''") + "'"


def defined_names(wb: Workbook) -> dict[str, str]:
    return {name: dn.attr_text for name, dn in wb.defined_names.items()}


def list_name_for(wb: Workbook, sheet: str, ref: str, taken: dict[str, str]) -> str:
    """Nom lisible pour une source : L_ + libellé au-dessus de la plage (« Statut », « Tier »…), sans accents."""
    ws = wb[sheet]
    rng = CellRange(ref.replace("$", ""))
    label = next(
        (
            str(v)
            for row in range(rng.min_row - 1, 0, -1)
            if isinstance(v := ws.cell(row=row, column=rng.min_col).value, str)
            and _ascii(v).strip().lower() not in LABEL_SKIP
        ),
        f"{sheet} {get_column_letter(rng.min_col)}",
    )
    words = [w for w in re.split(r"[^A-Za-z0-9]+", _ascii(label)) if w and w.lower() not in NAME_STOPWORDS]
    base = "L_" + "".join(w[:1].upper() + w[1:] for w in words)
    name, n = base, 2
    while name in taken and normalize_source(taken[name], {}) != f"{sheet}!{ref}":
        name, n = f"{base}_{n}", n + 1
    return name


def migrate_validations(wb: Workbook, extension_validations: dict[str, list[dict[str, Any]]]) -> list[str]:
    """Migration unique : sources de listes -> plages nommées, validations (standard ET x14) -> noms.

    Renvoie la liste des changements (vide si déjà migré). Les attributs des validations sont conservés.
    """
    changes: list[str] = []
    names = defined_names(wb)
    by_source = {normalize_source(dest, {}): name for name, dest in names.items()}
    for ws in wb.worksheets:
        rebuilt: list[DataValidation] = []
        items = [("standard", dv) for dv in ws.data_validations.dataValidation]
        items += [("x14", item) for item in extension_validations.get(ws.title, [])]
        if not items:
            continue
        for origin, item in items:
            if origin == "standard":
                dv = item
                kwargs: dict[str, Any] = {
                    "type": dv.type, "allowBlank": dv.allowBlank, "showErrorMessage": dv.showErrorMessage,
                    "showInputMessage": dv.showInputMessage, "showDropDown": dv.showDropDown,
                    "errorStyle": dv.errorStyle, "errorTitle": dv.errorTitle, "error": dv.error,
                    "promptTitle": dv.promptTitle, "prompt": dv.prompt, "operator": dv.operator,
                }
                formula1, formula2, sqref = dv.formula1, dv.formula2, str(dv.sqref)
            else:
                attrs = item["attrs"]
                kwargs = {k: attrs[k] in ("1", "true") for k in DV_BOOL_ATTRS if k in attrs}
                kwargs.update({k: attrs[k] for k in DV_TEXT_ATTRS if k in attrs})
                formula1, formula2, sqref = item["formula1"], item["formula2"], item["sqref"]
            ref = parse_range_ref(formula1)
            if ref is not None:
                source = f"{ref[0]}!{ref[1]}"
                name = by_source.get(source)
                if name is None:
                    name = list_name_for(wb, ref[0], ref[1], names)
                    destination = f"{sheet_ref(ref[0])}!{ref[1]}"
                    wb.defined_names[name] = DefinedName(name, attr_text=destination)
                    names[name] = destination
                    by_source[source] = name
                    changes.append(f"plage nommée {name} = {destination}")
                changes.append(f"{ws.title} › {sqref} : {formula1} -> {name}" + (" (était en x14)" if origin == "x14" else ""))
                formula1 = name
            elif origin == "x14":
                changes.append(f"{ws.title} › {sqref} : liste x14 recréée en standard ({formula1})")
            if kwargs.get("type") in (None, "list"):
                formula2 = None
            rebuilt.append(DataValidation(formula1=formula1, formula2=formula2, sqref=sqref,
                                          **{k: v for k, v in kwargs.items() if v is not None}))
        ws.data_validations.dataValidation = rebuilt
    return changes


def validation_set(path: Path) -> set[tuple[str, str, str, str]]:
    """Toutes les listes déroulantes du fichier (standard + x14), sources résolues : (onglet, type, source, plage)."""
    out = set()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        wb = load_workbook(path)
    names = defined_names(wb)
    for ws in wb.worksheets:
        for dv in ws.data_validations.dataValidation:
            for rng in str(dv.sqref).split():
                out.add((ws.title, dv.type or "", normalize_source(dv.formula1, names), rng))
    for sheet, items in read_extensions(path)[0].items():
        for item in items:
            for rng in item["sqref"].split():
                out.add((sheet, item["attrs"].get("type", ""), normalize_source(item["formula1"], names), rng))
    return out


def missing_validations(before: set[tuple[str, str, str, str]], after: set[tuple[str, str, str, str]]) -> list[str]:
    """Validations d'avant absentes après sauvegarde (une plage agrandie compte comme conservée)."""
    missing = []
    for sheet, kind, formula, rng in sorted(before):
        covered = any(
            s == sheet and k == kind and f == formula and CellRange(rng).issubset(CellRange(r))
            for s, k, f, r in after
        )
        if not covered:
            missing.append(f"{sheet} › liste déroulante {rng} ({formula})")
    return missing


# --- Vue d'un onglet ------------------------------------------------------------------------------------------------
class Sheet:
    """Accès à un onglet par libellé d'en-tête."""

    def __init__(self, ws: Worksheet):
        self.ws = ws
        self.name = ws.title
        self.schema = SCHEMA[ws.title]
        self.cols: dict[str, int] = {}
        for cell in ws[1]:
            if not is_empty(cell.value):
                self.cols.setdefault(str(cell.value).strip(), cell.column)
        missing = [h for h in self.schema if h not in self.cols and (self.name, h) not in OPTIONAL_HEADERS]
        if missing:
            raise HeaderError(
                f"Onglet « {self.name} » : en-tête(s) introuvable(s) {missing}. "
                "Ne renomme pas les en-têtes (tu peux les déplacer)."
            )

    def kind(self, header: str) -> str:
        return self.schema.get(header, MANUEL)

    def cell(self, row: int, header: str):
        return self.ws.cell(row=row, column=self.cols[header])

    def get(self, row: int, header: str) -> Any:
        return self.cell(row, header).value

    def link(self, row: int, header: str) -> str | None:
        """Cible de l'hyperlien, ou la valeur si c'est une URL collée à la main (SPEC §1.5 point 9)."""
        cell = self.cell(row, header)
        if cell.hyperlink is not None and cell.hyperlink.target:
            return cell.hyperlink.target
        if isinstance(cell.value, str) and cell.value.strip().lower().startswith(("http://", "https://")):
            return cell.value.strip()
        return None

    def row_is_free(self, row: int) -> bool:
        """Ligne libre = aucune valeur hors colonnes FORMULE (plus strict que « ID et Cabinet vides »)."""
        for header, col in self.cols.items():
            if self.kind(header) == FORMULE:
                continue
            if not is_empty(self.ws.cell(row=row, column=col).value):
                return False
        return True

    def data_rows(self) -> Iterator[int]:
        """Lignes ≥ 2 qui contiennent au moins une valeur hors FORMULE."""
        for row in range(2, self.ws.max_row + 1):
            if not self.row_is_free(row):
                yield row


# --- Session d'édition ----------------------------------------------------------------------------------------------
class TrackerEdit:
    """Opérations autorisées sur le classeur ouvert. Toute écriture passe par ici."""

    def __init__(self, wb: Workbook):
        self.wb = wb
        missing = [s for s in SCHEMA if s not in wb.sheetnames]
        if missing:
            raise HeaderError(f"Onglet(s) introuvable(s) : {missing}. Ne renomme pas les onglets.")
        self.sheets = {name: Sheet(wb[name]) for name in SCHEMA}
        self.new_rows: dict[str, set[int]] = {name: set() for name in SCHEMA}
        self.replaced: set[tuple[str, int, str]] = set()
        self.authorized: set[tuple[str, int, str]] = set()
        self.authorized_log: list[tuple[str, int, str, Any, Any]] = []  # (onglet, ligne, en-tête, avant, après)
        self.list_extensions: dict[str, str] = {}  # source d'une liste nommée -> source agrandie (demande de Yanis)
        self.changes: list[str] = []

    @property
    def changed(self) -> bool:
        return bool(self.changes)

    # -- écriture de bas niveau --
    def _write(self, sheet: str, row: int, header: str, value: Any, hyperlink: str | None = None) -> None:
        sh = self.sheets[sheet]
        cell = sh.cell(row, header)
        cell.value = value
        if hyperlink:
            cell.hyperlink = hyperlink
            cell.font = Font(name=cell.font.name or "Arial", size=cell.font.sz or 10, color="FF0563C1", underline="single")
        if header in DATE_COLUMNS.get(sheet, set()) and isinstance(value, (date, datetime)):
            cell.number_format = "dd/mm/yyyy"
        self.changes.append(f"{sheet}!{cell.coordinate} [{header}] = {value!r}")

    def set_auto(self, sheet: str, row: int, header: str, value: Any, hyperlink: str | None = None) -> None:
        """Écrit une colonne AUTO (ou n'importe quelle colonne non FORMULE d'une ligne créée dans cette session)."""
        kind = self.sheets[sheet].kind(header)
        is_new = row in self.new_rows[sheet]
        if kind == FORMULE or (kind != AUTO and not is_new):
            raise TrackerError(f"Écriture refusée : {sheet} › {header} est de type {kind} (ligne {row}).")
        self._write(sheet, row, header, value, hyperlink)

    def fill_if_empty(self, sheet: str, row: int, header: str, value: Any, hyperlink: str | None = None) -> bool:
        """Écrit seulement si la cellule est vide (ou vaut le marqueur « À compléter »). Renvoie True si écrit."""
        sh = self.sheets[sheet]
        kind = sh.kind(header)
        if kind not in (AUTO, AUTO_IF_EMPTY, MANUEL_IF_EMPTY) and row not in self.new_rows[sheet]:
            raise TrackerError(f"Écriture refusée : {sheet} › {header} est de type {kind} (ligne {row}).")
        current = sh.get(row, header)
        placeholder = PLACEHOLDERS.get((sheet, header))
        if not is_empty(current) and current != placeholder:
            return False
        if is_empty(value):
            return False
        self._write(sheet, row, header, value, hyperlink)
        return True

    def replace_pipeline_value(
        self, sheet: str, row: int, header: str, expected: Any, value: Any, hyperlink: str | None = None
    ) -> bool:
        """Remplace une valeur « AUTO si vide » que le pipeline avait écrite lui-même et que Yanis n'a pas modifiée
        (l'appelant le prouve avec l'historique d'écritures). Toute autre valeur est intouchable."""
        sh = self.sheets[sheet]
        if sh.kind(header) != AUTO_IF_EMPTY:
            raise TrackerError(f"Remplacement refusé : {sheet} › {header} n'est pas une colonne « AUTO si vide ».")
        current = sh.get(row, header)
        if is_empty(value) or _normalize_for_compare(current) != _normalize_for_compare(expected):
            return False
        self.replaced.add((sheet, row, header))
        cell = sh.cell(row, header)
        cell.hyperlink = None
        self._write(sheet, row, header, value, hyperlink)
        return True

    def authorized_update(
        self, sheet: str, row: int, header: str, expected: Any, value: Any, hyperlink: str | None = None
    ) -> None:
        """Modification demandée EXPLICITEMENT par Yanis, quelle que soit la colonne. Refusée si la cellule ne
        contient plus la valeur attendue (elle a changé entre-temps). Tracée dans `authorized_log`."""
        sh = self.sheets[sheet]
        if sh.kind(header) == FORMULE:
            raise TrackerError(f"Modification refusée : {sheet} › {header} est une colonne FORMULE.")
        cell = sh.cell(row, header)
        current = sh.get(row, header)
        if _normalize_for_compare(current) != _normalize_for_compare(expected):
            raise TrackerError(
                f"Modification refusée : {sheet} › {header} › ligne {row} vaut {current!r}, attendu {expected!r}."
            )
        self.authorized.add((sheet, row, header))
        self.authorized_log.append((sheet, row, header, current, value))
        cell.hyperlink = None
        if is_empty(value):
            cell.value = None
            self.changes.append(f"{sheet}!{cell.coordinate} [{header}] vidée (autorisé)")
        else:
            self._write(sheet, row, header, value, hyperlink)

    def authorized_cell(self, sheet: str, coordinate: str, expected: Any, value: Any, style_from: str | None = None) -> None:
        """Modification demandée EXPLICITEMENT par Yanis sur n'importe quel onglet (Paramètres, Tableau de bord, plage
        d'une formule…), cellule repérée par sa référence. Refusée si la cellule a changé entre-temps ; une formule ne
        peut être remplacée que par une formule. `style_from` : cellule dont reprendre le style (bloc agrandi)."""
        ws = self.wb[sheet]
        cell = ws[coordinate]
        current = None if is_empty(cell.value) else cell.value
        if _normalize_for_compare(current) != _normalize_for_compare(expected):
            raise TrackerError(f"Modification refusée : {sheet}!{coordinate} vaut {current!r}, attendu {expected!r}.")
        if is_formula(current) and not is_formula(value):
            raise TrackerError(f"Modification refusée : {sheet}!{coordinate} est une formule, remplacée par une valeur.")
        header = _header_map(ws).get(cell.column, f"<{get_column_letter(cell.column)}>")
        self.authorized.add((sheet, cell.row, header))
        self.authorized_log.append((sheet, cell.row, coordinate, current, value))
        if style_from:
            cell._style = copy(ws[style_from]._style)
        cell.value = value
        self.changes.append(f"{sheet}!{coordinate} {current!r} -> {value!r} (autorisé)")

    def extend_named_list(self, name: str, expected: str, value: str) -> None:
        """Agrandit la plage d'une liste nommée (ex. L_Tier quand Yanis ajoute un tier) : même onglet, même début,
        la nouvelle plage contient l'ancienne. Les listes déroulantes qui l'utilisent restent contrôlées."""
        dn = self.wb.defined_names.get(name)
        if dn is None or dn.attr_text != expected:
            raise TrackerError(f"Liste {name} : {dn.attr_text if dn else 'absente'!r}, attendu {expected!r}.")
        old, new = parse_range_ref(expected), parse_range_ref(value)
        if not old or not new or old[0] != new[0] or not CellRange(old[1].replace("$", "")).issubset(
                CellRange(new[1].replace("$", ""))):
            raise TrackerError(f"Liste {name} : {value!r} n'agrandit pas {expected!r}.")
        dn.attr_text = value
        self.list_extensions[normalize_source(expected, {})] = normalize_source(value, {})
        self.authorized_log.append(("Noms", 0, name, expected, value))
        self.changes.append(f"liste {name} : {expected} -> {value} (autorisé)")

    def add_column(self, sheet: str, header: str, comment: str, like: str = "Notes", width: float = 30) -> int:
        """Ajoute une colonne à droite de la dernière (jamais d'insertion : aucune formule ni plage ne bouge).
        Style de l'en-tête et des cellules copié de la colonne `like`. Demande explicite de Yanis uniquement."""
        from openpyxl.comments import Comment

        sh = self.sheets[sheet]
        if header in sh.cols:
            return sh.cols[header]
        ws = sh.ws
        col = max(sh.cols.values()) + 1
        src_col = sh.cols[like]
        head = ws.cell(row=1, column=col, value=header)
        head._style = copy(ws.cell(row=1, column=src_col)._style)
        head.comment = Comment(comment, "stage-pipeline")
        for row in range(2, max(ws.max_row, VALIDATION_LAST_ROW.get(sheet, 2)) + 1):
            src = ws.cell(row=row, column=src_col)
            if src.has_style:
                ws.cell(row=row, column=col)._style = copy(src._style)
        ws.column_dimensions[get_column_letter(col)].width = width
        if ws.auto_filter.ref:
            rng = CellRange(ws.auto_filter.ref)
            if rng.max_col < col:
                rng.expand(right=col - rng.max_col)
                ws.auto_filter.ref = rng.coord
        self.authorized.add((sheet, 1, header))
        self.authorized_log.append((sheet, 1, "(nouvelle colonne)", None, header))
        self.changes.append(f"{sheet} : colonne « {header} » ajoutée en {get_column_letter(col)}")
        self.sheets[sheet] = Sheet(ws)
        return col

    # -- lignes, formules, style --
    def new_row(self, sheet: str) -> int:
        """Première ligne ≥ 2 entièrement libre (hors formules) et non déjà réservée dans cette session."""
        sh = self.sheets[sheet]
        row = 2
        while not sh.row_is_free(row) or row in self.new_rows[sheet]:
            row += 1
        self.new_rows[sheet].add(row)
        self._style_row(sheet, row)
        self._extend_validations(sheet, row)
        return row

    def ensure_formulas(self, sheet: str, row: int) -> None:
        """Pose les formules manquantes : copie traduite de la ligne la plus proche, sinon modèle SPEC §1.4."""
        sh = self.sheets[sheet]
        for header in sh.schema:
            if sh.kind(header) != FORMULE:
                continue
            target = sh.cell(row, header)
            if not is_empty(target.value):
                continue
            formula = self._nearest_formula(sheet, row, header)
            if formula is None:
                template = FORMULA_TEMPLATES.get((sheet, header))
                if template is None:
                    continue
                formula = template.format(r=row)
            target.value = formula
            self.changes.append(f"{sheet}!{target.coordinate} [{header}] = formule")

    def _nearest_formula(self, sheet: str, row: int, header: str) -> str | None:
        sh = self.sheets[sheet]
        col = sh.cols[header]
        max_row = sh.ws.max_row
        for distance in range(1, max_row + 1):
            for src_row in (row - distance, row + distance):
                if src_row < 2 or src_row > max_row or src_row in self.new_rows[sheet]:
                    continue
                src = sh.ws.cell(row=src_row, column=col)
                if is_formula(src.value):
                    dest = sh.ws.cell(row=row, column=col)
                    return Translator(src.value, origin=src.coordinate).translate_formula(dest.coordinate)
            if row - distance < 2 and row + distance > max_row:
                break
        return None

    def _style_row(self, sheet: str, row: int) -> None:
        """Arial 10 (style de la ligne de données la plus proche si elle existe), dates en dd/mm/yyyy."""
        sh = self.sheets[sheet]
        template_row = next((r for r in range(row - 1, 1, -1) if not sh.row_is_free(r)), None)
        for header, col in sh.cols.items():
            cell = sh.ws.cell(row=row, column=col)
            if template_row is not None:
                src = sh.ws.cell(row=template_row, column=col)
                if src.has_style:
                    cell._style = copy(src._style)
            else:
                cell.font = copy(BASE_FONT)
            if header in DATE_COLUMNS.get(sheet, set()):
                cell.number_format = "dd/mm/yyyy"

    def _extend_validations(self, sheet: str, row: int) -> None:
        ws = self.sheets[sheet].ws
        if row <= VALIDATION_LAST_ROW.get(sheet, 0):
            return
        for dv in ws.data_validations.dataValidation:
            new_ranges = []
            for rng in dv.sqref.ranges:
                if rng.min_row == 2 and rng.max_row < row:
                    rng.expand(down=row - rng.max_row)
                new_ranges.append(rng.coord)
            dv.sqref = " ".join(new_ranges)

    # -- Offres --
    def offer_rows(self) -> dict[str, int]:
        """{ID: ligne} (lignes EXEMPLE ignorées)."""
        sh = self.sheets["Offres"]
        out = {}
        for row in sh.data_rows():
            oid = sh.get(row, "ID")
            if is_empty(oid) or str(oid).startswith("EXEMPLE"):
                continue
            out[str(oid).strip()] = row
        return out

    def adopt_manual_offers(self, today: date) -> list[str]:
        """Lignes avec Cabinet mais sans ID -> ID `MAN-…`, Détectée le, Source « Manuel » si vide, formules."""
        sh = self.sheets["Offres"]
        ids = []
        for row in list(sh.data_rows()):
            if not is_empty(sh.get(row, "ID")) or is_empty(sh.get(row, "Cabinet")):
                continue
            oid = "MAN-" + uuid.uuid4().hex[:8]
            self.set_auto("Offres", row, "ID", oid)
            if is_empty(sh.get(row, "Détectée le")):
                self.set_auto("Offres", row, "Détectée le", today)
            if is_empty(sh.get(row, "Source")):
                self.set_auto("Offres", row, "Source", "Manuel")
            self.ensure_formulas("Offres", row)
            ids.append(oid)
        return ids

    def add_offer(self, offer: Offer, today: date) -> int:
        row = self.new_row("Offres")
        values = {
            "ID": offer.id,
            "Cabinet": offer.cabinet,
            "Intitulé": offer.intitule,
            "Statut": "À traiter",
            "Referral": "Non",
            "Début": offer.debut,
            "Durée": offer.duree,
            "Lieu": offer.lieu,
            "Source": offer.source,
            "Publiée le": offer.publiee_le,
            "Détectée le": today,
            "Vue le": today,
            "En ligne": "Oui",
        }
        for header, value in values.items():
            if value is not None:
                self.set_auto("Offres", row, header, value)
        self.set_auto("Offres", row, "Lien", LINK_LABEL, hyperlink=offer.lien)
        self.ensure_formulas("Offres", row)
        return row

    def add_manual_offer(
        self, cabinet: str, intitule: str, lien: str, today: date, *, debut: str | None = None,
        duree: str | None = None, lieu: str | None = None,
    ) -> tuple[int, str]:
        """Offre saisie à la demande de Yanis (Source « Manuel », ID `MAN-…`), jamais marquée hors ligne."""
        row = self.new_row("Offres")
        oid = "MAN-" + uuid.uuid4().hex[:8]
        values = {"ID": oid, "Cabinet": cabinet, "Intitulé": intitule, "Statut": "À traiter", "Referral": "Non",
                  "Début": debut, "Durée": duree, "Lieu": lieu, "Source": "Manuel", "Détectée le": today,
                  "Vue le": today, "En ligne": "Oui"}
        for header, value in values.items():
            if value is not None:
                self.set_auto("Offres", row, header, value)
        self.set_auto("Offres", row, "Lien", LINK_LABEL, hyperlink=lien)
        self.ensure_formulas("Offres", row)
        return row, oid

    def update_offer(self, row: int, fields: dict[str, Any]) -> list[str]:
        """Met à jour des colonnes AUTO d'une offre existante ; renvoie les en-têtes réellement modifiés."""
        sh = self.sheets["Offres"]
        modified = []
        for header, value in fields.items():
            if header == "Lien":
                if value and sh.link(row, "Lien") != value:
                    self.set_auto("Offres", row, "Lien", LINK_LABEL, hyperlink=value)
                    modified.append(header)
                continue
            if value is not None and _normalize_for_compare(sh.get(row, header)) != _normalize_for_compare(value):
                self.set_auto("Offres", row, header, value)
                modified.append(header)
        return modified

    def offer_records(self) -> list[dict[str, Any]]:
        """Lignes Offres (hors EXEMPLE) : {en-tête: valeur}, dates en `date`."""
        sh = self.sheets["Offres"]
        out = []
        for row in sh.data_rows():
            record = {h: _normalize_for_compare(sh.get(row, h)) for h in sh.cols}
            if str(record.get("ID") or "").startswith("EXEMPLE"):
                continue
            record["_row"] = row
            out.append(record)
        return out

    def contact_counts(self) -> dict[str, int]:
        sh = self.sheets["Contacts"]
        counts: dict[str, int] = {}
        for row in sh.data_rows():
            if str(sh.get(row, "ID offre") or "").startswith("EXEMPLE"):
                continue
            name = sh.get(row, "Cabinet")
            if not is_empty(name):
                counts[str(name).strip()] = counts.get(str(name).strip(), 0) + 1
        return counts

    # -- Cabinets --
    def firms(self) -> list[Firm]:
        sh = self.sheets["Cabinets"]
        out = []
        for row in sh.data_rows():
            name = sh.get(row, "Cabinet")
            if is_empty(name):
                continue

            def text(header: str) -> str | None:
                value = sh.get(row, header)
                return None if is_empty(value) else str(value).strip()

            aliases = [a.strip() for a in (text("Alias") or "").split(";") if a.strip()]
            practice = text("Filtre practice") if "Filtre practice" in sh.cols else None
            keywords = [k.strip() for k in (practice or "").split(";") if k.strip()]
            out.append(
                Firm(
                    row=row,
                    name=str(name).strip(),
                    tier=text("Tier"),
                    positionnement=text("Positionnement"),
                    presence_golfe=text("Présence Golfe"),
                    aliases=aliases,
                    site_carriere=sh.link(row, "Site carrière") or text("Site carrière"),
                    ats=text("ATS"),
                    identifiant_ats=text("Identifiant ATS"),
                    mode_recrutement=text("Mode de recrutement"),
                    statut=text("Statut cabinet"),
                    filtre_practice=keywords,
                )
            )
        return out

    def add_cabinet(self, name: str, search_term: str | None = None) -> int:
        """Cabinet inconnu -> nouvelle ligne (SPEC §1.5 point 6)."""
        row = self.new_row("Cabinets")
        self.set_auto("Cabinets", row, "Cabinet", name)
        self.set_auto("Cabinets", row, "Tier", "À classer")
        self.set_auto("Cabinets", row, "Positionnement", "À compléter")
        self.set_auto("Cabinets", row, "Présence Golfe", "À vérifier")
        self.set_auto("Cabinets", row, "Statut cabinet", "À cibler")
        self.ensure_search_links(row, search_term or name)
        self.ensure_formulas("Cabinets", row)
        return row

    def ensure_search_links(self, row: int, term: str) -> None:
        alumni, rh = linkedin_search_links(term)
        self.fill_if_empty("Cabinets", row, "Recherche alumni", LINK_LABEL, hyperlink=alumni)
        self.fill_if_empty("Cabinets", row, "Recherche RH", LINK_LABEL, hyperlink=rh)


# --- Point d'entrée -------------------------------------------------------------------------------------------------
class Tracker:
    def __init__(self, path: Path | str, backups_dir: Path | str | None = None):
        self.path = Path(path)
        self.backups_dir = Path(backups_dir) if backups_dir else self.path.parent / "backups"

    @property
    def lock_path(self) -> Path:
        return self.path.parent / f"~${self.path.name}"

    def check_not_open(self) -> None:
        if self.lock_path.exists():
            raise ExcelOpenError(
                f"Ferme Excel : {self.path.name} est ouvert ({self.lock_path.name} présent). Rien n'a été écrit."
            )

    def backup(self) -> Path:
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        dest = self.backups_dir / f"{self.path.stem}_{stamp}{self.path.suffix}"
        shutil.copy2(self.path, dest)
        return dest

    def _load(self) -> Workbook:
        if not self.path.exists():
            raise TrackerError(f"Tracker introuvable : {self.path}")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)  # « Data Validation extension… » : voir preservation_problems
            return load_workbook(self.path)  # formules conservées

    def preservation_problems(self) -> list[str]:
        """Ce qu'openpyxl perdrait en réécrivant le classeur (explications pour Yanis). Vide = écriture possible."""
        x14, others = read_extensions(self.path)
        problems = []
        if x14:
            detail = ", ".join(f"{sheet} ({len(items)})" for sheet, items in x14.items())
            problems.append(
                f"Excel a enregistré des listes déroulantes au format x14 ({detail}) : openpyxl les supprimerait. "
                "Lance `python -m pipeline migrate-validations` (plages nommées L_…), puis relance."
            )
        if others:
            problems.append(
                "le classeur contient des éléments qu'openpyxl ne conserve pas (" + ", ".join(others[:5]) + ") : "
                "retire-les ou garde-les dans un autre fichier."
            )
        return problems

    def migrate_validations(self) -> list[str]:
        """Migration unique des listes déroulantes vers des plages nommées (idempotente)."""
        with self.edit(migrating=True) as t:
            changes = migrate_validations(t.wb, read_extensions(self.path)[0])
            if changes:
                t.changes.extend(changes)
        return changes

    def read(self) -> TrackerEdit:
        """Lecture seule (rien n'est jamais sauvegardé depuis cet objet)."""
        return TrackerEdit(self._load())

    @contextmanager
    def edit(self, dry_run: bool = False, migrating: bool = False) -> Iterator[TrackerEdit]:
        """Ouvre le classeur pour écriture ; sauvegarde + contrôle d'intégrité à la sortie du bloc.

        Si le bloc lève une exception, rien n'est écrit. `migrating` : seule la migration des listes peut écrire
        un classeur qui contient encore des listes x14 (elle les recrée avant de sauvegarder).
        """
        self.check_not_open()
        wb = self._load()
        before = take_snapshot(wb)
        validations_before = validation_set(self.path)
        session = TrackerEdit(wb)
        yield session
        if dry_run or not session.changed:
            return
        problems = self.preservation_problems()
        if migrating:
            problems = [p for p in problems if not p.startswith("Excel a enregistré des listes")]
        if problems:
            raise TrackerError("Écriture refusée, rien n'a été écrit : " + " ; ".join(problems))
        self.check_not_open()
        backup = self.backup()
        try:
            wb.save(self.path)
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                after = take_snapshot(load_workbook(self.path))
            validations_before = {(s, k, session.list_extensions.get(f, f), r) for s, k, f, r in validations_before}
            lost = missing_validations(validations_before, validation_set(self.path))
            if read_extensions(self.path)[0]:
                lost.append("des listes déroulantes sont restées au format x14 après sauvegarde")
        except Exception as exc:
            shutil.copy2(backup, self.path)
            raise TrackerError(f"Échec de la sauvegarde ({exc}) : tracker restauré depuis {backup.name}.") from exc
        problems = compare_snapshots(before, after, session.new_rows, session.replaced, session.authorized) + lost
        if problems:
            shutil.copy2(backup, self.path)
            detail = "\n  - ".join(problems[:20])
            raise IntegrityError(
                f"Intégrité violée ({len(problems)} écart(s) : cellules MANUEL/FORMULE ou listes déroulantes) : "
                f"tracker restauré depuis {backup.name}.\n  - {detail}"
            )
