# Diagramas de sistema

Vista completa da arquitectura do **Plex Pendentes**: topologia, algoritmo de uma iteração, regra de escolha do episódio, máquina de estados do loop e sequência de chamadas.

A prosa que explica o desenho está em [`overview.md`](./overview.md); a especificação funcional em [`../specs/spec-plex-pendentes.md`](../specs/spec-plex-pendentes.md).

---

## Diagrama de sistema completo

Topologia dos quatro blocos que compõem o sistema: a conta Plex (onde vive a Watchlist, servida pelo Discover), o container (todo o código próprio), o Plex Media Server do admin (bibliotecas e playlist) e o webhook de notificação. O caminho principal de cada iteração está em setas espessas; note-se que a única seta que **escreve** aponta para a playlist, e que a seta da Watchlist é explicitamente somente-leitura.

```mermaid
flowchart TB
    subgraph conta [" Conta Plex — plex.tv "]
        DISCOVER["Serviço Discover<br/>API não documentada"]
        WATCHLIST[("Watchlist<br/>entrada, somente-leitura")]
        ACCOUNT["Conta e recursos<br/>resolve o access token do servidor"]
        DISCOVER --- WATCHLIST
    end

    subgraph container [" Container plex-pendentes — python:3.12-slim "]
        CONFIG["Arranque<br/>valida configuração, adquire o lock, instala handlers de sinais"]
        LOOP["Loop do entrypoint<br/>executa, dorme INTERVAL_MINUTES em fatias, repete"]
        MATCH["Emparelhador<br/>search por guid, filtro por librarySectionID"]
        PICK["Selector de episódio<br/>onDeck validado, fallback por numeração"]
        RECON["Reconciliador<br/>diff de conjuntos, addItems e removeItems"]
        LOG["Logs<br/>stdout, UTC, pt-PT, token redigido"]
    end

    subgraph pms [" Plex Media Server — servidor do admin "]
        SECTIONS["Secções de séries<br/>TV_LIBRARY ou autodetecção de tipo show"]
        SHOWS["Séries e episódios<br/>onDeck, watched, unwatched"]
        PLAYLIST[("Playlist Pendentes (auto)<br/>saída, por utilizador")]
        SECTIONS --- SHOWS
    end

    subgraph notif [" Notificações "]
        WEBHOOK["NOTIFY_WEBHOOK_URL<br/>Home Assistant, payload JSON"]
    end

    %% Caminho principal do ciclo de reconciliação
    CONFIG ==> LOOP
    LOOP ==>|"ler watchlist (somente-leitura)"| DISCOVER
    LOOP ==>|"séries seguidas"| MATCH
    MATCH ==>|"séries emparelhadas"| PICK
    PICK ==>|"um episódio por série"| RECON
    RECON ==>|"escrita in loco, ratingKey preservado"| PLAYLIST

    %% Chamadas secundárias de leitura
    CONFIG -->|"validar token e identidade"| ACCOUNT
    ACCOUNT -->|"access token do servidor"| SECTIONS
    MATCH -->|"library.search por guid"| SECTIONS
    PICK -->|"estado de visualização"| SHOWS
    RECON -->|"ler conjunto actual"| PLAYLIST

    %% Notificações: apenas erro de autenticação e de configuração
    LOOP -->|"erro de autenticação, uma única vez"| WEBHOOK
    CONFIG -->|"erro de configuração, antes de terminar"| WEBHOOK

    %% Observabilidade
    LOOP -.->|"linha de resumo por iteração"| LOG
    RECON -.->|"linhas + e - por episódio"| LOG
    PICK -.->|"motivo da exclusão em DEBUG"| LOG
```

**Legenda:**

- **Seta espessa (==>)** — caminho principal de dados de cada iteração
- **Seta simples (-->)** — chamada secundária de leitura, validação ou notificação
- **Seta pontilhada (-.->)** — escrita em stdout, sem efeito no Plex
- **Cilindro** — recurso que vive do lado da Plex; não há armazenamento no container, o sistema não tem estado persistente

| Ligação | De | Para | Sentido | Autenticação |
| ------- | -- | ---- | ------- | ------------ |
| Watchlist | Container | Serviço Discover | Somente-leitura | Token de conta |
| Identidade | Container | Conta Plex | Somente-leitura | Token de conta |
| Biblioteca | Container | Plex Media Server | Somente-leitura | Access token do servidor |
| Playlist | Container | Plex Media Server | Leitura e escrita | Access token do servidor |
| Notificação | Container | Webhook | Escrita | Nenhuma, URL secreto |

