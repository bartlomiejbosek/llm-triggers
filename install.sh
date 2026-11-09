#!/usr/bin/env bash
# Dodaje katalog skryptów do PATH w nowych sesjach Basha.
set -euo pipefail

script_path=$(readlink -f -- "${BASH_SOURCE[0]}")
script_dir=$(dirname -- "$script_path")
bashrc=${HOME:?Brak zmiennej HOME}/.bashrc

# Cytowanie Basha chroni ścieżki zawierające spacje i znaki specjalne.
printf -v quoted_dir '%q' "$script_dir"
printf -v path_entry \
    'case ":${PATH-}:" in *:%s:*) ;; *) export PATH=%s${PATH:+:$PATH} ;; esac' \
    "$quoted_dir" "$quoted_dir"

if [[ -f $bashrc ]] && grep -Fqx -- "$path_entry" "$bashrc"; then
    printf 'Katalog jest już skonfigurowany w %s.\n' "$bashrc"
else
    printf '\n# llm-triggers: mycodex i myclaude\n%s\n' "$path_entry" >>"$bashrc"
    printf 'Dodano %s do PATH w %s.\n' "$script_dir" "$bashrc"
fi

printf 'Otwórz nowy terminal lub wykonaj: source ~/.bashrc\n'
