# shellcheck shell=bash
# UTC times for the schedule (go-live, stop-at), in plain bash arithmetic. Sourced, never run:
#   on the laptop by lib.sh (ops.sh schedule), on the VM by edgewise-schedule and edgewise-idle-stop
#   (installed there as /usr/local/lib/edgewise/clock.sh).
#
# Why not `date -d`: the laptop's date is BSD's and the VM's is GNU's, and they parse differently. Every
# comparison that decides whether the VM stops is made here, the same way on both, from one function each
# way. `date` is used only for "now" (date -u +%s, the same on both) and, on the laptop, to show a time in
# another zone.
#
# A time is accepted only in UTC: 2026-12-12T02:00:00Z, 2026-12-12T02:00Z or 2026-12-12T02:00:00+00:00.
# It is written back one way only: 2026-12-12T02:00:00Z.

# clock_now: seconds since 1970, UTC.
clock_now() { date -u +%s; }

# _clock_days <y> <m> <d>: days since 1970-01-01 (proleptic Gregorian; H. Hinnant's days_from_civil).
_clock_days() {
  local y=$1 m=$2 d=$3 era yoe doy doe
  ((m <= 2)) && y=$((y - 1))
  era=$((y / 400))
  yoe=$((y - era * 400))
  if ((m > 2)); then doy=$(((153 * (m - 3) + 2) / 5 + d - 1)); else doy=$(((153 * (m + 9) + 2) / 5 + d - 1)); fi
  doe=$((yoe * 365 + yoe / 4 - yoe / 100 + doy))
  echo $((era * 146097 + doe - 719468))
}

# clock_iso <epoch>: 2026-12-12T02:00:00Z.
clock_iso() {
  local s=$1 z era doe yoe y doy mp d m
  [[ "$s" =~ ^[0-9]+$ ]] || return 1
  z=$((s / 86400 + 719468))
  era=$((z / 146097))
  doe=$((z - era * 146097))
  yoe=$(((doe - doe / 1460 + doe / 36524 - doe / 146096) / 365))
  y=$((yoe + era * 400))
  doy=$((doe - (365 * yoe + yoe / 4 - yoe / 100)))
  mp=$(((5 * doy + 2) / 153))
  d=$((doy - (153 * mp + 2) / 5 + 1))
  if ((mp < 10)); then m=$((mp + 3)); else m=$((mp - 9)); fi
  ((m <= 2)) && y=$((y + 1))
  printf '%04d-%02d-%02dT%02d:%02d:%02dZ\n' "$y" "$m" "$d" $((s % 86400 / 3600)) $((s % 3600 / 60)) $((s % 60))
}

# clock_parse <time>: its epoch, or status 1 when it is not a real UTC time in one of the accepted forms.
# A date that does not exist (2026-02-30, 24:00) fails: the epoch has to give back the same time.
clock_parse() {
  local t="$1" y mo d h mi s=00 epoch
  if [[ "$t" =~ ^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2})(:([0-9]{2}))?(Z|\+00:00)$ ]]; then
    y=${BASH_REMATCH[1]} mo=${BASH_REMATCH[2]} d=${BASH_REMATCH[3]} h=${BASH_REMATCH[4]} mi=${BASH_REMATCH[5]}
    [[ -n "${BASH_REMATCH[7]}" ]] && s=${BASH_REMATCH[7]}
  else
    return 1
  fi
  ((10#$y >= 1970 && 10#$mo >= 1 && 10#$mo <= 12 && 10#$d >= 1 && 10#$d <= 31 && 10#$h <= 23 && 10#$mi <= 59 && 10#$s <= 59)) || return 1
  epoch=$(($(_clock_days $((10#$y)) $((10#$mo)) $((10#$d))) * 86400 + 10#$h * 3600 + 10#$mi * 60 + 10#$s))
  [[ "$(clock_iso "$epoch")" == "$y-$mo-${d}T$h:$mi:${s}Z" ]] || return 1
  echo "$epoch"
}

# clock_norm <time>: the one written form (2026-12-12T02:00:00Z), or status 1.
clock_norm() {
  local e
  e="$(clock_parse "$1")" || return 1
  clock_iso "$e"
}

# clock_in <zone> <epoch>: the time in that zone, e.g. "Fri Dec 11 18:00 PST". GNU date first, then BSD.
clock_in() {
  TZ="$1" date -d "@$2" '+%a %b %d %H:%M %Z' 2>/dev/null || TZ="$1" date -r "$2" '+%a %b %d %H:%M %Z' 2>/dev/null || echo "?"
}

# clock_systemd <epoch>: the same instant as a systemd OnCalendar value, e.g. "2026-12-12 02:00:00 UTC".
clock_systemd() {
  local iso
  iso="$(clock_iso "$1")" || return 1
  iso="${iso%Z}"
  echo "${iso/T/ } UTC"
}
