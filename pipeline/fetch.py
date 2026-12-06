"""Accès réseau poli (CLAUDE.md) : ≤ 1 requête/s par domaine, User-Agent explicite, robots.txt respecté,
cache local, retries avec backoff. Playwright seulement en repli, via `Browser`.

Un seul User-Agent, honnête, partout (httpx ET Playwright) : aucune usurpation de navigateur. Aucun contournement de
login, captcha, paywall ou pare-feu anti-robot : une page refusée est signalée « bloquée », rien de plus.
La vérification TLS n'est jamais désactivée ni imitée. Un serveur qui oublie d'envoyer son certificat intermédiaire
(Kéa) peut recevoir cet intermédiaire, pour son seul domaine, via `tls_intermediaire` dans config/sites.yaml : la
chaîne est alors vérifiée normalement jusqu'à une racine de certifi, nom d'hôte compris.
"""

from __future__ import annotations

import json
import ssl
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Iterator
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import certifi
import httpx

from .state import State

USER_AGENT = "stage-pipeline/0.1 (veille de stages personnelle, non commerciale)"
ROBOTS_AGENT = "stage-pipeline"
RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_BODY = 3_000_000
TEXT_TYPES = ("html", "json", "xml", "text/plain", "javascript")
CHALLENGE_MARKERS = (
    "cf-chl-",
    "challenge-platform",
    "just a moment...",
    "attention required! | cloudflare",
    "px-captcha",
    "captcha-delivery.com",
    "/_incapsula_resource",
    "access denied</title>",
    "request unsuccessful. incapsula",
    "checking your browser",
    "sec-if-cpt-container",  # Akamai Bot Manager
    "quick check needed",
)


# Une page d'offre ne change pas d'un jour à l'autre : relue au plus toutes les 2 semaines. Une offre retirée
# disparaît de la liste (relue à chaque passage), donc elle sort des résultats même si sa page est encore en cache.
DETAIL_MAX_AGE = timedelta(days=14)


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def domain_key(url: str) -> str:
    """Domaine enregistrable approximatif (limite de débit par domaine)."""
    labels = host_of(url).split(".")
    if len(labels) >= 3 and labels[-2] in {"co", "com", "org", "gouv", "ac"}:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


@dataclass
class Page:
    url: str
    final_url: str
    status: int
    text: str = ""
    content_type: str = ""
    from_cache: bool = False
    error: str | None = None
    rendered: bool = False
    requests: list[str] = field(default_factory=list)  # URLs réseau vues par le navigateur (Playwright)

    @property
    def blocked(self) -> bool:
        if self.status in (401, 403, 429) or (self.status == 503 and self.text):
            return True
        head = self.text[:20000].lower()
        return any(marker in head for marker in CHALLENGE_MARKERS) and len(self.text) < 60000

    @property
    def ok(self) -> bool:
        return self.error is None and 200 <= self.status < 300 and not self.blocked and bool(self.text)

    def describe(self) -> str:
        if self.error:
            return self.error
        if self.blocked:
            return f"bloqué (HTTP {self.status})"
        return f"HTTP {self.status}"


