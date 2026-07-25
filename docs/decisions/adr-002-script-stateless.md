# ADR-002: Script Sem Estado Persistente

> [!IMPORTANT]
> **Superseded by [ADR-010](./adr-010-watchlist-as-output.md).** The script is no longer stateless. Persistent state is what makes writing to the watchlist safe, and it is the only thing that tells the script's own removals from the user's.
>
> The text below is kept unchanged as the record of the v1 design. **It does not describe the
> current code.**

## Status

Superseded by [ADR-010](./adr-010-watchlist-as-output.md) on 2026-07-25.

## Contexto

O script corre indefinidamente e reconcilia uma playlist com a Watchlist do utilizador. A pergunta
de desenho é se precisa de memória entre execuções: guardar as séries já processadas, o episódio
escolhido da última vez, o conjunto anterior da playlist, ou o histórico de decisões.

Toda a informação necessária já existe no servidor Plex e é a fonte de verdade: a Watchlist diz o
que se segue, os contadores de visualização dizem o que já foi visto, e a playlist diz o que está
publicado. Qualquer cópia local dessa informação é, por definição, uma segunda verdade que pode
divergir.

As alternativas consideradas foram:

- **SQLite num volume**: rejeitada. Traz esquema, migrações, ficheiro a fazer backup, e um estado
  que pode corromper-se ou dessincronizar-se do servidor. Para um script que reconcilia dois
  conjuntos pequenos (~30 séries), o custo de manutenção é maior do que o problema que resolve. E
  cria a classe de bugs mais desagradável possível: o script a agir sobre uma realidade que já não
  existe.
- **Ficheiro JSON de estado** (último conjunto publicado, decisões anteriores): rejeitada pelas
  mesmas razões, com o agravante de não ter transacções. Um container morto a meio da escrita do
  ficheiro deixa estado inconsistente que ninguém sabe reparar. O critério de aceitação 17 da spec
  (matar o container a meio da escrita e reexecutar) existe precisamente para apanhar isto.
- **Guardar decisões para não repetir trabalho** (cache de emparelhamentos GUID → `ratingKey`):
  rejeitada para a v1. O emparelhamento é uma consulta *server-side* barata e um `ratingKey` em
  cache fica errado sempre que o admin refaz a biblioteca. Optimização prematura com risco de
  correcção.
- **Sem estado, convergindo do zero a cada iteração**: escolhida.

## Decisão

O script é **stateless**: não há base de dados, não há ficheiro de estado, não há memória de domínio
entre iterações.

- Cada iteração calcula o resultado desejado **a partir do zero** e converge para ele. O algoritmo é
  idempotente: correr duas vezes seguidas sem nada mudar produz `sem alterações` e zero escritas.
- Cada iteração **refaz** os passos de autenticação e ligação e volta a buscar a Watchlist, os itens
  da biblioteca e a playlist. Não se guardam objectos `MyPlexAccount`, `PlexServer`, `Show` ou
  `Playlist` entre iterações: os atributos de estado de visualização (`viewCount`,
  `viewedLeafCount`, `isPlayed`) ficam presos ao momento do `fetch`, e um objecto reutilizado faria
  a playlist nunca reagir a episódios vistos nem a episódios novos — com um sintoma indistinguível
  de "o Plex não actualizou".
- Só duas coisas sobrevivem legitimamente à iteração, e nenhuma é estado de domínio: a **sessão
  HTTP** (reutilizada por eficiência e para a instrumentação de contagem de chamadas) e a **flag de
  notificação de autenticação** já emitida, cuja limitação está descrita em
  [ADR-007](./adr-007-politica-de-erros.md).
- `/tmp/last_success` (sinal de vida para o `HEALTHCHECK`) e o descritor do *lock* de execução são
  ficheiros **efémeros**, não estado de domínio: se desaparecerem, o comportamento do script é
  idêntico. Vivem em `/tmp` dentro do container, deliberadamente sem volume.
- Nada de domínio é escrito em disco. A única escrita do script é na playlist, no servidor (ver
  [ADR-003](./adr-003-reconciliacao-in-loco.md)).

## Consequências

**Positivas:**

- Sem estado persistente não há estado corrompido, não há migrações e não há backups a manter.
- Matar o container a qualquer momento é seguro: a iteração seguinte reconstrói tudo e converge.
  É este desenho que o critério de aceitação 17 valida.
- O comportamento é trivialmente reproduzível: o resultado depende apenas do estado actual do
  servidor, não de uma história local que ninguém pode inspeccionar.
- Depurar é ler uma iteração de logs. Não há "porque é que o script pensa que esta série já saiu".
- Actualizar a imagem é substituir o container, sem passos de migração.

**Negativas:**

- Cada iteração repete todo o trabalho de leitura, incluindo o emparelhamento por GUID de todas as
  séries da Watchlist. Com ~30 séries e um intervalo por omissão de 6 horas, o custo é irrelevante,
  mas não escala indefinidamente.
- Não há histórico consultável dentro do script: para saber o que mudou na semana passada, a única
  fonte é o `docker logs` e a linha de resumo (formato fixo e greppável, spec §10).
- Não é possível detectar transições que exijam memória (por exemplo, "esta série entrou e saiu três
  vezes hoje"). Aceita-se: nenhum requisito o pede.
- A flag de notificação de autenticação, por ser em memória, reinicia com o container e pode gerar
  uma segunda notificação. É o preço explícito de não persistir nada.