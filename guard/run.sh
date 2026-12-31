#!/bin/sh
# Start hook.py with a working Python 3. Windows has `python` or `py`, and `python3` there may be
# the Microsoft Store stub (WindowsApps) that only opens the Store. Before 3.8, os.path.realpath on Windows
# does not follow symlinks, so a link would get past the guards.
hook="${0%/*}/hook.py"
for p in python3 python py; do
  path=$(command -v "$p" 2>/dev/null) || continue
  case "$OS:$p:$path" in
    Windows_NT:*|*:python3:*WindowsApps*|*:python:*|*:py:*)
      "$p" -c 'import os, sys; sys.exit(sys.version_info < ((3, 8) if os.name == "nt" else (3, 6)))' >/dev/null 2>&1 || continue ;;
  esac
  exec "$p" "$hook" "$@"
done
echo '{"systemMessage": "[agent-harness] no Python 3.6+ (Windows: 3.8+) found (python3, python, py): guards are OFF"}'
exit 0
