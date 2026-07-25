# Plex Pendentes - Instruções para Claude Code

## Visão geral do projeto

Script Python que mantém uma playlist no Plex com o próximo episódio por ver de cada série da Watchlist do
utilizador. Existe porque o `Continue Watching` nativo tem uma janela de 16 semanas controlada pelo admin do
servidor, e o utilizador não é admin. Um único ficheiro `main.py`, sem base de dados, a correr em loop dentro
de um container. Projeto pessoal, um utilizador, sem interface web.

## Arquitetura

```
Watchlist do Plex  ──(leitura)──>  script  ──(escrita)──>  Playlist "Pendentes (auto)"
   [ENTRADA]                                                   [SAÍDA]
```

> **REGRA ABSOLUTA: a Watchlist é somente-leitura. O script NUNCA escreve nela.**
> Qualquer chamada que modifique a Watchlist (`addToWatchlist`, `removeFromWatchlist`) está proibida e não
> deve existir no código nem em testes. Se escrevêssemos na Watchlist, seria impossível distinguir "o
> utilizador removeu porque desistiu" de "o script removeu porque não há nada pendente". Ver
> [ADR-001](./docs/decisions/adr-001-watchlist-somente-leitura.md).

- **Entrada** — `account.watchlist(libtype="show")` no `plex.tv` (serviço *Discover*). Só leitura.
- **Emparelhamento** — `plex.library.search(guid=item.guid, libtype=item.type)`, depois filtrar os resultados
  por `librarySectionID` pertencente às secções configuradas. A consulta é global ao servidor; o filtro é o que
  a restringe a `TV_LIBRARY`.
- **Escolha do episódio** — `show.onDeck()` como sugestão, **validada** contra o último visto por numeração.
  Fallback por `(seasonNumber, index)`. Ver [ADR-005](./docs/decisions/adr-005-escolha-do-episodio.md).
- **Saída** — reconciliação **in loco** da playlist com `addItems` / `removeItems`. Nunca apagar e recriar:
  recriar atribui um `ratingKey` novo e quebra o pin da barra lateral. Ver
  [ADR-003](./docs/decisions/adr-003-reconciliacao-in-loco.md).
- **Loop** — no entrypoint, sem cron. `restart: unless-stopped` no compose. Ver
  [ADR-006](./docs/decisions/adr-006-loop-no-entrypoint.md).

## Comandos

```bash
docker compose up -d                      # arrancar em background
docker compose up                          # arrancar em foreground (logs no terminal)
docker compose logs -f                     # acompanhar os logs
docker compose logs | grep "resumo:"       # histórico de iterações (linha greppável)
docker compose ps                          # estado do healthcheck
docker compose config                      # validar o compose sem arrancar
docker compose build                       # construir a imagem
docker compose down                        # parar e remover

DRY_RUN=true docker compose up             # modo seco: calcula e regista, não escreve nada
LOG_LEVEL=DEBUG DRY_RUN=true docker compose up   # diagnóstico: motivo de exclusão por série

pytest -q                                  # suite de testes
pytest -q tests/test_pick_episode.py       # um ficheiro
ruff check .                                # lint
ruff format .                               # formatar
ruff format --check .                       # verificar formatação (CI)
```

`DRY_RUN=true` é o modo por omissão de qualquer investigação: calcula tudo, regista exatamente o que
adicionaria, removeria ou apagaria, e não executa nenhuma escrita.

## Stack e versões

- Python 3.12, imagem base `python:3.12-slim`, utilizador não-root
- `python-plexapi` **4.18.2**, versão exata fixada no `requirements.txt` — sem intervalos, sem `latest`
- Um único ficheiro `main.py`; sem pacotes, sem módulos extra
- `pytest` para testes, `ruff` para lint e formatação
- Docker Compose com `restart: unless-stopped`, `init: true`, e `logging: json-file` com
  `max-size: 10m` / `max-file: 3`
- Sem base de dados, sem volumes de dados, sem ficheiros de estado de domínio

## Invariantes do domínio

A lista curta que **nunca** se pode violar. Qualquer alteração que colida com uma destas linhas precisa de um
ADR antes do código.

- **A Watchlist é somente-leitura.** Nenhuma escrita, em nenhuma circunstância.
- **Qualquer falha de leitura deixa a playlist como está.** Nunca destruir a saída por não se conseguir
  calcular a nova. Uma playlist desatualizada é aceitável; uma playlist apagada por um timeout não é.
- **Falha parcial aborta a reconciliação.** Se a avaliação de pelo menos uma série falhar por exceção (após
  retentativas), registar `WARNING` e deixar a playlist intacta. Uma falha de leitura nunca pode causar uma
  remoção.
- **Nunca apagar e recriar a playlist** para a atualizar. Reconciliação in loco, sempre.
- **`addItems` antes de `removeItems`** quando ambos se aplicam, para nunca deixar a playlist
  transitoriamente vazia. `NotFound` no `removeItems` é idempotente, não é erro.
- **Nunca devolver um episódio anterior ao último visto por numeração.** Vale para o fallback **e** para o
  resultado de `onDeck()`, que é apenas uma sugestão a validar.
- **Sem alterações → zero escritas.** Se o conjunto desejado for igual ao atual, registar `sem alterações` e
  não chamar nenhuma API de escrita.
- **Nunca tocar em playlists smart nem em playlists homónimas.** `ERROR`, notificar como erro de
  configuração, sair sem alterar.
