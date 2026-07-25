# Spec — "Séries Pendentes" para Plex

> [!WARNING]
> **Historical document. Superseded and kept for the record.**
>
> This is the functional specification of **version 1**, which kept the watchlist read-only and maintained a separate playlist of next-unwatched episodes. That design was replaced: see [ADR-010](../decisions/adr-010-watchlist-as-output.md).
>
> It is deliberately left unchanged and untranslated: rewriting it would destroy the record of
> how the project was originally designed. For how the code behaves today, read the
> [README](../../README.md) and the accepted ADRs.

> **Versão 1.1 — revista a 2026-07-25.** Correções aplicadas em [docs/specs/corrections-applied.md](./corrections-applied.md).
> Os pontos onde houve alteração de substância face à v1.0 estão marcados com uma nota `> **Corrigido (…)**`.

Script que mantém, dentro do Plex, uma lista das séries que sigo **que têm episódios por ver neste momento**.

> **Antes de implementar:** testar primeiro o `Continue Watching` nativo com as settings do servidor ajustadas (ver Anexo B). Se resolver, não construir isto. Este script existe porque o utilizador não é admin do servidor e não controla essas settings.

---

## 1. Comportamento desejado

| Ação do utilizador | Efeito |
|---|---|
| Adiciona série à Watchlist do Plex | Passa a seguir |
| Remove série da Watchlist | Deixa de seguir, definitivamente |
| Vê o último episódio disponível | Série sai da lista de pendentes |
| Entra episódio novo no servidor | Série volta à lista de pendentes |

O utilizador nunca edita ficheiros de configuração para gerir séries. O único gesto é a Watchlist.

---

## 2. Arquitetura (não alterar)

```
Watchlist do Plex  ──(leitura)──>  script  ──(escrita)──>  Playlist "Pendentes"
   [ENTRADA]                                                   [SAÍDA]
```

**Regra absoluta: a Watchlist é somente-leitura. O script NUNCA escreve nela.**

Razão de ser desta separação: se o script escrevesse na Watchlist, seria impossível distinguir "o utilizador removeu porque desistiu" de "o script/Plex removeu porque não há nada pendente". Essa ambiguidade não tem solução fiável — só heurísticas com data e contagem de remoções, que falham em casos reais (acabar e desistir no mesmo minuto, maratonas interrompidas, episódios adicionados com atraso). Separando entrada e saída, o problema desaparece por construção.

**Consequência de design: o script é _stateless_.** Não há base de dados, não há ficheiro de estado, não há memória entre execuções. Cada execução calcula o resultado desejado a partir do zero e converge para ele. Isto é deliberado: sem estado persistente não há estado corrompido, não há migrações, não há manutenção.

> **Corrigido (A22)** — o que "a partir do zero" significa em concreto, agora que §8 põe o loop dentro do mesmo processo: **cada iteração refaz os passos 1 a 4 de §4 e volta a buscar a Watchlist, os itens de biblioteca e a playlist.** Não há cache de objetos de domínio entre iterações. Um objeto `Show` guardado de uma iteração anterior tem `viewCount`, `viewedLeafCount` e `isPlayed` congelados no momento do `fetch`; reutilizá-lo faz a playlist deixar de reagir a episódios vistos e a episódios novos, e o sintoma é indistinguível de "o Plex não atualizou". É legítimo reutilizar entre iterações **apenas** duas coisas, ambas sem conteúdo de domínio: a sessão HTTP (`requests.Session`, por causa da instrumentação de §10) e as flags de notificação em memória descritas em §8.

---

## 3. Pré-requisitos

1. **`Sync Watch State and Ratings`: indiferente. Deixar ligado.**
   A Watchlist tem de ser mexida apenas pelo utilizador, para que "removi" signifique sempre "desisti". Na documentação oficial isto parece exigir desligar o sync, mas na prática o Plex só remove automaticamente da Watchlist o que é reproduzido no catálogo *Plex Movies & Shows* — conteúdo visto em bibliotecas de servidor pessoal permanece na Watchlist. Neste cenário (servidor partilhado, biblioteca pessoal) a condição já se verifica sem fazer nada.
   *O script é indiferente a esta opção em qualquer caso: nunca escreve na Watchlist. Se o Plex remover algo, o script deixa de o mostrar e o utilizador volta a adicionar. Não há corrupção possível.*
   **Cautela para o utilizador:** marcar uma série como vista **manualmente** (ao nível da série) remove-a da Watchlist. Ver normalmente, não.
2. **Token de conta Plex** (não token de servidor).
   > **Corrigido (A5)** — isto é um pré-requisito com uma armadilha: o procedimento "clássico" de obter o token (abrir um episódio → `Get Info` → `View XML`) devolve tipicamente o **token de acesso àquele servidor**, não o token de conta. Com o token errado, `account.watchlist()` falha no passo 2 do algoritmo e a falha tem todo o aspeto de ser transitória — silêncio infinito, sem notificação. O Anexo A foi reescrito para obter o token certo, e §8 passou a exigir uma **validação de arranque** que confirma que `MyPlexAccount(token=…)` resolve o `username`/`email` e que `account.watchlist()` responde. Se não confirmar, é erro de **configuração** (notificar, código 4), nunca transitório.
3. **Biblioteca de séries com agente `Plex TV Series`** — pedir ao admin para confirmar. Com agentes antigos ou de terceiros a Watchlist não suporta o conteúdo do servidor.
4. **Verificação de 2 minutos, antes de escrever código:** criar manualmente uma playlist no servidor partilhado, com um episódio qualquer, e confirmar que aparece e persiste.
   O modelo de permissões está a favor: as playlists no Plex são por utilizador, não partilhadas pelo servidor — ao contrário das collections, cada membro cria as suas. Mas são *guardadas* no servidor do admin, e é por isso que vale confirmar que o caminho de escrita funciona antes de construir por cima dele. Consequência a ter presente: se perderes acesso ao servidor, a playlist vai com ele.
5. **Verificação de 1 minuto, no mesmo momento:** confirmar que **não existe já** uma playlist com o nome de `PLAYLIST_NAME`, e que não existem **duas** playlists com esse nome. Ver §6 (playlist criada à mão, playlists homónimas) e a nota de §7 sobre o valor por omissão.

### A investigar antes de implementar

A Plex lançou em abril de 2026 uma funcionalidade de **lists** — listas personalizadas ao nível da conta, que aceitam episódios e têm definições de privacidade por lista. Se existirem na app do utilizador **e** tiverem API acessível, são um destino melhor que a playlist: vivem na conta, não no servidor de outra pessoa, e não desaparecem se o acesso ao servidor terminar.

Verificar isto primeiro. Se se confirmar, a única alteração à spec é o destino da escrita em **§4, passo 7** — todo o resto (Watchlist como entrada, escolha do episódio, reconciliação, política de erros) mantém-se igual. Se não, seguir com a playlist.

> **Corrigido (C4)** — a v1.0 escrevia "§4.7", secção que não existe: §4 é um algoritmo numerado, não tem subsecções. Todas as referências passaram a "§4, passo N".

---

## 4. Algoritmo

```
1. Autenticar com PLEX_TOKEN  ->  conta
   - validar que MyPlexAccount(token=...) resolve username/email
   - se não resolver: erro de CONFIGURAÇÃO (§8), notificar, terminar com código 4
2. watchlist = account.watchlist(libtype="show")
   - **NÃO passar `maxresults`.** Verificado: o `plexapi` já pagina internamente
     (X-Plex-Container-Start / Size) até esgotar os resultados. Passar `maxresults`
     é a única forma de truncar por acidente
   - 3 tentativas com backoff 5s / 15s / 45s, tal como a ligação ao servidor (§6)
   - se falhar depois das tentativas: não tocar na playlist, ver §8 (erro transitório)
   - registar em DEBUG o nº de páginas e de itens lidos
3. servidor = conectar
   - resolver o access token do servidor por PLEX_SERVER_NAME (account.resource(nome))
   - se PLEX_BASEURL estiver definido, usar esse URL com esse access token
     (PLEX_BASEURL é um override do URL, não um substituto de PLEX_SERVER_NAME)
   - 3 tentativas com backoff 5s / 15s / 45s
   - se falhar: não tocar na playlist, ver §8 (erro transitório)
4. secções = bibliotecas de séries
   - se TV_LIBRARY definido, usar esses nomes (aceita lista separada por vírgulas,
     ex. "TV Shows,Anime" — quem tem anime separado precisa disto)
     - nomes comparados sem sensibilidade a maiúsculas e com trim
     - qualquer nome da lista que não exista: erro de CONFIGURAÇÃO (§8), código 4
   - senão, autodetetar TODAS as secções de tipo "show"
     - zero secções de tipo "show": erro de CONFIGURAÇÃO (§8), código 4
   - guardar o conjunto de librarySectionID (section.key) para filtrar o passo 5a
   - procurar cada série em todas as secções configuradas
5. Para cada série da watchlist:
   a. emparelhar com item da biblioteca (ver §5), restringindo por librarySectionID
   b. se não emparelhar: log INFO, continuar (NÃO é erro)
   c. teste barato de "tem alguma coisa por ver": show.isPlayed
      (equivalente a leafCount == viewedLeafCount)
      - é apenas um atalho, e não é conclusivo quando INCLUDE_SPECIALS=false e os
        únicos não vistos são especiais: nesse caso o passo 5e devolve None e resolve
   d. se a série está toda vista: continuar, log DEBUG com o motivo
   e. proximo = escolher segundo a regra de §5.1
      (é aqui, e só aqui, que se desce ao nível dos episódios)
   f. se proximo é None: continuar, log DEBUG com o motivo da exclusão
   g. acrescentar proximo a episodios_desejados
   h. qualquer exceção ao avaliar ESTA série, depois das retentativas de §6,
      marca a iteração como PARCIAL (ver nota sobre iteração parcial, abaixo)
6. Ordenar episodios_desejados por ORDER (default: data de estreia ascendente)
   - episódios sem data de estreia ordenam por último; nunca comparar None com data
   - ver §7 para a semântica exata de `airdate` e `title`
7. Reconciliar playlist PLAYLIST_NAME **in loco**, por esta cadeia ORDENADA e
   mutuamente exclusiva — cada ramo termina o passo:
   a. resolver a playlist existente (ver §5.3): 0 -> None; 1 -> usar; >1 -> erro de
      configuração, notificar, NÃO tocar em nenhuma, terminar o passo
      - se a playlist existir e playlist.smart for verdadeiro: log ERROR, notificar
        como erro de configuração, NÃO tocar nela, terminar o passo
   b. se a iteração foi PARCIAL: abortar a reconciliação, log WARNING,
      deixar a playlist exatamente como está, terminar o passo
   c. se episodios_desejados está vazio:
      - se a playlist não existe: nada a fazer, log "sem alteracoes"
      - se existe e a eliminação está autorizada (ver "eliminação condicionada"): apagar
      - senão: log WARNING com o motivo, NÃO tocar na playlist
   d. se a playlist é None e há desejados: criar com a ordem de ORDER
      (nunca chamar create com lista vazia — levanta BadRequest)
   e. se o CONJUNTO de ratingKeys desejados == o da playlist atual:
      log "sem alteracoes", ZERO escritas
   f. senão: reconciliar in loco com removeItems / addItems, na ordem definida na
      nota "ordem das escritas", com reload() após cada mutação
   - se DRY_RUN: registar em INFO exatamente o que seria adicionado/removido/apagado
     e NÃO executar nenhuma escrita
8. Log de resumo (§10). Só uma iteração concluída com sucesso escreve /tmp/last_success
```

