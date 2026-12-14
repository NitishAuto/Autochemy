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

python_min_helper() {
    py="$1"
    [ -n "$py" ] && [ -x "$py" ] || return 1
    "$py" -c 'import sys, tkinter; raise SystemExit(0 if sys.version_info[:2] >= (3, 6) else 1)' >/dev/null 2>&1
}

python_version_str() {
    py="$1"
    [ -n "$py" ] && [ -x "$py" ] || return 1
    "$py" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null
}

python_has_tk() {
    py="$1"
    python_ok_basic "$py" || return 1
    "$py" -c 'import tkinter' >/dev/null 2>&1
}

python_has_xft_tk() {
    py="$1"
    python_has_tk "$py" || return 1
    if [ "$OS_NAME" = "Linux" ] && { [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; }; then
        "$py" -c 'import tkinter as tk; r=tk.Tk(); r.withdraw(); fs=str(r.tk.call("::tk::pkgconfig", "get", "fontsystem") or "").lower(); r.destroy(); raise SystemExit(1 if fs in ("no-xft", "x11", "none", "") else 0)' >/dev/null 2>&1
        return $?
    fi
    return 0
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
    add_candidate "$HOME/miniforge3/envs/autochemy/bin/python"
    add_candidate "$HOME/mambaforge/envs/autochemy/bin/python"
    add_candidate "$HOME/miniconda3/envs/autochemy/bin/python"
    add_candidate "$HOME/anaconda3/envs/autochemy/bin/python"
    add_candidate "$HOME/.conda/envs/autochemy/bin/python"
    add_candidate "/opt/conda/envs/autochemy/bin/python"

    for cmd in python3.14 python3.13 python3.12 python3.11 python3.10 python3 python python3.9 python3.8; do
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
        "$HOME"/.conda/envs/*/bin \
        /opt/conda/envs/*/bin; do
        [ -d "$dir" ] || continue
        for cmd in python3.14 python3.13 python3.12 python3.11 python3.10 python3 python python3.9 python3.8; do
            add_candidate "$dir/$cmd"
        done
    done
}

PYTHON_CMD=""
PYTHON_NO_TK=""
PYTHON_NO_XFT=""
PYTHON_ANY_TK=""
PYTHON_ANY_VER=""

find_python() {
    build_candidate_list

    # 1) Prefer Python >= 3.10 with Xft-enabled tkinter and all required dependencies already installed.
    while IFS= read -r line; do
        if python_ok_basic "$line" && python_has_xft_tk "$line" && python_has_deps "$line"; then
            PYTHON_CMD="$line"
            rm -f "$CAND_FILE"
            return 0
        fi
    done < "$CAND_FILE"

    # 2) Otherwise pick the first Python >= 3.10 with Xft-enabled tkinter.
    while IFS= read -r line; do
        if python_has_xft_tk "$line"; then
            PYTHON_CMD="$line"
            rm -f "$CAND_FILE"
            return 0
        fi
    done < "$CAND_FILE"

    # 3) Record diagnostics (non-Xft Tk, missing Tk, or older Python).
    while IFS= read -r line; do
        if [ -z "$PYTHON_NO_XFT" ] && python_has_tk "$line"; then
            PYTHON_NO_XFT="$line"
        fi
        if [ -z "$PYTHON_NO_TK" ] && python_ok_basic "$line"; then
            PYTHON_NO_TK="$line"
        fi
        if [ -z "$PYTHON_ANY_TK" ] && python_min_helper "$line"; then
            PYTHON_ANY_TK="$line"
        fi
        if [ -z "$PYTHON_ANY_VER" ]; then
            v="$(python_version_str "$line" || true)"
            [ -n "$v" ] && PYTHON_ANY_VER="$v ($line)"
        fi
    done < "$CAND_FILE"

    rm -f "$CAND_FILE"
    return 1
}

python_install_hint() {
    if [ "$OS_NAME" = "Darwin" ]; then
        printf '%s' "brew install python@3.12 python-tk@3.12  (or download from https://www.python.org/downloads/)"
    elif [ -f /etc/debian_version ]; then
        printf '%s' "sudo apt update && sudo apt install -y python3 python3-tk python3-venv"
    elif [ -f /etc/fedora-release ] || [ -f /etc/redhat-release ]; then
        printf '%s' "sudo dnf install -y python3 python3-tkinter"
    elif [ -f /etc/arch-release ]; then
        printf '%s' "sudo pacman -S python tk"
    else
        printf '%s' "Install Python 3.10+ with tkinter from your package manager or https://www.python.org/downloads/"
    fi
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

find_conda_bin() {
    c="$(command -v conda 2>/dev/null || true)"
    if [ -n "$c" ] && [ -x "$c" ]; then
        printf '%s\n' "$c"
        return 0
    fi
    for c in \
        "$HOME/miniforge3/bin/conda" \
        "$HOME/mambaforge/bin/conda" \
        "$HOME/miniconda3/bin/conda" \
        "$HOME/anaconda3/bin/conda" \
        "/opt/conda/bin/conda" \
        "/opt/miniforge3/bin/conda" \
        "/opt/miniconda3/bin/conda"; do
        if [ -x "$c" ]; then
            printf '%s\n' "$c"
            return 0
        fi
    done
    return 1
}

open_url_browser() {
    url="$1"
    if [ "$OS_NAME" = "Darwin" ] && command -v open >/dev/null 2>&1; then
        open "$url" >/dev/null 2>&1 &
        return 0
    elif command -v xdg-open >/dev/null 2>&1; then
        xdg-open "$url" >/dev/null 2>&1 &
        return 0
    fi
    return 1
}

wait_for_manual_install() {
    msg="Opened https://www.python.org/downloads/ in your browser.
After installing Python 3.10+ (with tkinter), click Continue to install libraries and open AutoChemy."
    if [ -t 0 ]; then
        printf '\n%s\nPress Enter once Python installation finishes (or Ctrl+C to cancel)... ' "$msg"
        IFS= read -r _ || return 1
        return 0
    elif [ "$OS_NAME" = "Darwin" ] && command -v osascript >/dev/null 2>&1; then
        osascript -e 'on run argv' -e 'display dialog (item 1 of argv) with title "AutoChemy" buttons {"Cancel", "Continue"} default button "Continue"' -e 'end run' "$msg" >/dev/null 2>&1 && return 0 || return 1
    elif command -v zenity >/dev/null 2>&1; then
        zenity --question --title="AutoChemy" --ok-label="Continue" --cancel-label="Cancel" --text="$msg" >/dev/null 2>&1 && return 0 || return 1
    elif command -v kdialog >/dev/null 2>&1; then
        kdialog --yesno "$msg" --yes-label "Continue" --no-label "Cancel" --title "AutoChemy" >/dev/null 2>&1 && return 0 || return 1
    fi
    return 1
}

choose_setup_route() {
    reason="$1"
    hint="$2"
    if [ -t 0 ]; then
        printf '\n%s\n\n' "$reason"
        printf 'Do you have sudo / admin rights?\n'
        printf '  [1] Yes (sudo/Admin): One-click command-line install of System Python + modules\n'
        printf '      (%s)\n' "$hint"
        printf '  [2] No sudo needed:   One-click Miniforge + conda "autochemy" env (Python 3.12)\n'
        printf '  [3] Open python.org:  Open browser download page, then auto-install modules\n'
        printf '  [4] Cancel\n'
        printf 'Choose [1-4] (default 2): '
        IFS= read -r choice || { echo "cancel"; return 0; }
        case "$choice" in
            1) echo "sudo" ;;
            ""|2) echo "conda" ;;
            3) echo "web" ;;
            *) echo "cancel" ;;
        esac
        return 0
    fi

    if [ "$OS_NAME" = "Darwin" ] && command -v osascript >/dev/null 2>&1; then
        sel="$(osascript \
            -e 'on run argv' \
            -e 'set opts to {"1. Have Admin: Install Python 3.12 + Modules (Homebrew/Web)", "2. No Admin Needed: Install Miniforge Conda Env (One-Click)", "3. Open python.org Download Page"}' \
            -e 'set r to choose from list opts with title "AutoChemy - Environment Setup" with prompt ((item 1 of argv) & return & return & "Choose setup route:") default items {item 2 of opts}' \
            -e 'if r is false then return "cancel"' \
            -e 'return item 1 of r' \
            -e 'end run' "$reason" 2>/dev/null || echo "cancel")"
        case "$sel" in
            1.*) echo "sudo" ;;
            2.*) echo "conda" ;;
            3.*) echo "web" ;;
            *) echo "cancel" ;;
        esac
        return 0
    elif command -v zenity >/dev/null 2>&1; then
        sel="$(zenity --list --radiolist \
            --title="AutoChemy - Environment Setup" \
            --text="$reason\n\nDo you have sudo / admin rights? Choose a setup route:" \
            --width=660 --height=290 \
            --column="Select" --column="Route" \
            FALSE "1. I have sudo / admin rights — Install System Python + Modules (one click)" \
            TRUE  "2. No sudo needed — Install Miniforge + Conda 'autochemy' Env (recommended)" \
            FALSE "3. Open python.org website to download Python manually" \
            2>/dev/null || echo "cancel")"
        case "$sel" in
            1.*) echo "sudo" ;;
            2.*) echo "conda" ;;
            3.*) echo "web" ;;
            *) echo "cancel" ;;
        esac
        return 0
    elif command -v kdialog >/dev/null 2>&1; then
        sel="$(kdialog --menu "$reason\n\nChoose setup route:" \
            sudo "1. I have sudo / admin rights — Install System Python + Modules" \
            conda "2. No sudo needed — Install Miniforge + Conda 'autochemy' Env" \
            web "3. Open python.org website" \
            --title "AutoChemy - Environment Setup" 2>/dev/null || echo "cancel")"
        case "$sel" in
            sudo|conda|web) echo "$sel" ;;
            *) echo "cancel" ;;
        esac
        return 0
    fi
    echo "none"
}

