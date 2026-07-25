---
globs: **/*.py
---

# Regras da API Plex (python-plexapi 4.18.2)

Estas são as invariantes do domínio. Violar qualquer uma delas destrói dados do utilizador ou quebra um critério de aceitação da spec §9.

- **A Watchlist é somente-leitura.** `account.watchlist(libtype="show")` e nada mais. Nunca `addToWatchlist`, nunca `removeFromWatchlist`. A Watchlist é a entrada do sistema, não a saída.
- **Não passar `maxresults` a `watchlist()`** — é a única forma de truncar a lista por acidente (`base.py:341-342`). A paginação é interna e transparente (100 itens por pedido).
- **Emparelhar só por GUID exato** com `plex.library.search(guid=item.guid, libtype=item.type)`, e depois **filtrar por `librarySectionID`** contra o conjunto de secções configuradas em `TV_LIBRARY`. `Library.search` percorre `/library/all`, que é global ao servidor (`library.py:162-179`) — sem o filtro, uma série que exista em duas bibliotecas pode vir da errada.
- **Nunca emparelhar por título.** Títulos colidem, têm variantes regionais e reordenações; o GUID é a única chave estável.
- **Escolha do episódio (resolução C1 + A1)** — `show.onDeck()` é uma **sugestão validada**, não uma autoridade:
  1. Calcular `ultimo_visto = max((seasonNumber, index))` sobre `show.watched()` **sempre**, não só no fallback.
  2. Aceitar o resultado de `onDeck()` apenas se for permitido (temporada != 0 quando `INCLUDE_SPECIALS` é false) **e** a sua tupla for estritamente maior que `ultimo_visto`.
  3. Caso contrário, escolher o primeiro de `show.unwatched()`, ordenado por `(seasonNumber, index)`, estritamente acima de `ultimo_visto`.
  4. Se nada foi visto, escolher o primeiro não-visto ordenado.
  5. Se não existir nenhum acima do último visto, a série **não entra** na playlist e o motivo vai para DEBUG.
  - O On Deck do servidor **recua** quando se revê um episódio antigo. Sem a validação do passo 2, o critério 16 falha.
- **Usar `ep.seasonNumber`, nunca `ep.parentIndex` cru** — `parentIndex` é `None` quando as temporadas estão escondidas na série (`video.py:1178-1185`), e comparar `None` com `int` dentro de `max()`/`sorted()` levanta `TypeError`.
- **Ordenar sempre explicitamente.** Nem `watched()` nem `unwatched()` ordenam: ambos delegam em `episodes()` sobre `/allLeaves` sem `sort` (`video.py:739-741`). A ordem é a que o servidor der.
- **Reconciliar in loco com `addItems`/`removeItems`** — nunca apagar e recriar a playlist. `_create` faz POST em `/playlists` e devolve um objeto novo com `ratingKey` novo (`playlist.py:364-386`), o que quebra o pin do utilizador (critério 15).
- **`playlist.items()` é cache** (`cached_data_property`, `playlist.py:191-193`), invalidada só por `reload()`. Calcular o diff **uma vez** e `reload()` após cada mutação.
- **Nunca chamar `Playlist.create` com `items=[]`** — levanta `BadRequest` do lado do cliente (`playlist.py:366-367`). Zero pendentes com playlist inexistente é um no-op silencioso com log `sem alterações`.
- **Nunca tocar em playlists smart.** Se `playlist.smart` for truthy, ERROR + notificação de erro de configuração e sair sem alterar. `addItems`/`removeItems`/`moveItem` levantam `BadRequest` em smart (`playlist.py:246, 282, 307`). Nunca criar playlists smart.
- **Resolver a playlist com a semântica de `plex.playlist(PLAYLIST_NAME)`** — igualdade exata sem sensibilidade a maiúsculas — e nunca com `plex.playlists(title=...)` sozinho, que é correspondência parcial (`server.py:686`) e apanharia "Pendentes antigas". Em concreto: `plex.playlists(title=nome, title__iexact=nome)`, que é o que `plex.playlist()` faz por dentro (`server.py:697`), porque `plex.playlist()` devolve só o **primeiro** resultado e é preciso contar. Se existirem várias com o mesmo título: ERROR com os `ratingKey`, notificar com `kind="config"`, não tocar em nenhuma, código 4.
- **`Unauthorized` antes de `BadRequest` nos `except`** — `Unauthorized` é subclasse de `BadRequest` (`exceptions.py:26`). Invertida, a ordem engole todos os erros de autenticação e destrói a política de §8. `TwoFactorRequired` desce de `Unauthorized` (desejado). **`NotFound` não desce de `BadRequest`** e precisa de cláusula própria.
- **`isPlayed`, não `isWatched`** — `isPlayed` é o nome canónico. (`isWatched` existe como alias em `mixins/played_unplayed.py:23-26`; a preferência é estilística, não porque tenha sido removido.)
- **Qualquer falha de leitura deixa a playlist intacta.** Se a avaliação de uma série falhar por exceção após retentativas, abortar a reconciliação com WARNING — nunca deixar que uma falha de leitura provoque uma remoção.
- **Nunca apagar a playlist com base numa leitura vazia não confirmada.** Só apagar quando a leitura da watchlist teve sucesso E (a watchlist está genuinamente vazia OU há emparelhadas e nenhuma tem pendentes), e só após duas iterações consecutivas com conjunto desejado vazio.
- **Ordem das escritas: `removeItems` → `reload()` → `addItems` → `reload()` por omissão.** Remover primeiro porque `_getPlaylistItemID` resolve contra a cache pré-mutação (`playlist.py:288, 131-136`). **Exceção obrigatória:** se `set(to_remove) == set(itens_atuais)` e `to_add` não é vazio (substituição total), inverter para `addItems` → `reload()` → `removeItems` → `reload()`, para nunca deixar a playlist transitoriamente vazia — não está verificado que o servidor mantenha uma playlist com zero itens. O `reload()` intermédio é o que torna a inversão segura.
- **Retentativas: 3 tentativas com backoff 5/15/45 s** para toda a leitura idempotente (ligação, watchlist, procura por GUID, `onDeck`/`watched`/`unwatched`). **Nunca retentar escritas** (`addItems`/`removeItems`/`delete`) sem antes reler o estado.
- **A espera após 401 é uma constante própria** (`AUTH_BACKOFF_SECONDS = 6 * 60 * 60`), independente de `INTERVAL_MINUTES`, apesar de o default coincidir.
- **Cada iteração refaz tudo.** Sem cache de objetos `MyPlexAccount`/`PlexServer`/`Show` entre iterações: `viewCount`, `viewedLeafCount` e `isPlayed` ficam presos ao momento do fetch e os critérios 2, 3 e 4 falham. Só a sessão HTTP e a flag de notificação de auth sobrevivem.
- **Verificar antes de afirmar** — qualquer afirmação nova sobre o comportamento do plexapi passa pelo agente `plexapi-verifier` e cita `ficheiro:linha`. A spec já teve afirmações erradas sobre esta API.
