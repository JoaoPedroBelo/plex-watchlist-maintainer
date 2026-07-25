# Operação

Runbook. O que ler, como ler, e o que fazer quando algo está estranho.

O desenho ajuda: o script é *stateless*, não tem base de dados e qualquer falha de leitura deixa a playlist
como está. Praticamente todos os problemas se resolvem a olhar para os logs e, no pior caso, a reiniciar o
container. Não há estado para reparar.

## Ler os logs

O `docker logs` é a única interface de observabilidade. Não há ficheiros de log, não há volume, não há rotação
para manter.

```bash
docker compose logs -f                              # acompanhar em tempo real
docker compose logs --tail 200                      # as últimas 200 linhas
docker compose logs | grep "resumo:"                # histórico de iterações
docker compose logs | grep -E "WARNING|ERROR"       # só o que precisa de atenção
docker compose logs | grep "^.*ERROR" -A 20         # erro com stack trace
docker compose ps                                   # estado do healthcheck
```

Formato de cada linha, com timestamp em **UTC** (sufixo `Z`, não a hora local do container):

```
2026-07-24T14:03:11Z INFO  [pendentes] resumo: watchlist=31 emparelhadas=28 pendentes=6 playlist=6 +1 -2 duracao=4.2s
```

O tamanho está limitado no compose (`json-file`, `max-size: 10m`, `max-file: 3`), senão os logs cresciam
indefinidamente. São cerca de 30 MB de histórico, o que com uma iteração a cada 6 horas dá muitos meses.

## Interpretar a linha de resumo

É emitida em **todas** as iterações, mesmo quando nada muda — um container silencioso é indistinguível de um
container morto.

### Iteração concluída

```
resumo: watchlist=31 emparelhadas=28 pendentes=6 playlist=6 +1 -2 duracao=4.2s
```

| Campo          | Significado                                                                              |
| -------------- | ---------------------------------------------------------------------------------------- |
| `watchlist`    | Séries lidas da Watchlist                                                                |
| `emparelhadas` | Quantas dessas têm correspondência na biblioteca local, por GUID                          |
| `pendentes`    | **Número de séries que contribuíram com um episódio** — não o total de episódios por ver  |
| `playlist`     | Tamanho do conjunto desejado (normalmente igual a `pendentes`)                            |
| `+N -M`        | Episódios adicionados e removidos nesta iteração                                          |
| `duracao`      | Tempo total da iteração                                                                   |

Leituras normais:

- `watchlist=31 emparelhadas=28` — três séries da Watchlist ainda não estão no servidor. **Normal e esperado**,
  registado em `INFO`, nunca `ERROR`.
- `pendentes=6 playlist=6 +0 -0` seguido de `sem alterações` — o estado convergiu. É o que se deve ver na
  maioria das iterações.
- `+1 -2` — entrou um episódio novo e duas séries foram terminadas ou saíram da Watchlist.

### Iteração não concluída

Mantêm o prefixo `resumo:` de propósito, para o `grep` continuar a funcionar:

```
resumo: estado=falha motivo=servidor-inacessivel tentativas=3 duracao=95.1s
resumo: estado=espera-auth restante=6h
```

Nestes casos a playlist **não foi tocada**. Uma playlist desatualizada é aceitável; uma playlist apagada por um
timeout não é.

Durante a espera longa de autenticação o script emite um sinal de vida por intervalo (sem repetir a
notificação), para não haver 6 horas de silêncio a fazer parecer que o container morreu.

### Alterações efetivas

Cada adição e remoção tem a sua linha, com título e `SxxEyy`:

```
2026-07-24T14:03:10Z INFO  [pendentes] + adicionado: Severance S02E04
2026-07-24T14:03:10Z INFO  [pendentes] - removido: The Bear S03E10
```

Em `DRY_RUN=true` estas linhas aparecem exatamente iguais, mas **nenhuma escrita é executada**. É isto que
torna o modo seco verificável.

## Healthcheck e `/tmp/last_success`

O script escreve o timestamp da última iteração **concluída com sucesso** em `/tmp/last_success`. O healthcheck
é um script Python dentro da imagem que lê `INTERVAL_MINUTES` do ambiente em runtime e falha se esse ficheiro
tiver mais de `3 × INTERVAL_MINUTES`.

Regras exatas:

