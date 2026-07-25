---
name: plexapi-patterns
description: Padrões concretos e copiáveis do python-plexapi 4.18.2 para o Plex Pendentes — emparelhar por GUID, escolher o próximo episódio, reconciliar a playlist, ordem dos except e retentativas com backoff. Todos verificados no código fonte, com citação ficheiro:linha.
user-invocable: false
---

# Padrões do plexapi 4.18.2 — VERIFICADOS

**Todos os snippets abaixo foram verificados contra o código fonte do wheel oficial `plexapi-4.18.2-py3-none-any.whl` (versão confirmada em `plexapi/const.py`).** Onde algo não foi verificável por inspeção do cliente, está marcado NÃO VERIFICADO no próprio snippet.

Não inventar variantes destes padrões. Se for preciso um padrão novo, passar pelo agente `plexapi-verifier` primeiro.

## Imports

```python
from plexapi.exceptions import BadRequest, NotFound, Unauthorized
from plexapi.myplex import MyPlexAccount
from plexapi.playlist import Playlist
from plexapi.server import PlexServer
```

## Constantes

```python
AUTH_BACKOFF_SECONDS = 6 * 60 * 60  # constante propria, independente de INTERVAL_MINUTES
RETRY_DELAYS_SECONDS = (5, 15, 45)  # 3 tentativas, backoff da spec §6
SEASON_SPECIALS = 0
```

## 1. Ordem dos `except` — Unauthorized ANTES de BadRequest

Hierarquia real (`exceptions.py`): `PlexApiException` → `BadRequest` → `Unauthorized` → `TwoFactorRequired`. `NotFound` desce **diretamente** de `PlexApiException`, logo **não** é apanhado por `except BadRequest`.

Invertida, a ordem engole todos os erros de autenticação e destrói a política de erros de §8.

```python
def run_iteration() -> None:
    try:
        account = MyPlexAccount(token=PLEX_TOKEN)
        watchlist = account.watchlist(libtype="show")  # sem maxresults: pagina sozinho
    except Unauthorized:  # TEM de vir primeiro; apanha tambem TwoFactorRequired
        log.error("token invalido ou expirado")
        notify_auth_error_once()
        stop_event.wait(AUTH_BACKOFF_SECONDS)
        return
    except BadRequest as exc:  # so erros de pedido que nao sao de autenticacao
        log.error("pedido invalido: %s", exc)
        return
    except NotFound as exc:  # NAO e subclasse de BadRequest: clausula propria
        log.error("recurso inexistente: %s", exc)
        return
    ...
```

`account.watchlist()` pagina internamente com `X-Plex-Container-Size` (default 100, `base.py:337-379`). Passar `maxresults` é a única forma de truncar por acidente (`base.py:341-342`).

## 2. Escolher o episódio — resolução canónica C1 + A1

Usar a propriedade `seasonNumber` e **não** `parentIndex` cru: `video.py:1178-1185` mostra que `parentIndex` é `None` quando as temporadas estão escondidas na série (`skipParent`), e comparar `None` com `int` dentro de `max()`/`sorted()` levanta `TypeError`.

`onDeck()` é uma **sugestão validada**, não uma autoridade: o On Deck do servidor recua quando se revê um episódio antigo. Sem a validação contra `ultimo_visto`, o critério de aceitação 16 falha.

