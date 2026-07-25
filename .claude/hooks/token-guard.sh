#!/bin/bash
# token-guard.sh — Block Bash commands that could leak the Plex account token
# Checks the command for attempts to print .env, dump the environment, or inline the token

# Require jq for JSON parsing
if ! command -v jq &>/dev/null; then
  echo "Warning: jq not found, skipping token guard check." >&2
  exit 0
fi

INPUT=$(cat)
COMMAND=$(echo "$INPUT" | jq -r '.tool_input.command // empty')

if [ -z "$COMMAND" ]; then
  exit 0
fi

# Readers that would put file contents straight into the transcript
SECRET_READERS="(cat|bat|less|more|head|tail|nl|strings|xxd|od|awk|sed|grep|rg)"

# Block reading the real .env — the example/template files are safe and stay allowed
if echo "$COMMAND" | grep -qE "$SECRET_READERS[^|;&]*\.env([^.a-zA-Z]|$)"; then
  if ! echo "$COMMAND" | grep -qE '\.env\.(example|sample|template)'; then
    echo "Blocked: .env holds the Plex account token and must never be printed. Read .env.example instead, or check a single key with 'docker compose config --no-interpolate'." >&2
    exit 2
  fi
fi

# Block dumping the whole environment
if echo "$COMMAND" | grep -qE '(^|[;&|]\s*)(env|printenv)(\s|$)'; then
  echo "Blocked: 'env' and 'printenv' dump PLEX_TOKEN into the transcript. Check a specific non-secret variable instead (echo \"\$INTERVAL_MINUTES\")." >&2
  exit 2
fi

# Block reaching the environment from inside the container
if echo "$COMMAND" | grep -qE 'exec[^|;&]*(env|printenv|\.env)'; then
  echo "Blocked: reading the environment inside the container exposes PLEX_TOKEN. Use 'docker compose logs' to diagnose instead." >&2
  exit 2
fi

# Block any command that carries a token literal
if echo "$COMMAND" | grep -qiE 'X-Plex-Token\s*[=:]\s*[^*\s'"'"'"]'; then
  echo "Blocked: the command contains a literal X-Plex-Token value. Redact it as 'X-Plex-Token=***' before running anything." >&2
  exit 2
fi

if echo "$COMMAND" | grep -qE 'PLEX_TOKEN\s*=\s*[^$*\s'"'"'"]'; then
  echo "Blocked: never inline PLEX_TOKEN on the command line — it lands in the shell history and in the transcript. Put it in .env and let docker compose read it." >&2
  exit 2
fi

# 'docker compose logs' is WARNED, not blocked. Decision: main.py applies a redaction
# filter to everything it writes to stdout (spec §10), so the logs are safe by design and
# blocking the single most useful diagnostic command would be far too aggressive. The
# warning exists because a token can still reach stdout if the redaction filter regresses
# or if the plexapi logger is raised above WARNING.
if echo "$COMMAND" | grep -qE 'docker compose[^|;&]*logs'; then
  if ! echo "$COMMAND" | grep -qE '(grep|rg|sed|awk)'; then
    echo "Warning: reading raw container logs. If a token ever appears, the redaction filter regressed — fix it before continuing. Safer: pipe through 'grep -v X-Plex-Token'." >&2
  fi
fi

exit 0
