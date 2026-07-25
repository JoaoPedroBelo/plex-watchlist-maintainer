# Normas de código

Python 3.12, um único ficheiro `main.py`, uma dependência. As normas abaixo existem para que um ficheiro de
algumas centenas de linhas continue legível e testável sem servidor.

## Estrutura do ficheiro

`main.py` é um ficheiro só, mas não é uma sopa. A ordem é fixa e a separação é conceptual:

```python
# 1. Imports
# 2. Constantes (UPPER_SNAKE_CASE)
# 3. Configuração: parsing e validação do ambiente
# 4. Logging: formatter UTC, filtro de redação do token
# 5. Funções puras: escolha do episódio, ordenação, diff, taxonomia de erros
# 6. Funções de I/O: autenticação, watchlist, emparelhamento, playlist, notificação
# 7. Orquestração: uma iteração
# 8. Loop e sinais: main()
```

Um único ficheiro é uma decisão registada em ADR — ver
[`docs/decisions/`](../decisions/). Não criar pacotes, módulos extra nem `utils.py`. Se o ficheiro passar de
~800 linhas, isso é sinal para reavaliar a decisão com um ADR, não para partir o ficheiro em silêncio.

## Funções puras separadas do I/O

**Esta é a norma mais importante deste projeto.** Toda a lógica de decisão é pura: recebe dados, devolve
dados, não faz rede.

```python
# Puro: testável sem servidor, sem mocks de rede, sem fixtures complicadas.
def pick_next_episode(show: Show, include_specials: bool) -> Episode | None: ...
def episode_key(ep: Episode) -> tuple[int, int]: ...
def compute_diff(current: Sequence[Episode], wanted: Sequence[Episode]) -> Diff: ...
def sort_wanted(episodes: Sequence[Episode], order: str) -> list[Episode]: ...
def parse_config(env: Mapping[str, str]) -> Config: ...
def classify_error(exc: Exception) -> ErrorKind: ...


# I/O: fino, sem decisões dentro. Só chama, trata exceções e devolve.
def fetch_watchlist(account: MyPlexAccount) -> list[Show]: ...
def match_by_guid(plex: PlexServer, item, section_ids: set[int]) -> Show | None: ...
def reconcile(playlist: Playlist | None, diff: Diff, dry_run: bool) -> None: ...
```

`pick_next_episode` recebe um `Show` mas só lhe chama `onDeck()`, `watched()` e `unwatched()` — três métodos
triviais de imitar num objeto falso. É por isso que a função mais delicada do projeto se testa sem rede.

Regra prática: **se uma função tem um `if` sobre dados de domínio, tem de ser testável sem servidor.**

## Type hints

- Assinaturas completas: parâmetros e retorno, sempre.
- Sintaxe moderna: `X | None`, `list[T]`, `dict[K, V]`. Sem `typing.Optional`, sem `typing.List`.
- `Any` só nas fronteiras do `plexapi` onde a tipagem real não existe, e com comentário a dizer porquê.
- Estruturas de dados internas como `dataclass(frozen=True)` ou `NamedTuple`, não dicionários soltos:

```python
@dataclass(frozen=True)
class Config:
    plex_token: str
    plex_server_name: str
    plex_baseurl: str | None
    playlist_name: str
    tv_libraries: tuple[str, ...]
    interval_minutes: int
    include_specials: bool
    order: str
    notify_webhook_url: str | None
    dry_run: bool
    log_level: str


@dataclass(frozen=True)
class Diff:
    to_add: tuple[Episode, ...]
    to_remove: tuple[Episode, ...]
```

`frozen=True` não é decoração: é o que garante que a configuração lida no arranque não muda a meio de uma
iteração.

## Sem mutação

Construir estruturas novas em vez de alterar as existentes.

```python
# Errado
def filter_specials(episodes):
    for ep in list(episodes):
        if ep.seasonNumber == SEASON_SPECIALS:
            episodes.remove(ep)  # muda a lista do chamador
    return episodes


# Certo
def filter_specials(episodes: Sequence[Episode]) -> list[Episode]:
    return [ep for ep in episodes if ep.seasonNumber != SEASON_SPECIALS]
```

A única mutação legítima é acumular numa lista local dentro da função que a criou.

## Funções curtas e early return

- Menos de 50 linhas. Se passar, há duas responsabilidades misturadas.
- Aninhamento máximo de 3 níveis.
- `early return` em vez de `else` encadeado:

