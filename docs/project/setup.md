# Setup

Do zero a container a correr. Vinte minutos, dos quais dois são a verificação que decide se vale a pena
continuar.

> **Nota de estado:** o código está implementado (`main.py`, `healthcheck.py`, `Dockerfile`,
> `docker-compose.yml`, `tests/`) e a bateria de testes passa, mas **nunca foi corrido contra um servidor Plex
> real**. Todos os passos abaixo funcionam. Os passos 0 a 3 (falar com o admin, obter o token, verificar a
> escrita de playlists) continuam a ser os que decidem se vale a pena continuar, e o passo 5 começa
> deliberadamente em `DRY_RUN=true`.

## Pré-requisitos

| Requisito                          | Versão      | Notas                                                                          |
| ---------------------------------- | ----------- | ------------------------------------------------------------------------------ |
| Docker                             | recente     | Com `docker compose` v2 (subcomando, não o binário `docker-compose` antigo)    |
| Conta Plex                         | —           | Com Watchlist e com acesso ao servidor partilhado                              |
| Servidor Plex com séries           | —           | Biblioteca de séries com o agente `Plex TV Series`                             |
| Python 3.12 + `ruff` + `pytest`    | 3.12        | Só para desenvolver e correr testes localmente; o container é autossuficiente   |

