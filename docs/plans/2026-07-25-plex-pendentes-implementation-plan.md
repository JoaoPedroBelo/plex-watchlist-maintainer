# Plano de Implementação — Plex Pendentes

> [!WARNING]
> **Historical document. Superseded and kept for the record.**
>
> This is the task-by-task implementation plan for **version 1**, whose design was replaced: see [ADR-010](../decisions/adr-010-watchlist-as-output.md).
>
> It is deliberately left unchanged and untranslated: rewriting it would destroy the record of
> how the project was originally designed. For how the code behaves today, read the
> [README](../../README.md) and the accepted ADRs.

> **Estado deste plano (2026-07-25, revisto):** o código **já está implementado** no repositório (`main.py`, `healthcheck.py`, `Dockerfile`, `docker-compose.yml`, `tests/`) e a bateria de testes passa. Este plano passou a ser um documento de **referência histórica** da sequência de trabalho, não uma lista de tarefas por fazer, e as caixas `- [ ]` leem-se como "o que a tarefa cobria". Em caso de divergência manda a **spec**, depois o código, e só depois o plano. Duas divergências conhecidas e deliberadas: os ficheiros de teste no repositório estão agrupados por assunto e não um por tarefa (`tests/test_config.py`, `test_token_masking.py`, `test_episode_choice.py`, `test_episode_refs.py`, `test_matching.py`, `test_watchlist.py`, `test_ordering_and_reconcile.py`, `test_reconcile.py`, `test_iteration.py`, `test_error_policy.py`, `test_loop_and_lock.py`), e as versões fixadas em `requirements.txt` / `requirements-dev.txt` / `pyproject.toml` são as que estão no repositório, não as que os blocos da Tarefa 1 mostram.
>
> **Os nomes de teste dentro das tarefas não foram reconciliados com o repositório** — são os nomes que a tarefa propunha ao ser escrita. A **única** tabela garantidamente fiel a `tests/` é a de "Validação contra os critérios de aceitação" no fim do documento (correção X7): é por ela que se responde a "este critério está coberto, e por que teste?".
>
> **Para quem executa este plano:** implementar tarefa a tarefa, pela ordem escrita. Os passos usam sintaxe de checkbox (`- [ ]`) para acompanhamento e a ordem dentro de cada tarefa é TDD: **primeiro o teste que falha**, depois a implementação mínima que o faz passar, depois a verificação. Não avançar para a tarefa seguinte com testes vermelhos. Não inventar API do `plexapi`: todas as assinaturas usadas aqui foram confirmadas contra o código do wheel `plexapi-4.18.2`; as poucas que não o foram estão atrás de um wrapper próprio e assinaladas com um comentário `# CONFIRMAR CONTRA O SERVIDOR REAL`.

**Objetivo:** entregar o script `main.py` que mantém a playlist `PLAYLIST_NAME` no Plex com exactamente um episódio por série da Watchlist do utilizador — o próximo episódio por ver de cada série —, mais o empacotamento em Docker (imagem, compose, healthcheck) e a bateria de testes `pytest` que cobre os 22 critérios de aceitação da spec (§9: 1a, 1b, 2 a 22). Fica de fora: escrita na Watchlist, estado de domínio persistente, interface web, integração com Sonarr/Trakt e reordenação com `moveItem` (ver §11 da spec).

**Arquitetura:** um único ficheiro `main.py`, organizado em duas camadas que nunca se misturam. A camada **pura** (configuração, redacção do token, `EpisodeRef`, escolha do próximo episódio, ordenação, cálculo do diff) não faz I/O: recebe dados simples e devolve dados simples, e é onde vive praticamente toda a lógica de decisão — é o que permite testar os critérios 10, 11 e 16 com fixtures, sem servidor Plex. A camada de **adaptadores** fala com o `plexapi` (autenticar, resolver secções, ler a Watchlist, emparelhar por GUID, ler `onDeck`/`watched`/`unwatched`, escrever na playlist) e limita-se a converter objectos do `plexapi` em `EpisodeRef` e a executar o plano calculado pela camada pura. Por cima está o loop do entrypoint: `main()` valida a configuração, adquire o lock, instala os handlers de sinais e chama `run_iteration()` repetidamente, dormindo `INTERVAL_MINUTES` entre iterações. Cada iteração reconstrói tudo do zero (conta, servidor, watchlist, secções, playlist) — nenhum objecto de domínio sobrevive entre iterações, porque os atributos de estado de visualização (`viewCount`, `viewedLeafCount`) ficariam presos ao momento do fetch e os critérios 2, 3 e 4 falhariam.

**Stack:** Python 3.12, `PlexAPI==4.18.2` (versão fixada, sem intervalos), `requests` (dependência transitiva do `plexapi`, usada directamente para o webhook e fixada explicitamente), `pytest` + `pytest-mock` para testes, `ruff` para lint e format, imagem `python:3.12-slim` com utilizador não-root, `docker compose` com `restart: unless-stopped` e `logging: json-file` limitado a `max-size: 10m` / `max-file: 3`. Sem base de dados, sem ficheiros de estado de domínio, sem cron.

---

## Estrutura de ficheiros

**Criar**

- `main.py` — o script inteiro: configuração, logging, lock, adaptadores `plexapi`, lógica pura, reconciliação, notificações, loop. Único módulo de runtime.
- `healthcheck.py` — script do `HEALTHCHECK` da imagem; lê `INTERVAL_MINUTES` em runtime e compara com a mtime de `/tmp/last_success`. Depende de nada além da stdlib.
- `requirements.txt` — `PlexAPI==4.18.2` e `requests` fixados.
- `requirements-dev.txt` — `pytest`, `pytest-mock`, `ruff` fixados.
- `pyproject.toml` — configuração do `ruff` (line-length, regras) e do `pytest` (`pythonpath = ["."]`, para que `import main` funcione a partir de `tests/`).
- `Dockerfile` — `python:3.12-slim`, utilizador não-root, `HEALTHCHECK`, `ENTRYPOINT ["python", "-u", "/app/main.py"]`.
- `docker-compose.yml` — serviço `plex-pendentes`, `init: true`, `env_file: .env`, `restart: unless-stopped`, limites de log.
- `.dockerignore` — exclui `tests/`, `docs/`, `.claude/`, `.env`, `.git/`, caches.
- `tests/conftest.py` — fixtures e duplos de teste (`FakeEpisode`, `FakeShow`, `FakePlaylist`, `FakeLibrary`, `FakeServer`, `FakeAccount`, `FakeSession`) e o helper `make_ref` para construir `EpisodeRef`.
- `tests/test_config.py` — parsing e validação das variáveis de ambiente (Tarefa 1).
- `tests/test_logging.py` — formato UTC, redacção do token, logger `plexapi` travado em WARNING (Tarefa 1).
- `tests/test_lock.py` — lock exclusivo e libertação (Tarefa 2).
- `tests/test_connection.py` — ligação, ordem dos `except`, classificação de erros de autenticação (Tarefa 3).
- `tests/test_sections.py` — resolução de `TV_LIBRARY` e autodetecção (Tarefa 4).
- `tests/test_watchlist.py` — leitura sem `maxresults` e paginação (Tarefa 5).
- `tests/test_matching.py` — emparelhamento por GUID, filtro por `librarySectionID`, duplicados, e a confirmação de que **não há** fallback de IDs externos (fora de âmbito na v1, spec §5 e §11) (Tarefa 6).
- `tests/test_next_episode.py` — a escolha do episódio; o ficheiro com mais testes do projecto (Tarefa 7).
- `tests/test_ordering.py` — ordenação por `ORDER` sem `TypeError` (Tarefa 8).
- `tests/test_reconcile.py` — diff, criação, add/remove, eliminação, playlist smart, homónimas, `DRY_RUN` (Tarefa 9).
- `tests/test_errors.py` — retries com backoff, política de autenticação, sinais, códigos de saída (Tarefa 10).
- `tests/test_notify.py` — payload, timeout, retentativas, flag marcada só em 2xx (Tarefa 11).
- `tests/test_observability.py` — linha de resumo, `/tmp/last_success`, iteração lenta, linhas DEBUG (Tarefa 12).

**Referenciar (escritos por outro agente, não criar aqui)**

- `.env.example` — já existe no repositório com todas as variáveis de §7 da spec. As tarefas abaixo assumem os nomes e defaults lá declarados; se divergirem, o `.env.example` manda.

**Nota sobre testes (fronteiras de I/O):** não há servidor Plex no CI, portanto nenhum teste faz rede. Os adaptadores são testados com duplos de teste que replicam **apenas** as assinaturas confirmadas do `plexapi` (`show.onDeck()`, `show.watched()`, `show.unwatched()`, `plex.library.search(guid=..., libtype=...)`, `playlist.items()/addItems()/removeItems()/delete()/reload()`, `plex.playlists()`, `account.watchlist(libtype=...)`). Duas coisas só se validam contra o servidor real e estão marcadas como verificação manual na tabela final: a persistência do pin da playlist (critério 15) e o comportamento do servidor ao esvaziar uma playlist existente. Isto é um compromisso deliberado e documentado — **não inventar testes que finjam falar com o Plex.**

**Directório de trabalho:** todos os comandos assumem a raiz do repositório. Se o caminho tiver espacos, usar sempre aspas. Ambiente virtual em `.venv`, criado no Passo 1 da Tarefa 1.

**Convenções de comandos (aplicam-se a todas as tarefas):**

- Correr um ficheiro de teste: `python3 -m pytest tests/test_config.py -q`
- Correr um teste único: `python3 -m pytest tests/test_next_episode.py -q -k skipped_first_season`
- Suite completa: `python3 -m pytest -q`
- Lint de um ficheiro: `ruff check main.py`
- Format: `ruff format main.py tests/`
- Compose: `docker compose config` (validar) e `docker compose build` (construir)

---

## Tarefa 1: Esqueleto — configuração, logging UTC e redacção do token

**Ficheiros:**

- Criar: `main.py`
- Criar: `pyproject.toml`
- Criar: `requirements.txt`, `requirements-dev.txt`
- Criar: `tests/conftest.py`
- Criar: `tests/test_config.py`, `tests/test_logging.py`

- [ ] **Passo 1: preparar o ambiente e a configuração de ferramentas**

**Confirmar** `requirements.txt` (as versões abaixo são as que estão fixadas no repositório; regenerar com
`pip freeze` depois de instalar e testar, nunca com intervalos):

```text
PlexAPI==4.18.2
requests==2.34.2
certifi==2026.7.22
charset-normalizer==3.4.9
idna==3.18
urllib3==2.7.0
```

**Confirmar** `requirements-dev.txt`:

```text
-r requirements.txt

pytest==9.1.1
ruff==0.16.0
```

**Confirmar** `pyproject.toml`. As regras `C4`, `RET` e `T20` não são decorativas: `T20` é o que faz cumprir o
"`print()` é proibido" de `.claude/rules/python.md`. Não substituir por um conjunto mais fraco:

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]
addopts = "-q --strict-markers"

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "W", "I", "UP", "B", "C4", "SIM", "RET", "T20"]
ignore = ["B008"]

[tool.ruff.lint.per-file-ignores]
"tests/*" = ["E402"]

[tool.ruff.format]
quote-style = "double"
```

Executar:

```bash
cd <raiz-do-repositorio>
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
```

- [ ] **Passo 2: escrever o teste que falha (configuração)**

Criar `tests/test_config.py`:

```python
from __future__ import annotations

import pytest

from main import ConfigError, load_config

MINIMAL_ENV = {"PLEX_TOKEN": "abc123", "PLEX_SERVER_NAME": "Casa"}


def test_defaults_are_applied_when_only_required_vars_are_set():
    config = load_config(MINIMAL_ENV)

    assert config.plex_token == "abc123"
    assert config.plex_server_name == "Casa"
    assert config.plex_baseurl is None
    assert config.playlist_name == "Pendentes (auto)"
    assert config.tv_libraries == ()
    assert config.interval_minutes == 360
    assert config.include_specials is False
    assert config.order == "airdate"
    assert config.dry_run is False
    assert config.log_level == "INFO"


def test_missing_token_is_a_config_error():
    with pytest.raises(ConfigError, match="PLEX_TOKEN"):
        load_config({"PLEX_SERVER_NAME": "Casa"})


def test_missing_server_name_is_a_config_error():
    with pytest.raises(ConfigError, match="PLEX_SERVER_NAME"):
        load_config({"PLEX_TOKEN": "abc123"})


def test_baseurl_alone_is_not_enough_without_server_name():
    """PLEX_BASEURL e um override do URL, nao um substituto de PLEX_SERVER_NAME: o access
    token de um servidor PARTILHADO continua a resolver-se por account.resource(nome), e nao
    esta verificado que um token de conta cru autentique directamente contra o PMS de outra
    pessoa (spec, Anexo C)."""
    with pytest.raises(ConfigError, match="PLEX_SERVER_NAME"):
        load_config({"PLEX_TOKEN": "abc", "PLEX_BASEURL": "http://10.0.0.2:32400"})


@pytest.mark.parametrize("raw", ["false", "FALSE", "0", "no", "off", " Off "])
def test_falsy_booleans_are_parsed_as_false(raw):
    assert load_config({**MINIMAL_ENV, "DRY_RUN": raw}).dry_run is False


@pytest.mark.parametrize("raw", ["true", "TRUE", "1", "yes", "on", " On "])
def test_truthy_booleans_are_parsed_as_true(raw):
    assert load_config({**MINIMAL_ENV, "DRY_RUN": raw}).dry_run is True


@pytest.mark.parametrize("raw", ["maybe", "", "2", "sim"])
def test_invalid_boolean_is_a_config_error(raw):
    with pytest.raises(ConfigError, match="DRY_RUN"):
        load_config({**MINIMAL_ENV, "DRY_RUN": raw})


@pytest.mark.parametrize("raw", ["0", "-5", "abc", "3.5", ""])
def test_invalid_interval_is_a_config_error(raw):
    with pytest.raises(ConfigError, match="INTERVAL_MINUTES"):
        load_config({**MINIMAL_ENV, "INTERVAL_MINUTES": raw})


def test_interval_below_minimum_is_a_config_error():
    with pytest.raises(ConfigError, match="INTERVAL_MINUTES"):
        load_config({**MINIMAL_ENV, "INTERVAL_MINUTES": "4"})


def test_tv_library_accepts_a_comma_separated_list_and_trims():
    config = load_config({**MINIMAL_ENV, "TV_LIBRARY": " TV Shows , Anime ,"})

    assert config.tv_libraries == ("TV Shows", "Anime")


@pytest.mark.parametrize("raw", ["airdate", "AIRDATE", "title"])
def test_valid_order_values_are_accepted(raw):
    assert load_config({**MINIMAL_ENV, "ORDER": raw}).order == raw.strip().lower()


def test_invalid_order_is_a_config_error():
    with pytest.raises(ConfigError, match="ORDER"):
        load_config({**MINIMAL_ENV, "ORDER": "airdate_desc"})


def test_invalid_log_level_is_a_config_error():
    with pytest.raises(ConfigError, match="LOG_LEVEL"):
        load_config({**MINIMAL_ENV, "LOG_LEVEL": "VERBOSE"})
```

Executar: `python3 -m pytest tests/test_config.py -q`
Esperado: FALHA — `ModuleNotFoundError: No module named 'main'`.

- [ ] **Passo 3: escrever o teste que falha (logging e redacção do token)**

Criar `tests/test_logging.py`:

```python
from __future__ import annotations

import logging

from main import APP_NAME, RedactingUtcFormatter, redact, setup_logging

TOKEN_URL = "http://10.0.0.2:32400/library/all?X-Plex-Token=SUPERSEGREDO123&type=2"


def _record(message: str, *, level: int = logging.INFO, exc_info=None) -> logging.LogRecord:
    return logging.LogRecord(
        name=APP_NAME,
        level=level,
        pathname=__file__,
        lineno=1,
        msg=message,
        args=(),
        exc_info=exc_info,
    )


def test_redact_replaces_token_value():
    assert redact(TOKEN_URL) == "http://10.0.0.2:32400/library/all?X-Plex-Token=***&type=2"


def test_redact_is_case_insensitive_and_handles_end_of_string():
    assert redact("?x-plex-token=abc") == "?x-plex-token=***"


def test_redact_leaves_text_without_token_untouched():
    assert redact("sem alteracoes") == "sem alteracoes"


def test_formatter_uses_utc_with_z_suffix_and_app_prefix():
    formatter = RedactingUtcFormatter()
    record = _record("mensagem")
    record.created = 1784988191.0  # 2026-07-25T14:03:11Z

    line = formatter.format(record)

    assert line == "2026-07-25T14:03:11Z INFO  [pendentes] mensagem"


def test_formatter_redacts_token_inside_message():
    formatter = RedactingUtcFormatter()

    line = formatter.format(_record(f"pedido a {TOKEN_URL}"))

    assert "SUPERSEGREDO123" not in line
    assert "X-Plex-Token=***" in line