- Iteração concluída com sucesso → escreve o ficheiro.
- Iteração em `DRY_RUN` → conta como sucesso, escreve o ficheiro.
- Iteração falhada → **não** escreve.
- Espera longa de autenticação → **não** escreve. O container fica `unhealthy` depois de
  `3 × INTERVAL_MINUTES`, o que é o comportamento pretendido: precisa de intervenção humana.
- Ficheiro ausente durante o `start_period` do compose → **não** é `unhealthy`. Com o default de 6 horas a
  primeira iteração pode demorar.

Este ficheiro é efémero e **não é estado de domínio**: se desaparecer, o script funciona exatamente igual — só
o healthcheck fica temporariamente pessimista.

```bash
docker compose ps                                          # healthy / unhealthy / starting
docker compose exec plex-pendentes cat /tmp/last_success   # ver o timestamp
```

## Tabela sintoma → causa → ação

| Sintoma                                                       | Causa provável                                                                                    | Ação                                                                                                                 |
| ------------------------------------------------------------- | ------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| `emparelhadas=0` com `watchlist>0`, e um `WARNING`             | A biblioteca não usa o agente `Plex TV Series`                                                     | Pedir ao admin para confirmar o agente. A playlist **não** é tocada neste caso, de propósito                          |
| `emparelhadas` muito abaixo de `watchlist`                     | `TV_LIBRARY` aponta para a biblioteca errada, ou faltam séries no servidor                         | Correr `LOG_LEVEL=DEBUG DRY_RUN=true`: cada série não emparelhada tem uma linha com o GUID e o motivo                  |
| Playlist vazia mas há séries por ver                           | `INCLUDE_SPECIALS=false` a excluir tudo, ou nenhum não-visto acima do último visto                 | `LOG_LEVEL=DEBUG`: ler o **motivo da exclusão** por série                                                             |
| Playlist não aparece na app                                    | Conjunto desejado vazio → playlist apagada; ou `DRY_RUN=true` esquecido                            | Verificar `DRY_RUN` nos logs de arranque e o `pendentes=` da última linha de resumo                                    |
| `ERROR` de token inválido, notificação, container vivo         | Token de conta expirado ou revogado                                                                | [Regenerar o token](#regenerar-o-token) — é a única manutenção prevista                                              |
| `ERROR` de configuração, container parado, código de saída 4    | Variável em falta ou com valor inválido; `TV_LIBRARY` com um nome inexistente                       | Corrigir o `.env` e `docker compose up -d --force-recreate`. A mensagem identifica a variável                          |
| Container reinicia em ciclo rápido                             | Erro de configuração com `restart: unless-stopped`                                                 | Ler o `ERROR`, corrigir o `.env`. Considerar `restart: on-failure:3` para tornar isto óbvio                            |
| `WARNING` repetido de servidor inacessível                     | Servidor desligado, rede em baixo, ligação via relay a falhar                                      | Nada a fazer: 3 tentativas (5s, 15s, 45s) e tenta na iteração seguinte, com a playlist intacta                        |
| `unhealthy` no `docker compose ps`                             | Nenhuma iteração com sucesso há mais de `3 × INTERVAL_MINUTES`                                     | Ver os logs. Espera de autenticação e falhas consecutivas são as duas causas normais                                  |
| `unhealthy` logo após arrancar                                  | `start_period` curto para o `INTERVAL_MINUTES` configurado                                          | Aumentar o `start_period` no compose acima da duração esperada da primeira iteração                                   |
| `WARNING` de iteração acima de 60 s                             | Ligação via relay, biblioteca grande, ou `LOG_LEVEL=DEBUG` (mais chamadas, por desenho)             | Definir `PLEX_BASEURL` com o IP local do servidor para evitar o relay; voltar a `INFO`                                |
| `ERROR` "playlist é smart"                                      | Existe uma playlist smart com o `PLAYLIST_NAME` configurado                                        | O script não toca nela, de propósito. Renomear a playlist na app ou mudar `PLAYLIST_NAME`                             |
| `ERROR` de playlists homónimas, com `ratingKey` listados        | Existem duas ou mais playlists com o mesmo título                                                  | Resolver à mão na app: apagar ou renomear a que não interessa. O script não escolhe por ti                            |
| `WARNING` antes de se apropriar da playlist                     | A playlist existente tem itens que não são episódios                                               | Confirmar que é mesmo a playlist do script. Se não for, mudar `PLAYLIST_NAME`                                        |
| `WARNING` de série duplicada na biblioteca                      | O mesmo GUID em dois itens ou em duas secções configuradas                                          | O script usa a que tem mais episódios. Pedir ao admin para limpar o duplicado                                        |
| `sem alterações` mas a playlist parece mal ordenada             | A ordem só é aplicada na criação; a reconciliação in loco não a mantém                              | Comportamento esperado. A ordem é cosmética e reordenar violaria "sem alterações → zero escritas"                     |
| Cada iteração escreve, mesmo sem nada mudar                     | Playlists homónimas a alternar, ou uma reordenação indevida                                        | Verificar se existe mais de uma playlist com o título; ler os `+`/`-` para ver o que oscila                            |
| `WARNING` de falha parcial e nenhuma escrita                     | Pelo menos uma série falhou a avaliação após retentativas                                          | Correto e deliberado: a reconciliação aborta para não remover episódios por falta de dados. Converge na iteração seguinte |
| `playlist vazia confirmada na próxima iteração`                  | O conjunto desejado ficou vazio uma vez                                                             | Nada. É a salvaguarda contra apagar a playlist por um glitch. Se a segunda iteração confirmar, apaga                  |
| A série saiu da Watchlist sozinha                                | Foi marcada como vista **manualmente** ao nível da série                                            | Comportamento do Plex, não do script. Voltar a adicionar à Watchlist                                                  |
| O pin da barra lateral deixou de funcionar                       | A playlist foi apagada (zero pendentes) e recriada mais tarde com outro `ratingKey`                  | Inevitável neste caso. Refixar. Fora deste caso o pin sobrevive, porque a reconciliação é in loco                     |
| Nada nos logs há horas, sem `unhealthy`                          | O `INTERVAL_MINUTES` é longo (default 360 = 6 horas)                                                | Normal. Confirmar com `docker compose exec plex-pendentes cat /tmp/last_success`                                      |
| `INFO` "outra execução em curso, a sair"                          | Duas execuções em simultâneo; a segunda não conseguiu o lock                                        | Normal e correto. Sai com código 0, não é erro                                                                        |

## Diagnóstico com DRY_RUN

O modo seco é a primeira ferramenta de qualquer investigação. Calcula tudo, regista exatamente o que faria, e
**não executa nenhuma escrita**.

```bash
# Uma passagem de diagnóstico, sem tocar na playlist a correr
docker compose run --rm -e DRY_RUN=true -e LOG_LEVEL=DEBUG plex-pendentes
```

Ou, no container principal, temporariamente:

```bash
DRY_RUN=true LOG_LEVEL=DEBUG docker compose up
```

O que o `DEBUG` acrescenta, por cada série da Watchlist, uma linha com: título, GUID, método de emparelhamento
usado (`guid` / id externo), `ratingKey` encontrado, total de episódios, nº não vistos, episódio mais alto
visto, episódio escolhido, e o **motivo da exclusão quando não entra**.

O motivo da exclusão é o campo mais importante do `DEBUG`. É o que transforma "a minha série não aparece" numa
linha de log em vez de uma sessão de leitura de código. Motivos possíveis:

| Motivo registado                                       | Significado                                                                       |
| ------------------------------------------------------ | --------------------------------------------------------------------------------- |
| `sem correspondencia na biblioteca`                    | O GUID não existe em nenhuma secção configurada. Normal se a série não está no servidor |
| `sem episodios nao vistos`                             | Tudo visto. A série não entra                                                     |
| `sem episodios pendentes acima do ultimo visto`        | Só há não-vistos com numeração inferior ao último visto — tipicamente uma revisão   |
| `onDeck recuou abaixo do ultimo visto, a usar numeracao` | O servidor sugeriu um episódio antigo e o script descartou-o. É o critério 16 a funcionar |
| `special descartado (INCLUDE_SPECIALS=false)`          | O On Deck era um episódio da temporada 0                                          |
| `fora das seccoes configuradas`                        | O GUID emparelhou, mas noutra biblioteca que não está em `TV_LIBRARY`               |

Em `DEBUG` o número de chamadas à API é **maior por desenho**, e o `DEBUG` também regista o nº de chamadas e a
duração de cada fase. Uma iteração em `DEBUG` demorar mais do que em `INFO` é esperado, não um problema.

Nota de segurança: mesmo em `DEBUG` o logger do `plexapi` **não** sobe acima de `WARNING`, e o filtro de redação
substitui `X-Plex-Token=<valor>` por `X-Plex-Token=***` em tudo. Se aparecer um token nos logs, é um bug grave —
rodar o token e corrigir o filtro.

## Regenerar o token

**É a única manutenção prevista.** Os tokens do Plex não expiram por calendário, mas há relatos de invalidação
periódica no endpoint da Watchlist.

Sintoma: `ERROR` de autenticação, **uma** notificação, o container continua vivo, a playlist intacta, e linhas
`resumo: estado=espera-auth restante=6h`.

```bash
# 1. Confirmar que é mesmo autenticação
docker compose logs | grep -E "ERROR|espera-auth" | tail -20

# 2. Obter um token de conta novo
#    Procedimento em docs/project/setup.md, secção "Obter o token de conta"

# 3. Atualizar o .env
$EDITOR .env

# 4. Recriar o container para ler o novo valor
docker compose up -d --force-recreate

# 5. Confirmar
docker compose logs -f
```

O passo 4 é `--force-recreate` e não `restart` porque as variáveis de ambiente são lidas na criação do
container.

Notas:

- A notificação de autenticação é enviada **uma única vez**, mas a flag vive em memória — logo **reinicia com o
  container**. Um reinício pode gerar uma segunda notificação para o mesmo problema. É uma limitação aceite: a
  alternativa era persistir estado, e este projeto não persiste estado.
- A espera de 6 horas é uma constante do código, independente de `INTERVAL_MINUTES`. Não é preciso mexer no
  intervalo para acelerar a recuperação — recriar o container resolve na hora.
- A flag de "já notifiquei" só é marcada quando o POST do webhook devolve 2xx. Uma falha do webhook é `WARNING`
  e nunca fatal, e não consome a notificação.

## Parar, arrancar, reiniciar

```bash
docker compose stop            # paragem limpa: SIGTERM, o script sai com código 0
docker compose start
docker compose restart
docker compose up -d --force-recreate    # depois de mudar o .env
docker compose down            # parar e remover o container
```

A paragem é limpa por desenho: o script instala handlers para `SIGTERM` e `SIGINT` que levantam uma flag, e
dorme em fatias curtas em vez de um `sleep` de 6 horas. Sem isso, o Python como PID 1 **ignora** o `SIGTERM`
(não há disposições por omissão dos sinais para PID 1), o `docker stop` esperava 10 segundos e depois fazia
`SIGKILL` — potencialmente a meio de uma sequência `addItems` / `removeItems`. O compose também define
`init: true`.

Se ainda assim o container for morto a meio de uma escrita, a playlist pode ficar num estado intermédio. **Não
há nada a reparar:** a reconciliação não é atómica, mas a convergência é garantida pela iteração seguinte, que
recalcula tudo do zero. É exatamente isto que o desenho *stateless* compra.

Sobre o lock: é um `fcntl.flock(LOCK_EX | LOCK_NB)` sobre um descritor mantido aberto durante toda a vida do
processo. O kernel liberta o lock quando o processo morre, seja como for que morra — não há locks órfãos a
bloquear o arranque, nem depois de um `SIGKILL`. Se o lock estiver tomado, a segunda execução regista
`outra execução em curso, a sair` e sai com **código 0**, que não é erro.

## Códigos de saída

| Código | Significado                                                                      |
| ------ | -------------------------------------------------------------------------------- |
| `0`    | Paragem limpa (`SIGTERM` / `SIGINT`), ou saída por lock já tomado                 |
| `4`    | Erro de configuração. Nada vai mudar sem intervenção; o container fica parado     |

Não há outros. Erros transitórios, de autenticação e exceções inesperadas **não** terminam o processo.

## O que este runbook não cobre

Porque não existe:

- Backup e restauro. Não há dados. O conjunto desejado é recalculado do zero em cada iteração.
- Migrações. Não há esquema.
- Limpeza de disco. Só os logs, e esses estão limitados no compose.
- Escalar. Um utilizador, um container, uma playlist.
