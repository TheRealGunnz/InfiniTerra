#!/bin/sh
# Also restarts unhealthy Docker containers.
# Restarts InfiniTerra when it is running but no longer answers (Restart=always
# only covers a process that exits). SIGABRT with PYTHONFAULTHANDLER=1 writes
# every thread's stack to the journal and to data/freezes/ before it dies.
URL=${WATCHDOG_URL:-http://127.0.0.1:52017/healthz}
UNIT=${WATCHDOG_UNIT:-infiniterra.service}
OUT=$(dirname "$0")/../data/freezes
# Docker restarts a container that exits, but not one that hangs: restart those
# whose health check says "unhealthy", at most once in 15 minutes each.
# Set WATCHDOG_REPORTS to a folder to get one JSON file per restart, for a chat
# bot or other notifier to send on. Unset: nothing is written.
REPORTS=${WATCHDOG_REPORTS:-}
report() {  # what, reason
    [ -n "$REPORTS" ] || return 0
    mkdir -p "$REPORTS" && python3 -I -c 'import json, sys, time
json.dump({"time": time.time(), "what": sys.argv[1], "reason": sys.argv[2]}, sys.stdout)' \
        "$1" "$2" > "$REPORTS/.new" && mv "$REPORTS/.new" "$REPORTS/$(date +%s%N).json"
}

# where the main thread was, from a faulthandler dump: the innermost line, and
# the innermost line of our own code
stuck_at() {
    awk '/Current thread/ {on=1; next}
         on && /File "/ {sub(/.*File "/, ""); sub(/"/, ""); sub(/.*site-packages\//, ""); sub(/.*\/infiniterra\//, "")
                        if (!top) {top=1; print "stuck in " $0}
                        if ($0 ~ /^app\//) {print "called from " $0; exit}
                        next}
         on && top {exit}' "$1"
}

STAMPS=${XDG_RUNTIME_DIR:-/tmp}/watchdog-restarts
mkdir -p "$STAMPS"
check_containers() {
    for name in $(timeout 20 docker ps --filter health=unhealthy --format '{{.Names}}'); do
        [ -n "$(find "$STAMPS/$name" -mmin -15 2>/dev/null)" ] && continue
        touch "$STAMPS/$name"
        echo "container $name is unhealthy: restarting it"
        why=$(timeout 20 docker inspect "$name" --format '{{with .State.Health}}{{range .Log}}exit {{.ExitCode}}: {{.Output}}{{"\n"}}{{end}}{{end}}' | grep . | tail -n 1 | cut -c1-300)
        done_="restarted"
        timeout 90 docker restart "$name" >/dev/null || { done_="the restart FAILED"; echo "could not restart $name"; }
        report "Container $name" "its health check reported unhealthy ($done_). Last check: ${why:-no output}"
    done
}

fails=0
while sleep 20; do
    check_containers
    # not "active" means starting or stopped on purpose: leave it alone
    if [ "$(systemctl --user is-active "$UNIT")" != active ] ||
       curl -fsS -m 10 -o /dev/null "$URL" 2>/dev/null; then
        fails=0
        continue
    fi
    fails=$((fails + 1))
    echo "$UNIT did not answer ($fails/4)"
    [ "$fails" -lt 4 ] && continue
    pid=$(systemctl --user show -p MainPID --value "$UNIT")
    [ "$pid" -gt 0 ] || continue
    mkdir -p "$OUT"
    file="$OUT/$(date +%Y%m%d-%H%M%S).log"
    ps -o pid,etime,time,pcpu,rss,stat -p "$pid" > "$file"
    since=$(date '+%Y-%m-%d %H:%M:%S')
    echo "frozen: dumping stacks and restarting (pid $pid), see $file"
    kill -ABRT "$pid"
    sleep 10
    [ "$(systemctl --user show -p MainPID --value "$UNIT")" = "$pid" ] && kill -KILL "$pid"
    journalctl --user -u "$UNIT" --since "$since" --no-pager >> "$file"
    where=$(stuck_at "$file")
    report "${UNIT%.service}" "it stopped answering (4 checks in a row).
${where:-No stack was recorded.}
Full report: data/freezes/${file##*/}"
    fails=0
done