def test_formatter_redacts_token_inside_traceback():
    formatter = RedactingUtcFormatter()
    try:
        raise RuntimeError(f"falhou em {TOKEN_URL}")
    except RuntimeError:
        import sys

        record = _record("excecao inesperada", level=logging.ERROR, exc_info=sys.exc_info())

    line = formatter.format(record)

    assert "SUPERSEGREDO123" not in line
    assert "X-Plex-Token=***" in line


def test_plexapi_logger_stays_at_warning_even_with_debug_level():
    setup_logging("DEBUG")

    assert logging.getLogger(APP_NAME).level == logging.DEBUG
    assert logging.getLogger("plexapi").level == logging.WARNING
```

Executar: `python3 -m pytest tests/test_logging.py -q`
Esperado: FALHA — `ModuleNotFoundError: No module named 'main'`.

- [ ] **Passo 4: implementar o esqueleto de `main.py`**

Criar `main.py` com o cabeçalho, as constantes, a configuração e o logging:

```python
"""Plex Pendentes — mantem uma playlist com o proximo episodio por ver de cada serie da Watchlist.

Camada pura (sem I/O) e camada de adaptadores plexapi vivem no mesmo ficheiro, mas separadas:
a primeira decide, a segunda executa. Ver docs/plans/2026-07-25-plex-pendentes-implementation-plan.md.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone

APP_NAME = "pendentes"
SCRIPT_VERSION = "1.0.0"

DEFAULT_PLAYLIST_NAME = "Pendentes (auto)"
DEFAULT_INTERVAL_MINUTES = 360
MIN_INTERVAL_MINUTES = 5
DEFAULT_ORDER = "airdate"
VALID_ORDERS = frozenset({"airdate", "title"})
VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})
BOOL_TRUE = frozenset({"true", "1", "yes", "on"})
BOOL_FALSE = frozenset({"false", "0", "no", "off"})

EXIT_OK = 0
EXIT_CONFIG = 4

log = logging.getLogger(APP_NAME)


class ConfigError(Exception):
    """Configuracao invalida: nada muda sem intervencao humana (spec §8, codigo 4).

    `reason` leva o slug greppavel para a linha `resumo: estado=falha` (§10) nos erros de
    configuracao que so se detectam com a iteracao a andar — playlist smart, playlists
    homonimas. Os que se apanham antes do loop nao tem iteracao para resumir e deixam None.
    """

    def __init__(self, message: str, reason: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason


# --------------------------------------------------------------------------------------
# Configuracao (camada pura)
# --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Config:
    plex_token: str
    plex_server_name: str | None
    plex_baseurl: str | None
    playlist_name: str
    tv_libraries: tuple[str, ...]
    interval_minutes: int
    include_specials: bool
    order: str
    notify_webhook_url: str | None
    dry_run: bool
    log_level: str


def _optional(env: Mapping[str, str], name: str) -> str | None:
    value = (env.get(name) or "").strip()
    return value or None


def parse_bool(name: str, raw: str) -> bool:
    value = raw.strip().lower()
    if value in BOOL_TRUE:
        return True
    if value in BOOL_FALSE:
        return False
    raise ConfigError(
        f"{name} tem de ser um booleano (true/false/1/0/yes/no/on/off), recebido: {raw!r}"
    )


def parse_int(name: str, raw: str, minimum: int) -> int:
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name} tem de ser um inteiro, recebido: {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} tem de ser >= {minimum}, recebido: {value}")
    return value


def load_config(env: Mapping[str, str]) -> Config:
    token = (env.get("PLEX_TOKEN") or "").strip()
    if not token:
        raise ConfigError("PLEX_TOKEN em falta")

    # Obrigatorio SEMPRE, mesmo com PLEX_BASEURL definido (spec, §7).
    server_name = _optional(env, "PLEX_SERVER_NAME")
    if not server_name:
        raise ConfigError("PLEX_SERVER_NAME em falta (obrigatorio, mesmo com PLEX_BASEURL)")
    baseurl = _optional(env, "PLEX_BASEURL")

    order = (env.get("ORDER") or DEFAULT_ORDER).strip().lower()
    if order not in VALID_ORDERS:
        raise ConfigError(f"ORDER tem de ser um de {sorted(VALID_ORDERS)}, recebido: {order!r}")

    log_level = (env.get("LOG_LEVEL") or "INFO").strip().upper()
    if log_level not in VALID_LOG_LEVELS:
        raise ConfigError(
            f"LOG_LEVEL tem de ser um de {sorted(VALID_LOG_LEVELS)}, recebido: {log_level!r}"
        )

    raw_interval = env.get("INTERVAL_MINUTES")
    interval = (
        parse_int("INTERVAL_MINUTES", raw_interval, MIN_INTERVAL_MINUTES)
        if raw_interval is not None
        else DEFAULT_INTERVAL_MINUTES
    )

    libraries = tuple(
        name.strip() for name in (env.get("TV_LIBRARY") or "").split(",") if name.strip()
    )

    return Config(
        plex_token=token,
        plex_server_name=server_name,
        plex_baseurl=baseurl,
        playlist_name=(env.get("PLAYLIST_NAME") or "").strip() or DEFAULT_PLAYLIST_NAME,
        tv_libraries=libraries,
        interval_minutes=interval,
        include_specials=parse_bool("INCLUDE_SPECIALS", env.get("INCLUDE_SPECIALS") or "false"),
        order=order,
        notify_webhook_url=_optional(env, "NOTIFY_WEBHOOK_URL"),
        dry_run=parse_bool("DRY_RUN", env.get("DRY_RUN") or "false"),
        log_level=log_level,
    )


# --------------------------------------------------------------------------------------
# Logging: UTC, uma linha por evento, token sempre redigido
# --------------------------------------------------------------------------------------

TOKEN_PATTERN = re.compile(r"(X-Plex-Token=)[^&\s\"'<>]+", re.IGNORECASE)
LOG_FORMAT = "%(asctime)s %(levelname)-5s [pendentes] %(message)s"


def redact(text: str) -> str:
    """Substitui o valor de X-Plex-Token por *** (spec §10, obrigatorio)."""
    return TOKEN_PATTERN.sub(r"\1***", text)


class RedactingUtcFormatter(logging.Formatter):
    """Timestamps em UTC com sufixo Z e redaccao aplicada ao texto final.

    A redaccao vive no formatter, e nao num logging.Filter, porque so aqui o stack trace
    ja esta convertido em texto — um Filter nunca ve o traceback e deixaria o token passar.
    """

    def __init__(self) -> None:
        super().__init__(fmt=LOG_FORMAT)

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        return datetime.fromtimestamp(record.created, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def setup_logging(level: str) -> None:
    handler = logging.StreamHandler()  # stdout/stderr do container: unica interface de logs
    handler.setFormatter(RedactingUtcFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.WARNING)

    log.setLevel(getattr(logging, level))
    # Nunca elevar o plexapi: constroi URLs com ?X-Plex-Token=... (spec §10).
    logging.getLogger("plexapi").setLevel(logging.WARNING)


def log_startup(config: Config, plexapi_version: str) -> None:
    log.info("arranque: versao=%s plexapi=%s", SCRIPT_VERSION, plexapi_version)
    log.info("token: presente (%d caracteres)", len(config.plex_token))
    log.info(
        "config: servidor=%s baseurl=%s bibliotecas=%s playlist=%r intervalo=%dmin "
        "especiais=%s ordem=%s dry_run=%s log_level=%s",
        config.plex_server_name or "-",
        config.plex_baseurl or "-",
        ",".join(config.tv_libraries) or "autodetetar",
        config.playlist_name,
        config.interval_minutes,
        config.include_specials,
        config.order,
        config.dry_run,
        config.log_level,
    )
```

- [ ] **Passo 5: criar o `conftest.py` inicial**

Criar `tests/conftest.py` (será estendido nas tarefas seguintes):

```python
from __future__ import annotations

from datetime import date

import pytest

from main import EpisodeRef


def build_ref(
    season: int,
    number: int,
    *,
    rating_key: int | None = None,
    show_title: str = "Serie",
    sort_title: str | None = None,
    airdate: date | None = None,
    view_count: int = 0,
    view_offset: int = 0,
) -> EpisodeRef:
    return EpisodeRef(
        rating_key=rating_key if rating_key is not None else season * 1000 + number,
        season=season,
        number=number,
        title=f"S{season:02d}E{number:02d}",
        show_title=show_title,
        show_sort_title=sort_title or show_title,
        airdate=airdate,
        view_count=view_count,
        view_offset=view_offset,
    )


@pytest.fixture
def make_ref():
    """Constroi EpisodeRef sem tocar no plexapi."""
    return build_ref
```

Acrescentar a `main.py`, na secção de tipos de domínio (logo depois da configuração):

```python
# --------------------------------------------------------------------------------------
# Tipos de dominio (camada pura)
# --------------------------------------------------------------------------------------

SEASON_SPECIALS = 0


@dataclass(frozen=True, slots=True)
class EpisodeRef:
    """Vista minima de um episodio: o suficiente para decidir, sem depender do plexapi."""

    rating_key: int
    season: int
    number: int
    title: str
    show_title: str
    show_sort_title: str
    airdate: date | None
    view_count: int
    view_offset: int

    @property
    def label(self) -> str:
        return f"{self.show_title} S{self.season:02d}E{self.number:02d}"
```

E o import correspondente no topo: `from datetime import date, datetime, timezone`.

- [ ] **Passo 6: verificar**

Executar: `python3 -m pytest tests/test_config.py tests/test_logging.py -q`
Esperado: PASSA — 25 testes.
Executar: `ruff check main.py tests/ && ruff format --check main.py tests/`
Esperado: PASSA.

- [ ] **Passo 7: commit**

```bash
git add main.py pyproject.toml requirements.txt requirements-dev.txt tests/conftest.py tests/test_config.py tests/test_logging.py
git commit -m "feat: add config parsing, UTC logging and token redaction"
```

---

## Tarefa 2: Lock exclusivo com `fcntl.flock`

**Ficheiros:**

- Modificar: `main.py`
- Criar: `tests/test_lock.py`

- [ ] **Passo 1: escrever o teste que falha**

Criar `tests/test_lock.py`:

```python
from __future__ import annotations

import os

from main import acquire_lock, release_lock


def test_first_acquisition_succeeds(tmp_path):
    path = str(tmp_path / "plex-pendentes.lock")

    fd = acquire_lock(path)

    assert fd is not None
    release_lock(fd)


def test_second_acquisition_is_refused_while_the_first_is_held(tmp_path):
    path = str(tmp_path / "plex-pendentes.lock")
    first = acquire_lock(path)

    second = acquire_lock(path)

    assert second is None
    release_lock(first)


def test_lock_is_reusable_after_release(tmp_path):
    path = str(tmp_path / "plex-pendentes.lock")
    first = acquire_lock(path)
    release_lock(first)

    second = acquire_lock(path)

    assert second is not None
    release_lock(second)


def test_stale_lock_file_left_behind_does_not_block(tmp_path):
    """O kernel liberta o flock quando o processo morre; o ficheiro em si nao e barreira."""
    path = tmp_path / "plex-pendentes.lock"
    path.write_text("lixo de uma execucao morta a meio\n", encoding="utf-8")

    fd = acquire_lock(str(path))

    assert fd is not None
    release_lock(fd)


def test_descriptor_is_closed_by_release(tmp_path):
    fd = acquire_lock(str(tmp_path / "plex-pendentes.lock"))

    release_lock(fd)

    try:
        os.fstat(fd)
    except OSError:
        return
    raise AssertionError("o descritor devia estar fechado")
```

Executar: `python3 -m pytest tests/test_lock.py -q`
Esperado: FALHA — `ImportError: cannot import name 'acquire_lock' from 'main'`.

- [ ] **Passo 2: implementar**

Acrescentar a `main.py` (imports `import fcntl` no topo) uma secção nova depois do logging:

```python
# --------------------------------------------------------------------------------------
# Lock de execucao
# --------------------------------------------------------------------------------------

LOCK_PATH = "/tmp/plex-pendentes.lock"


def acquire_lock(path: str = LOCK_PATH) -> int | None:
    """Lock exclusivo nao-bloqueante via fcntl.flock.

    O lock esta associado ao descritor aberto, nao a existencia do ficheiro: se o processo
    morrer de qualquer forma (SIGKILL incluido), o kernel liberta-o. Nunca usar PID files
    nem a existencia do ficheiro como semaforo — um container reiniciado herda /tmp.
    Devolve o descritor a manter aberto durante toda a vida do processo, ou None se outra
    execucao o detem.
    """
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def release_lock(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
```

- [ ] **Passo 3: verificar**

Executar: `python3 -m pytest tests/test_lock.py -q`
Esperado: PASSA — 5 testes.
Executar: `ruff check main.py tests/test_lock.py`
Esperado: PASSA.

- [ ] **Passo 4: commit**

```bash
git add main.py tests/test_lock.py
git commit -m "feat: add flock-based single-instance lock"
```

---

## Tarefa 3: Autenticação e ligação ao servidor

**Ficheiros:**

- Modificar: `main.py`, `tests/conftest.py`
- Criar: `tests/test_connection.py`

- [ ] **Passo 1: escrever o teste que falha**

Acrescentar a `tests/conftest.py`:

```python
class FakeResource:
    def __init__(self, name: str, access_token: str = "token-do-servidor"):
        self.name = name
        self.accessToken = access_token  # noqa: N815 - espelha o atributo do plexapi
        self.connected_with: str | None = None

    def connect(self):
        self.connected_with = "resource.connect"
        return FakeServer()


class FakeAccount:
    def __init__(self, *, username: str = "joao", watchlist_items=None, resources=None):
        self.username = username
        self.email = f"{username}@example.com"
        self._watchlist_items = list(watchlist_items or [])
        self._resources = resources or {}
        self.watchlist_calls: list[dict] = []

    def watchlist(self, **kwargs):
        self.watchlist_calls.append(kwargs)
        return list(self._watchlist_items)

    def resource(self, name: str):
        from plexapi.exceptions import NotFound

        if name not in self._resources:
            raise NotFound(f"Unable to find resource {name}")
        return self._resources[name]


class FakeSession:
    """Sessao HTTP contadora, no molde de CountingSession."""

    def __init__(self):
        self.calls = 0
```

Criar `tests/test_connection.py`:

```python
from __future__ import annotations

import pytest
from plexapi.exceptions import BadRequest, NotFound, Unauthorized

from main import AuthError, TransientError, classify_plex_error, with_retries


def test_unauthorized_is_classified_as_auth():
    assert isinstance(classify_plex_error(Unauthorized("401")), AuthError)


def test_two_factor_required_is_also_auth():
    from plexapi.exceptions import TwoFactorRequired

    assert isinstance(classify_plex_error(TwoFactorRequired("2fa")), AuthError)


def test_plain_bad_request_is_transient_not_auth():
    error = classify_plex_error(BadRequest("(500) internal"))

    assert isinstance(error, TransientError)
    assert not isinstance(error, AuthError)


def test_not_found_is_transient_by_default():
    assert isinstance(classify_plex_error(NotFound("missing")), TransientError)


def test_retries_use_the_documented_backoff_and_give_up():
    delays: list[float] = []
    attempts = {"n": 0}

    def always_fails():
        attempts["n"] += 1
        raise BadRequest("(503) service unavailable")

    with pytest.raises(TransientError):
        with_retries(always_fails, "ligacao ao servidor", sleeper=delays.append)

    assert delays == [5, 15, 45]
    assert attempts["n"] == 4  # chamada inicial + 3 retentativas


def test_retries_stop_at_the_first_success():
    delays: list[float] = []
    attempts = {"n": 0}

    def fails_once():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise BadRequest("(502) bad gateway")
        return "ok"

    assert with_retries(fails_once, "leitura da watchlist", sleeper=delays.append) == "ok"
    assert delays == [5]


def test_unauthorized_is_never_retried():
    attempts = {"n": 0}

    def unauthorized():
        attempts["n"] += 1
        raise Unauthorized("401")

    with pytest.raises(AuthError):
        with_retries(unauthorized, "leitura da watchlist", sleeper=lambda _: None)

    assert attempts["n"] == 1


def test_retry_warnings_carry_the_attempt_number(caplog):
    with caplog.at_level("WARNING"):
        with pytest.raises(TransientError):
            with_retries(
                lambda: (_ for _ in ()).throw(BadRequest("(503)")),
                "ligacao ao servidor",
                sleeper=lambda _: None,
            )

    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 3
    assert "tentativa 1/3" in warnings[0]
    assert "tentativa 3/3" in warnings[2]
```

Executar: `python3 -m pytest tests/test_connection.py -q`
Esperado: FALHA — `ImportError: cannot import name 'AuthError' from 'main'`.

- [ ] **Passo 2: implementar**

Acrescentar a `main.py` os imports do `plexapi` e a secção de erros e ligação:

```python
import requests
from plexapi.exceptions import BadRequest, NotFound, TwoFactorRequired, Unauthorized
from plexapi.myplex import MyPlexAccount
from plexapi.server import PlexServer

# --------------------------------------------------------------------------------------
# Politica de erros
# --------------------------------------------------------------------------------------

BACKOFF_SECONDS = (5, 15, 45)


class TransientError(Exception):
    """Rede, timeout, 5xx: registar, nao tocar na playlist, tentar na iteracao seguinte."""


class AuthError(Exception):
    """401/403: notificar uma vez, esperar AUTH_BACKOFF_SECONDS, nao terminar o processo."""


def classify_plex_error(exc: Exception) -> Exception:
    """Traduz excecoes do plexapi para a taxonomia da spec §8.

    A ordem e critica: Unauthorized e subclasse de BadRequest, e TwoFactorRequired e
    subclasse de Unauthorized. NotFound NAO desce de BadRequest.
    """
    if isinstance(exc, Unauthorized | TwoFactorRequired):
        return AuthError(str(exc))
    if isinstance(exc, BadRequest | NotFound | requests.RequestException):
        return TransientError(f"{type(exc).__name__}: {exc}")
    return exc


def with_retries(operation, description: str, *, sleeper=None) -> object:
    """Retentativas com backoff 5/15/45s para leituras idempotentes.

    NUNCA usar em escritas (addItems/removeItems/delete) sem reler o estado antes.
    """
    sleep_for = sleeper if sleeper is not None else time.sleep
    total = len(BACKOFF_SECONDS) + 1
    for attempt in range(1, total + 1):
        try:
            return operation()
        except (Unauthorized, TwoFactorRequired) as exc:
            raise AuthError(str(exc)) from exc
        except (BadRequest, NotFound, requests.RequestException) as exc:
            if attempt == total:
                raise TransientError(f"{description}: {type(exc).__name__}: {exc}") from exc
            delay = BACKOFF_SECONDS[attempt - 1]
            log.warning(
                "%s falhou (tentativa %d/%d): %s; nova tentativa em %ds",
                description,
                attempt,
                len(BACKOFF_SECONDS),
                exc,
                delay,
            )
            sleep_for(delay)
    raise AssertionError("inalcancavel")
```

Acrescentar também a sessão contadora e a ligação:

```python
# --------------------------------------------------------------------------------------
# Ligacao (adaptadores plexapi)
# --------------------------------------------------------------------------------------


class CountingSession(requests.Session):
    """Conta chamadas HTTP para o campo DEBUG de §10 sem elevar o logger do plexapi."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def send(self, request, **kwargs):  # type: ignore[override]
        self.calls += 1
        return super().send(request, **kwargs)


