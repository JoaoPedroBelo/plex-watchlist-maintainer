<p align="center">
  <h1 align="center">Plex Pendentes</h1>
  <p align="center">
    Mantém no Plex uma playlist com <strong>o próximo episódio por ver de cada série que sigo</strong>.
    <br />
    Sem base de dados · Sem estado persistente · O único gesto é a Watchlist
  </p>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/python--plexapi-4.18.2-E5A00D?style=for-the-badge&logo=plex&logoColor=black" alt="python-plexapi 4.18.2" />
  <img src="https://img.shields.io/badge/Docker-compose-2496ED?style=for-the-badge&logo=docker&logoColor=white" alt="Docker Compose" />
  <img src="https://img.shields.io/badge/Estado-implementado%20%C2%B7%20sem%20valida%C3%A7%C3%A3o%20real-orange?style=for-the-badge" alt="Estado" />
  <img src="https://img.shields.io/badge/Uso-pessoal-lightgrey?style=for-the-badge" alt="Uso pessoal" />
</p>

---

Este projeto resolve um problema muito concreto: acompanhar séries num servidor Plex **de outra pessoa**, sem
poder mexer nas settings desse servidor. O `Continue Watching` nativo esquece séries antigas; a Watchlist
não distingue "tenho episódios por ver" de "quero ver isto um dia". O script cruza as duas coisas e escreve
o resultado numa playlist normal, que aparece na app como qualquer outra.

Destinatário: uma pessoa, o dono desta conta Plex. Não é um produto, não tem interface web, não tem
multi-utilizador.

---

## O problema

O `Continue Watching` do Plex só considera episódios vistos dentro de uma janela de tempo — **16 semanas por
omissão** (`Weeks to consider for On Deck and Continue Watching`). Uma série que se deixou a meio há cinco
meses desaparece de lá, mesmo tendo episódios por ver. Há também um limite máximo de séries mostradas.

Essas duas settings vivem em `Settings > Server > Library` e só o **admin do servidor** as pode mudar. Neste
cenário o utilizador não é admin.

> **Antes de instalar isto:** pedir ao admin os ajustes do **Anexo B** da spec — subir a janela de 16 para 104
> semanas, subir o máximo de séries no Continue Watching acima do número de séries seguidas, e confirmar que a
> opção de incluir estreias de temporada está ligada. **Se isso resolver, não construir isto.** Um script a
> correr num container é mais peças a falhar do que uma checkbox no servidor. A contrapartida do lado do admin
> é um Continue Watching mais lento a carregar.

---

## Como funciona

```
Watchlist do Plex  ──(leitura)──>  script  ──(escrita)──>  Playlist "Pendentes (auto)"
   [ENTRADA]                                                   [SAÍDA]
```

**Regra absoluta: a Watchlist é somente-leitura. O script NUNCA escreve nela.** Se escrevesse, seria
impossível distinguir "o utilizador removeu porque desistiu" de "o script removeu porque não há nada
pendente" — e essa ambiguidade não tem solução fiável. Separando entrada e saída, o problema desaparece por
construção. Ver [ADR-001](./docs/decisions/adr-001-watchlist-somente-leitura.md).

Comportamento visível:

| Ação do utilizador                       | Efeito                                |
| ---------------------------------------- | ------------------------------------- |
| Adiciona série à Watchlist do Plex       | Passa a seguir                        |
| Remove série da Watchlist                | Deixa de seguir, definitivamente      |
| Vê o último episódio disponível          | Série sai da lista de pendentes       |
| Entra episódio novo no servidor          | Série volta à lista de pendentes      |

O utilizador nunca edita ficheiros de configuração para gerir séries. O único gesto é a Watchlist.

O script corre em loop dentro de um container: lê a Watchlist, emparelha cada série com o item da biblioteca
local por GUID, escolhe um episódio por série, e reconcilia a playlist **in loco** (`addItems` / `removeItems`
sobre a playlist existente, nunca apagar e recriar). Depois dorme `INTERVAL_MINUTES` e repete. Detalhe em
[`docs/architecture/overview.md`](./docs/architecture/overview.md).

---

## Requisitos

| Requisito                                | Detalhe                                                                                                                   |
| ---------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| Conta Plex com Watchlist                 | A Watchlist vive no serviço *Discover* da Plex, ao nível da conta                                                          |
| Token de **conta** Plex                  | Não um token de servidor. Ver "Instalação" e o Anexo A da [spec](./docs/specs/spec-plex-pendentes.md)                      |
| Biblioteca de séries com `Plex TV Series` | Pedir ao admin para confirmar o agente de metadados. Com agentes antigos ou de terceiros a Watchlist não traz conteúdo do servidor |
| Docker + Docker Compose                  | O script corre em `python:3.12-slim`, com utilizador não-root                                                              |
| Acesso de escrita a playlists            | Confirmar com a verificação de 2 minutos abaixo                                                                           |