```python
def pick_next_episode(show: Show, include_specials: bool) -> Episode | None:
    watched = [e for e in show.watched() if is_allowed(e, include_specials)]
    last_seen = max((episode_key(e) for e in watched), default=None)

    on_deck = show.onDeck()
    if on_deck is not None and is_allowed(on_deck, include_specials):
        if last_seen is None or episode_key(on_deck) > last_seen:
            return on_deck
        log.debug("%s: onDeck recuou abaixo do ultimo visto, a usar numeracao", show.title)

    unwatched = sorted(
        (e for e in show.unwatched() if is_allowed(e, include_specials)),
        key=episode_key,
    )
    if not unwatched:
        log.debug("%s: sem episodios nao vistos", show.title)
        return None
    if last_seen is None:
        return unwatched[0]

    chosen = next((e for e in unwatched if episode_key(e) > last_seen), None)
    if chosen is None:
        log.debug("%s: sem episodios pendentes acima do ultimo visto", show.title)
    return chosen
```

Notar três coisas nesta função, todas obrigatórias:

- `last_seen` é calculado **sempre**, não só no fallback. `onDeck()` é uma **sugestão validada**, não uma
  autoridade — o On Deck do servidor recua quando se revê um episódio antigo, e sem esta validação o critério
  de aceitação 16 falha.
- A ordenação por `(seasonNumber, index)` é **obrigatória**: nem `watched()` nem `unwatched()` ordenam nada
  (ambos delegam em `Show.episodes()`, que lê `/allLeaves` sem parâmetro de `sort`). Ninguém "simplifique" isto
  depois.
- Usa-se `ep.seasonNumber`, **nunca** `ep.parentIndex` cru: `parentIndex` é `None` quando as temporadas estão
  escondidas na série (`skipParent`), e comparar `None` com `int` dentro de `max()` / `sorted()` rebenta com
  `TypeError`.

## Nomes

- Funções e variáveis: `snake_case`, descritivos. `pick_next_episode`, não `pne`.
- Constantes: `UPPER_SNAKE_CASE`, no topo do ficheiro.
- Booleanos: prefixo `is_`, `has_`, `should_`, `can_` — `is_allowed`, `has_pending`.
- Classes e dataclasses: `PascalCase`.
- Identificadores em **inglês**, sempre. Mensagens de log em português.

## Sem números mágicos

Tudo o que é um limiar, um atraso ou um limite é uma constante nomeada:

```python
SEASON_SPECIALS = 0
RETRY_DELAYS_SECONDS = (5, 15, 45)  # spec §6
AUTH_BACKOFF_SECONDS = 6 * 60 * 60  # constante propria, NAO INTERVAL_MINUTES
WEBHOOK_TIMEOUT_SECONDS = 5
WEBHOOK_MAX_ATTEMPTS = 2
SLOW_ITERATION_SECONDS = 60  # acima disto: WARNING
HEALTHCHECK_INTERVAL_MULTIPLIER = 3
SLEEP_SLICE_SECONDS = 15  # para o SIGTERM chegar depressa
LOCK_PATH = "/tmp/plex-pendentes.lock"
LAST_SUCCESS_PATH = "/tmp/last_success"
SUSPECTED_AUTH_FAILURE_STREAK = 3
MIN_INTERVAL_MINUTES = 1
EXIT_CONFIG_ERROR = 4
```

`AUTH_BACKOFF_SECONDS` é 6 horas e `INTERVAL_MINUTES` tem default 360 minutos. **São valores independentes** e
a coincidência não deve ser explorada no código: se o utilizador puser `INTERVAL_MINUTES=30`, a espera de auth
continua a ser 6 horas.

## Configuração: validar no arranque, falhar depressa

Toda a configuração é lida e validada **uma vez**, antes de qualquer chamada de rede, e os valores em uso são
registados.

O parsing de booleanos é explícito. Isto não é pedantismo — é uma armadilha real:

```python
TRUE_VALUES = frozenset({"true", "1", "yes", "on"})
FALSE_VALUES = frozenset({"false", "0", "no", "off"})


def parse_bool(name: str, raw: str | None, default: bool) -> bool:
    if raw is None or raw == "":
        return default
    value = raw.strip().lower()
    if value in TRUE_VALUES:
        return True
    if value in FALSE_VALUES:
        return False
    raise ConfigError(f"{name} tem um valor invalido: {raw!r}")
```

`bool(os.getenv("DRY_RUN", "false"))` devolve **`True`**, porque a string `"false"` é truthy. Com a leitura
ingénua, `DRY_RUN=false` ativaria o modo seco e o script nunca escreveria nada — sem erro visível e com todos
os critérios de aceitação de escrita a falhar.

Validações obrigatórias, todas com o mesmo tratamento (`ERROR`, notificação `kind="config"`, código de saída
4):