- **Nada de domínio sobrevive à iteração.** Cada iteração refaz a autenticação lógica, volta a buscar a
  watchlist, os itens de biblioteca e a playlist. Sem cache de objetos `Show` / `Playlist` entre iterações —
  os atributos de estado de visualização ficariam presos ao momento do fetch. Só a sessão HTTP e a flag de
  notificação de auth são reutilizadas.
- **O loop só termina por erro de configuração** (código de saída 4). Tudo o resto é registado e tentado de
  novo.
- **Nunca registar o token.** Nem truncado. Filtro obrigatório de `X-Plex-Token=<valor>` → `X-Plex-Token=***`
  em tudo o que é registado, incluindo mensagens de exceção. O logger do `plexapi` nunca sobe acima de
  `WARNING`, nem com `LOG_LEVEL=DEBUG`.
- **A espera de 6 horas após 401 é uma constante própria**, independente de `INTERVAL_MINUTES`. A coincidência
  com o default de 360 minutos não é para ser explorada no código.

## Convenções de código

Detalhe em [`docs/project/coding-standards.md`](./docs/project/coding-standards.md).

- **Funções puras separadas do I/O** — a lógica de decisão (escolher episódio, calcular o diff, ordenar,
  validar configuração) não faz chamadas de rede e é testável com objetos falsos
- **Type hints em tudo** — assinaturas completas, sem `Any` a não ser em fronteiras do `plexapi`
- **Sem mutação** — construir estruturas novas em vez de alterar as existentes
- **Funções curtas** (< 50 linhas) e `early return` em vez de aninhamento
- **`snake_case`** para funções e variáveis, **`UPPER_SNAKE_CASE`** para constantes
- **Sem números mágicos** — `AUTH_BACKOFF_SECONDS`, `RETRY_DELAYS`, `SEASON_SPECIALS` como constantes nomeadas
- **Erros tratados explicitamente** segundo a taxonomia da spec §8: transitório, autenticação, configuração,
  exceção inesperada. `Unauthorized` **antes** de `BadRequest` nos `except` (é subclasse); `NotFound` precisa de
  cláusula própria (não desce de `BadRequest`)
- **Nunca engolir erros em silêncio** — todo o `except` regista
- **Testes obrigatórios** — um teste por critério de aceitação da spec §9, escrito antes da implementação

## Convenção de idioma

Esta é uma regra do projeto, não uma preferência.

- **Prosa de documentação em português europeu (pt-PT)**, com acentuação correta. Toda a documentação, todos os
  ADRs, todos os comentários explicativos longos. Não traduzir para inglês.
- **Identificadores de código, nomes de ficheiros, variáveis de ambiente e mensagens de commit em inglês.**
- **Mensagens de log em português**, conforme os exemplos literais da spec §10:
  `sem alterações`, `resumo: watchlist=31 emparelhadas=28 pendentes=6 playlist=6 +1 -2 duracao=4.2s`,
  `sem episodios pendentes acima do ultimo visto`.
- **Timestamps de log em UTC** com sufixo `Z` — nunca a hora local do container.
- **Sem emojis** em nenhum ficheiro deste repositório.

### Abordagem de depuração

- **Quando algo não funciona, parar de especular e recolher informação real primeiro.** Este script tem um
  modo feito para isso: `LOG_LEVEL=DEBUG DRY_RUN=true`.
- A pergunta "porque é que esta série não está na playlist?" responde-se com **uma linha de log**, não com
  leitura de código. O `DEBUG` emite por série: título, GUID, método de emparelhamento, `ratingKey`
  encontrado, total de episódios, nº não vistos, episódio mais alto visto, episódio escolhido, e o **motivo da
  exclusão** quando não entra. Se esse motivo não estiver a ser registado, o bug é a falta do log.
- Uma hipótese de cada vez, testada contra os logs. Evitar o ciclo "espera, o problema real é...".
- Nada de dados reais de rede? Não inventar comportamento do `plexapi`. Verificar contra o código fonte da
  versão 4.18.2 e citar ficheiro e linha, como está feito nos ADRs e no plano.

## Convenções de git

- **Conventional commits com escopo obrigatório**: `feat(plex): validate onDeck against highest watched`
- Escopos: `core`, `plex`, `docker`, `docs`, `tests`, `ci`
- Tipos: `feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `perf`, `ci`
- Nomes de branch: `feat/<slug-em-ingles>`, `fix/<slug-em-ingles>`
- Mensagens de commit em **inglês**, prosa de documentação em **pt-PT**
- Alterar o comportamento definido na spec exige registar a alteração em
  [`docs/specs/correcoes-aplicadas.md`](./docs/specs/correcoes-aplicadas.md); alterar uma decisão de desenho
  exige um ADR novo em [`docs/decisions/`](./docs/decisions/)

> Convenções detalhadas por área estão em `.claude/rules/` (carregadas por glob: `python.md`, `plex-api.md`, `docker.md`).
> Padrões transversais (`plexapi-patterns`, `logging`) estão em `.claude/skills/`.
> Agentes (`code-reviewer`, `plexapi-verifier`) estão em `.claude/agents/`.
> Hooks (formatação, proteção de ficheiros, guarda de tokens) estão em `.claude/hooks/`.
> Comandos (`/verify`, `/dry-run`, `/code-review`, `/plan`) estão em `.claude/commands/`.
