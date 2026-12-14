#!/bin/sh

set -u

SCRIPT_PATH="$0"
case "$SCRIPT_PATH" in
    */*) SCRIPT_DIR="${SCRIPT_PATH%/*}" ;;
    *) SCRIPT_DIR="." ;;
esac
ROOT="$(cd -- "$SCRIPT_DIR" 2>/dev/null && pwd)"
if [ -z "$ROOT" ]; then
    ROOT="$(pwd)"
fi

USER_DATA="$ROOT/AutoChemy_User_Data"
OS_NAME="$(uname -s 2>/dev/null || echo Unix)"
CFG="$USER_DATA/.autochemy_ready_${OS_NAME}"
REQ="$ROOT/requirements.txt"
LOG_FILE="$USER_DATA/autochemy_launch.log"

mkdir -p "$USER_DATA"

notify_error() {
    msg="$1"
    printf '%s\n' "$msg" >&2
    if [ ! -t 0 ]; then
        if [ "$OS_NAME" = "Darwin" ] && command -v osascript >/dev/null 2>&1; then
            osascript -e 'on run argv' -e 'display alert "AutoChemy" message (item 1 of argv) as critical' -e 'end run' "$msg" >/dev/null 2>&1 || true
        elif command -v zenity >/dev/null 2>&1; then
            zenity --error --title="AutoChemy" --text="$msg" >/dev/null 2>&1 || true
        elif command -v kdialog >/dev/null 2>&1; then
            kdialog --error "$msg" --title "AutoChemy" >/dev/null 2>&1 || true
        elif command -v xmessage >/dev/null 2>&1; then
            xmessage -center "$msg" >/dev/null 2>&1 || true
        fi
    fi
}

ask_yes_no() {
    prompt="$1"
    if [ -t 0 ]; then
        printf '%s [y/N] ' "$prompt"
        IFS= read -r answer || return 1
        case "$answer" in
            y|Y|yes|Yes|YES) return 0 ;;
            *) return 1 ;;
        esac
    fi
    if [ "$OS_NAME" = "Darwin" ] && command -v osascript >/dev/null 2>&1; then
        osascript -e 'on run argv' -e 'display dialog (item 1 of argv) with title "AutoChemy" buttons {"Cancel", "Install"} default button "Install"' -e 'end run' "$prompt" >/dev/null 2>&1 && return 0 || return 1
    elif command -v zenity >/dev/null 2>&1; then
        zenity --question --title="AutoChemy" --text="$prompt" >/dev/null 2>&1 && return 0 || return 1
    elif command -v kdialog >/dev/null 2>&1; then
        kdialog --yesno "$prompt" --title "AutoChemy" >/dev/null 2>&1 && return 0 || return 1
    fi
    return 0
}

python_ok_basic() {
    py="$1"
    [ -n "$py" ] && [ -x "$py" ] || return 1
    "$py" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 10) else 1)' >/dev/null 2>&1
}

python_has_tk() {
    py="$1"
    python_ok_basic "$py" || return 1
    "$py" -c 'import tkinter' >/dev/null 2>&1
}

python_has_deps() {
    py="$1"
    "$py" -c 'import tkinter, pandas, numpy, matplotlib, PIL, ase' >/dev/null 2>&1
}

add_candidate() {
    cand="$1"
    [ -n "$cand" ] && [ -x "$cand" ] || return 0
    case "$SEEN_CANDIDATES" in
        *"|$cand|"*) return 0 ;;
    esac
    SEEN_CANDIDATES="${SEEN_CANDIDATES}${cand}|"
    printf '%s\n' "$cand" >> "$CAND_FILE"
}

build_candidate_list() {
    CAND_FILE="$USER_DATA/.py_candidates.$$"
    : > "$CAND_FILE"
    SEEN_CANDIDATES="|"

    add_candidate "$ROOT/.venv/bin/python"
    add_candidate "$ROOT/.venv/bin/python3"

    for cmd in python3.14 python3.13 python3.12 python3.11 python3.10 python3 python; do
        p="$(command -v "$cmd" 2>/dev/null || true)"
        [ -n "$p" ] && add_candidate "$p"
    done

    # Standard directories often omitted from PATH in desktop / file-manager launches.
    for dir in \
        "/opt/homebrew/bin" \
        "/usr/local/bin" \
        "/home/linuxbrew/.linuxbrew/bin" \
        "$HOME/.pyenv/shims" \
        "$HOME/.local/bin" \
        "$HOME/miniforge3/bin" \
        "$HOME/mambaforge/bin" \
        "$HOME/miniconda3/bin" \
        "$HOME/anaconda3/bin" \
        "/opt/conda/bin" \
        "/opt/miniforge3/bin" \
        "/opt/mambaforge/bin" \
        "/opt/miniconda3/bin" \
        "/opt/anaconda3/bin" \
        "/usr/bin" \
        "/bin" \
        /Library/Frameworks/Python.framework/Versions/*/bin \
        "$HOME"/.pyenv/versions/*/bin \
        "$HOME"/miniforge3/envs/*/bin \
        "$HOME"/mambaforge/envs/*/bin \
        "$HOME"/miniconda3/envs/*/bin \
        "$HOME"/anaconda3/envs/*/bin \
        /opt/conda/envs/*/bin; do
        [ -d "$dir" ] || continue
        for cmd in python3.14 python3.13 python3.12 python3.11 python3.10 python3 python; do
            add_candidate "$dir/$cmd"
        done
    done
}

PYTHON_CMD=""
PYTHON_NO_TK=""