def connect(config: Config, session: CountingSession) -> tuple[MyPlexAccount, PlexServer]:
    """Autentica no plex.tv e liga ao PMS.

    PLEX_SERVER_NAME resolve o access token daquele servidor (necessario porque a conta
    nao e admin); PLEX_BASEURL, quando definido, e apenas um override do URL de ligacao,
    para evitar o relay. Se so houver PLEX_BASEURL, liga com o token de conta.

    # CONFIRMAR CONTRA O SERVIDOR REAL: account.resource(nome).accessToken e
    # resource.connect() nao fazem parte do conjunto verificado linha-a-linha do wheel;
    # ficam encapsulados aqui para que uma correccao seja local.
    """
    account = MyPlexAccount(token=config.plex_token, session=session)
    log.info("conta autenticada: %s", account.username)

    if config.plex_server_name:
        resource = account.resource(config.plex_server_name)
        if config.plex_baseurl:
            return account, PlexServer(config.plex_baseurl, resource.accessToken, session=session)
        return account, resource.connect()

    return account, PlexServer(config.plex_baseurl, config.plex_token, session=session)
```

Acrescentar `import time` aos imports do topo.

- [ ] **Passo 3: verificar**

Executar: `python3 -m pytest tests/test_connection.py -q`
Esperado: PASSA — 8 testes.
Executar: `ruff check main.py tests/`
Esperado: PASSA.

- [ ] **Passo 4: commit**

```bash
git add main.py tests/conftest.py tests/test_connection.py
git commit -m "feat: add error taxonomy, retry backoff and server connection"
```

---

## Tarefa 4: Resolução das secções de séries

**Ficheiros:**

- Modificar: `main.py`, `tests/conftest.py`
- Criar: `tests/test_sections.py`

- [ ] **Passo 1: escrever o teste que falha**

Acrescentar a `tests/conftest.py`:

```python
class FakeSection:
    def __init__(self, key: int, title: str, section_type: str = "show", items=None):
        self.key = key
        self.title = title
        self.type = section_type
        self._items = list(items or [])


class FakeLibrary:
    def __init__(self, sections, search_results=None):
        self._sections = list(sections)
        self._search_results = list(search_results or [])
        self.search_calls: list[dict] = []

    def sections(self):
        return list(self._sections)

    def search(self, **kwargs):
        self.search_calls.append(kwargs)
        guid = kwargs.get("guid")
        return [r for r in self._search_results if guid is None or r.guid == guid]


class FakeServer:
    def __init__(self, sections=None, search_results=None, playlists=None):
        self.library = FakeLibrary(sections or [], search_results)
        self._playlists = list(playlists or [])
        self.created: list[tuple[str, list]] = []

    def playlists(self):
        return list(self._playlists)
```

Criar `tests/test_sections.py`:

```python
from __future__ import annotations

import pytest

from main import ConfigError, resolve_sections
from tests.conftest import FakeSection, FakeServer


def _server():
    return FakeServer(
        sections=[
            FakeSection(1, "Movies", "movie"),
            FakeSection(2, "TV Shows"),
            FakeSection(3, "Anime"),
        ]
    )


def test_autodetects_every_show_section_when_tv_library_is_empty():
    sections = resolve_sections(_server(), ())

    assert [s.title for s in sections] == ["TV Shows", "Anime"]


def test_uses_only_the_configured_names():
    sections = resolve_sections(_server(), ("Anime",))

    assert [s.key for s in sections] == [3]


def test_name_matching_ignores_case_and_surrounding_spaces():
    sections = resolve_sections(_server(), ("tv shows",))

    assert [s.title for s in sections] == ["TV Shows"]


def test_unknown_name_in_the_list_is_a_config_error():
    with pytest.raises(ConfigError, match="Anmie"):
        resolve_sections(_server(), ("TV Shows", "Anmie"))


def test_configured_name_of_the_wrong_type_is_a_config_error():
    with pytest.raises(ConfigError, match="Movies"):
        resolve_sections(_server(), ("Movies",))


def test_no_show_sections_at_all_is_a_config_error():
    server = FakeServer(sections=[FakeSection(1, "Movies", "movie")])

    with pytest.raises(ConfigError, match="nenhuma biblioteca"):
        resolve_sections(server, ())
```

Executar: `python3 -m pytest tests/test_sections.py -q`
Esperado: FALHA — `ImportError: cannot import name 'resolve_sections' from 'main'`.

- [ ] **Passo 2: implementar**

Acrescentar a `main.py`:

```python
def resolve_sections(plex, names: tuple[str, ...]) -> list:
    """Resolve TV_LIBRARY (lista separada por virgulas) ou autodeteta as secoes de tipo show.

    Usa apenas plex.library.sections() e os atributos .title/.type/.key, para nao depender
    do comportamento de correspondencia de plex.library.section(titulo).
    Erros aqui sao de CONFIGURACAO (typo do utilizador) e so devem ser classificados como
    tal depois de a ligacao ao servidor ter tido sucesso.
    """
    available = plex.library.sections()
    shows = [section for section in available if section.type == "show"]

    if not names:
        if not shows:
            raise ConfigError("nenhuma biblioteca de tipo 'show' encontrada no servidor")
        return shows

    by_title = {section.title.strip().lower(): section for section in available}
    resolved = []
    for name in names:
        section = by_title.get(name.strip().lower())
        if section is None:
            raise ConfigError(f"TV_LIBRARY: biblioteca inexistente: {name!r}")
        if section.type != "show":
            raise ConfigError(
                f"TV_LIBRARY: a biblioteca {section.title!r} e de tipo {section.type!r}, nao 'show'"
            )
        resolved.append(section)
    return resolved
```

- [ ] **Passo 3: verificar**

Executar: `python3 -m pytest tests/test_sections.py -q`
Esperado: PASSA — 6 testes.

- [ ] **Passo 4: commit**

```bash
git add main.py tests/conftest.py tests/test_sections.py
git commit -m "feat: resolve tv library sections from TV_LIBRARY or autodetection"
```

---

## Tarefa 5: Leitura da Watchlist

**Ficheiros:**

- Modificar: `main.py`
- Criar: `tests/test_watchlist.py`

- [ ] **Passo 1: escrever o teste que falha**

Criar `tests/test_watchlist.py`:

```python
from __future__ import annotations

import pytest
from plexapi.exceptions import BadRequest

from main import TransientError, fetch_watchlist
from tests.conftest import FakeAccount


class FakeWatchlistItem:
    def __init__(self, title: str, guid: str):
        self.title = title
        self.guid = guid
        self.type = "show"


def test_watchlist_is_read_with_libtype_show_and_without_maxresults():
    account = FakeAccount(watchlist_items=[FakeWatchlistItem("Serie A", "plex://show/1")])

    items = fetch_watchlist(account, sleeper=lambda _: None)

    assert len(items) == 1
    assert account.watchlist_calls == [{"libtype": "show"}]
    assert "maxresults" not in account.watchlist_calls[0]


def test_every_item_of_a_multi_page_watchlist_is_processed():
    """O plexapi pagina internamente; o stub devolve o total ja concatenado (2 paginas de 5)."""
    items = [FakeWatchlistItem(f"Serie {i}", f"plex://show/{i}") for i in range(10)]
    account = FakeAccount(watchlist_items=items)

    assert len(fetch_watchlist(account, sleeper=lambda _: None)) == 10


def test_watchlist_failure_is_retried_before_giving_up():
    class FlakyAccount(FakeAccount):
        def __init__(self):
            super().__init__(watchlist_items=[])
            self.attempts = 0

        def watchlist(self, **kwargs):
            self.attempts += 1
            raise BadRequest("(503) service unavailable")

    account = FlakyAccount()

    with pytest.raises(TransientError):
        fetch_watchlist(account, sleeper=lambda _: None)

    assert account.attempts == 4


def test_page_count_is_logged_for_observability(caplog):
    account = FakeAccount(watchlist_items=[FakeWatchlistItem("A", "plex://show/1")])

    with caplog.at_level("DEBUG", logger="pendentes"):
        fetch_watchlist(account, sleeper=lambda _: None)

    assert any("watchlist: 1 itens" in r.getMessage() for r in caplog.records)
```

Executar: `python3 -m pytest tests/test_watchlist.py -q`
Esperado: FALHA — `ImportError: cannot import name 'fetch_watchlist' from 'main'`.

- [ ] **Passo 2: implementar**

Acrescentar a `main.py`:

```python
def fetch_watchlist(account, *, sleeper=None) -> list:
    """Le a Watchlist do Discover.

    NAO passar maxresults: e a unica forma de truncar por acidente. O plexapi pagina
    internamente com X-Plex-Container-Start/Size (default 100 por pedido).
    """
    items = with_retries(
        lambda: account.watchlist(libtype="show"),
        "leitura da watchlist",
        sleeper=sleeper,
    )
    log.debug("watchlist: %d itens lidos (paginacao gerida pelo plexapi)", len(items))
    return list(items)
```

- [ ] **Passo 3: verificar**

Executar: `python3 -m pytest tests/test_watchlist.py -q`
Esperado: PASSA — 4 testes.

- [ ] **Passo 4: commit**

```bash
git add main.py tests/test_watchlist.py
git commit -m "feat: read plex watchlist with retries and without maxresults"
```

---

## Tarefa 6: Emparelhamento por GUID

**Ficheiros:**

- Modificar: `main.py`, `tests/conftest.py`
- Criar: `tests/test_matching.py`

- [ ] **Passo 1: escrever o teste que falha**

Acrescentar a `tests/conftest.py`:

```python
class FakeShow:
    def __init__(
        self,
        title: str,
        guid: str,
        *,
        rating_key: int = 1,
        section_id: int = 2,
        leaf_count: int = 10,
        on_deck=None,
        watched=None,
        unwatched=None,
        sort_title: str | None = None,
    ):
        self.title = title
        self.titleSort = sort_title or title  # noqa: N815
        self.guid = guid
        self.ratingKey = rating_key  # noqa: N815
        self.librarySectionID = section_id  # noqa: N815
        self.leafCount = leaf_count  # noqa: N815
        self._on_deck = on_deck
        self._watched = list(watched or [])
        self._unwatched = list(unwatched or [])
        self.calls: list[str] = []

    def onDeck(self):  # noqa: N802
        self.calls.append("onDeck")
        return self._on_deck

    def watched(self):
        self.calls.append("watched")
        return list(self._watched)

    def unwatched(self):
        self.calls.append("unwatched")
        return list(self._unwatched)


class FakeEpisode:
    def __init__(
        self,
        season: int,
        number: int,
        *,
        rating_key: int | None = None,
        view_count: int = 0,
        view_offset: int = 0,
        airdate=None,
        title: str | None = None,
    ):
        self.seasonNumber = season  # noqa: N815
        self.index = number
        self.ratingKey = rating_key if rating_key is not None else season * 1000 + number  # noqa: N815
        self.title = title or f"Episodio {number}"
        self.viewCount = view_count  # noqa: N815
        self.viewOffset = view_offset  # noqa: N815
        self.originallyAvailableAt = airdate  # noqa: N815
```

Criar `tests/test_matching.py`:

```python
from __future__ import annotations

from main import match_show
from tests.conftest import FakeSection, FakeServer, FakeShow


class FakeWatchlistItem:
    def __init__(self, title: str, guid: str, guid_list=None):
        self.title = title
        self.guid = guid
        self.type = "show"
        self.guids = [type("Guid", (), {"id": g})() for g in (guid_list or [])]
        self.reloaded = False

    def reload(self):
        self.reloaded = True


def _server(shows, sections=None):
    return FakeServer(
        sections=sections or [FakeSection(2, "TV Shows"), FakeSection(3, "Anime")],
        search_results=shows,
    )


def test_matches_by_guid_using_the_documented_call():
    show = FakeShow("Serie A", "plex://show/aaa", section_id=2)
    server = _server([show])
    item = FakeWatchlistItem("Serie A", "plex://show/aaa")

    matched, method = match_show(server, item, {2, 3})

    assert matched is show
    assert method == "guid"
    assert server.library.search_calls == [{"guid": "plex://show/aaa", "libtype": "show"}]


def test_result_from_an_unconfigured_section_is_discarded():
    show = FakeShow("Serie A", "plex://show/aaa", section_id=9)
    item = FakeWatchlistItem("Serie A", "plex://show/aaa")

    matched, method = match_show(_server([show]), item, {2, 3})

    assert matched is None
    assert method == "nenhum"


def test_duplicates_pick_the_one_with_more_episodes_and_warn(caplog):
    small = FakeShow("Serie A", "plex://show/aaa", rating_key=11, leaf_count=4)
    big = FakeShow("Serie A", "plex://show/aaa", rating_key=22, leaf_count=40, section_id=3)
    item = FakeWatchlistItem("Serie A", "plex://show/aaa")

    with caplog.at_level("WARNING", logger="pendentes"):
        matched, _ = match_show(_server([small, big]), item, {2, 3})

    assert matched is big
    message = " ".join(r.getMessage() for r in caplog.records)
    assert "11" in message and "22" in message


def test_there_is_no_external_id_fallback():
    """IDs externos (tmdb/tvdb/imdb) estao FORA DE AMBITO na v1 (spec §5 e §11): faz-se
    exactamente uma consulta por GUID, e uma falha e uma falha. Emparelhar por titulo nunca
    e aceitavel — meter a serie errada na playlist e pior do que nao meter nenhuma."""
    show = FakeShow("Serie B", "plex://show/bbb", section_id=3)
    section = FakeSection(3, "Anime", items=[show])
    server = FakeServer(sections=[section], search_results=[])
    item = FakeWatchlistItem("Serie B", "plex://show/zzz", guid_list=["tmdb://555"])

    matched, method = match_show(server, item, {3})

    assert matched is None
    assert method == "nenhum"
    assert len(server.searches) == 1


def test_unmatched_show_is_not_an_error():
    item = FakeWatchlistItem("Serie C", "plex://show/ccc")

    matched, method = match_show(_server([]), item, {2})

    assert matched is None
    assert method == "nenhum"