install_system_python_cli() {
    if [ "$OS_NAME" = "Darwin" ]; then
        if command -v brew >/dev/null 2>&1; then
            echo "Installing Python 3.12 + Tkinter using Homebrew..."
            brew install python@3.12 python-tk@3.12 || return 1
            return 0
        fi
        open_url_browser "https://www.python.org/downloads/macos/" || true
        wait_for_manual_install || return 1
        return 0
    fi

    PKG_SCRIPT=""
    if [ -f /etc/debian_version ]; then
        PKG_SCRIPT="apt-get update && apt-get install -y python3 python3-tk python3-venv python3-pip && if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 10) else 1)'; then apt-get install -y software-properties-common && add-apt-repository -y ppa:deadsnakes/ppa && apt-get update && apt-get install -y python3.12 python3.12-tk python3.12-venv; fi"
    elif [ -f /etc/fedora-release ] || [ -f /etc/redhat-release ]; then
        PKG_SCRIPT="dnf install -y python3 python3-tkinter python3-pip"
    elif [ -f /etc/arch-release ]; then
        PKG_SCRIPT="pacman -S --noconfirm --needed python tk python-pip"
    else
        return 2
    fi

    if [ "$(id -u)" = "0" ]; then
        sh -c "$PKG_SCRIPT"
        return $?
    elif [ -t 0 ] && command -v sudo >/dev/null 2>&1; then
        sudo sh -c "$PKG_SCRIPT"
        return $?
    elif command -v pkexec >/dev/null 2>&1; then
        SYS_LOG="$USER_DATA/system_python_setup.log"
        if command -v zenity >/dev/null 2>&1; then
            SYS_RC="$USER_DATA/.sys_rc.$$"
            (
                pkexec sh -c "$PKG_SCRIPT" > "$SYS_LOG" 2>&1
                echo "$?" > "$SYS_RC"
            ) | zenity --progress --pulsate --no-cancel --auto-close \
                --title="AutoChemy - Installing System Python" \
                --text="Installing system Python + Tkinter using package manager...\nLog: $SYS_LOG" >/dev/null 2>&1 || true
            rc=1
            if [ -f "$SYS_RC" ]; then
                IFS= read -r rc < "$SYS_RC" || rc=1
                rm -f "$SYS_RC"
            fi
            return "$rc"
        else
            pkexec sh -c "$PKG_SCRIPT" > "$SYS_LOG" 2>&1
            return $?
        fi
    elif command -v sudo >/dev/null 2>&1; then
        sudo sh -c "$PKG_SCRIPT"
        return $?
    fi
    return 1
}