| Variável             | Regra                                                                     |
| -------------------- | ------------------------------------------------------------------------- |
| `PLEX_TOKEN`         | Presente e não vazio; `MyPlexAccount(token=...)` resolve o utilizador     |
| `PLEX_SERVER_NAME`   | Presente; `account.resource(nome)` resolve                                 |
| `INTERVAL_MINUTES`   | Inteiro ≥ 1 (recomendado ≥ 5)                                             |
| `INCLUDE_SPECIALS`   | Booleano de `TRUE_VALUES` / `FALSE_VALUES`                                  |
| `DRY_RUN`            | Booleano de `TRUE_VALUES` / `FALSE_VALUES`                                  |
| `ORDER`              | Pertence a `{airdate, title}`                                              |
| `LOG_LEVEL`          | Pertence aos níveis do `logging`                                           |
| `TV_LIBRARY`         | Cada nome, após `trim` e comparação sem maiúsculas, existe no servidor     |

**Ordem importa:** só se classifica um problema como erro de configuração **depois** de a ligação ao servidor
ter tido sucesso. Servidor inacessível é transitório e nunca deve gerar código 4 — senão um servidor a
reiniciar mata o container.

## Tratamento de erros

A taxonomia da spec §8 é vinculativa. Cada exceção tem de cair num destes quatro sítios, e cada um tem
comportamento diferente:

| Tipo                       | Log       | Notifica         | Ação                                          |
| -------------------------- | --------- | ---------------- | --------------------------------------------- |
| Transitório (rede, 5xx)    | `WARNING` | Nunca            | Dormir o intervalo, tentar na iteração seguinte |
| Autenticação (401/403)     | `ERROR`   | Uma única vez    | Dormir `AUTH_BACKOFF_SECONDS`, não terminar   |
| Configuração inválida      | `ERROR`   | Sim              | Terminar com código 4                          |
| Exceção inesperada         | `ERROR` + stack trace | Nunca | Dormir o intervalo, continuar                  |

**O loop só termina por erro de configuração.** Tudo o resto é registado e tentado de novo.

### Ordem dos `except`

Isto é crítico e fácil de errar. A hierarquia real do `plexapi` é
`PlexApiException -> BadRequest -> Unauthorized -> TwoFactorRequired`, e `NotFound` desce **diretamente** de
`PlexApiException`:

```python
try:
    account = MyPlexAccount(token=config.plex_token)
    watchlist = account.watchlist(libtype="show")  # sem maxresults: pagina sozinho
except Unauthorized:  # TEM de vir primeiro; apanha tambem TwoFactorRequired
    ...
except BadRequest as exc:  # so pedidos invalidos que nao sao de autenticacao
    ...
except NotFound as exc:  # NAO e subclasse de BadRequest: clausula propria
    ...
```

Apanhar `BadRequest` antes de `Unauthorized` engole silenciosamente os erros de autenticação e destrói toda a
política acima. Apanhar `NotFound` com `except BadRequest` não funciona — e `NotFound` é precisamente o que
`plex.playlist(nome)` levanta quando a playlist não existe, que é um caso **normal**, não um erro.

### Deteção defensiva de erro de autenticação

Não é garantido que o serviço *Discover* devolva 401 com um token inválido. Se se manifestar como 400, resposta
vazia ou HTML, cairia em "transitório": nunca notificava, nunca entrava em espera longa, e o script martelava a
API a cada intervalo indefinidamente. Por isso:

1. Apanhar `Unauthorized` antes de `BadRequest`, e tratar 401 e 403 como autenticação.
2. Revalidar o token com uma chamada leve ao `plex.tv` (`account.username`) antes de classificar — dá um sinal
   inequívoco.
3. Heurística de segundo nível: `SUSPECTED_AUTH_FAILURE_STREAK` iterações consecutivas em que a leitura da
   watchlist falha ou devolve vazio **com o servidor acessível** são reclassificadas como suspeita de
   autenticação — `ERROR`, notificar com `kind="auth-suspeita"`, entrar na espera longa.

### Retentativas

`RETRY_DELAYS_SECONDS = (5, 15, 45)` aplica-se a **todas** as leituras idempotentes: ligação ao servidor,
leitura da watchlist, procura por GUID, `onDeck()` / `watched()` / `unwatched()`. A leitura da Watchlist é o
ponto mais frágil do sistema — desistir à primeira custaria uma iteração inteira (6 horas) por um blip de rede.

**Nunca aplicar retentativas a escritas** (`addItems`, `removeItems`, `delete`) sem antes reler o estado, para
não duplicar efeitos.

### Falha parcial aborta a reconciliação

