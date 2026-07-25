# ADR-004: Emparelhamento Watchlist ↔ Biblioteca por GUID

## Estado

Aceite

## Contexto

Os itens devolvidos por `account.watchlist()` vivem no serviço *Discover* da Plex e têm identidade
global (`plex://show/...`). O `ratingKey` de um item da biblioteca é local ao servidor e não tem
relação nenhuma com essa identidade. Para escolher o próximo episódio e para escrever na playlist é
preciso o objecto **local**, logo é preciso mapear.

O mapeamento tem de ser **exacto**. Meter a série errada na playlist é pior do que não meter
nenhuma: o utilizador perde a confiança na lista e a lista deixa de ter utilidade.

As alternativas consideradas foram:

- **Emparelhamento por título e ano**: rejeitada, e explicitamente proibida. Título e ano são
  difusos (traduções, subtítulos, remakes, `titleSort` diferente) e podem devolver a série errada. O
  argumento decisivo é que os casos em que o título seria necessário são precisamente aqueles em que
  a biblioteca usa um agente de metadados antigo ou de terceiros — e nesses a Watchlist não traz
  conteúdo do servidor de qualquer modo. É um fallback para um cenário impossível.
- **Descarregar a biblioteca inteira e comparar em memória**: rejeitada. Faz trabalho O(biblioteca)
  para responder a O(watchlist) perguntas, e o `plexapi` oferece um filtro *server-side* para isto.
  Não é aceitável descarregar a biblioteca a cada iteração num script que corre indefinidamente.
- **`LibrarySection.getGuid(guid)`**, que já é restrito à secção: considerada e rejeitada como via
  principal. Internamente chama `self.search(guid=guid)`, mas levanta `NotFound` em vez de devolver
  lista vazia e, para guids que não são `plex://`, faz duas chamadas extra por secção. Obriga a um
  ciclo por secção com tratamento de excepções onde uma consulta única basta.
- **Consulta por GUID em `plex.library.search()`, com filtro posterior por secção**: escolhida. É o
  método documentado pelo próprio `plexapi`: a docstring de `watchlist()` diz que os objectos
  devolvidos vêm dos metadados online da Plex e que, para obter o item correspondente num servidor,
  se deve procurar pelo guid, com o exemplo `plex.library.search(guid=item.guid, libtype=item.type)`.

Há um detalhe que a spec original não tratava: `Library.search()` constrói `/library/all`, que é
**global ao servidor** e percorre todas as secções. Isso colide com o requisito de restringir a
procura às bibliotecas configuradas em `TV_LIBRARY`. Se a mesma série existir em duas bibliotecas e
só uma estiver configurada, pode vir a errada.

## Decisão

O emparelhamento é feito por **consulta *server-side* por GUID**, com filtro posterior por secção.

- Chamada canónica: `plex.library.search(guid=item.guid, libtype=item.type)`.
- Os resultados são filtrados por `r.librarySectionID in section_ids`, onde `section_ids` é o
  conjunto de `LibrarySection.key` das secções configuradas. É o mesmo idioma que o `plexapi` usa
  internamente em `LibrarySection._validateItems` para validar a pertença de um item a uma secção.
- `TV_LIBRARY` aceita uma **lista separada por vírgulas** (por exemplo `"TV Shows,Anime"`, para quem
  tem anime numa biblioteca separada); os nomes são comparados sem sensibilidade a maiúsculas e com
  os espaços cortados. Se `TV_LIBRARY` não estiver definido, autodetectam-se todas as secções de
  tipo `show`.
- Um nome inexistente na lista é **erro de configuração** (ERROR, notificar, código de saída 4): é um
  erro de escrita do utilizador e tem de ser visível. Zero secções de tipo `show` na autodetecção é
  igualmente erro de configuração. Ambos só são classificados como tal **depois** de a ligação ao
  servidor ter tido sucesso — servidor inacessível é transitório e nunca gera código 4. Ver
  [ADR-007](./adr-007-politica-de-erros.md).
- Se mais do que um item da biblioteca casar com o mesmo GUID (duplicados reais, na mesma secção ou
  em secções diferentes), escolher o que tem **mais episódios** e registar WARNING com os
  `ratingKey` e a secção de cada candidato.
- Séries que não emparelham (ainda não estão no servidor) são normais: log INFO, nunca ERROR. Em
  DEBUG registam-se por série o título, o GUID, o método de emparelhamento, o `ratingKey` encontrado
  e o motivo da exclusão quando não entram.
- Se **nenhuma** série emparelhar e a Watchlist não estiver vazia, emitir WARNING explícito a
  apontar para a causa provável (a biblioteca não usa o agente `Plex TV Series`) e **não tocar na
  playlist** — o sintoma sem este aviso seria uma playlist apagada sem erro nenhum.
- O **fallback por IDs externos** (`tmdb://`, `tvdb://`, `imdb://`) fica **fora do âmbito da v1**.
  Continua a ser a extensão natural se aparecer um caso real, mas na v1 seria um caminho quase morto
  e não testado: os itens vindos do *Discover* têm metadados parciais e `item.guids` costuma vir
  vazio até `item.reload()`, pelo que o fallback aparentaria "não há IDs externos" e nunca
  dispararia; e `search(guid="tmdb://123")` não é o mesmo filtro *server-side* que
  `search(guid="plex://show/...")`, logo copiar a chamada primária não funciona. Se voltar ao âmbito,
  tem de trazer chamada concreta, validação contra os `guids` do item local e critério de aceitação
  próprio.

Este emparelhamento é fiável por construção porque o pré-requisito 3 da spec exige o agente
`Plex TV Series`, e é esse agente que faz com que os itens locais partilhem o GUID global do
*Discover*.

## Consequências

**Positivas:**

- O emparelhamento é exacto: ou é a mesma série, ou não emparelha. Nunca é a série errada.
- Uma consulta *server-side* por série da Watchlist, sem descarregar a biblioteca.
- O filtro por `librarySectionID` fecha a única fuga de âmbito da chamada documentada, sem abdicar
  dela.
- Séries ausentes do servidor degradam de forma limpa (INFO), e o caso patológico "zero
  emparelhadas" tem um aviso que aponta directamente para a causa.
- Suporta bibliotecas múltiplas sem código adicional, o que resolve o caso real do anime separado.

**Negativas:**

- Depende do agente `Plex TV Series` na biblioteca, que é uma configuração do **admin** do servidor e
  está fora do controlo do utilizador. Sem ele, o script não tem nada para fazer.
- `/library/all` é descrito na própria docstring do `plexapi` como "untested but seems to work" —
  estamos a usar um caminho que a biblioteca recomenda evitar em favor da procura por secção, e a
  mitigar com um filtro nosso.
- Sem fallback por IDs externos, uma série cujo item local tenha um GUID diferente (biblioteca
  migrada de agente, correspondência manual mal feita) simplesmente não aparece, e o utilizador só
  descobre o motivo em `LOG_LEVEL=DEBUG`.
- O número de chamadas cresce linearmente com o tamanho da Watchlist a cada iteração, porque não há
  cache de emparelhamentos ([ADR-002](./adr-002-script-stateless.md)).