find_python() {
    build_candidate_list

    # 1) Prefer Python >= 3.10 with tkinter and all required dependencies already installed.
    while IFS= read -r line; do
        if python_ok_basic "$line" && python_has_deps "$line"; then
            PYTHON_CMD="$line"
            rm -f "$CAND_FILE"
            return 0
        fi
    done < "$CAND_FILE"

    # 2) Otherwise pick the first Python >= 3.10 with tkinter.
    while IFS= read -r line; do
        if python_has_tk "$line"; then
            PYTHON_CMD="$line"
            rm -f "$CAND_FILE"
            return 0
        fi
    done < "$CAND_FILE"

    # 3) Record if Python >= 3.10 exists without tkinter for an actionable error message.
    while IFS= read -r line; do
        if python_ok_basic "$line"; then
            PYTHON_NO_TK="$line"
            break
        fi
    done < "$CAND_FILE"

    rm -f "$CAND_FILE"
    return 1
}

tk_missing_hint() {
    py="$1"
    if [ "$OS_NAME" = "Darwin" ]; then
        printf '%s\n' "Python ($py) was found, but Tkinter is not installed for it.
Install Tk support for Homebrew Python (e.g. 'brew install python-tk@3.12') or install Python from https://www.python.org/downloads/."
    elif [ -f /etc/debian_version ]; then
        printf '%s\n' "Python ($py) was found, but Tkinter is missing.
Run: sudo apt update && sudo apt install -y python3-tk python3-venv"
    elif [ -f /etc/fedora-release ] || [ -f /etc/redhat-release ]; then
        printf '%s\n' "Python ($py) was found, but Tkinter is missing.
Run: sudo dnf install -y python3-tkinter"
    elif [ -f /etc/arch-release ]; then
        printf '%s\n' "Python ($py) was found, but Tkinter is missing.
Run: sudo pacman -S tk"
    else
        printf '%s\n' "Python ($py) was found, but the Python 'tkinter' GUI module is missing.
Please install your system's python3-tk / tkinter package and run this script again."
    fi
}

# Reuse the interpreter selected during an earlier setup if still valid.
if [ -f "$CFG" ]; then
    IFS= read -r PYTHON_CMD < "$CFG" || PYTHON_CMD=""
    PYTHON_CMD="$(printf '%s' "$PYTHON_CMD" | tr -d '\r')"
    if ! python_has_tk "$PYTHON_CMD"; then
        PYTHON_CMD=""
        rm -f "$CFG"
    fi
fi

if [ -z "$PYTHON_CMD" ] && ! find_python; then
    if [ -n "$PYTHON_NO_TK" ]; then
        notify_error "$(tk_missing_hint "$PYTHON_NO_TK")"
    else
        notify_error "Python 3.10+ is not installed or could not be found.
Install Python 3.10+ (with tkinter) and run this script again."
    fi
    exit 1
fi

if ! python_has_deps "$PYTHON_CMD"; then
    echo "Some Python libraries are missing for $PYTHON_CMD."
    if ask_yes_no "Some Python libraries are missing. Install them now? (needs internet)"; then
        # Avoid PEP 668 externally-managed-environment errors by using a project .venv
        # whenever the selected interpreter is not already inside a virtual/conda environment.
        is_in_env="$("$PYTHON_CMD" -c 'import os, sys; print(1 if (sys.prefix != sys.base_prefix or os.environ.get("CONDA_PREFIX")) else 0)' 2>/dev/null || echo 0)"
        if [ "$is_in_env" != "1" ]; then
            case "$PYTHON_CMD" in
                "$ROOT/.venv/"*) ;;
                *)
                    echo "Creating virtual environment in $ROOT/.venv..."
                    if "$PYTHON_CMD" -m venv "$ROOT/.venv" >/dev/null 2>&1 && python_has_tk "$ROOT/.venv/bin/python"; then
                        PYTHON_CMD="$ROOT/.venv/bin/python"
                    else
                        echo "Note: Could not create .venv (python3-venv may not be installed); installing with $PYTHON_CMD directly."
                    fi
                    ;;
            esac
        fi

        echo "Launching setup..."
        if ! "$PYTHON_CMD" "$ROOT/install_deps.py" "$REQ"; then
            notify_error "Dependency installation failed. Check internet connection or run:
$PYTHON_CMD -m pip install -r \"$REQ\""
            exit 1
        fi

        if ! python_has_deps "$PYTHON_CMD"; then
            notify_error "Required Python libraries (pandas, numpy, matplotlib, pillow, ase) are still missing after installation."
            exit 1
        fi
    else
        echo "Cancelled. Run Start_AutoChemy.sh again when ready."
        exit 1
    fi
fi

if [ "$OS_NAME" = "Linux" ] && [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
    notify_error "No graphical display found (DISPLAY and WAYLAND_DISPLAY are unset).
If connecting over SSH, reconnect with X11 forwarding (ssh -X)."
    exit 1
fi

printf '%s\n' "$PYTHON_CMD" > "$CFG"
echo "Opening AutoChemy using $PYTHON_CMD..."
cd "$ROOT" || exit 1

nohup "$PYTHON_CMD" "$ROOT/autochemy.py" >"$LOG_FILE" 2>&1 </dev/null &
APP_PID=$!

sleep 2
if ! kill -0 "$APP_PID" 2>/dev/null; then
    wait "$APP_PID" 2>/dev/null
    RC=$?
    if [ "$RC" -ne 0 ]; then
        ERR_TAIL="$(tail -n 25 "$LOG_FILE" 2>/dev/null || true)"
        notify_error "AutoChemy failed to start (exit code $RC).
See log: $LOG_FILE

$ERR_TAIL"
        exit "$RC"
    fi
fi
