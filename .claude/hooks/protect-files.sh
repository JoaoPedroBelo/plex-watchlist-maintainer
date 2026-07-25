#!/bin/bash
# protect-files.sh — Block edits to secret-bearing and source-of-truth files
# Prevents Claude from modifying files that should only ever change by hand

# Require jq for JSON parsing
if ! command -v jq &>/dev/null; then
  echo "Warning: jq not found, skipping file protection check." >&2
  exit 0
fi

INPUT=$(cat)
FILE_PATH=$(echo "$INPUT" | jq -r '.tool_input.file_path // empty')

if [ -z "$FILE_PATH" ]; then
  exit 0
fi

# .env.example is the documented template and is meant to be edited
case "$FILE_PATH" in
  *.env.example|*.env.sample|*.env.template) exit 0 ;;
esac

# Any real environment file carries the Plex account token
if [[ "$FILE_PATH" == *".env" ]] || [[ "$FILE_PATH" == *".env."* ]]; then
  echo "Blocked: $FILE_PATH holds the Plex account token. Document the variable in .env.example and let the user fill in the real value." >&2
  exit 2
fi

PROTECTED_PATTERNS=(
  ".git/"
  "docker-compose.override.yml"
  "docs/specs/spec-plex-pendentes.md"
)

for pattern in "${PROTECTED_PATTERNS[@]}"; do
  if [[ "$FILE_PATH" == *"$pattern"* ]]; then
    echo "Blocked: $FILE_PATH matches protected pattern '$pattern'. This file should not be modified by Claude." >&2
    if [[ "$pattern" == "docs/specs/spec-plex-pendentes.md" ]]; then
      echo "The spec is the source of truth. Record any divergence in docs/specs/correcoes-aplicadas.md instead, and only edit the spec after the user says so explicitly." >&2
    fi
    exit 2
  fi
done

exit 0
