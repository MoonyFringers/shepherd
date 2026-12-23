#!/bin/bash

# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

# Cached completions are read here with builtins only, so that a repeated TAB
# starts no process. src/completion/completion_cache.py defines the format and
# writes the entries; keep both sides in step.

# Set REPLY to the cache key of the given words.
_shepctl_cache_key() {
    local LC_ALL=C word char code i
    REPLY="$#"
    for word in "$@"; do
        REPLY+="."
        if [[ "$word" != *[!A-Za-z0-9_-]* ]]; then
            REPLY+="$word"
            continue
        fi
        for ((i = 0; i < ${#word}; i++)); do
            char="${word:i:1}"
            if [[ "$char" == [A-Za-z0-9_-] ]]; then
                REPLY+="$char"
            else
                printf -v code '%d' "'$char"
                printf -v code '%%%02X' "$((code & 255))"
                REPLY+="$code"
            fi
        done
    done
}

# Set `candidates` from a valid cache entry for the given words, or fail.
_shepctl_cache_read() {
    local LC_ALL=C REPLY conf root dir entry path i
    local -a lines
    [[ "${SHEPCTL_COMPLETION_CACHE:-}" != 0 ]] || return 1
    conf="${SHPD_CONF:-}"
    [[ -n "$conf" ]] || conf='~/.shpd.conf'
    root="${XDG_CACHE_HOME:-$HOME/.cache}"
    [[ "$conf" == [/~]* && "$root" == /* ]] || return 1
    _shepctl_cache_key "$conf" "${HOME:-}"
    ((${#REPLY} <= 200)) || return 1
    dir="$root/shepctl/completion/$REPLY"
    _shepctl_cache_key "$@"
    ((${#REPLY} <= 200)) || return 1
    entry="$dir/$REPLY"
    [[ ! -L "$dir" && -O "$dir" ]] || return 1
    [[ -f "$entry" && ! -L "$entry" && -O "$entry" && -r "$entry" ]] ||
        return 1
    mapfile -t lines 2>/dev/null <"$entry" || return 1
    [[ "${lines[0]:-}" == SHEPCTL-COMPLETION-1 ]] || return 1
    for ((i = 1; i < ${#lines[@]}; i++)); do
        [[ -n "${lines[i]}" ]] || break
        # Encoded paths hold only safe characters and %XX escapes.
        path="${lines[i]:2}"
        [[ "$path" == %2F* ]] || return 1
        [[ "${path//%[0-9A-F][0-9A-F]/}" != *[!A-Za-z0-9_-]* ]] || return 1
        printf -v path '%b' "${path//%/\\x}"
        case "${lines[i]:0:2}" in
        $'E\t') [[ -e "$path" && ! "$path" -nt "$entry" ]] || return 1 ;;
        $'A\t') [[ ! -e "$path" ]] || return 1 ;;
        *) return 1 ;;
        esac
    done
    ((i < ${#lines[@]})) || return 1
    candidates=("${lines[@]:i+1}")
}

# Set `tokens` to the output of `shepctl "$@"` and return its exit status.
_shepctl_run() {
    local status
    # Bash variables cannot represent NUL. Reject the entire response if one
    # appears, rather than silently removing it from a candidate. The status
    # follows the output: bash before 4.4 cannot wait for this process.
    ! IFS= read -r -d '' tokens < <(
        shepctl "$@" 2>/dev/null && printf '\n0' || printf '\n%d' "$?"
    ) || return 1
    status="${tokens##*$'\n'}"
    tokens="${tokens%$'\n'*}"
    return "${status:-1}"
}

# Set `candidates` by running shepctl, which also refills the cache.
_shepctl_cache_miss() {
    local tokens status=0
    _shepctl_run __complete_cached -- "$@" || status=$?
    if ((status == 2)); then
        # A usage error: this shepctl is older than the script.
        status=0
        _shepctl_run __complete "$@" || status=$?
    fi
    ((status == 0)) || return 1
    mapfile -t candidates <<<"$tokens"
}

# Set `candidates` to the completions of the last word after the given ones.
_shepctl_candidates() {
    local LC_ALL=C cur="${!#}" partial="" candidate
    local -a found
    # Entries exist per position, not per typed prefix: the partial word is
    # reduced to "" or "-", and the candidates are filtered below.
    [[ "$cur" != -* ]] || partial="-"
    if [[ "$cur" == -*=* ]] ||
        ! _shepctl_cache_read "${@:1:$#-1}" "$partial"; then
        _shepctl_cache_miss "$@" || candidates=()
    fi
    found=()
    for candidate in ${candidates[@]+"${candidates[@]}"}; do
        [[ -n "$candidate" && "$candidate" != *[[:cntrl:]]* ]] || continue
        [[ "${candidate:0:${#cur}}" == "$cur" ]] || continue
        found+=("$candidate")
    done
    candidates=(${found[@]+"${found[@]}"})
}

_shepctl_completion() {
    local cur words cword candidate quoted
    local -a candidates=()
    COMPREPLY=()
    # Values such as snapshot ids contain ':', which bash treats as a word
    # break; with bash-completion loaded, rejoin those words.
    if declare -F _get_comp_words_by_ref >/dev/null; then
        _get_comp_words_by_ref -n : cur words cword
    else
        cur="${COMP_WORDS[COMP_CWORD]}"
        words=("${COMP_WORDS[@]}")
        cword=$COMP_CWORD
    fi
    ((cword > 0)) || return 0
    # Leaving the C locale can print a warning if the user's is not installed.
    _shepctl_candidates "${words[@]:1:cword-1}" "$cur" 2>/dev/null || :

    # Quote in the user's locale, which keeps accented letters readable.
    for candidate in ${candidates[@]+"${candidates[@]}"}; do
        printf -v quoted '%q' "$candidate"
        COMPREPLY+=("$quoted")
    done
    if declare -F __ltrim_colon_completions >/dev/null; then
        __ltrim_colon_completions "$cur"
    fi
    return 0
}

complete -F _shepctl_completion shepctl
