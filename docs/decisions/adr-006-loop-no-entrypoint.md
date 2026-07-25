# ADR-006: Loop no Entrypoint em Vez de Cron

## Estado

Aceite

## Contexto

O script tem de correr periodicamente — por omissão a cada 6 horas (`INTERVAL_MINUTES=360`). Há
várias formas de agendar isso num sistema com Docker, e a escolha determina quantas peças existem
para falhar e onde vão os logs.

As alternativas consideradas foram:

- **`cron` dentro do container**: rejeitada. Obriga a um segundo processo (`crond`) e normalmente a
  um supervisor para o manter vivo, o que é exactamente a complexidade que uma imagem `slim` deveria
  evitar. O `cron` não herda o ambiente do container, pelo que as variáveis de ambiente têm de ser
  reexportadas para um ficheiro; o stdout de uma tarefa `cron` não é o stdout do PID 1, pelo que
  `docker logs` deixa de ser a interface de observabilidade (spec §10 exige que seja); e a
  granularidade de minutos não se casa bem com um intervalo configurável por variável de ambiente.
- **`systemd` timer no host**: rejeitada. O container deixaria de ser a unidade de *deployment*:
  passaria a haver ficheiros de unidade fora do repositório, com dependência da distribuição do host
  e sem `docker compose` a descrever o sistema todo. Também não é aplicável dentro do container.
- **`cron` do host a invocar `docker run`**: rejeitada. Cada execução cria e destrói um container, o
  que multiplica o custo de arranque, dispersa os logs por containers efémeros e perde
  `restart: unless-stopped` como mecanismo de resiliência. Obrigaria ainda a passar segredos na linha
  de comando ou a manter um `--env-file` fora do compose.
- **Loop no próprio processo do entrypoint**: escolhida. Menos peças, menos a falhar.

O loop persistente tem, no entanto, duas consequências que a spec original não tratava. A primeira é
que `restart: unless-stopped` transforma qualquer terminação em erro num **ciclo de reinícios**: com
um token inválido, o container reiniciaria de segundos a segundos, a inundar os logs e a martelar a
API da Plex. Isso obriga a uma política de erros explícita, registada em
[ADR-007](./adr-007-politica-de-erros.md). A segunda é que, como PID 1 num container, o Python não
aplica as disposições por omissão dos sinais: sem *handler* explícito, **SIGTERM é ignorado**. Com o
processo a dormir 6 horas, `docker stop` espera 10 segundos e faz SIGKILL — potencialmente a meio de
uma sequência `addItems`/`removeItems`.

## Decisão

O script é um **loop no próprio processo do entrypoint**: executa uma iteração, dorme
`INTERVAL_MINUTES`, repete. Sem `cron`, sem supervisor, sem agendador externo.

- No `docker compose`: `restart: unless-stopped`, `init: true`, e `logging` com driver `json-file` e
  opções `max-size: "10m"` / `max-file: "3"` — sem limite, os logs de um processo que nunca termina
  crescem indefinidamente.
- **Sinais tratados explicitamente**: *handlers* para SIGTERM e SIGINT que levantam uma flag de
  paragem. O sono é feito em **fatias curtas** (por exemplo `threading.Event().wait()` ou blocos de
  5–30 s a verificar a flag), nunca com um `time.sleep()` de 6 horas. Ao receber o sinal, o processo
  conclui ou aborta a iteração em curso e sai com código 0. `docker stop` passa a desligar de forma
  limpa em vez de matar a meio.
- **Exclusão mútua por `fcntl.flock(LOCK_EX | LOCK_NB)`** sobre um descritor mantido aberto durante
  toda a vida do processo. Nunca por existência de ficheiro nem por *PID file*: `/tmp` sobrevive a um
  reinício do container (`restart: unless-stopped` não recria o filesystem) e um *lock* órfão
  bloquearia o script para sempre — um estado escondido, precisamente o que o critério de aceitação
  17 existe para apanhar. Com `flock`, o kernel liberta o *lock* quando o processo morre, seja como
  for que morra. Se o *lock* estiver tomado: log INFO `outra execucao em curso, a sair` e código de
  saída **0**.
- **Sinal de vida obrigatório**: a linha `resumo:` é registada em **todas** as iterações, mesmo
  quando nada muda — um container silencioso é indistinguível de um container morto. Iterações não
  concluídas registam a variante `resumo: estado=falha ...` e a espera longa de autenticação emite
  uma linha `resumo: estado=espera-auth ...` por intervalo, para que o `grep resumo:` continue a
  funcionar durante as 6 horas de espera.
- **Healthcheck como script Python dentro da imagem**, não como expressão na instrução
  `HEALTHCHECK`: a instrução é estática na imagem e `INTERVAL_MINUTES` é uma variável de *runtime*. O
  script lê `os.environ["INTERVAL_MINUTES"]` e compara com `/tmp/last_success`. Só iterações
  concluídas com sucesso escrevem esse ficheiro (`DRY_RUN` conta como sucesso; iteração falhada e
  espera de autenticação não escrevem), e a ausência do ficheiro durante o `start_period` do compose
  não é `unhealthy`.
- Um único ficheiro `main.py`, sem estrutura de pacote — coerente com o número de peças que esta
  decisão procura minimizar.

## Consequências

**Positivas:**

- Uma peça só: um processo, um `PID 1`, um stdout. `docker logs -f` é toda a observabilidade
  necessária.
- O intervalo é uma variável de ambiente lida pelo próprio processo, sem tradução para sintaxe de
  `cron` e sem reexportar o ambiente.
- O custo de arranque (autenticação, ligação, sessão HTTP) paga-se uma vez, não a cada execução.
- `restart: unless-stopped` cobre falhas do host e reinícios do Docker sem agendador externo.
- Com `flock` e *handlers* de sinal, o desligar é limpo e não há estado escondido a bloquear
  arranques futuros.

**Negativas:**

- Um processo de vida longa acumula os problemas dos processos de vida longa: fugas de memória,
  sessões HTTP obsoletas, objectos com estado preso ao momento do `fetch`. É por isso que
  [ADR-002](./adr-002-script-stateless.md) obriga a refazer todas as leituras em cada iteração.
- O agendamento é por **intervalo desde o fim da iteração anterior**, não por hora fixa. As execuções
  vão derivando ao longo dos dias, e não há forma de dizer "todos os dias às 7h" sem código
  adicional.
- Alterar `INTERVAL_MINUTES` exige recriar o container; não há recarregamento de configuração.
- O loop persistente é o que torna obrigatória a política de erros de
  [ADR-007](./adr-007-politica-de-erros.md): sem ela, `restart: unless-stopped` converte qualquer
  erro num ciclo de reinícios.
- O sono em fatias e os *handlers* de sinal são complexidade que o `cron` daria de graça.
