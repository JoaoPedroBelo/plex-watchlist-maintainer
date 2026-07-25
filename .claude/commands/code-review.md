---
description: Revê as alterações atuais contra as invariantes do domínio Plex e a política de erros da spec §8
allowed-tools: Bash, Read, Grep, Glob, Agent
model: sonnet
---

Orquestrar uma revisão das alterações atuais com o agente `code-reviewer`.

## Steps

1. Correr `git diff --stat` para ter a visão geral dos ficheiros alterados
2. Identificar o que foi tocado e as regras aplicáveis:
   - `main.py` → invariantes de `.claude/rules/plex-api.md` **e** estilo de `.claude/rules/python.md`
   - `test_*.py` → cobertura dos critérios de aceitação da spec §9
   - `Dockerfile`, `docker-compose*.yml` → `.claude/rules/docker.md`
   - `docs/decisions/` → coerência com a spec e com os ADRs existentes
3. Lançar o agente `code-reviewer` para a revisão completa
4. Apresentar os resultados por ordem de severidade:
   - **Erros** — bloqueiam o merge
   - **Avisos** — devem ser corrigidos
   - **Sugestões** — melhorias opcionais

## Ordem de verificação

Verificar por esta ordem — as primeiras destroem dados do utilizador, as últimas são estilo.

1. **Fugas de token** — `X-Plex-Token` sem mascaramento, logger `plexapi` elevado acima de WARNING, `PLEX_TOKEN` registado mesmo truncado, token numa layer da imagem
2. **Escrita na Watchlist** — qualquer chamada a `addToWatchlist`/`removeFromWatchlist` é proibida
3. **Destruição da playlist** — apagar e recriar em vez de reconciliar in loco, apagar com base numa leitura vazia não confirmada, escrever numa playlist smart, escrever quando há mais de uma playlist com o mesmo título
4. **Falha de leitura a provocar remoção** — uma série cuja avaliação falhou não pode desaparecer da playlist
5. **Ordem dos `except`** — `Unauthorized` antes de `BadRequest`, `NotFound` com cláusula própria
6. **Escolha do episódio** — `ultimo_visto` calculado sempre, resultado de `onDeck()` validado, ordenação explícita por `(seasonNumber, index)`, `seasonNumber` e não `parentIndex` cru
7. **Política de erros §8** — transitório retenta com backoff 5/15/45 s e não notifica; auth notifica uma vez e espera `AUTH_BACKOFF_SECONDS`; configuração notifica e sai com código 4; o loop nunca morre por um bug numa série
8. **Parsing da configuração** — booleanos com o conjunto explícito de valores, nunca `bool(os.getenv(...))`; `INTERVAL_MINUTES` inteiro >= 1
9. **Logs** — formato literal de §10, timestamps UTC com sufixo `Z`, linha `resumo:` em todas as iterações incluindo as falhadas, mensagens em português
10. **Testes** — um por critério de aceitação de §9, com atenção especial aos critérios 11 e 16 (resolução C1 + A1)
11. **Estilo Python** — type hints, funções abaixo de 50 linhas, early return, sem mutação de argumentos, sem `print(`

Se todas as alterações passarem, confirmar que estão prontas para commit.