`Sync Watch State and Ratings` é indiferente — deixar ligado. O script nunca escreve na Watchlist, por isso
não há corrupção possível em nenhuma das configurações. **Cautela:** marcar uma série como vista
**manualmente** (ao nível da série) remove-a da Watchlist; ver normalmente, não.

### A verificação de 2 minutos (fazer antes de escrever código)

1. Na app do Plex, no servidor partilhado, criar **à mão** uma playlist com um episódio qualquer.
2. Fechar e reabrir a app. Confirmar que a playlist continua lá.

As playlists no Plex são **por utilizador** (ao contrário das collections, que são por servidor), por isso o
modelo de permissões está a favor. Mas são *guardadas* no servidor do admin, e é por isso que vale confirmar
que o caminho de escrita funciona antes de construir por cima dele. Se a playlist não persistir, este projeto
não tem destino de escrita e não vale a pena continuar.

---

## Instalação

```bash
# 1. Clonar
git clone <repo-url> "plex watchlist maintainer"
cd "plex watchlist maintainer"

# 2. Configurar
cp .env.example .env
$EDITOR .env          # preencher PLEX_TOKEN e PLEX_SERVER_NAME

# 3. Primeira execução em modo seco (não escreve nada)
DRY_RUN=true docker compose up

# 4. Quando o diagnóstico de arranque estiver bom, correr a sério
docker compose up -d

# 5. Acompanhar
docker compose logs -f
docker compose logs | grep "^.*resumo:"
```

### Obter o token de conta

