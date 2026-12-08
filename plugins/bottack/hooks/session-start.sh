#!/bin/sh
set -eu

# Both clients receive the same routing context; this script never dispatches work.

if [ "${BOTTACK_SESSION_HOOK:-on}" = off ]; then
  exit 0
fi

hook_directory=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
bot_entrypoint="$hook_directory/../skills/bot-mode/SKILL.md"
setup_entrypoint="$hook_directory/../skills/setup-bot/SKILL.md"

if [ ! -r "$bot_entrypoint" ] || [ ! -r "$setup_entrypoint" ]; then
  printf '%s\n' 'An bottack entry skill is missing or unreadable.' >&2
  exit 1
fi

cat "$hook_directory/session-start-context.md"
printf '\n%s\n%s\n' "$bot_entrypoint" "$setup_entrypoint"