```python
def episode_key(ep) -> tuple[int, int]:
    return (ep.seasonNumber, ep.index)  # (temporada, episodio)


def is_allowed(ep, include_specials: bool) -> bool:
    return include_specials or ep.seasonNumber != SEASON_SPECIALS


def pick_next_episode(show, include_specials: bool = False):
    """Devolve o proximo episodio por ver, ou None se a serie nao entra na playlist."""
    # ultimo_visto e calculado SEMPRE, nao so no fallback (achado A1)
    watched = [e for e in show.watched() if is_allowed(e, include_specials)]
    last_seen = max((episode_key(e) for e in watched), default=None)

    # onDeck() e uma sugestao: aceitar so se for permitida e estiver acima do ultimo visto
    on_deck = show.onDeck()  # devolve Episode ou None (video.py:688)
    if on_deck is not None and is_allowed(on_deck, include_specials):
        if last_seen is None or episode_key(on_deck) > last_seen:
            return on_deck
        log.debug("%s: onDeck %s abaixo do ultimo visto, descartado", show.title, on_deck.title)

    # caminho por numeracao: ordenacao OBRIGATORIA, o plexapi nao ordena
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

Porque funciona, verificado no fonte:

- `show.onDeck()` — `video.py:688-693`. A escolha é inteiramente do servidor (`includeOnDeck=1`); devolve `None` e não levanta exceção quando não há On Deck.
- `show.watched()` — `video.py:748-750`: `return self.episodes(viewCount__gt=0)`.
- `show.unwatched()` — `video.py:752-754`: `return self.episodes(viewCount=0)`.
- Um episódio deixado a meio tem `viewOffset > 0` e `viewCount == 0`, logo está em `unwatched()` e **não** em `watched()`. O `last_seen` nunca engole um episódio ainda pendente.
- Nem `watched()` nem `unwatched()` ordenam: ambos delegam em `episodes()` sobre `/allLeaves` sem `sort` (`video.py:739-741`), e `fetchItems` preserva a ordem do XML. **A ordenação explícita é obrigatória, não redundante.**
- `index` é o número do episódio e `parentIndex` o número da temporada (`video.py:988, 994`); `seasonNumber` faz o fallback via `_season` quando `parentIndex` é `None` (`video.py:1178-1185`).

Resultados validados offline com tuplos: série virgem → `(1, 1)`; T1 saltada e T2 vista até E03 → `(2, 4)`; visto até à T5 com um episódio da T1 revisto → `(5, 3)`; série completa → `None`.

## 3. Emparelhar por GUID com o âmbito restringido

`plex.library.search()` constrói `/library/all` (`library.py:178`), que é **global ao servidor** — a própria docstring avisa "This is untested but seems to work. Use library section search when you can." Filtrar a posteriori por `librarySectionID`, o mesmo idioma que o plexapi usa em `LibrarySection._validateItems` (`library.py:1727`).

```python
def resolve_section_ids(plex, names: list[str]) -> set[int]:
    """names: lista vinda de TV_LIBRARY (separada por virgulas)."""
    ids: set[int] = set()
    for raw in names:
        name = raw.strip()
        if not name:
            continue
        try:
            ids.add(plex.library.section(name).key)  # .key == librarySectionID
        except NotFound:
            log.error("biblioteca inexistente: %s", name)
    return ids


def match_by_guid(plex, watchlist_item, section_ids: set[int]):
    # forma documentada na docstring de watchlist(), myplex.py:948-949
    results = plex.library.search(guid=watchlist_item.guid, libtype=watchlist_item.type)
    return next((r for r in results if r.librarySectionID in section_ids), None)
```

`librarySectionID` é populado em `Video._loadData` (`video.py:51`). Alternativa mais barata considerada e rejeitada: `LibrarySection.getGuid(guid)` (`library.py:643-686`) já é scoped à secção, mas levanta `NotFound` em vez de devolver lista vazia e faz duas chamadas extra para guids não-`plex://`.

## 4. Obter a playlist existente e verificar se é smart

```python
def resolve_playlist(plex, name: str):
    """Devolve a playlist de destino, ou None. Levanta ConfigError em smart e em homonimas."""
    # title=nome é o filtro parcial no servidor; title__iexact é o filtro exato do lado do
    # cliente. É exatamente o que plex.playlist() faz por dentro (server.py:697), mas aqui
    # é preciso contar os resultados, e plex.playlist() devolve só o primeiro.
    matches = plex.playlists(title=name, title__iexact=name)

    if len(matches) > 1:
        keys = ", ".join(str(p.ratingKey) for p in matches)
        raise ConfigError(f"{len(matches)} playlists com o titulo {name!r} (ratingKey {keys})")

    playlist = matches[0] if matches else None
    if playlist is not None and playlist.smart:  # truthiness: utils.cast(bool, None) -> None
        raise ConfigError(f"a playlist {name!r} e smart e nao pode ser reconciliada")
    return playlist
```

Nos dois casos o chamador regista ERROR, notifica com `kind="config"`, **não toca em nenhuma playlist** e termina com código 4 — é a classe "configuração inválida" de §8, não um erro transitório.

