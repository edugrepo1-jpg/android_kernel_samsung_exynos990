#!/system/bin/sh
# Apply the r8s Valhalla CPU minimums and GPU response for a bounded session.
set -eu

usage() {
    echo "Usage: $0 <800000|832000|897000> <duration in seconds>" >&2
    exit 2
}

[ "$#" -eq 2 ] || usage
rate=$1
duration=$2
case "$rate" in 800000|832000|897000) ;; *) usage ;; esac
case "$duration" in ''|*[!0-9]*) usage ;; esac
[ "$duration" -gt 0 ] || usage

if [ "$(id -u)" != 0 ] || [ "$(getprop ro.bootloader | cut -c1-5)" != G780F ]; then
    echo 'This profile requires root on the Exynos SM-G780F.' >&2
    exit 1
fi

cpu=/sys/devices/system/cpu/cpufreq
mali=/sys/devices/platform/18500000.mali
gpu=/sys/kernel/gpu
profile="$gpu/gpu_r8s_profile_max_clock"

validate_cpu() {
    local policy=$1 floor=$2
    case " $(cat "$cpu/$policy/scaling_available_frequencies") " in
        *" $floor "*) ;;
        *) echo "$policy does not list $floor kHz." >&2; return 1 ;;
    esac
    if [ "$floor" -gt "$(cat "$cpu/$policy/scaling_max_freq")" ]; then
        echo "$policy is capped below $floor kHz." >&2
        return 1
    fi
}

write_readback() {
    local value=$1 target=$2
    printf '%s\n' "$value" > "$target" && [ "$(cat "$target")" = "$value" ]
}

validate_cpu policy0 949000
validate_cpu policy4 962000
validate_cpu policy6 962000

if [ "$(cat "$mali/tmu")" != 1 ]; then
    echo 'Mali thermal control must be active.' >&2
    exit 1
fi
case " $(cat "$gpu/gpu_freq_table") " in
    *" $rate "*) ;;
    *) echo "Mali does not list $rate kHz on this r8s." >&2; exit 1 ;;
esac

old_a55=$(cat "$cpu/policy0/scaling_min_freq")
old_a76=$(cat "$cpu/policy4/scaling_min_freq")
old_m5=$(cat "$cpu/policy6/scaling_min_freq")
old_highspeed=$(cat "$mali/highspeed_clock")
old_profile=
if [ -w "$profile" ]; then
    old_profile=$(cat "$profile")
elif [ "$rate" != 800000 ]; then
    echo 'The calibrated r8s GPU profile control is unavailable.' >&2
    exit 1
fi

restore() {
    local status=$?
    trap - EXIT
    write_readback "$old_highspeed" "$mali/highspeed_clock" || status=1
    if [ -n "$old_profile" ]; then
        write_readback "$old_profile" "$profile" || status=1
    fi
    write_readback "$old_a55" "$cpu/policy0/scaling_min_freq" || status=1
    write_readback "$old_a76" "$cpu/policy4/scaling_min_freq" || status=1
    write_readback "$old_m5" "$cpu/policy6/scaling_min_freq" || status=1
    if [ "$status" -ne 0 ]; then
        echo 'The session or restore returned an error. Check the active limits.' >&2
    fi
    exit "$status"
}
trap restore EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

if [ -n "$old_profile" ]; then
    write_readback "$rate" "$profile"
fi
write_readback "$rate" "$mali/highspeed_clock"
write_readback 949000 "$cpu/policy0/scaling_min_freq"
write_readback 962000 "$cpu/policy4/scaling_min_freq"
write_readback 962000 "$cpu/policy6/scaling_min_freq"
printf 'Valhalla r8s profile active for %s seconds. GPU target %s kHz.\n' "$duration" "$rate"
sleep "$duration"
