"""Zones de recherche hors Île-de-France (demande de Yanis, 25/12/2026) : reste de la France, Luxembourg, Bruxelles,
Genève, Dubaï, Riyad, Casablanca. L'Île-de-France reste jugée par normalize.idf_place, toujours en premier.

zone(lieu)            -> (zone, libellé affiché) ou None, pour un champ « lieu » (« Lyon, Auvergne-Rhône-Alpes, France »)
zone(titre, strict=True) -> même chose dans un intitulé : seulement des noms sans autre sens (« Nice », « Tours » exclus)
"""

from __future__ import annotations

import re

from .discover import norm as _norm

FRANCE, LUXEMBOURG, BRUXELLES = "France", "Luxembourg", "Bruxelles"
GENEVE, DUBAI, RIYAD, CASABLANCA = "Genève", "Dubaï", "Riyad", "Casablanca"
ZONES = (LUXEMBOURG, BRUXELLES, GENEVE, DUBAI, RIYAD, CASABLANCA, FRANCE)


def norm(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _norm(text or "")).strip()


# villes : nom et proche banlieue d'affaires
VILLES = {
    LUXEMBOURG: r"luxembourg|luxemburg|luxembourg city|kirchberg|esch sur alzette|strassen|bertrange|howald|leudelange"
                r"|munsbach|contern|senningerberg|findel|betzdorf|capellen|gasperich",
    BRUXELLES: r"bruxelles|brussels?|brussel|ixelles|elsene|anderlecht|diegem|zaventem|machelen|watermael\w*|woluwe\w*"
               r"|etterbeek|evere|uccle|auderghem|schaerbeek",
    GENEVE: r"geneve|geneva|genf|ginevra|carouge|meyrin|vernier|lancy|petit lancy|grand lancy|plan les ouates"
            r"|grand saconnex|le grand saconnex|cologny|versoix|satigny",
    DUBAI: r"dubai|dubay|difc",
    RIYAD: r"riyadh|riyad|riad|ryad|diriyah|ar riyad",
    CASABLANCA: r"casablanca|casa nearshore|casanearshore|sidi maarouf",
}
# pays écrit seul, sans ville : gardé, ville à vérifier
PAYS = {
    LUXEMBOURG: r"luxembourg|luxemburg|lux|lu", BRUXELLES: r"belgium|belgique|belgie|bel|be",
    GENEVE: r"switzerland|suisse|schweiz|che|ch",
    DUBAI: r"united arab emirates|emirats arabes unis|uae|are|ae",
    RIYAD: r"saudi arabia|arabie saoudite|kingdom of saudi arabia|ksa|sau|sa", CASABLANCA: r"morocco|maroc|mar|ma",
}
# homonymes américains : « Geneva, Illinois », « Brussels, Wisconsin »
AILLEURS = re.compile(r"\b(?:united states|usa|us|illinois|new york|ny|il|ohio|wisconsin|wi|nebraska|canada|ontario)\b")

REGIONS_FR = (r"auvergne rhone alpes|rhone alpes|hauts de france|nord pas de calais|provence alpes cote d azur|paca"
              r"|nouvelle aquitaine|occitanie|grand est|pays de la loire|bretagne|normandie|bourgogne franche comte"
              r"|centre val de loire|corse|alsace|lorraine|rhone|gironde|haute garonne|loire atlantique|bouches du rhone"
              r"|alpes maritimes|isere|bas rhin|herault|ille et vilaine")
# grandes villes et pôles d'emploi, sans homonyme gênant dans un intitulé
VILLES_FR = (r"lyon|villeurbanne|lyon \d+\w*|marseille|toulouse|blagnac|bordeaux|merignac|pessac|nantes|saint herblain"
             r"|lille|villeneuve d ascq|marcq en baroeul|roubaix|tourcoing|(?<!sainte )(?<!saint )croix(?! en)|euralille|strasbourg|schiltigheim|rennes"
             r"|cesson sevigne|montpellier|grenoble|meylan|sophia antipolis|valbonne|biot|cannes|antibes|monaco"
             r"|aix en provence|vitrolles|marignane|toulon|clermont ferrand|dijon|rouen|le havre|caen|reims|metz|nancy"
             r"|mulhouse|besancon|belfort|annecy|chambery|saint etienne|angers|le mans|la rochelle|niort|poitiers"
             r"|limoges|perpignan|nimes|avignon|pau|bayonne|biarritz|anglet|amiens|dunkerque|calais|compiegne|chartres"
             r"|troyes|lorient|quimper|vannes|saint nazaire|saint malo|la roche sur yon|cholet|laval|ecully|dardilly"
             r"|saint priest|venissieux|limonest|bron|colomiers|labege|coquelles|wasquehal|lezennes|gerland|part dieu")
