"""Plex Watchlist Maintainer — keeps the Plex watchlist showing only what is left to watch.

The watchlist is the output of this program. An item with nothing left to watch comes out;
an item that gains something to watch goes back in; an item the user removed by hand never
comes back until they add it again.

That last rule is why there is a state file: the script has to keep looking at items that
are no longer in the watchlist, and it has to be able to tell its own removals from the
user's. See sync.py for the decision, which is pure, and docs/ for the rest.

An item is a show or a movie. Only four places care which: the section resolution, the
library lookup's `libtype`, the verdict, and the type recorded in the state. See ADR-013.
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
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from types import FrameType

import requests
from plexapi.exceptions import BadRequest, NotFound, Unauthorized
from plexapi.myplex import MyPlexAccount
from plexapi.server import PlexServer

import sync

VERSION = "1.3.3"
LOGGER_NAME = "watchlist"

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
#: per matched item, with a floor for small watchlists.
SLOW_ITERATION_FLOOR_SECONDS = 60
SLOW_ITERATION_SECONDS_PER_ITEM = 2.0

#: Consecutive iterations where the watchlist read fails or comes back empty with the
#: server reachable before the failure is reclassified as suspected authentication.
AUTH_SUSPICION_ITERATIONS = 3

#: Season number of the specials, excluded unless INCLUDE_SPECIALS is set.
SEASON_SPECIALS = 0

LOCK_PATH = "/tmp/plex-watchlist-maintainer.lock"
LAST_SUCCESS_PATH = "/tmp/last_success"

#: The webhook is itself a network call: without an explicit timeout an unreachable
#: Home Assistant blocks the loop indefinitely.
WEBHOOK_TIMEOUT_SECONDS = (5, 5)  # (connect, read)
WEBHOOK_MAX_ATTEMPTS = 2

#: The sleep is sliced so a SIGTERM is noticed in seconds, not after INTERVAL_MINUTES.
SLEEP_SLICE_SECONDS = 5

#: How often, in minutes, to ask the cheap question "has this account watched anything
#: since the last pass?" while waiting for the next full pass.
#:
#: Measured on a 177-show state: a full pass is 289 requests and ~41 s, because every
#: item costs a GUID lookup. This check is a single GET to /status/sessions/history/all
#: with maxresults=1, measured at 76-95 ms. Polling it every minute is 60 requests an
#: hour against the 289 the hourly pass already makes, and it is what takes the delay
#: between finishing a show and it leaving the watchlist from INTERVAL_MINUTES down to
#: about a minute.
DEFAULT_POLL_MINUTES = 1

VALID_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

#: Where the tracked-items state lives. Must be on a volume: without it the script
#: forgets which items it removed, and those items stop coming back.
DEFAULT_STATE_PATH = "/data/state.json"

log = logging.getLogger(LOGGER_NAME)


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ConfigError(Exception):
    """Invalid configuration. Nothing will change without human intervention, so the
    process exits with EXIT_CONFIG_ERROR instead of retrying forever.

    `reason` carries the greppable slug for the `summary: state=failed` line, for the
    configuration errors that are only detectable once the iteration is under way (a
    TV_LIBRARY or MOVIE_LIBRARY naming a library the server does not have, a
    PLEX_SERVER_NAME missing from the account). Configuration errors caught before the
    loop starts have no iteration to summarise and leave it as None.
    """

    def __init__(self, message: str, reason: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason


class IterationFailed(Exception):
    """The iteration could not be completed. The watchlist is left untouched and the
    canonical `summary: state=failed` line is emitted with a greppable reason slug."""

    def __init__(self, message: str, reason: str, attempts: int | None = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.attempts = attempts


class TransientError(IterationFailed):
    """Network, timeout or 5xx failure. Retried on the next iteration; the watchlist is
    left untouched."""


class PartialIterationError(IterationFailed):
    """At least one item failed to be evaluated. The whole plan is abandoned: a read
    failure must never be allowed to remove an item from the watchlist."""

    def __init__(self, failures: int) -> None:
        super().__init__(f"{failures} item(s) could not be evaluated", reason="partial-iteration")
        self.failures = failures


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    token: str
    server_name: str
    baseurl: str | None
    tv_libraries: tuple[str, ...]
    movie_libraries: tuple[str, ...]
    interval_seconds: int
    poll_seconds: int
    include_specials: bool
    state_path: str
    max_removals_per_run: int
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
    raise ConfigError(f"{name} must be true or false, got {raw!r}")


def _env_int(env: dict[str, str], name: str, default: int, minimum: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {value}")
    return value


def _env_names(env: dict[str, str], name: str) -> tuple[str, ...]:
    """A comma-separated list of library titles. Empty means "every library of that
    type", which is the documented default for both TV_LIBRARY and MOVIE_LIBRARY."""
    return tuple(part.strip() for part in env.get(name, "").split(",") if part.strip())