---

## Algoritmo de uma iteração

Corresponde passo a passo ao algoritmo da especificação. Os pontos de decisão são os que determinam se a playlist é tocada; todas as saídas de erro convergem para ramos que **deixam a playlist intacta**, e a única saída que termina o processo é o erro de configuração, com código 4.

```mermaid
flowchart TD
    INICIO(["Início da iteração"]) --> P1["Passo 1: autenticar com PLEX_TOKEN e validar identidade"]
    P1 -->|"401, 403 ou identidade não resolve"| ERRAUTH["ERROR, notificar uma vez<br/>espera longa de 6h, playlist intacta"]
    P1 --> P2["Passo 2: ler watchlist com libtype show<br/>sem maxresults, 3 tentativas 5s 15s 45s"]
    P2 -->|"falha após 3 tentativas"| ERRTRANS["WARNING, resumo estado falha<br/>playlist intacta, dormir o intervalo"]
    P2 --> P3["Passo 3: ligar ao servidor<br/>resource por PLEX_SERVER_NAME, URL de PLEX_BASEURL"]
    P3 -->|"falha após 3 tentativas"| ERRTRANS
    P3 --> P4["Passo 4: resolver secções de séries<br/>lista de TV_LIBRARY ou autodetecção"]
    P4 -->|"nome inexistente ou zero secções de tipo show"| ERRCONF["ERROR, notificar<br/>terminar com código 4"]
    P4 --> P5["Passo 5: percorrer as séries da watchlist"]
    P5 --> MATCHQ{"Emparelhou por GUID na secção configurada?"}
    MATCHQ -->|"não"| SKIP["INFO série ainda não está no servidor<br/>não é erro, continuar"]
    MATCHQ -->|"sim"| PENDQ{"Tem episódios não vistos?"}
    PENDQ -->|"não"| SKIP
    PENDQ -->|"sim"| PICK["Escolher o episódio<br/>ver a regra de escolha do episódio"]
    PICK --> PICKQ{"Escolheu algum episódio?"}
    PICKQ -->|"não"| SKIPDEBUG["DEBUG motivo da exclusão<br/>a série não entra"]
    PICKQ -->|"sim"| ADD["Acrescentar aos episódios desejados"]
    SKIP --> NEXTQ{"Faltam séries?"}
    SKIPDEBUG --> NEXTQ
    ADD --> NEXTQ
    NEXTQ -->|"sim"| P5
    NEXTQ -->|"não"| FAILQ{"Alguma série falhou por excepção?"}
    FAILQ -->|"sim"| ABORTPARC["WARNING iteração parcial<br/>abortar reconciliação, playlist intacta"]
    FAILQ -->|"não"| ZEROQ{"Watchlist não vazia e zero emparelhadas?"}
    ZEROQ -->|"sim"| ABORTAGENT["WARNING agente de metadados<br/>não tocar na playlist"]
    ZEROQ -->|"não"| P6["Passo 6: ordenar desejados por ORDER<br/>sem data de estreia ordena por último"]
    P6 --> P7["Passo 7: obter a playlist com PLAYLIST_NAME"]
    P7 --> SMARTQ{"É smart ou existem homónimas?"}
    SMARTQ -->|"sim"| ERRCONF
    SMARTQ -->|"não"| EMPTYQ{"Conjunto desejado vazio?"}
    EMPTYQ -->|"sim"| DELQ{"Playlist existe e vazio já confirmado na iteração anterior?"}
    DELQ -->|"sim"| DEL["Apagar a playlist<br/>única operação irreversível"]
    DELQ -->|"não"| NOOP["INFO sem alterações<br/>zero escritas"]
    EMPTYQ -->|"não"| EXISTQ{"A playlist existe?"}
    EXISTQ -->|"não"| CREATE["Criar a playlist com a ordem de ORDER"]
    EXISTQ -->|"sim"| SAMEQ{"Conjuntos de ratingKeys iguais?"}
    SAMEQ -->|"sim"| NOOP
    SAMEQ -->|"não"| WRITE["Mutar in loco<br/>remover, reload, adicionar, reload"]
    DEL --> P8["Passo 8: linha de resumo e /tmp/last_success"]
    NOOP --> P8
    CREATE --> P8
    WRITE --> P8
    P8 --> FIM(["Dormir INTERVAL_MINUTES em fatias curtas"])
    ERRTRANS --> FIM
    ABORTPARC --> FIM
    ABORTAGENT --> FIM
    ERRAUTH --> ESPERA(["Espera longa de autenticação"])
    ERRCONF --> SAIDA(["Terminar com código 4"])
```