Usar a semântica de `plex.playlist(nome)` (exato sem maiúsculas) e **não** `plex.playlists(title=nome)` sozinho: o segundo é correspondência parcial (`server.py:686`) e apanharia "Pendentes antigas". `NotFound` não desce de `BadRequest`, logo precisa da sua própria cláusula quando se usa `plex.playlist()` directamente.

`playlist.smart` é `utils.cast(bool, ...)` (`playlist.py:70`), que devolve `None` quando o atributo falta no XML — daí o teste por truthiness. Em playlists smart o `BadRequest` é levantado do lado do **cliente** antes de qualquer pedido HTTP (`playlist.py:246, 282, 307`), logo a verificação defensiva é gratuita.

## 5. Criar a playlist

`_create` faz POST em `/playlists` com `smart=0` explícito (`playlist.py:383`), logo o caminho por omissão **nunca** cria uma smart. **Nunca chamar com lista vazia**: `playlist.py:366-367` levanta `BadRequest('Must include items to add when creating new playlist.')` do lado do cliente.

```python
if not wanted:
    log.info("sem alteracoes")  # zero pendentes e playlist inexistente: no-op
else:
    playlist = Playlist.create(plex, title=PLAYLIST_NAME, items=wanted)
```

## 6. Reconciliar in loco

`addItems`/`removeItems` fazem PUT/DELETE em `{playlist.key}/items` e devolvem `self`, preservando o `ratingKey` (`playlist.py:266-269, 289-292`). `_create` faz POST em `/playlists` e devolve um objeto **novo** com `ratingKey` novo (`playlist.py:364-386`) — é por isso que apagar e recriar quebra o pin do utilizador.

`playlist.items()` é `cached_data_property` (`playlist.py:191-193`), invalidada só por `reload()` (`base.py:508, 570`). Nem `addItems` nem `removeItems` chamam `reload`.

```python
playlist.reload()
current = {i.ratingKey: i for i in playlist.items()}
wanted_by_key = {i.ratingKey: i for i in wanted}

to_remove = [current[k] for k in current.keys() - wanted_by_key.keys()]
to_add = [wanted_by_key[k] for k in wanted_by_key.keys() - current.keys()]

if not to_remove and not to_add:
    log.info("sem alteracoes")
else:
    if to_remove:
        playlist.removeItems(to_remove)  # remover primeiro: usa a cache pre-mutacao
        playlist.reload()
    if to_add:
        playlist.addItems(to_add)
        playlist.reload()
```

Duas regras que parecem contraditórias e não são:

- **Remover antes de adicionar** é o default, porque `removeItems` resolve `playlistItemID` via `_getPlaylistItemID` sobre a cache (`playlist.py:288, 131-136`) e uma cache obsoleta pós-`addItems` produz um `NotFound` espúrio.
- **Exceto quando `to_remove` esvaziaria a playlist e `to_add` não é vazio** (substituição total): nesse caso adicionar primeiro, para nunca deixar a playlist transitoriamente vazia. NÃO VERIFICADO: se o servidor Plex apaga automaticamente uma playlist que fique com zero itens. `Playlist._section` contempla `items()` vazio como estado representável (`playlist.py:352-368`), mas o comportamento do servidor só se confirma contra o servidor real.

Tratar `NotFound` em `removeItems` como não-erro idempotente: é levantado quando o item já não está lá (`playlist.py:131-136`).

## 7. Apagar a playlist

`delete()` devolve `None`, não `self` — não encadear.

```python
if not wanted and playlist is not None and delete_confirmed:
    playlist.delete()  # DELETE {playlist.key} (playlist.py:359-361)
    playlist = None
```

`delete_confirmed` implementa a salvaguarda do achado A3: só apagar quando a leitura da watchlist teve sucesso E (watchlist genuinamente vazia OU emparelhadas > 0 e nenhuma com pendentes), e só na **segunda** iteração consecutiva com conjunto desejado vazio. Na primeira, registar `playlist vazia confirmada na proxima iteracao` e não tocar em nada. Apagar é a única operação irreversível: quebra o pin (critério 15).

## 8. Retentativas com backoff em leituras idempotentes

3 tentativas com backoff 5/15/45 s para **toda** a leitura idempotente: ligação, watchlist, procura por GUID, `onDeck`/`watched`/`unwatched`. A leitura da watchlist é identificada em §8 como o único ponto frágil e não pode desistir à primeira.

