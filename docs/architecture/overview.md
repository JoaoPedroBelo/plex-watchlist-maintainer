# Plex Pendentes — Visão geral de arquitetura

Visão de arquitetura do script que mantém uma playlist **Pendentes (auto)** no Plex com o próximo episódio por ver de cada série da Watchlist do utilizador.

Documentos irmãos: [`system-diagram.md`](./system-diagram.md) (todos os diagramas), [`../specs/spec-plex-pendentes.md`](../specs/spec-plex-pendentes.md) (especificação funcional) e [`../specs/correcoes-aplicadas.md`](../specs/correcoes-aplicadas.md) (as correções C1–C10 e os achados de auditoria que esta arquitetura já incorpora).

---

## Resumo executivo

O sistema é **um único processo Python num container**, sem base de dados e sem estado de domínio. Lê a Watchlist da conta Plex, emparelha cada série com o item correspondente na biblioteca do servidor, escolhe um episódio por série e faz convergir uma playlist para esse conjunto. Depois dorme e repete.

Três propriedades definem toda a arquitetura:

- **A entrada e a saída são objectos diferentes.** A Watchlist é a entrada e é **somente-leitura**; a playlist é a saída e é a única coisa que o script escreve. Ver [ADR-001](../decisions/adr-001-watchlist-somente-leitura.md).
- **O script é _stateless_.** Cada iteração recalcula o resultado desejado do zero e converge para ele. Não há ficheiro de estado, não há cache de objectos entre iterações. Ver [ADR-002](../decisions/adr-002-script-stateless.md).
- **Nenhuma falha de leitura destrói a saída.** Uma playlist desactualizada é aceitável; uma playlist apagada por um _timeout_ não é. Ver [ADR-007](../decisions/adr-007-politica-de-erros.md).

---

## O problema

O Plex já tem uma vista de "continuar a ver": o **Continue Watching** / **On Deck**, calculado pelo servidor. Não serve este caso por duas razões que se somam:

1. **Janela temporal.** O servidor só considera séries com actividade nas últimas `Weeks to consider for On Deck and Continue Watching` semanas — 16 por omissão. Uma série interrompida há cinco meses desaparece da vista, precisamente o caso que motivou o script. Existe também um limite máximo de séries apresentadas.
2. **O utilizador não é admin do servidor.** As duas definições acima são de servidor, não de conta, e vivem em `Settings > Server > Library`. Sem acesso de administração, não há forma de as ajustar. O Anexo B da spec lista o que se pode pedir ao admin; enquanto isso não acontecer, o comportamento não é controlável pelo utilizador.

Daí a inversão: em vez de depender da janela do servidor, o script usa a **Watchlist** como declaração explícita de "sigo esta série" — um gesto que o utilizador controla na totalidade, sem janela temporal — e materializa o resultado numa playlist, que é por utilizador e não depende de permissões de administração.

