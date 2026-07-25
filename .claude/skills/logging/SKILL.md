---
name: logging
description: Convenções de logging do Plex Pendentes — formato literal da spec §10, timestamps UTC, filtro de mascaramento do X-Plex-Token, o que vai em cada nível, a linha de resumo greppável e a regra de nunca elevar o logger plexapi.
user-invocable: false
---

# Logging — OBRIGATÓRIO

**O `docker logs` é a única interface de observabilidade deste projeto. Não há ficheiros de log, não há volume, não há rotação para manter, não há base de dados.** Se não estiver no stdout, não aconteceu.

E o corolário: **um container silencioso é indistinguível de um container morto.** Toda a iteração deixa uma linha `resumo:`, mesmo quando falha, mesmo quando nada muda.

## Regra dura: nunca registar o token

Isto é obrigatório e é fácil de errar. O `python-plexapi` constrói URLs com `?X-Plex-Token=...`. Se o logger dele for ativado em DEBUG, o token vai para os logs em texto limpo — e o `docker logs` não é sítio para guardar um token de conta.

- **Não elevar o logger `plexapi` acima de WARNING**, nem mesmo com `LOG_LEVEL=DEBUG`.
- **Aplicar um filtro de mascaramento ao handler**, não a chamadas individuais: substituir qualquer ocorrência de `X-Plex-Token=<valor>` por `X-Plex-Token=***` em tudo o que for registado, **incluindo mensagens de exceção e stack traces**. Uma exceção não tratada tem de sair mascarada.
- **Nunca registar o valor de `PLEX_TOKEN`**, nem truncado, nem o número de caracteres iniciais. No arranque, apenas `token: presente (N caracteres)`.
- **Nunca `print()`** — contorna o filtro por definição.

```python
import logging
import re

TOKEN_PATTERN = re.compile(r"(X-Plex-Token=)[^&\s\"']+", re.IGNORECASE)


class RedactTokenFilter(logging.Filter):
    """Mascara o token em tudo o que passa pelo handler, incluindo excecoes."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = TOKEN_PATTERN.sub(r"\1***", record.msg)
        if record.args:
            record.args = tuple(
                TOKEN_PATTERN.sub(r"\1***", a) if isinstance(a, str) else a for a in record.args
            )
        return True
```

O filtro tem de estar no **handler** (aplica-se a tudo, incluindo o que o `plexapi` emita em WARNING), e a formatação de exceções tem de passar por ele. Um filtro só no logger da aplicação deixa passar tudo o que venha de bibliotecas.

```python
logging.getLogger("plexapi").setLevel(logging.WARNING)  # NUNCA acima disto
```

## Formato

Uma linha por evento. Nada de blocos multi-linha, exceto stack traces.

```
2026-07-24T14:03:11Z INFO  [pendentes] mensagem
```

- **Timestamps em UTC.** O sufixo `Z` obriga a isso — não é a hora local do container. Um `Z` numa hora local é uma mentira que estraga qualquer correlação futura.
- Nível alinhado a 5 caracteres (`INFO ` com espaço), para as colunas ficarem legíveis num `docker logs`.
- Prefixo fixo `[pendentes]`.
- **Mensagens em português**, com os literais da spec (`sem alteracoes`).

```python
from datetime import datetime, timezone


class UtcFormatter(logging.Formatter):
    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        return datetime.fromtimestamp(record.created, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


formatter = UtcFormatter("%(asctime)s %(levelname)-5s [pendentes] %(message)s")
```

## O que registar em cada nível

**INFO** — o normal, tem de dar para acompanhar sem ruído:

- Arranque: versão do script, versão do `plexapi`, servidor, bibliotecas resolvidas, intervalo, `DRY_RUN`, e os valores de configuração efetivamente em uso
- Diagnóstico de arranque (§5.2): totais de emparelhamento
- Uma linha de resumo por iteração
- Alterações efetivas: `+ adicionado`, `- removido`, com título e SxxEyy
- `sem alteracoes` quando o conjunto coincide
- `outra execucao em curso, a sair` quando o lock está tomado

**WARNING** — funciona, mas alguém devia saber:

- Erro transitório e nova tentativa, **com o nº da tentativa** (`tentativa 2/3`)
- Série duplicada na biblioteca, com a secção de cada candidato
- Zero séries emparelhadas
- Episódio sem data de estreia
- Iteração acima de 60 s
- Falha do webhook de notificação (nunca fatal)
- Reconciliação abortada por falha na avaliação de séries
- Primeira iteração com conjunto desejado vazio: `playlist vazia confirmada na proxima iteracao`

**ERROR** — precisa de ação humana:

- Autenticação falhada
- Configuração inválida
- Playlist smart, ou mais do que uma playlist com o mesmo título (com os `ratingKey` envolvidos)
- Exceção inesperada, com stack trace

**DEBUG** — o modo de desenvolvimento, para responder a "porque é que esta série não está lá":

- Por cada série da Watchlist, uma linha com: título, GUID, método de emparelhamento usado, `ratingKey` encontrado, total de episódios, nº não vistos, episódio mais alto visto, episódio escolhido, e **motivo da exclusão quando não entra**
- Conjuntos desejado e atual antes da reconciliação
- Nº de chamadas à API e duração de cada fase
- Nº de páginas e de itens lidos da watchlist (observabilidade permanente da paginação)