download_file() {
    url="$1"
    dest="$2"
    if command -v curl >/dev/null 2>&1; then
        curl -fL --retry 2 "$url" -o "$dest"
        return $?
    elif command -v wget >/dev/null 2>&1; then
        wget -O "$dest" "$url"
        return $?
    fi
    return 127
}

install_miniforge_cli() {
    CONDA_BIN="$(find_conda_bin || true)"
    if [ -z "$CONDA_BIN" ]; then
        ARCH="$(uname -m 2>/dev/null || echo x86_64)"
        if [ "$OS_NAME" = "Darwin" ]; then
            case "$ARCH" in
                arm64|aarch64) MF_FILE="Miniforge3-MacOSX-arm64.sh" ;;
                *) MF_FILE="Miniforge3-MacOSX-x86_64.sh" ;;
            esac
        else
            case "$ARCH" in
                arm64|aarch64) MF_FILE="Miniforge3-Linux-aarch64.sh" ;;
                *) MF_FILE="Miniforge3-Linux-x86_64.sh" ;;
            esac
        fi
        MF_URL="https://github.com/conda-forge/miniforge/releases/latest/download/$MF_FILE"
        MF_SH="$USER_DATA/$MF_FILE"
        echo "Downloading $MF_URL..."
        download_file "$MF_URL" "$MF_SH" || {
            echo "ERROR: Could not download Miniforge (curl/wget failed or offline)."
            rm -f "$MF_SH"
            return 1
        }
        echo "Installing Miniforge into $HOME/miniforge3..."
        if [ -d "$HOME/miniforge3" ]; then
            sh "$MF_SH" -b -u -p "$HOME/miniforge3" || { rm -f "$MF_SH"; return 1; }
        else
            sh "$MF_SH" -b -p "$HOME/miniforge3" || { rm -f "$MF_SH"; return 1; }
        fi
        rm -f "$MF_SH"
        CONDA_BIN="$HOME/miniforge3/bin/conda"
    fi

    if [ ! -x "$CONDA_BIN" ]; then
        echo "ERROR: conda executable not found after Miniforge setup."
        return 1
    fi

    CONDA_ROOT="$(cd -- "$(dirname "$CONDA_BIN")/.." 2>/dev/null && pwd)"
    ENV_PY="$CONDA_ROOT/envs/autochemy/bin/python"
    if [ ! -x "$ENV_PY" ] && [ -x "$HOME/.conda/envs/autochemy/bin/python" ]; then
        ENV_PY="$HOME/.conda/envs/autochemy/bin/python"
    fi
    if [ "$OS_NAME" = "Linux" ]; then
        TK_PKG="tk=*=xft_*"
    else
        TK_PKG="tk"
    fi
    if [ -x "$ENV_PY" ]; then
        echo "Updating existing conda environment 'autochemy' ($TK_PKG)..."
        "$CONDA_BIN" install -n autochemy python=3.12 "$TK_PKG" pandas numpy matplotlib pillow ase paramiko --override-channels -c conda-forge -y || return 1
    else
        echo "Creating conda environment 'autochemy' (Python 3.12 + $TK_PKG + libraries)..."
        "$CONDA_BIN" create -n autochemy python=3.12 "$TK_PKG" pandas numpy matplotlib pillow ase paramiko --override-channels -c conda-forge -y || return 1
    fi

    if [ ! -x "$ENV_PY" ]; then
        for base in "$HOME/miniforge3" "$HOME/mambaforge" "$HOME/miniconda3" "$HOME/anaconda3" "$HOME/.conda" "/opt/conda"; do
            if [ -x "$base/envs/autochemy/bin/python" ]; then
                ENV_PY="$base/envs/autochemy/bin/python"
                break
            fi
        done
    fi
    if [ ! -x "$ENV_PY" ]; then
        ENV_PY="$("$CONDA_BIN" run -n autochemy python -c 'import sys; print(sys.executable)' 2>/dev/null || true)"
    fi

    if python_has_tk "$ENV_PY"; then
        PYTHON_CMD="$ENV_PY"
        return 0
    fi
    return 1
}