Notas que o diagrama não consegue mostrar:

- Com `DRY_RUN=true` os ramos `CREATE`, `WRITE` e `DEL` registam em INFO exactamente o que fariam e **não executam nenhuma escrita**. A linha de resumo é idêntica, incluindo os campos `+N -M`.
- No ramo `WRITE`, remove-se antes de adicionar no caso normal; no caso de **substituição total** inverte-se a ordem, para nunca deixar a playlist transitoriamente vazia. `NotFound` no `removeItems` é tratado como no-op idempotente.
- O lock exclusivo é adquirido antes do passo 1. Lock já tomado significa `INFO outra execução em curso, a sair` e código de saída **0**.

---

## Regra de escolha do episódio

A parte do sistema com mais casos-limite. O último visto por numeração é calculado **sempre**, e `show.onDeck()` é tratado como sugestão a validar — não como autoridade — porque o On Deck do servidor recua quando se revê um episódio antigo. As duas caixas de exclusão registam o motivo em DEBUG, o campo que responde a "porque é que esta série não está na playlist".

```mermaid
flowchart TD
    START(["Série emparelhada com item da biblioteca"]) --> READ["Ler watched e unwatched<br/>excluir temporada 0 se INCLUDE_SPECIALS é false"]
    READ --> LAST["ultimo_visto = máximo de temporada e episódio em watched<br/>None se nada foi visto"]
    LAST --> OD["Sugestão do servidor: show.onDeck()"]
    OD --> ODQ{"Devolveu um episódio?"}
    ODQ -->|"não"| NUM["Caminho por numeração<br/>ordenar não vistos por temporada e episódio"]
    ODQ -->|"sim"| SPECQ{"É da temporada 0 com INCLUDE_SPECIALS false?"}
    SPECQ -->|"sim"| NUM
    SPECQ -->|"não"| ABOVEQ{"Numeração estritamente acima de ultimo_visto?"}
    ABOVEQ -->|"sim"| OKOD(["Escolhido: o episódio do onDeck"])
    ABOVEQ -->|"não"| NUM
    NUM --> ANYQ{"Há episódios não vistos?"}
    ANYQ -->|"não"| EXC1(["Excluir a série<br/>DEBUG sem episódios não vistos"])
    ANYQ -->|"sim"| VIRGINQ{"ultimo_visto é None?"}
    VIRGINQ -->|"sim"| OKFIRST(["Escolhido: o primeiro não visto"])
    VIRGINQ -->|"não"| SEARCHQ{"Existe não visto acima de ultimo_visto?"}
    SEARCHQ -->|"sim"| OKNEXT(["Escolhido: o primeiro não visto acima de ultimo_visto"])
    SEARCHQ -->|"não"| EXC2(["Excluir a série<br/>DEBUG sem episódios pendentes acima do último visto"])
```

Comportamento nos casos que motivaram esta regra:

| Cenário | Resultado |
| ------- | --------- |
| Série nunca vista | Primeiro episódio, tipicamente S01E01 |
| Temporada 1 saltada, temporada 2 vista até ao E03 | S02E04 — nunca recua para a temporada 1 |
| Vista até à temporada 5, reviu um episódio da temporada 1 | Continua a apontar para a temporada 5 |
| Episódio deixado a meio no ponto de avanço da série | É o escolhido — `viewCount` é 0, logo está em `unwatched` e não em `watched` |
| Episódio deixado a meio abaixo do máximo visto | Ignorado, motivo em DEBUG |
| Todos os episódios vistos | Série excluída, sem erro |
| `onDeck` devolve um _special_ da temporada 0 | Descartado, segue pelo caminho por numeração |

---

## Máquina de estados do loop

O processo é PID 1 no container e vive indefinidamente. Só há um estado terminal por erro — configuração inválida — e é deliberado: com `restart: unless-stopped`, morrer por erro transitório produziria um ciclo de reinícios a martelar a API da Plex. A espera longa de autenticação é uma constante própria de 6 horas, independente de `INTERVAL_MINUTES` apesar de coincidir com o seu valor por omissão.

