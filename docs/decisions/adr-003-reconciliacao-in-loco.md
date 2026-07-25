# ADR-003: Reconciliação In Loco da Playlist

> [!IMPORTANT]
> **Superseded by [ADR-010](./adr-010-watchlist-as-output.md).** There is no playlist any more, so there is nothing to reconcile in place.
>
> The text below is kept unchanged as the record of the v1 design. **It does not describe the
> current code.**

## Status

Superseded by [ADR-010](./adr-010-watchlist-as-output.md) on 2026-07-25.

## Contexto

A saída do script é uma playlist com um episódio por série pendente. Esse conjunto muda quase todos
os dias: basta ver um episódio ou o admin adicionar um ficheiro novo. A pergunta é como aplicar a
mudança.

A forma mais simples de garantir o conteúdo e a ordem exactos é apagar a playlist e criar uma nova a
partir do conjunto desejado. Mas recriar atribui-lhe um novo `ratingKey`: confirmado no `plexapi`
4.18.2, `Playlist._create` faz `POST /playlists` e devolve um objecto novo, enquanto `addItems` e
`removeItems` fazem `PUT`/`DELETE` em `{playlist.key}/items` e nunca reescrevem o `ratingKey`. Se o
utilizador tiver a playlist fixada na barra lateral ou no ecrã inicial, o pin aponta para o objecto
antigo e **quebra a cada alteração de conteúdo** — ou seja, quase todos os dias. É o cenário do
critério de aceitação 15 da spec.

As alternativas consideradas foram:

- **Apagar e recriar em cada alteração**: rejeitada. Simples e determinística no conteúdo e na
  ordem, mas quebra o pin diariamente e torna a playlist inutilizável como atalho — que é a única
  razão pela qual ela existe. Uma ferramenta que obriga a voltar a fixar o atalho todos os dias não
  serve.
- **Recriar apenas quando o conjunto muda muito** (heurística de limiar): rejeitada. Mantém o
  problema para os casos que interessam e acrescenta um critério arbitrário que ninguém consegue
  prever. Comportamento inconsistente é pior do que comportamento limitado.
- **Reconciliar in loco e reordenar sempre com `moveItem`**: rejeitada para a v1. Resolveria a perda
  de controlo da ordem, mas emitiria escritas de reordenação em **todas** as iterações, mesmo com o
  conjunto inalterado, e o critério de aceitação 6 (`sem alterações` e zero escritas na segunda
  execução) deixaria de poder passar. Fica registada como alternativa futura, com a ressalva de que
  qualquer reordenação tem de ser condicional ao conjunto ter mudado.
- **Reconciliação incremental in loco com `addItems` / `removeItems`**: escolhida.

## Decisão

A playlist é reconciliada **in loco**. Nunca é apagada e recriada por causa de uma alteração de
conteúdo.

- A comparação é entre **conjuntos de `ratingKey`**: o desejado e o actual. Se coincidirem, log
  `sem alterações` e zero escritas.
- O passo de reconciliação é a cadeia **ordenada e mutuamente exclusiva** de **§4, passo 7** da spec,
  e cada ramo termina o passo. Ela é a versão canónica; o resumo abaixo existe para leitura, não para
  manutenção paralela: (a) resolver a playlist existente — 0 → `None`, 1 → usar, >1 → erro de
  configuração e não tocar em nenhuma; se existir e for *smart*, erro de configuração e não tocar
  nela; (b) **se a iteração foi PARCIAL, abortar a reconciliação, WARNING, e deixar a playlist
  exactamente como está** — este ramo precede todos os outros e existe precisamente para proteger a
  playlist; (c) se o conjunto desejado está vazio, apagar **apenas se a eliminação estiver
  autorizada** (ver abaixo), senão WARNING com o motivo e não tocar na playlist; (d) se a playlist não
  existe e há desejados, criar com a ordem de `ORDER`; (e) se os conjuntos são iguais, registar
  `sem alterações` e zero escritas; (f) caso contrário, reconciliar in loco. Sem esta precedência, o
  caso "desejados vazio e playlist inexistente" cai em dois ramos ao mesmo tempo e tenta apagar uma
  playlist que não existe, levantando `NotFound`.
- **A eliminação é condicionada.** Apagar é a única operação irreversível e o ramo (c) nunca é
  accionado por uma única leitura vazia: exige leitura da Watchlist bem-sucedida, **e** (Watchlist
  genuinamente vazia **ou** emparelhadas > 0 sem pendentes), **e** duas iterações consecutivas com
  conjunto desejado vazio (na primeira registando `playlist vazia confirmada na proxima iteracao`),
  **e** a salvaguarda de primeira adopção. As quatro condições estão em
  [ADR-007](./adr-007-politica-de-erros.md) e em §4 da spec. Uma implementação que apague à primeira
  iteração vazia é o *bug* que a v1.1 da spec corrigiu.