```

Executar: `python3 -m pytest tests/test_matching.py -q`
Esperado: FALHA — `ImportError: cannot import name 'match_show' from 'main'`.

- [ ] **Passo 2: implementar**

Acrescentar a `main.py`:

```python
def match_show(plex, item, section_ids: set[int]) -> tuple[object | None, str]:
    """Emparelha um item da Watchlist com a serie local. Metodo exacto, nunca por titulo.

    Metodo unico: consulta por GUID, filtrada a posteriori por librarySectionID porque
    library.search percorre /library/all, que e global ao servidor. Nao ha fallback: IDs
    externos estao fora de ambito na v1 (spec §5 e §11) e o titulo nunca e aceitavel.
    """
    results = plex.library.search(guid=item.guid, libtype="show")
    candidates = [r for r in results if r.librarySectionID in section_ids]
    method = "guid"

    if not candidates:
        return None, "nenhum"

    if len(candidates) > 1:
        candidates.sort(key=lambda show: (-(show.leafCount or 0), show.ratingKey))
        log.warning(
            "%s: %d duplicados na biblioteca (ratingKey=%s); escolhido %s com %s episodios",
            item.title,
            len(candidates),
            ",".join(str(c.ratingKey) for c in candidates),
            candidates[0].ratingKey,
            candidates[0].leafCount,
        )

    return candidates[0], method
```

- [ ] **Passo 3: verificar**

Executar: `python3 -m pytest tests/test_matching.py -q`
Esperado: PASSA — 5 testes.

- [ ] **Passo 4: commit**

```bash
git add main.py tests/conftest.py tests/test_matching.py
git commit -m "feat: match watchlist shows by guid scoped to configured sections"
```

---

## Tarefa 7: Escolha do próximo episódio (função pura)

Esta é a tarefa mais importante do plano: é aqui que vivem os critérios 10, 11 e 16. A função de decisão é **pura** — recebe `EpisodeRef` e devolve `EpisodeRef` — e o adaptador que fala com o `plexapi` limita-se a converter e a chamar.

**Ficheiros:**

- Modificar: `main.py`
- Criar: `tests/test_next_episode.py`

- [ ] **Passo 1: escrever o teste que falha**

Criar `tests/test_next_episode.py`:

```python
from __future__ import annotations

from main import pick_next_episode, to_ref
from tests.conftest import FakeEpisode, FakeShow, build_ref


def test_on_deck_above_last_seen_wins():
    """Caminho primario: o servidor decide e a validacao por numeracao confirma."""
    watched = [build_ref(1, 1), build_ref(1, 2)]
    unwatched = [build_ref(1, 3), build_ref(1, 4)]

    chosen, reason = pick_next_episode(build_ref(1, 3), watched, unwatched, False)

    assert (chosen.season, chosen.number) == (1, 3)
    assert reason == "on-deck"


def test_on_deck_none_falls_back_to_numbering():
    """Serie acabada ha mais de 16 semanas: onDeck() devolve None (a queixa original)."""
    watched = [build_ref(2, 1)]
    unwatched = [build_ref(2, 2), build_ref(2, 3)]

    chosen, reason = pick_next_episode(None, watched, unwatched, False)

    assert (chosen.season, chosen.number) == (2, 2)
    assert reason == "numeracao"


def test_on_deck_in_season_zero_is_discarded_when_specials_are_excluded():
    special = build_ref(0, 1)
    watched = [build_ref(3, 4)]
    unwatched = [special, build_ref(3, 5)]

    chosen, reason = pick_next_episode(special, watched, unwatched, False)

    assert (chosen.season, chosen.number) == (3, 5)
    assert reason == "numeracao"


def test_on_deck_in_season_zero_is_kept_when_specials_are_included():
    special = build_ref(0, 1)

    chosen, reason = pick_next_episode(special, [], [special, build_ref(1, 1)], True)

    assert (chosen.season, chosen.number) == (0, 1)
    assert reason == "on-deck"


def test_included_special_below_the_last_seen_still_loses_to_the_numbering_rule():
    """Consequencia assumida: (0, N) e sempre inferior a (1, 1), logo um special nunca e
    escolhido depois de haver algo visto numa temporada normal, mesmo com INCLUDE_SPECIALS=true.
    E o preco de garantir os criterios 11 e 16; esta documentado, nao e um bug."""
    special = build_ref(0, 1)

    chosen, reason = pick_next_episode(special, [build_ref(1, 1)], [special], True)

    assert chosen is None
    assert reason == "sem episodios pendentes acima do ultimo visto"


def test_skipped_first_season_picks_season_two():
    """Criterio 11: T1 saltada, T2 vista ate E03 -> S02E04, nunca S01E01."""
    watched = [build_ref(2, 1), build_ref(2, 2), build_ref(2, 3)]
    unwatched = [build_ref(1, 1), build_ref(1, 2), build_ref(2, 4), build_ref(2, 5)]

    chosen, reason = pick_next_episode(None, watched, unwatched, False)

    assert (chosen.season, chosen.number) == (2, 4)
    assert reason == "numeracao"


def test_rewatch_of_an_old_season_keeps_pointing_at_the_highest_watched():
    """Criterio 16: visto ate S05E02, reviu S01E01 -> S05E03."""
    watched = [build_ref(1, 1), build_ref(5, 1), build_ref(5, 2)]
    unwatched = [build_ref(1, 2), build_ref(5, 3)]

    chosen, reason = pick_next_episode(None, watched, unwatched, False)

    assert (chosen.season, chosen.number) == (5, 3)
    assert reason == "numeracao"


def test_on_deck_that_went_backwards_is_discarded():
    """Criterio 16, caminho real: o On Deck do servidor recua ao rever um episodio antigo."""
    watched = [build_ref(1, 1), build_ref(5, 1), build_ref(5, 2)]
    unwatched = [build_ref(1, 2), build_ref(5, 3)]

    chosen, reason = pick_next_episode(build_ref(1, 2), watched, unwatched, False)

    assert (chosen.season, chosen.number) == (5, 3)
    assert reason == "numeracao"


def test_partially_watched_episode_at_the_advance_point_is_chosen():
    """Criterio 10: viewOffset > 0 e viewCount == 0 -> continua pendente e e o escolhido."""
    half = build_ref(2, 4, view_count=0, view_offset=900_000)
    watched = [build_ref(2, 3)]

    chosen, reason = pick_next_episode(half, watched, [half, build_ref(2, 5)], False)

    assert (chosen.season, chosen.number) == (2, 4)
    assert reason == "on-deck"


def test_partially_watched_episode_below_the_last_seen_is_ignored():
    """A regra de numeracao vence: um episodio a meio abaixo do maximo visto e ignorado."""
    half = build_ref(2, 5, view_offset=900_000)
    watched = [build_ref(5, 10)]
    unwatched = [half, build_ref(5, 11)]

    chosen, reason = pick_next_episode(half, watched, unwatched, False)

    assert (chosen.season, chosen.number) == (5, 11)
    assert reason == "numeracao"


def test_never_watched_show_picks_the_first_unwatched():
    unwatched = [build_ref(1, 2), build_ref(1, 1), build_ref(2, 1)]

    chosen, reason = pick_next_episode(None, [], unwatched, False)

    assert (chosen.season, chosen.number) == (1, 1)
    assert reason == "primeiro-nao-visto"


def test_fully_watched_show_is_excluded():
    chosen, reason = pick_next_episode(None, [build_ref(1, 1)], [], False)

    assert chosen is None
    assert reason == "sem episodios nao vistos"


def test_nothing_pending_above_the_last_seen_is_excluded_with_a_reason():
    watched = [build_ref(5, 10)]
    unwatched = [build_ref(2, 1)]

    chosen, reason = pick_next_episode(None, watched, unwatched, False)

    assert chosen is None
    assert reason == "sem episodios pendentes acima do ultimo visto"


def test_specials_are_excluded_from_last_seen_when_disabled():
    """Um special visto nao pode passar a ser o tecto da numeracao."""
    watched = [build_ref(0, 99), build_ref(1, 1)]
    unwatched = [build_ref(1, 2)]

    chosen, _ = pick_next_episode(None, watched, unwatched, False)

    assert (chosen.season, chosen.number) == (1, 2)


def test_unsorted_unwatched_input_is_sorted_before_choosing():
    """show.unwatched() nao ordena: a ordenacao explicita e obrigatoria."""
    unwatched = [build_ref(10, 1), build_ref(2, 3), build_ref(2, 10), build_ref(2, 2)]

    chosen, _ = pick_next_episode(None, [build_ref(2, 1)], unwatched, False)

    assert (chosen.season, chosen.number) == (2, 2)


def test_to_ref_reads_season_from_season_number_property():
    show = FakeShow("Serie A", "plex://show/a", sort_title="Serie A")
    episode = FakeEpisode(3, 7, rating_key=4242)

    ref = to_ref(episode, show)

    assert (ref.season, ref.number, ref.rating_key) == (3, 7, 4242)
    assert ref.show_sort_title == "Serie A"


def test_to_ref_returns_none_when_numbering_is_missing():
    show = FakeShow("Serie A", "plex://show/a")
    episode = FakeEpisode(3, 7)
    episode.seasonNumber = None

    assert to_ref(episode, show) is None


def test_evaluate_show_always_reads_watched_even_when_on_deck_exists():
    """A1: onDeck() e uma sugestao validada, nao uma autoridade."""
    from main import evaluate_show

    on_deck = FakeEpisode(1, 2)
    show = FakeShow(
        "Serie A",
        "plex://show/a",
        on_deck=on_deck,
        watched=[FakeEpisode(5, 1, view_count=1)],
        unwatched=[FakeEpisode(1, 2), FakeEpisode(5, 2)],
    )

    chosen, reason = evaluate_show(show, include_specials=False)

    assert "watched" in show.calls
    assert (chosen.season, chosen.number) == (5, 2)
    assert reason == "numeracao"
```

Executar: `python3 -m pytest tests/test_next_episode.py -q`
Esperado: FALHA — `ImportError: cannot import name 'pick_next_episode' from 'main'`.

- [ ] **Passo 2: implementar a camada pura e o adaptador**

Acrescentar a `main.py`, na secção da lógica pura:

```python
# --------------------------------------------------------------------------------------
# Escolha do proximo episodio (camada pura)
# --------------------------------------------------------------------------------------


def episode_key(ref: EpisodeRef) -> tuple[int, int]:
    return (ref.season, ref.number)


def is_allowed(ref: EpisodeRef, include_specials: bool) -> bool:
    return include_specials or ref.season != SEASON_SPECIALS


def pick_next_episode(
    on_deck: EpisodeRef | None,
    watched: Sequence[EpisodeRef],
    unwatched: Sequence[EpisodeRef],
    include_specials: bool,
) -> tuple[EpisodeRef | None, str]:
    """Escolhe o proximo episodio por ver de uma serie. Funcao pura.

    Resolucao canonica (spec §5.1 corrigida):
      1. ultimo_visto = max((temporada, episodio)) sobre os vistos permitidos — calculado
         SEMPRE, tambem quando onDeck() devolve algo, porque o On Deck do servidor recua
         quando se reve um episodio antigo.
      2. onDeck() e aceite apenas se for permitido (temporada 0 vs INCLUDE_SPECIALS) e se
         a sua numeracao for ESTRITAMENTE maior que ultimo_visto.
      3. Caso contrario, primeiro nao-visto ordenado por (temporada, episodio) estritamente
         acima de ultimo_visto.
      4. Se nada foi visto, o primeiro nao-visto ordenado.
      5. Se nao houver nada acima de ultimo_visto, a serie nao entra na playlist.

    A regra de numeracao vence sobre "episodio a meio": um episodio a meio abaixo do maximo
    visto e ignorado (o motivo devolvido e registado em DEBUG pelo chamador).

    Consequencia assumida de (temporada, episodio): (0, N) < (1, 1), logo com
    INCLUDE_SPECIALS=true um special so e escolhido enquanto nao houver nada visto numa
    temporada normal. E o preco de garantir os criterios 11 e 16.
    """
    allowed_watched = [ref for ref in watched if is_allowed(ref, include_specials)]
    candidates = sorted(
        (ref for ref in unwatched if is_allowed(ref, include_specials)),
        key=episode_key,  # show.unwatched() nao ordena: obrigatorio ordenar aqui
    )
    last_seen = max((episode_key(ref) for ref in allowed_watched), default=None)

    if (
        on_deck is not None
        and is_allowed(on_deck, include_specials)
        and (last_seen is None or episode_key(on_deck) > last_seen)
    ):
        return on_deck, "on-deck"

    if not candidates:
        return None, "sem episodios nao vistos"

    if last_seen is None:
        return candidates[0], "primeiro-nao-visto"

    chosen = next((ref for ref in candidates if episode_key(ref) > last_seen), None)
    if chosen is None:
        return None, "sem episodios pendentes acima do ultimo visto"
    return chosen, "numeracao"
```

E o adaptador, na secção dos adaptadores:

```python
def to_ref(episode, show) -> EpisodeRef | None:
    """Converte um Episode do plexapi em EpisodeRef.

    Usa episode.seasonNumber (propriedade) e nao parentIndex cru: parentIndex e None quando
    as temporadas estao escondidas na serie, e comparar None com int rebenta em sorted()/max().
    """
    season, number = episode.seasonNumber, episode.index
    if season is None or number is None:
        return None

    airdate = episode.originallyAvailableAt
    if isinstance(airdate, datetime):
        airdate = airdate.date()

    return EpisodeRef(
        rating_key=episode.ratingKey,
        season=season,
        number=number,
        title=episode.title or "",
        show_title=show.title,
        show_sort_title=getattr(show, "titleSort", None) or show.title,
        airdate=airdate,
        view_count=episode.viewCount or 0,
        view_offset=episode.viewOffset or 0,
    )


def _refs(episodes, show) -> list[EpisodeRef]:
    refs = []
    for episode in episodes:
        ref = to_ref(episode, show)
        if ref is None:
            log.debug("%s: episodio sem numeracao utilizavel, ignorado", show.title)
            continue
        refs.append(ref)
    return refs


def evaluate_show(show, *, include_specials: bool) -> tuple[EpisodeRef | None, str]:
    """Le o estado da serie no servidor e delega a decisao na funcao pura.

    watched() e chamado SEMPRE (e nao apenas no fallback): e o que valida o resultado de
    onDeck() e o que alimenta o campo DEBUG "episodio mais alto visto".
    """
    on_deck_episode = show.onDeck()
    on_deck = to_ref(on_deck_episode, show) if on_deck_episode is not None else None
    watched = _refs(show.watched(), show)
    unwatched = _refs(show.unwatched(), show)

    chosen, reason = pick_next_episode(on_deck, watched, unwatched, include_specials)
    # Calculado sobre a MESMA lista filtrada que pick_next_episode usa: com
    # INCLUDE_SPECIALS=false e um unico special visto, `watched` cru daria
    # mais_alto_visto=S00E99 enquanto a decisao tratou ultimo_visto como None — o campo
    # mentiria exactamente onde e usado (verificacao manual do criterio 16).
    highest = max(
        (episode_key(ref) for ref in watched if is_allowed(ref, include_specials)),
        default=None,
    )
    log.debug(
        "%s: ratingKey=%s episodios=%d nao_vistos=%d mais_alto_visto=%s escolhido=%s motivo=%s",
        show.title,
        show.ratingKey,
        len(watched) + len(unwatched),
        len(unwatched),
        f"S{highest[0]:02d}E{highest[1]:02d}" if highest else "-",
        chosen.label if chosen else "-",
        reason,
    )
    return chosen, reason
```

Acrescentar `from collections.abc import Mapping, Sequence` aos imports.

- [ ] **Passo 3: verificar**

Executar: `python3 -m pytest tests/test_next_episode.py -q`
Esperado: PASSA — 18 testes, incluindo os critérios 10, 11 e 16.

- [ ] **Passo 4: commit**

```bash
git add main.py tests/test_next_episode.py
git commit -m "feat: pick next unwatched episode with validated on-deck and numbering fallback"
```

---

## Tarefa 8: Ordenação da lista desejada

**Ficheiros:**

- Modificar: `main.py`
- Criar: `tests/test_ordering.py`

- [ ] **Passo 1: escrever o teste que falha**

Criar `tests/test_ordering.py`:

```python
from __future__ import annotations

from datetime import date

from main import sort_wanted
from tests.conftest import build_ref


def test_airdate_order_is_ascending():
    late = build_ref(1, 2, show_title="B", airdate=date(2026, 5, 1))
    early = build_ref(1, 1, show_title="A", airdate=date(2024, 1, 1))

    assert [r.show_title for r in sort_wanted([late, early], "airdate")] == ["A", "B"]


def test_episodes_without_airdate_sort_last_without_typeerror():
    unknown = build_ref(1, 1, show_title="Sem data", airdate=None)
    known = build_ref(1, 1, show_title="Com data", airdate=date(2026, 1, 1))

    ordered = sort_wanted([unknown, known], "airdate")

    assert [r.show_title for r in ordered] == ["Com data", "Sem data"]


def test_several_episodes_without_airdate_do_not_compare_none():
    refs = [build_ref(1, 1, show_title=title) for title in ("Zeta", "Alfa", "Mu")]

    ordered = sort_wanted(refs, "airdate")

    assert [r.show_title for r in ordered] == ["Alfa", "Mu", "Zeta"]


