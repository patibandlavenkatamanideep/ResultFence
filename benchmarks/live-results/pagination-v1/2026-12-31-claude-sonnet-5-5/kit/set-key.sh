#!/usr/bin/env bash
# Store the Anthropic API key for the live benchmark in this kit's .env (mode 600).
#
#   bash set-key.sh --clipboard     copy the key first; the clipboard is cleared as soon as it is read
#   bash set-key.sh --from FILE     copy ANTHROPIC_API_KEY from another .env, which is left as it is
#
# The key is never printed or passed on a command line. Only its shape is checked: it must start
# with sk-ant-, and an Admin key (sk-ant-admin...) or a subscription OAuth token (sk-ant-oat...) is
# refused, so nothing is saved. Whether the key works is checked separately, by a request that is not billed.
set -euo pipefail
KIT="$(cd "$(dirname "$0")" && pwd)"
ENV_FILE="$KIT/.env"

case "${1:-}" in
  --clipboard)
    key="$(pbpaste | tr -d '\r\n[:space:]')"
    printf '' | pbcopy  # cleared at once, whether or not the key is accepted
    from=clipboard ;;
  --from)
    src="${2:?usage: bash set-key.sh --from FILE}"
    key="$(sed -n -E 's/^[[:space:]]*(export[[:space:]]+)?ANTHROPIC_API_KEY[[:space:]]*=[[:space:]]*//p' "$src" | tail -n 1 | tr -d '\r"'"'"'[:space:]')"
    from="$src" ;;
  *)
    echo "usage: bash set-key.sh --clipboard | --from FILE" >&2; exit 2 ;;
esac

[ -n "$key" ] || { echo "no key found in $from. Nothing was saved." >&2; exit 1; }
case "$key" in
  sk-ant-admin*) unset key; echo "That is an Admin API key. Use an ordinary API key. Nothing was saved." >&2; exit 1 ;;
  sk-ant-oat*) unset key; echo "That is a Claude subscription (OAuth) token; --bare needs an API key. Nothing was saved." >&2; exit 1 ;;
  sk-ant-*) ;;
  *) unset key; echo "That does not look like an Anthropic API key (sk-ant-...). Nothing was saved." >&2; exit 1 ;;
esac

umask 077
tmp="$(mktemp "$KIT/.env.XXXXXX")"
printf 'ANTHROPIC_API_KEY=%s\n' "$key" > "$tmp"
chmod 600 "$tmp"
mv "$tmp" "$ENV_FILE"
n=${#key}
unset key
echo "saved to $ENV_FILE (mode $(stat -f %Lp "$ENV_FILE"), $n characters, from $from$([ "$from" = clipboard ] && echo '; clipboard cleared'))"
