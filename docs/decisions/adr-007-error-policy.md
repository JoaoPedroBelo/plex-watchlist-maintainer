# ADR-007: Política de Erros por Tipo Dentro do Loop

## Estado

Aceite

## Contexto

O script é um loop persistente com `restart: unless-stopped` ([ADR-006](./adr-006-loop-in-the-entrypoint.md)).
Nessa configuração, a forma como se trata um erro tem consequências desproporcionadas: terminar o
processo em erro provoca um ciclo de reinícios. Com um token inválido, isso significa reiniciar de
segundos a segundos indefinidamente, a inundar os logs e a martelar a API da Plex — um comportamento
hostil para o serviço da Plex e inútil para o utilizador, porque nada vai mudar sem intervenção
humana.

Ao mesmo tempo, há erros em que **é** correcto terminar: se falta o `PLEX_TOKEN`, o container deve
ficar visivelmente parado, e não a fingir que trabalha.

As alternativas consideradas foram:

- **Deixar qualquer excepção propagar e confiar no `restart` do Docker**: rejeitada. É o
  anti-padrão descrito acima. Um corte de rede às três da manhã transforma-se em milhares de linhas
  de log e milhares de pedidos falhados.
- **Nunca terminar o processo, tratando tudo como transitório**: rejeitada. Um erro de configuração
  ficaria invisível: `docker ps` mostraria `up`, o utilizador assumiria que está a funcionar, e a
  playlist nunca actualizaria. É a falha silenciosa que a spec combate em §10.
- **Notificar todos os erros**: rejeitada. No primeiro corte de rede nocturno o utilizador desliga as
  notificações e perde as que importam. A fadiga de alertas destrói o valor do canal.
- **Classificar os erros por tipo, com um comportamento definido por classe**: escolhida.

## Decisão

Cada erro é classificado numa de quatro classes, com comportamento fixo. Regra geral: **o loop só
termina por erro de configuração**; tudo o resto é registado e tentado de novo.

- **Transitório** (rede, `timeout`, 5xx): **3 tentativas** com espera de 5 s, 15 s e 45 s, WARNING com
  o número da tentativa, depois desistir da iteração, dormir o intervalo normal e tentar na seguinte.
  **Nunca notificar.** A política de tentativas aplica-se a **todas** as leituras idempotentes —
  incluindo a leitura da Watchlist, a procura por GUID e `onDeck`/`watched`/`unwatched`. A spec
  original dava 3 tentativas à ligação ao servidor (API documentada e estável) e nenhuma à leitura da
  Watchlist, que ela própria identifica como o único ponto frágil. **Nunca aplicar tentativas a
  escritas** (`addItems`, `removeItems`, `delete`) sem antes reler o estado, para não duplicar
  efeitos.
- **Autenticação (401/403)**: log ERROR, **notificar uma única vez**, dormir
  `AUTH_BACKOFF_SECONDS = 6 * 60 * 60` e voltar a tentar. Não terminar o processo. A ordem dos
  `except` é crítica: `Unauthorized` é subclasse de `BadRequest` (e `TwoFactorRequired` é subclasse de
  `Unauthorized`), logo apanhar `BadRequest` primeiro engole silenciosamente os erros de autenticação
  e destrói esta política. `NotFound` **não** desce de `BadRequest` e precisa de cláusula própria.
  Como não está verificado se o *Discover* devolve 401 com token inválido, há **detecção defensiva de
  segundo nível**: N iterações consecutivas (3) em que a leitura da Watchlist falha ou devolve vazio
  com o servidor acessível são reclassificadas como suspeita de autenticação (`kind="auth-suspeita"`),
  e a classificação é confirmada por uma chamada leve ao `plex.tv` (`account.ping()`, que faz um
  pedido real; `account.username` é um atributo já lido na construção e não valida nada), que dá um
  sinal inequívoco.
- **Configuração inválida**: log ERROR, notificar com `kind="config"` identificando a variável, e
  **terminar com código 4**. Aqui terminar é correcto: nada vai mudar sem intervenção. Entram nesta
  classe `PLEX_TOKEN` em falta; `PLEX_SERVER_NAME` em falta, ou que não resolve para um recurso da
  conta (é obrigatório **sempre**, mesmo com `PLEX_BASEURL` — ver §7 da spec: `PLEX_BASEURL` é um
  *override* do URL, não um substituto da identidade do servidor, porque o access token de um servidor
  **partilhado** continua a ser resolvido por `account.resource(nome)`); um nome
  de `TV_LIBRARY` inexistente; zero secções de tipo `show` na autodetecção; `ORDER` fora de
  `{airdate, title}`; `LOG_LEVEL` fora do conjunto do `logging`; `INTERVAL_MINUTES` não inteiro ou
  menor que 1; um booleano com valor não reconhecido; a playlist de destino ser **smart**; e existir
  **mais do que uma** playlist com o título exacto de `PLAYLIST_NAME`. Erros de configuração só são
  classificados como tal **depois** de a ligação ao servidor ter tido sucesso — servidor inacessível é
  transitório e nunca gera código 4.