def test_title_order_uses_the_show_sort_title():
    refs = [
        build_ref(1, 1, show_title="The Wire", sort_title="Wire, The"),
        build_ref(1, 1, show_title="Andor", sort_title="Andor"),
    ]

    assert [r.show_title for r in sort_wanted(refs, "title")] == ["Andor", "The Wire"]


def test_title_order_breaks_ties_by_season_and_episode():
    refs = [
        build_ref(2, 1, show_title="A"),
        build_ref(1, 9, show_title="A"),
        build_ref(1, 2, show_title="A"),
    ]

    ordered = sort_wanted(refs, "title")

    assert [(r.season, r.number) for r in ordered] == [(1, 2), (1, 9), (2, 1)]


def test_sorting_is_stable_and_does_not_mutate_the_input():
    refs = [build_ref(1, 2, show_title="B"), build_ref(1, 1, show_title="A")]
    snapshot = list(refs)

    sort_wanted(refs, "airdate")

    assert refs == snapshot
```

Executar: `python3 -m pytest tests/test_ordering.py -q`
Esperado: FALHA — `ImportError: cannot import name 'sort_wanted' from 'main'`.

- [ ] **Passo 2: implementar**

Acrescentar a `main.py`, na camada pura:

```python
def sort_wanted(refs: Sequence[EpisodeRef], order: str) -> list[EpisodeRef]:
    """Ordena a lista desejada. Funcao pura, nunca compara None com data.

    order == "title": titulo da SERIE (titleSort quando existe), ascendente, desempate por
    (temporada, episodio). order == "airdate": data de estreia do episodio ascendente, sem
    data por ultimo, desempate por titulo da serie e numeracao.
    """
    if order == "title":
        return sorted(refs, key=lambda ref: (ref.show_sort_title.lower(), ref.season, ref.number))

    return sorted(
        refs,
        key=lambda ref: (
            ref.airdate is None,  # False (0) antes de True (1): sem data vai para o fim
            ref.airdate or date.min,  # so comparado entre si dentro de cada grupo
            ref.show_sort_title.lower(),
            ref.season,
            ref.number,
        ),
    )
```

Registar o WARNING de §10 no chamador (ver Tarefa 12): `log.warning("%s: episodio sem data de estreia", ref.label)`.

- [ ] **Passo 3: verificar**

Executar: `python3 -m pytest tests/test_ordering.py -q`
Esperado: PASSA — 6 testes.

- [ ] **Passo 4: commit**

```bash
git add main.py tests/test_ordering.py
git commit -m "feat: sort wanted episodes by ORDER without comparing None dates"
```

---

## Tarefa 9: Reconciliação da playlist in loco

**Ficheiros:**

- Modificar: `main.py`, `tests/conftest.py`
- Criar: `tests/test_reconcile.py`

- [ ] **Passo 1: escrever o teste que falha**

Acrescentar a `tests/conftest.py`:

```python
class FakePlaylist:
    def __init__(self, title: str, items=None, *, smart=False, rating_key: int = 777):
        self.title = title
        self.smart = smart
        self.playlistType = "video"  # noqa: N815
        self.ratingKey = rating_key  # noqa: N815
        self._items = list(items or [])
        self.operations: list[tuple[str, tuple[int, ...]]] = []
        self.reloads = 0
        self.deleted = False

    def items(self):
        return list(self._items)

    def reload(self):
        self.reloads += 1
        return self

    def addItems(self, items):  # noqa: N802
        self.operations.append(("add", tuple(i.ratingKey for i in items)))
        self._items.extend(items)
        return self

    def removeItems(self, items):  # noqa: N802
        keys = {i.ratingKey for i in items}
        self.operations.append(("remove", tuple(sorted(keys))))
        self._items = [i for i in self._items if i.ratingKey not in keys]
        return self

    def delete(self):
        self.deleted = True
```

Criar `tests/test_reconcile.py`:

```python
from __future__ import annotations

import pytest

from main import (
    ConfigError,
    Diff,
    ReconcileOutcome,
    compute_diff,
    find_playlist,
    reconcile,
)
from tests.conftest import FakeEpisode, FakePlaylist, FakeServer


def _episodes(*keys):
    return [FakeEpisode(1, i, rating_key=key) for i, key in enumerate(keys, start=1)]


def test_compute_diff_is_pure_and_order_stable():
    diff = compute_diff(current_keys=[1, 2, 3], wanted_keys=[3, 4, 5])

    assert diff == Diff(to_add=(4, 5), to_remove=(1, 2))


def test_identical_sets_produce_an_empty_diff():
    assert compute_diff([2, 1], [1, 2]) == Diff(to_add=(), to_remove=())


def test_find_playlist_matches_the_title_exactly_ignoring_case():
    server = FakeServer(
        playlists=[FakePlaylist("Pendentes antigas"), FakePlaylist("pendentes (auto)")]
    )

    found, duplicates = find_playlist(server, "Pendentes (auto)")

    assert found.title == "pendentes (auto)"
    assert duplicates == []


def test_find_playlist_reports_homonymous_playlists():
    first = FakePlaylist("Pendentes (auto)", rating_key=1)
    second = FakePlaylist("Pendentes (auto)", rating_key=2)
    server = FakeServer(playlists=[first, second])

    found, duplicates = find_playlist(server, "Pendentes (auto)")

    assert found is None
    assert [p.ratingKey for p in duplicates] == [1, 2]


def test_creates_the_playlist_when_it_does_not_exist():
    created = {}

    def creator(items):
        created["keys"] = [i.ratingKey for i in items]
        return FakePlaylist("Pendentes (auto)", items)

    outcome = reconcile(
        playlist=None,
        wanted=_episodes(10, 20),
        dry_run=False,
        creator=creator,
        allow_delete=True,
    )

    assert created["keys"] == [10, 20]  # ordem preservada: e a que ORDER produziu
    assert outcome.added == 2
    assert outcome.removed == 0


def test_dry_run_never_calls_the_creator():
    def creator(items):
        raise AssertionError("nao deve ser chamado em DRY_RUN")

    outcome = reconcile(
        playlist=None, wanted=_episodes(10), dry_run=True, creator=creator, allow_delete=True
    )

    assert outcome.added == 1


def test_removes_before_adding_and_reloads_between_writes():
    """Ordem por omissao: removeItems resolve o playlistItemID contra a cache de items(),
    e essa resolucao so e fiavel enquanto a cache e anterior a mutacao."""
    playlist = FakePlaylist("Pendentes (auto)", items=_episodes(1, 2))

    reconcile(
        playlist=playlist,
        wanted=_episodes(2, 3),
        dry_run=False,
        creator=None,
        allow_delete=True,
    )

    assert [op for op, _ in playlist.operations] == ["remove", "add"]
    assert playlist.operations[0] == ("remove", (1,))
    assert playlist.operations[1] == ("add", (3,))
    assert playlist.reloads >= 2


def test_a_total_replacement_inverts_the_order():
    """Excecao obrigatoria: se to_remove cobre TODOS os itens actuais e to_add nao e vazio,
    remover primeiro deixaria a playlist transitoriamente vazia, e nao esta verificado que o
    servidor mantenha uma playlist com zero itens."""
    playlist = FakePlaylist("Pendentes (auto)", items=_episodes(1, 2))

    reconcile(
        playlist=playlist,
        wanted=_episodes(3, 4),
        dry_run=False,
        creator=None,
        allow_delete=True,
    )

    assert [op for op, _ in playlist.operations] == ["add", "remove"]
    assert playlist.reloads >= 2


def test_a_smart_playlist_is_never_touched(caplog):
    """Criterio 18: ERROR, notificacao kind="config", playlist inalterada e codigo 4."""
    playlist = FakePlaylist("Pendentes (auto)", items=_episodes(1), smart=True)

    with caplog.at_level("ERROR", logger="pendentes"), pytest.raises(ConfigError) as caught:
        reconcile(
            playlist=playlist,
            wanted=_episodes(2),
            dry_run=False,
            creator=None,
            allow_delete=True,
        )

    assert caught.value.reason == "playlist-smart"
    assert playlist.operations == []
    assert playlist.reloads == 0


def test_identical_sets_write_nothing_and_log_no_changes(caplog):
    playlist = FakePlaylist("Pendentes (auto)", items=_episodes(1, 2))

    with caplog.at_level("INFO", logger="pendentes"):
        outcome = reconcile(
            playlist=playlist,
            wanted=_episodes(2, 1),
            dry_run=False,
            creator=None,
            allow_delete=True,
        )

    assert playlist.operations == []
    assert outcome.added == 0 and outcome.removed == 0
    assert any("sem alteracoes" in r.getMessage() for r in caplog.records)


def test_empty_wanted_deletes_the_playlist_when_deletion_is_allowed():
    playlist = FakePlaylist("Pendentes (auto)", items=_episodes(1))

    outcome = reconcile(
        playlist=playlist, wanted=[], dry_run=False, creator=None, allow_delete=True
    )

    assert playlist.deleted is True
    assert outcome.deleted is True


def test_empty_wanted_keeps_the_playlist_when_deletion_is_not_allowed(caplog):
    playlist = FakePlaylist("Pendentes (auto)", items=_episodes(1))

    with caplog.at_level("INFO", logger="pendentes"):
        outcome = reconcile(
            playlist=playlist, wanted=[], dry_run=False, creator=None, allow_delete=False
        )

    assert playlist.deleted is False
    assert playlist.operations == []
    assert outcome.deleted is False
    assert any("proxima iteracao" in r.getMessage() for r in caplog.records)


def test_empty_wanted_without_playlist_is_a_silent_noop(caplog):
    with caplog.at_level("INFO", logger="pendentes"):
        outcome = reconcile(
            playlist=None, wanted=[], dry_run=False, creator=None, allow_delete=True
        )

    assert outcome.added == 0 and outcome.removed == 0 and outcome.deleted is False
    assert any("sem alteracoes" in r.getMessage() for r in caplog.records)


def test_dry_run_logs_the_plan_and_writes_nothing(caplog):
    playlist = FakePlaylist("Pendentes (auto)", items=_episodes(1, 2))

    with caplog.at_level("INFO", logger="pendentes"):
        outcome = reconcile(
            playlist=playlist, wanted=_episodes(2, 3), dry_run=True, creator=None, allow_delete=True
        )

    assert playlist.operations == []
    assert outcome.added == 1 and outcome.removed == 1
    messages = " ".join(r.getMessage() for r in caplog.records)
    assert "+ " in messages and "- " in messages
    assert "dry-run" in messages


def test_reconcile_preserves_the_playlist_rating_key():
    playlist = FakePlaylist("Pendentes (auto)", items=_episodes(1), rating_key=4242)

    reconcile(
        playlist=playlist, wanted=_episodes(1, 2), dry_run=False, creator=None, allow_delete=True
    )

    assert playlist.ratingKey == 4242
    assert playlist.deleted is False


def test_missing_item_on_remove_is_idempotent_not_an_error():
    from plexapi.exceptions import NotFound

    class PickyPlaylist(FakePlaylist):
        def removeItems(self, items):  # noqa: N802
            raise NotFound('Item with title "x" not found in the playlist')

    playlist = PickyPlaylist("Pendentes (auto)", items=_episodes(1, 2))

    outcome = reconcile(
        playlist=playlist, wanted=_episodes(2), dry_run=False, creator=None, allow_delete=True
    )

    assert outcome.removed == 1  # tratado como ja removido
```

Executar: `python3 -m pytest tests/test_reconcile.py -q`
Esperado: FALHA — `ImportError: cannot import name 'Diff' from 'main'`.

- [ ] **Passo 2: implementar**

Acrescentar a `main.py`:

```python
# --------------------------------------------------------------------------------------
# Reconciliacao da playlist
# --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Diff:
    to_add: tuple[int, ...]
    to_remove: tuple[int, ...]

    @property
    def is_empty(self) -> bool:
        return not self.to_add and not self.to_remove


@dataclass(frozen=True, slots=True)
class ReconcileOutcome:
    added: int
    removed: int
    playlist_size: int
    deleted: bool = False
    blocked: str | None = None


def compute_diff(current_keys: Sequence[int], wanted_keys: Sequence[int]) -> Diff:
    """Compara CONJUNTOS de ratingKey mantendo ordem deterministica. Funcao pura."""
    current, wanted = set(current_keys), set(wanted_keys)
    return Diff(
        to_add=tuple(key for key in wanted_keys if key not in current),
        to_remove=tuple(key for key in current_keys if key not in wanted),
    )


def find_playlist(plex, name: str) -> tuple[object | None, list]:
    """Localiza a playlist por titulo exacto (sem sensibilidade a maiusculas).

    Nao usar plex.playlists(title=...) — o parametro title do servidor e correspondencia
    PARCIAL e apanharia "Pendentes antigas". O Plex permite homonimas: se houver mais que
    uma, devolvemos (None, duplicados) e o chamador recusa-se a tocar em qualquer delas.
    """
    target = name.strip().lower()
    matches = [
        playlist
        for playlist in plex.playlists()
        if getattr(playlist, "playlistType", "video") == "video"
        and playlist.title.strip().lower() == target
    ]
    if len(matches) > 1:
        return None, matches
    return (matches[0] if matches else None), []


def reconcile(*, playlist, wanted, dry_run: bool, creator, allow_delete: bool) -> ReconcileOutcome:
    """Reconcilia in loco. Cadeia ordenada e mutuamente exclusiva; cada ramo termina aqui.

    1) desejados vazio -> apagar (se autorizado e se a playlist existir), senao no-op
    2) playlist inexistente e desejados nao vazio -> criar
    3) conjuntos iguais -> "sem alteracoes", zero escritas
    4) senao -> removeItems -> reload() -> addItems -> reload()

    ORDEM DAS ESCRITAS (spec §4, nota "ordem das escritas", correccao A11). Por omissao
    remove-se primeiro, porque removeItems resolve o playlistItemID a partir de
    playlist.items(), que e cache (cached_data_property) invalidada apenas por reload(), e
    sobre a cache anterior a mutacao essa resolucao e fiavel.

    EXCECAO OBRIGATORIA: quando to_remove cobre TODOS os itens actuais e to_add nao e vazio
    (substituicao total, o que acontece quando o utilizador acaba varias series de uma vez),
    inverte-se para addItems -> reload() -> removeItems -> reload(), para nunca deixar a
    playlist transitoriamente vazia — nao esta verificado que o servidor mantenha uma playlist
    com zero itens. O reload() intermedio e o que torna a inversao segura.
    """
    wanted_by_key = {episode.ratingKey: episode for episode in wanted}

    if not wanted_by_key:
        if playlist is None:
            log.info("sem alteracoes")
            return ReconcileOutcome(0, 0, 0)
        if not allow_delete:
            # String LITERAL, nao parafrasear: e a linha que o criterio 7 da spec faz grep,
            # e esta listada em §10 como INFO. Os outros motivos de eliminacao bloqueada
            # (watchlist indisponivel, zero emparelhadas, salvaguarda de adopcao) sao WARNING
            # e ja foram emitidos por decide_reconciliation() / guard_playlist() antes de
            # chegarmos aqui — este ramo cobre apenas "primeira das duas iteracoes a vazio".
            log.info("playlist vazia confirmada na proxima iteracao")
            return ReconcileOutcome(0, 0, len(playlist.items()))
        removed = len(playlist.items())
        log.info("conjunto desejado vazio: a apagar a playlist %r", playlist.title)
        if not dry_run:
            playlist.delete()
        return ReconcileOutcome(0, removed, 0, deleted=True)

    if playlist is None:
        for episode in wanted:
            log.info("+ %s", _episode_label(episode))
        if dry_run:
            log.info("dry-run: playlist seria criada com %d episodios", len(wanted))
            return ReconcileOutcome(len(wanted), 0, len(wanted))
        creator(list(wanted))  # Playlist.create nunca com items=[]: levanta BadRequest
        return ReconcileOutcome(len(wanted), 0, len(wanted))

    playlist.reload()
    current = {episode.ratingKey: episode for episode in playlist.items()}
    diff = compute_diff(list(current), list(wanted_by_key))

    if diff.is_empty:
        log.info("sem alteracoes")
        return ReconcileOutcome(0, 0, len(current))

    for key in diff.to_add:
        log.info("+ %s", _episode_label(wanted_by_key[key]))
    for key in diff.to_remove:
        log.info("- %s", _episode_label(current[key]))

    if dry_run:
        log.info(
            "dry-run: +%d -%d, nenhuma escrita executada", len(diff.to_add), len(diff.to_remove)
        )
        return ReconcileOutcome(
            len(diff.to_add),
            len(diff.to_remove),
            len(current) + len(diff.to_add) - len(diff.to_remove),
        )

    def _add() -> None:
        if not diff.to_add:
            return
        playlist.addItems([wanted_by_key[key] for key in diff.to_add])
        playlist.reload()  # obrigatorio: a cache de items() ficou obsoleta

    def _remove() -> None:
        if not diff.to_remove:
            return
        try:
            playlist.removeItems([current[key] for key in diff.to_remove])
        except NotFound:
            log.debug("removeItems: item ja nao estava na playlist, tratado como idempotente")
        playlist.reload()  # obrigatorio: a cache de items() ficou obsoleta

    # Remover primeiro por omissao; inverter apenas na substituicao total.
    if set(diff.to_remove) == set(current) and diff.to_add:
        _add()
        _remove()
    else:
        _remove()
        _add()

    return ReconcileOutcome(
        len(diff.to_add),
        len(diff.to_remove),
        len(current) + len(diff.to_add) - len(diff.to_remove),
    )