class Fetcher:
    def __init__(
        self,
        state: State,
        *,
        max_age: timedelta = timedelta(days=7),
        min_interval: float = 1.0,
        timeout: float = 20.0,
        refresh: bool = False,
        extra_ca: dict[str, Path] | None = None,
    ):
        self.state = state
        self.max_age = max_age
        self.min_interval = min_interval
        self.refresh = refresh
        self.timeout = timeout
        self.client = self._new_client(True)
        # Certificat intermédiaire que le serveur oublie d'envoyer, fourni pour CE domaine seulement (ex. Kéa).
        # La vérification reste complète : chaîne jusqu'à une racine de certifi + nom d'hôte.
        self._host_clients = {host.lower(): self._new_client(tls_context(ca)) for host, ca in (extra_ca or {}).items()}
        self._domain_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
        self._last_hit: dict[str, float] = {}
        self._guard = threading.Lock()
        self._robots: dict[str, RobotFileParser | None] = {}
        self._robots_locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
        self.robots_unreachable: set[str] = set()
        self.refused_hosts: dict[str, str] = {}  # hôte -> motif (anti-robot, TLS) : jamais retenté autrement
        self.accepted_hosts: set[str] = set()  # hôtes qui ont répondu normalement à httpx
        self.network_requests = 0

    def _new_client(self, verify: bool | ssl.SSLContext) -> httpx.Client:
        return httpx.Client(
            follow_redirects=True,
            timeout=self.timeout,
            verify=verify,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
                "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
            },
        )

    def _client_for(self, url: str) -> httpx.Client:
        return self._host_clients.get(host_of(url), self.client)

    def close(self) -> None:
        self.client.close()
        for client in self._host_clients.values():
            client.close()

    @contextmanager
    def turn(self, url: str) -> Iterator[None]:
        """Réserve le domaine : une requête à la fois, espacées d'au moins `min_interval` secondes."""
        key = domain_key(url)
        with self._guard:
            lock = self._domain_locks[key]
        with lock:
            wait = self._last_hit.get(key, 0.0) + self.min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                yield
            finally:
                self._last_hit[key] = time.monotonic()

    # --- robots.txt (RFC 9309 : 4xx -> tout autorisé ; 5xx / réseau / TLS -> tout interdit) ---
    def allowed(self, url: str) -> bool:
        origin = origin_of(url)
        with self._guard:
            lock = self._robots_locks[origin]
        with lock:
            if origin not in self._robots:
                self._robots[origin] = self._load_robots(origin)
        parser = self._robots[origin]
        return True if parser is None else parser.can_fetch(ROBOTS_AGENT, url)

    def _load_robots(self, origin: str) -> RobotFileParser | None:
        page = self._get_raw(origin + "/robots.txt")
        if page.error or page.status >= 500:
            self.robots_unreachable.add(origin)
            parser = RobotFileParser()
            parser.disallow_all = True
            return parser
        return parse_robots(page.status, page.content_type, page.text)

    # --- GET / POST ---
    def get(self, url: str, *, check_robots: bool = True, max_age: timedelta | None = None) -> Page:
        """max_age : durée de validité du cache pour CETTE requête (pages d'offres : DETAIL_MAX_AGE, elles ne
        changent pas d'un jour à l'autre) ; sinon celle du Fetcher (listes d'offres, à relire à chaque passage)."""
        if check_robots and not self.allowed(url):
            reason = "robots.txt injoignable" if origin_of(url) in self.robots_unreachable else "interdit par robots.txt"
            return Page(url, url, 0, error=reason)
        return self._get_raw(url, max_age=max_age)

    def post_json(self, url: str, payload: dict) -> Page:
        """POST JSON (API publiques d'ATS, ex. Workday). robots.txt, débit, cache et retries identiques au GET."""
        if not self.allowed(url):
            return Page(url, url, 0, error="interdit par robots.txt")
        return self._get_raw(url, payload)

    def _get_raw(self, url: str, payload: dict | None = None, max_age: timedelta | None = None) -> Page:
        key = ("GET " + url) if payload is None else f"POST {url} {json.dumps(payload, sort_keys=True)}"
        if not self.refresh:
            cached = self.state.cache_get(key, max_age or self.max_age)
            if cached is not None and cached.extra.get("ua") == USER_AGENT:  # jamais une réponse obtenue avec un autre UA
                self.accepted_hosts.add(host_of(url))
                return Page(url, cached.final_url, cached.status, cached.body, cached.content_type, from_cache=True)
        page = self._download(url, payload)
        self._note_host(page)
        if page.error is None and not page.blocked and (page.status < 400 or page.status in (404, 410)):
            self.state.cache_put(key, page.final_url, page.status, page.content_type, page.text, {"ua": USER_AGENT})
        return page

    def _note_host(self, page: Page) -> None:
        host = host_of(page.url)
        if page.blocked:
            self.refused_hosts.setdefault(host, "anti-robot")
        elif page.error and "TLS" in page.error:
            self.refused_hosts.setdefault(host, "TLS")
        elif page.error is None and page.status < 500:
            self.accepted_hosts.add(host)

    def _download(self, url: str, payload: dict | None = None) -> Page:
        last_error = "erreur inconnue"
        client = self._client_for(url)
        for attempt in range(3):
            with self.turn(url):
                self.network_requests += 1
                try:
                    if payload is None:
                        resp = client.get(url)
                    else:
                        resp = client.post(url, json=payload, headers={"Accept": "application/json"})
                except httpx.HTTPError as exc:
                    if "CERTIFICATE_VERIFY_FAILED" in str(exc):
                        return Page(url, url, 0, error="certificat TLS refusé (vérification maintenue, non contourné)")
                    last_error = f"erreur réseau ({type(exc).__name__})"
                    resp = None
            if resp is not None:
                content_type = resp.headers.get("content-type", "").lower()
                text = resp.text[:MAX_BODY] if any(t in content_type for t in TEXT_TYPES) else ""
                page = Page(url, str(resp.url), resp.status_code, text, content_type)
                if resp.status_code not in RETRY_STATUSES or page.blocked or attempt == 2:
                    return page
                retry_after = resp.headers.get("retry-after", "")
                delay = min(int(retry_after), 30) if retry_after.isdigit() else 2 ** (attempt + 1)
            else:
                delay = 2 ** (attempt + 1)
            time.sleep(delay)
        return Page(url, url, 0, error=last_error)