O token de conta é o que dá acesso ao `plex.tv` e portanto à Watchlist. O procedimento está no **Anexo A** da
[spec](./docs/specs/spec-plex-pendentes.md), com a ressalva importante de que abrir um episódio de um servidor
e ler o XML devolve tipicamente o token de acesso **daquele servidor**, não o token de conta — que é o
errado para este script. O passo a passo correto está em
[`docs/project/setup.md`](./docs/project/setup.md#obter-o-token-de-conta).

O token é equivalente a uma password: vive no `.env`, que está no `.gitignore`, e **nunca** é registado nos
logs (o script aplica um filtro que substitui `X-Plex-Token=<valor>` por `X-Plex-Token=***` em tudo o que
escreve, incluindo mensagens de exceção). No arranque o script regista apenas `token: presente (N caracteres)`.

---

## Configuração

Todas as variáveis são lidas do ambiente. Ficheiro de exemplo comentado em [`.env.example`](./.env.example).

| Variável             | Obrigatória | Default            | Descrição                                                                                                                    |
| -------------------- | ----------- | ------------------ | ---------------------------------------------------------------------------------------------------------------------------- |
| `PLEX_TOKEN`         | sim         | —                  | Token de **conta** Plex (não token de servidor)                                                                              |
| `PLEX_SERVER_NAME`   | sim         | —                  | Nome do servidor Plex. Usado para resolver o access token por servidor (`account.resource(nome)`)                             |
| `PLEX_BASEURL`       | não         | —                  | **Override** do URL de ligação (ex. `http://192.168.1.10:32400`). Evita a ligação via relay. **Não dispensa** `PLEX_SERVER_NAME` |
| `PLAYLIST_NAME`      | não         | `Pendentes (auto)` | Nome da playlist de saída. O default é pouco colidível de propósito                                                          |
| `TV_LIBRARY`         | não         | autodetetar        | **Lista separada por vírgulas** de bibliotecas de séries, ex. `TV Shows,Anime`. Se omitido, autodeteta todas as secções de tipo `show` |
| `INTERVAL_MINUTES`   | não         | `360`              | Intervalo entre iterações, em minutos. Inteiro ≥ 1 (recomendado ≥ 5)                                                          |
| `INCLUDE_SPECIALS`   | não         | `false`            | Incluir a temporada 0 (especiais)                                                                                            |
| `ORDER`              | não         | `airdate`          | Ordem **apenas na criação** da playlist. `airdate` = data de estreia do episódio; `title` = título da série                    |
| `NOTIFY_WEBHOOK_URL` | não         | —                  | POST JSON em erro de autenticação ou de configuração. Compatível com Home Assistant                                          |
| `DRY_RUN`            | não         | `false`            | Calcula tudo e regista o que faria, **não escreve**                                                                         |
| `LOG_LEVEL`          | não         | `INFO`             | `DEBUG` \| `INFO` \| `WARNING` \| `ERROR` \| `CRITICAL`                                                                      |

Regras de parsing, validadas no arranque:

- **Booleanos** (`INCLUDE_SPECIALS`, `DRY_RUN`) aceitam `true` / `1` / `yes` / `on` e `false` / `0` / `no` / `off`,
  sem sensibilidade a maiúsculas. Qualquer outro valor é **erro de configuração** (código de saída 4).
- **`INTERVAL_MINUTES`** tem de ser inteiro ≥ 1. Não numérico, zero ou negativo é erro de configuração.
- **`ORDER`** tem de pertencer a `{airdate, title}`. **`LOG_LEVEL`** tem de ser um nível do `logging`.
- **`TV_LIBRARY`**: nomes comparados sem sensibilidade a maiúsculas e com `trim`. Um nome que não exista no
  servidor é erro de configuração — é um typo do utilizador e tem de ser visível, não silenciosamente ignorado.
- Os valores efetivamente em uso são registados no arranque, para não haver dúvidas sobre o que o container leu.

`ORDER` só se aplica no momento da criação. A reconciliação in loco não controla a ordem final dos itens — é
cosmético e não vale o custo de recriar a playlist (o que quebraria o pin da barra lateral). Reordenar com
`moveItem` está **fora de âmbito**: só se poderia fazer condicionalmente, senão cada iteração escreveria mesmo
sem alterações, e isso quebra a invariante "sem alterações → zero escritas".

---

## Operação

Runbook completo em [`docs/project/operations.md`](./docs/project/operations.md). O essencial:

### A linha de resumo

Uma por iteração, **sempre**, mesmo quando nada muda — um container silencioso é indistinguível de um
container morto. Formato fixo e greppável, para dar para acompanhar meses de histórico:

```
resumo: watchlist=31 emparelhadas=28 pendentes=6 playlist=6 +1 -2 duracao=4.2s
```

Quando nada muda, o script escreve também a linha `sem alterações` e não faz nenhuma escrita.

Iterações que não concluíram têm a sua própria linha canónica, com o mesmo prefixo `resumo:` para o `grep`
continuar a funcionar:

```
resumo: estado=falha motivo=servidor-inacessivel tentativas=3 duracao=95.1s
resumo: estado=espera-auth restante=6h
```

Timestamps em **UTC**, com sufixo `Z` — não a hora local do container:

```
2026-07-24T14:03:11Z INFO  [pendentes] resumo: watchlist=31 ...
```

Comandos úteis:

```bash
docker compose logs -f                              # acompanhar em tempo real
docker compose logs | grep "resumo:"                # histórico de iterações
docker compose logs | grep -E "WARNING|ERROR"       # só o que precisa de atenção
docker compose ps                                   # estado do healthcheck
```

### Healthcheck

O script escreve o timestamp da última iteração **concluída com sucesso** em `/tmp/last_success`. O
healthcheck é um script Python dentro da imagem que lê `INTERVAL_MINUTES` em runtime e falha se esse ficheiro
tiver mais de `3 × INTERVAL_MINUTES`. Assim `docker compose ps` mostra `unhealthy` em vez de um `up`
enganador.

Notas: uma iteração em `DRY_RUN` conta como sucesso; uma iteração falhada e a espera de autenticação **não**
escrevem o ficheiro. O ficheiro não existe antes da primeira iteração, por isso o compose define um
`start_period` — ficheiro ausente durante esse período não é `unhealthy`. Este ficheiro é efémero e **não é
estado**: se desaparecer, o script funciona igual.

### Quando o token expira

Os tokens do Plex não expiram por calendário, mas há relatos de invalidação periódica. É a única manutenção
prevista:

1. O script deteta 401/403, escreve `ERROR`, **notifica uma única vez** e entra em espera de 6 horas — sem
   tocar na playlist e sem terminar o processo. Durante a espera emite um sinal de vida por intervalo.
2. Regenerar o token (ver [`docs/project/setup.md`](./docs/project/setup.md)).
3. Atualizar o `.env` e `docker compose up -d --force-recreate`.

A espera de 6 horas após 401 é uma **constante própria do código**, independente de `INTERVAL_MINUTES` — a
coincidência com o default de 360 minutos é só isso, uma coincidência.

---

## Avisos conhecidos

Nenhum destes é um bug. São consequências aceites do desenho, e é melhor lê-las antes de instalar.

- **A playlist vive no servidor do admin.** As playlists são por utilizador, mas guardadas no servidor. Se
  perderes acesso ao servidor partilhado, a playlist vai com ele. É o argumento a favor das *lists* de conta
  como destino futuro — ver [ADR-008](./docs/decisions/adr-008-destino-playlist-vs-lists.md).
- **A playlist é apagada quando não há nada pendente, e isso quebra um pin.** O Plex não permite criar
  playlists vazias, por isso zero pendentes significa apagar. Se a playlist estiver fixada na barra lateral ou
  no ecrã inicial, esse pin deixa de funcionar. Fora deste caso o pin sobrevive a todas as alterações de
  conteúdo, porque a reconciliação é in loco. Para reduzir o risco, o script exige **duas iterações
  consecutivas** com conjunto desejado vazio antes de apagar, e regista na primeira
  `playlist vazia confirmada na próxima iteração`.
- **Marcar uma série como vista manualmente remove-a da Watchlist.** É comportamento do Plex, não do script.
  Ver episódios normalmente não tem esse efeito. Se acontecer, basta voltar a adicionar à Watchlist.
- **Uma playlist pré-existente com o mesmo nome é apropriada pelo script.** Os itens que estiverem lá que não
  correspondam a episódios pendentes são removidos. É por isso que o default é `Pendentes (auto)` e não
  `Pendentes`. Antes de se apropriar de uma playlist com conteúdo alheio (itens que não são episódios, por
  exemplo) o script escreve um `WARNING`.
- **Playlists smart e playlists homónimas não são tocadas.** Se a playlist com esse nome for smart, ou se
  existirem duas com o mesmo título, o script escreve `ERROR`, notifica como erro de configuração e não mexe
  em nenhuma. Resolver à mão na app.
- **A leitura da Watchlist passa pelo serviço *Discover*, que não é documentado publicamente.** É o único
  ponto frágil. A mitigação é que é só leitura e a falha está tratada: se a Plex mudar o endpoint, o script
  para de atualizar e avisa — não corrompe nada.
- **A reconciliação não é atómica.** Matar o container a meio de uma sequência de escritas pode deixar a
  playlist num estado intermédio. A convergência é garantida pela iteração seguinte, que recalcula tudo do
  zero. É isto que o desenho *stateless* compra.

---

## Documentação

| Categoria                                       | Descrição                                                                |
| ----------------------------------------------- | ------------------------------------------------------------------------ |
| [Arquitetura](./docs/architecture/)             | Visão geral, ciclo de reconciliação, diagramas de topologia e sequência   |
| [Decisões](./docs/decisions/)                   | ADRs — porque é que cada escolha foi feita e o que se rejeitou           |
| [Plano de implementação](./docs/plans/)         | Tarefas com ciclo TDD, uma por critério de aceitação                     |
| [Projeto](./docs/project/)                      | Setup, contribuição, normas de código, runbook de operação               |
| [Spec](./docs/specs/)                           | Spec funcional corrigida e registo das correções aplicadas               |

Índice mestre em [`docs/README.md`](./docs/README.md).

---

## Estado

**O código está implementado e a bateria de testes passa.** Os comandos de instalação acima funcionam.

O que existe:

- `main.py` — o script completo: loop com sinais tratados, `flock`, política de erros por classe,
  reconciliação in loco com eliminação condicionada, filtro de mascaramento do token
- `healthcheck.py`, `Dockerfile`, `docker-compose.yml`, `requirements.txt` com o `plexapi` fixado
- `tests/` — 11 ficheiros, 186 testes, corridos com `pytest` a partir da raiz
- Spec funcional com as correções aplicadas e registadas — [`docs/specs/`](./docs/specs/)
- Arquitetura e diagramas — [`docs/architecture/`](./docs/architecture/)
- Oito ADRs a fixar as decisões de desenho — [`docs/decisions/`](./docs/decisions/)
- Plano de implementação tarefa a tarefa —
  [`docs/plans/2026-07-25-plex-pendentes-implementation-plan.md`](./docs/plans/2026-07-25-plex-pendentes-implementation-plan.md)
- Configuração de desenvolvimento em [`.claude/`](./.claude/) e normas em [`docs/project/`](./docs/project/)

O que falta, e é honesto dizê-lo: **nada disto foi ainda corrido contra um servidor Plex real.** Os testes
são todos com duplos, por desenho — a spec (Anexo C) lista as afirmações sobre o comportamento do servidor
que continuam por verificar, e os critérios de aceitação de §9 que exigem estado real na app
(1b, 2 a 8, 10, 12 a 22) só se fecham com uma execução real. O caminho recomendado é o da secção
"Instalação": primeiro `DRY_RUN=true`, ler o diagnóstico de arranque, e só depois escrever.

O plano de implementação foi escrito antes do código e, dentro das tarefas, propõe nomes de teste que
não são os que ficaram no repositório. A excepção é a tabela final "Validação contra os critérios de
aceitação", cujos nomes foram reconciliados com `tests/` e verificados um a um: é por ela que se
responde a "este critério está coberto, e por que teste?". Em caso de divergência, a **spec** manda,
depois o código, e o plano é histórico.

---

## Licença

Uso pessoal. Sem licença de distribuição, sem garantia, sem suporte.