```

Acrescentar o helper e as guardas que protegem a playlist antes de qualquer escrita:

```python
def _episode_label(episode) -> str:
    season = getattr(episode, "seasonNumber", None)
    number = getattr(episode, "index", None)
    title = getattr(episode, "title", "")
    if season is None or number is None:
        return f"{title} (ratingKey={episode.ratingKey})"
    return f"S{season:02d}E{number:02d} {title}"


def guard_playlist(plex, name: str):
    """Devolve a playlist de destino, ou None se nao existir.

    Playlist smart e playlists homonimas sao ERROS DE CONFIGURACAO (spec §8): levantam
    ConfigError com o slug em `reason`, e o loop trata disso como qualquer outro erro de
    configuracao — ERROR, notificacao com kind="config", e terminar com codigo 4. E o que os
    criterios 18 e 19 exigem, e o que faz o container ficar visivelmente parado: nada vai
    mudar sem intervencao humana. Devolver um "motivo de bloqueio" e continuar o loop nao
    notificaria ninguem.
    """
    playlist, duplicates = find_playlist(plex, name)

    if duplicates:
        raise ConfigError(
            f"PLAYLIST_NAME: existem {len(duplicates)} playlists com o titulo {name!r} "
            f"(ratingKey={','.join(str(p.ratingKey) for p in duplicates)}). "
            "Nenhuma foi tocada — apagar ou renomear as duplicadas.",
            reason="playlists-homonimas",
        )

    if playlist is not None and playlist.smart:
        raise ConfigError(
            f"PLAYLIST_NAME: a playlist {name!r} (ratingKey={playlist.ratingKey}) e smart e "
            "nao pode ser reconciliada. Nada foi alterado.",
            reason="playlist-smart",
        )

    if playlist is not None:
        alheios = [i for i in playlist.items() if getattr(i, "type", "episode") != "episode"]
        if alheios:
            log.warning(
                "a playlist %r contem %d itens que nao sao episodios; a apropriar-se dela "
                "mas NUNCA a apagar (salvaguarda de primeira adopcao, spec §7/A13)",
                name,
                len(alheios),
            )

    return playlist


def make_creator(plex, name: str, order: str):
    """Fabrica do criador de playlist, isolando Playlist.create para os testes."""

    def creator(items):
        from plexapi.playlist import Playlist

        log.info("a criar a playlist %r com %d episodios (ordem=%s)", name, len(items), order)
        return Playlist.create(plex, title=name, items=items)

    return creator
```

- [ ] **Passo 3: verificar**

Executar: `python3 -m pytest tests/test_reconcile.py -q`
Esperado: PASSA — 16 testes.

- [ ] **Passo 4: commit**

```bash
git add main.py tests/conftest.py tests/test_reconcile.py
git commit -m "feat: reconcile playlist in place with smart and homonym guards"
```

---

## Tarefa 10: Política de erros, sinais e loop

**Ficheiros:**

- Modificar: `main.py`
- Criar: `tests/test_errors.py`

- [ ] **Passo 1: escrever o teste que falha**

Criar `tests/test_errors.py`:

```python
from __future__ import annotations

import logging
import threading

import pytest

from main import (
    AUTH_BACKOFF_SECONDS,
    EXIT_CONFIG,
    EXIT_OK,
    AuthError,
    ConfigError,
    IterationResult,
    LoopState,
    TransientError,
    main,
    run_forever,
)


class RecordingNotifier:
    def __init__(self):
        self.auth_calls = 0
        self.config_calls = 0

    def notify_auth_once(self, message):
        self.auth_calls += 1

    def notify_config(self, message):
        self.config_calls += 1


def _config(**overrides):
    from main import load_config

    env = {"PLEX_TOKEN": "abc", "PLEX_SERVER_NAME": "Casa", "INTERVAL_MINUTES": "5"}
    env.update(overrides)
    return load_config(env)


def test_config_error_terminates_the_loop_with_code_4():
    notifier = RecordingNotifier()

    def iteration(config, state):
        raise ConfigError("TV_LIBRARY: biblioteca inexistente: 'Anmie'")

    code = run_forever(
        _config(),
        threading.Event(),
        notifier,
        LoopState(),
        iteration=iteration,
        waiter=lambda *_: True,
    )

    assert code == EXIT_CONFIG
    assert notifier.config_calls == 1


def test_transient_error_keeps_the_loop_alive_and_retries_next_iteration():
    calls = {"n": 0}
    stop = threading.Event()

    def iteration(config, state):
        calls["n"] += 1
        if calls["n"] >= 2:
            stop.set()
        raise TransientError("ligacao ao servidor: BadRequest: (503)")

    code = run_forever(
        _config(),
        stop,
        RecordingNotifier(),
        LoopState(),
        iteration=iteration,
        waiter=lambda *_: True,
    )

    assert code == EXIT_OK
    assert calls["n"] == 2


def test_unexpected_exception_is_logged_with_stack_trace_and_the_loop_continues(caplog):
    calls = {"n": 0}
    stop = threading.Event()

    def iteration(config, state):
        calls["n"] += 1
        stop.set()
        raise ZeroDivisionError("bug numa serie")

    with caplog.at_level(logging.ERROR, logger="pendentes"):
        code = run_forever(
            _config(),
            stop,
            RecordingNotifier(),
            LoopState(),
            iteration=iteration,
            waiter=lambda *_: True,
        )

    assert code == EXIT_OK
    assert any(record.exc_info for record in caplog.records)


def test_auth_error_notifies_once_and_waits_six_hours():
    waits: list[float] = []
    calls = {"n": 0}
    stop = threading.Event()
    notifier = RecordingNotifier()

    def iteration(config, state):
        calls["n"] += 1
        if calls["n"] >= 3:
            stop.set()
        raise AuthError("401 unauthorized")

    def waiter(seconds, _stop, **kwargs):
        waits.append(seconds)
        return True

    run_forever(_config(), stop, notifier, LoopState(), iteration=iteration, waiter=waiter)

    assert notifier.auth_calls == 1  # criterio 13: uma unica notificacao
    assert waits[0] == AUTH_BACKOFF_SECONDS
    assert AUTH_BACKOFF_SECONDS != _config().interval_minutes * 60


def test_auth_backoff_is_independent_from_the_default_interval():
    """C10: a coincidencia 6h vs INTERVAL_MINUTES=360 nao pode virar acoplamento."""
    from main import DEFAULT_INTERVAL_MINUTES

    assert AUTH_BACKOFF_SECONDS == 6 * 60 * 60
    assert DEFAULT_INTERVAL_MINUTES * 60 == AUTH_BACKOFF_SECONDS  # valor igual...
    assert "AUTH_BACKOFF_SECONDS" != "INTERVAL_MINUTES"  # ...constantes distintas


def test_sigterm_sets_the_stop_flag_and_the_loop_exits_cleanly():
    import os
    import signal

    from main import install_signal_handlers

    stop = threading.Event()
    install_signal_handlers(stop)
    os.kill(os.getpid(), signal.SIGTERM)

    assert stop.is_set()

    code = run_forever(
        _config(),
        stop,
        RecordingNotifier(),
        LoopState(),
        iteration=lambda *_: IterationResult(),
        waiter=lambda *_: True,
    )
    assert code == EXIT_OK


def test_missing_token_exits_with_code_4(monkeypatch, caplog):
    monkeypatch.delenv("PLEX_TOKEN", raising=False)
    monkeypatch.setenv("PLEX_SERVER_NAME", "Casa")

    with caplog.at_level(logging.ERROR, logger="pendentes"):
        code = main(env={"PLEX_SERVER_NAME": "Casa"})

    assert code == EXIT_CONFIG
    assert any("PLEX_TOKEN" in r.getMessage() for r in caplog.records)


def test_second_instance_exits_zero_when_the_lock_is_taken(tmp_path, caplog):
    from main import acquire_lock

    lock_path = str(tmp_path / "lock")
    held = acquire_lock(lock_path)
    assert held is not None

    with caplog.at_level(logging.INFO, logger="pendentes"):
        code = main(env={"PLEX_TOKEN": "abc", "PLEX_SERVER_NAME": "Casa"}, lock_path=lock_path)

    assert code == EXIT_OK
    assert any("outra execucao em curso" in r.getMessage() for r in caplog.records)


def test_partial_failure_aborts_reconciliation_and_leaves_the_playlist_intact():
    """A2: uma falha de leitura numa serie nunca pode remover itens da playlist."""
    from main import decide_reconciliation

    decision = decide_reconciliation(
        watchlist_ok=True, watchlist_size=10, matched=9, failed_shows=1, wanted_count=8
    )

    assert decision.abort is True
    assert decision.reason == "avaliacao-parcial"


def test_zero_matched_shows_never_deletes_the_playlist():
    """A3: watchlist nao vazia e zero emparelhadas -> WARNING, playlist intacta."""
    from main import decide_reconciliation

    decision = decide_reconciliation(
        watchlist_ok=True, watchlist_size=12, matched=0, failed_shows=0, wanted_count=0
    )

    assert decision.abort is True
    assert decision.reason == "zero-emparelhadas"


def test_genuinely_empty_watchlist_allows_deletion():
    from main import decide_reconciliation

    decision = decide_reconciliation(
        watchlist_ok=True, watchlist_size=0, matched=0, failed_shows=0, wanted_count=0
    )

    assert decision.abort is False
    assert decision.allow_delete is True


def test_deletion_requires_two_consecutive_empty_iterations():
    from main import LoopState, should_allow_delete

    state = LoopState()

    assert should_allow_delete(state) is False  # primeira vez: apenas confirma
    assert should_allow_delete(state) is True  # segunda iteracao consecutiva


def test_a_non_empty_iteration_resets_the_empty_streak():
    from main import LoopState, reset_empty_streak, should_allow_delete

    state = LoopState()
    should_allow_delete(state)
    reset_empty_streak(state)

    assert should_allow_delete(state) is False
```

Executar: `python3 -m pytest tests/test_errors.py -q`
Esperado: FALHA — `ImportError: cannot import name 'AUTH_BACKOFF_SECONDS' from 'main'`.

- [ ] **Passo 2: implementar**

Acrescentar a `main.py`:

```python
# --------------------------------------------------------------------------------------
# Decisoes de seguranca da reconciliacao (camada pura)
# --------------------------------------------------------------------------------------

AUTH_BACKOFF_SECONDS = 6 * 60 * 60  # constante propria, independente de INTERVAL_MINUTES


@dataclass(frozen=True, slots=True)
class ReconcileDecision:
    abort: bool
    allow_delete: bool
    reason: str | None = None


def decide_reconciliation(
    *, watchlist_ok: bool, watchlist_size: int, matched: int, failed_shows: int, wanted_count: int
) -> ReconcileDecision:
    """Decide se a reconciliacao pode correr. Funcao pura.

    Principio transversal: qualquer falha de leitura deixa a playlist como esta. Uma
    playlist desactualizada e aceitavel; uma playlist apagada por um timeout nao e.
    """
    if not watchlist_ok:
        return ReconcileDecision(abort=True, allow_delete=False, reason="watchlist-indisponivel")
    if failed_shows:
        return ReconcileDecision(abort=True, allow_delete=False, reason="avaliacao-parcial")
    if watchlist_size and matched == 0:
        return ReconcileDecision(abort=True, allow_delete=False, reason="zero-emparelhadas")
    if wanted_count == 0:
        return ReconcileDecision(abort=False, allow_delete=True, reason="conjunto-vazio")
    return ReconcileDecision(abort=False, allow_delete=False)


@dataclass(slots=True)
class LoopState:
    """Estado em memoria, nao persistido: reinicia com o container, por desenho."""

    empty_streak: int = 0
    auth_notified: bool = False
    watchlist_failures: int = 0
    first_iteration: bool = True


def should_allow_delete(state: LoopState) -> bool:
    """Exige duas iteracoes consecutivas com conjunto vazio antes de apagar (A3)."""
    state.empty_streak += 1
    return state.empty_streak >= 2


def reset_empty_streak(state: LoopState) -> None:
    state.empty_streak = 0


# --------------------------------------------------------------------------------------
# Sinais, esperas e loop
# --------------------------------------------------------------------------------------

HEARTBEAT_MAX_SECONDS = 60 * 60


def install_signal_handlers(stop: threading.Event) -> None:
    """Como PID 1 num container, sem handler explicito o SIGTERM e IGNORADO."""

    def handler(signum, _frame):
        log.info("sinal %s recebido: a terminar depois desta iteracao", signal.Signals(signum).name)
        stop.set()

    signal.signal(signal.SIGTERM, handler)
    signal.signal(signal.SIGINT, handler)


def wait_interruptibly(
    seconds: float, stop: threading.Event, *, heartbeat: float | None = None, label: str = ""
) -> bool:
    """Dorme em fatias, acordando de imediato quando o stop e accionado.

    Devolve True se a espera terminou por tempo, False se foi interrompida.
    """
    slice_seconds = min(seconds, heartbeat or seconds)
    remaining = seconds
    while remaining > 0:
        chunk = min(slice_seconds, remaining)
        if stop.wait(chunk):
            return False
        remaining -= chunk
        if remaining > 0 and label:
            log.info("resumo: estado=%s restante=%s", label, format_duration(remaining))
    return True


def run_forever(
    config: Config,
    stop: threading.Event,
    notifier,
    state: LoopState,
    *,
    iteration,
    waiter=wait_interruptibly,
) -> int:
    """O loop so termina por erro de configuracao ou por sinal. Tudo o resto e tentado de novo."""
    interval_seconds = config.interval_minutes * 60

    while not stop.is_set():
        started = time.monotonic()
        try:
            iteration(config, state)
        except ConfigError as exc:
            log.error("configuracao invalida: %s", exc)
            notifier.notify_config(str(exc))
            return EXIT_CONFIG
        except AuthError as exc:
            log.error("autenticacao falhada: %s", exc)
            notifier.notify_auth_once(str(exc))
            log_failure_summary("autenticacao", time.monotonic() - started)
            waiter(
                AUTH_BACKOFF_SECONDS,
                stop,
                heartbeat=min(interval_seconds, HEARTBEAT_MAX_SECONDS),
                label="espera-auth",
            )
            continue
        except TransientError as exc:
            log.warning("iteracao abortada: %s", exc)
            log_failure_summary("servidor-inacessivel", time.monotonic() - started)
        except Exception:
            log.exception("excecao inesperada")
            log_failure_summary("excecao-inesperada", time.monotonic() - started)

        if stop.is_set():
            break
        waiter(interval_seconds, stop)

    log.info("paragem limpa")
    return EXIT_OK


def main(*, env: Mapping[str, str] | None = None, lock_path: str = LOCK_PATH) -> int:
    environment = env if env is not None else os.environ

    try:
        config = load_config(environment)
    except ConfigError as exc:
        setup_logging("INFO")
        log.error("configuracao invalida: %s", exc)
        Notifier((environment.get("NOTIFY_WEBHOOK_URL") or "").strip() or None).notify_config(
            str(exc)
        )
        return EXIT_CONFIG

    setup_logging(config.log_level)
    lock_fd = acquire_lock(lock_path)
    if lock_fd is None:
        log.info("outra execucao em curso, a sair")
        return EXIT_OK

    try:
        import plexapi

        log_startup(config, plexapi.const.VERSION)
        stop = threading.Event()
        install_signal_handlers(stop)
        notifier = Notifier(config.notify_webhook_url)
        return run_forever(config, stop, notifier, LoopState(), iteration=run_iteration)
    finally:
        release_lock(lock_fd)


if __name__ == "__main__":
    raise SystemExit(main())
```

Acrescentar `import signal`, `import threading` aos imports do topo.

- [ ] **Passo 3: verificar**

Executar: `python3 -m pytest tests/test_errors.py -q`
Esperado: PASSA — 14 testes.

- [ ] **Passo 4: commit**

```bash
git add main.py tests/test_errors.py
git commit -m "feat: add error policy, signal handling and the entrypoint loop"
```

---

## Tarefa 11: Notificações por webhook

**Ficheiros:**

- Modificar: `main.py`
- Criar: `tests/test_notify.py`

- [ ] **Passo 1: escrever o teste que falha**

Criar `tests/test_notify.py`:

```python
from __future__ import annotations

import requests

from main import NOTIFY_TIMEOUT, Notifier


class FakeResponse:
    def __init__(self, status_code: int):
        self.status_code = status_code