**Nota ao ponto 7 — não apagar e recriar.** Recriar a playlist atribui-lhe um novo `ratingKey`. Se o utilizador a tiver fixada na barra lateral ou no ecrã inicial, esse pin aponta para o objeto antigo e **quebra a cada alteração de conteúdo** — ou seja, quase todos os dias. Tem de ser reconciliação incremental (`addItems` / `removeItems`) sobre a playlist existente.

Consequência aceite: com edição incremental não se controla bem a ordem final dos itens. A ordem é cosmética e não vale o custo de recriar.

> **Corrigido (A24)** — a v1.0 acrescentava aqui "se a ordem for mesmo importante, reordenar com `moveItem` em vez de recriar". Isso permitia explicitamente algo que o critério de aceitação 6 proíbe: uma reordenação incondicional emite escritas em todas as iterações, mesmo com o conjunto inalterado, e "segunda execução faz log `sem alteracoes` e não escreve" nunca passaria. **`moveItem` fica fora de âmbito na v1** (§11). Fica registado como alternativa futura, com a ressalva escrita: qualquer reordenação tem de ser **condicional** — só quando o conjunto muda — para preservar a invariante "sem alterações → zero escritas".

**Nota ao ponto 7 — ordem das escritas.**

> **Corrigido (A11)** — a v1.0 dizia "acrescentar os que faltam e remover os que sobram" como se a ordem fosse incidental. Não é, e as duas ordens possíveis têm cada uma o seu risco:
>
> - **Remover primeiro** é o caminho normal e é o mais seguro do lado do cliente: `removeItems` resolve o `playlistItemID` a partir de `playlist.items()`, que é cache invalidada apenas por `reload()`. Sobre a cache anterior à mutação, a resolução é fiável.
> - **Mas remover primeiro é perigoso num caso concreto:** substituição total (todos os itens atuais saem e entram outros, o que acontece quando o utilizador acaba várias séries de uma vez). A playlist fica transitoriamente vazia e, como o Anexo C admite, não está verificado se o Plex tolera uma playlist com zero itens. Se o servidor a apagar automaticamente, o `addItems` seguinte falha com `NotFound` e o pin quebra sem que nada na v1.0 o previsse.
>
> **Regra canónica:** ordem por omissão `removeItems` → `reload()` → `addItems` → `reload()`. **Exceção obrigatória:** quando `to_remove` cobre *todos* os itens atuais **e** `to_add` não está vazio, inverter — `addItems` → `reload()` → `removeItems` → `reload()` — para nunca deixar a playlist transitoriamente vazia. O `reload()` intermédio é o que torna a inversão segura, porque refaz a cache antes de `removeItems` resolver os `playlistItemID`.
>
> Além disso: `NotFound` no `removeItems` é tratado como **não-erro idempotente** (o item já não estava lá; §5.3 avisa que é exatamente isso que a exceção significa). Se a própria playlist desapareceu a meio, log WARNING e recriá-la na iteração seguinte.

**Nota ao ponto 7 — eliminação condicionada.**

> **Corrigido (A3)** — apagar a playlist é a única operação irreversível do script: quebra o pin, e é isso que o critério 15 protege. Na v1.0 era acionada por duas leituras **vazias** que podem ser falhas silenciosas em vez de estados reais:
> (a) **Watchlist vazia** — o Anexo C admite não se saber se o Discover devolve 401 com token inválido; uma resposta vazia com 200 (token inválido, mudança de API) apagaria a playlist do utilizador.
> (b) **Zero séries emparelhadas** por agente de metadados errado — §5.2 antecipa o sintoma "playlist permanentemente vazia", mas o comportamento real da v1.0 era **apagar** a playlist e deixar só um WARNING.
>
> A eliminação só está autorizada quando **todas** estas condições se verificam:
> 1. a leitura da Watchlist foi bem-sucedida (não foi uma falha reclassificada como vazio);
> 2. **ou** a Watchlist está genuinamente vazia, **ou** há emparelhadas > 0 e nenhuma tem pendentes. Se a Watchlist não está vazia e emparelhadas == 0, log WARNING (já exigido por §5.2) e **não tocar na playlist**;
> 3. o conjunto desejado esteve vazio em **duas iterações consecutivas**. Na primeira, registar `playlist vazia confirmada na proxima iteracao` e não escrever nada. O custo é um intervalo de atraso; o benefício é não perder o pin por um *glitch*. (Esta contagem é uma flag em memória, do mesmo tipo da flag de notificação de §8, e reinicia com o container — o que é seguro, porque o efeito de reiniciar é adiar a eliminação, nunca antecipá-la.)
> 4. a playlist é reconhecidamente do script — ver a salvaguarda de primeira adoção em §6 (playlist criada à mão).

O único caso em que o pin quebra é quando não há nada pendente e a playlist é apagada. É raro e inevitável (o Plex não permite criar playlists vazias, e não está verificado que aceite manter uma que fique a zero); documentar no README.

**Nota ao ponto 5 — iteração parcial.**

> **Corrigido (A2)** — a v1.0 não tinha noção de falha parcial e isso contrariava o seu próprio princípio transversal. Se a avaliação de **uma** série falhasse a meio (timeout no `onDeck()`, 500 numa secção, série a ser re-*scanned*), essa série simplesmente não entrava em `episodios_desejados`; o passo 7 comparava conjuntos e **removia** da playlist o episódio dessa série. Uma falha de *leitura* acabava a destruir *saída* — o oposto exato de "qualquer falha de leitura deixa a playlist como está" (§6). E §8 mandava "o loop nunca deve morrer por um bug numa série", o que empurrava para engolir a exceção e agravar o problema.
>
> **Regra:** contar os erros por série. Se **≥ 1** série da Watchlist falhar a avaliação por exceção depois das retentativas de §6, a iteração é **parcial**: abortar a reconciliação, log WARNING, deixar a playlist intacta, e emitir a linha de resumo de iteração não concluída (§10). A convergência acontece na iteração seguinte.
>
> Alternativa menos rígida, avaliada e **rejeitada** para a v1: tratar como "desejados" os itens já presentes na playlist cujas séries falharam, garantindo que nunca são removidos por falta de dados. É menos disruptiva, mas mistura estado antigo com estado novo dentro da mesma comparação e torna a linha de resumo (`pendentes=`) ambígua. Abortar a iteração é mais simples e mais fácil de verificar.

---

## 5. Emparelhamento Watchlist ↔ Biblioteca

Os itens da Watchlist vivem no serviço *Discover* da Plex e têm identidade global (`plex://show/...`). O `ratingKey` da biblioteca é local ao servidor e não tem relação com ela. É por isso que é necessário mapear — mas o mapeamento é **exato**, nunca inferido.

**Método único: consulta por GUID.** É o método documentado pelo próprio `plexapi`, cuja docstring de `watchlist()` diz que os objetos devolvidos vêm dos metadados online da Plex e que, para obter o item correspondente num servidor, se deve procurar pelo guid. Chamada exata, tirada do exemplo da documentação:

```python
resultado = plex.library.search(guid=item.guid, libtype=item.type)
```

Isto é uma consulta server-side. Não descarregar a biblioteca inteira para comparar em memória.

> **Corrigido (C3)** — `plex.library.search()` constrói `/library/all`, que é **global ao servidor**: procura em TODAS as secções da biblioteca. Isso colide com §4 passo 4, que manda restringir às secções de `TV_LIBRARY`. Se a mesma série existir em duas bibliotecas e só uma estiver configurada, pode vir a errada. A docstring do próprio `plexapi` avisa: *"This is untested but seems to work. Use library section search when you can."*
>
> **Resolução:** manter a consulta server-side por GUID (é a documentada e é a mais barata) e **filtrar os resultados a posteriori** por `item.librarySectionID` pertencente ao conjunto de secções configuradas — o mesmo idioma que o `plexapi` usa internamente para validar itens de uma secção:
>
> ```python
> resultados = plex.library.search(guid=item.guid, libtype=item.type)
> local = next((r for r in resultados if r.librarySectionID in section_ids), None)
> ```
>
> onde `section_ids = {s.key for s in secções configuradas}`. A alternativa `LibrarySection.getGuid(guid)` já é *scoped* à secção, mas levanta `NotFound` em vez de devolver lista vazia e, para GUIDs que não sejam `plex://`, faz duas chamadas extra — a filtragem por `librarySectionID` é preferível.

Isto é fiável por construção: o pré-requisito 3 exige o agente `Plex TV Series`, e é esse agente que faz com que os itens locais tenham o mesmo GUID global do Discover. Sem ele, a Watchlist nem sequer traz conteúdo do servidor.

**Fallback: IDs externos** (`tmdb://`, `tvdb://`, `imdb://`) — **fora de âmbito na v1**.

> **Corrigido (A16)** — a v1.0 prometia este fallback "apenas se a consulta por GUID falhar", mas sem chamada definida, ao contrário do caminho primário. E há três razões pelas quais escrevê-lo assim não funcionaria:
> 1. os itens devolvidos por `account.watchlist()` são objetos do Discover com metadados parciais: `item.guids` costuma vir **vazio** até `item.reload()`, pelo que o fallback pareceria "não há IDs externos" e nunca dispararia;
> 2. `library.search(guid="tmdb://123")` **não** é o mesmo filtro server-side que `search(guid="plex://show/…")` — copiar a chamada primária não funciona;
> 3. é um caminho quase morto: como esta mesma secção argumenta, sem o agente `Plex TV Series` a Watchlist nem traz conteúdo do servidor, logo o cenário em que o GUID falha e o ID externo acerta é residual.
>
> **Decisão:** remover do âmbito v1 (ver §11). Se voltar a entrar, tem de trazer a chamada concreta (`item.reload()`, extrair `item.guids`, procurar **por secção** com o filtro correto e validar contra os `guids` do item local encontrado) **e** um critério de aceitação próprio em §9.