run_miniforge_setup_with_ui() {
    MF_LOG="$USER_DATA/miniforge_setup.log"
    if [ ! -t 0 ] && command -v zenity >/dev/null 2>&1; then
        MF_RC="$USER_DATA/.mf_rc.$$"
        (
            install_miniforge_cli > "$MF_LOG" 2>&1
            echo "$?" > "$MF_RC"
        ) | zenity --progress --pulsate --no-cancel --auto-close \
            --title="AutoChemy - Installing Miniforge" \
            --text="Downloading Miniforge and creating conda 'autochemy' environment (Python 3.12 + libraries).\nThis may take 1-3 minutes...\nLog: $MF_LOG" >/dev/null 2>&1 || true
        rc=1
        if [ -f "$MF_RC" ]; then
            IFS= read -r rc < "$MF_RC" || rc=1
            rm -f "$MF_RC"
        fi
        if [ "$rc" -ne 0 ]; then
            notify_error "Miniforge setup failed (exit $rc). See log: $MF_LOG"
            return 1
        fi
        # Re-resolve PYTHON_CMD from subshell output
        for base in "$HOME/miniforge3" "$HOME/mambaforge" "$HOME/miniconda3" "$HOME/anaconda3" "$HOME/.conda" "/opt/conda"; do
            if python_has_tk "$base/envs/autochemy/bin/python"; then
                PYTHON_CMD="$base/envs/autochemy/bin/python"
                return 0
            fi
        done
        CONDA_BIN="$(find_conda_bin || true)"
        if [ -n "$CONDA_BIN" ]; then
            ENV_PY="$("$CONDA_BIN" run -n autochemy python -c 'import sys; print(sys.executable)' 2>/dev/null || true)"
            if python_has_tk "$ENV_PY"; then
                PYTHON_CMD="$ENV_PY"
                return 0
            fi
        fi
        return 1
    else
        install_miniforge_cli
        return $?
    fi
}