def load_config(env: dict[str, str]) -> Config:
    """Build the configuration from the environment.

    Raises ConfigError for anything that a restart cannot fix.
    """
    token = env.get("PLEX_TOKEN", "").strip()
    if not token:
        raise ConfigError("PLEX_TOKEN is missing")

    # PLEX_SERVER_NAME is required even with PLEX_BASEURL. PLEX_BASEURL only overrides
    # the URL: the access token for a *shared* server still has to be resolved through
    # account.resource(name), and it is not verified that a raw account token
    # authenticates directly against someone else's PMS.
    server_name = env.get("PLEX_SERVER_NAME", "").strip()
    if not server_name:
        raise ConfigError("PLEX_SERVER_NAME is missing (required even with PLEX_BASEURL)")
    baseurl = env.get("PLEX_BASEURL", "").strip().rstrip("/") or None

    libraries = _env_names(env, "TV_LIBRARY")
    movie_libraries = _env_names(env, "MOVIE_LIBRARY")

    log_level = env.get("LOG_LEVEL", "").strip().upper() or "INFO"
    if log_level not in VALID_LOG_LEVELS:
        raise ConfigError(f"LOG_LEVEL must be one of {VALID_LOG_LEVELS}, got {log_level!r}")

    return Config(
        token=token,
        server_name=server_name,
        baseurl=baseurl,
        tv_libraries=libraries,
        movie_libraries=movie_libraries,
        interval_seconds=_env_int(env, "INTERVAL_MINUTES", 360, minimum=1) * 60,
        poll_seconds=_env_int(env, "POLL_MINUTES", DEFAULT_POLL_MINUTES, minimum=1) * 60,
        include_specials=_env_bool(env, "INCLUDE_SPECIALS", False),
        # The state is what lets an item come back, and what tells a hand-removal apart
        # from the script's own. Losing it is not fatal but it does forget which items
        # were taken out — so it belongs on a mounted volume, not in the container.
        state_path=env.get("STATE_PATH", "").strip() or DEFAULT_STATE_PATH,
        max_removals_per_run=_env_int(env, "MAX_REMOVALS_PER_RUN", 25, minimum=0),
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


def slow_iteration_budget(matched_items: int) -> float:
    """How long an iteration may take before it is worth a WARNING.

    Scales with the number of matched items: each one costs at least a GUID lookup, so the
    only meaningful question is whether the server is answering slower than expected *per
    item*. A flat threshold would either fire on every iteration of a large watchlist or
    never fire on a small one — and adding movies roughly doubled the item count, which is
    exactly the kind of change a flat threshold would have turned into permanent noise.
    """
    return max(SLOW_ITERATION_FLOOR_SECONDS, SLOW_ITERATION_SECONDS_PER_ITEM * matched_items)


# ---------------------------------------------------------------------------
# Plex adapters — everything that touches the network lives below this line
# ---------------------------------------------------------------------------


def with_retries[T](
    action: Callable[[], T],
    description: str,
    reason: str = "server-unreachable",
) -> T:
    """Run a read against Plex, retrying transient failures with backoff.

    Only idempotent reads go through here. Watchlist writes are wrapped individually and
    are idempotent by nature (adding what is already there, removing what is already gone,
    both answer BadRequest), so a retry cannot double an effect.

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
                    "%s failed (attempt %d/%d): %s — retrying in %ds",
                    description,
                    attempt,
                    len(RETRY_BACKOFF_SECONDS),
                    exc,
                    delay,
                )
                time.sleep(delay)
            else:
                log.warning(
                    "%s failed (attempt %d/%d): %s",
                    description,
                    attempt,
                    len(RETRY_BACKOFF_SECONDS),
                    exc,
                )
    raise TransientError(
        f"{description} failed after {len(RETRY_BACKOFF_SECONDS)} attempts: {last_error}",
        reason=reason,
        attempts=len(RETRY_BACKOFF_SECONDS),
    )


def connect(cfg: Config) -> tuple[MyPlexAccount, PlexServer]:
    """Authenticate and reach the server.

    The server's access token is always resolved through account.resource(name), even
    when PLEX_BASEURL is set: PLEX_BASEURL overrides only the URL used to reach the
    server, never the identity used to talk to it.
    """
    account = with_retries(lambda: MyPlexAccount(token=cfg.token), "authentication")

    try:
        resource = with_retries(
            lambda: account.resource(cfg.server_name),
            f"resolving server {cfg.server_name}",
        )
    except NotFound as exc:
        raise ConfigError(
            f"PLEX_SERVER_NAME: server {cfg.server_name!r} does not exist on this account"
        ) from exc

    if cfg.baseurl:
        server = with_retries(
            lambda: PlexServer(cfg.baseurl, resource.accessToken or cfg.token),
            f"connecting to {cfg.baseurl}",
        )
    else:
        server = with_retries(lambda: resource.connect(), f"connecting to {cfg.server_name}")
    return account, server


def _sections_of_type(
    all_sections: Sequence, names: Sequence[str], item_type: str, env_var: str
) -> list:
    """The sections of one type to search in: the configured ones, or all of them.

    An empty result is not an error here. A server with no movie library is a perfectly
    good server; it is having neither kind that leaves nothing to do.
    """
    available = [section for section in all_sections if section.type == item_type]
    if not names:
        return available

    # Names are compared trimmed and case-insensitively, as documented: the user types
    # these by hand and "tv shows" must not be a configuration error.
    by_name = {section.title.strip().casefold(): section for section in available}
    missing = [name for name in names if name.strip().casefold() not in by_name]
    if missing:
        listed = ", ".join(sorted(s.title for s in available)) or "(none)"
        raise ConfigError(
            f"{env_var} names libraries that do not exist: {', '.join(missing)}. "
            f"Available {item_type} libraries: {listed}"
        )
    return [by_name[name.strip().casefold()] for name in names]


def resolve_sections(
    server: PlexServer, tv_names: Sequence[str], movie_names: Sequence[str]
) -> dict[str, list]:
    """The library sections to search in, keyed by item type.

    Kept apart rather than merged into one set of ids: the `librarySectionID` filter has
    to be applied against the sections of the item's own type, or a movie could be
    satisfied by whatever a TV section happens to return for its GUID.
    """
    all_sections = with_retries(lambda: server.library.sections(), "reading the libraries")
    resolved = {
        sync.TYPE_SHOW: _sections_of_type(all_sections, tv_names, sync.TYPE_SHOW, "TV_LIBRARY"),
        sync.TYPE_MOVIE: _sections_of_type(
            all_sections, movie_names, sync.TYPE_MOVIE, "MOVIE_LIBRARY"
        ),
    }
    if not any(resolved.values()):
        raise ConfigError("the server has no TV show or movie library")
    return resolved


def read_watchlist(account: MyPlexAccount) -> list:
    """Every item on the watchlist, movies and shows alike.

    libtype is deliberately not passed: watchlist() only sends a `type` parameter when it
    is truthy (myplex.py:961-962), so omitting it returns both kinds in one request. Asking
    for libtype="show" is what made every film on the watchlist invisible to this program.

    maxresults is deliberately not passed either: plexapi paginates internally until the
    results are exhausted, and passing maxresults is the only way to truncate by
    accident.
    """
    try:
        items = with_retries(
            lambda: account.watchlist(),
            "reading the watchlist",
            reason="watchlist-unreachable",
        )
    except TransientError:
        # Before accepting "transient", confirm the account still resolves against
        # plex.tv. It is not verified that Discover answers 401 with an invalid token,
        # so this call is the unambiguous signal.
        revalidate_account(account)
        raise
    log.debug("watchlist: %d items read (plexapi paginates internally)", len(items))
    return items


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
        log.debug("account revalidation inconclusive: %s", exc)
        return
    if not alive:
        raise Unauthorized("the account no longer responds on plex.tv with this token")


def newest_view(server: PlexServer, since: datetime) -> datetime | None:
    """When this account last watched something, if that was after `since`.

    One GET to /status/sessions/history/all, sorted newest first and capped at a single
    result — the cheapest question the server can be asked, and the trigger that lets a
    finished show leave the watchlist in about a minute instead of INTERVAL_MINUTES.

    Deliberately NOT wrapped in with_retries: this runs every POLL_MINUTES and is only an
    accelerator. Retrying with the 5/15/45 s backoff would stretch a one-minute tick past
    a minute and log three warnings per tick while the server is down, to speed up
    something the scheduled pass does anyway. A failed check is skipped, not retried.

    Naive local datetimes throughout, because that is what plexapi hands back: viewedAt
    comes from datetime.fromtimestamp() (utils.py), so comparing it against an aware UTC
    datetime raises TypeError. Both sides are converted in the same process, so the epoch
    arithmetic is consistent whatever the container's timezone.
    """
    entries = server.history(maxresults=1, mindate=since)
    if not entries:
        return None
    return getattr(entries[0], "viewedAt", None)


def _episode_count(candidate) -> int:
    """How much there is to watch. A movie has no leafCount, and it is exactly one thing."""
    return getattr(candidate, "leafCount", None) or 1


def _watched_count(candidate) -> int:
    """How much of it has been watched: watched episodes for a show, plays for a movie."""
    leaves = getattr(candidate, "viewedLeafCount", None)
    if leaves is not None:
        return leaves
    return getattr(candidate, "viewCount", None) or 0


def match_item(
    server: PlexServer, item, section_ids: dict[str, set[int]]
) -> tuple[object | None, str]:
    """Map a watchlist item to the movie or show in the library, exactly — never inferred.

    Watchlist items live in Plex's Discover service and carry a global identity
    (plex://show/..., plex://movie/...) unrelated to the server-local ratingKey, so the
    lookup is by GUID, scoped to the item's own type — which is what plexapi's own
    documentation recommends for this case (myplex.py:949). library.search covers every
    section, so results are filtered down to the configured ones of that type afterwards.

    There is deliberately no fallback: matching by external ids (tmdb/tvdb/imdb) is out
    of scope, and matching by title is never acceptable — judging the wrong item is
    how a watchlist entry gets removed for something someone else watched. An item that
    does not match is normal and expected (it is simply not on the server yet).

    Returns (item or None, method used).
    """
    item_type = getattr(item, "type", None) or sync.TYPE_SHOW
    allowed = section_ids.get(item_type) or set()
    if not allowed:
        # No library of this type is configured, so nothing there could match. Asking the
        # server anyway would be one wasted request per item per pass.
        log.debug("%s: no %s library configured, no verdict", item.title, item_type)
        return None, "none"

    try:
        results = with_retries(
            lambda: server.library.search(guid=item.guid, libtype=item_type),
            f"guid lookup {item.guid}",
        )
    except NotFound:
        results = []

    candidates = [found for found in results if getattr(found, "librarySectionID", None) in allowed]

    if not candidates:
        return None, "none"

    if len(candidates) > 1:
        described = ", ".join(
            f"ratingKey={found.ratingKey} section={getattr(found, 'librarySectionID', '?')}"
            for found in candidates
        )

        # Follow the copy with the most watch progress, deterministically. The user's
        # progress lives on one copy; picking by episode count instead judged an arbitrary
        # library, and on a tie `max` was not stable across passes, so a duplicated item's
        # verdict oscillated and it churned in and out of the watchlist. The -ratingKey
        # tie-break keeps the choice stable when the copies agree. See ADR-015.
        chosen = max(candidates, key=lambda found: (_watched_count(found), -found.ratingKey))

        # Diverging progress means the libraries disagree on what has been watched — a real
        # inconsistency worth a WARNING that names the copy we followed. When they agree the
        # choice is harmless, so it is DEBUG. Both list every ratingKey and section.
        diverges = len({_watched_count(found) for found in candidates}) > 1
        if diverges:
            log.warning(
                "duplicate %s with diverging progress: %s (%s) — followed the most-watched "
                "copy ratingKey=%s (%s watched); the other copies lag and are ignored",
                item_type,
                item.title,
                described,
                chosen.ratingKey,
                _watched_count(chosen),
            )
        else:
            log.debug(
                "duplicate %s in the library: %s (%s) — picked ratingKey=%s "
                "(progress agrees, the choice is harmless)",
                item_type,
                item.title,
                described,
                chosen.ratingKey,
            )
        return chosen, "guid"

    return candidates[0], "guid"


def item_has_pending(found, include_specials: bool) -> bool:
    """Does this item still have anything to watch?

    That is the only question the watchlist rules need — new episodes, old gaps and
    unseen films all count the same.

    A movie is one thing, watched or not: `isPlayed` is `viewCount > 0`
    (mixins/played_unplayed.py:5-7), already on the search result, so it costs no extra
    request. It is also why marking a film unplayed brings it back through rule 2.
    INCLUDE_SPECIALS is about season 0 and has nothing to say about a movie.

    For a show with specials included, leafCount/viewedLeafCount are counters the server
    keeps on the show itself, so this costs no extra request: season 0 is part of what is
    counted and part of what is wanted, and viewed < leaf is exact.

    With specials excluded those counters cannot be trusted, because they include season 0,
    and that distrust runs both ways. viewed < leaf may be a special that must be ignored;
    viewed >= leaf may be a drifted counter masking an unwatched regular episode. So the
    counters do not decide the verdict here at all: the episodes are read every time and
    season 0 filtered out. found.unwatched() reflects each episode's own viewCount, which is
    the only source that stays in step with what the user has actually seen. See ADR-014.
    """
    if getattr(found, "type", None) == sync.TYPE_MOVIE:
        return not found.isPlayed

    if include_specials:
        leaf = getattr(found, "leafCount", None) or 0
        viewed = getattr(found, "viewedLeafCount", None) or 0
        return viewed < leaf

    unwatched = with_retries(lambda: found.unwatched(), f"unwatched episodes of {found.title}")
    return any(getattr(ep, "seasonNumber", None) != SEASON_SPECIALS for ep in unwatched)


def add_to_watchlist(account: MyPlexAccount, items: Sequence) -> None:
    """Put items back. Adding one that is already there raises BadRequest, which is a
    no-op in disguise — the desired state already holds."""
    for item in items:
        try:
            with_retries(lambda i=item: account.addToWatchlist(i), f"adding {item.title}")
        except BadRequest as exc:
            log.debug("%s was already on the watchlist: %s", item.title, exc)


def remove_from_watchlist(account: MyPlexAccount, items: Sequence) -> None:
    """Take items out. Removing one that is already gone raises BadRequest, and that too
    means the desired state already holds."""
    for item in items:
        try:
            with_retries(lambda i=item: account.removeFromWatchlist(i), f"removing {item.title}")
        except BadRequest as exc:
            log.debug("%s was already off the watchlist: %s", item.title, exc)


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
        "host": "plex-watchlist-maintainer",
    }
    for attempt in range(1, WEBHOOK_MAX_ATTEMPTS + 1):
        try:
            response = requests.post(
                cfg.notify_webhook_url, json=payload, timeout=WEBHOOK_TIMEOUT_SECONDS
            )
        except requests.RequestException as exc:
            # Only the type: the message carries the webhook URL, which is a secret.
            log.warning(
                "failed to send the notification (attempt %d/%d): %s",
                attempt,
                WEBHOOK_MAX_ATTEMPTS,
                type(exc).__name__,
            )
            continue
        if 200 <= response.status_code < 300:
            return True
        log.warning(
            "the webhook answered %d (attempt %d/%d)",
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
    tracked: int = 0
    added: int = 0
    removed: int = 0
    dropped: int = 0
    left_finished: int = 0
    deferred: int = 0
    duration: float = 0.0

    def line(self) -> str:
        return (
            f"summary: watchlist={self.watchlist} matched={self.matched} "
            f"pending={self.pending} tracked={self.tracked} "
            f"+{self.added} -{self.removed} dropped={self.dropped} "
            f"left_finished={self.left_finished} deferred={self.deferred} "
            f"duration={self.duration:.1f}s"
        )


def failure_line(reason: str, duration: float, attempts: int | None = None) -> str:
    """The canonical summary line for an iteration that did not complete.

    Same `summary:` prefix as the successful one, so a single grep still follows months of
    history, and a stable slug in `reason` so the grep can be narrowed.
    """
    parts = [f"summary: state=failed reason={reason}"]
    if attempts is not None:
        parts.append(f"attempts={attempts}")
    parts.append(f"duration={duration:.1f}s")
    return " ".join(parts)


def auth_wait_line(remaining_seconds: int) -> str:
    """Sign of life during the authentication backoff. Without it there are six silent
    hours, and a silent container is indistinguishable from a dead one."""
    return f"summary: state=auth-wait remaining={remaining_seconds / 3600:.0f}h"


@dataclass
class LoopState:
    """The only things that survive between iterations, and none of them is a domain
    object: a Show carried over would have viewCount frozen at fetch time and the
    watchlist would stop reacting to what the user watched."""

    first_iteration: bool = True
    #: Consecutive iterations with an empty desired set, for the deletion gate.
    consecutive_empty: int = 0
    #: Consecutive iterations where the watchlist failed or came back empty with the
    #: server reachable, for the authentication suspicion heuristic.
    suspicious_watchlist: int = 0
    #: Whether the single authentication notification has already been delivered (2xx).
    auth_notified: bool = False
    #: Watermark for the watch check: nothing viewed at or before this instant triggers a
    #: pass. Not a domain object — a bare timestamp cannot go stale the way a Show's
    #: viewCount does, which is what the no-carry-over rule exists to prevent.
    last_view: datetime | None = None


def _judge_items(
    cfg: Config,
    server: PlexServer,
    section_ids: dict[str, set[int]],
    wanted: dict[str, sync.ItemRef],
) -> tuple[dict[str, bool | None], dict[str, object], int]:
    """For every guid we care about, does it still have something to watch?

    Returns (verdict per guid, the plexapi object per guid, how many failed to be read).
    A guid that cannot be judged maps to None, and None never causes a write.
    """
    verdicts: dict[str, bool | None] = {}
    objects: dict[str, object] = {}
    failures = 0

    for guid, ref in wanted.items():
        try:
            found, method = match_item(server, _GuidOnly(guid, ref), section_ids)
        except IterationFailed:
            failures += 1
            verdicts[guid] = None
            log.debug("%s: read failed, no verdict", ref.title)
            continue

        if found is None:
            verdicts[guid] = None
            log.debug("%s: not in the library, no verdict", ref.title)
            continue

        objects[guid] = found
        try:
            verdicts[guid] = item_has_pending(found, cfg.include_specials)
        except IterationFailed:
            failures += 1
            verdicts[guid] = None
            continue

        log.debug(
            "%s | guid=%s | type=%s | matched=%s | ratingKey=%s | episodes=%s | watched=%s | %s",
            ref.title,
            guid,
            ref.item_type,
            method,
            found.ratingKey,
            getattr(found, "leafCount", "?"),
            _watched_count(found),
            "something to watch" if verdicts[guid] else "all watched",
        )

    return verdicts, objects, failures


class _GuidOnly:
    """The shape match_item needs, for a guid remembered in the state whose Discover
    object we no longer hold. The type comes from the state, because scoping the lookup
    to the wrong libtype produces no match and therefore no verdict — silently."""

    def __init__(self, guid: str, ref: sync.ItemRef) -> None:
        self.guid = guid
        self.title = ref.title
        self.type = ref.item_type


def _describe_sections(sections: dict[str, list]) -> str:
    """The resolved libraries, per type, for the startup line. A type with no library is
    named as such rather than omitted: "movie: (none)" is the answer to "why did none of
    my films leave the watchlist?"."""
    return " | ".join(
        f"{item_type}: {', '.join(s.title for s in of_type) or '(none)'}"
        for item_type, of_type in sections.items()
    )


def _watchlist_ref(item) -> sync.ItemRef:
    """A Discover item as the plain data the rest of the program uses.

    The type is normalised at this boundary. `Video._loadData` reads it straight from the
    payload (video.py:61), so an unexpected value is possible in principle; anything but a
    movie is treated as a show, which is the pre-ADR-013 behaviour and cannot match in a
    movie library by accident.
    """
    item_type = (
        sync.TYPE_MOVIE if getattr(item, "type", None) == sync.TYPE_MOVIE else sync.TYPE_SHOW
    )
    return sync.ItemRef(item.title, item_type)


def run_once(cfg: Config, state: LoopState) -> Summary:
    """One pass: read the watchlist, judge every tracked item, converge the watchlist.

    The watchlist is the output. Items with nothing left to watch come out; items that
    gained something go back in; items the user removed by hand are left out.
    """
    started = time.monotonic()
    summary = Summary()

    tracked = sync.load_state(cfg.state_path)

    account, server = connect(cfg)
    sections = resolve_sections(server, cfg.tv_libraries, cfg.movie_libraries)
    section_ids = {
        item_type: {section.key for section in of_type} for item_type, of_type in sections.items()
    }
    if state.first_iteration:
        log.info(
            "server: %s | libraries: %s | state: %s (%d items tracked)",
            server.friendlyName,
            _describe_sections(sections),
            cfg.state_path,
            len(tracked),
        )

    items = read_watchlist(account)
    watchlist = {item.guid: _watchlist_ref(item) for item in items}
    by_guid: dict[str, object] = {item.guid: item for item in items}
    summary.watchlist = len(watchlist)

    # Which items need a verdict is a decision, so sync owns it. Asking for too few is
    # silent: an item that is never judged is indistinguishable from one that could not be
    # judged, and the rules that turn on "is it finished?" simply never fire for it.
    wanted = sync.items_needing_a_verdict(watchlist, tracked)

    verdicts, objects, failures = _judge_items(cfg, server, section_ids, wanted)
    summary.matched = sum(1 for v in verdicts.values() if v is not None)
    summary.pending = sum(1 for v in verdicts.values() if v)

    if failures:
        raise PartialIterationError(failures)

    plan = sync.plan_sync(watchlist, verdicts, tracked)

    brake = sync.removal_brake_reason(plan, len(watchlist), cfg.max_removals_per_run)
    if brake:
        log.error("safety brake: %s", brake)
        raise IterationFailed(brake, reason="removal-brake")

    if state.first_iteration:
        log.info(
            "startup diagnostics: %d on the watchlist, %d matched, %d with something to "
            "watch, %d tracked in the state file",
            summary.watchlist,
            summary.matched,
            summary.pending,
            len(tracked),
        )
        if summary.watchlist and not summary.matched:
            log.warning(
                "zero items matched out of %d. Likely cause: the libraries do not use the "
                "Plex TV Series and Plex Movie agents. Nothing will be written.",
                summary.watchlist,
            )

    prefix = "[dry-run] " if cfg.dry_run else ""
    for guid in plan.to_remove:
        ref = watchlist.get(guid)
        log.info("%s- %s (all watched)", prefix, ref.title if ref else guid)
    for guid in plan.to_readd:
        log.info("%s+ %s (something to watch again)", prefix, tracked[guid].title)
    for guid in plan.abandoned:
        log.info(
            "%s~ %s removed by hand — will not come back, recorded in the state file",
            prefix,
            tracked[guid].title,
        )
    for guid in plan.deferred:
        log.info(
            "%s? %s is out of the watchlist but could not be judged — deciding nothing",
            prefix,
            tracked[guid].title,
        )
    for guid in plan.already_removed:
        log.info(
            "%s~ %s left the watchlist already finished — still tracked, can come back",
            prefix,
            tracked[guid].title,
        )

    if plan.is_empty:
        log.info("no changes")

    if not cfg.dry_run:
        wrote = False
        if plan.to_remove:
            remove_from_watchlist(account, [by_guid[g] for g in plan.to_remove if g in by_guid])
            wrote = True
        if plan.to_readd:
            add_to_watchlist(account, [objects[g] for g in plan.to_readd if g in objects])
            wrote = True

        # Record the state from what actually landed, not what was planned. addToWatchlist
        # swallows BadRequest, so a re-add that failed would otherwise be written as a false
        # in_watchlist and tombstoned as a hand-removal next pass. See ADR-016.
        confirmed: frozenset[str] | None = None
        if wrote:
            try:
                confirmed = frozenset(item.guid for item in read_watchlist(account))
            except IterationFailed:
                log.warning(
                    "could not re-read the watchlist to confirm writes; recording the "
                    "intended outcome for this pass"
                )

        tracked = sync.apply_plan(
            tracked,
            plan,
            watchlist,
            {g: s.ref for g, s in tracked.items()},
            _today(),
            confirmed=confirmed,
        )
        sync.save_state(cfg.state_path, tracked)

    summary.added = len(plan.to_readd)
    summary.removed = len(plan.to_remove)
    summary.dropped = len(plan.abandoned)
    summary.left_finished = len(plan.already_removed)
    summary.deferred = len(plan.deferred)
    summary.tracked = len(tracked)
    summary.duration = time.monotonic() - started

    budget = slow_iteration_budget(summary.matched)
    if summary.duration > budget:
        log.warning(
            "slow iteration: %.1fs for %d items (budget %.0fs)",
            summary.duration,
            summary.matched,
            budget,
        )

    return summary


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


# ---------------------------------------------------------------------------
# Lock, healthcheck, loop
# ---------------------------------------------------------------------------


def acquire_lock() -> object | None:
    """Guard against two concurrent runs. Redundant for a single loop, but a manual run
    alongside the container would otherwise fight over the watchlist.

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
        log.warning("could not write %s: %s", LAST_SUCCESS_PATH, exc)


#: Set by the signal handlers. As PID 1 in a container Python does not apply the default
#: signal dispositions: without an explicit handler SIGTERM is *ignored*, docker stop
#: waits 10 s and then SIGKILLs — possibly in the middle of a write sequence.
_stop = threading.Event()


def _handle_signal(signum: int, frame: FrameType | None) -> None:
    del frame
    _stop.set()
    log.info("signal %s received — stopping after this iteration", signum)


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


def wait_for_next_pass(cfg: Config, state: LoopState) -> bool:
    """Wait out INTERVAL_MINUTES, cutting the wait short if the account watches something.

    Returns True when the wait ended early because of a new view, which is only used for
    the log line — either way the caller runs the next pass.

    The connection is opened once per wait window and dropped when it ends, so no Plex
    object survives into the next iteration. Only the timestamp does.

    Every failure here degrades to plain waiting. This is an optimisation on top of a
    schedule that already works, so it must never be able to break the loop, and it never
    feeds the authentication policy: a 401 on the watch check is the scheduled pass's
    problem, and that pass classifies it properly.
    """
    try:
        _, server = connect(cfg)
    except Exception as exc:  # noqa: BLE001 — the wait must survive anything
        log.warning("watch check unavailable (%s) — falling back to the plain wait", exc)
        sleep_until_due(cfg.interval_seconds)
        return False

    if state.last_view is None:
        state.last_view = datetime.now()

    waited = 0
    while waited < cfg.interval_seconds and not _stop.is_set():
        chunk = min(cfg.poll_seconds, cfg.interval_seconds - waited)
        sleep_until_due(chunk)
        waited += chunk
        if _stop.is_set():
            return False

        try:
            viewed = newest_view(server, state.last_view)
        except Exception as exc:  # noqa: BLE001 — a skipped check costs one minute
            log.debug("watch check failed: %s", exc)
            continue

        if viewed is not None:
            log.info("something was watched at %s — running the pass now", viewed.isoformat())
            state.last_view = viewed
            return True

    return False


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
        logging.getLogger(LOGGER_NAME).error("invalid configuration: %s", exc)
        return EXIT_CONFIG_ERROR

    setup_logging(cfg.log_level, cfg.token)

    import plexapi

    # Every configuration value, already normalised: it is the only way for the user to
    # see that DRY_RUN=nope was rejected instead of silently interpreted.
    log.info(
        "startup: version %s | plexapi %s | server %r | baseurl %s | state %s | "
        "max_removals %d | tv_libraries %s | movie_libraries %s | interval %d min | "
        "poll %d min | include_specials %s | dry_run %s | log_level %s | webhook %s | "
        "token present (%d characters)",
        VERSION,
        plexapi.VERSION,
        cfg.server_name,
        cfg.baseurl or "(resolved through the account)",
        cfg.state_path,
        cfg.max_removals_per_run,
        ", ".join(cfg.tv_libraries) or "autodetect",
        ", ".join(cfg.movie_libraries) or "autodetect",
        cfg.interval_seconds // 60,
        cfg.poll_seconds // 60,
        cfg.include_specials,
        cfg.dry_run,
        cfg.log_level,
        "configured" if cfg.notify_webhook_url else "not configured",
        len(cfg.token),
    )

    lock = acquire_lock()
    if lock is None:
        log.info("another run is in progress, exiting")
        return 0

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    state = LoopState()

    while not _stop.is_set():
        started = time.monotonic()
        # Taken before the pass, not after: a 41 s pass is long enough to finish an
        # episode in the middle of, and that view has to count. The cost of the watermark
        # being slightly early is one extra pass, which is the cheap direction to err in.
        pass_started = datetime.now()
        auth_wait = False

        try:
            summary = run_once(cfg, state)
            log.info("%s", summary.line())
            mark_success()
            state.auth_notified = False

        except ConfigError as exc:
            # The only case where terminating is right: nothing changes without human
            # intervention, and the container should be visibly stopped.
            log.error("invalid configuration: %s", exc)
            if exc.reason is not None:
                log.info("%s", failure_line(exc.reason, time.monotonic() - started))
            notify(cfg, "config", f"Invalid configuration: {exc}")
            return EXIT_CONFIG_ERROR

        except Unauthorized as exc:
            log.error("authentication failed: %s — watchlist untouched", exc)
            _notify_auth_once(cfg, state, "auth", "Invalid token (401). Regenerate it and restart.")
            auth_wait = True

        except IterationFailed as exc:
            log.warning("%s — watchlist untouched, retrying on the next iteration", exc)
            log.info("%s", failure_line(exc.reason, time.monotonic() - started, exc.attempts))
            if exc.reason == "watchlist-unreachable":
                # The server answered before the watchlist read was attempted, so this
                # counts towards the authentication suspicion heuristic.
                state.suspicious_watchlist += 1

        except Exception:  # noqa: BLE001 — the loop must never die on one show's bug
            log.error("unexpected exception", exc_info=True)
            log.info("%s", failure_line("unexpected-exception", time.monotonic() - started))

        if not auth_wait and state.suspicious_watchlist >= AUTH_SUSPICION_ITERATIONS:
            auth_wait = _escalate_auth_suspicion(cfg, state)

        state.first_iteration = False
        # Advanced whatever the pass did. Leaving it behind after a failure would make
        # the watch check fire again a minute later on the same view, and a server that
        # is failing would then be retried every minute instead of every interval.
        state.last_view = pass_started
        if _stop.is_set():
            break

        if auth_wait:
            log.error(
                "waiting %d hours before trying again — watchlist untouched",
                AUTH_BACKOFF_SECONDS // 3600,
            )
            log.info("%s", auth_wait_line(AUTH_BACKOFF_SECONDS))
            sleep_until_due(
                AUTH_BACKOFF_SECONDS,
                notice=lambda remaining: log.info("%s", auth_wait_line(remaining)),
            )
        else:
            wait_for_next_pass(cfg, state)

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
        "suspected authentication problem: %d consecutive iterations could not read the "
        "watchlist while the server was reachable",
        state.suspicious_watchlist,
    )
    _notify_auth_once(
        cfg,
        state,
        "auth-suspected",
        "The watchlist failed or came back empty on 3 consecutive iterations with the "
        "server reachable. Check that PLEX_TOKEN is an account token and regenerate it.",
    )
    return True


if __name__ == "__main__":
    sys.exit(main())