```mermaid
stateDiagram-v2
    state "Arranque e validação" as Arranque
    state "Configuração inválida" as ConfigInvalida
    state "A executar iteração" as Executar
    state "A dormir INTERVAL_MINUTES" as Dormir
    state "Espera longa de autenticação, 6 horas" as EsperaAuth
    state "Paragem limpa" as Paragem

    [*] --> Arranque
    Arranque --> ConfigInvalida : variável obrigatória em falta, valor não parseável ou biblioteca inexistente
    Arranque --> Paragem : lock já tomado por outra execução, código 0
    Arranque --> Executar : configuração válida e lock adquirido
    ConfigInvalida --> [*] : notificar com kind config e terminar com código 4
    Executar --> Dormir : iteração concluída, resumo escrito e last_success actualizado
    Executar --> Dormir : erro transitório após 3 tentativas, WARNING, playlist intacta
    Executar --> Dormir : iteração parcial ou zero emparelhadas, WARNING, playlist intacta
    Executar --> Dormir : excepção inesperada, ERROR com stack trace
    Executar --> ConfigInvalida : playlist smart, homónimas ou biblioteca inexistente
    Executar --> EsperaAuth : 401, 403 ou suspeita de autenticação, notificar uma única vez
    Dormir --> Executar : intervalo esgotado
    EsperaAuth --> Executar : passadas 6 horas, sem repetir a notificação
    EsperaAuth --> EsperaAuth : sinal de vida periódico, resumo estado espera-auth
    Executar --> Paragem : SIGTERM ou SIGINT, concluir ou abortar a iteração em curso
    Dormir --> Paragem : SIGTERM ou SIGINT durante uma fatia de espera
    EsperaAuth --> Paragem : SIGTERM ou SIGINT durante a espera longa
    Paragem --> [*] : código de saída 0
```

Consequências operacionais:

- **Dormir em fatias curtas é obrigatório.** Sem _handlers_ de sinais, o Python como PID 1 ignora `SIGTERM`; e um `sleep` de 6 horas faria o `docker stop` esperar 10 segundos e depois enviar `SIGKILL`, potencialmente a meio de uma sequência de escritas. A convergência estaria garantida pela iteração seguinte, mas a paragem limpa é barata e evita o problema.
- **`Executar` só transita para `ConfigInvalida` depois de a ligação ao servidor ter tido sucesso.** Servidor inacessível é transitório e nunca deve gerar código 4.

---

## Sequência de uma iteração com alterações

O caminho completo de chamadas quando o conjunto desejado difere do conteúdo da playlist. Mostra as três fases distintas: leitura da conta e da Watchlist no `plex.tv`, leitura por série no servidor, e escrita _in loco_ na playlist.

```mermaid
sequenceDiagram
    participant S as Script
    participant A as Conta Plex
    participant D as Serviço Discover
    participant P as Plex Media Server

    Note over S: Lock adquirido, configuração validada
    S->>A: MyPlexAccount com PLEX_TOKEN
    A-->>S: username resolvido, identidade confirmada
    S->>D: account.watchlist com libtype show
    D-->>S: 31 séries, paginadas pela biblioteca
    S->>A: account.resource com PLEX_SERVER_NAME
    A-->>S: access token do servidor
    S->>P: PlexServer com o URL de ligação
    P-->>S: secções de séries resolvidas

    loop Por cada série da watchlist
        S->>P: library.search por guid e libtype
        P-->>S: candidatos, filtrados por librarySectionID
        S->>P: show.onDeck, show.watched, show.unwatched
        P-->>S: episódios e estado de visualização
        Note over S: Validar a sugestão contra ultimo_visto
    end

    S->>P: obter a playlist por título exacto
    P-->>S: playlist existente, smart false
    Note over S: Diff calculado uma vez sobre items em cache

    alt Conjuntos iguais
        S->>S: log sem alterações, zero escritas
    else Conjuntos diferentes
        S->>P: removeItems dos que sobram
        P-->>S: ok
        S->>P: reload para invalidar a cache
        S->>P: addItems dos que faltam
        P-->>S: ok
        S->>P: reload
    end

    S->>S: linha de resumo em UTC e escrita de last_success
```

Notas de sequência:

- O `reload()` depois de cada mutação não é cosmético: `playlist.items()` é cache e só é invalidada por `reload()`. Sem ele, uma leitura posterior resolve identificadores contra um estado obsoleto e pode produzir um `NotFound` espúrio.
- Com `DRY_RUN=true` o bloco `Conjuntos diferentes` reduz-se às linhas de log `+` e `-`, sem nenhuma das quatro chamadas de escrita.
- A sequência do erro de autenticação não aparece aqui: a primeira resposta 401 interrompe o fluxo logo na segunda mensagem, com ERROR, uma notificação única e a transição para a espera longa de 6 horas — ver a [máquina de estados do loop](#máquina-de-estados-do-loop).
