#!/bin/sh
# P3 探针启动器：无 mode 直接 {}；有 mode 才启动 Python。
set -u

self=$0
case "$self" in
  *\\*) self=$(printf '%s' "$self" | tr '\\' '/') ;;
esac
dir=$(CDPATH= cd -- "${self%/*}" && pwd)

form=unknown
prev=
for arg in "$@"; do
  if [ "$prev" = "--form" ]; then form=$arg; fi
  prev=$arg
done

marker=${PROBE_MARKER:-}
lookup=${CLAUDE_PROJECT_DIR:-$PWD}
if [ "${OS:-}" = "Windows_NT" ]; then
  lookup=$(printf '%s' "$lookup" | tr '\\' '/')
fi
d=$lookup
found=
while [ -n "$d" ]; do
  if [ -f "$d/.claude/state/spec-loop/mode.json" ]; then found=1; break; fi
  [ -e "$d/.git" ] && break
  parent=${d%/*}
  [ "$parent" = "$d" ] && break
  d=$parent
done

if [ -z "$found" ]; then
  [ -n "$marker" ] && printf '%s fast-path\n' "$form" >> "$marker"
  while IFS= read -r _line; do :; done
  printf '{}\n'
  exit 0
fi

[ -n "$marker" ] && printf '%s python\n' "$form" >> "$marker"
exec python "$dir/p3_hook.py" "$@"