**Não implementar emparelhamento por título.** Título e ano são difusos e podem devolver a série errada — e meter a série errada na playlist é pior do que não meter nenhuma. Os casos em que o título seria necessário são precisamente aqueles em que a biblioteca usa um agente antigo, e nesses a Watchlist não funciona de qualquer modo. É fallback para um cenário impossível.

Se houver **mais de um item na biblioteca** com o mesmo GUID (duplicados reais): escolher o que tem mais episódios; log WARNING com os `ratingKey` envolvidos **e a secção de cada candidato** — a regra aplica-se tanto a duplicados na mesma secção como a duplicados entre secções configuradas (§4 passo 4).

Séries que não emparelham (ainda não estão no servidor) são normais e esperadas. Log INFO, nunca ERROR.

### 5.1 Qual episódio escolher

> **Corrigido (C1 + A1 + C6 + A10)** — esta é a secção mais alterada da v1.0. A regra da v1.0 (`onDeck()`, e no fallback o primeiro de `unwatched()`) **falhava dois critérios de aceitação**, o 11 e o 16, e contradizia §6 ("nunca devolver episódio anterior ao último visto"). O que mudou está explicado nas três notas no fim da secção.

**O `plexapi` 4.18.2 expõe `Show.onDeck()`**, que devolve o episódio On Deck da série calculado *pelo servidor* — exatamente o mesmo que o utilizador vê no Continue Watching. Documentação da própria função: se a série estiver por ver, devolve tipicamente o primeiro episódio. Mantemo-lo como caminho primário, mas como **sugestão validada**, não como autoridade.

**Regra canónica (usar exatamente esta):**

1. Calcular **sempre** `ultimo_visto` = `max((temporada, episódio))` sobre `show.watched()`, excluindo a temporada 0 se `INCLUDE_SPECIALS` for `false`. Se nada foi visto, `ultimo_visto = None`.
2. `episodio = show.onDeck()`.
3. **Descartar o `onDeck()` se for um special e `INCLUDE_SPECIALS` for `false`** (temporada 0).
4. **Descartar o `onDeck()` se a sua tupla `(temporada, episódio)` não for estritamente maior que `ultimo_visto`.**
5. Se o `onDeck()` sobreviveu a 3 e 4, é esse o episódio escolhido. Fim.
6. Caminho por numeração (o antigo "fallback"): ordenar `show.unwatched()` por `(temporada, episódio)`, excluindo a temporada 0 se `INCLUDE_SPECIALS` for `false`.
7. Se `unwatched()` (filtrado) está vazio: a série **não** entra na playlist; log DEBUG com o motivo (`sem episodios nao vistos`).
8. Se `ultimo_visto` é `None` (nada visto): escolher o **primeiro** de `unwatched()` ordenado.
9. Caso contrário: escolher o **primeiro** de `unwatched()` cuja tupla seja **estritamente maior** que `ultimo_visto`.
10. Se não existir nenhum não-visto acima de `ultimo_visto`: a série **não** entra na playlist; log DEBUG com o motivo (`sem episodios pendentes acima do ultimo visto`).

Implementação de referência (verificada contra o código do `plexapi` 4.18.2):

```python
SEASON_SPECIALS = 0


def episode_key(ep):
    return (ep.seasonNumber, ep.index)  # (temporada, episódio)


def is_allowed(ep, include_specials):
    return include_specials or ep.seasonNumber != SEASON_SPECIALS


def pick_next_episode(show, include_specials=False):
    watched = [e for e in show.watched() if is_allowed(e, include_specials)]
    last_seen = max((episode_key(e) for e in watched), default=None)

    on_deck = show.onDeck()  # Episode ou None
    if (
        on_deck is not None
        and is_allowed(on_deck, include_specials)
        and (last_seen is None or episode_key(on_deck) > last_seen)
    ):
        return on_deck

    unwatched = sorted(  # ordenação OBRIGATÓRIA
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

**Detalhes de implementação que não são opcionais:**

- **Usar a propriedade `seasonNumber`, não `parentIndex` cru.** No `plexapi`, `parentIndex` pode ser `None` quando as temporadas estão escondidas na série (*skipParent*); comparar `None` com `int` dentro de `max()` ou `sorted()` levanta `TypeError`. A propriedade `seasonNumber` faz o fallback pela temporada.
- **A ordenação explícita é obrigatória.** Nem `watched()` nem `unwatched()` ordenam: ambos delegam em `Show.episodes()`, que faz `fetchItems` sobre `/allLeaves` sem qualquer parâmetro de ordenação, e `fetchItems` preserva a ordem de chegada do XML. A ordem que o servidor der não tem garantia contratual. **Não "simplificar" isto depois.**
- **`watched()` é `viewCount > 0` e `unwatched()` é `viewCount == 0`.** Consequência favorável: um episódio deixado a meio (`viewOffset > 0`, `viewCount == 0`) está em `unwatched()` e **não** em `watched()` — logo o `ultimo_visto` nunca engole um episódio ainda pendente.
- **Custo.** Calcular `ultimo_visto` sempre acrescenta uma chamada `show.watched()` por série. Com ~30 séries é aceitável, e §10 já exige esse valor para o campo DEBUG "episódio mais alto visto" (que, por causa desta alteração, deixa de ser exclusivo do DEBUG: passa a ser calculado sempre).

**Nota 1 — porque é que o caminho por numeração é indispensável.** O `onDeck()` do servidor está sujeito à janela de semanas configurada pelo admin (16 por omissão). Séries acabadas há mais de 4 meses caem fora dessa janela e devolvem `None` — que é precisamente a queixa original que motivou este script. O caminho por numeração cobre esse caso e é o que torna o script útil face ao Continue Watching nativo.

**Nota 2 — porque é que o `onDeck()` tem de ser validado, e não obedecido.** A v1.0 afirmava que "casos como temporadas saltadas ou séries revistas passam a ser tratados pelo servidor, não por código nosso". **Isso é falso e foi removido.** O On Deck do Plex é conhecido por **recuar** quando se revê um episódio antigo — é exatamente a queixa recorrente "o On Deck voltou para a temporada 1". Numa série vista até à temporada 5, ver um episódio da 1 faz o servidor devolver o episódio seguinte da 1. Nesse cenário `onDeck()` não é `None`, o antigo fallback nunca corria, e o critério 16 falhava. Daí os passos 1 e 4 da regra canónica: o `ultimo_visto` calcula-se sempre e o `onDeck()` é descartado quando recua.

**Nota 3 — precedência entre "episódio a meio" e a regra de numeração.** Há um caso em que os critérios 10 e 16 entram em conflito: um episódio a meio com numeração **inferior** ao máximo visto (visto até S05E10, S02E05 deixado a meio). §6 diz que um episódio a meio "conta como pendente e é o escolhido"; a regra de numeração exige estritamente maior que `ultimo_visto` e portanto exclui-o. Com a validação do `onDeck()` da Nota 2, o conflito deixa de ser teórico: `onDeck()` devolveria S02E05 e o passo 4 descarta-o.
**A regra de numeração vence.** §6 e o critério 10 foram reescritos em conformidade: um episódio a meio é o escolhido **desde que a sua numeração seja superior ao último visto**; um episódio a meio abaixo do máximo visto é ignorado e o motivo é registado em DEBUG.

**Nota 4 — a preferência estilística de "não implementar à mão" aplica-se só ao caminho primário.** A v1.0 abria esta secção com "**não implementar esta lógica à mão**" e delegava tudo no servidor. Isso mantém-se válido para o `onDeck()`, que continua a ser o caminho preferido quando é coerente. Mas o caminho por numeração precisa mesmo do último visto por numeração, e **os critérios de aceitação 11 e 16 mandam sobre a preferência estilística**: um critério de aceitação é um requisito, uma preferência de estilo não é.

**Nunca ordenar por data de visualização.** Quem estiver na temporada 5 e revisitar um episódio da 1 não deve ver a lista apontar para a temporada 1. Toda a ordenação de episódios é por `(temporada, episódio)`.

**Porque é que a regra canónica satisfaz os critérios** (validado offline com tuplas):

| Cenário | Resultado |
|---|---|
| Critério 11 — temporada 1 saltada, temporada 2 vista até E03 | S02E04 |
| Critério 16 — vista até S05E02, reviu um episódio da temporada 1 | S05E03 |
| Série virgem | S01E01 |
| Série completa | `None`, não entra |
| Sem não-vistos acima do último visto | `None`, não entra |
| `onDeck()` devolve um special e `INCLUDE_SPECIALS=false` | descartado, cai no caminho por numeração |

### 5.2 Diagnóstico de arranque (obrigatório)

> **Corrigido (C2)** — a v1.0 saltava de §5.1 para §5.3: não existia §5.2. As subsecções foram renumeradas (5.1 Qual episódio escolher / 5.2 Diagnóstico de arranque / 5.3 Notas de implementação) e todas as referências internas foram corrigidas.

Na primeira iteração, registar em INFO: nº de séries na Watchlist, nº emparelhadas, nº não emparelhadas.

**Se emparelhar zero de várias, emitir WARNING explícito** sugerindo a causa provável: a biblioteca não usa o agente `Plex TV Series` (com agentes antigos ou de terceiros a Watchlist não suporta conteúdo do servidor). Sem este aviso, o sintoma é uma playlist permanentemente vazia sem erro nenhum — indistinguível de "não tenho nada para ver".

**E, por causa de A3, o comportamento neste caso não é só avisar:** com a Watchlist não vazia e zero emparelhadas, o script **não toca na playlist**. Avisar e apagar a playlist do utilizador seriam duas coisas muito diferentes, e a v1.0 fazia a segunda.

Registar também, no arranque, os valores de configuração efetivamente em uso depois do *parsing* (§7) — incluindo `DRY_RUN`, `INTERVAL_MINUTES` e `ORDER` já normalizados. É a única forma de o utilizador ver que `DRY_RUN=falso` (em português, por exemplo) foi rejeitado em vez de silenciosamente interpretado.

### 5.3 Notas de implementação (verificadas no `plexapi` 4.18.2)

- **Preferir `isPlayed`.** É o nome canónico, e em `Show` corresponde a `viewedLeafCount == leafCount`.
  > **Corrigido (Anexo C, afirmação refutada)** — a v1.0 dizia "`isWatched` já não existe nesta versão". **É falso.** `isWatched` existe como *alias* vivo de `isPlayed` no mixin `PlayedUnplayedMixin`, herdado por `Video` e portanto por `Show`, `Season` e `Episode` (existem também `markWatched`/`markUnwatched`). A recomendação prática de usar `isPlayed` mantém-se — é o nome canónico —, mas a justificação tinha de mudar, senão a spec afirmava algo verificavelmente falso.
- **`Show.unwatched()` filtra por `viewCount=0`.** Consequência importante e favorável: um episódio deixado a meio tem `viewCount == 0`, logo **conta como pendente**, tal como §6 exige. Não é preciso lógica adicional para o `viewOffset`. (Detalhe subtil que sustenta isto: o Plex omite `viewCount` do XML quando é 0, e o `plexapi` trata o caso com uma exceção explícita no seu comparador de atributos, que faz `viewCount=0` casar com o atributo ausente. Efeito colateral a conhecer: esse caminho faz curto-circuito e salta a verificação dos restantes filtros — em `/allLeaves` é inofensivo porque todos os filhos são episódios, mas **não replicar o padrão `algumaCoisa=0` em consultas heterogéneas**.)
- **`Show.watched()` é `viewCount > 0`** e é o que sustenta o `ultimo_visto` de §5.1.
- **`Playlist.addItems` / `removeItems` operam sobre a playlist existente** (`removeItems` faz DELETE em `{playlist.key}/items/{id}`; `addItems` faz PUT em `{playlist.key}/items`). O `ratingKey` é preservado — confirma-se que a reconciliação in loco não quebra o pin, ao contrário de apagar e recriar, que faz POST em `/playlists` e devolve um objeto novo.
- **`playlist.items()` é cache** (`cached_data_property`), invalidada **apenas** por `reload()`. Nem `addItems` nem `removeItems` chamam `reload()`. Portanto: calcular o *diff* **uma vez** a partir de `playlist.items()` e chamar `playlist.reload()` **após cada mutação**, antes de qualquer nova leitura. Ver a nota "ordem das escritas" em §4.
- **`removeItems` levanta `NotFound`** se o item não estiver na playlist (tratar como não-erro idempotente), e **`BadRequest` em playlists smart**. `addItems` e `moveItem` também levantam `BadRequest` em smart, e essa verificação é feita **do lado do cliente**, antes de qualquer pedido HTTP — logo verificar `playlist.smart` defensivamente é gratuito. **Não criar playlists smart:** o caminho por omissão de `Playlist.create()` envia `smart=0` explícito, portanto basta não passar `smart=True`.
- **`Playlist.create()` levanta `BadRequest` com `items=[]`** (`"Must include items to add when creating new playlist."`), do lado do cliente. Nunca chamar com lista vazia; o caso "zero pendentes e playlist inexistente" é um *no-op* que registra `sem alteracoes`.
- **`Playlist.delete()` devolve `None`, não `self`** — não encadear.
- **Procurar a playlist com `plex.playlist(titulo)`, não `plex.playlists(title=…)`.** O primeiro aplica `title__iexact` do lado do cliente (igualdade exata sem sensibilidade a maiúsculas) e levanta `NotFound` se não existir; o segundo faz correspondência **parcial** no servidor e apanharia por acidente uma playlist chamada "Pendentes antigas". Envolver em `try/except NotFound`.
- **Cuidado com a ordem dos `except`: `Unauthorized` é subclasse de `BadRequest`.** Apanhar `BadRequest` primeiro engole silenciosamente os erros de autenticação e destrói toda a política de §8. Apanhar `Unauthorized` **antes** de `BadRequest`. Notas adicionais sobre a hierarquia real (`PlexApiException → BadRequest → Unauthorized → TwoFactorRequired`):
  - `TwoFactorRequired` é subclasse de `Unauthorized`, logo é apanhado por `except Unauthorized` — que é o comportamento desejado, também é um erro de autenticação;
  - **`NotFound` NÃO é subclasse de `BadRequest`** (desce diretamente de `PlexApiException`), logo precisa de cláusula própria. Isto é relevante para a playlist inexistente e para o `removeItems`.

Ordem de referência para o bloco de exceções:

```python
try:
    account = MyPlexAccount(token=PLEX_TOKEN)
    watchlist = account.watchlist(libtype="show")  # sem maxresults
