# shellcheck shell=bash
# Static completions for Klicky's Linux/macOS CLI. Never invoke Klicky from here.
# Keep this compatible with Bash 3.2, which macOS ships as /bin/bash.
# Typed text is only ever parsed, never evaluated.

# Set `children` to the subcommands of the command path in $1.
_klicky_children() {
    case $1 in
        '') children='quiet paths audio update start stop list validate-pack switch volume status pause resume service help' ;;
        quiet) children='status toggle-pause snooze cancel-snooze help' ;;
        audio) children='status outputs select follow-default retry help' ;;
        service) children='autostart enable disable start stop status help' ;;
        'service autostart') children='enable disable help' ;;
        *) children= ;;
    esac
}

# Set `before` to the command line up to the cursor.
_klicky_before_cursor() {
    if [[ ${BASH_VERSINFO[0]} -lt 4 || ( ${BASH_VERSINFO[0]} -eq 4 && ${BASH_VERSINFO[1]} -lt 3 ) ]]; then
        local LC_ALL=C # These versions count COMP_POINT in bytes.
    fi
    before=${COMP_LINE:0:COMP_POINT}
}

# Split the line into `words` without quotes, as the shell would pass them. Also
# set `cword` and `current` to the word before the cursor, and `expands` if its value
# depends on an expansion. Readline replaces only the text in $1, so set `kept`,
# `kept_raw` and `kept_quote` to the value, source and open quote of the part of
# that word that stays in the line.
_klicky_parse() {
    local before character expansion='' index inside='' quote='' raw='' start tail='' word=''
    _klicky_before_cursor
    start=$((${#before} - ${#1}))
    for ((index = 0; index <= ${#COMP_LINE}; index++)); do
        if [[ $index -eq $start ]]; then
            kept=$word kept_raw=$raw kept_quote=$quote
        fi
        if [[ $index -eq ${#before} ]]; then
            cword=${#words[@]} current=$word current_raw=$raw expands=$expansion
            words+=("$word")
            inside='' tail=1 word=''
        fi
        character=${COMP_LINE:index:1}
        if [[ ! $character || ( ! $quote && ( $character == ' ' || $character == $'\t' || $character == $'\n' ) ) ]]; then
            # An accepted suggestion separates an option after the cursor. Other
            # text there is the rest of the word being completed.
            [[ $inside && ( ! $tail || $word == -* ) ]] && words+=("$word")
            expansion='' inside='' raw='' tail='' word=''
            continue
        fi
        inside=1 raw+=$character
        [[ $quote != \' && $character == [\$\`] ]] && expansion=1
        case $quote$character in
            \' | \") quote=$character ;;
            "''" | '""') quote= ;;
            \\* | "\"\\"*)
                # A backslash in double quotes is literal before other characters.
                [[ $quote && ${COMP_LINE:index+1:1} != [\$\`\"\\] ]] && word+=\\ && continue
                # The next character is literal. Leave one at or after the cursor alone.
                if [[ $((index + 1)) -ne ${#before} && $((index + 1)) -ne $start ]]; then
                    index=$((index + 1))
                    raw+=${COMP_LINE:index:1} word+=${COMP_LINE:index:1}
                fi
                ;;
            *) word+=$character ;;
        esac
    done
}

# Quote $1 for the open quote in $2, so that the shell reads every character as is.
_klicky_quote() {
    local character index
    quoted=
    for ((index = 0; index < ${#1}; index++)); do
        character=${1:index:1}
        case $2:$character in
            "':'") character="'\\''" ;;
            '":!') character="\"'!'\"" ;; # A backslash would stay in the argument.
            '":'[\$\`\"\\] | :[\ \|\&\;\<\>\(\)\$\`\\\"\'*?[\]#~!{}^]) character="\\$character" ;;
        esac
        quoted+=$character
    done
}

# Add $1 as the value of the whole current word.
_klicky_add() {
    local quoted
    [[ $1 == "$kept"* ]] || return
    _klicky_quote "${1#"$kept"}" "$kept_quote"
    COMPREPLY+=("$quoted")
}

# Add directories that match the current word.
_klicky_directories() {
    local directory home='' prefix=$current quoted
    # Without evaluating the line, an expansion has no known value.
    [[ $expands ]] && return
    if [[ $current_raw == \~/* && ${HOME-} ]]; then
        home=$HOME
        prefix=$home${current#'~'}
    fi
    while IFS= read -r -d '' directory; do
        [[ -d $directory && $directory != *[[:cntrl:]]* ]] || continue
        if [[ $home && ! $kept_raw ]]; then
            # Keep the tilde that was typed.
            _klicky_quote "${directory#"$home"}" ''
            COMPREPLY+=("~$quoted")
            continue
        fi
        [[ $home ]] && directory="~${directory#"$home"}"
        # Klicky reads a leading hyphen as an option until `--`.
        [[ $directory == -* && ! $ended ]] && directory=./$directory
        _klicky_add "$directory"
    done < <(
        shopt -u dotglob failglob nocaseglob nullglob
        # Bash 5.2 otherwise leaves out `./` and `../` after a typed dot.
        shopt -u globskipdots 2>/dev/null || :
        set +f
        unset GLOBIGNORE
        printf '%s\0' "$prefix"*/
    )
    # The next Tab can continue into a subdirectory.
    if [[ ${#COMPREPLY[@]} -eq 1 ]] && type compopt >/dev/null 2>&1; then
        compopt -o nospace
    fi
}

_klicky() {
    local IFS=$' \t\n'
    local current='' current_raw='' cword=0 expands='' kept='' kept_raw='' kept_quote=''
    local children command='' ended='' helping='' operands=0 pending='' seen=' '
    local after=0 at_ended='' at_operands=0 at_pending='' candidates='' index options='' word
    local -a words
    words=()
    COMPREPLY=()
    _klicky_parse "$2"

    for ((index = 1; index < ${#words[@]}; index++)); do
        word=${words[index]}
        if [[ $index -eq $cword ]]; then
            at_ended=$ended at_operands=$operands at_pending=$pending
            after=1 pending=
        elif [[ $pending ]]; then
            # A value can itself be --id, --backend or --.
            pending=
        elif [[ $ended ]]; then
            operands=$((operands + 1))
        elif [[ $word == -- ]]; then
            ended=1
        elif [[ $word == -* ]]; then
            seen+="${word%%=*} "
            [[ $command == 'audio select' && ( $word == --backend || $word == --id ) ]] && pending=$word
        else
            _klicky_children "$command"
            if [[ $after -eq 1 || $operands -gt 0 || " $children " != *" $word "* ]]; then
                operands=$((operands + 1))
            elif [[ $word != help ]]; then
                command="${command:+$command }$word"
            elif [[ $helping ]]; then
                return
            else
                helping=1
            fi
        fi
    done
    [[ $after -eq 1 ]] || return
    ended=$at_ended pending=$at_pending

    # Klicky prints help or its version and ignores the rest.
    case $seen in *' -h '* | *' --help '* | *' -V '* | *' --version '*) return ;; esac

    if [[ $pending || ( $command == 'audio select' && ! $ended && $current == --backend=* ) ]]; then
        [[ $pending == --id ]] && return
        case $OSTYPE in
            linux*) word=pulse-audio ;;
            darwin*) word=core-audio ;;
            *) return ;;
        esac
        [[ $pending ]] || word=--backend=$word
        [[ $word == "$current"* ]] && _klicky_add "$word"
        return
    fi

    if [[ $command == validate-pack && ! $helping && $operands -eq 0 && ( $ended || $current != -* ) ]]; then
        _klicky_directories
    fi
    [[ $ended ]] && return
    if [[ $at_operands -eq 0 ]]; then
        _klicky_children "$command"
        candidates=$children
    fi
    if [[ ! $helping && ( $current == -* || ! $candidates ) ]]; then
        case $command in
            validate-pack) options=--bounded ;;
            switch) [[ $current == -* ]] && options=--live-only ;;
            paths | status) [[ $at_operands -eq 0 ]] && options=--json ;;
            start) [[ $at_operands -eq 0 ]] && options=--benchmark ;;
            'audio select') options='--backend --id' ;;
            update)
                options=--check
                # --json requires --check and conflicts with --yes.
                [[ $seen == *' --check '* && $seen != *' --yes '* ]] && options+=' --json'
                [[ $seen == *' --json '* ]] || options+=' --yes'
                ;;
        esac
        [[ $current == -* ]] && options+=' -h --help'
        [[ $current == -* && ! $command ]] && options+=' -V --version'
    fi
    for word in $candidates $options; do
        [[ $word == "$current"* && $seen != *" $word "* ]] && _klicky_add "$word"
    done
}

complete -F _klicky klicky
