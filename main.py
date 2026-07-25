"""Plex Pendentes — keeps a Plex playlist with the next unwatched episode of every
show on the user's watchlist.

Input is the Plex watchlist, which is read-only for this script. Output is a single
playlist, reconciled in place. There is no persistent domain state: every iteration
recomputes the desired result from scratch and converges to it.

See docs/specs/spec-plex-pendentes.md for the full specification.
"""

from __future__ import annotations

import fcntl
import logging
import os
import re
import signal
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from types import FrameType

import requests
from plexapi.exceptions import BadRequest, NotFound, Unauthorized
from plexapi.myplex import MyPlexAccount
from plexapi.server import PlexServer

VERSION = "1.0.0"
LOGGER_NAME = "pendentes"

#: The only non-zero exit code. Anything a restart cannot fix ends here; everything
#: else — including "another run holds the lock" — exits 0.
EXIT_CONFIG_ERROR = 4

#: Long wait after an authentication failure. Deliberately a constant of its own and
#: not derived from INTERVAL_MINUTES, even though the default interval happens to be
#: the same 6 hours.
AUTH_BACKOFF_SECONDS = 6 * 60 * 60

#: Backoff schedule for transient failures, in seconds. Three attempts total.
RETRY_BACKOFF_SECONDS = (5, 15, 45)

#: An iteration slower than this gets a WARNING. A fixed threshold cannot work across
#: watchlist sizes — a 177-show watchlist needs ~150 s of API calls just to do its job,
#: so a flat 60 s would fire on every single iteration and signal nothing. The budget is
#: per matched show, with a floor for small watchlists.
SLOW_ITERATION_FLOOR_SECONDS = 60
SLOW_ITERATION_SECONDS_PER_SHOW = 2.0

#: Consecutive iterations where the watchlist read fails or comes back empty with the
#: server reachable before the failure is reclassified as suspected authentication.
AUTH_SUSPICION_ITERATIONS = 3

#: Consecutive iterations with an empty desired set required before the playlist is
#: deleted. Deleting is the only irreversible operation: it breaks the user's pin.
EMPTY_ITERATIONS_BEFORE_DELETE = 2

#: Written to the playlist's summary on creation. It is one of the two things that
#: authorise deletion, and it lives on the Plex side — not local state.
PLAYLIST_SUMMARY_MARKER = "gerida automaticamente por plex-pendentes"

#: Season number of the specials, excluded unless INCLUDE_SPECIALS is set.
SEASON_SPECIALS = 0

LOCK_PATH = "/tmp/plex-pendentes.lock"
LAST_SUCCESS_PATH = "/tmp/last_success"

#: The webhook is itself a network call: without an explicit timeout an unreachable
#: Home Assistant blocks the loop indefinitely.
WEBHOOK_TIMEOUT_SECONDS = (5, 5)  # (connect, read)
WEBHOOK_MAX_ATTEMPTS = 2

#: The sleep is sliced so a SIGTERM is noticed in seconds, not after INTERVAL_MINUTES.
SLEEP_SLICE_SECONDS = 5

VALID_ORDERS = ("airdate", "title")
VALID_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