class FakePoster:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls: list[dict] = []

    def post(self, url, json, timeout):
        self.calls.append({"url": url, "json": json, "timeout": timeout})
        outcome = self._responses.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_auth_payload_matches_the_spec():
    poster = FakePoster([FakeResponse(200)])
    notifier = Notifier("http://ha.local/hook", poster=poster)

    notifier.notify_auth_once("Token invalido (401). Regenerar e reiniciar.")

    assert poster.calls[0]["json"] == {
        "level": "error",
        "kind": "auth",
        "message": "Token invalido (401). Regenerar e reiniciar.",
        "host": "plex-pendentes",
    }
    assert poster.calls[0]["timeout"] == NOTIFY_TIMEOUT


def test_config_payload_uses_kind_config():
    poster = FakePoster([FakeResponse(204)])

    Notifier("http://ha.local/hook", poster=poster).notify_config("PLEX_TOKEN em falta")

    assert poster.calls[0]["json"]["kind"] == "config"
    assert "PLEX_TOKEN" in poster.calls[0]["json"]["message"]


def test_auth_notification_is_sent_only_once():
    poster = FakePoster([FakeResponse(200), FakeResponse(200)])
    notifier = Notifier("http://ha.local/hook", poster=poster)

    notifier.notify_auth_once("401")
    notifier.notify_auth_once("401")

    assert len(poster.calls) == 1


def test_flag_is_only_marked_on_a_2xx_response():
    poster = FakePoster([FakeResponse(500), FakeResponse(500), FakeResponse(200)])
    notifier = Notifier("http://ha.local/hook", poster=poster)

    notifier.notify_auth_once("401")  # duas tentativas, ambas 500 -> nao marcado
    notifier.notify_auth_once("401")  # nova tentativa: 200 -> marcado

    assert len(poster.calls) == 3


def test_webhook_failure_is_a_warning_and_never_fatal(caplog):
    poster = FakePoster([requests.ConnectionError("ha offline")] * 2)

    with caplog.at_level("WARNING", logger="pendentes"):
        Notifier("http://ha.local/hook", poster=poster).notify_config("erro")

    assert len(poster.calls) == 2
    assert any("webhook" in r.getMessage() for r in caplog.records)


def test_no_webhook_configured_is_a_silent_noop():
    notifier = Notifier(None, poster=FakePoster([]))

    notifier.notify_auth_once("401")
    notifier.notify_config("erro")
```

Executar: `python3 -m pytest tests/test_notify.py -q`
Esperado: FALHA — `ImportError: cannot import name 'Notifier' from 'main'`.

- [ ] **Passo 2: implementar**

Acrescentar a `main.py`:

```python
# --------------------------------------------------------------------------------------
# Notificacoes (so autenticacao e configuracao)
# --------------------------------------------------------------------------------------

NOTIFY_HOST = "plex-pendentes"
NOTIFY_TIMEOUT = (5, 5)  # (connect, read): um Home Assistant inacessivel nunca bloqueia o loop
NOTIFY_ATTEMPTS = 2


class Notifier:
    """POST no NOTIFY_WEBHOOK_URL. Nunca notifica erros transitorios.

    A flag de "ja notifiquei" e marcada apenas quando o POST devolve 2xx: se o webhook
    falhar, a proxima iteracao volta a tentar. A flag vive em memoria, logo um reinicio do
    container pode gerar uma segunda notificacao — limitacao aceite e documentada.
    """

    def __init__(self, url: str | None, *, poster=None):
        self._url = url
        self._poster = poster if poster is not None else requests
        self._auth_notified = False

    def _post(self, kind: str, message: str) -> bool:
        if not self._url:
            return False
        payload = {"level": "error", "kind": kind, "message": message, "host": NOTIFY_HOST}
        for attempt in range(1, NOTIFY_ATTEMPTS + 1):
            try:
                response = self._poster.post(self._url, json=payload, timeout=NOTIFY_TIMEOUT)
            except requests.RequestException as exc:
                log.warning("webhook falhou (tentativa %d/%d): %s", attempt, NOTIFY_ATTEMPTS, exc)
                continue
            if 200 <= response.status_code < 300:
                return True
            log.warning(
                "webhook devolveu %s (tentativa %d/%d)",
                response.status_code,
                attempt,
                NOTIFY_ATTEMPTS,
            )
        return False

    def notify_auth_once(self, message: str) -> None:
        if self._auth_notified:
            return
        if self._post("auth", message):
            self._auth_notified = True

    def notify_config(self, message: str) -> None:
        self._post("config", message)
```

- [ ] **Passo 3: verificar**

Executar: `python3 -m pytest tests/test_notify.py -q`
Esperado: PASSA — 6 testes.

- [ ] **Passo 4: commit**

```bash
git add main.py tests/test_notify.py
git commit -m "feat: add webhook notifier for auth and config errors"
```

---

## Tarefa 12: Observabilidade e a iteração completa

Esta tarefa junta as peças anteriores em `run_iteration()` e fecha os requisitos de §10.

**Ficheiros:**

- Modificar: `main.py`
- Criar: `healthcheck.py`
- Criar: `tests/test_observability.py`

- [ ] **Passo 1: escrever o teste que falha**

Criar `tests/test_observability.py`:

```python
from __future__ import annotations

import logging

from main import (
    LAST_SUCCESS_PATH,
    SLOW_ITERATION_SECONDS,
    IterationResult,
    format_duration,
    log_failure_summary,
    log_summary,
    record_success,
    run_iteration,
)
from tests.conftest import FakeAccount, FakeEpisode, FakePlaylist, FakeSection, FakeServer, FakeShow


class FakeWatchlistItem:
    def __init__(self, title, guid):
        self.title = title
        self.guid = guid
        self.type = "show"
        self.guids = []

    def reload(self):
        return self


def test_summary_line_has_the_exact_greppable_format(caplog):
    with caplog.at_level(logging.INFO, logger="pendentes"):
        log_summary(
            IterationResult(
                watchlist=31, matched=28, pending=6, playlist=6, added=1, removed=2, duration=4.2
            )
        )

    line = caplog.records[-1].getMessage()
    assert line == "resumo: watchlist=31 emparelhadas=28 pendentes=6 playlist=6 +1 -2 duracao=4.2s"


def test_failed_iteration_has_its_own_greppable_summary(caplog):
    with caplog.at_level(logging.WARNING, logger="pendentes"):
        log_failure_summary("servidor-inacessivel", 95.1, attempts=3)

    line = caplog.records[-1].getMessage()
    assert line.startswith("resumo: estado=falha")
    assert "motivo=servidor-inacessivel" in line
    assert "tentativas=3" in line
    assert "duracao=95.1s" in line


def test_slow_iteration_emits_a_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="pendentes"):
        log_summary(IterationResult(duration=SLOW_ITERATION_SECONDS + 0.5))

    assert any("iteracao lenta" in r.getMessage() for r in caplog.records)


def test_format_duration_is_human_readable():
    assert format_duration(6 * 60 * 60) == "6h"
    assert format_duration(90 * 60) == "1h30m"
    assert format_duration(45) == "45s"


def test_record_success_writes_the_timestamp_file(tmp_path):
    path = tmp_path / "last_success"

    record_success(str(path))

    assert path.read_text(encoding="utf-8").endswith("Z\n")


def test_last_success_path_is_ephemeral_and_in_tmp():
    assert LAST_SUCCESS_PATH == "/tmp/last_success"


def _wired_server(*, watched, unwatched, on_deck=None, playlist=None):
    show = FakeShow(
        "Serie A",
        "plex://show/a",
        section_id=2,
        on_deck=on_deck,
        watched=watched,
        unwatched=unwatched,
    )
    return FakeServer(
        sections=[FakeSection(2, "TV Shows")],
        search_results=[show],
        playlists=[playlist] if playlist else [],
    )


def test_iteration_logs_startup_diagnostics_on_the_first_run(caplog):
    from main import LoopState, load_config

    account = FakeAccount(watchlist_items=[FakeWatchlistItem("Serie A", "plex://show/a")])
    server = _wired_server(watched=[FakeEpisode(1, 1, view_count=1)], unwatched=[FakeEpisode(1, 2)])
    config = load_config({"PLEX_TOKEN": "abc", "PLEX_SERVER_NAME": "Casa", "DRY_RUN": "true"})

    with caplog.at_level(logging.INFO, logger="pendentes"):
        result = run_iteration(
            config, LoopState(), connector=lambda *_: (account, server), success_path=None
        )

    messages = " ".join(r.getMessage() for r in caplog.records)
    assert "diagnostico" in messages
    assert result.watchlist == 1 and result.matched == 1 and result.pending == 1


def test_zero_matched_shows_warn_about_the_metadata_agent(caplog):
    from main import LoopState, load_config

    account = FakeAccount(watchlist_items=[FakeWatchlistItem("Serie A", "plex://show/zzz")])
    server = _wired_server(watched=[], unwatched=[])
    config = load_config({"PLEX_TOKEN": "abc", "PLEX_SERVER_NAME": "Casa"})

    with caplog.at_level(logging.WARNING, logger="pendentes"):
        run_iteration(
            config, LoopState(), connector=lambda *_: (account, server), success_path=None
        )

    assert any("Plex TV Series" in r.getMessage() for r in caplog.records)


def test_iteration_refetches_everything_and_reacts_to_newly_watched_episodes():
    """Criterio 2, no MESMO processo: nada de cache de objectos entre iteracoes."""
    from main import LoopState, load_config

    episode_two = FakeEpisode(1, 2, rating_key=102)
    episode_three = FakeEpisode(1, 3, rating_key=103)
    playlist = FakePlaylist("Pendentes (auto)", items=[episode_two])
    config = load_config({"PLEX_TOKEN": "abc", "PLEX_SERVER_NAME": "Casa"})
    state = LoopState()

    def connector(_config, _session):
        account = FakeAccount(watchlist_items=[FakeWatchlistItem("Serie A", "plex://show/a")])
        return account, _wired_server(
            watched=[FakeEpisode(1, 1, view_count=1), FakeEpisode(1, 2, view_count=1)],
            unwatched=[episode_three],
            playlist=playlist,
        )

    run_iteration(config, state, connector=connector, success_path=None)

    assert [op for op, _ in playlist.operations] == ["add", "remove"]
    assert [item.ratingKey for item in playlist.items()] == [103]


def test_exclusion_reason_is_logged_at_debug(caplog):
    from main import LoopState, load_config

    account = FakeAccount(watchlist_items=[FakeWatchlistItem("Serie A", "plex://show/a")])
    server = _wired_server(
        watched=[FakeEpisode(5, 10, view_count=1)], unwatched=[FakeEpisode(2, 1)]
    )
    config = load_config(
        {"PLEX_TOKEN": "abc", "PLEX_SERVER_NAME": "Casa", "LOG_LEVEL": "DEBUG", "DRY_RUN": "true"}
    )

    with caplog.at_level(logging.DEBUG, logger="pendentes"):
        run_iteration(
            config, LoopState(), connector=lambda *_: (account, server), success_path=None
        )

    assert any(
        "sem episodios pendentes acima do ultimo visto" in r.getMessage() for r in caplog.records
    )


def test_api_call_count_is_reported_at_debug(caplog):
    from main import LoopState, load_config

    account = FakeAccount(watchlist_items=[])
    server = _wired_server(watched=[], unwatched=[])
    config = load_config(
        {"PLEX_TOKEN": "abc", "PLEX_SERVER_NAME": "Casa", "LOG_LEVEL": "DEBUG", "DRY_RUN": "true"}
    )

    with caplog.at_level(logging.DEBUG, logger="pendentes"):
        run_iteration(
            config, LoopState(), connector=lambda *_: (account, server), success_path=None
        )

    assert any("chamadas=" in r.getMessage() for r in caplog.records)
```

Executar: `python3 -m pytest tests/test_observability.py -q`
Esperado: FALHA — `ImportError: cannot import name 'IterationResult' from 'main'`.

- [ ] **Passo 2: implementar a iteração e as linhas de observabilidade**

Acrescentar a `main.py`:

```python
# --------------------------------------------------------------------------------------
# Observabilidade
# --------------------------------------------------------------------------------------

LAST_SUCCESS_PATH = "/tmp/last_success"
SLOW_ITERATION_SECONDS = 60


@dataclass(slots=True)
class IterationResult:
    watchlist: int = 0
    matched: int = 0
    pending: int = 0
    playlist: int = 0
    added: int = 0
    removed: int = 0
    duration: float = 0.0
    api_calls: int = 0