- **Excepção inesperada**: log ERROR com *stack trace*, dormir o intervalo normal, continuar. O loop
  nunca deve morrer por um bug numa série.

Duas regras transversais completam a política, porque "continuar apesar do erro" é perigoso quando a
saída é calculada por diferença de conjuntos:

- **Falha parcial não remove nada.** Se a avaliação de pelo menos uma série da Watchlist falhar por
  excepção após as tentativas, a reconciliação é **abortada**: log WARNING e a playlist fica intacta.
  Sem isto, um `timeout` numa série faria essa série desaparecer de `episodios_desejados` e o passo de
  comparação **removeria** o seu episódio da playlist — uma falha de leitura a destruir saída, o
  oposto exacto do princípio transversal de §6.
- **Leitura vazia não apaga a playlist.** Apagar é a única operação irreversível (quebra o pin). Só se
  apaga quando a leitura da Watchlist foi bem-sucedida **e** (a Watchlist está genuinamente vazia
  **ou** há emparelhadas e nenhuma tem pendentes). Se a Watchlist não está vazia e o número de
  emparelhadas é zero, WARNING e **não tocar na playlist**. Exige-se ainda **duas iterações
  consecutivas** com conjunto desejado vazio antes de apagar, registando na primeira
  `playlist vazia confirmada na proxima iteracao`: o custo é um intervalo de atraso, o benefício é não
  perder o pin por um `glitch`.

Notas operacionais que fazem parte da decisão:

- A espera de 6 horas após 401 é uma **constante própria** (`AUTH_BACKOFF_SECONDS`), independente de
  `INTERVAL_MINUTES`. Coincidem por acaso no valor por omissão (360 minutos) e não devem ser
  confundidas na implementação: mudar o intervalo não deve mudar a espera de autenticação.
- A flag "já notifiquei" vive **em memória**, logo reinicia com o container: um reinício pode gerar uma
  segunda notificação do mesmo problema. É uma limitação aceite, consequência directa de
  [ADR-002](./adr-002-stateless-script.md); persistir a flag exigiria estado de domínio.
- O webhook é ele próprio uma chamada de rede: `timeout` curto (5 s de ligação e de leitura), no
  máximo 2 tentativas, falha registada em WARNING e **nunca fatal**. A flag de "notificado" só é
  marcada quando o POST devolve 2xx — se fosse marcada ao tentar, uma falha do Home Assistant faria o
  utilizador nunca receber a única notificação que existe.
- Os *booleanos* de ambiente aceitam `{true,1,yes,on}` / `{false,0,no,off}` sem sensibilidade a
  maiúsculas; qualquer outro valor é erro de configuração. A leitura ingénua
  (`bool(os.getenv("DRY_RUN", "false"))`) devolve `True` para a *string* `"false"` e activaria o
  `DRY_RUN` por omissão, com o script a nunca escrever e sem erro visível.
- No arranque registam-se os valores efectivamente em uso, e o token aparece apenas como
  `token: presente (N caracteres)`.

## Consequências

**Positivas:**

- O container mantém-se vivo em todos os erros recuperáveis e para visivelmente nos que exigem
  intervenção — a distinção que os critérios de aceitação 13 e 14 validam.
- Nunca há ciclos de reinício: a espera longa de autenticação substitui milhares de tentativas por uma
  a cada 6 horas.
- As notificações são raras por desenho (só autenticação e configuração), logo continuam a ser lidas.
- A playlist nunca é destruída por uma falha de leitura, parcial ou total. É a invariante mais
  importante do sistema e passa a ter regras explícitas, não implícitas.
- A detecção defensiva de autenticação cobre o pressuposto não verificado sobre o código de erro do
  *Discover* sem depender dele.

**Negativas:**

- A classificação é a parte mais complexa do script, e é lógica que só se exercita em cenários de
  falha — logo é a mais fácil de ter bugs não detectados. Exige testes com *stubs* que simulem cada
  classe.
- Um erro de configuração introduzido **depois** do arranque (o admin renomeia uma biblioteca) mata o
  container com código 4, e o utilizador só percebe pelo `docker ps`. É deliberado (é um erro de
  escrita do utilizador ou uma mudança que exige atenção), mas significa que uma acção de terceiros
  pode parar o serviço.
- Falhas transitórias persistentes são silenciosas por desenho: sem notificação, a única pista é a
  linha `resumo: estado=falha ...` nos logs.
- A regra das duas iterações antes de apagar atrasa um intervalo (por omissão 6 horas) a limpeza
  legítima da playlist quando o utilizador acaba tudo.
- O comportamento "abortar a reconciliação se uma série falhar" pode congelar a playlist por causa de
  uma única série problemática, até que essa série volte a ser legível.