except Unauthorized:  # TEM de vir primeiro; apanha também TwoFactorRequired
    ...
except BadRequest as exc:  # só erros de pedido que não são de autenticação
    ...
except NotFound as exc:  # NÃO é subclasse de BadRequest: cláusula própria
    ...
```

---

## 6. Casos limite — tratamento obrigatório

| Situação | Comportamento exigido |
|---|---|
| Watchlist vazia | Apagar a playlist, **sujeito à eliminação condicionada de §4** (leitura bem-sucedida + duas iterações consecutivas a vazio + salvaguarda de adoção). Não é erro. |
| Watchlist com mais itens que o limite da página | Paginar até ao fim. Nunca truncar em silêncio. Registar nº de páginas em DEBUG. |
| Leitura da Watchlist devolve vazio por falha silenciosa | **Nunca apagar por isto.** Ver a heurística de suspeita de autenticação em §8. |
| Série na Watchlist sem correspondência na biblioteca | Ignorar, log INFO |
| Série na biblioteca sem episódios | Ignorar |
| Todos os episódios vistos | Não entra na playlist |
| Episódio a meio (`viewOffset > 0`, não visto) | **Conta como pendente** e é o escolhido **desde que a sua numeração seja superior ao último visto**. Um episódio a meio abaixo do máximo visto é ignorado e o motivo é registado em DEBUG. *(§5.1, Nota 3)* |
| Utilizador saltou uma temporada antiga | Ver §5.1 — nunca devolver episódio anterior ao último visto |
| `onDeck()` devolve um episódio da temporada 0 | Descartar se `INCLUDE_SPECIALS=false` e seguir pelo caminho por numeração (§5.1, passo 3) |
| `onDeck()` recua (série revista) | Descartar: o `onDeck()` só é aceite se for estritamente acima do último visto (§5.1, passo 4) |
| Episódio sem data de estreia | Ordena por último. Nunca comparar `None` com data (`TypeError`). |
| Temporada 0 / especiais | Excluídos por omissão (`INCLUDE_SPECIALS=false`) |
| Série duplicada na biblioteca | Usar a que tem mais episódios, log WARNING com os `ratingKey` **e a secção** de cada candidato |
| Falha ao avaliar UMA série | Iteração **parcial**: abortar a reconciliação, WARNING, **playlist intacta** (§4, nota sobre iteração parcial) |
| Token inválido / 401 / 403 | Notificar, **não tocar na playlist**, entrar em espera longa (ver §8) |
| Servidor inacessível / timeout | 3 tentativas com backoff (5s, 15s, 45s), depois desistir desta iteração, **não tocar na playlist** |
| Leitura da Watchlist falha | **3 tentativas com backoff (5s, 15s, 45s)**, depois desistir desta iteração, **não tocar na playlist** |
| Playlist com esse nome criada à mão pelo utilizador | O script apropria-se dela, com salvaguarda: se contiver itens que não são episódios (filmes, música), log WARNING antes de a apropriar e **nunca a apagar**. Documentar no README e usar nome pouco colidível por omissão (§7). |
| **Duas playlists com o mesmo nome** | Log ERROR com os `ratingKey` envolvidos, notificar como erro de configuração, **não tocar em nenhuma**. |
| **Playlist existente é smart** | Log ERROR, notificar como erro de configuração, **não tocar nela**. Não criar playlists smart. |
| Duas execuções em simultâneo | `fcntl.flock(LOCK_EX \| LOCK_NB)` sobre um descritor mantido aberto durante toda a vida do processo. Se o lock estiver tomado: log INFO `outra execucao em curso, a sair` e **código de saída 0**. |
| Conta com vários servidores | `PLEX_SERVER_NAME` obrigatório (sempre, mesmo com `PLEX_BASEURL`) |
| Ligação só possível via relay | Lenta mas funcional. Permitir `PLEX_BASEURL` para ligação direta (override do URL, com o access token resolvido por `PLEX_SERVER_NAME`). |
| Playlist fixada pelo utilizador | **Nunca apagar e recriar** — reconciliar in loco, senão o pin quebra a cada alteração |
| Série revista desde o início | Escolher pela numeração mais alta vista, não pela data (§5.1) |
| Séries em várias bibliotecas (ex. Anime separado) | `TV_LIBRARY` aceita lista; por omissão procura em todas as secções de séries |
| Nome inexistente na lista de `TV_LIBRARY` | Erro de configuração: ERROR, notificar, código 4 (é um typo do utilizador, tem de ser visível) |
| Autodeteção não encontra nenhuma secção de tipo `show` | Erro de configuração: ERROR, notificar, código 4 |
| Zero séries emparelhadas | WARNING explícito a apontar para o agente de metadados (§5.2) **e não tocar na playlist** |
| `SIGTERM` / `SIGINT` (`docker stop`) | Handler que marca uma flag de paragem; o *sleep* é fatiado e verifica a flag; sair com código 0 depois de concluir ou abortar a iteração em curso (§8) |

**Princípio transversal: qualquer falha de leitura deixa a playlist como está.** Nunca destruir a saída por não se conseguir calcular a nova. Uma playlist desatualizada é aceitável; uma playlist apagada por um timeout não é.

> **Corrigido (C7, A4, A12, A23, A2)** — as linhas em negrito na tabela são novas na v1.1:
> - **playlist smart**: §5.3 já avisava que `removeItems` levanta `BadRequest` em playlists smart, mas a tabela de casos limite da v1.0 não tinha linha para isso;
> - **duas playlists com o mesmo nome**: o Plex permite playlists homónimas para o mesmo utilizador, e a v1.0 falava sempre em "a playlist" no singular. A resolução por título podia devolver alternadamente objetos diferentes, com o script a oscilar entre duas playlists, a escrever em todas as iterações, e o critério 6 a nunca passar;
> - **lock**: a v1.0 dizia só "lock file em `/tmp/plex-pendentes.lock`", sem semântica. Se fosse implementado por *existência* do ficheiro, matar o container a meio da escrita (critério 17) deixaria um lock órfão; como `restart: unless-stopped` não recria o filesystem, o `/tmp` persiste e o script ficaria bloqueado para sempre — o critério 17 falharia por estado escondido, exatamente o que o teste existe para detetar. Com `flock`, o kernel liberta o lock quando o processo morre, seja como for que morra. **Nunca usar existência de ficheiro nem PID files.**
> - **retentativas na leitura da Watchlist**: a política da v1.0 era incoerente com a sua própria análise de risco. A ligação ao servidor (API documentada e estável) tinha 3 tentativas com backoff, e a leitura da Watchlist — identificada em §8 como "o único ponto frágil" — desistia à primeira. Além disso §10 exige um WARNING "com nº da tentativa", campo que nunca existiria nesse caminho. A mesma política de 3 tentativas 5/15/45s aplica-se agora **a todas as leituras idempotentes**: Watchlist, procura por GUID, `onDeck()`, `watched()`, `unwatched()`. **Nunca aplicar retentativas a escritas** (`addItems`/`removeItems`/`delete`) sem antes reler o estado, para não duplicar efeitos.

---

## 7. Configuração (variáveis de ambiente)

| Variável | Obrigatória | Default | Descrição |
|---|---|---|---|
| `PLEX_TOKEN` | sim | — | Token **de conta** (ver Anexo A). Validado no arranque contra `plex.tv`. |
| `PLEX_SERVER_NAME` | sim | — | Nome do servidor Plex. Usado para resolver o access token do servidor (`account.resource(nome)`). Obrigatório **sempre**, mesmo com `PLEX_BASEURL`. |
| `PLEX_BASEURL` | não | — | **Override do URL** de ligação (ex. `http://192.168.1.10:32400`), para evitar ligação via relay. Não substitui `PLEX_SERVER_NAME`. |
| `PLAYLIST_NAME` | não | `Pendentes (auto)` | Nome da playlist de saída. O default é deliberadamente pouco colidível (ver nota abaixo). |
| `TV_LIBRARY` | não | autodetetar | **Lista de nomes de bibliotecas de séries separada por vírgulas** (ex. `TV Shows,Anime`). Nomes com trim e sem sensibilidade a maiúsculas. Nome inexistente → erro de configuração. |
| `INTERVAL_MINUTES` | não | `360` | Intervalo entre iterações. Inteiro **≥ 1**; recomendado ≥ 5. Valor não numérico, `0` ou negativo → erro de configuração. |
| `INCLUDE_SPECIALS` | não | `false` | Incluir temporada 0. Booleano (ver *parsing* abaixo). |
| `ORDER` | não | `airdate` | Ordem **apenas na criação** da playlist. Ver nota em **§4, passo 7**: com reconciliação in loco a ordem não é mantida. Conjunto fechado: `airdate` \| `title`. Qualquer outro valor → erro de configuração. |
| `NOTIFY_WEBHOOK_URL` | não | — | POST em caso de falha de autenticação ou de configuração (compatível com Home Assistant). Ver §10. |
| `DRY_RUN` | não | `false` | Calcula e faz log, não escreve. Booleano (ver *parsing* abaixo). |
| `LOG_LEVEL` | não | `INFO` | Um de `DEBUG` \| `INFO` \| `WARNING` \| `ERROR` \| `CRITICAL`. Qualquer outro valor → erro de configuração. |