log = logging.getLogger(LOGGER_NAME)


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ConfigError(Exception):
    """Invalid configuration. Nothing will change without human intervention, so the
    process exits with EXIT_CONFIG_ERROR instead of retrying forever.

    `reason` carries the greppable slug for the `resumo: estado=falha` line, for the
    configuration errors that are only detectable once the iteration is under way
    (a smart playlist, two homonymous playlists). Configuration errors caught before the
    loop starts have no iteration to summarise and leave it as None.
    """

    def __init__(self, message: str, reason: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason


class IterationFailed(Exception):
    """The iteration could not be completed. The playlist is left untouched and the
    canonical `resumo: estado=falha` line is emitted with a greppable reason slug."""

    def __init__(self, message: str, reason: str, attempts: int | None = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.attempts = attempts


class TransientError(IterationFailed):
    """Network, timeout or 5xx failure. Retried on the next iteration; the playlist is
    left untouched."""


class PartialIterationError(IterationFailed):
    """At least one show failed to be evaluated. Reconciliation is aborted: a read
    failure must never be allowed to remove an episode from the playlist."""

    def __init__(self, failures: int) -> None:
        super().__init__(f"{failures} serie(s) falharam a avaliacao", reason="iteracao-parcial")
        self.failures = failures


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    token: str
    server_name: str
    baseurl: str | None
    playlist_name: str
    tv_libraries: tuple[str, ...]
    interval_seconds: int
    include_specials: bool
    order: str
    notify_webhook_url: str | None
    dry_run: bool
    log_level: str


def _env_bool(env: dict[str, str], name: str, default: bool) -> bool:
    raw = env.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} tem de ser true ou false, recebido {raw!r}")


def _env_int(env: dict[str, str], name: str, default: int, minimum: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} tem de ser um inteiro, recebido {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} tem de ser >= {minimum}, recebido {value}")
    return value


def load_config(env: dict[str, str]) -> Config:
    """Build the configuration from the environment.

    Raises ConfigError for anything that a restart cannot fix.
    """
    token = env.get("PLEX_TOKEN", "").strip()
    if not token:
        raise ConfigError("PLEX_TOKEN em falta")

    # PLEX_SERVER_NAME is required even with PLEX_BASEURL. PLEX_BASEURL only overrides
    # the URL: the access token for a *shared* server still has to be resolved through
    # account.resource(name), and it is not verified that a raw account token
    # authenticates directly against someone else's PMS.
    server_name = env.get("PLEX_SERVER_NAME", "").strip()
    if not server_name:
        raise ConfigError("PLEX_SERVER_NAME em falta (obrigatorio, mesmo com PLEX_BASEURL)")
    baseurl = env.get("PLEX_BASEURL", "").strip().rstrip("/") or None

    order = env.get("ORDER", "").strip().lower() or "airdate"
    if order not in VALID_ORDERS:
        raise ConfigError(f"ORDER tem de ser um de {VALID_ORDERS}, recebido {order!r}")

    libraries = tuple(name.strip() for name in env.get("TV_LIBRARY", "").split(",") if name.strip())

    log_level = env.get("LOG_LEVEL", "").strip().upper() or "INFO"
    if log_level not in VALID_LOG_LEVELS:
        raise ConfigError(f"LOG_LEVEL tem de ser um de {VALID_LOG_LEVELS}, recebido {log_level!r}")

    return Config(
        token=token,
        server_name=server_name,
        baseurl=baseurl,
        # Deliberately hard to collide with: "Pendentes" alone is a common Portuguese
        # word and very likely already in use by the user, and appropriating their
        # playlist would eventually delete it.
        playlist_name=env.get("PLAYLIST_NAME", "").strip() or "Pendentes (auto)",
        tv_libraries=libraries,
        interval_seconds=_env_int(env, "INTERVAL_MINUTES", 360, minimum=1) * 60,
        include_specials=_env_bool(env, "INCLUDE_SPECIALS", False),
        order=order,
        notify_webhook_url=env.get("NOTIFY_WEBHOOK_URL", "").strip() or None,
        dry_run=_env_bool(env, "DRY_RUN", False),
        log_level=log_level,
    )


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

_TOKEN_QUERY_RE = re.compile(r"(X-Plex-Token=)[^&\s\"'<>\]]+", re.IGNORECASE)


class TokenMaskingFilter(logging.Filter):
    """Replaces the account token with *** in everything that gets logged.

    plexapi builds URLs with ?X-Plex-Token=..., and those URLs show up in exception
    messages. docker logs is not a safe place to keep an account token, so the mask is
    applied to the formatted message, to the arguments and to exception text.
    """

    def __init__(self, token: str) -> None:
        super().__init__()
        self._token = token

    def _mask(self, text: str) -> str:
        masked = _TOKEN_QUERY_RE.sub(r"\1***", text)
        if self._token:
            masked = masked.replace(self._token, "***")
        return masked

    def filter(self, record: logging.LogRecord) -> bool:
        # Interpolate first, then mask. Masking the format string would eat the %s
        # placeholders themselves ("X-Plex-Token=%s" matches the value pattern), which
        # breaks interpolation downstream.
        try:
            message = record.getMessage()
        except (TypeError, ValueError):
            message = str(record.msg)
        record.msg = self._mask(message)
        record.args = None

        if record.exc_info and record.exc_info[1] is not None:
            # Rendered exception text goes through exc_text; mask it once rendered.
            record.exc_text = self._mask("".join(traceback.format_exception(*record.exc_info)))
            record.exc_info = None
        return True


class _UtcFormatter(logging.Formatter):
    """Timestamps in UTC, because the log format ends in Z."""

    converter = time.gmtime


def setup_logging(level: str, token: str, stream: object | None = None) -> None:
    """Configure logging to a single stream, stdout by default.

    The stream is injectable so the masking rules can be asserted against real output
    instead of against the filter in isolation.
    """
    handler = logging.StreamHandler(stream if stream is not None else sys.stdout)
    handler.setFormatter(
        _UtcFormatter(
            fmt="%(asctime)s %(levelname)-5s [" + LOGGER_NAME + "] %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%SZ",
        )
    )
    handler.addFilter(TokenMaskingFilter(token))

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)

    log.setLevel(getattr(logging, level))

    # Never raise the plexapi logger above WARNING, not even with LOG_LEVEL=DEBUG:
    # its DEBUG output contains the token in clear text.
    # charset_normalizer is pulled in by requests and chatters at DEBUG on every single
    # response ("Encoding detection: utf_8 is most likely the one"), which with a
    # 177-show watchlist buries the diagnostic output LOG_LEVEL=DEBUG exists to produce.
    for noisy in ("plexapi", "urllib3", "requests", "charset_normalizer"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# Domain — pure functions, no Plex objects, no I/O
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EpisodeRef:
    """A single episode, flattened out of the plexapi object graph so the selection
    rules can be unit tested without a Plex server."""

    rating_key: int
    show_title: str
    season: int
    episode: int
    title: str
    aired: date | None = None

    @property
    def code(self) -> str:
        return f"S{self.season:02d}E{self.episode:02d}"

    def __str__(self) -> str:
        return f"{self.show_title} {self.code} — {self.title}"


def _position(ref: EpisodeRef) -> tuple[int, int]:
    return (ref.season, ref.episode)


def _eligible(refs: Iterable[EpisodeRef], include_specials: bool) -> list[EpisodeRef]:
    if include_specials:
        return list(refs)
    return [ref for ref in refs if ref.season != SEASON_SPECIALS]


def highest_watched(
    watched: Iterable[EpisodeRef], include_specials: bool
) -> tuple[int, int] | None:
    """Highest (season, episode) among the watched episodes, by numbering.

    Never by view date: someone on season 5 who revisits an episode of season 1 must
    not see the list jump back to season 1.
    """
    positions = [_position(ref) for ref in _eligible(watched, include_specials)]
    return max(positions) if positions else None


def choose_episode(
    on_deck: EpisodeRef | None,
    watched: Sequence[EpisodeRef],
    unwatched: Sequence[EpisodeRef],
    include_specials: bool,
) -> EpisodeRef | None:
    """Pick the episode that represents this show in the playlist.

    The server's On Deck is preferred, because it is exactly what the user sees in
    Continue Watching. It is only accepted when it sits strictly above the highest
    watched episode: when a finished show is being rewatched from the start, the server
    offers an early episode, and returning it would walk the list backwards.

    Falls back to the first unwatched episode above the highest watched one, which is
    what makes this script useful at all — the server's On Deck is bounded by the
    admin's "weeks to consider" window and returns None for shows finished long ago.

    Returns None when the show has nothing pending; the caller logs the reason.
    """
    limit = highest_watched(watched, include_specials)

    if on_deck is not None:
        is_eligible = include_specials or on_deck.season != SEASON_SPECIALS
        moves_forward = limit is None or _position(on_deck) > limit
        if is_eligible and moves_forward:
            return on_deck

    candidates = sorted(_eligible(unwatched, include_specials), key=_position)
    if not candidates:
        return None
    if limit is None:
        return candidates[0]
    return next((ref for ref in candidates if _position(ref) > limit), None)


def exclusion_reason(
    on_deck: EpisodeRef | None,
    watched: Sequence[EpisodeRef],
    unwatched: Sequence[EpisodeRef],
    include_specials: bool,
) -> str:
    """Why a show did not make it into the playlist. This is the single most useful
    DEBUG field: without it, "my show is missing" means reading code."""
    if not unwatched:
        return "todos os episodios vistos"
    if not _eligible(unwatched, include_specials):
        return "so ha episodios pendentes na temporada 0 e INCLUDE_SPECIALS=false"
    limit = highest_watched(watched, include_specials)
    if limit is not None:
        return f"sem episodios pendentes acima do ultimo visto S{limit[0]:02d}E{limit[1]:02d}"
    return "sem episodio elegivel"


def warn_about_missing_air_dates(chosen: Sequence[EpisodeRef], order: str) -> None:
    """One WARNING per iteration for the chosen episodes that have no air date.

    A missing air date only has a visible consequence when the playlist is ordered by
    air date, and only for the episodes that actually go in: those sort last. Warning per
    episode read — the previous behaviour — produced dozens of lines per iteration for a
    single badly tagged series, none of them actionable.
    """
    if order != "airdate":
        return
    undated = [ref for ref in chosen if ref.aired is None]
    if not undated:
        return

    sample = ", ".join(f"{ref.show_title} {ref.code}" for ref in undated[:5])
    if len(undated) > 5:
        sample += f", e mais {len(undated) - 5}"
    log.warning(
        "%d de %d episodios escolhidos nao tem data de estreia e ficam no fim da playlist: %s",
        len(undated),
        len(chosen),
        sample,
    )


def slow_iteration_budget(matched_shows: int) -> float:
    """How long an iteration may take before it is worth a WARNING.

    Scales with the number of matched shows: each one costs a handful of API calls
    (onDeck, watched, unwatched), so the only meaningful question is whether the server
    is answering slower than expected *per show*. A flat threshold would either fire on
    every iteration of a large watchlist or never fire on a small one.
    """
    return max(SLOW_ITERATION_FLOOR_SECONDS, SLOW_ITERATION_SECONDS_PER_SHOW * matched_shows)


def sort_episodes(refs: Sequence[EpisodeRef], order: str) -> list[EpisodeRef]:
    """Order the playlist contents. Episodes without an air date sort last, and None is
    never compared against a date."""
    if order == "title":
        return sorted(refs, key=lambda r: (r.show_title.casefold(), r.season, r.episode))
    return sorted(
        refs,
        key=lambda r: (r.aired is None, r.aired or date.min, r.show_title.casefold()),
    )


def reconcile_plan(desired: Sequence[int], current: Sequence[int]) -> tuple[list[int], list[int]]:
    """Compare the desired set of ratingKeys against the playlist's current set.

    Returns (to_add, to_remove) preserving the input order, so log lines read in the
    same order as the playlist.
    """
    desired_set = set(desired)
    current_set = set(current)
    to_add = [key for key in desired if key not in current_set]
    to_remove = [key for key in current if key not in desired_set]
    return to_add, to_remove


# ---------------------------------------------------------------------------
# Plex adapters — everything that touches the network lives below this line
# ---------------------------------------------------------------------------


def with_retries[T](
    action: Callable[[], T],
    description: str,
    reason: str = "servidor-inacessivel",
) -> T:
    """Run a read against Plex, retrying transient failures with backoff.

    Only idempotent reads go through here. Writes (addItems / removeItems / delete) are
    never retried without re-reading the state first, or the effect gets duplicated.

    Unauthorized is re-raised immediately: retrying a bad token only hammers the API.
    Note the except order — Unauthorized is a subclass of BadRequest, so catching
    BadRequest first would swallow authentication errors and destroy the error policy.
    """
    last_error: Exception | None = None
    for attempt, delay in enumerate(RETRY_BACKOFF_SECONDS, start=1):
        try:
            return action()
        except Unauthorized:
            raise
        except (requests.RequestException, BadRequest) as exc:
            last_error = exc
            if attempt < len(RETRY_BACKOFF_SECONDS):
                log.warning(
                    "%s falhou (tentativa %d/%d): %s — nova tentativa em %ds",
                    description,
                    attempt,
                    len(RETRY_BACKOFF_SECONDS),
                    exc,
                    delay,
                )
                time.sleep(delay)
            else:
                log.warning(
                    "%s falhou (tentativa %d/%d): %s",
                    description,
                    attempt,
                    len(RETRY_BACKOFF_SECONDS),
                    exc,
                )
    raise TransientError(
        f"{description} falhou depois de {len(RETRY_BACKOFF_SECONDS)} tentativas: {last_error}",
        reason=reason,
        attempts=len(RETRY_BACKOFF_SECONDS),
    )


def connect(cfg: Config) -> tuple[MyPlexAccount, PlexServer]:
    """Authenticate and reach the server.

    The server's access token is always resolved through account.resource(name), even
    when PLEX_BASEURL is set: PLEX_BASEURL overrides only the URL used to reach the
    server, never the identity used to talk to it.
    """
    account = with_retries(lambda: MyPlexAccount(token=cfg.token), "autenticacao")

    try:
        resource = with_retries(
            lambda: account.resource(cfg.server_name),
            f"resolucao do servidor {cfg.server_name}",
        )
    except NotFound as exc:
        raise ConfigError(
            f"PLEX_SERVER_NAME: o servidor {cfg.server_name!r} nao existe nesta conta"
        ) from exc

    if cfg.baseurl:
        server = with_retries(
            lambda: PlexServer(cfg.baseurl, resource.accessToken or cfg.token),
            f"ligacao a {cfg.baseurl}",
        )
    else:
        server = with_retries(lambda: resource.connect(), f"ligacao ao servidor {cfg.server_name}")
    return account, server


def resolve_sections(server: PlexServer, names: Sequence[str]) -> list:
    """The show sections to search in: the configured ones, or every show section."""
    all_sections = with_retries(lambda: server.library.sections(), "leitura das bibliotecas")
    show_sections = [section for section in all_sections if section.type == "show"]

    if not names:
        if not show_sections:
            raise ConfigError("o servidor nao tem nenhuma biblioteca de series")
        return show_sections

    # Names are compared trimmed and case-insensitively, as documented: the user types
    # these by hand and "tv shows" must not be a configuration error.
    by_name = {section.title.strip().casefold(): section for section in show_sections}
    missing = [name for name in names if name.strip().casefold() not in by_name]
    if missing:
        available = ", ".join(sorted(s.title for s in show_sections)) or "(nenhuma)"
        raise ConfigError(
            f"TV_LIBRARY aponta para bibliotecas inexistentes: {', '.join(missing)}. "
            f"Bibliotecas de series disponiveis: {available}"
        )
    return [by_name[name.strip().casefold()] for name in names]


def read_watchlist(account: MyPlexAccount) -> list:
    """Every show on the watchlist.

    maxresults is deliberately not passed: plexapi paginates internally until the
    results are exhausted, and passing maxresults is the only way to truncate by
    accident.
    """
    try:
        shows = with_retries(
            lambda: account.watchlist(libtype="show"),
            "leitura da watchlist",
            reason="watchlist-inacessivel",
        )
    except TransientError:
        # Before accepting "transient", confirm the account still resolves against
        # plex.tv. It is not verified that Discover answers 401 with an invalid token,
        # so this call is the unambiguous signal.
        revalidate_account(account)
        raise
    log.debug("watchlist: %d series lidas (paginacao interna do plexapi)", len(shows))
    return shows


def revalidate_account(account: MyPlexAccount) -> None:
    """Light call to plex.tv used to tell an authentication failure from a transient one.

    Raises Unauthorized when the token no longer resolves. Anything else is
    inconclusive and left to the caller's original classification.
    """
    try:
        alive = account.ping()
    except Unauthorized:
        raise
    except Exception as exc:  # noqa: BLE001 — inconclusive, never fatal
        log.debug("revalidacao da conta inconclusiva: %s", exc)
        return
    if not alive:
        raise Unauthorized("a conta deixou de responder em plex.tv com este token")


def match_show(server: PlexServer, item, section_ids: set[int]) -> tuple[object | None, str]:
    """Map a watchlist item to the show in the library, exactly — never inferred.

    Watchlist items live in Plex's Discover service and carry a global identity
    (plex://show/...) unrelated to the server-local ratingKey, so the lookup is by
    GUID. library.search covers every section, so results are filtered down to the
    configured ones afterwards.

    There is deliberately no fallback: matching by external ids (tmdb/tvdb/imdb) is out
    of scope in v1, and matching by title is never acceptable — putting the wrong show
    in the playlist is worse than putting none. A show that does not match is normal and
    expected (it is simply not on the server yet).

    Returns (show or None, method used).
    """
    try:
        results = with_retries(
            lambda: server.library.search(guid=item.guid, libtype="show"),
            f"consulta por guid {item.guid}",
        )
    except NotFound:
        results = []

    candidates = [
        show for show in results if getattr(show, "librarySectionID", None) in section_ids
    ]

    if not candidates:
        return None, "nenhum"

    if len(candidates) > 1:
        described = ", ".join(
            f"ratingKey={show.ratingKey} secao={getattr(show, 'librarySectionID', '?')}"
            for show in candidates
        )
        chosen = max(candidates, key=lambda show: show.leafCount or 0)

        # A show existing in more than one section is the norm on servers that keep
        # separate HD, 4K and Remux libraries, so a WARNING per duplicate would drown
        # the warnings that matter. Plex syncs watch state by GUID across libraries, so
        # the copies normally agree and the choice cannot change the outcome — that case
        # is DEBUG. It is only worth a WARNING when the copy we picked carries *less*
        # progress than another, because then the chosen episode may be wrong.
        def progress(show) -> int:
            return getattr(show, "viewedLeafCount", None) or 0

        best_progress = max(candidates, key=progress)
        picked_less_progress = progress(chosen) < progress(best_progress)

        if picked_less_progress:
            log.warning(
                "serie duplicada com progresso divergente: %s (%s) — escolhido "
                "ratingKey=%s com %s episodios e %s vistos, mas ratingKey=%s tem %s vistos",
                item.title,
                described,
                chosen.ratingKey,
                chosen.leafCount,
                chosen.viewedLeafCount,
                best_progress.ratingKey,
                best_progress.viewedLeafCount,
            )
        else:
            log.debug(
                "serie duplicada na biblioteca: %s (%s) — escolhido ratingKey=%s com "
                "%s episodios (progresso coincidente, escolha inocua)",
                item.title,
                described,
                chosen.ratingKey,
                chosen.leafCount,
            )
        return chosen, "guid"

    return candidates[0], "guid"


def _to_ref(episode, show_title: str) -> EpisodeRef | None:
    """Flatten a plexapi Episode.

    Reads the season through the seasonNumber property, never through raw parentIndex:
    parentIndex is None on libraries that hide seasons within the show (skipParent), and
    seasonNumber falls back to the season object in that case. Using parentIndex
    directly would silently drop every episode of such a show.

    Returns None when the numbering is unusable, since ordering would be undefined.
    """
    season = getattr(episode, "seasonNumber", None)
    number = getattr(episode, "index", None)
    if not isinstance(season, int) or not isinstance(number, int):
        log.debug(
            "episodio sem numeracao utilizavel em %s (ratingKey %s) — ignorado",
            show_title,
            getattr(episode, "ratingKey", "?"),
        )
        return None

    aired = getattr(episode, "originallyAvailableAt", None)
    if isinstance(aired, datetime):
        aired = aired.date()
    if aired is None:
        # DEBUG, not WARNING: this runs for every watched and unwatched episode of every
        # show, so a series with undated episodes produced dozens of identical warnings
        # per iteration. It only has consequences for the episode actually chosen, and
        # only when ordering by air date — which is where the WARNING now lives.
        log.debug(
            "episodio sem data de estreia: %s S%02dE%02d",
            show_title,
            season,
            number,
        )

    return EpisodeRef(
        rating_key=int(episode.ratingKey),
        show_title=show_title,
        season=season,
        episode=number,
        title=getattr(episode, "title", "") or "",
        aired=aired,
    )


def _refs(episodes: Iterable, show_title: str) -> list[EpisodeRef]:
    return [ref for ref in (_to_ref(ep, show_title) for ep in episodes) if ref]


def episode_state(show) -> tuple[EpisodeRef | None, list[EpisodeRef], list[EpisodeRef]]:
    """Read what is needed to choose this show's episode: On Deck, watched, unwatched.

    unwatched() filters by viewCount=0, so an episode left half-played counts as
    pending — which is what the spec requires, with no viewOffset handling of our own.
    """
    title = show.title
    on_deck_raw = with_retries(lambda: show.onDeck(), f"onDeck de {title}")
    watched = _refs(with_retries(lambda: show.watched(), f"vistos de {title}"), title)
    unwatched = _refs(with_retries(lambda: show.unwatched(), f"pendentes de {title}"), title)
    on_deck = _to_ref(on_deck_raw, title) if on_deck_raw is not None else None
    return on_deck, watched, unwatched


# ---------------------------------------------------------------------------
# Playlist reconciliation
# ---------------------------------------------------------------------------


def find_playlist(server: PlexServer, name: str):
    """Resolve the output playlist by exact title, case-insensitively.

    Not plex.playlist(name): that one silently returns the first of several homonymous
    playlists, and the Plex server does allow duplicates. Alternating between two
    playlists would make the script write on every iteration. Not
    plex.playlists(title=...) alone either: that is a partial server-side match and
    would pick up a playlist called "Pendentes antigas" by accident.

    Raises ConfigError when more than one playlist has the title — nothing is touched.
    """
    matches = with_retries(
        lambda: server.playlists(title=name, title__iexact=name),
        f"leitura das playlists com o titulo {name!r}",
    )
    if len(matches) > 1:
        keys = ", ".join(str(playlist.ratingKey) for playlist in matches)
        raise ConfigError(
            f"PLAYLIST_NAME: existem {len(matches)} playlists com o titulo {name!r} "
            f"(ratingKey {keys}). Nenhuma foi tocada — apagar ou renomear as duplicadas.",
            reason="playlists-homonimas",
        )
    return matches[0] if matches else None


def guard_playlist(playlist, name: str) -> None:
    """A smart playlist is a configuration error, not something to work around.

    addItems, removeItems and moveItem all raise BadRequest on smart playlists, and the
    check is client-side, so verifying it costs nothing.
    """
    if playlist is not None and playlist.smart:
        raise ConfigError(
            f"PLAYLIST_NAME: a playlist {name!r} (ratingKey {playlist.ratingKey}) e smart "
            "e nao pode ser reconciliada. Escolher outro PLAYLIST_NAME ou converter a "
            "playlist na app. Nada foi alterado.",
            reason="playlist-smart",
        )


@dataclass(frozen=True)
class EmptyDesiredContext:
    """What the deletion gate needs to know. Deleting the playlist is the only
    irreversible operation in the script, so it is never inferred from a single empty
    read."""

    watchlist_count: int
    matched: int
    consecutive_empty: int


@dataclass
class ReconcileResult:
    added: int = 0
    removed: int = 0
    playlist_size: int = 0
    deleted: bool = False
    created: bool = False
    unchanged: bool = False


def _foreign_items(items: Sequence[object]) -> list[object]:
    """Items in the playlist that are not episodes: movies, tracks, anything the user
    put there by hand."""
    return [item for item in items if getattr(item, "type", None) != "episode"]


def _deletion_blocked_reason(
    playlist, items: Sequence[object], ctx: EmptyDesiredContext
) -> str | None:
    """Why the playlist must not be deleted, or None when deletion is authorised.

    An empty desired set can mean "nothing left to watch" or it can mean "the read
    failed and came back looking empty". The second must never delete anything.
    """
    if ctx.watchlist_count > 0 and ctx.matched == 0:
        return (
            f"a watchlist tem {ctx.watchlist_count} series e nenhuma emparelhou — "
            "provavel problema de agente de metadados, playlist mantida"
        )
    marker = (getattr(playlist, "summary", "") or "").strip()
    if marker != PLAYLIST_SUMMARY_MARKER and _foreign_items(items):
        return (
            "a playlist tem itens que nao sao episodios e nao foi criada por este "
            "script — playlist mantida"
        )
    return None


def _handle_empty_desired(
    cfg: Config, playlist, ctx: EmptyDesiredContext, result: ReconcileResult
) -> ReconcileResult:
    """Nothing is pending. Every branch here defaults to leaving the playlist alone."""
    if playlist is None:
        log.info("sem alteracoes (nada pendente, playlist inexistente)")
        result.unchanged = True
        return result

    items = with_retries(lambda: playlist.items(), f"leitura dos itens de {cfg.playlist_name}")
    result.playlist_size = len(items)

    blocked = _deletion_blocked_reason(playlist, items, ctx)
    if blocked is not None:
        log.warning("eliminacao da playlist %s bloqueada: %s", cfg.playlist_name, blocked)
        result.unchanged = True
        return result

    if ctx.consecutive_empty < EMPTY_ITERATIONS_BEFORE_DELETE:
        log.info("playlist vazia confirmada na proxima iteracao")
        result.unchanged = True
        return result

    if cfg.dry_run:
        log.info("[dry-run] apagaria a playlist %s (nada pendente)", cfg.playlist_name)
        result.deleted = True
        result.playlist_size = 0
        return result

    playlist.delete()
    log.info("playlist %s apagada (nada pendente)", cfg.playlist_name)
    result.deleted = True
    result.playlist_size = 0
    return result


def _create_playlist(
    server: PlexServer,
    cfg: Config,
    desired: Sequence[EpisodeRef],
    episodes_by_key: dict[int, object],
    result: ReconcileResult,
) -> ReconcileResult:
    """Create the playlist with the ORDER ordering. Never called with an empty list:
    Playlist.create raises BadRequest client-side on items=[]."""
    result.added = len(desired)
    result.playlist_size = len(desired)

    if cfg.dry_run:
        for ref in desired:
            log.info("[dry-run] + %s", ref)
        log.info(
            "[dry-run] criaria a playlist %s com %d episodios",
            cfg.playlist_name,
            len(desired),
        )
        return result

    from plexapi.playlist import Playlist

    # No smart=True: the default path sends smart=0 explicitly.
    playlist = Playlist.create(
        server, cfg.playlist_name, items=[episodes_by_key[ref.rating_key] for ref in desired]
    )
    try:
        playlist.editSummary(PLAYLIST_SUMMARY_MARKER)
    except (BadRequest, NotFound, requests.RequestException) as exc:
        # The marker is one of the two conditions that authorise deletion later, so its
        # absence is worth a WARNING — but it is not worth failing the iteration.
        log.warning("nao foi possivel escrever o marcador na playlist: %s", exc)

    for ref in desired:
        log.info("+ %s", ref)
    log.info("playlist %s criada com %d episodios", cfg.playlist_name, len(desired))
    result.created = True
    return result


def _apply_changes(
    playlist,
    to_add: Sequence[int],
    to_remove: Sequence[int],
    current_keys: Sequence[int],
    current_by_key: dict[int, object],
    episodes_by_key: dict[int, object],
) -> None:
    """Write the diff to the playlist, in place.

    Default order is removeItems -> reload -> addItems -> reload. removeItems resolves
    the playlistItemID from playlist.items(), a cache invalidated only by reload(), and
    that resolution is reliable while the cache still predates the mutation.

    The order is inverted in exactly one case: a total replacement, where everything
    currently in the playlist goes out and something else comes in (what happens when
    the user finishes several shows at once). Removing first would leave the playlist
    transitorily empty, and it is not verified that the Plex server keeps a playlist
    with zero items. The intermediate reload() is what makes the inversion safe.
    """
    replaces_everything = bool(to_remove) and set(to_remove) == set(current_keys)
    add_first = replaces_everything and bool(to_add)

    def add() -> None:
        if not to_add:
            return
        playlist.addItems([episodes_by_key[key] for key in to_add])
        playlist.reload()

    def remove() -> None:
        if not to_remove:
            return
        for key in to_remove:
            try:
                playlist.removeItems(current_by_key[key])
            except NotFound:
                # Idempotent no-op: the item is already gone, which is the desired state.
                log.debug("item %s ja nao estava na playlist", key)
        playlist.reload()

    if add_first:
        log.debug("substituicao total: addItems antes de removeItems")
        add()
        remove()
    else:
        remove()
        add()


def reconcile_playlist(
    server: PlexServer,
    cfg: Config,
    desired: Sequence[EpisodeRef],
    episodes_by_key: dict[int, object],
    ctx: EmptyDesiredContext,
) -> ReconcileResult:
    """Converge the playlist on the desired set, in place.

    The chain below is ordered and mutually exclusive: each branch ends the step.
    Without that precedence, "empty desired set and no playlist" falls into two branches
    at once and tries to delete a playlist that does not exist.

    Never delete and recreate: recreating assigns a new ratingKey, and a playlist pinned
    to the sidebar would break on every content change. addItems/removeItems operate on
    the existing playlist and preserve the ratingKey.
    """
    result = ReconcileResult()
    playlist = find_playlist(server, cfg.playlist_name)
    guard_playlist(playlist, cfg.playlist_name)

    desired_keys = [ref.rating_key for ref in desired]

    if not desired_keys:
        return _handle_empty_desired(cfg, playlist, ctx, result)

    if playlist is None:
        return _create_playlist(server, cfg, desired, episodes_by_key, result)

    current_items = with_retries(
        lambda: playlist.items(), f"leitura dos itens de {cfg.playlist_name}"
    )
    current_keys = [int(item.ratingKey) for item in current_items]
    current_by_key = {int(item.ratingKey): item for item in current_items}

    foreign = _foreign_items(current_items)
    if foreign:
        log.warning(
            "a playlist %s tem %d itens que nao sao episodios — apropriada mas nunca apagada",
            cfg.playlist_name,
            len(foreign),
        )

    log.debug("conjunto desejado: %s", sorted(desired_keys))
    log.debug("conjunto actual:   %s", sorted(current_keys))

    to_add, to_remove = reconcile_plan(desired_keys, current_keys)

    if not to_add and not to_remove:
        log.info("sem alteracoes")
        result.unchanged = True
        result.playlist_size = len(current_keys)
        return result

    by_ref = {ref.rating_key: ref for ref in desired}
    prefix = "[dry-run] " if cfg.dry_run else ""

    for key in to_remove:
        item = current_by_key[key]
        label = f"{getattr(item, 'grandparentTitle', '?')} {getattr(item, 'seasonEpisode', '')}"
        log.info("%s- %s", prefix, label.strip())
    for key in to_add:
        log.info("%s+ %s", prefix, by_ref[key])

    # The counts are the effective ones, or the predicted ones under DRY_RUN.
    result.added = len(to_add)
    result.removed = len(to_remove)
    result.playlist_size = len(current_keys) + len(to_add) - len(to_remove)

    if not cfg.dry_run:
        _apply_changes(playlist, to_add, to_remove, current_keys, current_by_key, episodes_by_key)

    return result


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


def notify(cfg: Config, kind: str, message: str) -> bool:
    """POST a JSON payload on authentication and configuration errors only.

    Transient errors are never notified: the first network blip at three in the morning
    is when notifications get switched off, and then the ones that matter are lost.
    A failing webhook must never bring the loop down.

    Returns True only when the endpoint answered 2xx. The caller uses that to decide
    whether the "already notified" flag can be set: marking it on the attempt would mean
    an unreachable Home Assistant costs the user the only notification there is.
    """
    if not cfg.notify_webhook_url:
        return False
    payload = {
        "level": "error",
        "kind": kind,
        "message": message,
        "host": "plex-pendentes",
    }
    for attempt in range(1, WEBHOOK_MAX_ATTEMPTS + 1):
        try:
            response = requests.post(
                cfg.notify_webhook_url, json=payload, timeout=WEBHOOK_TIMEOUT_SECONDS
            )
        except requests.RequestException as exc:
            log.warning(
                "falha ao enviar a notificacao (tentativa %d/%d): %s",
                attempt,
                WEBHOOK_MAX_ATTEMPTS,
                exc,
            )
            continue
        if 200 <= response.status_code < 300:
            return True
        log.warning(
            "o webhook respondeu %d (tentativa %d/%d)",
            response.status_code,
            attempt,
            WEBHOOK_MAX_ATTEMPTS,
        )
    return False


# ---------------------------------------------------------------------------
# One iteration
# ---------------------------------------------------------------------------


@dataclass
class Summary:
    watchlist: int = 0
    matched: int = 0
    pending: int = 0
    playlist: int = 0
    added: int = 0
    removed: int = 0
    duration: float = 0.0

    def line(self) -> str:
        return (
            f"resumo: watchlist={self.watchlist} emparelhadas={self.matched} "
            f"pendentes={self.pending} playlist={self.playlist} "
            f"+{self.added} -{self.removed} duracao={self.duration:.1f}s"
        )


def failure_line(reason: str, duration: float, attempts: int | None = None) -> str:
    """The canonical summary line for an iteration that did not complete.

    Same `resumo:` prefix as the successful one, so a single grep still follows months of
    history, and a stable slug in `motivo` so the grep can be narrowed.
    """
    parts = [f"resumo: estado=falha motivo={reason}"]
    if attempts is not None:
        parts.append(f"tentativas={attempts}")
    parts.append(f"duracao={duration:.1f}s")
    return " ".join(parts)


def auth_wait_line(remaining_seconds: int) -> str:
    """Sign of life during the authentication backoff. Without it there are six silent
    hours, and a silent container is indistinguishable from a dead one."""
    return f"resumo: estado=espera-auth restante={remaining_seconds / 3600:.0f}h"


@dataclass
class LoopState:
    """The only things that survive between iterations, and none of them is a domain
    object: a Show carried over would have viewCount frozen at fetch time and the
    playlist would stop reacting to what the user watched."""

    first_iteration: bool = True
    #: Consecutive iterations with an empty desired set, for the deletion gate.
    consecutive_empty: int = 0
    #: Consecutive iterations where the watchlist failed or came back empty with the
    #: server reachable, for the authentication suspicion heuristic.
    suspicious_watchlist: int = 0
    #: Whether the single authentication notification has already been delivered (2xx).
    auth_notified: bool = False


def _evaluate_show(cfg: Config, server: PlexServer, item, show, method: str) -> EpisodeRef | None:
    """Choose this show's episode and write its DEBUG line.

    The exclusion reason is the single most useful DEBUG field: without it, "my show is
    missing" means reading code.
    """
    del server
    on_deck, watched, unwatched = episode_state(show)
    episode = choose_episode(on_deck, watched, unwatched, cfg.include_specials)

    log.debug(
        "%s | guid=%s | emparelhamento=%s | librarySectionID=%s | ratingKey=%s | "
        "episodios=%s | nao vistos=%s | mais alto visto=%s | escolhido=%s%s",
        item.title,
        item.guid,
        method,
        getattr(show, "librarySectionID", "?"),
        show.ratingKey,
        len(watched) + len(unwatched),
        len(unwatched),
        highest_watched(watched, cfg.include_specials),
        episode.code if episode else "nenhum",
        ""
        if episode
        else f" | motivo={exclusion_reason(on_deck, watched, unwatched, cfg.include_specials)}",
    )
    if episode is None:
        return None
    return episode


def run_once(cfg: Config, state: LoopState) -> Summary:
    started = time.monotonic()
    summary = Summary()

    account, server = connect(cfg)
    sections = resolve_sections(server, cfg.tv_libraries)
    section_ids = {section.key for section in sections}
    if state.first_iteration:
        log.info(
            "servidor: %s | bibliotecas: %s",
            server.friendlyName,
            ", ".join(section.title for section in sections),
        )

    watchlist = read_watchlist(account)
    summary.watchlist = len(watchlist)
    # The server answered, so an empty watchlist here is either genuine or a silent
    # Discover failure. The heuristic in the loop tells them apart over time.
    state.suspicious_watchlist = state.suspicious_watchlist + 1 if not watchlist else 0

    chosen: list[EpisodeRef] = []
    episodes_by_key: dict[int, object] = {}
    unmatched: list[str] = []
    failures = 0

    for item in watchlist:
        try:
            show, method = match_show(server, item, section_ids)
            if show is None:
                unmatched.append(item.title)
                log.info("%s ainda nao esta na biblioteca — ignorada", item.title)
                log.debug("%s | guid=%s | emparelhamento=nenhum", item.title, item.guid)
                continue
            summary.matched += 1

            episode = _evaluate_show(cfg, server, item, show, method)
            if episode is None:
                continue

            summary.pending += 1
            chosen.append(episode)
            if episode.rating_key not in episodes_by_key:
                episodes_by_key[episode.rating_key] = _fetch_episode(show, episode)
        except (Unauthorized, ConfigError):
            raise
        except Exception:  # noqa: BLE001 — one bad show marks the iteration partial
            failures += 1
            log.warning("falha ao avaliar %s — iteracao marcada como parcial", item.title)
            log.debug("detalhe da falha em %s", item.title, exc_info=True)

    if state.first_iteration:
        log.info(
            "diagnostico de arranque: %d series na watchlist, %d emparelhadas, %d nao emparelhadas",
            summary.watchlist,
            summary.matched,
            len(unmatched),
        )
    if summary.watchlist > 0 and summary.matched == 0:
        log.warning(
            "zero series emparelhadas de %d. Causa provavel: a biblioteca nao usa o "
            "agente Plex TV Series — com agentes antigos ou de terceiros a watchlist "
            "nao suporta conteudo do servidor. Confirmar com o administrador. "
            "A playlist nao vai ser tocada.",
            summary.watchlist,
        )

    if failures:
        # A read failure must never destroy output: the show that failed is simply
        # missing from the desired set, and comparing sets would remove its episode.
        log.warning(
            "iteracao parcial: %d serie(s) falharam — reconciliacao abortada, playlist intacta",
            failures,
        )
        raise PartialIterationError(failures)

    warn_about_missing_air_dates(chosen, cfg.order)
    desired = sort_episodes(chosen, cfg.order)
    state.consecutive_empty = state.consecutive_empty + 1 if not desired else 0

    result = reconcile_playlist(
        server,
        cfg,
        desired,
        episodes_by_key,
        EmptyDesiredContext(
            watchlist_count=summary.watchlist,
            matched=summary.matched,
            consecutive_empty=state.consecutive_empty,
        ),
    )
    summary.playlist = result.playlist_size
    summary.added = result.added
    summary.removed = result.removed
    summary.duration = time.monotonic() - started

    budget = slow_iteration_budget(summary.matched)
    if summary.duration > budget:
        log.warning(
            "iteracao lenta: %.1fs para %d series (orcamento %.0fs)",
            summary.duration,
            summary.matched,
            budget,
        )

    return summary


def _fetch_episode(show, ref: EpisodeRef):
    """The plexapi object for the chosen episode, needed for addItems/create."""
    return with_retries(
        lambda: show.episode(season=ref.season, episode=ref.episode),
        f"leitura de {ref.show_title} {ref.code}",
    )


# ---------------------------------------------------------------------------
# Lock, healthcheck, loop
# ---------------------------------------------------------------------------


def acquire_lock() -> object | None:
    """Guard against two concurrent runs. Redundant for a single loop, but a manual run
    alongside the container would otherwise fight over the playlist.

    flock, never file existence and never a PID file: the kernel releases a flock when
    the process dies, however it dies, so killing the container mid-write leaves no
    stale lock behind. /tmp survives a restart with `restart: unless-stopped`, so an
    existence-based lock would block the script forever.

    Returns None when the lock is already held — that is not an error, so the caller
    exits with code 0.
    """
    # Deliberately not a context manager: the lock has to stay held for the lifetime of
    # the process, so the handle outlives this function.
    handle = open(LOCK_PATH, "w")  # noqa: SIM115
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


def mark_success() -> None:
    """Timestamp for the HEALTHCHECK. Ephemeral: if it disappears the script behaves
    identically."""
    try:
        with open(LAST_SUCCESS_PATH, "w") as handle:
            handle.write(datetime.now(UTC).isoformat())
    except OSError as exc:
        log.warning("nao foi possivel escrever %s: %s", LAST_SUCCESS_PATH, exc)


#: Set by the signal handlers. As PID 1 in a container Python does not apply the default
#: signal dispositions: without an explicit handler SIGTERM is *ignored*, docker stop
#: waits 10 s and then SIGKILLs — possibly in the middle of a write sequence.
_stop = threading.Event()


def _handle_signal(signum: int, frame: FrameType | None) -> None:
    del frame
    _stop.set()
    log.info("sinal %s recebido — a terminar depois desta iteracao", signum)


def sleep_until_due(seconds: int, notice: Callable[[int], None] | None = None) -> None:
    """Sleep in short slices, checking the stop flag between them.

    A single wait of INTERVAL_MINUTES (6 h by default) means docker stop takes the full
    10 s grace period and then kills the process. The optional notice callback receives
    the remaining seconds roughly once an hour, for the authentication sign of life.
    """
    remaining = seconds
    since_notice = 0
    while remaining > 0 and not _stop.is_set():
        slice_seconds = min(SLEEP_SLICE_SECONDS, remaining)
        if _stop.wait(slice_seconds):
            return
        remaining -= slice_seconds
        since_notice += slice_seconds
        if notice is not None and since_notice >= 3600 and remaining > 0:
            notice(remaining)
            since_notice = 0


def main() -> int:
    try:
        cfg = load_config(dict(os.environ))
    except ConfigError as exc:
        logging.basicConfig(
            stream=sys.stdout,
            level=logging.INFO,
            format="%(asctime)s %(levelname)-5s [" + LOGGER_NAME + "] %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%SZ",
        )
        logging.getLogger(LOGGER_NAME).error("configuracao invalida: %s", exc)
        return EXIT_CONFIG_ERROR

    setup_logging(cfg.log_level, cfg.token)

    import plexapi

    # Every value of §7 already normalised: it is the only way for the user to see that
    # DRY_RUN=falso was rejected instead of silently interpreted.
    log.info(
        "arranque: versao %s | plexapi %s | servidor %r | baseurl %s | playlist %r | "
        "bibliotecas %s | intervalo %d min | include_specials %s | ordem %s | "
        "dry_run %s | log_level %s | webhook %s | token presente (%d caracteres)",
        VERSION,
        plexapi.VERSION,
        cfg.server_name,
        cfg.baseurl or "(ligacao resolvida pela conta)",
        cfg.playlist_name,
        ", ".join(cfg.tv_libraries) or "autodetetar",
        cfg.interval_seconds // 60,
        cfg.include_specials,
        cfg.order,
        cfg.dry_run,
        cfg.log_level,
        "configurado" if cfg.notify_webhook_url else "nao configurado",
        len(cfg.token),
    )

    lock = acquire_lock()
    if lock is None:
        log.info("outra execucao em curso, a sair")
        return 0

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    state = LoopState()

    while not _stop.is_set():
        started = time.monotonic()
        auth_wait = False

        try:
            summary = run_once(cfg, state)
            log.info("%s", summary.line())
            mark_success()
            state.auth_notified = False

        except ConfigError as exc:
            # The only case where terminating is right: nothing changes without human
            # intervention, and the container should be visibly stopped.
            log.error("configuracao invalida: %s", exc)
            if exc.reason is not None:
                log.info("%s", failure_line(exc.reason, time.monotonic() - started))
            notify(cfg, "config", f"Configuracao invalida: {exc}")
            return EXIT_CONFIG_ERROR

        except Unauthorized as exc:
            log.error("autenticacao falhada: %s — playlist intacta", exc)
            _notify_auth_once(cfg, state, "auth", "Token invalido (401). Regenerar e reiniciar.")
            auth_wait = True

        except IterationFailed as exc:
            log.warning("%s — playlist intacta, nova tentativa na proxima iteracao", exc)
            log.info("%s", failure_line(exc.reason, time.monotonic() - started, exc.attempts))
            if exc.reason == "watchlist-inacessivel":
                # The server answered before the watchlist read was attempted, so this
                # counts towards the authentication suspicion heuristic.
                state.suspicious_watchlist += 1

        except Exception:  # noqa: BLE001 — the loop must never die on one show's bug
            log.error("excecao inesperada", exc_info=True)
            log.info("%s", failure_line("excecao-inesperada", time.monotonic() - started))

        if not auth_wait and state.suspicious_watchlist >= AUTH_SUSPICION_ITERATIONS:
            auth_wait = _escalate_auth_suspicion(cfg, state)

        state.first_iteration = False
        if _stop.is_set():
            break

        if auth_wait:
            log.error(
                "a aguardar %d horas antes de tentar de novo — playlist intacta",
                AUTH_BACKOFF_SECONDS // 3600,
            )
            log.info("%s", auth_wait_line(AUTH_BACKOFF_SECONDS))
            sleep_until_due(
                AUTH_BACKOFF_SECONDS,
                notice=lambda remaining: log.info("%s", auth_wait_line(remaining)),
            )
        else:
            sleep_until_due(cfg.interval_seconds)

    return 0


def _notify_auth_once(cfg: Config, state: LoopState, kind: str, message: str) -> None:
    """Notify an authentication problem at most once per process life.

    The flag lives in memory, so a container restart can produce a second notification
    for the same problem. That is an accepted limitation: persisting it would mean
    persisting state. What the flag guarantees is that there is no notification *per
    iteration*.
    """
    if state.auth_notified:
        return
    state.auth_notified = notify(cfg, kind, message)


def _escalate_auth_suspicion(cfg: Config, state: LoopState) -> bool:
    """Reclassify a run of watchlist failures as suspected authentication.

    It is not verified that Discover answers 401 with an invalid token. If it answers 400
    or an empty body instead, the failure looks transient forever: never notified, never
    backed off, hammering the API at every interval. Three consecutive iterations with the
    server reachable are enough to say so out loud.
    """
    log.error(
        "suspeita de autenticacao: %d iteracoes consecutivas sem conseguir ler a watchlist "
        "com o servidor acessivel",
        state.suspicious_watchlist,
    )
    _notify_auth_once(
        cfg,
        state,
        "auth-suspeita",
        "A watchlist falhou ou veio vazia em 3 iteracoes seguidas com o servidor "
        "acessivel. Confirmar que PLEX_TOKEN e um token de conta e regenera-lo.",
    )
    return True


if __name__ == "__main__":
    sys.exit(main())
