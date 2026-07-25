# Contribuir

Projeto de uma pessoa. Não há PR review de terceiros, não há CI a segurar erros. Estas regras existem para
proteger o projeto de quem o escreveu daqui a seis meses, quando já não se lembrar de nada.

## Preparar o ambiente

Depois de clonar, uma vez:

```bash
python3 -m venv .venv
./.venv/bin/pip install -r requirements-dev.txt
chmod +x .claude/hooks/*.sh
```

O `chmod` não é opcional: o Git preserva o bit de execução, mas um `.zip`, um *checkout* em Windows ou uma
cópia manual perdem-no, e um hook sem esse bit **falha aberto** — sai com 126 e o Claude Code segue em frente
com um aviso. Nesse estado, o hook que protege a spec e o que impede o token de ir para o transcript deixam de
proteger nada. Os comandos em `.claude/settings.json` invocam os hooks com o prefixo `bash`, precisamente para
que o bit não seja a única linha de defesa; o `chmod` mantém-se recomendado para quem os corra à mão.

Sintoma a reconhecer: um hook que sai com **126** significa bit de execução em falta, não um erro no script.

`ruff` e `pytest` vivem no virtualenv. Os hooks correm num shell não interativo que não o ativa, por isso o
`format-on-edit.sh` procura o `ruff` no `PATH` **e** em `.venv/bin/ruff`.

## Antes de escrever código

1. **Ler a spec.** [`docs/specs/spec-plex-pendentes.md`](../specs/spec-plex-pendentes.md) é a fonte de verdade
   do comportamento. Não é um documento histórico — descreve o que o script tem de fazer, incluindo os casos
   limite obrigatórios (§6) e os critérios de aceitação (§9).
2. **Ler as correções.** [`docs/specs/correcoes-aplicadas.md`](../specs/correcoes-aplicadas.md) lista o que foi
   corrigido no original e porquê. Várias correções contradizem o texto literal da spec inicial e **mandam
   sobre ele**. Em particular: a validação do resultado de `onDeck()` contra o último visto por numeração, e a
   precedência da regra de numeração sobre o caso "episódio a meio".
3. **Ler os ADRs relevantes.** [`docs/decisions/`](../decisions/) explica porque é que cada decisão foi tomada
   e o que se rejeitou. Se estiveres a considerar uma alternativa, é provável que ela esteja lá, rejeitada,
   com a razão escrita.
4. **Ler o plano.** [`docs/plans/2026-07-25-plex-pendentes-implementation-plan.md`](../plans/2026-07-25-plex-pendentes-implementation-plan.md)
   tem as tarefas por ordem, com o ciclo TDD explícito. Seguir a ordem — as tarefas estão sequenciadas por
   dependência.

## Fluxo de trabalho

```
ler a spec  ->  escrever o teste que falha  ->  implementar  ->  ruff  ->  pytest  ->  commit
```

### TDD, obrigatório

Nenhuma alteração de comportamento entra sem um teste que falhava antes. O ciclo é explícito no plano e é
sempre o mesmo:

1. **Escrever o teste primeiro.** Declarar por escrito a razão exata pela qual vai falhar.
2. **Correr e confirmar que falha** — `pytest -q tests/test_x.py`, `Esperado: FALHA — <razão>`. Um teste que
   passa antes da implementação não está a testar nada.
3. **Implementar o mínimo** para o teste passar.
4. **Correr e confirmar que passa** — `Esperado: PASSA.`
5. **Refatorar** se fizer falta, com os testes a segurar.
6. **Commit.**

Cada critério de aceitação da spec §9 tem de ter o seu teste. Dois merecem atenção especial porque a spec
original, tal como escrita, fazia-os falhar:

- **Critério 11** — série com a temporada 1 saltada e a 2 vista tem de apontar para a 2. O fallback ingénuo
  (primeiro de `unwatched()` ordenado) devolvia S01E01.
- **Critério 16** — série vista até à temporada 5, rever um episódio da 1 tem de continuar a apontar para a 5.
  Este falha mesmo com a correção do fallback se o resultado de `onDeck()` não for validado, porque o On Deck
  do servidor recua quando se revê um episódio antigo.

Escrever estes dois testes **antes** de tocar na função de escolha do episódio.

### Testar sem servidor Plex