# mêmes villes, mais nom ambigu dans un intitulé (anglais, noms communs) : champ « lieu » seulement
VILLES_FR_LIEU = r"nice|tours|orleans|brest|valence|albi|castres|ales|sete|dole|colmar|epinal|bourges|blois|le creusot|gap"
PAYS_FR = re.compile(r"\b(?:france|fra|fr|fr \d+)\b")

RX = {z: re.compile(rf"\b(?:{v})\b") for z, v in VILLES.items()}
RX_PAYS = {z: re.compile(rf"(?:{v})(?: (?:{v}))*") for z, v in PAYS.items()}
RX_FR = re.compile(rf"\b(?:{VILLES_FR})\b")
RX_FR_LIEU = re.compile(rf"\b(?:{VILLES_FR}|{VILLES_FR_LIEU}|{REGIONS_FR})\b")
VAGUE_FR = re.compile(r"\b(?:france|fra|fr|metropolitaine|remote|teletravail|hybride|hybrid|europe|emea|multiple|plusieurs"
                      r"|toute la|national|sites?|villes?|several|locations?|lieux|\d+)\b")
# « Luxembourg » est aussi une province belge et un quartier de Bruxelles : la Belgique l'emporte si elle est nommée
BELGE = re.compile(r"\b(?:belgi\w*|arlon|libramont|bastogne)\b")
SUISSE = re.compile(r"\b(?:switzerland|suisse|schweiz|swiss)\b")

NATIONAUX = re.compile(
    r"\b(?:saudi|ksa|uae|emirati|gcc|qatari|omani|kuwaiti|bahraini)s? (?:nationals?|citizens?|only)\b|\bsaudi[sz]ation\b"
    r"|\bemirati[sz]ation\b|\bemiratis?\b|\bruwwad\b|\btamheer\b|\basas\b|\bnationals only\b|\bressortissants? saoudiens?\b")


def _joli(text: str) -> str:
    return " ".join(w if w in ("en", "sur", "la", "le", "d", "de", "les") and i else w.capitalize()
                    for i, w in enumerate(text.split()))


def zone(text: str | None, strict: bool = False) -> tuple[str, str] | None:
    t = norm(text)
    if not t:
        return None
    if strict:
        for z in (BRUXELLES, LUXEMBOURG, GENEVE, DUBAI, RIYAD, CASABLANCA):
            if RX[z].search(t):
                return z, z
        m = RX_FR.search(t)
        return (FRANCE, f"{_joli(m.group(0))} (France)") if m else None
    france = bool(PAYS_FR.search(t)) and not SUISSE.search(t)
    if not france:
        for z in (BRUXELLES, LUXEMBOURG, GENEVE, DUBAI, RIYAD, CASABLANCA):
            if RX[z].search(t) and not AILLEURS.search(t) and not (z == LUXEMBOURG and BELGE.search(t)):
                return z, z
        for z, rx in RX_PAYS.items():
            if rx.fullmatch(t):
                return z, f"{z} (à vérifier)"
    if SUISSE.search(t) or BELGE.search(t) or AILLEURS.search(t):
        return None
    m = RX_FR_LIEU.search(t)
    if m:
        return FRANCE, f"{_joli(m.group(0))} (France)"
    if france:  # commune absente de la liste, mais le pays est écrit (« Coquelles, 62231, France »)
        reste = " ".join(VAGUE_FR.sub(" ", t).split())
        if reste:
            return FRANCE, f"{_joli(' '.join(reste.split()[:3]))} (France)"
    return None


def reserve_aux_nationaux(title: str | None) -> bool:
    """Programmes du Golfe réservés aux ressortissants (Saudi National, Ruwwad, Asas, Tamheer…)."""
    return bool(NATIONAUX.search(norm(title)))
