# ADR-008: Destino da Escrita — Playlist do Servidor, a Revisitar

> [!IMPORTANT]
> **Superseded by [ADR-010](./adr-010-watchlist-as-output.md).** The output is not a playlist. It is the watchlist itself.
>
> The text below is kept unchanged as the record of the v1 design. **It does not describe the
> current code.**

## Status

Superseded by [ADR-010](./adr-010-watchlist-as-output.md) on 2026-07-25.

## Contexto

[ADR-001](./adr-001-watchlist-somente-leitura.md) separa entrada e saída e obriga a escolher um
objecto de saída distinto da Watchlist. A escolha é menos óbvia do que parece, porque o utilizador
deste projecto **não é admin** do servidor: o acesso é partilhado e pode terminar.

As playlists no Plex são **por utilizador** — ao contrário das collections, cada membro cria as suas
— mas são **guardadas no servidor do admin**. A consequência a ter presente é directa: se o acesso ao
servidor terminar, a playlist vai com ele. É também por isso que o pré-requisito 4 da spec pede uma
verificação manual de dois minutos antes de escrever código: criar uma playlist no servidor
partilhado, pôr-lhe um episódio, e confirmar que aparece e persiste.

A Plex lançou em **abril de 2026** uma funcionalidade de **lists** — listas personalizadas ao nível
da **conta**, que aceitam episódios e têm definições de privacidade por lista. Em teoria são um
destino melhor: vivem na conta, não no servidor de outra pessoa, e não desaparecem se o acesso
terminar. Mas não está verificado se existem na app do utilizador nem se têm API acessível, e o
`plexapi` 4.18.2 não as expõe.

As alternativas consideradas foram:

- **Collections do servidor**: rejeitada. São por **servidor**, não por utilizador: criá-las exigiria
  permissões de admin e alteraria a biblioteca de todos os membros. Fora de questão neste cenário.
- **Lists de conta (abril de 2026)**: preferível no papel, mas **não verificável** neste momento. Não
  se sabe se estão disponíveis na conta do utilizador, se aceitam episódios individuais, se têm API
  pública, nem se essa API permite reconciliação incremental sem perder a identidade do objecto
  (requisito de [ADR-003](./adr-003-reconciliacao-in-loco.md)). Construir sobre isto agora seria
  construir sobre um pressuposto.
- **Um destino fora do Plex** (ficheiro, página web, app própria): rejeitada. Contraria o objectivo do
  projecto, que é ver a lista **dentro** do Plex, no mesmo sítio onde se vê o conteúdo. Está fora de
  âmbito por §11.
- **Playlist do servidor, com a escrita isolada atrás de uma única função**: escolhida.

## Decisão

O destino da escrita na v1 é a **playlist `PLAYLIST_NAME` no servidor**, e **toda** a escrita é
isolada atrás de uma **única função** de reconciliação.

- Essa função recebe o conjunto desejado de episódios e é o único ponto do código que cria, altera ou
  apaga o objecto de saída. Trocar o destino passa a ser uma alteração **local**: todo o resto —
  Watchlist como entrada, emparelhamento por GUID, escolha do episódio, política de erros — fica
  igual.
- O nome por omissão é **`Pendentes (auto)`**, e não `Pendentes`. A spec mitigava a apropriação de
  playlists do utilizador com "usar nome pouco colidível por omissão" mas definia um default que é uma
  palavra portuguesa comum e provavelmente já em uso. As consequências de colidir são destrutivas: o
  script remove os itens que o utilizador tenha lá posto e, quando nada estiver pendente, apaga a
  playlist dele.
- **Salvaguarda de primeira adopção**: se a playlist encontrada contiver itens que não são episódios
  (filmes, música) ou conteúdo alheio, registar WARNING antes de a apropriar. Na criação, escrever um
  `summary` marcador (`gerida automaticamente`) e exigir esse marcador para a apagar.
- O pré-requisito 4 (confirmar manualmente que um utilizador não-proprietário consegue escrever
  playlists **neste** servidor) é bloqueante e tem de ser verificado antes de escrever código.

**O que é preciso verificar para reabrir esta decisão:**

1. Se as *lists* de conta estão disponíveis na app e na conta do utilizador.
2. Se aceitam **episódios** individuais, e não apenas séries ou filmes.
3. Se têm API acessível, e se o `plexapi` (4.18.2 ou posterior) a expõe — ou o custo de a chamar
   directamente.
4. Se essa API permite **reconciliação incremental** (adicionar e remover itens) preservando a
   identidade da lista, sem apagar e recriar.
5. Se a lista pode ser fixada como atalho, para não se perder a única razão de ser da saída.

Se as cinco se confirmarem, escreve-se uma nova ADR que **emenda** esta e a alteração fica confinada à
função de escrita.

## Consequências

**Positivas:**

- Usa uma API documentada e estável do Plex Media Server, sem pressupostos sobre funcionalidades
  novas.
- O `plexapi` 4.18.2 suporta tudo o que é necessário: criar, `addItems`, `removeItems`, `delete`, e
  reconciliação in loco com preservação do `ratingKey`.
- As playlists são por utilizador, logo o script não interfere com os outros membros do servidor.
- O isolamento atrás de uma função torna a migração para as *lists* uma alteração pequena e testável,
  em vez de uma reescrita.
- O nome por omissão e o `summary` marcador reduzem substancialmente o risco de destruir uma playlist
  criada à mão pelo utilizador.

**Negativas:**

- **A playlist vive no servidor do admin.** Se o acesso terminar, a saída desaparece — e não há cópia,
  porque o script não guarda estado ([ADR-002](./adr-002-script-stateless.md)). O lado bom é que basta
  voltar a correr o script contra outro servidor.
- Depende de o utilizador não-proprietário poder escrever playlists neste servidor, um pressuposto
  **não verificado** (spec, Anexo C) que só se resolve contra o servidor real.
- A playlist é apagada quando não há nada pendente, e nesse caso o pin quebra
  ([ADR-003](./adr-003-reconciliacao-in-loco.md)).
- Sabe-se que existe provavelmente um destino melhor e está-se a construir sobre o pior, com a dívida
  técnica assumida e datada nesta ADR.
- O Plex permite várias playlists com o mesmo título para o mesmo utilizador; o caso ambíguo tem de
  ser tratado como erro de configuração em vez de resolvido por adivinhação
  ([ADR-007](./adr-007-politica-de-erros.md)).