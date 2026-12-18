#!/bin/sh
# Start claude_hook.py with a working Python 3. Windows has `python` or `py`, and `python3` there may be
# the Microsoft Store stub (WindowsApps) that only opens the Store.
hook="${0%/*}/claude_hook.py"
for p in python3 python py; do
  path=$(command -v "$p" 2>/dev/null) || continue
  case "$p:$path" in
    python3:*WindowsApps*|python:*|py:*)
      "$p" -c 'import sys; sys.exit(sys.version_info < (3, 6))' >/dev/null 2>&1 || continue ;;
  esac
  exec "$p" "$hook" "$@"
done
echo '{"systemMessage": "[agent-harness] no Python 3.6+ found (python3, python, py): guards are OFF"}'
exit 0
