#!/bin/bash

# Copyright (c) 2025 Moony Fringers
# SPDX-License-Identifier: AGPL-3.0-only
#
# This file is part of Shepherd Core Stack.
# Open-source: see LICENSE (AGPL-3.0-only).
# Commercial: see LICENSE-COMMERCIAL or contact licensing@moonyfringers.net.

_shepctl_completion() {
    local cur words cword tokens tokens_array
    COMPREPLY=()
    # Values such as snapshot ids contain ':', which bash treats as a word
    # break; with bash-completion loaded, rejoin those words.
    if declare -F _get_comp_words_by_ref >/dev/null; then
        _get_comp_words_by_ref -n : cur words cword
    else
        cur="${COMP_WORDS[COMP_CWORD]}"
        words=("${COMP_WORDS[@]}")
    fi

    tokens=$(shepctl __complete "${words[@]:1}")
    readarray -t tokens_array <<< "$tokens"
    if [[ $? -ne 0 ]]; then
        echo "Error: Failed to get completions from shepctl" >&2
        return 1
    fi

    COMPREPLY=( $(compgen -W "${tokens_array[*]}" -- "$cur") )
    if declare -F __ltrim_colon_completions >/dev/null; then
        __ltrim_colon_completions "$cur"
    fi
    return 0
}

complete -F _shepctl_completion shepctl