### Regras de *parsing* e validação

> **Corrigido (A9)** — a v1.0 definia os defaults como strings mas não definia regras de *parsing* nem de validação, e em Python a leitura ingénua inverte o comportamento: `bool(os.getenv("DRY_RUN", "false"))` é **`True`**, porque `"false"` é uma string não vazia. Com essa leitura, `DRY_RUN=false` **ativa** o dry-run e o script nunca escreve — os critérios 1 a 7 falhavam **todos** com a configuração por omissão e sem erro visível. Nada disto constava da lista de erros de configuração de §8.

- **Booleanos** (`INCLUDE_SPECIALS`, `DRY_RUN`): aceitam `true`, `1`, `yes`, `on` e `false`, `0`, `no`, `off`, **sem sensibilidade a maiúsculas** e com trim. Qualquer outro valor é **erro de configuração** (notificar, código 4). Nunca usar `bool(os.getenv(...))`.
- **`INTERVAL_MINUTES`**: inteiro ≥ 1. Um `0` transformaria o loop num martelo à API da Plex.
- **`ORDER`**: pertence a `{airdate, title}`. Semântica exata (a v1.0 não a definia e `title` era ambíguo — título do episódio ou da série?):
  - `airdate` = `originallyAvailableAt` **do episódio**, ascendente; `None` por último; desempate por título da série;
  - `title` = título **da série** (`titleSort` quando existir), ascendente; desempate por `(temporada, episódio)`.
    A ordenação por título de *episódio* não tem significado útil e produziria uma playlist diferente na criação.
- **`LOG_LEVEL`**: pertence ao conjunto do módulo `logging`.
- **Todos os valores efetivamente em uso são registados em INFO no arranque**, já normalizados (§5.2).

### Nota sobre o default de `PLAYLIST_NAME`

> **Corrigido (A13)** — a v1.0 mitigava a apropriação de playlists dizendo em §6 "usar nome pouco colidível por omissão", mas §7 definia o default como `Pendentes` — uma palavra portuguesa comum e provavelmente já usada pelo próprio utilizador. As consequências eram reais e destrutivas: o script removeria todos os itens que o utilizador tivesse lá posto e, quando nada estivesse pendente, **apagaria** a playlist do utilizador. A mitigação declarada e o default contradiziam-se.
>
> O default passa a `Pendentes (auto)`. Salvaguardas de primeira adoção:
> - se a playlist encontrada contiver itens que **não** são episódios (filmes, música), log WARNING antes de a apropriar e **nunca a apagar**;
> - na **criação**, escrever um `summary` marcador (`gerida automaticamente por plex-pendentes`). A eliminação exige esse marcador **ou** que a playlist contenha apenas episódios. (O marcador vive na própria playlist, do lado do Plex; não é estado local e não viola §2 nem §11.)

\* Não há mais asteriscos: ao contrário da v1.0, `PLEX_SERVER_NAME` não é dispensado por `PLEX_BASEURL`. A v1.0 afirmava que `PLEX_BASEURL` "dispensa `PLEX_SERVER_NAME`", o que pressupõe que um token de conta autentica diretamente contra um servidor **partilhado** — o cenário exato deste projeto, utilizador não-admin — pressuposto que não constava da lista de "não verificado" do Anexo C apesar de a configuração depender dele. Ver Anexo C.

---

## 8. Implementação

- **Python 3.12**, biblioteca `python-plexapi` (oficial).
- **Fixar a versão exata** do `plexapi` no `requirements.txt` (`pip freeze` após instalar e testar). Não usar intervalos nem `latest`. A versão de referência desta spec é **4.18.2**.
- Imagem base `python:3.12-slim`. Utilizador não-root.
- **Sem cron.** Loop no entrypoint: executar, dormir `INTERVAL_MINUTES`, repetir. Menos peças, menos a falhar. `restart: unless-stopped` no compose.
- Logs para stdout, conforme §10.
- Um único ficheiro `main.py` é aceitável e preferível a uma estrutura de pacote.
- **Cada iteração refaz os passos 1 a 4 de §4** e não guarda objetos de domínio entre iterações (§2, A22).

### Sinais e paragem limpa

> **Corrigido (A7)** — como PID 1 num container, o Python **não** aplica as disposições por omissão dos sinais: sem handler explícito, **`SIGTERM` é ignorado**. Com o loop a dormir `INTERVAL_MINUTES` (6 h por omissão) ou as 6 h da espera de autenticação, um `docker stop` fica 10 s à espera e depois faz `SIGKILL` — potencialmente no meio de uma sequência `addItems`/`removeItems`. Ou seja, a v1.0 criava **por construção**, em cada paragem normal do container, o cenário que o critério 17 existe para testar, e nunca desligava de forma limpa.

- Instalar handlers para `SIGTERM` e `SIGINT` que ponham uma flag de paragem.
- **Dormir em fatias curtas** — `threading.Event().wait(intervalo)`, ou blocos de 5 a 30 s a verificar a flag — em vez de `time.sleep(6h)`.
- Sair com **código 0** depois de concluir (ou abortar) a iteração em curso.
- Complemento no compose: `init: true`.
- **A reconciliação não é atómica**, e isso é aceite: a convergência é garantida pela iteração seguinte. É exatamente isso que o critério 17 valida.

### Endpoints e estabilidade

- **Escrita de playlists e leitura da biblioteca**: API documentada e estável do Plex Media Server. Sem risco relevante.
- **Leitura da Watchlist**: passa pelo serviço *Discover* da Plex, que não é documentado publicamente. É o único ponto frágil. Mitigação: é **só leitura**, e a falha está tratada (playlist intacta). Se a Plex mudar este endpoint, o script para de atualizar e avisa — não corrompe nada.
- **Tokens**: não expiram por calendário, mas há relatos de invalidação periódica (~30–60 dias) neste mesmo endpoint. Quando acontecer, o utilizador regenera o token e reinicia o container. É a única manutenção prevista.

### Validação de arranque

> **Corrigido (A5)** — sem isto, um token de *servidor* passado como `PLEX_TOKEN` falha no passo 2 do algoritmo com um erro que a política abaixo classifica como transitório: silêncio infinito, sem notificação, e o utilizador sem nada que o aponte para o Anexo A.

Antes de entrar no loop, e em falha classificada como **configuração** (ERROR, notificar, código 4):

1. `MyPlexAccount(token=PLEX_TOKEN)` resolve `username`/`email`;
2. `account.watchlist(libtype="show")` responde (mesmo que devolva zero itens);
3. `account.resource(PLEX_SERVER_NAME)` existe;
4. as secções de `TV_LIBRARY` existem (ou a autodeteção encontra ≥ 1 secção de tipo `show`);
5. o *parsing* de todas as variáveis de §7 passou.

**Regra de precedência:** só classificar como erro de configuração **depois** de a ligação ao servidor ter tido sucesso. Servidor inacessível é transitório e nunca deve gerar código 4 — senão um admin a reiniciar o PMS mata o container.

### Tratamento de erros dentro do loop

**Importante:** como o processo é um loop persistente com `restart: unless-stopped`, terminar o processo em erro provoca um ciclo de reinícios. Com um token inválido isso significa reiniciar de segundos a segundos indefinidamente, a inundar os logs e a martelar a API da Plex. Por isso:

| Tipo de erro | Comportamento |
|---|---|
| Erro transitório (rede, timeout, 5xx) | Log WARNING **com o nº da tentativa**, dormir o intervalo normal, tentar na iteração seguinte. Nunca notificar. |
| Autenticação (401/403) | Log ERROR, **notificar uma única vez** (não repetir a cada iteração), dormir `AUTH_BACKOFF_SECONDS` (6 horas) e voltar a tentar. Não terminar o processo. |
| **Suspeita de autenticação** (heurística, ver abaixo) | Log ERROR, notificar com `kind="auth-suspeita"`, entrar na mesma espera longa. |
| Configuração inválida — ver a lista abaixo | Log ERROR, notificar, **terminar com código 4**. Aqui terminar é correto: nada vai mudar sem intervenção, e o container deve ficar visivelmente parado. Usar `restart: on-failure:3` se se quiser evitar reinícios. |
| Exceção inesperada | Log ERROR com stack trace, dormir o intervalo normal, continuar. O loop nunca deve morrer por um bug numa série — mas a série que falhou marca a iteração como **parcial** (§4) e a playlist fica intacta. |
| Falha do webhook de notificação | Log WARNING. **Nunca fatal.** Ver §10. |

**Lista completa de erros de configuração (código 4):**