class Browser:
    """Repli Playwright (Chromium headless) pour les pages dont le contenu est chargé en JavaScript.

    Jamais un moyen de passer une protection : le navigateur n'est utilisé que sur un hôte qui a déjà répondu
    normalement à httpx (même UA honnête). Un hôte qui a refusé httpx (anti-robot, TLS) n'est pas rendu, et un hôte
    qui refuse le navigateur est marqué bloqué. Chromium est un vrai navigateur : son TLS est le sien, rien n'est
    imité ni configuré pour ressembler à Chrome ; la vérification des certificats reste active.
    """

    def __init__(self, fetcher: Fetcher, *, timeout_ms: int = 30000):
        self.fetcher = fetcher
        self.timeout_ms = timeout_ms
        self._pw = None
        self._browser = None
        self._context = None
        self.renders = 0

    def _start(self) -> None:
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True)
        # même UA honnête que httpx ; erreurs de certificat jamais ignorées
        self._context = self._browser.new_context(user_agent=USER_AGENT, locale="fr-FR")
        self._context.route(
            "**/*",
            lambda route: route.abort()
            if route.request.resource_type in {"image", "media", "font"}
            else route.continue_(),
        )

    def close(self) -> None:
        if self._browser is not None:
            self._browser.close()
        if self._pw is not None:
            self._pw.stop()

    def refusal(self, url: str) -> Page | None:
        """Page d'erreur si le rendu serait un contournement (hôte refusé ou jamais accepté par httpx)."""
        host = host_of(url)
        if host not in self.fetcher.accepted_hosts and host not in self.fetcher.refused_hosts:
            self.fetcher.get(url)  # d'abord la voie normale : httpx, UA honnête
        reason = self.fetcher.refused_hosts.get(host)
        if reason == "anti-robot":
            return Page(url, url, 0, error="bloqué par un anti-robot : navigateur non utilisé (non contourné)", rendered=True)
        if reason == "TLS":
            return Page(url, url, 0, error="certificat TLS refusé : navigateur non utilisé", rendered=True)
        if host not in self.fetcher.accepted_hosts:
            return Page(url, url, 0, error="hôte injoignable en httpx : navigateur non utilisé", rendered=True)
        if not self.fetcher.allowed(url):
            return Page(url, url, 0, error="interdit par robots.txt", rendered=True)
        return None

    def render(self, url: str, *, max_age: timedelta | None = None) -> Page:
        key = "RENDER " + url
        state = self.fetcher.state
        refused = self.refusal(url)  # avant le cache : un rendu ancien ne sert jamais sur un hôte refusé
        if refused is not None:
            return refused
        if not self.fetcher.refresh:
            cached = state.cache_get(key, max_age or self.fetcher.max_age)
            if cached is not None and cached.extra.get("ua") == USER_AGENT:
                return Page(
                    url, cached.final_url, cached.status, cached.body, cached.content_type, from_cache=True,
                    rendered=True, requests=cached.extra.get("requests", []),
                )
        if self._context is None:
            self._start()
        page = self._context.new_page()
        requests: list[str] = []
        page.on("request", lambda req: requests.append(req.url))
        status, error, html, final_url = 0, None, "", url
        with self.fetcher.turn(url):
            self.renders += 1
            try:
                resp = page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
                status = resp.status if resp is not None else 0
                try:
                    page.wait_for_load_state("networkidle", timeout=12000)
                except Exception:
                    pass  # pages à trafic continu : on garde l'état courant
                html = page.content()
                for frame in page.frames[1:]:
                    requests.append(frame.url)
                final_url = page.url
            except Exception as exc:
                error = f"navigateur : {type(exc).__name__}"
            finally:
                page.close()
        result = Page(url, final_url, status, html[:MAX_BODY], "text/html", error=error, rendered=True, requests=requests)
        if result.blocked:
            self.fetcher.refused_hosts.setdefault(host_of(url), "anti-robot")
        elif error is None:
            state.cache_put(key, final_url, status, "text/html", result.text, {"requests": requests[:3000], "ua": USER_AGENT})
        return result


def tls_context(intermediate: Path) -> ssl.SSLContext:
    """Contexte TLS standard (racines certifi, nom d'hôte vérifié) + un certificat intermédiaire manquant."""
    context = ssl.create_default_context(cafile=certifi.where())
    context.load_verify_locations(cafile=str(intermediate))
    return context


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def parse_robots(status: int, content_type: str, text: str) -> RobotFileParser | None:
    """RFC 9309 : 4xx -> tout autorisé (None) ; sinon règles du fichier."""
    if status >= 400 or "html" in content_type:
        return None
    parser = RobotFileParser()
    parser.parse(text.splitlines())
    return parser


def absolute(base: str, href: str) -> str | None:
    href = (href or "").strip()
    if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return None
    try:
        url = urljoin(base, href)
    except ValueError:
        return None
    return url if url.startswith(("http://", "https://")) else None