O algoritmo tem de ter noção de falha parcial. Se a avaliação de uma série falhar a meio (timeout no
`onDeck()`, 500 numa secção, série a ser re-indexada), essa série não entra no conjunto desejado — e a
comparação de conjuntos removeria da playlist o episódio dela. Uma falha de **leitura** acabaria a destruir a
**saída**, o oposto exato do princípio transversal da spec §6.

Contar erros por série. Se houver ≥ 1 série da watchlist cuja avaliação falhou por exceção após retentativas:
`WARNING`, **abortar a reconciliação**, deixar a playlist intacta. Nada de escritas parciais.

### Nunca engolir erros

Todo o `except` regista. Um `except Exception: pass` não existe neste código, em nenhuma circunstância. A
única exceção legítima é `NotFound` no `removeItems`, que é idempotente ("o item já não estava lá") — e mesmo
essa regista em `DEBUG`.

## Logging

Detalhe em [`.claude/skills/logging/SKILL.md`](../../.claude/skills/logging/SKILL.md). As regras duras:

- **Só stdout.** Sem ficheiros de log, sem volume, sem rotação. O `docker logs` é a interface.
- **Uma linha por evento.** Exceto stack traces.
- **Timestamps em UTC**, com sufixo `Z` — o formato da spec §10 exige-o:
  `2026-07-24T14:03:11Z INFO  [pendentes] mensagem`.
- **Mensagens em português**, com o texto literal da spec onde ela o define: `sem alterações`,
  `resumo: watchlist=31 emparelhadas=28 pendentes=6 playlist=6 +1 -2 duracao=4.2s`.
- **Lazy formatting**: `log.info("resumo: watchlist=%d", n)`, não f-strings. Um f-string é formatado mesmo
  quando o nível está desativado.

### O que nunca se regista

Isto é obrigatório e é fácil de errar.

- **O `PLEX_TOKEN`.** Nunca, nem truncado, nem em `repr()`, nem em mensagens de exceção. No arranque escreve-se
  apenas `token: presente (N caracteres)`.
- **Qualquer URL com `X-Plex-Token=`.** Aplicar um `logging.Filter` que substitui `X-Plex-Token=<valor>` por
  `X-Plex-Token=***` em **tudo** o que é registado, incluindo `exc_info` e mensagens de exceção. O `plexapi`
  constrói URLs com o token dentro; qualquer exceção de rede arrasta-o.
- **O logger do `plexapi` acima de `WARNING`**, nem com `LOG_LEVEL=DEBUG`. Em `DEBUG` ele escreve os URLs
  completos.
- Nomes de ficheiros de media, caminhos do servidor do admin, ou qualquer coisa que não seja necessária para
  responder "porque é que esta série não aparece".

### Instrumentação para o DEBUG

O `plexapi` não expõe contador de chamadas, e a via óbvia (subir o logger dele) está proibida acima. A
instrumentação é explícita: envolver a `requests.Session` usada pelo `PlexServer` / `MyPlexAccount` com um hook
de resposta que conta chamadas e cronometra fases. O logger do `plexapi` fica em `WARNING` e o filtro de
redação aplica-se a tudo.

Em `DEBUG` o número de chamadas à API é **maior por desenho** — os campos por série (total de episódios, nº não
vistos) custam chamadas extra. O campo "episódio mais alto visto" deixou de ser exclusivo do `DEBUG`: passa a
ser calculado sempre, porque a validação de `onDeck()` depende dele.

## Testar sem servidor Plex

`pytest`, ficheiros `tests/test_*.py`. **Nenhum teste faz rede.**

As funções puras recebem objetos falsos que imitam apenas a superfície do `plexapi` que o código usa. Um
episódio precisa de `seasonNumber`, `index`, `title`, `ratingKey`, `originallyAvailableAt`; uma série precisa de
`title` e dos três métodos `onDeck()`, `watched()`, `unwatched()`.

```python
from dataclasses import dataclass, field
from datetime import date


@dataclass
class FakeEpisode:
    seasonNumber: int
    index: int
    ratingKey: int = 0
    title: str = ""
    originallyAvailableAt: date | None = None


@dataclass
class FakeShow:
    title: str
    _on_deck: FakeEpisode | None = None
    _watched: list[FakeEpisode] = field(default_factory=list)
    _unwatched: list[FakeEpisode] = field(default_factory=list)

    def onDeck(self):
        return self._on_deck

    def watched(self):
        return list(self._watched)

    def unwatched(self):
        return list(self._unwatched)
```