A suite corre sem rede e sem servidor. As funções de decisão são puras e recebem objetos falsos que imitam a
superfície do `plexapi` que o código usa. Como se constroem esses objetos está em
[`coding-standards.md`](./coding-standards.md#testar-sem-servidor-plex).

Regra dura: **nenhum teste faz rede.** Se um teste precisa de um servidor, está mal desenhado.

### Verificar antes de commitar

```bash
ruff format .            # formatar
ruff check .             # lint
pytest -q                # testes
docker compose config    # validar o compose
docker compose build     # confirmar que a imagem constrói
```

Ou o comando agregado: `/verify` (definido em [`.claude/commands/verify.md`](../../.claude/commands/verify.md)).

## Commits

**Conventional commits com escopo obrigatório.** Mensagens em **inglês**, mesmo com a documentação em pt-PT.

### Formato

```
<tipo>(<escopo>): <descrição no imperativo, minúscula, sem ponto final>

<corpo opcional: o porquê, não o quê>
```

### Tipos

`feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `perf`, `ci`

### Escopos

| Escopo   | O que cobre                                                              |
| -------- | ------------------------------------------------------------------------ |
| `core`   | Loop, configuração, logging, sinais, lock, healthcheck                   |
| `plex`   | Tudo o que fala com o `plexapi`: watchlist, emparelhamento, playlist     |
| `docker` | `Dockerfile`, `docker-compose.yml`, entrypoint, imagem                    |
| `docs`   | `docs/`, `README.md`, `CLAUDE.md`                                        |
| `tests`  | Testes e fixtures                                                        |
| `ci`     | Automação, hooks, `.claude/`                                             |

### Exemplos

```
feat(plex): validate onDeck result against highest watched episode
fix(plex): filter library search results by librarySectionID
fix(core): parse boolean env vars explicitly instead of bool(os.getenv())
feat(core): install SIGTERM handler and sleep in short slices
test(plex): cover acceptance criteria 11 and 16 for episode choice
docs(docs): record spec correction for partial-failure handling
chore(docker): pin python-plexapi to 4.18.2
```

Nunca acrescentar linhas de atribuição a ferramentas nas mensagens de commit.

## Branches

- `feat/<slug-em-inglês>` — funcionalidade nova
- `fix/<slug-em-inglês>` — correção
- `docs/<slug-em-inglês>` — só documentação

Trabalho pequeno pode ir direto para a branch principal. Alterações que toquem na lógica de escolha do
episódio ou na reconciliação da playlist vão numa branch, porque são as duas partes onde um erro é destrutivo.

## Quando escrever um ADR novo

Um ADR regista uma decisão de **desenho**, não uma implementação. Escrever um novo quando:

- Se muda o **destino da escrita** (playlist → *lists* de conta, por exemplo)
- Se muda a **estratégia de escolha do episódio**
- Se muda a **forma de emparelhamento** entre a Watchlist e a biblioteca
- Se introduz **estado persistente** de qualquer tipo (o que contraria
  [ADR-002](../decisions/adr-002-stateless-script.md) e precisa de justificação forte)
- Se muda a **versão fixada do `plexapi`**
- Se muda a **política de erros** (o que é transitório, o que é configuração, o que notifica)
- Se se sai da estrutura de ficheiro único
- Se se rejeita ou reverte uma decisão de um ADR existente

Não escrever um ADR para escolhas de implementação que um leitor do código percebe sozinho.

### Formato

Ficheiro `docs/decisions/adr-NNN-slug.md`, numeração com 3 dígitos, slug kebab-case em inglês, **numeração
sequencial e nunca reutilizada nem renumerada**. Estrutura fixa, sempre nesta ordem e sem mais nenhuma secção:

```markdown
# ADR-009: Título em pt-PT

## Estado

Aceite

## Contexto

<que problema existia, que restrições>

As principais alternativas consideradas foram:

- **Alternativa A**: descrição e porque não
- **Alternativa B**: descrição e porque não
- **Alternativa C**: a escolhida

## Decisão

Vamos usar **X**.

- <detalhe>
- <detalhe com ficheiros ou configurações concretas em backticks>

## Consequências

**Positivas:**

- <bullet>

**Negativas:**

- <bullet>
```

Um ADR que emenda outro declara-o no estado:
`Aceite (emenda [ADR-005: Escolha do episódio](../decisions/adr-005-choosing-the-episode.md))`.

Reverter uma decisão **não** é apagar o ADR — é escrever um novo que a substitui e atualizar o estado do
antigo.

## Alterar a spec

A spec é a fonte de verdade do comportamento, por isso mexer nela tem um custo processual deliberado.

**Qualquer alteração ao comportamento definido na spec tem de ser registada em
[`docs/specs/correcoes-aplicadas.md`](../specs/correcoes-aplicadas.md).** Uma entrada por alteração, com:

- o que a spec dizia
- o que passa a dizer
- porque é que a versão antiga estava errada (de preferência com o critério de aceitação que falhava)
- o que mais foi tocado por coerência

Sem esse registo, uma alteração à spec é indistinguível de um lapso, e daqui a seis meses ninguém sabe se o
código está errado ou se a spec é que mudou.

O ficheiro original em `~/Downloads/spec-plex-pendentes.md` **nunca é modificado**. A cópia versionada é
`docs/specs/spec-plex-pendentes.md`.

## O que nunca fazer

- **Escrever na Watchlist.** Nem em testes.
- **Commitar o `.env`** ou qualquer token, nem truncado, nem em comentários, nem em fixtures de teste.
- **Registar o token** em nenhum log, em nenhum nível.
- **Subir o logger do `plexapi`** acima de `WARNING`.
- **Apagar e recriar a playlist** para a atualizar.
- **Mudar a versão do `plexapi`** sem ADR e sem correr a suite completa contra o servidor real.
- **Acrescentar dependências.** O projeto tem uma: `python-plexapi`. Uma segunda precisa de justificação.
- **Mencionar ferramentas de IA** em código, comentários, documentação ou mensagens de commit.
- **Usar emojis** em qualquer ficheiro deste repositório.
