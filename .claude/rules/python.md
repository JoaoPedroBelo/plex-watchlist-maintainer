---
globs: **/*.py
---

# Regras de Python (Python 3.12)

- **Um único ficheiro** — toda a lógica vive em `main.py`. Sem pacotes, sem módulos extra, sem `src/`. Se `main.py` passar dos 800 linhas, discutir num ADR antes de dividir.
- **Funções puras separadas do I/O** — a decisão (que episódio escolher, que itens adicionar e remover, como fazer o parsing da configuração) tem de ser testável sem servidor Plex. As funções que falam com a rede recebem os objetos já lidos e não voltam a ir buscá-los.
- **Type hints obrigatórios** em todas as assinaturas, incluindo o tipo de retorno. `-> None` explícito quando não devolve nada.
- **Sem mutação de argumentos** — nunca alterar listas, dicionários ou conjuntos recebidos. Devolver estruturas novas; usar `frozenset`/tuplos onde faça sentido.
- **Funções com menos de 50 linhas** e uma única responsabilidade. `main()` orquestra, não decide.
- **Early return em vez de aninhamento** — máximo 3 níveis de indentação dentro de uma função. Validar e sair no topo.
- **Nunca engolir exceções em silêncio** — `except: pass` e `except Exception: return None` são proibidos. Toda a exceção apanhada gera um registo com nível adequado e uma decisão explícita (retentar, excluir a série, abortar a iteração).
- **Nunca registar segredos** — nem `PLEX_TOKEN`, nem URLs com `X-Plex-Token`, nem truncados. Ver a skill `logging`.
- **Configuração validada no arranque** — booleanos aceitam `{true,1,yes,on}` / `{false,0,no,off}` sem sensibilidade a maiúsculas; qualquer outro valor é erro de configuração. `INTERVAL_MINUTES` tem de ser inteiro >= 1. Nunca usar `bool(os.getenv(...))`: `bool("false")` é `True`.
- **Constantes com nome** em `UPPER_SNAKE_CASE` no topo do ficheiro. Sem números mágicos: `AUTH_BACKOFF_SECONDS`, `RETRY_DELAYS_SECONDS`, `SEASON_SPECIALS`, `SLOW_ITERATION_SECONDS`.
- **`ruff` é o linter e o formatter** — `ruff format .` e `ruff check .` têm de passar limpos. Sem `black`, sem `flake8`, sem `isort`.
- **`pytest` para tudo** — ficheiros `test_*.py`, um teste por critério de aceitação da spec §9. Os duplos (`FakeShow`, `FakePlaylist`, `FakeServer`, o *stub* de duas páginas da watchlist) vivem em `tests/conftest.py`; os padrões estão em [`docs/project/coding-standards.md`](../../docs/project/coding-standards.md) e em `.claude/skills/plexapi-patterns/SKILL.md`.
- **Sem dependências além de `python-plexapi==4.18.2`** (e `requests`, que já vem por arrasto e serve para o webhook). Acrescentar uma dependência exige ADR.
- **`print()` é proibido** no código de produção — tudo passa pelo `logging`, para o filtro de mascaramento se aplicar.
