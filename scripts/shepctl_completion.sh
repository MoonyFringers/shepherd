#!/bin/bash

# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

_shepctl_completion() {
    local cur words cword tokens candidate quoted completion_fd completion_pid
    local LC_ALL=C
    COMPREPLY=()
    # Values such as snapshot ids contain ':', which bash treats as a word
    # break; with bash-completion loaded, rejoin those words.
    if declare -F _get_comp_words_by_ref >/dev/null; then
        _get_comp_words_by_ref -n : cur words cword
    else
        cur="${COMP_WORDS[COMP_CWORD]}"
        words=("${COMP_WORDS[@]}")
    fi

    # Bash variables cannot represent NUL. Reject the entire response if one
    # appears, rather than silently removing it from a candidate.
    exec {completion_fd}< <(shepctl __complete "${words[@]:1}" 2>/dev/null)
    completion_pid=$!
    if IFS= read -r -d '' tokens <&"$completion_fd"; then
        exec {completion_fd}<&-
        wait "$completion_pid" 2>/dev/null || :
        return 0
    fi
    exec {completion_fd}<&-
    if ! wait "$completion_pid" 2>/dev/null; then
        return 0
    fi

    while IFS= read -r candidate; do
        [[ -n "$candidate" && "$candidate" != *[[:cntrl:]]* ]] || continue
        [[ "${candidate:0:${#cur}}" == "$cur" ]] || continue
        printf -v quoted '%q' "$candidate"
        COMPREPLY+=("$quoted")
    done <<< "$tokens"
    if declare -F __ltrim_colon_completions >/dev/null; then
        __ltrim_colon_completions "$cur"
    fi
    return 0
}

complete -F _shepctl_completion shepctl