Para desenvolvimento local (opcional, o container não precisa disto):

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt   # inclui requirements.txt + ruff + pytest
chmod +x .claude/hooks/*.sh           # ver "Preparar o ambiente" em contributing.md
```

O `chmod` só interessa a quem desenvolva com os hooks do `.claude/`: sem o bit de execução, um hook sai com
código 126 e **falha aberto**. A explicação está em
[`contributing.md`](./contributing.md#preparar-o-ambiente).

## Passo 0 — Tentar resolver sem código

Antes de tudo, pedir ao admin do servidor os ajustes do **Anexo B** da [spec](../specs/spec-plex-pendentes.md),
em `Settings > Server > Library`:

- `Weeks to consider for On Deck and Continue Watching`: subir de 16 (default) para 104
- Máximo de séries no Continue Watching: subir acima do número de séries seguidas
- Confirmar que a opção de incluir estreias de temporada está ligada

**Se isto resolver, parar aqui e não instalar nada.** Uma checkbox no servidor é melhor do que um container a
correr. A contrapartida do lado do admin é um Continue Watching mais lento a carregar — é dele a decisão.

## Passo 1 — Confirmar o agente de metadados

Pedir ao admin para confirmar que a biblioteca de séries usa o agente **`Plex TV Series`**.

Isto não é opcional. O emparelhamento entre a Watchlist e a biblioteca é feito por GUID global
(`plex://show/...`), e é esse agente que faz com que os itens locais tenham o mesmo GUID que os itens do
*Discover*. Com agentes antigos ou de terceiros a Watchlist nem sequer traz conteúdo do servidor, e o script
ficaria com uma playlist permanentemente vazia. O sintoma exato está tratado no
[diagnóstico de arranque](#o-diagnóstico-de-arranque) do Passo 5, mas é muito melhor confirmar antes.

## Passo 2 — A verificação de 2 minutos

**Fazer isto antes de escrever ou instalar código.** É a única coisa que pode invalidar todo o projeto.

1. Na app do Plex, ligado ao servidor partilhado, criar **à mão** uma playlist com um episódio qualquer.
2. Fechar a app e reabrir.
3. Confirmar que a playlist continua lá.

As playlists no Plex são **por utilizador** — ao contrário das collections, que são por servidor, cada membro
cria as suas. O modelo de permissões está a favor. Mas as playlists são *guardadas* no servidor do admin, e é
por isso que vale confirmar que o caminho de escrita funciona antes de construir por cima dele.

Se a playlist não persistir, este projeto não tem destino de escrita. Não continuar.

Consequência a ter presente mesmo quando funciona: **se perderes acesso ao servidor, a playlist vai com ele.**
Ver [ADR-008](../decisions/adr-008-destino-playlist-vs-lists.md) para a alternativa (as *lists* de conta).

## Passo 3 — Obter o token de conta

O script precisa de um **token de conta** Plex, não de um token de servidor. Esta distinção é a fonte de erro
número um do setup.

O token de conta autentica contra o `plex.tv` e é o que dá acesso à Watchlist
(`account.watchlist(libtype="show")`). Um token de acesso de servidor autentica contra um Plex Media Server
específico e **não serve** para ler a Watchlist — o script falharia logo no passo 2 do algoritmo.

**Cuidado com o Anexo A da spec.** O procedimento descrito lá (abrir um episódio → `Get Info` → `View XML` e
ler o `X-Plex-Token` do URL) devolve tipicamente o token de acesso **daquele servidor**, não o token de conta.
Seguido à letra, dá o token errado.

### Procedimento correto

Fazer o `View XML` a partir de um item do **catálogo Plex** (`Movies & Shows` / Discover) ou de uma página de
conta, não de um item de um servidor pessoal:

1. Login em `app.plex.tv`.
2. Ir a `Movies & Shows` (o catálogo da Plex, não uma biblioteca do servidor).
3. Abrir um título, menu de contexto → `Get Info` → `View XML`.
4. O parâmetro `X-Plex-Token` no URL da página que abre é o token de conta.

Alternativa, uma única vez, se o passo acima for ambíguo: autenticar com credenciais para **extrair** o token
e depois usar só o token.

```python
from plexapi.myplex import MyPlexAccount

account = MyPlexAccount("utilizador@exemplo.pt", "password")
print(account.authenticationToken)
```

Não deixar as credenciais em nenhum ficheiro — correr isto interativamente, copiar o token e esquecer a
password. A spec é explícita na recomendação: **ficar pelo token**, não configurar o script com
`PLEX_USERNAME` / `PLEX_PASSWORD`. Reautenticar duas vezes por ano é pouco preço por não guardar a password da
conta num ficheiro.

### Validação do token

O script valida o token no arranque, antes de qualquer outra coisa:

1. `MyPlexAccount(token=...)` tem de resolver `username` / `email`.
2. `account.watchlist(...)` tem de responder.

Se qualquer uma destas falhar, é **erro de configuração** — `ERROR`, notificação com `kind="config"`, código de
saída 4 — e não erro transitório. Esta distinção é deliberada: um token errado tratado como transitório dá
silêncio infinito e o utilizador nunca sabe que o setup está mal.

### Segurança do token

- O token é equivalente a uma password de conta.
- Vive no `.env`, que está no `.gitignore`. Nunca commitar.
- Nunca aparece nos logs: o script aplica um filtro que substitui `X-Plex-Token=<valor>` por
  `X-Plex-Token=***` em tudo o que regista, incluindo mensagens de exceção, e nunca regista o valor de
  `PLEX_TOKEN` nem truncado. No arranque escreve apenas `token: presente (N caracteres)`.
- O logger do `plexapi` nunca sobe acima de `WARNING`, nem com `LOG_LEVEL=DEBUG`: ele constrói URLs com
  `?X-Plex-Token=...` e o `docker logs` não é sítio para guardar um token.

## Passo 4 — Preencher o `.env`

```bash
cp .env.example .env
$EDITOR .env
```

Mínimo viável:

```bash
PLEX_TOKEN=<o token de conta obtido no passo 3>
PLEX_SERVER_NAME=<nome do servidor, exatamente como aparece na app>
```

Notas que evitam idas e voltas:

- **`PLEX_SERVER_NAME` é sempre obrigatório**, mesmo com `PLEX_BASEURL` definido. É por este nome que o script
  resolve o access token daquele servidor (`account.resource(nome)`). `PLEX_BASEURL` é um **override do URL de
  ligação**, não um substituto.
- **`PLEX_BASEURL`** vale a pena se a ligação estiver a passar pelo relay da Plex (lento). Pôr o IP local:
  `http://192.168.1.10:32400`.
- **`TV_LIBRARY`** aceita **lista separada por vírgulas** — `TV Shows,Anime`. Se ficar vazio, o script
  autodeteta todas as secções de tipo `show`. Um nome que não exista no servidor é erro de configuração
  (código 4), de propósito: é um typo e tem de ser visível.
- **`PLAYLIST_NAME`** tem default `Pendentes (auto)`. Não usar `Pendentes` sem sufixo — se já existir uma
  playlist com esse nome feita à mão, o script apropria-se dela e remove o que lá estiver.

A tabela completa de variáveis, com defaults e regras de parsing, está no
[README](../../README.md#configuração) e comentada em [`.env.example`](../../.env.example).

## Passo 5 — O primeiro arranque, em modo seco

**Nunca arrancar a primeira vez com escrita ativa.** `DRY_RUN=true` calcula tudo, regista exatamente o que
adicionaria, removeria ou apagaria, e não executa nenhuma escrita.

```bash
DRY_RUN=true docker compose up
```

Melhor ainda, para ver o motivo de cada decisão série a série:

```bash
LOG_LEVEL=DEBUG DRY_RUN=true docker compose up
```

### O diagnóstico de arranque

O script é obrigado a registar, na primeira iteração (spec §5.2), os totais de emparelhamento em `INFO`:

- nº de séries na Watchlist
- nº emparelhadas com a biblioteca
- nº não emparelhadas

Depois vem a linha de resumo da iteração:

```
2026-07-24T14:03:11Z INFO  [pendentes] resumo: watchlist=31 emparelhadas=28 pendentes=6 playlist=6 +1 -2 duracao=4.2s
```

Leitura dos campos: `watchlist` = séries lidas da Watchlist; `emparelhadas` = as que têm correspondência na
biblioteca; `pendentes` = **número de séries que contribuíram com um episódio** (não número de episódios não
vistos); `playlist` = tamanho do conjunto desejado; `+N -M` = adições e remoções previstas; `duracao` =
tempo da iteração.

### O que confirmar antes de ativar a escrita

- [ ] O bloco de arranque mostra o servidor, as bibliotecas resolvidas, o intervalo, `DRY_RUN` e
      `token: presente (N caracteres)` — e **nunca** o token.
- [ ] `watchlist=` bate com o número de séries que tens na Watchlist. Se for menor, algo truncou.
- [ ] `emparelhadas=` é próximo de `watchlist=`. Séries que ainda não estão no servidor não emparelham, e isso
      é **normal e esperado** — log `INFO`, nunca `ERROR`.
- [ ] `pendentes=` faz sentido: é o número de séries com algo por ver, não o total de episódios.
- [ ] As linhas `+ adicionado` / `- removido` apontam para os episódios que esperavas, com título e `SxxEyy`.
- [ ] Não há `WARNING` nem `ERROR` inesperados.

### Se `emparelhadas=0` com uma Watchlist não vazia

O script emite um `WARNING` explícito a apontar para a causa provável: **a biblioteca não usa o agente
`Plex TV Series`**. Com agentes antigos ou de terceiros a Watchlist não suporta conteúdo do servidor e nenhum
GUID coincide.

Este aviso existe porque sem ele o sintoma é uma playlist permanentemente vazia sem erro nenhum —
indistinguível de "não tenho nada para ver". Ação: voltar ao [Passo 1](#passo-1--confirmar-o-agente-de-metadados)
e falar com o admin.

Neste caso o script **não toca na playlist**: uma leitura que devolve zero emparelhadas com uma Watchlist não
vazia é tratada como falha silenciosa, não como estado real. Apagar a playlist do utilizador por causa de um
agente de metadados mal configurado seria destrutivo e não está permitido.

Outras leituras possíveis do diagnóstico estão na tabela sintoma → causa → ação em
[`operations.md`](./operations.md).

## Passo 6 — Ativar a escrita

Quando o modo seco estiver a dizer a coisa certa:

```bash
docker compose up -d
docker compose logs -f
```

Confirmar na app do Plex que a playlist apareceu com os episódios previstos.

Depois, o teste que valida o desenho: **correr uma segunda iteração sem mudar nada**. A linha esperada é
`sem alterações`, e não deve haver nenhuma escrita. Se houver, há algo a oscilar — ver
[`operations.md`](./operations.md).

### Fixar a playlist (opcional)

Fixar a playlist na barra lateral ou no ecrã inicial funciona e sobrevive a alterações de conteúdo, porque a
reconciliação é in loco e preserva o `ratingKey`. A **única** exceção é quando não há nada pendente e a
playlist é apagada — aí o pin quebra. Ver os avisos conhecidos no [README](../../README.md#avisos-conhecidos).

## Passo 7 — Notificações (opcional)

Definir `NOTIFY_WEBHOOK_URL` para receber um POST em erro de **autenticação** e de **configuração** — e só
nesses dois casos. Erros transitórios nunca notificam: ao primeiro corte de rede às três da manhã desliga-se
as notificações e perdem-se as que importam.

```json
{ "level": "error", "kind": "auth", "message": "Token inválido (401). Regenerar e reiniciar.", "host": "plex-pendentes" }
```

O campo `kind` é um de `auth`, `auth-suspeita`, `config` — pensado para uma automação do Home Assistant
discriminar por ele.

## Manutenção prevista

Uma só: **regenerar o token quando expirar**. Os tokens do Plex não expiram por calendário, mas há relatos de
invalidação periódica. O procedimento está em [`operations.md`](./operations.md).
