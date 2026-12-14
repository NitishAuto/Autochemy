#!/usr/bin/env bash
set -u

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PY=""

for cmd in python3.14 python3.13 python3.12 python3.11 python3.10 python3 python; do
    p="$(command -v "$cmd" 2>/dev/null || true)"
    if [[ -n "$p" && -x "$p" ]] && "$p" -c 'import sys, tkinter; raise SystemExit(0 if sys.version_info[:2] >= (3, 10) else 1)' >/dev/null 2>&1; then
        PY="$p"
        break
    fi
done

if [[ -z "$PY" ]]; then
    for p in \
        /opt/homebrew/bin/python3* \
        /usr/local/bin/python3* \
        "$HOME"/miniconda3/bin/python* \
        "$HOME"/anaconda3/bin/python* \
        "$HOME"/miniforge3/bin/python* \
        "$HOME"/.pyenv/shims/python*; do
        if [[ -x "$p" ]] && "$p" -c 'import sys, tkinter; raise SystemExit(0 if sys.version_info[:2] >= (3, 10) else 1)' >/dev/null 2>&1; then
            PY="$p"
            break
        fi
    done
fi

if [[ -z "$PY" ]]; then
    echo "Python 3.10+ with tkinter was not found."
    exit 1
fi

exec "$PY" "$HERE/pre_requisite.py"