- `PLEX_TOKEN` em falta, ou que não resolve `username` em `plex.tv`;
- `PLEX_SERVER_NAME` em falta, ou que não resolve para um recurso da conta;
- `TV_LIBRARY` com **qualquer** nome inexistente (inclui o caso parcial: `TV Shows,Anmie`);
- autodeteção sem nenhuma secção de tipo `show`;
- `INCLUDE_SPECIALS` ou `DRY_RUN` com valor que não pertence aos conjuntos booleanos de §7;
- `INTERVAL_MINUTES` não numérico, `0` ou negativo;
- `ORDER` fora de `{airdate, title}`;
- `LOG_LEVEL` fora do conjunto do `logging`;
- playlist existente com o nome de `PLAYLIST_NAME` que é **smart** (C7);
- **duas ou mais** playlists com o nome de `PLAYLIST_NAME` (A12).

Regra geral: **o loop só termina por erro de configuração.** Tudo o resto é registado e tentado de novo.

### A espera de autenticação é uma constante própria

> **Corrigido (C10)** — coincidência a assinalar: a espera longa depois de um 401 (6 horas) é numericamente igual ao default de `INTERVAL_MINUTES` (360 minutos). Não é bug, mas a implementação **não deve confundir os dois valores**. `AUTH_BACKOFF_SECONDS = 6 * 60 * 60` é uma constante do módulo, independente de `INTERVAL_MINUTES`: mudar o intervalo não deve mudar a espera de autenticação, e vice-versa.

### Detecção defensiva de falha de autenticação

> **Corrigido (A17)** — toda a política de autenticação depende de reconhecer 401/403, mas o Anexo C admite não se saber se o Discover devolve 401 com token inválido, e classificava isso como "tratado por comportamento defensivo" — coisa que a v1.0 não definia em sítio nenhum. Se o token inválido se manifestar como 400, resposta vazia ou HTML, o erro cai em "transitório": nunca notifica, nunca entra em espera longa, e o critério 13 falha **em silêncio** enquanto o script martela a API a cada intervalo.

Três níveis, por ordem:

1. **Direto** — apanhar `Unauthorized` **antes** de `BadRequest` (§5.3) e tratar 401 e 403 como autenticação.
2. **Revalidação** — antes de classificar qualquer falha da Watchlist, fazer uma chamada leve ao `plex.tv` (`account.username`). Se essa falhar ou não resolver, o sinal é inequívoco: é autenticação.
3. **Heurística de segundo nível** — **3 iterações consecutivas** em que a leitura da Watchlist falha ou devolve vazio **com o servidor acessível** são reclassificadas como **suspeita de autenticação**: log ERROR, notificar com `kind="auth-suspeita"`, entrar na espera longa. (Este contador é uma flag em memória, como as restantes.)

### Limitação aceite: a notificação "uma única vez" é uma flag em memória

> **Corrigido (C8)** — a flag "já notifiquei este erro de autenticação" vive em memória, logo **reinicia com o container**. Um reinício (ou um `docker compose up -d` depois de uma atualização) pode gerar uma **segunda** notificação para o mesmo problema. Isto é uma limitação **aceita e deliberada**: a alternativa seria persistir estado, o que §2 e §11 proíbem, e o custo real é uma notificação duplicada num evento que já é raro. O que a flag garante — e é isso que o critério 13 mede — é que não há uma notificação **por iteração**.

---

## 9. Critérios de aceitação

> **Corrigido (A14)** — o preâmbulo da v1.0 ("testar por esta ordem, com `DRY_RUN=true` nos primeiros") era incompatível com aquilo que os primeiros critérios afirmavam. O critério 1 exigia "playlist com 3 episódios" — inobservável em `DRY_RUN`, que por definição não escreve; o critério 6 exigia "não escreve", indistinguível de `DRY_RUN`; os critérios 2 a 5, 7 e 15 exigiam estado real no servidor. Como estava, o critério 1 **não podia passar**.

**Separação obrigatória:**

- **Com `DRY_RUN=true` valida-se apenas o LOG** (a linha de resumo e as linhas `+` / `-` previstas). Aplica-se aos critérios **1a, 9, 11 e 16**.
- **Todos os critérios que afirmam estado da playlist correm com `DRY_RUN=false`**: 1b, 2 a 8, 10, 12 a 22.

| # | Critério | Modo | Verificação |
|---|---|---|---|
| 1a | Watchlist com 3 séries, todas com episódios por ver → o log prevê 3 adições, uma por série | `DRY_RUN=true` | `docker compose logs \| grep '^.*+ '` conta 3; `grep 'resumo:'` mostra `pendentes=3` |
| 1b | O mesmo cenário → playlist real com 3 episódios, um por série | `DRY_RUN=false` | inspeção da playlist na app + `grep 'resumo:'` com `playlist=3` |
| 2 | Ver o próximo episódio de uma delas → **a iteração seguinte, no MESMO processo** (sem reiniciar o container) aponta para o episódio a seguir | `DRY_RUN=false` | `grep 'resumo:'` com `+1 -1`; **este é o teste que apanha cache de objetos entre iterações (A22)** |
| 3 | Ver todos os episódios disponíveis de uma série → sai da playlist na iteração seguinte, sem reiniciar | `DRY_RUN=false` | `grep '^- '` |
| 4 | Admin adiciona episódio novo dessa série → volta à playlist na iteração seguinte, sem reiniciar | `DRY_RUN=false` | `grep '^+ '` |
| 5 | Remover série da Watchlist → sai da playlist e não volta | `DRY_RUN=false` | duas iterações seguidas sem `+` para essa série |
| 6 | Executar duas vezes sem mudar nada → segunda iteração faz log `sem alteracoes` e **zero escritas** | `DRY_RUN=false` | `grep 'sem alteracoes'`; contador de chamadas em DEBUG sem PUT/DELETE |
| 7 | Watchlist vazia → playlist apagada **na segunda iteração consecutiva a vazio** (A3), e **a terceira execução não levanta exceção** com a playlist já apagada (A6) | `DRY_RUN=false` | 1.ª: `playlist vazia confirmada na proxima iteracao`; 2.ª: apagada; 3.ª: `sem alteracoes`, sem `NotFound` |
| 8 | Servidor desligado → 3 tentativas, WARNING **com nº da tentativa**, playlist intacta, tenta na iteração seguinte | `DRY_RUN=false` | `grep 'tentativa'` |
| 9 | Série na Watchlist que não existe na biblioteca → ignorada, sem erro | `DRY_RUN=true` | log INFO, nunca ERROR |
| 10 | Episódio deixado a meio **no ponto de avanço da série** (numeração superior ao último visto) → é o escolhido para essa série | `DRY_RUN=false` | inspeção da playlist |
| 11 | Série em que se saltou a temporada 1 e se viu a 2 → escolhe episódio da 2, nunca da 1 | `DRY_RUN=true` | linha `+` com `S02E…` |
| 12 | Watchlist com mais itens que o limite de uma página → todos são processados | teste unitário + diagnóstico | ver nota sobre o critério 12 |
| 13 | Token inválido → notifica **uma** vez (não a cada iteração), container continua vivo, playlist intacta, sinal de vida durante a espera | `DRY_RUN=false` | um único POST no webhook; `grep 'resumo: estado=espera-auth'` |
| 14 | `PLEX_TOKEN` em falta → termina com código 4 e container fica parado | — | `docker compose ps` + `docker inspect` do exit code |
| 15 | Fixar a playlist na barra lateral, provocar uma alteração de conteúdo → o pin continua a funcionar | `DRY_RUN=false` | `ratingKey` da playlist inalterado antes e depois |
| 16 | Série vista até à temporada 5, rever um episódio da temporada 1 → continua a apontar para a temporada 5 | `DRY_RUN=true` | linha `+` com `S05E…` — **é o critério que a v1.0 falhava mesmo depois de C1 (ver A1)** |
| 17 | Matar o container a meio da escrita e reexecutar → converge para o estado correto | `DRY_RUN=false` | duas iterações após o `kill`, `sem alteracoes` na segunda; **e o lock não fica órfão (A4)** |
| 18 | Playlist com o nome de `PLAYLIST_NAME` criada como **smart** → ERROR, notificação `kind="config"`, playlist **inalterada** | `DRY_RUN=false` | `ratingKey` e conteúdo inalterados |
| 19 | **Duas** playlists com o nome de `PLAYLIST_NAME` → ERROR com os dois `ratingKey`, notificação, nenhuma tocada | `DRY_RUN=false` | conteúdo de ambas inalterado |
| 20 | Forçar exceção na avaliação de **uma** série (ex. cortar a rede a meio) → iteração **parcial**, WARNING, playlist inalterada, e o episódio dessa série **não é removido** | `DRY_RUN=false` | `grep 'resumo: estado=falha'`; conteúdo inalterado |
| 21 | `DRY_RUN=false` explícito **e** `DRY_RUN` ausente → o script **escreve** nos dois casos (A9) | — | ausência de `DRY_RUN` no log de arranque tem de mostrar `dry_run=false` |
| 22 | `docker stop` durante o sono → o container para em < 10 s com código de saída 0 (A7) | — | `time docker compose stop` + exit code |

**Nota ao critério 12.**

> **Corrigido (A26)** — o critério tinha suporte no algoritmo (não passar `maxresults`) mas **não tinha caminho de verificação**: o exemplo de §10 mostra `watchlist=31` e não há forma prática de o utilizador chegar a mais itens que o tamanho de página do Discover (100) só para o testar. Como estava, era um critério que se assinava sem se testar — exatamente o tipo de pressuposto que esta spec quer evitar.
>
> **Verificação executável:** teste unitário com um *stub* de `account.watchlist()` que devolve **duas páginas**, confirmando que o total processado bate com o total real; em alternativa (ou em complemento), uma execução de diagnóstico com `X-Plex-Container-Size` baixo (ex. 5). Registar sempre em DEBUG o **número de páginas e de itens lidos**, para dar observabilidade permanente à paginação.

O teste 17 é o que valida o desenho _stateless_. Se falhar, há estado escondido em algum sítio.
Os testes 13 e 14 validam a distinção entre "esperar" e "desistir" — sem ela, um token expirado gera um ciclo de reinícios.
O teste 15 é o que falha se a implementação apagar e recriar a playlist em vez de a reconciliar.
O teste 2 é o que falha se a implementação guardar objetos `Show` entre iterações.
Os testes 11 e 16 são os que dependem inteiramente da regra canónica de §5.1.

---

## 10. Logs e observabilidade

### Destino e formato

- **Só stdout.** Sem ficheiros de log, sem volume, sem rotação para manter. O `docker logs` é a interface.
- **Uma linha por evento.** Nada de blocos multi-linha, exceto stack traces.
- Formato: `2026-07-24T14:03:11Z INFO  [pendentes] mensagem`
- **Timestamps em UTC.**
  > **Corrigido (C9)** — o sufixo `Z` do formato acima **obriga** a UTC. Usar `datetime.now(timezone.utc)` (ou `logging.Formatter.converter = time.gmtime`), nunca a hora local do container. Um `Z` a marcar hora de Lisboa no verão é uma mentira de uma hora dentro de um ficheiro de log que se vai ler meses depois.
