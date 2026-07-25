# ADR-005: Escolha do Próximo Episódio — On Deck Validado por Numeração

> [!IMPORTANT]
> **Superseded by [ADR-010](./adr-010-watchlist-as-output.md).** No episode is chosen any more. The only question asked of a show is whether anything is unwatched.
>
> The text below is kept unchanged as the record of the v1 design. **It does not describe the
> current code.**

## Status

Superseded by [ADR-010](./adr-010-watchlist-as-output.md) on 2026-07-25.

## Contexto

Para cada série emparelhada, o script tem de escolher **um** episódio: aquele que representa o ponto
de avanço do utilizador nessa série. É a decisão central do produto e a que a spec original tratava
de forma contraditória.

A [spec, §5.1](../specs/spec-plex-pendentes.md) manda usar `show.onDeck()` — o episódio On Deck
calculado *pelo servidor*, o mesmo que o utilizador vê no Continue Watching — e, como fallback
quando devolve `None`, o primeiro elemento de `show.unwatched()` ordenado por (temporada, episódio).
A justificação estilística é forte: elimina a lógica de "episódio visto de numeração mais alta", que
era a parte mais frágil da spec, e garante coerência com o que o Plex mostra.

Mas §6 exige "nunca devolver episódio anterior ao último visto", e dois critérios de aceitação
tornam essa exigência concreta:

- **critério 11** — série em que se saltou a temporada 1 e se viu a 2: tem de escolher episódio da 2,
  nunca da 1. Com o fallback tal como estava escrito, `unwatched()` ordenado devolve S01E01 e o
  critério falha.
- **critério 16** — série vista até à temporada 5, rever um episódio da temporada 1: tem de continuar
  a apontar para a 5. O On Deck do Plex é conhecido por **recuar** neste cenário (é exactamente a
  queixa recorrente "o On Deck voltou para a temporada 1"): o servidor devolve o episódio seguinte da
  T1, `onDeck()` não é `None`, o fallback nunca corre, e o critério falha mesmo com o fallback
  corrigido.

As alternativas consideradas foram:

1. **Só `onDeck()`, sem fallback** — rejeitada: o On Deck do servidor está sujeito à janela de
   semanas configurada pelo admin (16 por omissão). Séries paradas há mais de quatro meses caem fora
   da janela e devolvem `None`, que é precisamente a queixa original que motivou este script. Sem
   fallback, o script não faz nada de melhor que o Continue Watching nativo. Falha também o
   critério 16 pelo recuo descrito acima.
2. **Só `unwatched()` ordenado, sem noção de último visto** — rejeitada: falha os critérios 11 e 16,
   porque devolve sempre o primeiro não-visto por numeração, independentemente de onde o utilizador
   está.
3. **Ordenar por data de visualização** (`lastViewedAt` do episódio mais recente) — rejeitada: falha
   o critério 16 por construção. Quem está na temporada 5 e revisita um episódio da 1 passaria a ver
   a lista apontar para a temporada 1, que é o comportamento que se está a tentar corrigir.
4. **`onDeck()` como sugestão validada por numeração, com fallback por numeração** — escolhida.

O desempate foi a favor dos critérios de aceitação: 11 e 16 são requisitos observáveis do produto e
mandam sobre a preferência estilística de §5.1 de não escrever lógica de "último visto por
numeração". Custo real da decisão: uma chamada extra a `show.watched()` por série (~30 séries), que
§10 já exige de qualquer modo para o campo DEBUG "episódio mais alto visto".

## Decisão

O último episódio visto por **numeração** é calculado **sempre**, e o resultado de `onDeck()` passa a
ser uma **sugestão validada**, não uma autoridade.

1. `ultimo_visto = max((e.seasonNumber, e.index))` sobre `show.watched()`, excluindo a temporada 0 se
   `INCLUDE_SPECIALS` for `false`. Pode ser `None` se nada foi visto.