# Reuse the interpreter selected during an earlier setup if still valid (and Xft-enabled on Linux).
if [ -f "$CFG" ]; then
    IFS= read -r PYTHON_CMD < "$CFG" || PYTHON_CMD=""
    PYTHON_CMD="$(printf '%s' "$PYTHON_CMD" | tr -d '\r')"
    if ! python_has_xft_tk "$PYTHON_CMD"; then
        PYTHON_CMD=""
        rm -f "$CFG"
    fi
fi

try_repair_conda_xft() {
    py_bad="$1"
    env_prefix="$("$py_bad" -c 'import sys; print(sys.prefix)' 2>/dev/null || true)"
    [ -n "$env_prefix" ] && [ -d "$env_prefix/conda-meta" ] || return 1
    conda_bin="$(find_conda_bin || true)"
    [ -n "$conda_bin" ] && [ -x "$conda_bin" ] || return 1
    msg="Detected Python ($py_bad) uses legacy X11 bitmap fonts (no Xft antialiasing), which makes text pixelated and emojis break.

Install sharp Xft-enabled Tk (tk=*=xft_*) from conda-forge into this environment now? (recommended)"
    if ask_yes_no "$msg"; then
        if [ ! -t 0 ] && command -v zenity >/dev/null 2>&1; then
            (
                "$conda_bin" install -p "$env_prefix" --override-channels -c conda-forge "tk=*=xft_*" -y > "$USER_DATA/xft_repair.log" 2>&1
                echo "$?" > "$USER_DATA/.xft_rc.$$"
            ) | zenity --progress --pulsate --no-cancel --auto-close \
                --title="AutoChemy - Fixing Linux Font Rendering" \
                --text="Upgrading conda Tk package to Xft antialiased build..." >/dev/null 2>&1 || true
            rc=1
            if [ -f "$USER_DATA/.xft_rc.$$" ]; then
                IFS= read -r rc < "$USER_DATA/.xft_rc.$$" || rc=1
                rm -f "$USER_DATA/.xft_rc.$$"
            fi
            [ "$rc" -eq 0 ] && python_has_xft_tk "$py_bad" && return 0
        else
            "$conda_bin" install -p "$env_prefix" --override-channels -c conda-forge "tk=*=xft_*" -y && python_has_xft_tk "$py_bad" && return 0
        fi
    fi
    return 1
}