**O motivo da exclusão é o campo mais importante do DEBUG.** Sem ele, "a minha série não aparece" obriga a ler código; com ele, uma linha responde. Motivos literais a usar:

- `sem episodios nao vistos`
- `sem episodios pendentes acima do ultimo visto`
- `onDeck <SxxEyy> abaixo do ultimo visto, descartado`
- `nao emparelhada: guid sem correspondencia nas seccoes configuradas`
- `emparelhada fora das seccoes configuradas`

Nota: o campo "episódio mais alto visto" **não** é exclusivo do DEBUG — por causa do achado A1 é calculado sempre, em todos os níveis. Em DEBUG o número de chamadas à API é maior por desenho.

## Instrumentação das chamadas à API

O `plexapi` não expõe contador de chamadas, e a via óbvia (subir o logger dele) está proibida. Contar envolvendo a `requests.Session` usada pelo `PlexServer`/`MyPlexAccount` com um hook de resposta, mantendo o logger `plexapi` em WARNING e o filtro de redacção aplicado a tudo.

## Linha de resumo — uma por iteração

Formato fixo e greppável, para dar para acompanhar meses de histórico com um `grep`.

**Iteração concluída:**

```
resumo: watchlist=31 emparelhadas=28 pendentes=6 playlist=6 +1 -2 duracao=4.2s
```

```python
log.info(
    "resumo: watchlist=%d emparelhadas=%d pendentes=%d playlist=%d +%d -%d duracao=%.1fs",
    n_watchlist,
    n_matched,
    n_pending,
    n_playlist,
    len(to_add),
    len(to_remove),
    elapsed,
)
```

**`pendentes` é o número de SÉRIES que contribuíram com um episódio**, não o número de episódios não vistos. Uma leitura literal do passo 5c da spec registaria centenas neste campo e destruiria a comparabilidade histórica que a linha existe para garantir. O conjunto de episódios não vistos de uma série chama-se `nao_vistos` no código, nunca `pendentes`.

Invariantes aritméticas: `emparelhadas <= watchlist` e `pendentes <= emparelhadas`.

**Iteração não concluída** — numa iteração falhada nenhum daqueles números existe, por isso há uma segunda linha canónica, mantendo o prefixo `resumo:` para o `grep` continuar a funcionar:

```
resumo: estado=falha motivo=servidor-inacessivel tentativas=3 duracao=95.1s
resumo: estado=espera-auth restante=6h
```

**Durante a espera longa de auth, emitir uma linha de vida por `INTERVAL_MINUTES` (ou por hora)**, sem repetir a notificação. Seis horas de silêncio contradizem diretamente a razão de existir da linha de resumo.

## Sinal de vida

- Linha de resumo em **todas** as iterações, mesmo quando nada muda e mesmo quando falha.
- Escrever o timestamp da última iteração com sucesso em `/tmp/last_success`. **Só iterações concluídas com sucesso escrevem o ficheiro**: `DRY_RUN` conta como sucesso; iteração falhada e espera de auth **não** escrevem.
- O `HEALTHCHECK` é um script Python dentro da imagem que lê `INTERVAL_MINUTES` em runtime e falha se `/tmp/last_success` tiver mais de `3 x INTERVAL_MINUTES`. Ficheiro ausente durante o `start_period` não é unhealthy.
- O ficheiro é efémero e **não constitui estado**: se desaparecer, o script funciona igual.

## Notificações

Só em erro de **autenticação** e de **configuração**. Payload JSON, consumível pelo Home Assistant:

```json
{ "level": "error", "kind": "auth", "message": "Token inválido (401). Regenerar e reiniciar.", "host": "plex-pendentes" }
```

```json
{ "level": "error", "kind": "config", "message": "INTERVAL_MINUTES tem de ser um inteiro >= 1 (valor recebido: 'seis').", "host": "plex-pendentes" }
```

- O campo `kind` discrimina a automação do lado do Home Assistant: `auth`, `config`, `auth-suspeita`. O `message` de `config` identifica sempre a variável em causa.
- **Nunca notificar erros transitórios.** No primeiro corte de rede às três da manhã desliga-se as notificações e perdem-se as que importam.
- **Timeout curto (5 s de connect e de read), no máximo 2 tentativas.** O POST é ele próprio uma chamada de rede: um `requests` sem timeout com um Home Assistant inacessível bloqueia o loop indefinidamente.
- Falha do webhook: WARNING, **nunca fatal**.
- A flag de "já notifiquei" é marcada **só quando o POST devolve 2xx**, nunca ao tentar — senão uma falha do webhook faz o utilizador nunca receber a única notificação que existe. Limitar as retentativas por hora para não martelar.
- A flag vive **em memória**, logo reinicia com o container: um reinício pode gerar uma segunda notificação. Limitação aceita e documentada.

## Checklist antes de considerar o trabalho concluído

- [ ] Nenhum `print(` em `main.py`
- [ ] Logger `plexapi` em WARNING, verificado no código
- [ ] Filtro de mascaramento no handler, com um teste que lhe passa uma mensagem com token e verifica que sai `***`
- [ ] Um teste que verifica que o timestamp é UTC e termina em `Z`
- [ ] Linha `resumo:` emitida no caminho de sucesso **e** no caminho de falha
- [ ] Motivo da exclusão em DEBUG para cada série que não entra
- [ ] `/tmp/last_success` escrito só no sucesso
