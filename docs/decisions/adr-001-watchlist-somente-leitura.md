# ADR-001: Watchlist do Plex como Entrada Somente-Leitura

> [!IMPORTANT]
> **Superseded by [ADR-010](./adr-010-watchlist-as-output.md).** The watchlist is no longer read-only: it is now the output. The ambiguity this ADR could not solve is settled by recording every removal in a state file.
>
> The text below is kept unchanged as the record of the v1 design. **It does not describe the
> current code.**

## Status

Superseded by [ADR-010](./adr-010-watchlist-as-output.md) on 2026-07-25.

## Contexto

O script tem de saber que séries o utilizador segue neste momento. O requisito de produto é
rígido e vem da [spec, §1](../specs/spec-plex-pendentes.md): o utilizador nunca edita ficheiros de
configuração para gerir séries, e o único gesto de que dispõe é adicionar ou remover da Watchlist
do Plex. Adicionar significa "passo a seguir"; remover significa "deixei de seguir,
definitivamente".

O problema é decidir se o script pode também **escrever** nessa mesma lista. À primeira vista é
tentador: uma série sem episódios pendentes sairia da Watchlist e voltaria quando entrasse um
episódio novo, e a Watchlist passava a ser simultaneamente entrada e saída, sem playlist nenhuma.

As alternativas consideradas foram:

- **Escrever na Watchlist com heurística de data e contagem de remoções**: rejeitada. Se o script
  remove séries, deixa de ser possível distinguir "o utilizador removeu porque desistiu" de "o
  script removeu porque não havia nada pendente". Essa ambiguidade não tem solução fiável — só
  heurísticas com data da remoção e contagem de remoções, que falham em casos reais e frequentes:
  acabar uma série e desistir dela no mesmo minuto, maratonas interrompidas a meio, episódios que o
  admin adiciona ao servidor com atraso de dias. Uma heurística errada aqui apaga séries que o
  utilizador queria seguir, em silêncio, e sem forma de as recuperar. É também exactamente o tipo de
  inferência de intenção que a spec §11 proíbe.
- **Ficheiro de séries seguidas no repositório ou em volume** (`SHOWS=...`): rejeitada. Obriga o
  utilizador a editar configuração e a reiniciar o container para seguir uma série nova, o que
  contraria o requisito central de §1. Duplica uma lista que já existe no Plex e que fica
  imediatamente dessincronizada. Introduz estado persistente de domínio, proibido por
  [ADR-002](./adr-002-script-stateless.md).
- **Collections do servidor como entrada**: rejeitada. As collections no Plex são por **servidor**,
  não por utilizador — alterá-las mudaria a biblioteca de todos os membros. Além disso o utilizador
  deste projecto não é admin do servidor e não as pode criar. As playlists, ao contrário, são por
  utilizador (spec, Anexo C).
- **Watchlist somente-leitura, com a saída numa playlist separada**: escolhida.

## Decisão

A Watchlist do Plex é a **única entrada** do sistema e é **somente-leitura**. O script nunca lhe
escreve, em nenhuma circunstância.

- A leitura é feita com `account.watchlist(libtype="show")`, sem passar `maxresults` — o `plexapi`
  já pagina internamente até esgotar os resultados, e `maxresults` é a única forma de truncar por
  acidente.
- Entrada e saída ficam em objectos distintos: a Watchlist entra, a playlist `PLAYLIST_NAME` sai.
  A escolha desse destino de saída está registada em
  [ADR-008](./adr-008-destino-playlist-vs-lists.md) e a mecânica da escrita em
  [ADR-003](./adr-003-reconciliacao-in-loco.md).
- Se a leitura da Watchlist falhar, a iteração é abandonada e a playlist **não é tocada** (ver
  [ADR-007](./adr-007-politica-de-erros.md)). Uma playlist desactualizada é aceitável; uma playlist
  destruída por um `timeout` não é.
- O script é indiferente à opção `Sync Watch State and Ratings` do servidor, precisamente porque
  nunca escreve na Watchlist. Se o Plex remover alguma coisa por sua iniciativa, o script deixa de a
  mostrar e o utilizador volta a adicionar; não há corrupção possível.
- Séries da Watchlist que não existem na biblioteca são normais e esperadas: log INFO, nunca ERROR.
- Ler a Watchlist é a única operação que passa pelo serviço *Discover* da Plex, que não é
  documentado publicamente. Por ser só leitura, o pior caso é o script parar de actualizar e avisar.

## Consequências

**Positivas:**

- A ambiguidade "desisti" vs "acabei" desaparece por construção, sem heurísticas e sem estado.
- O único gesto do utilizador continua a ser a Watchlist, exactamente como §1 exige.
- Nenhuma falha do script pode destruir a lista de séries seguidas, porque o script não tem
  permissão de escrita sobre ela na sua própria lógica.
- O ponto frágil do desenho (o endpoint *Discover*, não documentado) fica confinado a uma leitura
  idempotente, cuja falha tem tratamento definido e inofensivo.
- Torna o comportamento previsível para o utilizador: o que ele põe na Watchlist fica lá até ele o
  tirar.

**Negativas:**

- A Watchlist acumula séries acabadas. Nada as remove automaticamente, e o utilizador tem de as
  limpar à mão se quiser a lista curta — o script apenas deixa de as mostrar na playlist.
- Marcar uma série como vista **manualmente** ao nível da série remove-a da Watchlist (relato do
  utilizador, não documentação da Plex; ver spec, Anexo C). Nesse caso a série sai da playlist e o
  utilizador tem de voltar a adicioná-la. É uma limitação do Plex, não do script.
- Passa a existir um segundo objecto a manter (a playlist de saída), com as suas próprias regras de
  reconciliação, em vez de uma única lista que servia de entrada e saída.
- A Watchlist vive no `plex.tv` e exige um token de conta; a biblioteca e a playlist vivem no
  servidor. São duas superfícies de autenticação diferentes num script só.