- **Mensagens em português**, tal como os exemplos literais desta secção.
- **Limitar o tamanho no compose**, senão os logs crescem indefinidamente:
  ```yaml
  logging:
    driver: json-file
    options: { max-size: "10m", max-file: "3" }
  ```

### Segurança: nunca registar o token

**Isto é obrigatório e é fácil de errar.** O `python-plexapi` constrói URLs com `?X-Plex-Token=...`. Se se ativar o logger dele em DEBUG, o token vai para os logs em texto limpo, e o `docker logs` não é um sítio seguro para o guardar.

- Não elevar o logger `plexapi` acima de WARNING, nem mesmo com `LOG_LEVEL=DEBUG`.
- Aplicar um filtro que substitua qualquer ocorrência de `X-Plex-Token=<valor>` por `X-Plex-Token=***` em tudo o que for registado, incluindo mensagens de exceção.
- Nunca registar o valor de `PLEX_TOKEN`, nem truncado. No arranque, registar apenas `token: presente (N caracteres)`.

### O que registar em cada nível

**INFO** — o normal, deve dar para acompanhar sem ruído:
- Arranque: versão do script, versão do `plexapi`, servidor, bibliotecas, intervalo, `DRY_RUN` e **todos os valores de §7 já normalizados** (§5.2)
- Diagnóstico de arranque (§5.2): totais de emparelhamento
- Uma linha de resumo por iteração (ver abaixo)
- Alterações efetivas: `+ adicionado`, `- removido`, com título e SxxEyy
- `sem alteracoes` quando o conjunto coincide
- `outra execucao em curso, a sair` quando o `flock` está tomado
- `playlist vazia confirmada na proxima iteracao` (A3)

**WARNING** — funciona, mas alguém devia saber:
- Erro transitório e tentativa de novo (com nº da tentativa) — agora também no caminho da Watchlist (A23)
- Série duplicada na biblioteca (com `ratingKey` e secção)
- Zero séries emparelhadas
- Episódio sem data de estreia
- Iteração acima de 60 s
- **Iteração parcial** e reconciliação abortada (A2)
- **Eliminação bloqueada** por não estar autorizada (A3)
- **Primeira adoção** de uma playlist com itens que não são episódios (A13)
- **Falha do POST no webhook** (A18)

**ERROR** — precisa de ação humana:
- Autenticação falhada, e suspeita de autenticação (A17)
- Configuração inválida
- Playlist smart (C7) ou playlists homónimas (A12)
- Exceção inesperada, com stack trace

**DEBUG** — o modo de desenvolvimento, para responder a "porque é que esta série não está lá":
- Por cada série da Watchlist, uma linha com: título, GUID, `librarySectionID` e `ratingKey` encontrados, total de episódios, nº não vistos, **episódio mais alto visto**, episódio escolhido, e **motivo da exclusão quando não entra**
- Conjuntos desejado e atual antes da reconciliação
- Nº de páginas e de itens lidos da Watchlist (A26)
- Nº de chamadas à API e duração de cada fase

O motivo da exclusão é o campo mais importante do DEBUG. Sem ele, "a minha série não aparece" obriga a ler código; com ele, uma linha responde.

**Como contar as chamadas à API.**

> **Corrigido (A19)** — o `plexapi` não expõe contador de chamadas; sem instrumentação explícita, este requisito de log era **inimplementável**, e a via óbvia (subir o logger do `plexapi`) está proibida nesta mesma secção por causa do token no URL.
>
> **Instrumentação exigida:** envolver a `requests.Session` usada pelo `PlexServer` e pelo `MyPlexAccount` — um *response hook* ou uma subclasse de `Session` com um contador — para contar chamadas e cronometrar fases. O logger do `plexapi` fica em WARNING e o filtro de redação de `X-Plex-Token` aplica-se a tudo. Duas consequências a declarar:
> - em DEBUG o número de chamadas é **maior por desenho** (os campos por série obrigam a chamadas que o caminho INFO não faria);
> - o campo "episódio mais alto visto" **deixa de ser exclusivo do DEBUG**: por causa de A1 é calculado sempre, em todos os níveis de log.

### Linha de resumo (uma por iteração)

Formato fixo e greppável, para dar para acompanhar meses de histórico com um `grep`:

```
resumo: watchlist=31 emparelhadas=28 pendentes=6 playlist=6 +1 -2 duracao=4.2s
```

Definição de cada campo (a v1.0 não a dava, e `pendentes` era ambíguo):

| Campo | Significado |
|---|---|
| `watchlist` | nº de séries lidas da Watchlist |
| `emparelhadas` | nº de séries com item correspondente nas secções configuradas |
| `pendentes` | **nº de séries que contribuíram com um episódio** para o conjunto desejado |
| `playlist` | nº de itens na playlist depois da reconciliação |
| `+N` / `-M` | nº de adições e de remoções efetivas (previstas, em `DRY_RUN`) |
| `duracao` | duração da iteração em segundos, com uma decimal |

> **Corrigido (A15)** — o termo "pendentes" estava sobrecarregado: no passo 5c da v1.0 era o conjunto de episódios não vistos de **uma** série; aqui é o número de **séries** com pendentes (note-se que no exemplo `pendentes=6` é igual a `playlist=6`). Uma implementação literal do passo 5c registaria centenas neste campo e destruiria a comparabilidade histórica que esta secção quer garantir. O passo 5c foi renomeado para `nao_vistos` no plano conceptual e substituído por um teste barato (`show.isPlayed`), descendo a episódios só quando é preciso escolher — o que também resolve a colisão com "não descarregar a biblioteca inteira para comparar em memória" (§5).

### Linhas de resumo para iterações não concluídas

> **Corrigido (A8)** — a v1.0 exigia a linha de resumo "em todas as iterações" com formato fixo, mas numa iteração falhada **nenhum** desses números existe (a Watchlist não foi lida, a playlist não foi tocada): o requisito era impossível de cumprir tal como escrito. Pior: na espera de autenticação de 6 horas não há iteração nenhuma, logo não havia **sinal de vida** durante 6 h — o que contradiz diretamente "um container silencioso é indistinguível de um container morto" e engana quem monitoriza por `grep`.

Duas linhas canónicas adicionais, com o **mesmo prefixo `resumo:`** para o `grep` continuar a funcionar:

```
resumo: estado=falha motivo=servidor-inacessivel tentativas=3 duracao=95.1s
resumo: estado=espera-auth restante=6h
```

- `motivo` é um *slug* estável e greppável: `servidor-inacessivel`, `watchlist-inacessivel`, `iteracao-parcial`, `playlist-smart`, `playlists-homonimas`.
- Durante a espera longa de autenticação, emitir **uma linha de vida por `INTERVAL_MINUTES`** (ou por hora, o que for menor), **sem repetir a notificação**.

### Sinal de vida

- Registar uma linha de resumo **em todas as iterações**, mesmo quando nada muda, e uma linha de vida durante a espera de autenticação. Um container silencioso é indistinguível de um container morto.
- Escrever o timestamp da última iteração **concluída com sucesso** em `/tmp/last_success`.
  *(Este ficheiro é efémero e não constitui estado: se desaparecer, o script funciona igual.)*
  - `DRY_RUN` **conta como sucesso** e escreve o ficheiro.
  - Uma iteração **falhada** ou **parcial**, e a espera de autenticação, **não** escrevem.

**Healthcheck.**

> **Corrigido (A20)** — "um `HEALTHCHECK` que falhe se `/tmp/last_success` tiver mais de `3 × INTERVAL_MINUTES`" não é diretamente expressável: a instrução `HEALTHCHECK` é **estática na imagem** e o intervalo é uma **variável de ambiente de runtime**. Além disso o ficheiro não existe antes da primeira iteração bem-sucedida (com o default de 6 h, o primeiro ciclo pode demorar), logo o container apareceria `unhealthy` num arranque perfeitamente normal — e a v1.0 não dizia se uma iteração em `DRY_RUN` ou falhada atualizavam o ficheiro.
>
> **Implementação exigida:** um pequeno **script Python dentro da imagem** que lê `os.environ["INTERVAL_MINUTES"]` em runtime e o compara com o `mtime`/conteúdo de `/tmp/last_success`. No compose, definir `start_period` ≥ duração esperada da primeira iteração. **Ficheiro ausente durante o `start_period` não é `unhealthy`.** Assim o `docker ps` mostra `unhealthy` em vez de um `up` enganador, sem falsos positivos no arranque.

### Notificações

Só em erro de autenticação e de configuração. Payload JSON, consumível pelo Home Assistant:

```json
{ "level": "error", "kind": "auth", "message": "Token inválido (401). Regenerar e reiniciar.", "host": "plex-pendentes" }
```

```json
{ "level": "error", "kind": "config", "message": "TV_LIBRARY: biblioteca inexistente 'Anmie'.", "host": "plex-pendentes" }
```

- Valores de `kind`: `auth`, `auth-suspeita`, `config`. As automações do Home Assistant discriminam por este campo, por isso o conjunto é fechado e estável.
- O campo `message` de um erro de configuração **identifica a variável em falta ou inválida**.

**Fiabilidade do próprio webhook.**

> **Corrigido (A18)** — o POST em `NOTIFY_WEBHOOK_URL` é ele próprio uma chamada de rede, e a v1.0 não definia nada sobre a sua falha. Duas consequências concretas: sem timeout explícito, um Home Assistant inacessível **bloqueia o loop** (o `requests` sem `timeout` espera indefinidamente); e não estava dito se a flag "já notifiquei" é marcada ao **tentar** ou ao **conseguir** — se fosse ao tentar, uma falha do webhook faria o utilizador nunca receber a única notificação que existe, e o critério 13 passaria em teste mas falharia em produção.

- **Timeout curto:** 5 s de *connect* e 5 s de *read*.
- **No máximo 2 tentativas** por evento.
- Falha do webhook: log WARNING. **Nunca fatal**, nunca interrompe a iteração.
- A flag de "notificado" **só é marcada quando o POST devolve 2xx**, com um limite de retentativas por hora para não martelar um endpoint em baixo.

Nunca notificar erros transitórios: no primeiro corte de rede às três da manhã desliga-se as notificações e perde-se as que importam.

---

## 11. Fora de âmbito (não implementar)

