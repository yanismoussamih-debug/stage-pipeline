"""`discover` (SPEC §2.4) : page carrière depuis le site officiel, puis détection de l'ATS par signatures
(HTML statique d'abord, Playwright en repli : DOM rendu + requêtes réseau).

Sortie par cabinet : Site carrière, ATS, Identifiant ATS, Mode de recrutement, (Positionnement), confiance + raisons.
"""

from __future__ import annotations

import json
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlsplit

import yaml
from selectolax.parser import HTMLParser

from .fetch import Browser, Fetcher, Page, absolute, domain_key, host_of
from .models import Firm

API_ATS = ("workday", "smartrecruiters", "greenhouse", "lever", "teamtailor", "recruitee", "ashby")
MAX_STATIC_PAGES = 9
MAX_RENDERS = 4


# --- Normalisation ------------------------------------------------------------------------------------------------
def norm(text: str) -> str:
    """Minuscules, sans accents, espaces simples."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", text.lower()).strip()


def compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", norm(text))


NAME_STOPWORDS = {
    "consulting", "consultants", "partners", "partner", "group", "groupe", "strategy", "strategie", "company",
    "and", "the", "management", "business", "associates", "conseil", "advisory", "france", "paris", "monitor",
    "international", "value", "corporate", "little", "arthur",
}


NUMBER_WORDS = {"one": "1", "un": "1", "two": "2", "deux": "2", "three": "3", "trois": "3", "four": "4",
                "quatre": "4", "five": "5", "cinq": "5", "six": "6", "seven": "7", "sept": "7", "eight": "8",
                "huit": "8", "nine": "9", "neuf": "9", "ten": "10", "dix": "10"}


def name_keys(firm: Firm) -> set[str]:
    """Fragments distinctifs du nom et des alias (« bcg », « wyman », « kucher », « 8advisory »…)."""
    keys: set[str] = set()
    names = list(firm.all_names)
    for name in firm.all_names:  # « Eight Advisory » s'écrit aussi « 8advisory » dans les URL
        words = re.split(r"(\W+)", re.sub(r"\(.*?\)", " ", norm(name)))
        if any(w in NUMBER_WORDS for w in words):
            names.append("".join(NUMBER_WORDS.get(w, w) for w in words))
    for name in names:
        name_wo_paren = re.sub(r"\(.*?\)", " ", name)
        for part in (name, name_wo_paren):
            c = compact(part)
            if len(c) >= 3:
                keys.add(c)
        for token in re.split(r"[^a-z0-9]+", norm(name)):
            if len(token) >= 3 and token not in NAME_STOPWORDS:
                keys.add(token)
        for inside in re.findall(r"\((.*?)\)", name):
            c = compact(inside)
            if len(c) >= 2 and norm(inside) not in NAME_STOPWORDS:
                keys.add(c)
    return keys


def matches_name(text: str, firm: Firm) -> bool:
    c = compact(text)
    return any(key in c for key in name_keys(firm))


# --- Signatures d'ATS ---------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Signature:
    ats: str
    vendor: str
    ident: str | None
    url: str
    via: str  # "lien" (href/src/iframe du HTML), "réseau" (requête vue par le navigateur), "texte" (HTML brut)
    page: str  # page sur laquelle la signature a été vue

    @property
    def board_url(self) -> str | None:
        """URL publique de la liste d'offres quand elle se déduit de l'identifiant."""
        if not self.ident:
            return None
        return {
            "greenhouse": f"https://job-boards.greenhouse.io/{self.ident}",
            "lever": f"https://jobs.lever.co/{self.ident}",
            "smartrecruiters": f"https://careers.smartrecruiters.com/{self.ident}",
            "ashby": f"https://jobs.ashbyhq.com/{self.ident}",
            "recruitee": f"https://{self.ident}",
            "teamtailor": f"https://{self.ident}/jobs",
            "workday": f"https://{self.ident}",
            "wttj": f"https://www.welcometothejungle.com/fr/companies/{self.ident}/jobs"
            if not self.ident.startswith("welcomekit:")
            else None,
        }.get(self.ats)


Rule = tuple[str, str, re.Pattern[str], Callable[[re.Match[str]], str | None] | None]


def _r(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


SUBDOMAIN_NOISE = {"www", "app", "api", "career", "careers", "scripts", "assets", "cdn", "static", "support", "help", "tt", "us", "eu",
                   "careers-analytics", "cdn-cgi", "embed", "widget", "widgets"}

SIGNATURE_RULES: list[Rule] = [
    ("workday", "Workday", _r(r"https?://([a-z0-9-]+\.wd\d+\.myworkdayjobs\.com)/wday/cxs/[a-z0-9_-]+/([a-z0-9_-]+)"),
     lambda m: f"{m[1].lower()}/{m[2]}"),
    ("workday", "Workday", _r(r"https?://([a-z0-9-]+\.wd\d+\.myworkdayjobs\.com)/(?:[a-z]{2}-[a-z]{2}/)?([a-z0-9_-]+)"),
     lambda m: None if m[2].lower() in {"wday", "en-us", "fr-fr"} else f"{m[1].lower()}/{m[2]}"),
    ("workday", "Workday", _r(r"https?://(wd\d+\.myworkdaysite\.com)/(?:[a-z]{2}-[a-z]{2}/)?recruiting/([a-z0-9_-]+)/([a-z0-9_-]+)"),
     lambda m: f"{m[1].lower()}/recruiting/{m[2]}/{m[3]}"),
    ("workday", "Workday", _r(r"myworkday(?:jobs|site)\.com"), None),
    ("smartrecruiters", "SmartRecruiters", _r(r"(?:jobs|careers)\.smartrecruiters\.com/([a-z0-9_-]+)"),
     lambda m: None if m[1].lower() in {"oneclick-ui", "sr-jobs", "static", "cdn-cgi", "api"} else m[1]),
    ("smartrecruiters", "SmartRecruiters", _r(r"api\.smartrecruiters\.com/v1/companies/([a-z0-9_-]+)"), lambda m: m[1]),
    ("smartrecruiters", "SmartRecruiters", _r(r"smartrecruiters\.com"), None),
    ("greenhouse", "Greenhouse", _r(r"boards-api(?:\.eu)?\.greenhouse\.io/v1/boards/([a-z0-9_-]+)"), lambda m: m[1].lower()),
    ("greenhouse", "Greenhouse", _r(r"greenhouse\.io/embed/job_board(?:/js)?\?for=([a-z0-9_-]+)"), lambda m: m[1].lower()),
    ("greenhouse", "Greenhouse", _r(r"(?:job-)?boards(?:\.eu)?\.greenhouse\.io/([a-z0-9_-]+)"),
     lambda m: None if m[1].lower() in {"embed", "v1"} else m[1].lower()),
    ("greenhouse", "Greenhouse", _r(r"\bgreenhouse\.io"), None),
    ("lever", "Lever", _r(r"(?:jobs|api)(?:\.eu)?\.lever\.co/(?:v0/postings/)?([a-z0-9_.-]+)"),
     lambda m: None if m[1].lower() in {"v0", "v1"} else m[1].lower()),
    ("teamtailor", "Teamtailor", _r(r"https?://([a-z0-9-]+)\.teamtailor\.com"),
     lambda m: None if m[1].lower() in SUBDOMAIN_NOISE else f"{m[1].lower()}.teamtailor.com"),
    ("teamtailor", "Teamtailor", _r(r"teamtailor(?:-cdn)?\.com"), None),
    ("recruitee", "Recruitee", _r(r"https?://([a-z0-9-]+)\.recruitee\.com"),
     lambda m: None if m[1].lower() in SUBDOMAIN_NOISE else f"{m[1].lower()}.recruitee.com"),
    ("ashby", "Ashby", _r(r"(?:jobs\.ashbyhq\.com|api\.ashbyhq\.com/posting-api/job-board)/([a-z0-9_.-]+)"), lambda m: m[1]),
    ("wttj", "Welcome to the Jungle", _r(r"welcometothejungle\.com/(?:fr|en|es|cs|sk)/companies(?:-v1)?/([a-z0-9-]+)"),
     lambda m: m[1].lower()),
    ("wttj", "Welcome to the Jungle", _r(r"welcomekit\.co/[^\s\"'<>]*organization_reference=([a-z0-9]+)"),
     lambda m: f"welcomekit:{m[1]}"),
    # ATS sans adapter dédié -> generic (identifiant = éditeur[:id], utile pour la phase 2)
    ("generic", "SuccessFactors", _r(r"(?:career\d*|jobs\d*)\.(?:sap)?successfactors\.(?:com|eu)[^\s\"'<>]*?company=([a-z0-9_-]+)"),
     lambda m: f"successfactors:{m[1]}"),
    ("generic", "SuccessFactors", _r(r"successfactors\.(?:com|eu)|sapsf\.(?:com|eu)|rmkcdn\.successfactors"), lambda m: "successfactors"),
    ("generic", "Taleo", _r(r"([a-z0-9-]+)\.taleo\.net"), lambda m: f"taleo:{m[1].lower()}"),
    ("generic", "Avature", _r(r"([a-z0-9-]+)\.avature\.net"), lambda m: f"avature:{m[1].lower()}"),
    ("generic", "Phenom", _r(r"phenompeople\.com|cdn\.phenom|phenom-feeds"), lambda m: "phenom"),
    ("generic", "iCIMS", _r(r"([a-z0-9-]+)\.icims\.com"), lambda m: f"icims:{m[1].lower()}"),
    ("generic", "Workable", _r(r"apply\.workable\.com/([a-z0-9-]+)"),
     lambda m: None if m[1].lower() in {"api", "static"} else f"workable:{m[1].lower()}"),
    ("generic", "Personio", _r(r"([a-z0-9-]+)\.jobs\.personio\.(?:de|com)"), lambda m: f"personio:{m[1].lower()}"),
    ("generic", "DigitalRecruiters", _r(r"([a-z0-9-]+)\.digitalrecruiters\.com"), lambda m: f"digitalrecruiters:{m[1].lower()}"),
    ("generic", "Talentsoft / Cegid", _r(r"([a-z0-9-]+)\.talent-soft\.com"), lambda m: f"talentsoft:{m[1].lower()}"),
    ("generic", "Taleez", _r(r"taleez\.com/careers/([a-z0-9-]+)"), lambda m: f"taleez:{m[1].lower()}"),
    ("generic", "Flatchr", _r(r"flatchr\.io"), lambda m: "flatchr"),
    ("generic", "TalentLink", _r(r"([a-z0-9-]+)\.recruitmentplatform\.com"), lambda m: f"talentlink:{m[1].lower()}"),
    ("generic", "Oracle HCM", _r(r"([a-z0-9-]+\.fa\.[a-z0-9-]+\.oraclecloud\.com)/hcmUI/CandidateExperience"),
     lambda m: f"oracle:{m[1].lower()}"),
    ("generic", "Jobvite", _r(r"jobs\.jobvite\.com/([a-z0-9-]+)"), lambda m: f"jobvite:{m[1].lower()}"),
    ("generic", "Cornerstone", _r(r"([a-z0-9-]+)\.csod\.com"),
     lambda m: None if m[1].lower() in SUBDOMAIN_NOISE else f"cornerstone:{m[1].lower()}"),
    ("generic", "Yello", _r(r"([a-z0-9-]+)\.(?:yello\.co|recsolu\.com)"),
     lambda m: None if m[1].lower() in SUBDOMAIN_NOISE else f"yello:{m[1].lower()}"),
    ("generic", "Breezy", _r(r"([a-z0-9-]+)\.breezy\.hr"), lambda m: f"breezy:{m[1].lower()}"),
    ("generic", "Eightfold", _r(r"([a-z0-9-]+)\.eightfold\.ai"), lambda m: f"eightfold:{m[1].lower()}"),
    ("generic", "Radancy", _r(r"talentbrew\.com|radancy\.(?:com|net)"), lambda m: "radancy"),
    ("generic", "Beetween", _r(r"beetween\.(?:com|fr)"), lambda m: "beetween"),
    ("generic", "JobAffinity", _r(r"jobaffinity\.fr"), lambda m: "jobaffinity"),
    ("generic", "Zoho Recruit", _r(r"zohorecruit\.(?:com|eu)"), lambda m: "zohorecruit"),
    ("generic", "Oleeo", _r(r"([a-z0-9-]+)\.tal\.net"), lambda m: f"oleeo:{m[1].lower()}"),
    ("generic", "Factorial", _r(r"([a-z0-9-]+)\.factorial\.(?:fr|co)"),
     lambda m: None if m[1].lower() in SUBDOMAIN_NOISE else f"factorial:{m[1].lower()}"),
    ("generic", "Eploy", _r(r"https?://([a-z0-9.-]+)/vacancies/vacancy-search-results\.aspx"), lambda m: f"eploy:{m[1].lower()}"),
    ("generic", "BC Direct", _r(r"app\.bc\.direct/recruitment/career/([a-f0-9]{12,})"), lambda m: f"bcdirect:{m[1]}"),
]


def find_signatures(texts: list[str], page: str, via: str) -> list[Signature]:
    out: list[Signature] = []
    seen: set[tuple[str, str | None]] = set()
    for text in texts:
        text = unquote(text) if via != "texte" else text
        for ats, vendor, pattern, build in SIGNATURE_RULES:
            for m in pattern.finditer(text):
                ident = build(m) if build else None
                if ats == "generic" and ident is None:
                    continue  # bruit (sous-domaine technique)
                key = (ats, ident)
                if key in seen:
                    continue
                seen.add(key)
                out.append(Signature(ats, vendor, ident, text if via != "texte" else page, via, page))
    return out


# --- Analyse d'une page -------------------------------------------------------------------------------------------
CAREER_TEXT = re.compile(
    r"carri[eè]res?|careers?|rejoign|rejoindre|join (?:us|our|the)|join$|nous rejoindre|recrutement|recruit|"
    r"^jobs?$|job (?:offers?|openings?)|open positions|offres d.emploi|emplois?|work with us|"
    r"travailler (?:chez|avec)|talents?$|work at|working at|life at|vie chez",
    re.IGNORECASE,
)
CAREER_HREF = re.compile(
    r"carriere|career|rejoign|rejoindre|join-?us|joinus|join-our|nous-rejoindre|recrutement|recruit|/jobs?\b|"
    r"emploi|work-with-us|travailler|talents?\b",
    re.IGNORECASE,
)
CAREER_EXACT = re.compile(
    r"^(?:careers?|carrieres?|join us|nous rejoindre|rejoignez[- ]nous|recrutement|jobs|emplois?|talents?)$"
)
# lien qui mène directement à la liste d'offres (bonus dans le choix de la page carrière)
LISTING_HINT = re.compile(
    r"job openings?|open positions|offres|nos offres d|all jobs|search jobs|find (?:a|your) (?:job|role)|"
    r"postuler|apply|/jobs?/?$|/job-search|/offres",
    re.IGNORECASE,
)
CAREER_HOST = re.compile(r"^(?:careers?|jobs?|carrieres?|recrutement|talents?|join|emplois?|recruiting)\.", re.IGNORECASE)
NOISE_HREF = re.compile(
    r"/blog|/news|/actualit|/article|/insights?/|/press|/media|/podcast|/event|/publication|/webinar|/case-stud|"
    r"/industr|/secteur|/sector|/expertise|/services?/|/solutions?/|/missions?/|/offres-de-service|/our-work|/capabilit|"
    r"/cookie|/privacy|/legal|/mentions|/politique|\.pdf$|\.jpe?g$|\.png$|/search\?|/sitemap",
    re.IGNORECASE,
)
SOCIAL_HOSTS = ("linkedin.com", "facebook.com", "twitter.com", "x.com", "instagram.com", "youtube.com", "tiktok.com",
                "glassdoor.", "indeed.", "jobteaser.com", "medium.com", "vimeo.com", "spotify.com", "apple.com",
                "google.com", "goo.gl", "bit.ly")
LISTING_TEXT = re.compile(
    r"\boffres?\b|\bjobs?\b|\bpostes?\b|\bpositions?\b|\bopenings?\b|\bvacanc|\bopportunit|\broles?\b|"
    r"job search|search (?:for )?(?:jobs?|roles?|offers?)|rechercher? (?:une |des )?offres?|find (?:a|your) (?:role|job)|"
    r"voir les|all jobs|\bapply\b|postuler|candidat|\bstages?\b|stagiaires?|\bintern(?:s|ships?)?\b|\bstudents?\b|"
    r"[eé]tudiants?|jeunes dipl|graduates?|\bcampus\b|universit|entry.level|\bjuniors?\b|annonces",
    re.IGNORECASE,
)
LISTING_HREF = re.compile(
    r"offre|jobs?\b|postes|positions|openings|vacanc|opportunit|roles\b|(?:^|[/_-])search\b|search-?jobs|recherche-d-?offres|"
    r"apply|postuler|candidat|\bstages?\b|intern(?:s|ships?)?\b|student|etudiant|graduate|campus|universit|junior|"
    r"entry|annonces",
    re.IGNORECASE,
)
JOB_HREF = re.compile(
    r"/(?:jobs?|offres?|offers?|positions?|postings?|job_postings?|vacanc\w*|emplois?|careers?|carrieres?|job-offer|annonce)s?/"
    r"[^/?#]{6,}|/job/|/jobs/\d+/|jobs\.lever\.co/[^/]+/[0-9a-f-]{20,}|greenhouse\.io/[^/]+/jobs/\d+|smartrecruiters\.com/[^/]+/\d+|"
    r"myworkdayjobs\.com/.+/job/|/companies/[^/]+/jobs/[^/?#]+",
    re.IGNORECASE,
)
# bouton d'une carte d'offre (« Je suis intéressé(e) », « Postuler », « View job »…)
JOB_CTA = re.compile(
    r"postule[rz]?|je postule|apply|je suis int[eé]ress|voir l.offre|view (?:job|role|position)|d[ée]tails? de l.offre|"
    r"job details|en savoir plus|learn more|read more",
    re.IGNORECASE,
)
# texte de lien qui n'est QU'un bouton (« Postulez ici », « Apply now », « En savoir plus ») : pas un intitulé
CTA_ONLY = re.compile(
    r"^\W*(?:postule[rz]?|je postule|candidate[rz]?|je candidate|apply|voir l.offre|voir le poste|view (?:job|role)|"
    r"en savoir plus|learn more|read more|d[ée]couvrir|je suis int[eé]ress[eé]\(?e?\)?)"
    r"(?:\s+(?:ici|maintenant|now|here|today))?\W*$", re.IGNORECASE)
JOB_TEXT = re.compile(
    r"consultant|stagiaire|\bstage\b|intern|analyst|analyste|associate|manager|\b[hf]/[hf]\b|\bm/f\b|\bcdi\b|junior|"
    r"senior|chef de projet|directeur|director|business|charg[eé]|assistant|engineer|ing[eé]nieur|développeur|data",
    re.IGNORECASE,
)
SPONTANEOUS = re.compile(
    r"candidatures? spontan|spontaneous applications?|open applications?|unsolicited applications?|"
    r"candidature libre|envoy\w* (?:nous )?(?:votre|ton) cv|send (?:us )?(?:a|your) (?:cv|resume)|"
    r"postuler spontan|apply spontaneously|general application|please attach|upload (?:your )?(?:cv|resume)|"
    r"joi(?:ndre|gnez) (?:votre|ton) cv|d[ée]pose[rz]? (?:votre|ton) cv",
    re.IGNORECASE,
)
SPONTANEOUS_MAIL = re.compile(
    r"mailto:[^\"'>]*(?:recrut|recruit|career|jobs?@|rh@|hr@|talent|join|candidat)", re.IGNORECASE
)
# intitulé d'offre affiché sur la page (offres sans lien individuel, ex. cartes dépliables)
GENDER_MARK = re.compile(
    r"\(\s*[hfmw]\s*/\s*[hfmw](?:\s*/\s*[dx])?\s*\)|\b(?:h/f|f/h|m/f|f/m|m/w/d|w/m/d|h/f/x)\b", re.IGNORECASE
)


@dataclass
class Link:
    url: str
    text: str


@dataclass
class PageInfo:
    url: str
    final_url: str
    ok: bool
    how: str  # "statique" ou "navigateur"
    status: str
    title: str = ""
    description: str = ""
    links: list[Link] = field(default_factory=list)
    signatures: list[Signature] = field(default_factory=list)
    job_links: set[str] = field(default_factory=set)
    job_titles: set[str] = field(default_factory=set)
    spontaneous: bool = False
    text_len: int = 0
    sample: str = ""  # début du texte visible (vérification du nom du cabinet)


def analyse(page: Page) -> PageInfo:
    info = PageInfo(page.url, page.final_url, page.ok, "navigateur" if page.rendered else "statique", page.describe())
    if not page.text:
        return info
    tree = HTMLParser(page.text)
    title = tree.css_first("title")
    info.title = title.text(strip=True) if title else ""
    for meta in tree.css("meta"):
        name = (meta.attributes.get("name") or meta.attributes.get("property") or "").lower()
        if name in ("description", "og:description") and not info.description:
            info.description = (meta.attributes.get("content") or "").strip()
    attr_urls: list[str] = []
    for node in tree.css("a[href], area[href]"):
        url = absolute(page.final_url, node.attributes.get("href") or "")
        if url:
            text = re.sub(r"\s+", " ", node.text(separator=" ", strip=True) or node.attributes.get("aria-label")
                          or node.attributes.get("title") or "").strip()
            info.links.append(Link(url, text[:200]))
            attr_urls.append(url)
            if JOB_HREF.search(url) and (6 <= len(text) <= 180 and JOB_TEXT.search(text) or JOB_CTA.search(text)):
                info.job_links.add(url.split("#")[0])
    for node in tree.css("iframe[src], script[src], form[action], link[href]"):
        raw = node.attributes.get("src") or node.attributes.get("action") or node.attributes.get("href") or ""
        url = absolute(page.final_url, raw)
        if url:
            attr_urls.append(url)
    for node in tree.css("h1, h2, h3, h4, h5, strong, a, button, [class*=job], [class*=offer], [class*=offre]"):
        text = re.sub(r"\s+", " ", node.text(deep=True, strip=True) or "")
        if 8 <= len(text) <= 120 and GENDER_MARK.search(text):
            info.job_titles.add(text)
    body = tree.body.text(separator=" ", strip=True) if tree.body else ""
    info.text_len = len(body)
    info.sample = body[:5000]
    has_upload = tree.css_first('input[type="file"]') is not None and not info.job_titles
    info.spontaneous = bool(SPONTANEOUS.search(body) or SPONTANEOUS_MAIL.search(page.text) or has_upload)
    info.signatures = find_signatures(attr_urls, page.final_url, "lien")
    info.signatures += find_signatures(page.requests, page.final_url, "réseau")
    known = {(s.ats, s.ident) for s in info.signatures}
    info.signatures += [s for s in find_signatures([page.text], page.final_url, "texte") if (s.ats, s.ident) not in known]
    return info


def is_social(url: str) -> bool:
    host = host_of(url)
    return any(host == h or host.endswith("." + h) or h in host for h in SOCIAL_HOSTS)


def career_score(link: Link, site_url: str) -> float:
    if is_social(link.url) or NOISE_HREF.search(urlsplit(link.url).path):
        return 0
    parts = urlsplit(link.url)
    score = 0.0
    if CAREER_TEXT.search(link.text.strip()) and len(link.text) <= 60:
        score += 3
    if CAREER_HREF.search(parts.path) or CAREER_HOST.search(parts.hostname or ""):
        score += 3
    if CAREER_HOST.search(parts.hostname or ""):
        score += 1
    if find_signatures([link.url], "", "lien"):
        score += 3
    if score and LISTING_HINT.search(link.text + " " + parts.path):
        score += 1.5
    if score and domain_key(link.url) == domain_key(site_url):
        score += 1
    if score and re.search(r"/fr(?:[-_/]|$)", parts.path):
        score += 0.5
    if score and CAREER_EXACT.match(norm(link.text)):
        score += 1  # « Careers », « Nous rejoindre »… plutôt que « Recruiting events »
    if score:
        depth = len([seg for seg in parts.path.split("/") if seg and not re.fullmatch(r"[a-z]{2}(?:[-_][a-z]{2})?", seg)])
        score -= 0.25 * max(depth - 1, 0)
    return score


def listing_score(link: Link, page_url: str) -> float:
    if is_social(link.url) or NOISE_HREF.search(urlsplit(link.url).path):
        return 0
    score = 0.0
    if LISTING_TEXT.search(link.text) and len(link.text) <= 80:
        score += 2
    if LISTING_HREF.search(urlsplit(link.url).path + "?" + urlsplit(link.url).query):
        score += 2
    sigs = find_signatures([link.url], "", "lien")
    if any(s.ident for s in sigs):
        score += 4
    if score and CAREER_HOST.search(host_of(link.url)):
        score += 1  # sous-domaine carrière (careers.…, jobs.…)
    if JOB_HREF.search(link.url) and not LISTING_TEXT.search(link.text):
        score -= 1  # une offre isolée : on préfère la liste
    if link.url.rstrip("/") == page_url.rstrip("/"):
        return 0
    return score


# --- Vérification des boards d'ATS (endpoints publics, SPEC §3.1) -------------------------------------------------
@dataclass
class BoardCheck:
    exists: bool | None  # None = pas vérifiable (robots.txt, blocage, ATS sans endpoint)
    count: int | None = None
    note: str = ""

    def describe(self) -> str:
        if self.exists is None:
            return f"board non vérifié{' (' + self.note + ')' if self.note else ''}"
        if not self.exists:
            return "board introuvable (404)"
        return f"board vérifié : {self.count} offre(s) en ligne" + (f" ; {self.note}" if self.note else "")


def _json(page: Page) -> object | None:
    try:
        return json.loads(page.text)
    except (ValueError, TypeError):
        return None


def check_board(fetcher: Fetcher, sig: Signature) -> BoardCheck:
    ats, ident = sig.ats, sig.ident or ""
    if ats == "greenhouse":
        page = fetcher.get(f"https://boards-api.greenhouse.io/v1/boards/{ident}/jobs")
        data = _json(page)
        count = len(data.get("jobs", [])) if isinstance(data, dict) else None
    elif ats == "lever":
        page = fetcher.get(f"https://api.lever.co/v0/postings/{ident}?mode=json")
        data = _json(page)
        count = len(data) if isinstance(data, list) else None
    elif ats == "recruitee":
        page = fetcher.get(f"https://{ident}/api/offers/")
        data = _json(page)
        count = len(data.get("offers", [])) if isinstance(data, dict) else None
    elif ats == "ashby":
        page = fetcher.get(f"https://api.ashbyhq.com/posting-api/job-board/{ident}")
        data = _json(page)
        count = len(data.get("jobs", [])) if isinstance(data, dict) else None
    elif ats == "smartrecruiters":
        # api.smartrecruiters.com interdit les robots (robots.txt) : on lit la page publique jobs.smartrecruiters.com
        page = fetcher.get(f"https://jobs.smartrecruiters.com/{ident}")
        count = len(set(re.findall(rf"jobs\.smartrecruiters\.com/{re.escape(ident)}/(\d+)", page.text))) if page.ok else None
        if page.ok and not count and "no open positions" not in page.text.lower():
            count = None if ident.lower() not in page.text.lower() else 0
    elif ats == "teamtailor":
        page = fetcher.get(f"https://{ident}/jobs")
        count = len(set(re.findall(r"/jobs/(\d+)", page.text))) if page.ok else None
    elif ats == "workday" and "/recruiting/" not in ident:
        host, _, site = ident.partition("/")
        tenant = host.split(".")[0]
        page = fetcher.post_json(
            f"https://{host}/wday/cxs/{tenant}/{site}/jobs",
            {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""},
        )
        data = _json(page)
        count = data.get("total") if isinstance(data, dict) else None
        if count is not None and not fetcher.allowed(f"https://{host}/{site}/"):
            return BoardCheck(True, count, f"robots.txt de {host} interdit /{site}/ : mode de collecte à valider en phase 2")
    else:
        return BoardCheck(None, note="pas d'endpoint public" if ats not in ("wttj", "generic") else "")
    if page.status in (404, 410):
        return BoardCheck(False)
    if count is None:
        return BoardCheck(None, note=page.describe())
    return BoardCheck(True, count)


# --- Résultat par cabinet -----------------------------------------------------------------------------------------
@dataclass
class Seed:
    site: str | None = None
    careers: str | None = None
    positionnement: str | None = None
    note: str | None = None
    tls_intermediaire: str | None = None  # certificat intermédiaire que le serveur n'envoie pas (ce domaine seulement)


@dataclass
class Finding:
    firm: Firm
    seed: Seed
    site_ok: bool = False
    site_final: str | None = None
    career_url: str | None = None
    career_how: str | None = None  # "lien", "config", "deviné"
    pages: list[PageInfo] = field(default_factory=list)
    used_browser: bool = False
    # décision
    site_carriere: str | None = None
    ats: str | None = None
    identifiant: str | None = None
    vendor: str | None = None
    mode: str | None = None
    positionnement: str | None = None
    confiance: str = "basse"
    raisons: list[str] = field(default_factory=list)
    autres: list[str] = field(default_factory=list)
    checks: dict[tuple[str, str], BoardCheck] = field(default_factory=dict)
    check: BoardCheck | None = None  # vérification du board retenu

    @property
    def signatures(self) -> list[Signature]:
        return [s for p in self.pages for s in p.signatures]

    @property
    def job_links(self) -> set[str]:
        return {u for p in self.pages for u in p.job_links}

    @property
    def job_titles(self) -> set[str]:
        return {t for p in self.pages if p.final_url != self.site_final for t in p.job_titles}

    @property
    def has_listing(self) -> bool:
        """Des offres sont visibles sur le site : ≥ 3 liens d'offres ou au moins un intitulé « (H/F) »."""
        return len(self.job_links) >= 3 or bool(self.job_titles)

    @property
    def spontaneous(self) -> bool:
        return any(p.spontaneous for p in self.pages if p.url != self.seed.site)

    @property
    def blocked_hosts(self) -> list[str]:
        return sorted({host_of(p.url) for p in self.pages if "bloqué" in p.status})

    @property
    def robots_hosts(self) -> list[str]:
        return sorted({host_of(p.url) for p in self.pages if "robots.txt" in p.status})

    @property
    def tls_hosts(self) -> list[str]:
        return sorted({host_of(p.url) for p in self.pages if "TLS" in p.status})

    @property
    def acces(self) -> str:
        """« bloqué » dès qu'un anti-robot a refusé une page du parcours (jamais contourné)."""
        parts = []
        if self.blocked_hosts:
            parts.append("bloqué (" + ", ".join(self.blocked_hosts) + ")")
        if self.tls_hosts:
            parts.append("certificat TLS refusé (" + ", ".join(self.tls_hosts) + ")")
        if self.robots_hosts:
            parts.append("robots.txt (" + ", ".join(self.robots_hosts) + ")")
        return " ; ".join(parts) or "ok"

    def visited(self, url: str, rendered: bool = False) -> bool:
        key = url.rstrip("/").split("#")[0]
        return any(
            key in (p.url.rstrip("/"), p.final_url.rstrip("/"))
            for p in self.pages
            if not rendered or p.how == "navigateur"
        )


