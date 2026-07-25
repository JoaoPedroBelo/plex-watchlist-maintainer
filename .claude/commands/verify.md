---
description: Corre as verificações completas ao estado atual do código. Usar antes de fazer commit ou abrir um PR.
---

# Comando de Verificação

Corre a verificação completa ao estado atual do repositório.

## Instructions

Executar por esta ordem. Parar em falhas críticas.

1. **Lint** — `ruff check .`
2. **Format Check** — `ruff format --check .`
3. **Test Suite** — `pytest -q --cov=main --cov-report=term-missing`
4. **Print Audit** — `grep -rn 'print(' --include='*.py' .` (excluir `test_*.py`). Qualquer `print(` em `main.py` é uma falha: contorna o filtro de mascaramento do token.
5. **Token Leak Audit** — `grep -rniE 'X-Plex-Token|PLEX_TOKEN\s*=\s*[^"'"'"'$)]' --include='*.py' --include='*.yml' --include='*.md' .`. Só ocorrências mascaradas (`X-Plex-Token=***`) ou referências a `os.environ["PLEX_TOKEN"]` são aceitáveis. Confirmar também que o logger `plexapi` não é elevado acima de WARNING.
6. **Compose Config** — `docker compose config` (valida a sintaxe e a interpolação sem arrancar nada)
7. **Git Status** — mostrar as alterações não committadas

## Output Format

```
VERIFICACAO: [PASSA/FALHA]

Lint:       [OK/X problemas]
Format:     [OK/X ficheiros]
Testes:     [X/Y passaram]
Cobertura:  [XX%]
Prints:     [OK/X ocorrencias]
Token:      [OK/X fugas]
Compose:    [OK/erro]

Pronto para PR: [SIM/NAO]
```

Cobertura abaixo de 80% é FALHA. Uma única fuga de token é FALHA, independentemente de tudo o resto.

## Modos

$ARGUMENTS pode ser:

- `quick` — só lint + format
- `full` — todas as verificações (default)
- `pre-commit` — lint + format + testes + auditoria de token
