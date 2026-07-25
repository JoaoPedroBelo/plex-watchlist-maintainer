#!/bin/bash
# format-on-edit.sh — Auto-format Python files after Claude edits them
# Runs ruff format and ruff check --fix on the edited file to keep style consistent

# Require jq for JSON parsing
if ! command -v jq &>/dev/null; then
  exit 0
fi

INPUT=$(cat)
FILE_PATH=$(echo "$INPUT" | jq -r '.tool_input.file_path // empty')

if [ -z "$FILE_PATH" ]; then
  exit 0
fi

# ruff is the only formatter/linter in this project. It is normally installed inside the
# project virtualenv, and hooks run in a non-interactive shell that has not activated it,
# so the venv is checked before giving up.
RUFF="${CLAUDE_PROJECT_DIR:-.}/.venv/bin/ruff"
if command -v ruff &>/dev/null; then
  RUFF="ruff"
elif [ ! -x "$RUFF" ]; then
  echo "[format-on-edit] ruff not found (neither on PATH nor in .venv/bin) — nothing formatted" >&2
  exit 0
fi

# Only format Python sources
case "$FILE_PATH" in
  *.py)
    [ -f "$FILE_PATH" ] || exit 0
    "$RUFF" format "$FILE_PATH" 2>/dev/null
    "$RUFF" check --fix "$FILE_PATH" 2>/dev/null
    ;;
esac

exit 0