- Escrever na Watchlist do Plex — proibido
- Guardar estado **de domínio** entre execuções (séries seguidas, decisões passadas, histórico). O ficheiro efémero `/tmp/last_success` do healthcheck (§10) não é estado de domínio: se desaparecer, o comportamento é idêntico. As flags em memória de §8 (notificação de autenticação, contador de iterações a vazio, contador de suspeita de autenticação) também não são: reiniciam com o container e o efeito de reiniciar é sempre conservador.
- Marcar conteúdo como visto ou alterar classificações
- Apagar ficheiros de media
- Gerir outros utilizadores do servidor
- Interface web, notificações de episódio novo, integração com Sonarr/Trakt
- Qualquer heurística que tente inferir intenção do utilizador
- **Reordenação da playlist com `moveItem`** (A24). Se um dia entrar, tem de ser **condicional** — só quando o conjunto muda — para preservar "sem alterações → zero escritas" (critério 6).
- **Fallback de emparelhamento por IDs externos** (`tmdb://`, `tvdb://`, `imdb://`) (A16). Se um dia entrar, tem de trazer a chamada concreta e um critério de aceitação próprio.

---

## Anexo A — Como obter o token de conta

> **Corrigido (A5)** — o procedimento da v1.0 (abrir um **episódio** → `Get Info` → `View XML`) devolve tipicamente o **token de acesso àquele servidor**, não o token de conta. Como o pré-requisito 2 exige um token de **conta** — `account.watchlist()` vive no `plex.tv`, não no PMS —, seguir a v1.0 à letra dava ao utilizador o token errado, e o script falhava no passo 2 do algoritmo com um erro que a v1.0 classificava como transitório: silêncio infinito, sem notificação. Este anexo foi reescrito.

**Método recomendado: a partir de uma página de conta / do catálogo Plex.** Em `app.plex.tv`, autenticado, abrir um item do **catálogo Plex (Discover)** — não um item de uma biblioteca de servidor — ou uma página de conta, e ler o parâmetro `X-Plex-Token` do URL de um pedido dessa página (Ferramentas de Desenvolvedor → Network). O token que aparece nos pedidos ao `plex.tv` é o token de conta.

**Método alternativo, uma única vez:** usar `MyPlexAccount(username, password)` num script interativo local para extrair `account.authenticationToken`, colar o valor em `.env` e **não voltar a usar as credenciais**. Isto é diferente da alternativa rejeitada mais abaixo: aqui a password nunca vai para o container nem para ficheiro.

**Como confirmar que o token é o certo, antes de arrancar o container:**

```python
from plexapi.myplex import MyPlexAccount

account = MyPlexAccount(token=TOKEN)
print(account.username)  # tem de imprimir a tua conta
print(len(account.watchlist(libtype="show")))  # tem de responder sem excepção
```

Se a primeira linha falhar, é um token de servidor ou um token inválido. O script faz exatamente esta validação no arranque (§8) e, se falhar, classifica-a como erro de **configuração** (notificar, código 4) — nunca como transitório.

Este token dá acesso à conta: tratar como password, passar por env var (ficheiro `.env` fora do controlo de versões), nunca commitar.

**Ressalva:** a própria Plex classifica o token obtido por métodos deste género como válido apenas temporariamente, e recomenda para ferramentas um fluxo de autenticação próprio. Na prática dura meses, mas é a razão pela qual §8 trata a falha de autenticação como um estado normal a notificar, e não como um bug.

Alternativa que elimina esta manutenção: em vez de `PLEX_TOKEN`, dar ao script credenciais (`PLEX_USERNAME` / `PLEX_PASSWORD`) e deixá-lo gerar o token quando o antigo for invalidado. Fica autónomo, mas passa a haver uma password em ficheiro em vez de um token revogável — troca de conveniência por segurança. **Recomendação: ficar pelo token.** Reautenticar duas vezes por ano é pouco preço por não guardar a password da conta.

## Anexo B — Ajustes a pedir ao admin (independentes do script)

Em `Settings > Server > Library`, e que fariam o `Continue Watching` nativo aproximar-se deste comportamento:

- `Weeks to consider for On Deck and Continue Watching`: subir de 16 (default) para 104
- Máximo de séries no Continue Watching: subir acima do número de séries seguidas
- Confirmar que a opção de incluir estreias de temporada está ligada

Contrapartida: valores altos podem tornar o Continue Watching mais lento a carregar.

## Anexo C — Estado de verificação dos pressupostos

> **Corrigido (Anexo C)** — este anexo foi refeito com o resultado da verificação do `plexapi` 4.18.2 feita contra o código do wheel oficial (`plexapi-4.18.2-py3-none-any.whl`, versão confirmada em `plexapi/const.py`). Uma afirmação da v1.0 foi **refutada** e o corpo da spec foi corrigido em consequência.

**Confirmado por inspeção do `plexapi` 4.18.2:**
- Emparelhamento por GUID é o método documentado (docstring e exemplo de `watchlist()`)
- A paginação da Watchlist é feita pela biblioteca (cabeçalhos `X-Plex-Container-Start`/`Size`, tamanho de página 100); basta não passar `maxresults`, que é a única forma de truncar
- `unwatched()` é `viewCount=0` e **inclui** episódios deixados a meio; `watched()` é `viewCount>0` e **não** os inclui
- `addItems`/`removeItems` fazem PUT/DELETE em `{playlist.key}/items` e preservam o `ratingKey`; apagar e recriar faz POST em `/playlists` e devolve um objeto novo
- `Unauthorized` é subclasse de `BadRequest`, `TwoFactorRequired` é subclasse de `Unauthorized`, e **`NotFound` NÃO é subclasse de `BadRequest`** — a ordem dos `except` importa e o `NotFound` precisa de cláusula própria
- `Show.onDeck()` existe e delega a escolha do episódio ao servidor; devolve `Episode` ou `None`, nunca levanta exceção por não haver On Deck
- `Show.watched()` existe e é o que sustenta o `ultimo_visto` de §5.1
- Em `Episode`, `parentIndex` é o número da temporada e `index` o do episódio — **mas `parentIndex` pode ser `None`** com temporadas escondidas (*skipParent*): usar a propriedade `seasonNumber`
- **Nem `watched()` nem `unwatched()` ordenam os resultados** — a ordenação explícita por `(temporada, episódio)` de §5.1 é obrigatória, não redundante
- `plex.library.search()` percorre **todas** as secções (`/library/all`) e `librarySectionID` é o atributo correto para filtrar a posteriori (C3)
- `Playlist` tem o atributo `.smart`; `removeItems`/`addItems`/`moveItem` levantam `BadRequest` em smart **do lado do cliente**, antes de qualquer HTTP — a verificação defensiva é gratuita
- `Playlist.create()` levanta `BadRequest` com `items=[]`, do lado do cliente; o caminho por omissão envia `smart=0` e **nunca** cria playlists smart
- `Playlist.delete()` existe e devolve `None`
- `playlist.items()` é `cached_data_property`, invalidada apenas por `reload()` — nem `addItems` nem `removeItems` a invalidam
- `plex.playlist(titulo)` faz correspondência exata sem sensibilidade a maiúsculas (`title__iexact`) e levanta `NotFound`; `plex.playlists(title=…)` faz correspondência **parcial**

**REFUTADO — a v1.0 afirmava o contrário:**
- **`isWatched` NÃO foi removido do `plexapi` 4.18.2.** Existe como *alias* de `isPlayed` no mixin `PlayedUnplayedMixin`, herdado por `Video` e portanto por `Show`, `Season` e `Episode` (com `markWatched`/`markUnwatched` a acompanhar). A v1.0 escrevia, na secção que tinha o número 5.4 antes da renumeração de C2, "`isWatched` já não existe nesta versão" — o que é **verificavelmente falso**. **O que mudou:** §5.3 mantém a recomendação de usar `isPlayed` (é o nome canónico) mas troca a justificação. A outra metade da afirmação — "em `Show`, `isPlayed` é `viewedLeafCount == leafCount`" — está correta e mantém-se.

**Confirmado por documentação da Plex:**
- A Watchlist exige os agentes `Plex TV Series` / `Plex Movie` para conteúdo de servidor
- As playlists são por utilizador; as collections são por servidor
- O `Continue Watching` do servidor tem janela de semanas (16 por omissão) e limite de séries

**RESOLVIDO PARCIALMENTE — saiu dos riscos:**
- **Criar** uma playlist com zero itens: **confirmado** que o `plexapi` recusa (`BadRequest`, do lado do cliente). Esta metade deixa de ser risco. Só a metade seguinte permanece aberta.

**NÃO verificado — tratar como risco:**
- Se o servidor Plex **mantém** uma playlist existente depois de lhe remover **todos** os itens. Não é determinável por inspeção do `plexapi`: é comportamento do servidor. O `plexapi` contempla `items()` vazio como estado representável. A estratégia defensiva desta spec (apagar a playlist quando fica a zero, com a eliminação condicionada de §4) continua a ser a escolha certa, e é segura porque `Playlist.delete()` existe e é trivial. **É também por isto que a nota "ordem das escritas" de §4 exige nunca deixar a playlist transitoriamente vazia (A11).**
- Se um utilizador não-proprietário consegue escrever playlists **neste** servidor (pré-requisito 4)
- **Se um token de conta autentica diretamente contra um PMS partilhado** — pressuposto novo, explicitado por A5. É por isso que `PLEX_SERVER_NAME` deixou de ser dispensável: resolver o access token do servidor por `account.resource(nome)` não depende deste pressuposto, enquanto ligar com o token de conta cru dependeria.
- Se a Watchlist remove séries ao marcá-las como vistas manualmente (relato do utilizador, não documentação)
- Cadência de invalidação do token: os ~30–60 dias vêm de **um** comentário num issue do Sonarr, não da Plex
- Se as *lists* de conta (abril 2026) existem na app do utilizador e têm API
- **Se a API Discover devolve 401 (e não outro código) com token inválido.** A v1.0 dizia que isto estava "tratado por comportamento defensivo" sem definir esse comportamento em sítio nenhum. Agora está definido: §8, "Detecção defensiva de falha de autenticação" (revalidação por `account.username` + heurística de 3 iterações consecutivas → `kind="auth-suspeita"`).
- **Se o On Deck do Plex recua ao rever um episódio antigo.** É um relato recorrente de utilizadores, não documentação. Não impede nada: §5.1 valida o `onDeck()` contra o `ultimo_visto`, pelo que a spec está correta **quer o recuo aconteça quer não** — se nunca acontecer, a validação é simplesmente redundante.
- **Se o Plex permite duas playlists com o mesmo título para o mesmo utilizador.** Tratado defensivamente (§6, A12): 0 → criar, 1 → usar, >1 → ERROR e não tocar em nenhuma.
- **Se os itens do Discover devolvidos por `account.watchlist()` trazem `guids` preenchidos antes de `reload()`.** Deixou de ser bloqueante porque o fallback por IDs externos saiu do âmbito v1 (A16).

Nenhum destes pontos impede a implementação; todos estão tratados por comportamento defensivo **definido** na spec — e não apenas invocado, que era a fraqueza da v1.0.