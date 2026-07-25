---
globs: {Dockerfile,docker-compose*.yml,.dockerignore}
---

# Regras de Docker

- **Imagem base `python:3.12-slim`** — sem `alpine` (o `musl` dá dores com wheels) e sem a variante completa. Fixar a tag por dígito de minor, nunca `latest`.
- **Utilizador não-root** — criar um utilizador dedicado no Dockerfile e `USER` antes do `ENTRYPOINT`. O script só precisa de rede de saída e de escrever `/tmp/last_success`.
- **Versão do plexapi fixada** — `plexapi==4.18.2` no `requirements.txt`, resultado de `pip freeze`. Sem intervalos, sem `~=`, sem `latest`. Alterar a versão exige ADR.
- **Sem cron.** O loop vive no entrypoint: executar, dormir `INTERVAL_MINUTES`, repetir. Menos peças, menos a falhar.
- **`restart: unless-stopped`** no compose. Uma paragem manual mantém-se manual.
- **Sinais tratados** — o Python é PID 1 e por omissão **ignora SIGTERM**. Instalar handlers para SIGTERM e SIGINT que ponham uma flag de paragem, e dormir em fatias curtas (`threading.Event().wait(...)` em blocos de 5-30 s) em vez de `time.sleep(6h)`. Acrescentar `init: true` no compose como rede de segurança.
- **Limites de log obrigatórios** — sem isto os logs crescem indefinidamente:
  ```yaml
  logging:
    driver: json-file
    options: { max-size: "10m", max-file: "3" }
  ```
- **`HEALTHCHECK` como script Python dentro da imagem**, não como expressão inline: o intervalo vem de `os.environ["INTERVAL_MINUTES"]` em runtime e a instrução `HEALTHCHECK` é estática na imagem. Falha se `/tmp/last_success` tiver mais de `3 x INTERVAL_MINUTES`.
- **`start_period` no compose** >= duração da primeira iteração. Ficheiro ausente durante o `start_period` **não** é unhealthy — só iterações concluídas com sucesso escrevem `/tmp/last_success` (`DRY_RUN` conta como sucesso; iteração falhada e espera de auth não escrevem).
- **O token só por variável de ambiente**, lida de `.env` pelo compose. Nunca `ENV PLEX_TOKEN=`, nunca `ARG`, nunca um ficheiro copiado — qualquer uma das três fixa o segredo numa layer da imagem para sempre.
- **`.env` no `.gitignore` e no `.dockerignore`** — nunca entra no build context.
- **Sem volumes de dados.** Não há estado persistente: nem base de dados, nem cache, nem ficheiros de domínio. `/tmp/last_success` é efémero por desenho.
- **Sem portas expostas.** O script é um cliente, não um servidor. Nada de `ports:`.
- **`.dockerignore`** cobre `.git/`, `.claude/`, `docs/`, `tests/`, `__pycache__/`, `.venv/`, `*.env` — a imagem leva `main.py` e `requirements.txt` e mais nada.