2. `episodio = show.onDeck()`. É aceite apenas se passar duas validações: não ser da temporada 0
   quando `INCLUDE_SPECIALS` é `false`, e a sua tupla `(temporada, episódio)` ser **estritamente
   maior** que `ultimo_visto`. Se falhar qualquer uma, é descartado e segue-se para o caminho por
   numeração.
3. Caminho por numeração: escolher o primeiro de `show.unwatched()`, ordenado por
   `(temporada, episódio)`, cuja tupla seja **estritamente maior** que `ultimo_visto`.
4. Se `ultimo_visto` for `None` (nada visto), escolher o primeiro de `unwatched()` ordenado.
5. Se não existir nenhum não-visto acima de `ultimo_visto`, a série **não entra** na playlist e
   regista-se em DEBUG o motivo: `sem episodios pendentes acima do ultimo visto`.

Notas de implementação que fazem parte da decisão:

- Usar a propriedade **`seasonNumber`**, nunca `parentIndex` cru: `parentIndex` é `None` quando as
  temporadas estão escondidas na série (`skipParent`), e comparar `None` com `int` dentro de `max()`
  ou `sorted()` levanta `TypeError`.
- A ordenação explícita é **obrigatória**: nem `watched()` nem `unwatched()` ordenam os resultados —
  ambos delegam em `Show.episodes()`, que lê `/allLeaves` sem parâmetro de ordenação. Não há garantia
  contratual nenhuma sobre a ordem de chegada.
- `unwatched()` filtra por `viewCount=0` e `watched()` por `viewCount > 0`. Um episódio deixado a
  meio (`viewOffset > 0`, `viewCount == 0`) está em `unwatched()` e **não** em `watched()`, logo
  `ultimo_visto` nunca engole um episódio ainda pendente. Não é preciso lógica adicional para o
  `viewOffset`.
- **A regra de numeração vence sobre o "episódio a meio".** Um episódio a meio conta como pendente e
  é o escolhido **desde que** a sua numeração seja superior ao último visto; um episódio a meio abaixo
  do máximo visto (por exemplo, visto até S05E10 e S02E05 deixado a meio) é ignorado, e o motivo é
  registado em DEBUG. Sem esta precedência declarada, os critérios 10 e 16 entram em conflito
  directo.
- O **motivo da exclusão** em DEBUG é o campo mais importante do log: sem ele, "a minha série não
  aparece" obriga a ler código.

## Consequências

**Positivas:**

- Os critérios 11 e 16 passam, e passam pela mesma regra — uma só invariante ("nunca abaixo do máximo
  visto") explica ambos.
- O caminho primário continua a ser o do servidor, logo na esmagadora maioria dos casos a escolha
  coincide com o Continue Watching, que é o que o utilizador espera ver.
- O recuo do On Deck ao rever episódios antigos — a queixa que motivou o script — deixa de afectar a
  playlist.
- Séries fora da janela de 16 semanas do servidor voltam a ter escolha correcta, que é a mais-valia
  face ao Continue Watching nativo.
- A regra é testável sem servidor: o algoritmo opera sobre tuplas `(temporada, episódio)` e valida-se
  com *stubs*.

**Negativas:**

- Duas chamadas extra por série (`watched()` e `unwatched()`) em cada iteração, sempre — não só no
  fallback. Com ~30 séries é aceitável, mas é o triplo das chamadas do caminho ingénuo.
- A escolha pode **divergir** do que o Plex mostra no Continue Watching. É deliberado, mas é uma
  surpresa possível para o utilizador e tem de estar documentado no README.
- Um episódio a meio abaixo do máximo visto nunca aparece na playlist. Se o utilizador quiser
  terminar essa revisão, tem de a encontrar pelo Continue Watching.
- Séries com numeração irregular no servidor (episódios duplos, numeração absoluta de anime, ficheiros
  mal nomeados) podem produzir um `ultimo_visto` enganador e excluir episódios legítimos. O motivo
  fica em DEBUG, mas não há correcção automática.
- A afirmação de §5.1 de que "casos como temporadas saltadas ou séries revistas passam a ser tratados
  pelo servidor" é falsa e foi removida do corpo da spec revista.