GUESSED_PATHS = ["/carrieres", "/careers", "/fr/carrieres", "/en/careers", "/rejoignez-nous", "/nous-rejoindre",
                 "/join-us", "/recrutement", "/fr/rejoignez-nous", "/fr/recrutement"]


class Discoverer:
    def __init__(
        self,
        fetcher: Fetcher,
        browser: Browser | None,
        seeds: dict[str, Seed],
        log: Callable[[str], None],
        stale: set[str] | None = None,
    ):
        self.fetcher = fetcher
        self.browser = browser
        self.seeds = seeds
        self.log = log
        self.stale = stale or set()  # cabinets renommés : valeurs AUTO du tracker périmées, ignorées comme point de départ

    def seed_for(self, firm: Firm) -> Seed:
        """config/sites.yaml ne sert qu'à amorcer : entrée au nom du cabinet, sinon à l'un de ses alias."""
        for name in firm.all_names:
            if name in self.seeds:
                return self.seeds[name]
        return Seed()

    def tracker_start(self, firm: Firm) -> str | None:
        """Site carrière déjà présent dans le tracker : c'est la référence (une correction dans Excel prime)."""
        if firm.site_carriere and firm.name not in self.stale:
            return firm.site_carriere
        return None

    # -- récupération --
    def _visit(self, f: Finding, url: str, render: bool = False) -> PageInfo | None:
        if f.visited(url) and not render:
            return None
        page = self.browser.render(url) if render and self.browser else self.fetcher.get(url)
        info = analyse(page)
        f.pages.append(info)
        if render:
            f.used_browser = True
        return info

    def _career_candidates(self, f: Finding, info: PageInfo) -> list[str]:
        base = f.seed.site or info.final_url
        scored = sorted(
            ((career_score(l, base), l.url) for l in info.links), key=lambda x: -x[0]
        )
        seen, out = set(), []
        for score, url in scored:
            key = url.rstrip("/").split("#")[0]
            if score >= 3 and key not in seen:
                seen.add(key)
                out.append(url.split("#")[0])
        return out[:4]

    def _listing_candidates(self, f: Finding, rendered: bool = False) -> list[str]:
        """Liens vers une liste d'offres, toutes pages confondues, du plus au moins probable."""
        best: dict[str, float] = {}
        for info in f.pages:
            if not info.ok:
                continue
            for link in info.links:
                score = listing_score(link, info.final_url)
                key = link.url.split("#")[0]
                if score >= 4 and score > best.get(key, 0):
                    best[key] = score
        ranked = sorted(best.items(), key=lambda x: -x[1])
        out, paths = [], set()
        for url, _ in ranked:
            path = f"{host_of(url)}{urlsplit(url).path.rstrip('/')}"  # une seule variante par page (?locale=…)
            if path in paths or f.visited(url, rendered=rendered):
                continue
            paths.add(path)
            out.append(url)
        return out

    def explore_static(self, firm: Firm) -> Finding:
        seed = self.seed_for(firm)
        f = Finding(firm=firm, seed=seed)
        if not seed.site:
            f.raisons.append("site officiel absent de config/sites.yaml")
            return f
        home = self._visit(f, seed.site)
        if not home.ok and home.status == "HTTP 404":
            root = f"{urlsplit(seed.site).scheme}://{urlsplit(seed.site).netloc}/"
            home = self._visit(f, root) or home
        f.site_final = home.final_url
        f.site_ok = self._is_official(home, firm)
        linked = self._career_candidates(f, home) if home.ok else []
        start = self.tracker_start(firm)
        preferred = [u for u in (start, seed.careers) if u]
        candidates = list(dict.fromkeys(preferred + [c for c in linked if c.rstrip("/") not in {u.rstrip("/") for u in preferred}]))
        budget = MAX_STATIC_PAGES - 1
        for url in candidates[:3]:
            info = self._visit(f, url)
            budget -= 1
            if info and info.ok and f.career_url is None:
                f.career_url = info.final_url
                f.career_how = "tracker" if url == start else "lien" if url in linked else "config"
        if not f.site_ok and f.career_url:
            career = next(p for p in f.pages if p.final_url == f.career_url)
            if self._is_official(career, firm):
                f.site_ok = True
                f.raisons.append("accueil inaccessible, cabinet vérifié sur la page carrière")
        if f.career_url is None and home.ok:
            origin = f"{urlsplit(home.final_url).scheme}://{urlsplit(home.final_url).netloc}"
            for path in GUESSED_PATHS[:6]:
                info = self._visit(f, origin + path)
                budget -= 1
                if info and info.ok and CAREER_TEXT.search(info.title + " " + info.final_url):
                    f.career_url, f.career_how = info.final_url, "deviné"
                    break
        # listes d'offres repérées sur les pages déjà lues (menus, boutons « Offres », « Apply »…)
        for url in self._listing_candidates(f)[: max(budget, 0)]:
            self._visit(f, url)
        self.check_boards(f)
        return f

    def check_boards(self, f: Finding) -> None:
        """Vérifie jusqu'à 3 boards d'ATS à API (identifiants distincts) trouvés pour ce cabinet."""
        todo = [s for s in f.signatures if s.ats in API_ATS and s.ident and (s.ats, s.ident) not in f.checks]
        seen = set()
        for sig in todo:
            key = (sig.ats, sig.ident)
            if key in seen or len(f.checks) >= 3:
                continue
            seen.add(key)
            try:
                f.checks[key] = check_board(self.fetcher, sig)
            except Exception as exc:
                f.checks[key] = BoardCheck(None, note=f"erreur {type(exc).__name__}")

    @staticmethod
    def _is_official(home: PageInfo, firm: Firm) -> bool:
        return home.ok and matches_name(" ".join((home.title, home.final_url, home.sample)), firm)

    def needs_browser(self, f: Finding) -> bool:
        if not f.seed.site:
            return False
        has_api_ident = any(s.ats in API_ATS + ("wttj",) and s.ident for s in f.signatures)
        return not has_api_ident and not f.has_listing

    def explore_browser(self, f: Finding) -> None:
        """Repli Playwright (≤ MAX_RENDERS rendus) : accueil si besoin, page carrière si introuvable, puis les pages
        « liste d'offres » repérées (même déjà lues en statique : le contenu est souvent chargé en JavaScript)."""
        renders = 0
        home = next((p for p in f.pages if p.url == f.seed.site), None)
        if not f.site_ok or f.career_url is None:
            home = self._visit(f, f.seed.site, render=True)
            renders += 1
            if self._is_official(home, f.firm):
                f.site_ok, f.site_final = True, home.final_url
        if f.career_url is None and home is not None and home.ok:
            start = self.tracker_start(f.firm)
            seeded = [u for u in (start, f.seed.careers) if u]
            for url in (seeded + self._career_candidates(f, home))[:2]:
                info = self._visit(f, url, render=True)
                renders += 1
                if info.ok:
                    f.career_url = info.final_url
                    f.career_how = "tracker" if url == start else "config" if url == f.seed.careers else "lien"
                    break
        targets = self._listing_candidates(f, rendered=True)
        if f.career_url and not f.visited(f.career_url, rendered=True):
            targets = targets[:1] + [f.career_url] + targets[1:]  # meilleure liste d'abord, puis la page carrière
        for url in targets[: max(MAX_RENDERS - renders, 0)]:
            self._visit(f, url, render=True)
        self.check_boards(f)

    # -- décision --
    def decide(self, f: Finding) -> None:
        firm = f.firm
        all_sigs = f.signatures
        # écarte les boards qui n'existent pas et les pages WTTJ d'autres sociétés (filiales, articles…)
        sigs = [
            s for s in all_sigs
            if not (s.ident and f.checks.get((s.ats, s.ident), BoardCheck(None)).exists is False)
            and not (s.ats == "wttj" and s.ident and not s.ident.startswith("welcomekit:") and not matches_name(s.ident, firm))
        ]

        def rank(s: Signature) -> tuple:
            family = 0 if s.ats in API_ATS else 1 if s.ats == "wttj" else 2
            check = f.checks.get((s.ats, s.ident or ""))
            return (
                family,
                s.ident is None,
                not (check is not None and check.exists),
                not (s.ident and matches_name(s.ident, firm)),
                {"lien": 0, "réseau": 1, "texte": 2}[s.via],
                s.page == f.site_final,  # signature vue sur une page carrière plutôt que sur l'accueil
            )

        best = min(sigs, key=rank) if sigs else None
        job_links = f.job_links
        def evidence(p: PageInfo) -> int:
            return len(p.job_links) + len(p.job_titles)

        # page qui liste le plus d'offres ; à égalité, sans filtre (?city=…) et la moins profonde
        listing = max(
            (p for p in f.pages if p.ok and p.final_url != f.site_final),
            key=lambda p: (min(evidence(p), 5), not urlsplit(p.final_url).query, -urlsplit(p.final_url).path.count("/")),
            default=None,
        )

        if best is not None and best.ats != "generic":
            f.ats, f.identifiant, f.vendor = best.ats, best.ident, best.vendor
            if best.ats in ("teamtailor", "recruitee") and not best.ident and host_of(best.page) != host_of(f.site_final or ""):
                f.identifiant = host_of(best.page)  # site carrière hébergé par l'ATS sur un sous-domaine du cabinet
        elif best is not None:
            f.ats, f.identifiant, f.vendor = "generic", best.ident or best.vendor.lower(), best.vendor
        elif f.has_listing:
            f.ats, f.identifiant, f.vendor = "generic", "site maison", "site maison"
        elif f.career_url and f.spontaneous:
            f.ats, f.identifiant, f.vendor = "none", None, None  # pas d'outil : candidature spontanée
        f.autres = sorted(
            {f"{s.vendor}{' (' + s.ident + ')' if s.ident else ''}" for s in all_sigs if s is not best and (s.ats, s.ident) != (f.ats, f.identifiant)}
        )
        if best is not None and best.ident:
            f.check = f.checks.get((best.ats, best.ident))

        # Site carrière : page qui liste le plus d'offres, sinon page carrière, sinon board de l'ATS
        sig_page = next((p for p in f.pages if best is not None and p.final_url == best.page and p.ok), None)
        if listing is not None and evidence(listing) >= 2:
            f.site_carriere = listing.final_url
        elif sig_page is not None and sig_page.final_url not in (f.site_final, f.career_url) and (
            LISTING_TEXT.search(sig_page.title) or CAREER_HOST.search(host_of(sig_page.final_url))
        ):
            f.site_carriere = sig_page.final_url  # page de recherche d'offres où l'outil a été détecté
        elif f.career_url:
            f.site_carriere = f.career_url
        elif best is not None and best.board_url:
            f.site_carriere = best.board_url

        has_offers = (f.ats in API_ATS or f.ats == "wttj") and bool(f.identifiant) or f.has_listing or (
            f.ats == "generic" and f.identifiant != "site maison"
        )
        if has_offers and f.spontaneous:
            f.mode = "Les deux"
        elif has_offers:
            f.mode = "Offres publiées"
        elif f.career_url and f.spontaneous:
            f.mode = "Candidature spontanée"

        if firm.positionnement == "À compléter":
            if f.seed.positionnement:
                f.positionnement = f.seed.positionnement
            else:
                home = next((p for p in f.pages if p.final_url == f.site_final), None)
                desc = (home.description if home else "").strip()
                f.positionnement = (desc[:77].rsplit(" ", 1)[0] + "…") if len(desc) > 80 else (desc or None)

        # Confiance
        reasons = f.raisons
        blocked = [p for p in f.pages if not p.ok and "bloqué" in p.status]
        if not f.site_ok:
            reasons.append("site officiel inaccessible ou non vérifié")
        if f.career_url is None:
            reasons.append("page carrière introuvable")
        elif f.career_how == "deviné":
            reasons.append("page carrière devinée (aucun lien trouvé)")
        elif f.career_how == "config":
            reasons.append("page carrière prise dans config/sites.yaml")
        elif f.career_how == "tracker":
            reasons.append("page carrière = Site carrière du tracker")
        if blocked:
            reasons.append(f"{len(blocked)} page(s) refusée(s) par un anti-robot (non contourné)")
        strong_ats = best is not None and best.ats != "generic" and bool(best.ident)
        name_ok = best is not None and bool(best.ident) and matches_name(best.ident, firm)
        linked = best is not None and best.via == "lien"
        if best is not None and best.ident is None and not f.identifiant:
            reasons.append(f"{best.vendor} détecté sans identifiant")
        if best is not None and best.ident and not name_ok and best.ats != "generic":
            reasons.append(f"identifiant « {best.ident} » ne ressemble pas au nom du cabinet")
        if f.ats is None and f.career_url:
            reasons.append("aucun outil ni liste d'offres détecté, pas de mention de candidature spontanée : ATS et mode laissés vides")
        if best is not None and best.via == "texte":
            reasons.append("signature trouvée seulement dans le code de la page")
        if f.check is not None:
            reasons.append(f.check.describe())
        verified = f.check is not None and bool(f.check.exists)
        board_blocked = best is not None and any(host_of(p.url) == host_of(best.url) for p in blocked)
        if board_blocked:
            reasons.append("outil de recrutement protégé par un anti-robot : collecte directe impossible (passer par Consultor / alertes)")

        if not f.site_ok or f.career_url is None or f.career_how == "deviné" or f.ats is None:
            f.confiance = "basse"
        elif (strong_ats and name_ok and (linked or verified)) or (f.ats == "generic" and f.has_listing) or (
            f.ats == "generic" and best is not None and best.ident and ":" in (best.ident or "") and linked
        ):
            f.confiance = "haute" if f.career_how in ("lien", "tracker") else "moyenne"
        else:
            f.confiance = "moyenne"
        if board_blocked and f.confiance == "haute":
            f.confiance = "moyenne"
        if f.seed.note:
            reasons.append(f.seed.note)

    def run(self, firms: list[Firm], use_browser: bool = True, workers: int = 6) -> list[Finding]:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            findings = list(pool.map(self._explore_logged, firms))
        if use_browser and self.browser is not None:
            todo = [f for f in findings if self.needs_browser(f)]
            for i, f in enumerate(todo, 1):
                self.log(f"  navigateur {i}/{len(todo)} : {f.firm.name}")
                try:
                    self.explore_browser(f)
                except Exception as exc:  # une source en échec n'arrête pas le run
                    f.raisons.append(f"navigateur en échec ({type(exc).__name__})")
        for f in findings:
            self.decide(f)
        return findings

    def _explore_logged(self, firm: Firm) -> Finding:
        try:
            f = self.explore_static(firm)
        except Exception as exc:
            f = Finding(firm=firm, seed=self.seed_for(firm))
            f.raisons.append(f"erreur pendant l'exploration ({type(exc).__name__}: {exc})")
        self.log(f"  {firm.name} : {len(f.pages)} page(s), {len(f.signatures)} signature(s)")
        return f


def load_seeds(path: Path) -> dict[str, Seed]:
    if not path.exists():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {name: Seed(**(values or {})) for name, values in raw.items()}
