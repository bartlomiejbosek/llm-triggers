#!/usr/bin/env bash
# Aktualizuje dostępne CLI, a brakujące instaluje za zgodą użytkownika.
set -euo pipefail

script_path=$(readlink -f -- "${BASH_SOURCE[0]}")
script_dir=$(dirname -- "$script_path")
bashrc=${HOME:?Brak zmiennej HOME}/.bashrc
local_prefix=$HOME/.local

configure_path() {
    local directory=$1 quoted_dir path_entry
    # Cytowanie Basha chroni ścieżki zawierające spacje i znaki specjalne.
    printf -v quoted_dir '%q' "$directory"
    printf -v path_entry \
        'case ":${PATH-}:" in *:%s:*) ;; *) export PATH=%s${PATH:+:$PATH} ;; esac' \
        "$quoted_dir" "$quoted_dir"

    if [[ -f $bashrc ]] && grep -Fqx -- "$path_entry" "$bashrc"; then
        printf 'Katalog %s jest już skonfigurowany w %s.\n' "$directory" "$bashrc"
    else
        printf '\n# llm-triggers: mycodex i myclaude\n%s\n' "$path_entry" >>"$bashrc"
        printf 'Dodano %s do PATH w %s.\n' "$directory" "$bashrc"
    fi

    # Sprawdzanie CLI uwzględnia również programy z ~/.local/bin.
    case ":${PATH-}:" in
        *:"$directory":*) ;;
        *) export PATH=$directory${PATH:+:$PATH} ;;
    esac
}

install_codex_standalone() (
    command -v curl >/dev/null 2>&1 || {
        printf 'install.sh: aktualizacja Codexa standalone wymaga curl. Zainstaluj curl, a następnie uruchom install.sh ponownie.\n' >&2
        return 1
    }
    local installer
    installer=$(mktemp) || return 1
    trap 'rm -f -- "$installer"' EXIT
    # https://developers.openai.com/codex/cli/
    # Pobierz cały plik przed uruchomieniem, tak jak dla instalatora Claude.
    curl -fsSL https://chatgpt.com/codex/install.sh -o "$installer" || return 1
    CODEX_INSTALL_DIR="$local_prefix/bin" CODEX_NON_INTERACTIVE=1 \
        sh "$installer" --release latest
)

install_codex() (
    local codex_path standalone_binary
    codex_path=$(command -v codex || true)
    standalone_binary=${CODEX_HOME:-$HOME/.codex}/packages/standalone/current/bin/codex
    # -ef rozpoznaje ten sam plik również przez względne dowiązania i symlink current.
    # npm odmawia zastąpienia dowiązania należącego do instalatora standalone (EEXIST).
    if [[ -n $codex_path && $codex_path -ef $standalone_binary ]]; then
        install_codex_standalone
        return $?
    fi

    command -v npm >/dev/null 2>&1 || {
        printf 'install.sh: instalacja Codexa wymaga npm. Zainstaluj Node.js i npm, a następnie uruchom install.sh ponownie.\n' >&2
        return 1
    }
    local npm_cache
    # Cache npm tworzy twarde dowiązania, które na AFS mogą kończyć się EXDEV.
    # Używamy /tmp wprost: również TMPDIR może wskazywać katalog na AFS.
    npm_cache=$(mktemp -d /tmp/llm-triggers-codex.XXXXXXXXXX) || return 1
    trap 'rm -rf -- "$npm_cache"' EXIT
    # https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex
    # Lokalny prefix pozwala instalować bez sudo.
    npm install --global --prefix "$local_prefix" --cache "$npm_cache" @openai/codex@latest
)

install_claude() (
    command -v curl >/dev/null 2>&1 || {
        printf 'install.sh: instalacja Claude wymaga curl. Zainstaluj curl, a następnie uruchom install.sh ponownie.\n' >&2
        return 1
    }
    local installer
    installer=$(mktemp) || return 1
    trap 'rm -f -- "$installer"' EXIT
    # https://code.claude.com/docs/en/setup
    # Uruchom instalator dopiero po pobraniu całego pliku.
    curl -fsSL https://claude.ai/install.sh -o "$installer" || return 1
    bash "$installer"
)

ensure_cli() {
    local cli=$1 answer operation=instalacja completed=Zainstalowano
    if command -v "$cli" >/dev/null 2>&1; then
        operation=aktualizacja
        completed=Zaktualizowano
        printf 'Program %s jest dostępny. Aktualizuję...\n' "$cli"
    else
        printf '\nBrak programu: %s. Zainstalować go w %s? [t/N] ' "$cli" "$local_prefix"
        if ! read -r answer; then
            printf '\n'
            answer=
        fi
        case "${answer,,}" in
            t|tak|y|yes) ;;
            *) printf 'Pominięto instalację %s.\n' "$cli"; return 0 ;;
        esac
    fi

    # Ponowne użycie instalatora pobiera bieżącą wersję również dla istniejącego CLI.
    # Instalator nie może zużyć odpowiedzi na pytanie o następne CLI.
    if ! "install_$cli" </dev/null; then
        printf 'install.sh: %s %s nie powiodła się.\n' "$operation" "$cli" >&2
        return 1
    fi
    hash -r
    if ! command -v "$cli" >/dev/null 2>&1; then
        printf 'install.sh: po instalacji nadal brak programu %s w PATH.\n' "$cli" >&2
        return 1
    fi
    printf '%s %s.\n' "$completed" "$cli"
}

configure_path "$local_prefix/bin"
configure_path "$script_dir"

install_status=0
ensure_cli codex || install_status=1
ensure_cli claude || install_status=1

printf 'Otwórz nowy terminal lub wykonaj: source ~/.bashrc\n'
exit "$install_status"