O `onDeck()` do servidor continua a ser usado como **sugestão**, porque quando responde está de acordo com o que o utilizador vê na app. Mas é uma sugestão validada, nunca uma autoridade: ver [Escolha do episódio](#escolha-do-episódio).

---

## Separação entrada/saída

```mermaid
flowchart LR
    WL[("Watchlist<br/>entrada")]
    S["Script<br/>main.py"]
    PL[("Playlist Pendentes (auto)<br/>saída")]

    WL ==>|"leitura, nunca escrita"| S
    S ==>|"reconciliação in loco"| PL
```

**Legenda:**

- **Seta espessa (==>)** — caminho principal de dados de cada iteração
- **Cilindro** — recurso que vive do lado da Plex, não do container

A regra é absoluta: **o script nunca escreve na Watchlist.** A razão não é de segurança, é de decidibilidade. Se o script removesse séries da Watchlist, deixaria de ser possível distinguir "o utilizador removeu porque desistiu" de "o script removeu porque não havia nada pendente". Essa ambiguidade não tem solução fiável — só heurísticas com datas e contagens, que falham em casos reais banais: acabar uma série e desistir de outra no mesmo minuto, maratonas interrompidas, episódios adicionados ao servidor com atraso. Separando entrada e saída, o problema desaparece por construção em vez de ser mitigado. Ver [ADR-001](../decisions/adr-001-watchlist-somente-leitura.md).

### Consequência: nada para persistir

Como a intenção do utilizador vive na Watchlist e o resultado vive na playlist, **não há nada que o script precise de recordar entre execuções**. O resultado desejado é uma função pura do estado actual do Plex. Isto elimina, por construção:

- base de dados, migrações e estado corrompido;
- lógica de reconciliação entre "o que eu pensava" e "o que está lá";
- o modo de falha mais desagradável desta classe de ferramentas — divergir silenciosamente e nunca mais convergir.

Duas coisas sobrevivem à iteração, e nenhuma é estado de domínio:

| O que sobrevive | Onde vive | Porque não é estado de domínio |
| --------------- | --------- | ------------------------------ |
| Sessão HTTP (`requests.Session`) | Memória do processo | Reutilizada só por eficiência e para instrumentar a contagem de chamadas |
| Flag "já notifiquei o erro de autenticação" | Memória do processo | Reinicia com o container; a consequência aceita é uma segunda notificação após reinício (C8) |
| `/tmp/last_success` | Filesystem efémero do container | Só serve o `HEALTHCHECK`; se desaparecer, o comportamento é idêntico |

O que **não** é legítimo reter: objectos `Show`, `Episode` ou `Playlist` entre iterações. Os atributos de estado de visualização (`viewCount`, `viewedLeafCount`, `isPlayed`) ficam presos ao momento em que o objecto foi lido; uma cache desses objectos faz a playlist deixar de reagir a episódios vistos, com um sintoma indistinguível de "o Plex não actualizou". Cada iteração refaz a autenticação, a leitura da watchlist, a resolução das secções e a leitura da playlist. Ver [ADR-002](../decisions/adr-002-script-stateless.md).

---

## Componentes

| Componente | Onde corre | Responsabilidade | Fragilidade |
| ---------- | ---------- | ---------------- | ----------- |
| **Conta Plex** (`plex.tv`) | Infra-estrutura da Plex | Autenticar o token, resolver a lista de servidores e o _access token_ de cada um | API de conta, estável |
| **Serviço Discover** | Infra-estrutura da Plex | Servir a Watchlist (`account.watchlist(libtype="show")`) | **Único ponto frágil: não é API pública documentada** |
| **Plex Media Server** | Servidor do admin | Bibliotecas de séries, estado de visualização por utilizador, playlists | API documentada e estável |
| **Container `plex-pendentes`** | Máquina do utilizador | Loop, emparelhamento, escolha do episódio, reconciliação, logs | Código próprio; um único `main.py` |
| **Webhook de notificação** | Home Assistant do utilizador | Receber POST em erro de autenticação e de configuração | Opcional; falha nunca é fatal |

Dentro do container há cinco responsabilidades distintas, todas no mesmo ficheiro:

- **Arranque** — validar configuração (falhar rápido e visivelmente), adquirir o lock exclusivo, registar os valores efectivamente em uso e instalar os _handlers_ de sinais.
- **Loop** — executar uma iteração, dormir `INTERVAL_MINUTES` em fatias curtas, repetir. Ver [ADR-006](../decisions/adr-006-loop-no-entrypoint.md).
- **Emparelhador** — traduzir a identidade global do Discover (`plex://show/...`) no `ratingKey` local do servidor, por consulta de GUID e filtro por `librarySectionID`. Ver [ADR-004](../decisions/adr-004-emparelhamento-por-guid.md).
- **Selector de episódio** — decidir qual é o "próximo" episódio de cada série. Ver [ADR-005](../decisions/adr-005-escolha-do-episodio.md).
- **Reconciliador** — fazer a playlist convergir para o conjunto desejado, sempre _in loco_. Ver [ADR-003](../decisions/adr-003-reconciliacao-in-loco.md).

---

## Ciclo de vida de uma iteração

O algoritmo completo, passo a passo e com todos os pontos de decisão, está em [`system-diagram.md`](./system-diagram.md#algoritmo-de-uma-iteração). Em prosa:

1. **Autenticar e validar identidade.** `MyPlexAccount(token=...)` tem de resolver `username`; se não resolver, é erro de **configuração** (o token errado é o erro de configuração mais provável deste projecto), não erro transitório.
2. **Ler a Watchlist.** `account.watchlist(libtype="show")`, sem `maxresults` — a biblioteca pagina sozinha e `maxresults` é a única forma de truncar por acidente. Três tentativas com _backoff_ 5s/15s/45s, como qualquer outra leitura idempotente.
3. **Ligar ao servidor.** `account.resource(PLEX_SERVER_NAME)` resolve o _access token_ daquele servidor; `PLEX_BASEURL`, quando definido, é apenas um **override do URL de ligação** (para evitar o relay), não um substituto do nome do servidor.
4. **Resolver as secções.** `TV_LIBRARY` aceita lista separada por vírgulas (quem tem anime numa biblioteca separada precisa disto); sem ela, autodetectar todas as secções de tipo `show`. Um nome inexistente na lista é erro de configuração — é um _typo_ do utilizador e tem de ser visível.
5. **Por cada série:** emparelhar, verificar se há episódios por ver, escolher um. Séries que não emparelham são normais (ainda não estão no servidor) e registam-se em INFO, nunca em ERROR.
6. **Ordenar** o conjunto desejado por `ORDER` — relevante apenas na criação da playlist, porque a reconciliação incremental não mantém ordem.
7. **Reconciliar** a playlist numa cadeia de ramos mutuamente exclusivos: obter a existente; se o conjunto desejado é vazio, apagar (com as salvaguardas abaixo) ou não fazer nada; se não existe playlist, criar; se os conjuntos coincidem, registar `sem alterações` e **zero escritas**; caso contrário, mutar _in loco_.
8. **Registar o resumo** e escrever `/tmp/last_success`.

### Invariantes do ciclo

- **`sem alterações` implica zero escritas.** É o que torna o script observável: se os logs mostram escritas todos os dias sem o conteúdo mudar, há um bug. Por isso a reordenação com `moveItem` está fora de âmbito na v1 — reordenar incondicionalmente violaria esta invariante.
- **A reconciliação nunca deixa a playlist transitoriamente vazia.** O diff é calculado uma vez sobre `playlist.items()` (que é cache e só se invalida com `reload()`); no caso normal remove-se primeiro e adiciona-se depois, com `reload()` após cada mutação; no caso de **substituição total** (todos os itens actuais saem e entram outros) adiciona-se primeiro, porque não está confirmado que o servidor tolere uma playlist com zero itens.
- **A reconciliação não é atómica, e não precisa de ser.** Matar o container a meio de uma sequência de escritas deixa a playlist num estado intermédio válido; a iteração seguinte converge. É exactamente isto que o critério de aceitação 17 valida.
- **Nunca apagar e recriar.** Recriar atribui um novo `ratingKey`; um pin do utilizador na barra lateral aponta para o objecto antigo e quebraria a cada alteração de conteúdo. Ver [ADR-003](../decisions/adr-003-reconciliacao-in-loco.md).

---

## Escolha do episódio

É a única regra de negócio não trivial do sistema, e a que mais se prestou a erro na spec original. O detalhe canónico está em [ADR-005](../decisions/adr-005-escolha-do-episodio.md) e o diagrama em [`system-diagram.md`](./system-diagram.md#regra-de-escolha-do-episódio); o essencial arquitectural é:

- O **último visto por numeração** — `max((temporada, episódio))` sobre os episódios com `viewCount > 0` — é calculado **sempre**, não só no fallback.
- `show.onDeck()` é uma **sugestão validada**: descarta-se se for um _special_ da temporada 0 com `INCLUDE_SPECIALS=false`, e descarta-se se a sua numeração não for **estritamente maior** que o último visto. O On Deck do servidor recua quando se revê um episódio antigo; sem esta validação, rever um episódio da temporada 1 numa série vista até à 5 fazia a playlist apontar para a temporada 1.
- Descartada a sugestão, escolhe-se o **primeiro não visto acima do último visto**, sobre a lista ordenada explicitamente por `(temporada, episódio)` — o `plexapi` não ordena `unwatched()`.
- Se não existir nenhum não visto acima do último visto, **a série não entra na playlist** e o motivo vai para DEBUG. O campo "motivo da exclusão" é o mais importante do nível DEBUG: sem ele, "a minha série não aparece" obriga a ler código.

A regra de numeração tem **precedência declarada** sobre a preferência estilística de delegar tudo ao servidor, e sobre o tratamento de episódios deixados a meio: um episódio a meio conta como pendente e é o escolhido **desde que** a sua numeração esteja acima do último visto; um episódio a meio abaixo do máximo visto é ignorado, com o motivo em DEBUG.

---

## Limites de confiança

```mermaid
flowchart LR
    subgraph confiavel [" Documentado e estável "]
        A["Plex Media Server<br/>biblioteca, playlists"]
    end

    subgraph fragil [" Não documentado "]
        B["Serviço Discover<br/>Watchlist"]
    end

    subgraph proprio [" Código próprio "]
        C["main.py"]
    end

    C -->|"leitura e escrita"| A
    C -.->|"apenas leitura"| B
```

- **Leitura da biblioteca e escrita de playlists** passam pela API documentada do Plex Media Server. É onde o script escreve, e é o lado estável — a combinação certa.
- **A Watchlist passa pelo Discover, que não é API pública.** É o único ponto frágil, e a mitigação é estrutural em vez de defensiva: aquele caminho é **só leitura**, e a falha está tratada (playlist intacta). Se a Plex mudar o endpoint, o script pára de actualizar e avisa; não corrompe nada.
- **A playlist vive no servidor do admin, não na conta.** As playlists no Plex são por utilizador (ao contrário das collections, que são por servidor), mas são guardadas no servidor. Consequência a ter presente: **se o acesso ao servidor terminar, a playlist vai com ele.** As _lists_ de conta anunciadas pela Plex em Abril de 2026 seriam um destino melhor — vivem na conta — e a única alteração necessária seria o destino de escrita do passo 7. Enquanto não estiver confirmado que existem na app do utilizador e têm API acessível, o destino é a playlist. Ver [ADR-008](../decisions/adr-008-destino-playlist-vs-lists.md).
- **O token é um segredo com validade prática de meses.** Não expira por calendário, mas há relatos de invalidação periódica neste endpoint. É por isso que a falha de autenticação é tratada como **estado normal a notificar**, e não como bug. O token nunca é registado: o `plexapi` constrói URLs com `?X-Plex-Token=...`, logo o logger do `plexapi` fica em WARNING mesmo com `LOG_LEVEL=DEBUG`, e um filtro substitui qualquer ocorrência do parâmetro por `***` em tudo o que passe pelo logging, incluindo mensagens de excepção. No arranque regista-se apenas `token: presente (N caracteres)`.
- **Concorrência.** O desenho de loop único torna a concorrência improvável, mas uma execução manual pode coincidir com o container. O lock é `fcntl.flock(LOCK_EX | LOCK_NB)` sobre um descritor mantido aberto durante toda a vida do processo — o kernel liberta-o quando o processo morre, seja como for que morra. Nunca por existência de ficheiro nem PID file: num container reiniciado o `/tmp` persiste e um lock órfão bloquearia o script para sempre. Lock tomado significa `INFO` e código de saída **0**, não erro.

---

## Modos de falha

A regra transversal: **qualquer falha de leitura deixa a playlist como está.** A tabela é o contrato completo — ver [ADR-007](../decisions/adr-007-politica-de-erros.md) e o diagrama de estados em [`system-diagram.md`](./system-diagram.md#máquina-de-estados-do-loop).

| Modo de falha | Detecção | Efeito na playlist | Efeito no processo | Notifica? |
| ------------- | -------- | ------------------ | ------------------ | --------- |
| Rede, _timeout_, 5xx | 3 tentativas com _backoff_ 5s/15s/45s em cada leitura idempotente | Intacta | WARNING, dorme o intervalo normal | Nunca |
| Leitura da Watchlist falha | Mesma política de 3 tentativas | Intacta | WARNING, `resumo: estado=falha` | Nunca |
| **Falha parcial** — a avaliação de uma ou mais séries levanta excepção | Contador de erros por série | Intacta — reconciliação abortada | WARNING de iteração parcial | Nunca |
| **Zero emparelhadas com Watchlist não vazia** | Comparação de contagens | Intacta — sinal de agente de metadados errado, não de "nada pendente" | WARNING explícito a apontar para o agente `Plex TV Series` | Nunca |
| Autenticação (401/403, `Unauthorized`) | `except Unauthorized` **antes** de `except BadRequest` (é subclasse) | Intacta | ERROR, espera longa de 6h, processo vivo | Uma vez, `kind="auth"` |
| Suspeita de autenticação (o Discover pode não devolver 401) | N iterações consecutivas com watchlist vazia ou falhada e servidor acessível; revalidação com `account.username` | Intacta | ERROR, espera longa de 6h | Uma vez, `kind="auth-suspeita"` |
| Playlist é _smart_ ou existem homónimas | `playlist.smart`; contagem de playlists com o título | Intacta — não se toca em nenhuma | ERROR | Uma vez, `kind="config"` |
| Configuração inválida (variável em falta, valor não parseável, biblioteca inexistente) | Validação no arranque, depois de a ligação ao servidor ter sucesso | Intacta | ERROR, **termina com código 4** | Sim, `kind="config"` |
| Excepção inesperada | `except Exception` no topo do loop | Intacta | ERROR com _stack trace_, dorme o intervalo normal | Nunca |
| `SIGTERM` / `SIGINT` | _Handlers_ explícitos; o processo é PID 1 e sem _handler_ ignoraria o sinal | Estado intermédio válido; converge na iteração seguinte | Termina ou aborta a iteração e sai com código 0 | Nunca |

Notas de desenho que se lêem mal na tabela:

- **O loop só termina por erro de configuração.** Com `restart: unless-stopped`, terminar em erro transitório produziria um ciclo de reinícios a inundar os logs e a martelar a API da Plex. Um token inválido faz o container **esperar**, não morrer.
- **A espera de autenticação é uma constante própria** (6 horas), deliberadamente independente de `INTERVAL_MINUTES` apesar de coincidir com o seu valor por omissão (360 minutos). Alterar o intervalo não deve alterar a política de autenticação.
- **Apagar a playlist é a única operação irreversível** (quebra o pin). Só acontece quando a leitura da Watchlist teve sucesso **e** a Watchlist está genuinamente vazia, **ou** há séries emparelhadas e nenhuma tem pendentes — nunca por uma leitura vazia que pode ser uma falha silenciosa. É ainda exigida a confirmação em duas iterações consecutivas, registando na primeira que a playlist vazia será confirmada na iteração seguinte.
- **A notificação nunca bloqueia o loop.** POST com _timeout_ curto, no máximo duas tentativas, falha em WARNING e nunca fatal. A flag "já notifiquei" só é marcada quando o POST devolve 2xx — marcá-la ao tentar faria o utilizador perder a única notificação que existe.

---

## Observabilidade

O `docker logs` é a interface: só stdout, uma linha por evento (excepto _stack traces_), sem ficheiros nem rotação para manter. Os _timestamps_ são em **UTC** — o formato da spec termina em `Z` e a hora local do container não serviria.

Duas linhas são o contrato greppável, ambas com o prefixo `resumo:` para que um único `grep` cubra meses de histórico:

```
resumo: watchlist=31 emparelhadas=28 pendentes=6 playlist=6 +1 -2 duracao=4.2s
resumo: estado=falha motivo=servidor-inacessivel tentativas=3 duracao=95.1s
```

Detalhes com consequência arquitectural:

- **`pendentes` é o número de séries que contribuíram com um episódio**, não o número de episódios não vistos. O termo está sobrecarregado na spec original; nos logs vale sempre este significado, senão a comparabilidade histórica desaparece.
- **Uma iteração que não conclui também produz linha de resumo.** Um container silencioso é indistinguível de um container morto. Durante a espera longa de autenticação emite-se um sinal de vida periódico (`resumo: estado=espera-auth restante=6h`) sem repetir a notificação.
- **`/tmp/last_success` só é escrito por iterações concluídas com sucesso.** `DRY_RUN` conta como sucesso; iteração falhada e espera de autenticação não escrevem. O `HEALTHCHECK` é um script Python dentro da imagem, porque tem de ler `INTERVAL_MINUTES` em _runtime_ — a instrução `HEALTHCHECK` do Dockerfile é estática e não pode interpolar uma variável de ambiente. O `start_period` do compose cobre a primeira iteração: ficheiro ausente durante esse período não é `unhealthy`.
- **A contagem de chamadas à API é instrumentação própria**, por _hook_ na `requests.Session` — o `plexapi` não expõe contador, e subir o logger dele está proibido por causa do token no URL. Em DEBUG o número de chamadas é maior por desenho.

---

## O que este sistema não faz

Fora de âmbito por decisão, não por falta de tempo: escrever na Watchlist; guardar estado de domínio entre execuções; marcar conteúdo como visto ou alterar classificações; apagar ficheiros de media; gerir outros utilizadores; interface web; integração com Sonarr ou Trakt; reordenação com `moveItem`; e **qualquer heurística que tente inferir intenção do utilizador**. A última é a mais importante: é precisamente a categoria de código que esta arquitectura existe para não ter.

---

## Decisões relacionadas

| ADR | Assunto |
| --- | ------- |
| [ADR-001](../decisions/adr-001-watchlist-somente-leitura.md) | Watchlist como entrada somente-leitura |
| [ADR-002](../decisions/adr-002-script-stateless.md) | Script sem estado persistente |
| [ADR-003](../decisions/adr-003-reconciliacao-in-loco.md) | Reconciliação _in loco_ da playlist |
| [ADR-004](../decisions/adr-004-emparelhamento-por-guid.md) | Emparelhamento por GUID com filtro por secção |
| [ADR-005](../decisions/adr-005-escolha-do-episodio.md) | Regra de escolha do próximo episódio |
| [ADR-006](../decisions/adr-006-loop-no-entrypoint.md) | Loop no entrypoint em vez de cron |
| [ADR-007](../decisions/adr-007-politica-de-erros.md) | Política de erros e esperas |
| [ADR-008](../decisions/adr-008-destino-playlist-vs-lists.md) | Playlist como destino de escrita |
