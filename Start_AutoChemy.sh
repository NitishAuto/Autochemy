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
LAUNCH_PY="$ROOT/launch_autochemy.py"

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

python_min_boot() {
    py="$1"
    [ -n "$py" ] && [ -x "$py" ] || return 1
    "$py" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 6) else 1)' >/dev/null 2>&1
}

find_any_bootstrap_python() {
    # 1) Saved ready interpreter
    if [ -f "$CFG" ]; then
        IFS= read -r saved < "$CFG" || saved=""
        saved="$(printf '%s' "$saved" | tr -d '\r')"
        if python_min_boot "$saved"; then
            printf '%s\n' "$saved"
            return 0
        fi
    fi

    # 2) Project .venv
    for p in "$ROOT/.venv/bin/python" "$ROOT/.venv/bin/python3"; do
        if python_min_boot "$p"; then
            printf '%s\n' "$p"
            return 0
        fi
    done

    # 3) ~/.conda/environments.txt
    if [ -f "$HOME/.conda/environments.txt" ]; then
        while IFS= read -r env_dir; do
            env_dir="$(printf '%s' "$env_dir" | tr -d '\r')"
            [ -n "$env_dir" ] || continue
            if python_min_boot "$env_dir/bin/python"; then
                printf '%s\n' "$env_dir/bin/python"
                return 0
            fi
        done < "$HOME/.conda/environments.txt"
    fi

    # 4) Active PATH executables
    for cmd in python3.14 python3.13 python3.12 python3.11 python3.10 python3 python python3.9 python3.8 python3.7 python3.6; do
        p="$(command -v "$cmd" 2>/dev/null || true)"
        if python_min_boot "$p"; then
            printf '%s\n' "$p"
            return 0
        fi
    done

    # 5) Common Conda, JupyterLab Desktop, Homebrew, Framework, uv, pyenv, and system paths
    for p in \
        "$HOME/miniforge3/envs/autochemy/bin/python" \
        "$HOME/miniforge3/bin/python" \
        "$HOME/mambaforge/bin/python" \
        "$HOME/miniconda3/bin/python" \
        "$HOME/anaconda3/bin/python" \
        "$HOME/micromamba/bin/python" \
        "/opt/conda/bin/python" \
        "/opt/miniforge3/bin/python" \
        "/opt/miniconda3/bin/python" \
        "/opt/anaconda3/bin/python" \
        "$HOME/Library/jupyterlab-desktop/jlab_server/bin/python" \
        "/Applications/JupyterLab.app/Contents/Resources/jlab_server/bin/python" \
        "$HOME/.config/jupyterlab-desktop/jlab_server/bin/python"; do
        if python_min_boot "$p"; then
            printf '%s\n' "$p"
            return 0
        fi
    done

    for dir in \
        "/opt/homebrew/bin" \
        "/usr/local/bin" \
        "/home/linuxbrew/.linuxbrew/bin" \
        "$HOME/.pyenv/shims" \
        "$HOME/.local/bin" \
        "/usr/bin" \
        "/bin" \
        /Library/Frameworks/Python.framework/Versions/*/bin \
        /opt/homebrew/opt/python@*/libexec/bin \
        "$HOME"/.local/share/uv/python/*/bin \
        "$HOME"/.pyenv/versions/*/bin \
        "$HOME"/miniforge3/envs/*/bin \
        "$HOME"/mambaforge/envs/*/bin \
        "$HOME"/miniconda3/envs/*/bin \
        "$HOME"/anaconda3/envs/*/bin \
        "$HOME"/.conda/envs/*/bin \
        /opt/conda/envs/*/bin; do
        [ -d "$dir" ] || continue
        for cmd in python3.14 python3.13 python3.12 python3.11 python3.10 python3 python python3.9 python3.8; do
            if python_min_boot "$dir/$cmd"; then
                printf '%s\n' "$dir/$cmd"
                return 0
            fi
        done
    done

    return 1
}

FORCE_SETUP=0
SETUP_REASON="No Python installation (3.6+) was detected on this system."
if [ "${1:-}" = "--force-setup" ]; then
    FORCE_SETUP=1
    shift
    if [ -n "${1:-}" ]; then
        SETUP_REASON="$1"
        shift
    fi
fi