if [ -z "$PYTHON_CMD" ] && ! find_python; then
    if [ -n "$PYTHON_NO_XFT" ]; then
        if try_repair_conda_xft "$PYTHON_NO_XFT"; then
            PYTHON_CMD="$PYTHON_NO_XFT"
        fi
    fi
fi

if [ -z "$PYTHON_CMD" ]; then
    if [ -n "$PYTHON_NO_XFT" ]; then
        SETUP_REASON="Found Python ($PYTHON_NO_XFT), but its Tk library lacks Xft antialiasing (causing pixelated bitmap fonts and missing symbols). Use conda-forge Xft Tk or system Python."
    elif [ -n "$PYTHON_NO_TK" ]; then
        SETUP_REASON="$(tk_missing_hint "$PYTHON_NO_TK")"
    elif [ -n "$PYTHON_ANY_VER" ]; then
        SETUP_REASON="Found Python $PYTHON_ANY_VER, which is older than Python 3.10 (AutoChemy requires Python 3.10+)."
    else
        SETUP_REASON="Python 3.10+ (with tkinter) is not installed or could not be found."
    fi

    HAS_GUI="0"
    if [ "$OS_NAME" = "Darwin" ] || [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ]; then
        HAS_GUI="1"
    fi

    if [ "$HAS_GUI" = "1" ] && [ -n "$PYTHON_ANY_TK" ] && [ -f "$ROOT/setup_env_helper.py" ]; then
        HELPER_OUT="$USER_DATA/.helper_python.$$"
        rm -f "$HELPER_OUT"
        if "$PYTHON_ANY_TK" "$ROOT/setup_env_helper.py" "$SETUP_REASON" "$HELPER_OUT"; then
            if [ -f "$HELPER_OUT" ]; then
                IFS= read -r PYTHON_CMD < "$HELPER_OUT" || PYTHON_CMD=""
                PYTHON_CMD="$(printf '%s' "$PYTHON_CMD" | tr -d '\r')"
            fi
        else
            rm -f "$HELPER_OUT"
            exit 1
        fi
        rm -f "$HELPER_OUT"
    else
        HINT="$(python_install_hint)"
        ROUTE="$(choose_setup_route "$SETUP_REASON" "$HINT")"
        case "$ROUTE" in
            sudo)
                if install_system_python_cli; then
                    PYTHON_NO_TK=""
                    find_python || true
                else
                    notify_error "Could not finish system Python installation automatically.
Manual command: $HINT"
                    exit 1
                fi
                ;;
            conda)
                run_miniforge_setup_with_ui || exit 1
                ;;
            web)
                open_url_browser "https://www.python.org/downloads/" || true
                if wait_for_manual_install; then
                    PYTHON_NO_TK=""
                    find_python || true
                else
                    exit 1
                fi
                ;;
            cancel)
                exit 1
                ;;
            *)
                notify_error "$SETUP_REASON

Option 1 (With sudo): $HINT
Option 2 (No sudo): Install Miniforge + create conda 'autochemy' env
Website: https://www.python.org/downloads/"
                exit 1
                ;;
        esac
    fi

    if [ -z "$PYTHON_CMD" ] || ! python_has_tk "$PYTHON_CMD"; then
        notify_error "$SETUP_REASON
Manual install: $(python_install_hint)"
        exit 1
    fi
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

if [ "$OS_NAME" = "Linux" ] && [ -z "${FONTCONFIG_PATH:-}" ] && [ -f "/etc/fonts/fonts.conf" ]; then
    HAS_OUTLINE_FONT="$("$PYTHON_CMD" -c 'import tkinter as tk, tkinter.font as f; r=tk.Tk(); r.withdraw(); fams={x.lower() for x in f.families(r)}; r.destroy(); print(1 if any(k in fams for k in ("ubuntu","cantarell","noto sans","liberation sans","dejavu sans")) else 0)' 2>/dev/null || echo 1)"
    if [ "$HAS_OUTLINE_FONT" = "0" ]; then
        export FONTCONFIG_PATH="/etc/fonts"
    fi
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