Os nomes `onDeck`, `seasonNumber`, `parentIndex` não são `snake_case` porque são a API do `plexapi`. Nos
objetos falsos mantém-se a grafia original — o objetivo é substituir o real sem o código notar.

Duas notas favoráveis, verificadas no `plexapi` 4.18.2, que os testes devem refletir:

- `watched()` é `viewCount > 0` e `unwatched()` é `viewCount == 0`. Um episódio deixado a meio
  (`viewOffset > 0`, `viewCount == 0`) está em `unwatched()` e **não** em `watched()`. O último visto nunca
  engole um episódio ainda pendente.
- Nem `watched()` nem `unwatched()` ordenam. Os objetos falsos devem devolver listas **fora de ordem** de
  propósito, para que um teste apanhe uma ordenação esquecida.

Os duplos reais do repositório vivem em [`tests/conftest.py`](../../tests/conftest.py) — é essa a referência,
não este exemplo. Três notas sobre eles:

- as funções puras (`choose_episode`, `sort_episodes`, `reconcile_plan`) recebem `EpisodeRef`, construído pelo
  helper `ep()`; a superfície do `plexapi` só aparece nos duplos dos adaptadores;
- `FakePlaylist` regista cada mutação em `calls`, por ordem, porque na reconciliação a **ordem** das escritas é
  parte do contrato (`removeItems` → `reload` → `addItems` → `reload`, invertido na substituição total). Um teste
  que só verifique o conteúdo final passa com a ordem errada;
- a *fixture* `no_backoff` neutraliza o `time.sleep` das retentativas. Sem ela, cada caminho de falha custa
  20 segundos de suite.

### O que os testes têm de cobrir

Um teste por critério de aceitação da spec §9. Os casos da escolha do episódio, com o resultado esperado:

| Cenário                                                       | Esperado    | Critério |
| ------------------------------------------------------------- | ----------- | -------- |
| Série virgem, nada visto                                      | `(1, 1)`    | 1        |
| Temporada 1 saltada, temporada 2 vista até ao E03              | `(2, 4)`    | 11       |
| Vista até `(5, 2)`, reviu um episódio da temporada 1           | `(5, 3)`    | 16       |
| `onDeck()` devolve `(1, 4)` numa série vista até `(5, 2)`      | `(5, 3)`    | 16       |
| `onDeck()` devolve um special e `INCLUDE_SPECIALS=false`       | numeração   | —        |
| Episódio a meio no ponto de avanço                             | esse        | 10       |
| Episódio a meio **abaixo** do máximo visto                     | ignorado    | 10 / 16  |
| Série completa, tudo visto                                     | `None`      | 3        |
| Sem não-vistos acima do último visto                           | `None`      | —        |

O caso "episódio a meio abaixo do máximo visto" é a resolução de um conflito real entre os critérios 10 e 16:
**a regra de numeração vence.** Um episódio a meio conta como pendente e é o escolhido **desde que a sua
numeração seja superior ao último visto**; abaixo disso é ignorado e o motivo é registado em `DEBUG`.

Testes que também não precisam de servidor:

- **Configuração** — cada valor inválido de cada variável levanta `ConfigError`; `DRY_RUN=false` produz
  `False` (o teste que apanha a armadilha do `bool()`).
- **Diff** — conjuntos iguais produzem zero escritas; `to_add` e `to_remove` corretos.
- **Ordenação** — `airdate` com datas `None` por último, sem `TypeError`; `title` pelo título da série.
- **Redação do token** — uma mensagem com `X-Plex-Token=abc123` sai como `X-Plex-Token=***`.
- **Paginação** — um `account.watchlist()` falso que devolve duas páginas é processado por inteiro
  (critério 12).
- **Ramos do passo 7** — a cadeia ordenada e mutuamente exclusiva, incluindo "desejados vazio e playlist
  inexistente" (que não pode levantar `NotFound`).

## Checklist antes de dar uma alteração por terminada

- [ ] `ruff format .` e `ruff check .` limpos
- [ ] `pytest -q` verde, com um teste novo que falhava antes
- [ ] Funções com menos de 50 linhas, aninhamento até 3 níveis
- [ ] Type hints completos
- [ ] Sem mutação de argumentos
- [ ] Sem números mágicos
- [ ] Nenhum `except` sem log
- [ ] Nenhuma escrita nova sem verificar `DRY_RUN`
- [ ] Nenhum caminho novo que possa registar o token
- [ ] Nenhuma invariante do [`CLAUDE.md`](../../CLAUDE.md#invariantes-do-domínio) violada
- [ ] Se o comportamento definido na spec mudou, está registado em
      [`correcoes-aplicadas.md`](../specs/correcoes-aplicadas.md)
