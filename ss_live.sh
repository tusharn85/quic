#!/bin/bash
# Usage: ./inflight.sh           all streams SRC -> DST, summed (group)
#        ./inflight.sh 40001     only the stream to curl's port 40001
SRC=10.244.1.5      # nginx pod IP (sender), change this
DST=10.244.2.7      # curl pod IP (receiver), change this

FILTER="src $SRC and dst $DST"
[ -n "$1" ] && FILTER="$FILTER and dport = :$1"

while true; do
  ss -tinH "$FILTER" | awk '
    /mss:/ {                          # one stats line per stream
      mss=0; un=0
      for (i=1; i<=NF; i++) {
        split($i, a, ":")
        if (a[1]=="mss")     mss=a[2]
        if (a[1]=="unacked") un=a[2]
      }
      sum += un*mss
    }
    END { print sum/1024 }'           # one number per sample, 0 if idle
  sleep 0.1
done | ttyplot -t "Bytes in flight" -u KB