# Fast handoff to unified cross-platform launcher whenever ANY Python 3.6+ exists
if [ "$FORCE_SETUP" -eq 0 ]; then
    BOOT_PY="$(find_any_bootstrap_python || true)"
    if [ -n "$BOOT_PY" ] && [ -f "$LAUNCH_PY" ]; then
        exec "$BOOT_PY" "$LAUNCH_PY" "$@"
    fi
fi

# Respect non-interactive dry-run/no-gui flags if zero Python is installed
for arg in "$@"; do
    case "$arg" in
        --dry-run|--no-gui)
            printf '%s\n' "No Python 3.6+ installation was found on this system." >&2
            exit 2
            ;;
    esac
done

# ---------------------------------------------------------------------------
# Zero-Python Fallback Setup (no Python 3.6+ exists anywhere on this machine)
# ---------------------------------------------------------------------------

python_install_hint() {
    if [ "$OS_NAME" = "Darwin" ]; then
        printf '%s' "brew install python@3.12 python-tk@3.12  (or download from https://www.python.org/downloads/)"
    elif [ -f /etc/debian_version ]; then
        printf '%s' "sudo apt update && sudo apt install -y python3 python3-tk python3-venv python3-pip"
    elif [ -f /etc/fedora-release ] || [ -f /etc/redhat-release ]; then
        printf '%s' "sudo dnf install -y python3 python3-tkinter python3-pip"
    elif [ -f /etc/arch-release ]; then
        printf '%s' "sudo pacman -S --needed python tk python-pip"
    else
        printf '%s' "Install Python 3.10+ with tkinter from your package manager or https://www.python.org/downloads/"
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
        printf '\n%s\n\n' "$reason" >&2
        printf 'Do you have sudo / admin rights?\n' >&2
        printf '  [1] Yes (sudo/Admin): One-click command-line install of System Python + modules\n' >&2
        printf '      (%s)\n' "$hint" >&2
        printf '  [2] No sudo needed:   One-click Miniforge + conda "autochemy" env (Python 3.12)\n' >&2
        printf '  [3] Open python.org:  Open browser download page, then auto-install modules\n' >&2
        printf '  [4] Cancel\n' >&2
        printf 'Choose [1-4] (default 2): ' >&2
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

    if [ "$OS_NAME" = "Linux" ]; then
        TK_PKG="tk=*=xft_*"
    else
        TK_PKG="tk"
    fi

    echo "Creating/updating conda environment 'autochemy' (Python 3.12 + $TK_PKG + libraries)..."
    "$CONDA_BIN" create -n autochemy python=3.12 "$TK_PKG" pandas numpy matplotlib pillow ase paramiko --override-channels -c conda-forge -y || \
    "$CONDA_BIN" install -n autochemy python=3.12 "$TK_PKG" pandas numpy matplotlib pillow ase paramiko --override-channels -c conda-forge -y || return 1
    return 0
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
        return 0
    else
        install_miniforge_cli
        return $?
    fi
}

HINT="$(python_install_hint)"
ROUTE="$(choose_setup_route "$SETUP_REASON" "$HINT")"

case "$ROUTE" in
    sudo)
        install_system_python_cli || {
            notify_error "Could not finish system Python installation automatically.
Manual command: $HINT"
            exit 1
        }
        ;;
    conda)
        run_miniforge_setup_with_ui || exit 1
        ;;
    web)
        open_url_browser "https://www.python.org/downloads/" || true
        wait_for_manual_install || exit 1
        ;;
    cancel)
        exit 2
        ;;
    *)
        notify_error "$SETUP_REASON

Option 1 (With sudo): $HINT
Option 2 (No sudo): Install Miniforge + create conda 'autochemy' env
Website: https://www.python.org/downloads/"
        exit 1
        ;;
esac

BOOT_PY="$(find_any_bootstrap_python || true)"
if [ -n "$BOOT_PY" ] && [ -f "$LAUNCH_PY" ]; then
    if [ "$FORCE_SETUP" -eq 1 ]; then
        exec "$BOOT_PY" "$LAUNCH_PY" --recheck "$@"
    else
        exec "$BOOT_PY" "$LAUNCH_PY" "$@"
    fi
fi

notify_error "Python installation completed, but no Python executable was detected automatically.
Manual command: $HINT"
exit 1