- **A ordem das escritas é `removeItems` → `reload()` → `addItems` → `reload()` por omissão**, com uma
  **excepção obrigatória**. A ordem é *load-bearing*, não incidental, e cada uma das duas tem o seu
  risco:
  - remover primeiro é o mais seguro do lado do cliente, porque `removeItems` resolve o
    `playlistItemID` a partir de `playlist.items()`, e sobre a cache anterior à mutação essa resolução
    é fiável;
  - mas numa **substituição total** do conjunto (todos os itens actuais saem e entram outros, o que
    acontece quando o utilizador acaba várias séries de uma vez) remover primeiro deixaria a playlist
    transitoriamente vazia, e não está verificado se o servidor tolera playlists com zero itens
    (spec, Anexo C). Se as apagar automaticamente, o `addItems` seguinte falha e o pin quebra.

  Logo: por omissão remove-se primeiro; **quando `to_remove` cobre todos os itens actuais e `to_add`
  não é vazio, inverte-se** para `addItems` → `reload()` → `removeItems` → `reload()`. O `reload()`
  intermédio é o que torna a inversão segura, porque refaz a cache antes de `removeItems` resolver os
  `playlistItemID`.
- O diff é calculado **uma única vez** a partir de `playlist.items()`, e é obrigatório chamar
  `playlist.reload()` depois de cada mutação antes de qualquer nova leitura: `items()` é uma
  `cached_data_property` e nem `addItems` nem `removeItems` a invalidam. Sem o `reload()` entre as
  duas mutações, o `removeItems` resolve o `playlistItemID` sobre uma cache obsoleta e pode levantar
  um `NotFound` espúrio. **Não é uma optimização opcional: é a condição que torna a inversão da ordem
  segura.**
- `NotFound` no `removeItems` é tratado como **no-op idempotente**: significa que o item já não está
  lá, que é o estado desejado. Se a playlist tiver desaparecido a meio, registar WARNING e recriá-la
  na iteração seguinte.
- A criação usa `Playlist.create(...)` sem `smart=True`, cujo caminho por omissão envia `smart=0`
  explícito. **Nunca criar playlists smart** e nunca tocar numa playlist smart existente: `addItems`
  e `removeItems` levantam `BadRequest` do lado do cliente e o caso é tratado como erro de
  configuração ([ADR-007](./adr-007-politica-de-erros.md)).
- `Playlist.create` levanta `BadRequest` com lista vazia. O caso "zero pendentes e playlist
  inexistente" é um no-op silencioso, não um erro.
- A resolução da playlist por nome usa a semântica de `plex.playlist(PLAYLIST_NAME)` — igualdade
  exacta **sem** sensibilidade a maiúsculas — e nunca `plex.playlists(title=...)` sozinho, que faz
  correspondência parcial no servidor e apanharia por acidente uma playlist chamada
  "Pendentes antigas". Na prática usa-se `plex.playlists(title=nome, title__iexact=nome)`, que é o que
  o `plexapi` faz por dentro, porque `plex.playlist()` devolve apenas o **primeiro** resultado e o
  objectivo aqui é precisamente contar: se existir mais do que uma playlist com o título exacto, é erro
  de configuração e não se toca em nenhuma.
- Toda a escrita passa por uma **única função** de reconciliação, para que trocar o destino seja uma
  alteração local — ver [ADR-008](./adr-008-destino-playlist-vs-lists.md).

## Consequências

**Positivas:**

- O pin da barra lateral sobrevive a todas as alterações de conteúdo. É esta decisão que faz o
  critério de aceitação 15 passar.
- Com o conjunto inalterado há **zero** escritas, o que torna o script barato de correr e a linha
  `sem alterações` num sinal fiável de estabilidade (critério 6).
- As escritas são mínimas e proporcionais à mudança real: um episódio visto gera uma adição e uma
  remoção, não a reconstrução da lista.
- Comparar conjuntos de `ratingKey` é uma operação trivial, sem heurísticas e sem ordem a considerar.

**Negativas:**

- **Não se controla a ordem final dos itens.** A ordem de `ORDER` só se aplica no momento da
  criação; a partir daí os itens novos vão para onde o servidor os puser. A ordem é cosmética e não
  vale o custo de recriar.
- **A playlist é apagada quando não há nada pendente** (depois de duas iterações consecutivas a vazio
  e das restantes condições de eliminação), e nesse caso o pin quebra. É o único caso em que quebra, é
  raro, e é inevitável enquanto não estiver confirmado que o Plex mantém playlists vazias. Está
  documentado no README para o utilizador.
- A regra da inversão em substituição total é lógica que só corre num caso relativamente raro, logo é
  a mais fácil de ter regressões silenciosas. Fica coberta por testes que assertam a **ordem** das
  chamadas, não só o resultado final.
- A reconciliação **não é atómica**: matar o container entre o `addItems` e o `removeItems` deixa a
  playlist num estado intermédio. A convergência é garantida pela iteração seguinte, que é
  exactamente o que o critério 17 valida — mas até lá a playlist pode ter um item a mais.
- A obrigação do `reload()` entre mutações é uma armadilha fácil de perder num refactor; fica
  registada em `.claude/rules/plex-api.md` e na skill de padrões do `plexapi`.