def format_duration(seconds: float) -> str:
    total = int(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours and minutes:
        return f"{hours}h{minutes}m"
    if hours:
        return f"{hours}h"
    if minutes:
        return f"{minutes}m"
    return f"{secs}s"


def log_summary(result: IterationResult) -> None:
    """Linha de resumo em TODAS as iteracoes concluidas. Formato fixo e greppavel (§10)."""
    log.info(
        "resumo: watchlist=%d emparelhadas=%d pendentes=%d playlist=%d +%d -%d duracao=%.1fs",
        result.watchlist,
        result.matched,
        result.pending,
        result.playlist,
        result.added,
        result.removed,
        result.duration,
    )
    log.debug("chamadas=%d a API do Plex nesta iteracao", result.api_calls)
    if result.duration > SLOW_ITERATION_SECONDS:
        log.warning("iteracao lenta: %.1fs (limite %ds)", result.duration, SLOW_ITERATION_SECONDS)


def log_failure_summary(
    reason: str, duration: float, *, attempts: int = len(BACKOFF_SECONDS)
) -> None:
    """Segunda linha canonica: iteracoes nao concluidas mantem o prefixo 'resumo:'."""
    log.warning(
        "resumo: estado=falha motivo=%s tentativas=%d duracao=%.1fs",
        reason,
        attempts,
        duration,
    )


def record_success(path: str | None = LAST_SUCCESS_PATH) -> None:
    """Sinal de vida para o HEALTHCHECK. Ficheiro efemero, nao e estado de dominio.

    So iteracoes CONCLUIDAS escrevem aqui (DRY_RUN conta como sucesso); iteracoes falhadas
    e a espera de autenticacao nao escrevem.
    """
    if path is None:
        return
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(f"{stamp}\n")


# --------------------------------------------------------------------------------------
# A iteracao completa
# --------------------------------------------------------------------------------------


def run_iteration(
    config: Config,
    state: LoopState,
    *,
    connector=None,
    success_path: str | None = LAST_SUCCESS_PATH,
) -> IterationResult:
    """Uma iteracao completa. Reconstroi TUDO: conta, servidor, watchlist, secoes, playlist.

    Nada de dominio sobrevive a iteracao — so a sessao HTTP e as flags do LoopState (que
    nao sao dominio). Guardar objectos Show entre iteracoes prenderia viewCount ao momento
    do fetch e a playlist deixaria de reagir a episodios vistos.
    """
    started = time.monotonic()
    session = CountingSession()
    account, plex = (connector or connect)(config, session)

    sections = resolve_sections(plex, config.tv_libraries)
    section_ids = {section.key for section in sections}
    log.debug("secoes: %s", ", ".join(f"{s.title}({s.key})" for s in sections))

    watchlist = fetch_watchlist(account)

    wanted_refs: list[EpisodeRef] = []
    episodes_by_key: dict[int, object] = {}
    matched = failed = 0

    for item in watchlist:
        try:
            show, method = match_show(plex, item, section_ids)
        except (BadRequest, NotFound, requests.RequestException) as exc:
            failed += 1
            log.warning("%s: emparelhamento falhou: %s", item.title, exc)
            continue

        if show is None:
            log.info("%s: sem correspondencia na biblioteca, ignorada", item.title)
            continue

        matched += 1
        try:
            chosen, reason = evaluate_show(show, include_specials=config.include_specials)
        except (BadRequest, NotFound, requests.RequestException) as exc:
            failed += 1
            log.warning("%s: avaliacao falhou: %s", item.title, exc)
            continue

        log.debug("%s: guid=%s metodo=%s motivo=%s", item.title, item.guid, method, reason)
        if chosen is None:
            continue
        if chosen.airdate is None:
            log.warning("%s: episodio sem data de estreia", chosen.label)
        wanted_refs.append(chosen)
        episodes_by_key[chosen.rating_key] = _plex_episode(show, chosen)

    if state.first_iteration:
        log.info(
            "diagnostico de arranque: watchlist=%d emparelhadas=%d nao_emparelhadas=%d",
            len(watchlist),
            matched,
            len(watchlist) - matched,
        )
        state.first_iteration = False

    if watchlist and matched == 0:
        log.warning(
            "zero series emparelhadas: a biblioteca provavelmente nao usa o agente "
            "'Plex TV Series' (sem ele a Watchlist nao suporta conteudo do servidor)"
        )

    decision = decide_reconciliation(
        watchlist_ok=True,
        watchlist_size=len(watchlist),
        matched=matched,
        failed_shows=failed,
        wanted_count=len(wanted_refs),
    )

    result = IterationResult(
        watchlist=len(watchlist),
        matched=matched,
        pending=len(wanted_refs),  # numero de SERIES que contribuiram com um episodio
        duration=time.monotonic() - started,
        api_calls=session.calls,
    )

    if decision.abort:
        log.warning("reconciliacao abortada (%s): playlist deixada intacta", decision.reason)
        log_failure_summary(decision.reason or "desconhecido", result.duration, attempts=0)
        return result

    # Levanta ConfigError em playlist smart ou homonimas: o loop notifica com kind="config",
    # emite `resumo: estado=falha motivo=<slug>` e termina com codigo 4 (criterios 18 e 19).
    playlist = guard_playlist(plex, config.playlist_name)

    ordered = sort_wanted(wanted_refs, config.order)
    wanted_episodes = [episodes_by_key[ref.rating_key] for ref in ordered]

    allow_delete = should_allow_delete(state) if decision.allow_delete else False
    if wanted_episodes:
        reset_empty_streak(state)

    outcome = reconcile(
        playlist=playlist,
        wanted=wanted_episodes,
        dry_run=config.dry_run,
        creator=make_creator(plex, config.playlist_name, config.order),
        allow_delete=allow_delete,
    )

    result.added = outcome.added
    result.removed = outcome.removed
    result.playlist = outcome.playlist_size
    result.duration = time.monotonic() - started
    result.api_calls = session.calls
    log_summary(result)
    record_success(success_path)
    return result


def _plex_episode(show, ref: EpisodeRef):
    """Devolve o objecto Episode do plexapi correspondente ao ref escolhido.

    Reaproveita o resultado de unwatched() em vez de refazer uma consulta: o episodio
    escolhido vem sempre dessa lista.
    """
    for episode in show.unwatched():
        if episode.ratingKey == ref.rating_key:
            return episode
    raise TransientError(f"{ref.label}: episodio desapareceu entre leituras")
```

- [ ] **Passo 3: criar o healthcheck**

Criar `healthcheck.py`:

```python
"""HEALTHCHECK da imagem: falha se /tmp/last_success tiver mais de 3 x INTERVAL_MINUTES.

Corre como script dentro do container para poder ler INTERVAL_MINUTES em runtime — a
instrucao HEALTHCHECK do Dockerfile e estatica e nao consegue interpolar env vars.
A ausencia do ficheiro nao e unhealthy: o start_period do compose cobre o arranque.
"""

from __future__ import annotations

import os
import sys
import time

DEFAULT_INTERVAL_MINUTES = 360
STALE_FACTOR = 3
PATH = "/tmp/last_success"


def main() -> int:
    if not os.path.exists(PATH):
        return 0  # ainda nao houve primeira iteracao com sucesso

    try:
        interval = int(os.environ.get("INTERVAL_MINUTES", DEFAULT_INTERVAL_MINUTES))
    except ValueError:
        interval = DEFAULT_INTERVAL_MINUTES

    limit = max(interval, 1) * 60 * STALE_FACTOR
    age = time.time() - os.path.getmtime(PATH)
    if age > limit:
        print(f"ultima iteracao com sucesso ha {int(age)}s (limite {limit}s)", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Passo 4: verificar**

Executar: `python3 -m pytest tests/test_observability.py -q`
Esperado: PASSA — 12 testes.
Executar: `python3 -m pytest -q`
Esperado: PASSA — suite completa verde.

- [ ] **Passo 5: commit**

```bash
git add main.py healthcheck.py tests/test_observability.py
git commit -m "feat: wire the full iteration with summary line, heartbeat file and healthcheck"
```

---

## Tarefa 13: Empacotamento e passagem de verificação completa

**Ficheiros:**

- Criar: `Dockerfile`, `docker-compose.yml`, `.dockerignore`
- Modificar: nenhum (verificação apenas, nos passos 4 a 7)

- [ ] **Passo 1: criar o `.dockerignore`**

```text
.git/
.venv/
tests/
docs/
.claude/
.env
.env.*
!.env.example
__pycache__/
*.pyc
.pytest_cache/
.ruff_cache/
```

- [ ] **Passo 2: criar o `Dockerfile`**

```dockerfile
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py healthcheck.py ./

RUN useradd --create-home --uid 10001 pendentes
USER pendentes

HEALTHCHECK --interval=5m --timeout=10s --start-period=15m --retries=3 \
    CMD ["python", "/app/healthcheck.py"]

ENTRYPOINT ["python", "-u", "/app/main.py"]
```

- [ ] **Passo 3: criar o `docker-compose.yml`**

```yaml
services:
  plex-pendentes:
    build: .
    container_name: plex-pendentes
    # init: true garante um reaper de PID 1; os handlers de SIGTERM do main.py fazem o resto.
    init: true
    env_file: .env
    restart: unless-stopped
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
```

Nota a manter no `docs/project/operations.md`: quem quiser evitar reinícios em erro de configuração usa `restart: on-failure:3` em vez de `unless-stopped`.

- [ ] **Passo 4: verificar lint, format e a suite completa**

Executar: `ruff format --check main.py healthcheck.py tests/`
Esperado: PASSA.
Executar: `ruff check main.py healthcheck.py tests/`
Esperado: PASSA — sem violações.
Executar: `python3 -m pytest -q`
Esperado: PASSA — todos os ficheiros de teste das Tarefas 1 a 12.

- [ ] **Passo 5: verificar o empacotamento**

Executar: `docker compose config`
Esperado: PASSA — YAML válido, `restart: unless-stopped` e as opções de logging presentes.
Executar: `docker compose build`
Esperado: PASSA — imagem construída, `pip install` fixa `PlexAPI==4.18.2`.
Executar: `docker compose run --rm plex-pendentes python -c "import plexapi; print(plexapi.const.VERSION)"`
Esperado: PASSA — imprime `4.18.2`.

- [ ] **Passo 6: smoke manual contra o servidor real (obrigatório antes de considerar o projeto pronto)**

Com o `.env` preenchido:

```bash
DRY_RUN=true LOG_LEVEL=DEBUG docker compose up
```

Confirmar, por esta ordem:

1. A linha de arranque mostra `token: presente (N caracteres)` e **nunca** o valor do token; nenhum `X-Plex-Token=` aparece com valor nos logs.
2. O diagnóstico de arranque mostra `watchlist=N emparelhadas=M`; se `M == 0`, o WARNING do agente `Plex TV Series` aparece.
3. As linhas DEBUG por série trazem `mais_alto_visto` e `motivo`.
4. A linha `resumo:` fecha a iteração com o formato exacto.
5. Nada foi escrito no servidor (a playlist não existe ou não mudou).

Depois, com `DRY_RUN=false`, confirmar a criação da playlist, fixá-la na barra lateral, provocar uma alteração (marcar um episódio como visto) e confirmar que o pin continua a funcionar — este é o critério 15 e **só se valida à mão**.

- [ ] **Passo 7: commit**

```bash
git add Dockerfile docker-compose.yml .dockerignore
git commit -m "chore: package the script as a non-root docker service with healthcheck"
```

---

## Validação contra os critérios de aceitação

Os **22** critérios de §9 da spec (numerados 1a, 1b, 2 a 22), cada um com a tarefa que o implementa e o teste que o cobre. **Nota de método (correcção A14):** `DRY_RUN=true` só permite validar o **log**, nunca o estado da playlist — é por isso que o critério 1 está desdobrado em 1a (log, `DRY_RUN=true`) e 1b (estado real, `DRY_RUN=false`). Os critérios que afirmam estado real no servidor correm todos com `DRY_RUN=false`. **Os nomes de teste desta tabela são os que existem de facto em `tests/`** — todos verificados com `grep -r "def <nome>" tests/`, para que se possa ir de um critério ao teste que o cobre com um único `grep`. Se um deles deixar de existir, a tabela está errada e é a tabela que se corrige.

| #   | Critério                                                     | Tarefa   | Teste automático                                                                                          | Verificação manual                                                                  |
| --- | ------------------------------------------------------------ | -------- | --------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| 1a  | 3 séries com pendentes → o **log** prevê 3 adições (`DRY_RUN=true`) | 7, 9, 12 | `test_dry_run_reports_the_diff_and_writes_nothing`, `test_the_summary_line_has_the_documented_fields` | `docker compose logs \| grep '^.*+ '` conta 3; `grep 'resumo:'` mostra `pendentes=3` |
| 1b  | O mesmo cenário → **playlist real** com 3 episódios (`DRY_RUN=false`) | 7, 9, 12 | `test_creates_one_episode_per_show`, `test_creates_the_playlist_with_the_ownership_marker` | Inspeção da playlist na app + `grep 'resumo:'` com `playlist=3` |
| 2   | Ver o próximo episódio → aponta para o seguinte              | 7, 12    | `test_prefers_on_deck_when_it_moves_forward`, `test_falls_back_when_the_show_fell_out_of_the_on_deck_window` | Validar na iteração seguinte do **mesmo** processo, sem reiniciar o container        |
| 3   | Ver todos os episódios → série sai da playlist               | 7, 9     | `test_a_fully_watched_show_does_not_enter`, `test_returns_none_when_everything_was_watched` | —                                                                                   |
| 4   | Episódio novo no servidor → série volta                      | 7, 12    | `test_picks_the_first_episode_when_nothing_was_ever_watched`, `test_computes_additions_and_removals` | —                                                                                   |
| 5   | Remover da Watchlist → sai e não volta                       | 5, 9     | `test_empty_desired_removes_everything`, `test_computes_additions_and_removals` | —                                                                                |
| 6   | Duas execuções sem mudanças → "sem alterações", zero escritas | 9        | `test_an_identical_set_writes_nothing`, `test_identical_sets_produce_no_work`, `test_is_idempotent_after_being_applied` | `moveItem` fora de âmbito na v1, senão esta invariante caía                          |
| 7   | Watchlist vazia → playlist apagada, sem excepções            | 9, 10    | `test_the_second_consecutive_empty_iteration_deletes`, `test_the_first_empty_iteration_only_announces_the_deletion`, `test_no_playlist_and_nothing_pending_is_a_noop` | Segunda execução seguida: no-op silencioso, sem `NotFound` |
| 8   | Servidor desligado → 3 tentativas, WARNING, playlist intacta | 3, 10    | `test_gives_up_after_three_attempts`, `test_recovers_after_a_transient_failure`, `test_a_transient_failure_logs_the_failure_summary_and_does_not_exit` | Parar o PMS e confirmar `resumo: estado=falha` e playlist intacta |
| 9   | Série sem correspondência → ignorada, sem erro               | 6, 12    | `test_a_show_not_on_the_server_is_not_an_error`, `test_a_show_not_in_the_library_is_info_not_error`, `test_zero_matches_warns_and_never_deletes` | —                                                                                   |
| 10  | Episódio deixado a meio → é o escolhido                      | 7        | `test_criterion_10_half_played_episode_is_the_one_chosen`, `test_nothing_pending_above_the_last_watched_is_excluded` | Critério reescrito: o episódio a meio tem de estar no ponto de avanço da série       |
| 11  | Temporada 1 saltada, T2 vista → escolhe da T2                | 7        | `test_criterion_11_skipped_first_season_never_goes_back`, `test_criterion_11_with_a_fully_watched_second_season` | —                                                                                   |
| 12  | Watchlist com mais itens que uma página → todos processados  | 5        | `test_every_item_of_both_pages_is_returned`, `test_the_page_count_is_observable_in_debug`, `test_maxresults_is_never_passed` | Executável: stub com 2 páginas. Em produção, `LOG_LEVEL=DEBUG` mostra `watchlist: N itens` |
| 13  | Token inválido → notifica uma vez, container vivo            | 10, 11   | `test_authentication_notifies_once_and_waits_the_long_backoff`, `test_notifies_only_once_per_process`, `test_a_2xx_answer_confirms_the_notification` | Correr com token corrompido; confirmar `resumo: estado=espera-auth` a cada hora e uma só notificação |
| 14  | `PLEX_TOKEN` em falta → código 4, container parado           | 1, 10    | `test_missing_token_is_a_config_error`, `test_a_missing_token_exits_with_code_four` | `docker compose up`; `docker inspect --format '{{.State.ExitCode}}'` devolve 4       |
| 15  | Playlist fixada → o pin sobrevive a alterações               | 9        | `test_removes_first_and_reloads_after_each_mutation`, `test_an_identical_set_writes_nothing` | **Só manual** (Tarefa 13, Passo 6): fixar na barra lateral, marcar um episódio como visto, confirmar que o pin abre a playlist actualizada. O teste automático prova a ausência de recriação, não a persistência do pin |
| 16  | Vista até à T5, rever um da T1 → continua na T5              | 7        | `test_criterion_16_rewatching_an_early_episode_keeps_pointing_forward`, `test_criterion_16_when_the_rewatch_left_nothing_ahead` | Confirmar em DEBUG que `mais_alto_visto` é da T5 e `motivo=numeracao` |
| 17  | Matar o container a meio da escrita → converge               | 2, 10    | `test_a_leftover_lock_file_does_not_block_anything`, `test_the_lock_is_released_when_the_holder_closes_it`, `test_is_idempotent_after_being_applied` | `docker kill` durante a escrita, `docker compose up`: o lock não bloqueia e a iteração seguinte converge. A reconciliação não é atómica **por desenho**; a convergência é garantida pela iteração seguinte |
| 18  | Playlist com o nome de `PLAYLIST_NAME` criada como **smart** → ERROR, notificação `kind="config"`, playlist inalterada, código 4 | 9, 10 | `test_a_smart_playlist_is_a_config_error`, `test_a_smart_playlist_stops_reconciliation_before_any_write`, `test_a_config_error_inside_the_loop_notifies_and_exits_four` | Criar uma playlist smart com esse nome na app; confirmar `ratingKey` e conteúdo inalterados e `docker inspect` a devolver 4 |
| 19  | **Duas** playlists com o nome de `PLAYLIST_NAME` → ERROR com os dois `ratingKey`, notificação, nenhuma tocada | 9, 10 | `test_two_homonymous_playlists_are_a_config_error`, `test_ignores_a_playlist_whose_title_merely_contains_the_name` | Criar duas playlists homónimas na app; confirmar o conteúdo de ambas inalterado e os dois `ratingKey` no log |
| 20  | Excepção na avaliação de **uma** série → iteração **parcial**, WARNING, playlist inalterada, e o episódio dessa série **não** é removido | 7, 10, 12 | `test_one_failing_show_aborts_reconciliation`, `test_a_failing_show_does_not_stop_the_others_from_being_evaluated` | Cortar a rede a meio de uma iteração; `grep 'resumo: estado=falha'` com `motivo=iteracao-parcial` e conteúdo inalterado |
| 21  | `DRY_RUN=false` explícito **e** `DRY_RUN` ausente → o script **escreve** nos dois casos (A9) | 1 | `test_absent_dry_run_means_the_script_writes`, `test_explicit_false_means_the_script_writes` | Sem `DRY_RUN` no `.env`, a linha de arranque tem de mostrar `dry_run False` |
| 22  | `docker stop` durante o sono → o container para em < 10 s com código 0 (A7) | 10, 13 | `test_the_handler_sets_the_stop_flag`, `test_the_sleep_returns_immediately_once_the_flag_is_set`, `test_the_sleep_is_sliced_and_checks_the_flag_between_slices` | `time docker compose stop` + `docker inspect --format '{{.State.ExitCode}}'` devolve 0 |

**Pontos que só se resolvem contra o servidor real** (Anexo C da spec; nenhum impede a implementação, todos estão cobertos por comportamento defensivo):

1. **Se o Plex mantém uma playlist existente depois de lhe remover todos os itens.** Mitigado por desenho: na substituição total inverte-se a ordem (`addItems` antes de `removeItems`), e conjunto desejado vazio implica apagar a playlist, nunca esvaziá-la. Validar à mão removendo o último item por outra via e observando se a playlist sobrevive.
2. **Se um utilizador não-proprietário consegue escrever playlists neste servidor.** É o pré-requisito 4 da spec: criar uma playlist à mão no servidor partilhado, antes de correr o script.
3. **Se `account.resource(nome).accessToken` autentica contra um PMS partilhado.** Encapsulado em `connect()`; validado no smoke da Tarefa 13, Passo 6 (a linha `conta autenticada: <username>` e a resolução das secções provam o caminho todo).
4. **Emparelhamento por IDs externos** (`tmdb://`, `tvdb://`, `imdb://`): **removido do âmbito v1** e não implementado. A §5 da spec argumenta que sem o agente `Plex TV Series` a Watchlist nem traz conteúdo do servidor, o que torna este caminho quase morto, e a correção A16 exige que qualquer regresso ao âmbito traga a chamada concreta **e** um critério de aceitação próprio em §9. Não é um risco em aberto: é um caminho que não existe.
5. **Se a API Discover devolve 401 com token inválido.** Coberto por dupla via: `Unauthorized` apanhado antes de `BadRequest`, mais a heurística de segundo nível (`LoopState.watchlist_failures`) que reclassifica 3 iterações consecutivas de falha/vazio com servidor acessível como suspeita de autenticação.
6. **Cadência de invalidação do token.** Não é verificável; é a razão pela qual o erro de autenticação é um estado normal a notificar e não um bug.