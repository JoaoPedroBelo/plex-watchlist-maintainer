# ADR-009: Verificação de Visualização Entre Passagens

## Estado

Aceite

## Contexto

Uma série que o utilizador acaba de ver só sai da watchlist na passagem completa seguinte. Com o
`INTERVAL_MINUTES` no default de 360, isso significa até **seis horas** entre acabar a última
temporada e a série desaparecer da lista. O sintoma é visível e irritante: a watchlist mostra como
pendente aquilo que já foi visto, que é exactamente o problema que este programa existe para
resolver.

A correcção óbvia — baixar `INTERVAL_MINUTES` — é a errada, e vale a pena registar porquê com
números medidos contra um servidor real, e não por intuição:

| Operação                                       | Pedidos HTTP | Duração |
| ---------------------------------------------- | ------------ | ------- |
| Passagem completa, 177 séries em estado         | 289          | 41,3 s  |
| `history(maxresults=1, mindate=...)`            | 1            | 76-95 ms |

A passagem é cara porque cada série custa uma procura por GUID (`library.search`), e o custo cresce
com o estado, não com o que mudou. A 1 minuto de intervalo seriam 289 pedidos e 41 s de trabalho a
cada 60 s, com passagens a sobrepor-se — o `flock` fá-las-ia sair de imediato, e o resultado seria
pior do que o problema.

Foram consideradas três formas de reagir ao evento em vez de o descobrir por varrimento.

**Webhooks do Plex.** Verificado: a conta tem Plex Pass e a *feature* `webhooks` está activa. Mas
quem entrega os webhooks é o PMS, e `account.resources()` diz `owned=False` — o servidor não é do
utilizador. Além da dúvida por confirmar sobre a entrega a utilizadores partilhados, obrigaria o
container a abrir uma porta HTTP e a ficar à escuta, o que contraria a regra "sem portas" e
transforma um cliente num servidor. Rejeitado pelo desenho, não pela dúvida.

**Websocket do PMS** (`PlexServer.startAlertListener`, `server.py:811`). Ligação de saída, sem
portas, notificação instantânea. Exige a dependência `websocket-client`, que o projecto não tem, e
não está verificado que um utilizador não-dono receba notificações de reprodução nesse canal. É a
opção tecnicamente superior e continua em aberto: se a latência de um minuto vier a incomodar, é
por aqui que se resolve, com ADR próprio para a dependência.

**Pergunta barata em alta cadência.** O servidor sabe responder a "isto foi visto?" muito mais
depressa do que a "o que falta ver?". `/status/sessions/history/all` ordenado por `viewedAt:desc` e
limitado a um resultado é a pergunta mais barata que existe, e foi confirmado que responde com o
histórico próprio a um token de utilizador partilhado (todas as entradas com o mesmo `accountID`).

## Decisão

Entre duas passagens completas, o loop pergunta ao servidor a cada `POLL_MINUTES` (default 1) se
alguma coisa foi vista desde a passagem anterior. Se sim, a passagem completa corre de imediato em
vez de esperar o resto do `INTERVAL_MINUTES`.

- **A verificação nunca é o mecanismo principal.** `INTERVAL_MINUTES` continua a disparar passagens
  sozinho. A verificação só antecipa; nada depende dela para estar correcto. Episódios novos e
  séries adicionadas à watchlist continuam a ser descobertos pela passagem agendada, porque não
  produzem entradas no histórico.
- **Qualquer falha degrada para a espera simples.** Se a ligação falhar, regista `WARNING` e espera o
  intervalo inteiro. Se uma verificação falhar, regista `DEBUG` e salta — custa um minuto, não o
  loop. Uma optimização que possa partir o ciclo é pior do que não ter optimização nenhuma.
- **Sem retentativas na verificação.** `with_retries` tem *backoff* de 5/15/45 s: aplicado aqui,
  esticaria um tick de um minuto para 65 s e registaria três avisos por minuto contra um servidor em
  baixo, para acelerar algo que a passagem agendada faz de qualquer forma.
- **A verificação não alimenta a política de erros do [ADR-007](./adr-007-politica-de-erros.md).** Um
  401 aqui não conta para a suspeita de autenticação nem dispara notificação: é a passagem agendada
  que classifica erros, e classifica-os bem.
- **A marca de água avança em todas as passagens**, com ou sem sucesso, e é tirada *antes* da
  passagem começar. Antes, porque uma passagem de 41 s é tempo suficiente para acabar um episódio no
  meio dela e essa visualização tem de contar. Em todas, porque deixá-la para trás após uma falha
  faria a verificação disparar outra vez um minuto depois sobre a mesma visualização, e um servidor
  em falha passaria a ser tentado ao minuto em vez de ao intervalo.
- **A ligação é aberta uma vez por janela de espera e largada no fim**, o que mantém o
  [ADR-002](./adr-002-script-stateless.md): nenhum objecto de domínio atravessa iterações. Só
  atravessa o *timestamp*, que não tem estado que possa ficar preso ao momento do `fetch`.
- **Datas ingénuas em hora local**, porque é isso que o plexapi devolve: `viewedAt` vem de
  `datetime.fromtimestamp()` e comparar com um `datetime` com fuso levanta `TypeError`. Os dois lados
  são convertidos no mesmo processo, portanto a aritmética de épocas é consistente seja qual for o
  fuso do container. É a única excepção deliberada à regra de UTC, que continua a valer para tudo o
  que é registado.

## Consequências

**Positivas:**

- A série sai da watchlist em cerca de um minuto em vez de até seis horas.
- A passagem cara continua a correr só quando há motivo, em vez de por relógio.
- Sem dependências novas, sem portas expostas, sem Plex Pass, sem privilégios de administrador no
  servidor. Nenhuma invariante de domínio é tocada: `run_once()` não muda uma linha.
- Degrada bem: com o servidor em baixo, o comportamento é exactamente o de antes desta decisão.

**Negativas:**

- **Mais pedidos por dia, não menos.** Com `INTERVAL_MINUTES=360` e `POLL_MINUTES=1`: hoje são 4
  passagens, ~1150 pedidos/dia; passa a ~1440 verificações mais as passagens que elas disparam,
  cerca de 3500 pedidos/dia. São ~4 minutos de trabalho do servidor distribuídos por 24 horas, mas é
  o triplo, e quem quiser o contrário sobe o `POLL_MINUTES` (a 5, dá ~2300).
- **Qualquer reprodução dispara uma passagem**, não só as séries da watchlist. Um filme conta.
  Filtrar por biblioteca custaria mais pedidos do que a passagem que evitaria.
- Só reage ao que o servidor regista no histórico. Reprodução noutro servidor, ou marcar como visto
  por outra via que não escreva histórico, continua a depender da passagem agendada.
- Mais uma variável de configuração, e uma cuja interacção com `INTERVAL_MINUTES` é preciso explicar.
- A latência é de ~1 minuto, não instantânea. Se isso não chegar, a resposta é o websocket, não
  baixar mais o `POLL_MINUTES`.
