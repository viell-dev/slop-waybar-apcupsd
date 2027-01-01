#!/usr/bin/env bash
#
# UPS status module for Waybar.
# Queries apcupsd via apcaccess and outputs JSON for Waybar's custom module.
#
# Output fields: text, alt, tooltip, class, percentage

set -euo pipefail

# --- Settings -------------------------------------------------------------

# 0 = off, 1 = log when the status is unknown, 2 = log every query
DEBUG=${DEBUG:-0}
DEBUG_LOG=${DEBUG_LOG:-/tmp/waybar-apcupsd.log}

# On-battery charge thresholds in percent. 0 disables a threshold.
WARNING_CHARGE=${WARNING_CHARGE:-20}
CRITICAL_CHARGE=${CRITICAL_CHARGE:-0}

# Fallback text for states without a meaningful charge
TEXT_ERROR="Error"
TEXT_ALERT="Alert"
TEXT_UNKNOWN="Unknown"

# --- Output ---------------------------------------------------------------

json_escape() {
    local value=$1
    local code char escape

    value=${value//\\/\\\\}
    value=${value//\"/\\\"}
    value=${value//$'\n'/\\n}

    # JSON forbids raw control characters in strings.
    if [[ "$value" == *[[:cntrl:]]* ]]; then
        for code in {1..31}; do
            printf -v escape '\\u%04x' "$code"
            printf -v char '%b' "\\x${escape: -2}"
            value=${value//"$char"/"$escape"}
        done
    fi

    printf '%s' "$value"
}

emit_json() {
    local text=$1 alt=$2 tooltip=$3 class=$4 percentage=$5

    printf '{"text": "%s", "alt": "%s", "tooltip": "%s", "class": "%s", "percentage": %d}\n' \
        "$(json_escape "$text")" "$alt" "$(json_escape "$tooltip")" "$class" "$percentage"
}

# Report a failure in the bar. Exits 0 because Waybar hides a module whose
# command fails.
exit_with_error() {
    emit_json "$TEXT_ERROR" alert "UPS: $1" critical 0
    exit 0
}

debug_log() {
    # An unwritable log must not take the module down.
    printf '=== %(%F %T)T ===\n%s\n\n' -1 "$RAW" >> "$DEBUG_LOG" || true
}

# --- Validate thresholds --------------------------------------------------

for threshold in "$WARNING_CHARGE" "$CRITICAL_CHARGE"; do
    if [[ ! "$threshold" =~ ^[0-9]{1,3}$ ]] || (( 10#$threshold > 100 )); then
        exit_with_error "Invalid charge threshold config. WARNING_CHARGE and CRITICAL_CHARGE must be integers from 0 to 100."
    fi
done

# Force base 10 so leading zeros are not read as octal.
WARNING_CHARGE=$((10#$WARNING_CHARGE))
CRITICAL_CHARGE=$((10#$CRITICAL_CHARGE))

if (( WARNING_CHARGE != 0 && CRITICAL_CHARGE >= WARNING_CHARGE )); then
    exit_with_error "Invalid charge threshold config. CRITICAL_CHARGE must be lower than WARNING_CHARGE, or WARNING_CHARGE must be 0."
fi

# --- Query apcupsd --------------------------------------------------------

QUERY_FAILED=0
RAW=$(apcaccess 2>&1) || QUERY_FAILED=1

if [[ "$DEBUG" == 2 ]]; then
    debug_log
fi

if (( QUERY_FAILED )); then
    exit_with_error "Cannot query apcupsd${RAW:+$'\n'$RAW}"
elif [[ -z "$RAW" ]]; then
    exit_with_error "apcaccess returned no status data"
fi

# --- Parse the status report ----------------------------------------------
# Each line is "KEY      : value". Values may contain colons.

HAS_STATUS_FIELD=0
STATUS=""
BCHARGE=""
LOADPCT=""
TIMELEFT=""
LINEV=""

while IFS= read -r line; do
    [[ "$line" == *:* ]] || continue
    key=${line%%:*}
    # Without IFS changes, read trims the surrounding whitespace.
    read -r value <<< "${line#*:}"

    case "${key// /}" in
        STATUS)
            STATUS=$value
            HAS_STATUS_FIELD=1
            ;;
        # Drop the units, for example "100.0 Percent" -> "100.0"
        BCHARGE) BCHARGE=${value%% *} ;;
        LOADPCT) LOADPCT=${value%% *} ;;
        TIMELEFT) TIMELEFT=${value%% *} ;;
        LINEV) LINEV=${value%% *} ;;
    esac
done <<< "$RAW"

if (( ! HAS_STATUS_FIELD )); then
    exit_with_error "apcaccess returned malformed status data (missing STATUS field)"
fi

CHARGE=0
CHARGE_VALID=0
if [[ "$BCHARGE" =~ ^(-?)([0-9]+)([.][0-9]+)?$ ]]; then
    CHARGE_VALID=1
    if [[ -z "${BASH_REMATCH[1]}" ]]; then
        CHARGE=$((10#${BASH_REMATCH[2]}))
        CHARGE=$((CHARGE > 100 ? 100 : CHARGE))
    fi
fi

# STATUS holds one or more space-separated flags, for example "ONLINE OVERLOAD".
# "SHUTTING DOWN" is the only one that spans two words.
declare -A FLAGS=()
UNKNOWN_FLAGS=()

read -ra tokens <<< "${STATUS/SHUTTING DOWN/SHUTTING_DOWN}"
for token in "${tokens[@]}"; do
    case "$token" in
        ONLINE|ONBATT|LOWBATT|REPLACEBATT|NOBATT|COMMLOST|OVERLOAD|SHUTTING_DOWN|CAL|TRIM|BOOST|SLAVE|SLAVEDOWN)
            FLAGS[$token]=1
            ;;
        *)
            UNKNOWN_FLAGS+=("$token")
            ;;
    esac
done

has_flag() {
    [[ -n "${FLAGS[$1]:-}" ]]
}

# --- Resolve the displayed state ------------------------------------------
# The power source sets the base state. Problem flags then raise the class and,
# when the charge would be misleading, replace the charge icon and text.

CLASS=""
ALT=""
TEXT=$TEXT_UNKNOWN
WARNINGS=()
INFO_MESSAGES=()

if (( CHARGE_VALID )); then
    TEXT="${CHARGE}%"
fi

# Record a problem. The class only ever goes up.
raise() {
    local class=$1 message=$2

    if [[ "$CLASS" != critical ]]; then
        CLASS=$class
    fi
    WARNINGS+=("$message")
}

show_alert() {
    ALT=alert
    TEXT=$TEXT_ALERT
}

show_unknown() {
    ALT=unknown
    TEXT=$TEXT_UNKNOWN
}

if has_flag ONBATT; then
    POWER=battery
    CLASS=on-battery
    ALT=discharging
    if (( CHARGE_VALID && CRITICAL_CHARGE != 0 && CHARGE <= CRITICAL_CHARGE )); then
        raise critical "Battery charge at or below critical threshold"
    elif (( CHARGE_VALID && WARNING_CHARGE != 0 && CHARGE <= WARNING_CHARGE )); then
        raise warning "Battery charge at or below warning threshold"
    fi
elif has_flag ONLINE; then
    POWER=mains
    CLASS=online
    ALT=charging
else
    POWER=unknown
    CLASS=warning
    show_unknown
fi

# COMMLOST comes first so that every alert below takes precedence over it.
if has_flag COMMLOST; then
    raise warning "COMMUNICATION LOST"
    show_unknown
fi

if has_flag SHUTTING_DOWN; then
    raise critical "SHUTTING DOWN"
    show_alert
fi

if has_flag NOBATT; then
    raise critical "NO BATTERY DETECTED"
    show_alert
fi

if has_flag LOWBATT; then
    case "$POWER" in
        mains) raise warning "Battery low, currently on mains power" ;;
        battery) raise critical "LOW BATTERY - Shutdown imminent" ;;
        unknown)
            raise critical "LOW BATTERY - Power state unknown"
            show_alert
            ;;
    esac
fi

if has_flag REPLACEBATT; then
    raise warning "REPLACE BATTERY"
    [[ "$POWER" != unknown ]] || show_alert
fi

if has_flag OVERLOAD; then
    raise warning "UPS OVERLOADED"
    [[ "$POWER" != unknown ]] || show_alert
fi

if (( ${#UNKNOWN_FLAGS[@]} > 0 )); then
    raise warning "Unknown status flag(s): ${UNKNOWN_FLAGS[*]}"
elif (( ${#FLAGS[@]} == 0 )); then
    # Waybar parses the tooltip as Pango markup, so avoid angle brackets.
    raise warning "Unknown status: (empty)"
fi

if [[ "$DEBUG" == 1 ]] && (( ${#UNKNOWN_FLAGS[@]} > 0 || ${#FLAGS[@]} == 0 )); then
    debug_log
fi

# Informational flags only appear in the tooltip.
if has_flag CAL; then INFO_MESSAGES+=("Calibration in progress."); fi
if has_flag TRIM; then INFO_MESSAGES+=("Voltage trim active."); fi
if has_flag BOOST; then INFO_MESSAGES+=("Voltage boost active."); fi
if has_flag SLAVEDOWN; then
    INFO_MESSAGES+=("Slave not responding.")
elif has_flag SLAVE; then
    INFO_MESSAGES+=("Running as slave.")
fi
if (( ! CHARGE_VALID )); then
    INFO_MESSAGES+=("Battery charge unavailable.")
fi

# --- Build the tooltip ----------------------------------------------------

TOOLTIP_LINES=(
    "${WARNINGS[@]/#/⚠ }"
    "${INFO_MESSAGES[@]/#/ℹ }"
    "Status: $STATUS"
)

if (( CHARGE_VALID )); then
    TOOLTIP_LINES+=("Battery: ${CHARGE}%")
else
    TOOLTIP_LINES+=("Battery: ${BCHARGE:-unavailable}")
fi

# apcupsd leaves out the readings that a UPS model does not support.
if [[ -n "$LOADPCT" ]]; then TOOLTIP_LINES+=("Load: ${LOADPCT}%"); fi
if [[ -n "$TIMELEFT" ]]; then TOOLTIP_LINES+=("Runtime: ${TIMELEFT} min"); fi
if [[ -n "$LINEV" ]]; then TOOLTIP_LINES+=("Line: ${LINEV} V"); fi

printf -v TOOLTIP '%s\n' "${TOOLTIP_LINES[@]}"

emit_json "$TEXT" "$ALT" "${TOOLTIP%$'\n'}" "$CLASS" "$CHARGE"
