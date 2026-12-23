#!/usr/bin/env bash
# Fail and name the holder of every given TCP port that already has a listener.
# Usage: scripts/require-free-ports.sh PORT...
# Exit: 0 all free, 1 a port is in use, 2 the check could not run. It never stops a program.
set -euo pipefail

# Report why the check cannot run; never let that look like "free"
die() {
    echo "$1" >&2
    exit 2
}

# Exit unless $1 is a port number from 1 to 65535
require_port_number() {
    if [[ "$1" =~ ^[1-9][0-9]{0,4}$ ]] && [ "$1" -le 65535 ]; then
        return 0
    fi
    die "Not a port number (1-65535): '$1'"
}

# Print the parent process id of $1, or nothing if it has already exited
parent_of() {
    local key value
    while read -r key value; do
        if [ "$key" = "PPid:" ]; then
            echo "$value"
            return 0
        fi
    done 2>/dev/null <"/proc/$1/status"
}

# Print one line for port $1 from the `ss` listener lines in $2
report_holder() {
    local port="$1" rest="$2" pid parent
    local entry='"([^"]*)",pid=([0-9]+),'
    local -A names=()
    # Holders in the order `ss` lists them: an associative array iterates in hash order
    local -a pids=()

    # Collect every visible owner once, whatever number of sockets or descriptors it holds
    while [[ "$rest" =~ $entry ]]; do
        if [ -z "${names[${BASH_REMATCH[2]}]:-}" ]; then
            pids+=("${BASH_REMATCH[2]}")
        fi
        names["${BASH_REMATCH[2]}"]="${BASH_REMATCH[1]}"
        rest="${rest#*"${BASH_REMATCH[0]}"}"
    done

    # Name the holder that did not get the socket from another holder (uvicorn --reload shares it)
    for pid in "${pids[@]}"; do
        parent="$(parent_of "$pid")" || parent=""
        if [ -n "$parent" ] && [ -n "${names[$parent]:-}" ]; then
            continue
        fi
        echo "Port $port is in use by ${names[$pid]} (process $pid). Stop it first: kill $pid" >&2
        return 0
    done

    # `ss` shows no owner for sockets of other users
    echo "Port $port is in use by a program of another user." >&2
}

# Check every port, report all held ones, then fail if there was any
main() {
    local port listeners held=0
    if [ "$#" -eq 0 ]; then
        die "usage: $0 PORT..."
    fi
    # Refuse bad arguments before reporting anything
    for port in "$@"; do
        require_port_number "$port"
    done
    if ! command -v ss >/dev/null; then
        die "Cannot check the ports: ss is not on PATH (package iproute2)."
    fi

    for port in "$@"; do
        listeners="$(ss -ltnpH "sport = :$port")" || die "Could not check port $port: ss failed."
        # No listener line means the port is free
        if [ -z "$listeners" ]; then
            continue
        fi
        report_holder "$port" "$listeners"
        held=1
    done
    exit "$held"
}

main "$@"