**Nunca aplicar a escritas** (`addItems`/`removeItems`/`delete`) sem antes reler o estado, para não duplicar efeitos.

```python
def with_retries(operation: Callable[[], T], what: str) -> T:
    """Retenta leituras idempotentes. Erros de auth propagam de imediato, sem retentar."""
    last_exc: Exception | None = None
    for attempt, delay in enumerate(RETRY_DELAYS_SECONDS, start=1):
        try:
            return operation()
        except Unauthorized:
            raise  # auth nao e transitorio: propagar ja
        except (BadRequest, NotFound):
            raise  # erro de pedido: retentar nao ajuda
        except Exception as exc:  # transitorio: rede, timeout, 5xx
            last_exc = exc
            log.warning(
                "%s falhou (tentativa %d/%d): %s", what, attempt, len(RETRY_DELAYS_SECONDS), exc
            )
            if attempt < len(RETRY_DELAYS_SECONDS):
                stop_event.wait(delay)
    raise last_exc  # type: ignore[misc]
```

Uma série cuja avaliação falhe após as retentativas **não** pode desaparecer da playlist: contar o erro e abortar a reconciliação com WARNING, deixando a playlist como está (achado A2).

## 9. Lock de instância única

`fcntl.flock(LOCK_EX | LOCK_NB)` sobre um descritor mantido aberto durante toda a vida do processo: o kernel liberta o lock quando o processo morre, seja como for que morra. **Nunca** usar existência de ficheiro nem PID files — um `SIGKILL` a meio deixaria um lock órfão que sobrevive ao reinício do container (o `/tmp` persiste com `restart: unless-stopped`).

```python
import fcntl

LOCK_PATH = "/tmp/plex-pendentes.lock"

lock_fd = os.open(LOCK_PATH, os.O_CREAT | os.O_RDWR, 0o644)
try:
    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    log.info("outra execucao em curso, a sair")
    sys.exit(0)  # codigo 0, nao 4, nao erro
# manter lock_fd aberto durante toda a vida do processo
```

## Armadilhas — todas verificadas no fonte

- NÃO `except BadRequest` antes de `except Unauthorized` (`exceptions.py:26`) — engole os erros de autenticação e destrói a política de §8.
- NÃO assumir que `except BadRequest` apanha `NotFound` (`exceptions.py:11`) — não apanha.
- NÃO ler `ep.parentIndex` cru em `max()`/`sorted()` — usar `ep.seasonNumber` (`video.py:1178-1185`).
- NÃO confiar na ordem de `show.unwatched()` — não há `sort` nenhum (`video.py:739-741`).
- NÃO ler `playlist.items()` depois de `addItems` sem `reload()` — cache obsoleta (`playlist.py:191`).
- NÃO chamar `Playlist.create` com `items=[]` — `BadRequest` (`playlist.py:366`).
- NÃO usar `plex.playlists(title=...)` para procurar a playlist — é correspondência parcial (`server.py:686`); usar `plex.playlist(title)`.
- NÃO passar `maxresults` a `account.watchlist()` — é a única forma de truncar por acidente (`base.py:341-342`).
- NÃO justificar a preferência por `isPlayed` com "`isWatched` não existe": existe como alias em `mixins/played_unplayed.py:23-26`. A preferência é estilística — `isPlayed` é o nome canónico.
- NÃO replicar o padrão `algumaCoisa=0` em consultas heterogéneas: `unwatched()` funciona por um caso especial em `_checkAttrs` (`base.py:518-519`) que faz curto-circuito e salta a verificação dos restantes kwargs. Em `/allLeaves` é inofensivo porque todos os filhos são episódios.

## Riscos por confirmar contra o servidor real

Inverificáveis por inspeção do cliente. Nunca afirmar nenhuma destas como facto num documento:

- se o servidor mantém uma playlist existente depois de lhe remover todos os itens
- se o On Deck recua ao rever um episódio antigo (assumido como verdadeiro, e é o que motiva a validação de A1)
- se um token de conta autentica diretamente contra um PMS partilhado
- se o Discover devolve 401 com token inválido, ou 200 com corpo vazio
- se os itens de `account.watchlist()` trazem `guids` preenchidos antes de `reload()`
- se o Plex permite várias playlists com o mesmo título para o mesmo utilizador
