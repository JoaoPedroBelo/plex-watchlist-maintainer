---
description: Corre o script contra o servidor real com DRY_RUN=true e LOG_LEVEL=DEBUG, e interpreta o output linha a linha.
allowed-tools: Bash, Read, Grep
---

Correr uma iteração em seco contra o servidor Plex real e explicar o que o script faria, sem escrever nada.

`DRY_RUN=true` calcula tudo e regista a decisão, mas não chama `addItems`, `removeItems` nem `delete`. É a única forma segura de validar o emparelhamento e a escolha do episódio contra a biblioteca real.

## Instructions

1. **Confirmar que o `.env` existe** — `ls -la .env`. Não ler o conteúdo: o token está lá. Se faltar, parar e pedir ao utilizador para o criar a partir de `.env.example`.
2. **Correr uma única iteração** com as variáveis de diagnóstico sobrepostas na linha de comando (nunca o token):

   ```bash
   docker compose run --rm -e DRY_RUN=true -e LOG_LEVEL=DEBUG -e INTERVAL_MINUTES=1 pendentes
   ```

   Se o container não estiver construído, correr `docker compose build` primeiro. Fora do Docker, o equivalente é `DRY_RUN=true LOG_LEVEL=DEBUG python3 main.py` com o `.env` carregado pelo shell.
3. **Ler o bloco de arranque** — confirmar versão do script, versão do `plexapi`, servidor, bibliotecas resolvidas, intervalo, `DRY_RUN=true`, e `token: presente (N caracteres)`. Se o token aparecer em texto limpo em qualquer sítio, parar: é um bug CRITICAL do filtro de mascaramento.
4. **Ler o diagnóstico de emparelhamento** (§5.2) — totais de séries na watchlist, emparelhadas, não emparelhadas. Zero emparelhadas com watchlist não vazia é quase sempre o agente de metadados errado na biblioteca, não um bug do script.
5. **Ler uma linha DEBUG por série** e classificar cada série num destes grupos:
   - emparelhada e com episódio escolhido (entra na playlist)
   - emparelhada e sem pendentes (`sem episodios nao vistos`)
   - emparelhada e com pendentes abaixo do último visto (`sem episodios pendentes acima do ultimo visto`)
   - não emparelhada (GUID sem correspondência nas secções configuradas)
6. **Ler as linhas `+` e `-`** — o que seria adicionado e removido, com título e SxxEyy. Em `DRY_RUN` estas linhas descrevem intenção, não facto.
7. **Ler a linha de resumo** e verificar a coerência aritmética:

   ```
   resumo: watchlist=31 emparelhadas=28 pendentes=6 playlist=6 +1 -2 duracao=4.2s
   ```

   `pendentes` é o número de **séries** que contribuíram com um episódio, não o número de episódios não vistos. `emparelhadas <= watchlist` e `pendentes <= emparelhadas` têm de se verificar sempre.
8. **Verificar que não houve escritas** — `grep -cE 'addItems|removeItems|playlist apagada'` no output deve dar zero.

## Output Format

```
DRY RUN: [OK/PROBLEMAS]

Arranque:      [OK/erro]  plexapi X.Y.Z, servidor <nome>, bibliotecas <lista>
Token:         [mascarado/FUGA]
Watchlist:     [N series]
Emparelhadas:  [N/N]  ([N] nao emparelhadas)
Pendentes:     [N series]
Escritas:      [nenhuma/VIOLACAO]
Duracao:       [X.Xs]

Adicionaria:
  + <Serie> SxxEyy

Removeria:
  - <Serie> SxxEyy

Excluidas e porque:
  <Serie> — <motivo literal da linha DEBUG>
```

## Argumentos

$ARGUMENTS — nome de uma série para focar a análise. Quando presente, filtrar as linhas DEBUG por esse título e explicar em detalhe porque essa série entrou ou não entrou, citando o último visto, o resultado de `onDeck()` e o episódio escolhido.

Se tudo estiver coerente, dizer explicitamente que o utilizador pode repetir com `DRY_RUN=false` para escrever de facto.
