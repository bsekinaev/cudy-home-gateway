#!/bin/sh
# Read-only статус MAIN VPN CUDY Home Gateway.

hg_vpn_is_ipv4() {
    value="$1"

    printf '%s\n' "$value" | awk -F. '
        NF != 4 { exit 1 }
        {
            for (i = 1; i <= 4; i++) {
                if ($i !~ /^[0-9]+$/ || $i < 0 || $i > 255)
                    exit 1
            }
        }
    '
}

hg_vpn_main_process_running() {
    profile="$1"
    [ -n "$profile" ] || return 1

    config_path="/tmp/etc/passwall2/${profile}.json"
    ps w 2>/dev/null | awk -v config_path="$config_path" '
        index($0, "xray") && index($0, config_path) { found = 1 }
        END { exit(found ? 0 : 1) }
    '
}

hg_vpn_collect() {
    HG_VPN_PASSWALL_ENABLED='unknown'
    HG_VPN_MAIN_STATE='UNKNOWN'
    HG_VPN_MAIN_CONFIG_STATE='UNKNOWN'
    HG_VPN_MAIN_PROFILE=''
    HG_VPN_MAIN_PROFILE_ENABLED='unknown'
    HG_VPN_MAIN_NODE=''
    HG_VPN_MAIN_NAME=''
    HG_VPN_ACTIVE_NAME=''
    HG_VPN_MAIN_SOCKS_HOST="${HG_MAIN_SOCKS_HOST:-127.0.0.1}"
    HG_VPN_MAIN_SOCKS_PORT=''
    HG_VPN_MAIN_XRAY_STATE='UNKNOWN'
    HG_VPN_AUTOSWITCH_ENABLED='unknown'
    HG_VPN_BACKUP_NODES=''
    HG_VPN_ACTIVE_NODE=''
    HG_VPN_ACTIVE_NODE_STATE='UNKNOWN'
    HG_VPN_EGRESS_STATE='UNKNOWN'
    HG_VPN_EGRESS_IPV4=''
    HG_VPN_EGRESS_SOURCE='live_probe'
    primary_provider="${HG_MAIN_EGRESS_PROVIDER:-api.ipify.org}"
    secondary_provider="${HG_MAIN_EGRESS_SECONDARY_PROVIDER:-ipv4.icanhazip.com}"
    HG_VPN_EGRESS_PROVIDER=''
    HG_VPN_EGRESS_CHECKED_AT=''
    HG_VPN_EGRESS_PROBE_ATTEMPTS='0'

    probe_timeout=6
    [ "${HG_MONITOR_ACTIVE:-0}" != 1 ] || probe_timeout=4
    egress_cache_file="${HG_MAIN_EGRESS_CACHE_FILE:-/tmp/home-gateway-main-egress.cache}"
    egress_cache_ttl="${HG_MAIN_EGRESS_CACHE_TTL:-300}"
    egress_probe_url="${HG_MAIN_EGRESS_PROBE_URL:-https://api.ipify.org}"
    secondary_probe_url="${HG_MAIN_EGRESS_SECONDARY_PROBE_URL:-https://ipv4.icanhazip.com/}"

    case "$egress_cache_ttl" in
        ''|*[!0-9]*) egress_cache_ttl=300 ;;
    esac

    if ! command -v uci >/dev/null 2>&1; then
        return 0
    fi

    passwall_enabled="$(uci -q get 'passwall2.@global[0].enabled' 2>/dev/null || true)"
    case "$passwall_enabled" in
        1) HG_VPN_PASSWALL_ENABLED='true' ;;
        0) HG_VPN_PASSWALL_ENABLED='false' ;;
    esac

    HG_VPN_MAIN_PROFILE="$(uci -q get passwall2.rulenode.default_node 2>/dev/null || true)"

    if [ -n "$HG_VPN_MAIN_PROFILE" ]; then
        profile_type="$(uci -q get "passwall2.${HG_VPN_MAIN_PROFILE}" 2>/dev/null || true)"
        profile_enabled="$(uci -q get "passwall2.${HG_VPN_MAIN_PROFILE}.enabled" 2>/dev/null || true)"
        HG_VPN_MAIN_NODE="$(uci -q get "passwall2.${HG_VPN_MAIN_PROFILE}.node" 2>/dev/null || true)"
        HG_VPN_MAIN_SOCKS_PORT="$(uci -q get "passwall2.${HG_VPN_MAIN_PROFILE}.port" 2>/dev/null || true)"
        autoswitch_enabled="$(uci -q get "passwall2.${HG_VPN_MAIN_PROFILE}.enable_autoswitch" 2>/dev/null || true)"
        HG_VPN_BACKUP_NODES="$(uci -q get "passwall2.${HG_VPN_MAIN_PROFILE}.autoswitch_backup_node" 2>/dev/null || true)"

        case "$profile_enabled" in
            1) HG_VPN_MAIN_PROFILE_ENABLED='true' ;;
            0) HG_VPN_MAIN_PROFILE_ENABLED='false' ;;
        esac
        case "$autoswitch_enabled" in
            1) HG_VPN_AUTOSWITCH_ENABLED='true' ;;
            0) HG_VPN_AUTOSWITCH_ENABLED='false' ;;
        esac

        if [ -n "$HG_VPN_MAIN_NODE" ]; then
            HG_VPN_MAIN_NAME="$(uci -q get "passwall2.${HG_VPN_MAIN_NODE}.remarks" 2>/dev/null || true)"
        fi

        case "$HG_VPN_MAIN_SOCKS_PORT" in
            ''|*[!0-9]*) port_valid='false' ;;
            *) port_valid='true' ;;
        esac

        if [ "$HG_VPN_PASSWALL_ENABLED" = 'false' ] || [ "$HG_VPN_MAIN_PROFILE_ENABLED" = 'false' ]; then
            HG_VPN_MAIN_CONFIG_STATE='DOWN'
        elif [ "$HG_VPN_PASSWALL_ENABLED" = 'true' ] && \
             [ "$profile_type" = 'socks' ] && \
             [ "$HG_VPN_MAIN_PROFILE_ENABLED" = 'true' ] && \
             [ -n "$HG_VPN_MAIN_NODE" ] && \
             [ "$port_valid" = 'true' ]; then
            HG_VPN_MAIN_CONFIG_STATE='OK'
        elif [ "$HG_VPN_PASSWALL_ENABLED" = 'true' ]; then
            HG_VPN_MAIN_CONFIG_STATE='DEGRADED'
        fi
    elif [ "$HG_VPN_PASSWALL_ENABLED" = 'false' ]; then
        HG_VPN_MAIN_CONFIG_STATE='DOWN'
    fi

    case "$HG_VPN_MAIN_CONFIG_STATE" in
        OK)
            if hg_vpn_main_process_running "$HG_VPN_MAIN_PROFILE"; then
                HG_VPN_MAIN_XRAY_STATE='OK'
                if [ "$HG_VPN_MAIN_PROFILE" = socks_P8ART ] && [ -r /tmp/etc/passwall2/var ]; then
                    observed="$(awk '/^socks_P8ART="[a-zA-Z0-9_]+"$/ { split($0, fields, "\""); node=fields[2] } END { print node }' /tmp/etc/passwall2/var 2>/dev/null)" || observed=''
                    if [ -n "$observed" ] && [ "${#observed}" -le 64 ] &&
                        [ "$(uci -q get "passwall2.$observed" 2>/dev/null || true)" = nodes ]; then
                        HG_VPN_ACTIVE_NODE="$observed"
                        HG_VPN_ACTIVE_NODE_STATE='OK'
                        HG_VPN_ACTIVE_NAME="$(uci -q get "passwall2.$observed.remarks" 2>/dev/null || true)"
                    fi
                fi
            else
                HG_VPN_MAIN_XRAY_STATE='DOWN'
            fi
            ;;
        DOWN)
            HG_VPN_MAIN_XRAY_STATE='DOWN'
            ;;
    esac

    now="$(date '+%s' 2>/dev/null || true)"
    case "$now" in
        ''|*[!0-9]*) now='' ;;
    esac

    # Reuse only evidence tied to this WAN and the generated SOCKS config.
    vpn_cache_context=''
    vpn_wan_context="${HG_NETWORK_PATH_CONTEXT:-}"
    case "$HG_VPN_MAIN_PROFILE" in
        ''|*[!A-Za-z0-9_-]*) ;;
        *)
            vpn_config="${HG_MONITOR_GENERATED_DIR:-/tmp/etc/passwall2}/${HG_VPN_MAIN_PROFILE}.json"
            if [ "${#vpn_wan_context}" = 64 ] && [ -f "$vpn_config" ] && [ ! -L "$vpn_config" ]; then
                vpn_config_hash="$(sha256sum "$vpn_config" 2>/dev/null | awk '{print $1}')"
                if [ "${#vpn_config_hash}" = 64 ]; then
                    vpn_cache_context="$(printf '%s\n' "$HG_NETWORK_PATH_CONTEXT" "$vpn_config_hash" "$HG_VPN_MAIN_PROFILE" "$HG_VPN_MAIN_NODE" "$HG_VPN_ACTIVE_NODE" "$HG_VPN_MAIN_SOCKS_HOST" "$HG_VPN_MAIN_SOCKS_PORT" "$egress_probe_url" "$secondary_probe_url" "$primary_provider" "$secondary_provider" | sha256sum | awk '{print $1}')"
                fi
            fi
            ;;
    esac
    cache_checked_at=''
    cache_ipv4=''
    cache_provider=''
    if [ -r "$egress_cache_file" ]; then
        set -- $(awk 'NR == 1 && NF == 4 { print $1, $2, $3, $4; exit }' "$egress_cache_file" 2>/dev/null || true)
        cache_checked_at="${1:-}"
        cache_ipv4="${2:-}"
        cache_provider="${3:-}"

        case "$cache_checked_at" in
            ''|*[!0-9]*) cache_checked_at='' ;;
        esac
        if [ -z "$vpn_cache_context" ] || [ "${4:-}" != "$vpn_cache_context" ] || ! hg_vpn_is_ipv4 "$cache_ipv4"; then
            cache_ipv4=''
            cache_provider=''
        fi
    fi

    if [ "$HG_VPN_MAIN_XRAY_STATE" != 'OK' ]; then
        if [ -n "$cache_ipv4" ]; then
            HG_VPN_EGRESS_IPV4="$cache_ipv4"
            HG_VPN_EGRESS_SOURCE='stale_cache'
            HG_VPN_EGRESS_CHECKED_AT="$cache_checked_at"
            HG_VPN_EGRESS_PROVIDER="$cache_provider"
        fi
        if [ "$HG_VPN_MAIN_XRAY_STATE" = 'DOWN' ]; then
            HG_VPN_EGRESS_STATE='DOWN'
            HG_VPN_MAIN_STATE='DOWN'
        fi
        return 0
    fi

    if [ -n "$now" ] && [ -n "$cache_checked_at" ] && [ -n "$cache_ipv4" ]; then
        cache_age=$((now - cache_checked_at))
        if [ "$cache_age" -ge 0 ] && [ "$cache_age" -lt "$egress_cache_ttl" ]; then
            HG_VPN_EGRESS_STATE='OK'
            HG_VPN_EGRESS_IPV4="$cache_ipv4"
            HG_VPN_EGRESS_SOURCE='cache'
            HG_VPN_EGRESS_CHECKED_AT="$cache_checked_at"
            HG_VPN_EGRESS_PROVIDER="$cache_provider"
            HG_VPN_MAIN_STATE='OK'
            return 0
        fi
    fi

    HG_VPN_EGRESS_CHECKED_AT="$now"

    if command -v curl >/dev/null 2>&1 && [ -n "$HG_VPN_MAIN_SOCKS_PORT" ]; then
        HG_VPN_EGRESS_PROBE_ATTEMPTS='1'
        vpn_ipv4="$(
            curl -4 -fsS \
                --socks5-hostname "${HG_VPN_MAIN_SOCKS_HOST}:${HG_VPN_MAIN_SOCKS_PORT}" \
                --connect-timeout 2 \
                --max-time "$probe_timeout" \
                "$egress_probe_url" 2>/dev/null |
                awk 'NR == 1 { gsub(/[[:space:]]/, ""); print; exit }' || true
        )"

        if hg_vpn_is_ipv4 "$vpn_ipv4"; then
            HG_VPN_EGRESS_IPV4="$vpn_ipv4"
            HG_VPN_EGRESS_SOURCE='live_probe'
            HG_VPN_EGRESS_PROVIDER="$primary_provider"
            HG_VPN_EGRESS_STATE='OK'
            HG_VPN_MAIN_STATE='OK'

            if [ -n "$now" ] && [ -n "$vpn_cache_context" ]; then
                printf '%s %s %s %s\n' "$now" "$vpn_ipv4" "$primary_provider" "$vpn_cache_context" >"$egress_cache_file" 2>/dev/null || true
            fi
            return 0
        fi

        if [ -n "$secondary_probe_url" ] && [ "$secondary_probe_url" != "$egress_probe_url" ]; then
            HG_VPN_EGRESS_PROBE_ATTEMPTS='2'
            vpn_ipv4="$(
                curl -4 -fsS \
                    --socks5-hostname "${HG_VPN_MAIN_SOCKS_HOST}:${HG_VPN_MAIN_SOCKS_PORT}" \
                    --connect-timeout 2 \
                    --max-time "$probe_timeout" \
                    "$secondary_probe_url" 2>/dev/null |
                    awk 'NR == 1 { gsub(/[[:space:]]/, ""); print; exit }' || true
            )"

            if hg_vpn_is_ipv4 "$vpn_ipv4"; then
                HG_VPN_EGRESS_IPV4="$vpn_ipv4"
                HG_VPN_EGRESS_SOURCE='live_probe'
                HG_VPN_EGRESS_PROVIDER="$secondary_provider"
                HG_VPN_EGRESS_STATE='OK'
                HG_VPN_MAIN_STATE='OK'

                if [ -n "$now" ] && [ -n "$vpn_cache_context" ]; then
                    printf '%s %s %s %s\n' "$now" "$vpn_ipv4" "$secondary_provider" "$vpn_cache_context" >"$egress_cache_file" 2>/dev/null || true
                fi
                return 0
            fi
        fi
    fi

    if [ -n "$cache_ipv4" ]; then
        HG_VPN_EGRESS_IPV4="$cache_ipv4"
        HG_VPN_EGRESS_SOURCE='stale_cache'
        HG_VPN_EGRESS_CHECKED_AT="$cache_checked_at"
        HG_VPN_EGRESS_PROVIDER="$cache_provider"
    fi

    # Локальный Xray работает, но внешний путь не удалось подтвердить.
    HG_VPN_EGRESS_STATE='UNKNOWN'
    HG_VPN_MAIN_STATE='DEGRADED'
}

# Stage 0.8 read-only planning boundary. This is not a candidate network preflight.
# The private PassWall helper contract and writer coordination must be audited
# before any MAIN mutation can be implemented. No UCI set/commit or restart here.
hg_main_transaction_plan() (
    candidate="$1"
    mode="${2:-plan}"
    case "$candidate" in ''|*[!a-zA-Z0-9_]* )
        printf '{"schema_version":1,"status":"INVALID_CANDIDATE","apply_supported":false}\n'
        exit 2 ;;
    esac
    [ "${#candidate}" -le 64 ] || {
        printf '{"schema_version":1,"status":"INVALID_CANDIDATE","apply_supported":false}\n'
        exit 2
    }
    set -o pipefail
    hg_main_plan_blocked() {
        printf '{"schema_version":1,"status":"%s","apply_supported":false,"preflight_passed":false,"snapshot_ready":false}\n' "$1"
        exit 70
    }
    # Each observation is bounded and private; neither config nor node IDs are
    # returned. Independent reads are explicitly not a transaction snapshot.
    hg_main_plan_get() {
        # Sentinel preserves LF bytes across command substitution so truncation
        # cannot turn an oversized multiline value into a valid short scalar.
        value="$(timeout -k 1 5 uci -q get "$1" 2>/dev/null | head -c 66
            read_rc="$?"
            [ "$read_rc" -eq 0 ] || exit 1
            printf '.')" || return 1
        value="${value%?}"
        [ "${#value}" -le 65 ] || return 1
        newline="$(printf '\n.')"; newline="${newline%.}"
        case "$value" in *"$newline") value="${value%"$newline"}" ;; *) return 1 ;; esac
        case "$value" in *"$newline"*) return 1 ;; esac
        printf '%s' "$value"
    }
    hg_main_preflight_hash() {
        [ -f "$source_config" ] && [ ! -L "$source_config" ] || return 1
        bytes="$(stat -c %s "$source_config")" || return 1
        case "$bytes" in ''|*[!0-9]*) return 1 ;; esac
        [ "${#bytes}" -le 6 ] && [ "$bytes" -gt 0 ] && [ "$bytes" -le 262144 ] || return 1
        sha256sum "$source_config" | awk '{ print $1 }'
    }
    hg_main_preflight_writer_clear() {
        processes="$(ps w 2>/dev/null)" || return 1
        printf '%s\n' "$processes" | awk '
            /\/usr\/share\/passwall2\/socks_auto_switch[.]sh[[:space:]]+socks_P8ART([[:space:]]|$)/ { found = 1 }
            END { exit found ? 1 : 0 }
        '
    }
    if [ "$mode" != plan ]; then
        source_config="${HG_MAIN_CONFIG_FILE:-/etc/config/passwall2}"
        before="$(hg_main_preflight_hash)" || hg_main_plan_blocked CONFIG_READ_FAILED
        [ "${#before}" -eq 64 ] || hg_main_plan_blocked CONFIG_READ_FAILED
    fi
    command -v uci >/dev/null 2>&1 || hg_main_plan_blocked UCI_UNAVAILABLE
    pending="$(timeout -k 1 5 uci -q changes passwall2 2>/dev/null | head -c 65)" || hg_main_plan_blocked UCI_READ_FAILED
    [ -z "$pending" ] || hg_main_plan_blocked UNCOMMITTED_CONFIG
    enabled="$(hg_main_plan_get 'passwall2.@global[0].enabled')" || hg_main_plan_blocked UCI_READ_FAILED
    profile="$(hg_main_plan_get passwall2.rulenode.default_node)" || hg_main_plan_blocked UCI_READ_FAILED
    [ "$enabled" = 1 ] && [ "$profile" = socks_P8ART ] || hg_main_plan_blocked UNSUPPORTED_MAIN_PROFILE
    profile_type="$(hg_main_plan_get passwall2.socks_P8ART)" || hg_main_plan_blocked UCI_READ_FAILED
    active="$(hg_main_plan_get passwall2.socks_P8ART.enabled)" || hg_main_plan_blocked UCI_READ_FAILED
    port="$(hg_main_plan_get passwall2.socks_P8ART.port)" || hg_main_plan_blocked UCI_READ_FAILED
    [ "$profile_type" = socks ] && [ "$active" = 1 ] && [ "$port" = 1082 ] || hg_main_plan_blocked UNSUPPORTED_MAIN_PROFILE
    autoswitch="$(hg_main_plan_get passwall2.socks_P8ART.enable_autoswitch)" || hg_main_plan_blocked UCI_READ_FAILED
    [ "$autoswitch" = 0 ] || hg_main_plan_blocked AUTOSWITCH_REQUIRES_OWNER
    current="$(hg_main_plan_get passwall2.socks_P8ART.node)" || hg_main_plan_blocked UCI_READ_FAILED
    case "$current" in ''|*[!a-zA-Z0-9_]* ) hg_main_plan_blocked INVALID_CURRENT_NODE ;; esac
    candidate_type="$(hg_main_plan_get "passwall2.$candidate")" || hg_main_plan_blocked CANDIDATE_UNAVAILABLE
    [ "$candidate_type" = nodes ] || hg_main_plan_blocked INVALID_CANDIDATE_TYPE
    # Re-observe pending edits; still no claim of generation-consistent reads.
    pending="$(timeout -k 1 5 uci -q changes passwall2 2>/dev/null | head -c 65)" || hg_main_plan_blocked UCI_READ_FAILED
    [ -z "$pending" ] || hg_main_plan_blocked UNCOMMITTED_CONFIG
    if [ "$mode" != plan ]; then
        [ "$candidate" != "$current" ] || hg_main_plan_blocked CANDIDATE_ALREADY_CONFIGURED
        hg_main_preflight_writer_clear || hg_main_plan_blocked RUNTIME_WRITER_PRESENT_OR_UNKNOWN
        [ "$(hg_main_preflight_hash)" = "$before" ] || hg_main_plan_blocked CONFIG_CHANGED
        hg_candidate_check "$candidate" >/dev/null 2>&1 || hg_main_plan_blocked CANDIDATE_PROBE_FAILED
        pending="$(timeout -k 1 5 uci -q changes passwall2 2>/dev/null | head -c 65)" ||
            hg_main_plan_blocked UCI_READ_FAILED
        [ -z "$pending" ] || hg_main_plan_blocked UNCOMMITTED_CONFIG
        hg_main_preflight_writer_clear || hg_main_plan_blocked RUNTIME_WRITER_PRESENT_OR_UNKNOWN
        [ "$(hg_main_preflight_hash)" = "$before" ] || hg_main_plan_blocked CONFIG_CHANGED
        if [ "$mode" = prepare ]; then
            [ "$(id -u)" -eq 0 ] || hg_main_plan_blocked ROOT_REQUIRED
            transaction_id="$(tr -d '-' </proc/sys/kernel/random/uuid)" ||
                hg_main_plan_blocked TRANSACTION_ID_UNAVAILABLE
            umask 077
            printf '{"schema_version":1,"phase":"PREPARED","id":"%s","candidate":"%s","before_sha256":"%s"}\n'                 "$transaction_id" "$candidate" "$before" |
                ucode "${HG_LIBDIR}/incidents.uc" "$0" transaction-prepare
            exit "$?"
        fi
        printf '{"schema_version":1,"status":"CANDIDATE_REACHABLE","apply_supported":false,"preflight_passed":true,"snapshot_ready":false}\n'
        exit 0
    fi
    same=false
    [ "$candidate" != "$current" ] || same=true
    printf '{"schema_version":1,"status":"PREFLIGHT_ADAPTER_REQUIRED","candidate_exists":true,"same_as_configured_main":%s,"observation_only":true,"apply_supported":false,"preflight_passed":false,"snapshot_ready":false,"blockers":["AUDITED_PASSWALL_HELPERS","WRITER_COORDINATION","LAN_TAILSCALE_RECOVERY","TRANSACTION_SNAPSHOT_JOURNAL"]}\n' "$same"
    exit 70
)

# The cache identifies PassWall2's selected node. The listener, executable,
# arguments, process start time and generated file identify its SOCKS instance.
hg_main_runtime_identity() (
    set -o pipefail
    expected="$1"
    runtime_dir=/tmp/etc/passwall2
    config_path="$runtime_dir/socks_P8ART.json"
    [ "$(timeout -k 1 5 uci -q get passwall2.rulenode.default_node)" = socks_P8ART ] || return 1
    awk -v expected="socks_P8ART=\"$expected\"" '
        /^socks_P8ART=/ { count++; if ($0 == expected) matched++ }
        END { exit !(count == 1 && matched == 1) }
    ' "$runtime_dir/var" || return 1

    pid="$(timeout -k 1 5 netstat -lntp | awk '
        $4 == "127.0.0.1:1082" && $6 == "LISTEN" {
            count++
            if ($7 ~ /^[0-9]+\/xray$/) { split($7, fields, "/"); pid=fields[1] }
        }
        END { if (count != 1 || !pid) exit 1; print pid }
    ')" || return 1
    [ "$(readlink "/proc/$pid/exe")" = /usr/bin/xray ] || return 1
    tr '\000' '\n' < "/proc/$pid/cmdline" | awk -v config="$config_path" '
        previous == "-c" && $0 == config { found=1 }
        { previous=$0 }
        END { exit !found }
    ' || return 1
    start="$(awk '$2 == "(xray)" && $22 ~ /^[0-9]+$/ { print $22 }' "/proc/$pid/stat")" || return 1
    [ -n "$start" ] && [ -f "$config_path" ] && [ ! -L "$config_path" ] || return 1
    digest="$(sha256sum "$config_path" | awk '{ print $1 }')" || return 1
    [ "${#digest}" -eq 64 ] || return 1
    printf '%s:%s:%s\n' "$pid" "$start" "$digest"
)

hg_vpn_probe_socks() (
    port="$1"
    result=0
    for url in https://www.google.com/generate_204 https://cp.cloudflare.com/; do
        code="$(curl -q --noproxy '' --socks5-hostname "127.0.0.1:$port" \
            --connect-timeout 3 --max-time 4 -s -o /dev/null -w '%{http_code}' "$url")" || code=000
        printf '%s HTTP=%s\n' "$url" "$code"
        [ "$code" = 204 ] || result=70
    done
    exit "$result"
)

hg_main_verify_runtime() (
    hg_main_runtime_result() {
        printf '{"schema_version":1,"status":"%s","runtime_verified":%s}\n' "$1" "${3:-false}"
        exit "$2"
    }
    case "$1" in
        ''|*[!a-zA-Z0-9_]*) hg_main_runtime_result INVALID_CANDIDATE 2 ;;
    esac
    [ "${#1}" -le 64 ] || hg_main_runtime_result INVALID_CANDIDATE 2
    before="$(hg_main_runtime_identity "$1" 2>/dev/null)" ||
        hg_main_runtime_result MAIN_RUNTIME_UNVERIFIED 70
    probe_rc=0
    hg_vpn_probe_socks 1082 >/dev/null 2>&1 || probe_rc=$?
    after="$(hg_main_runtime_identity "$1" 2>/dev/null)" ||
        hg_main_runtime_result MAIN_RUNTIME_CHANGED 70
    [ "$before" = "$after" ] || hg_main_runtime_result MAIN_RUNTIME_CHANGED 70
    [ "$probe_rc" -eq 0 ] || hg_main_runtime_result MAIN_SOCKS_PROBE_FAILED 70
    hg_main_runtime_result MAIN_RUNTIME_VERIFIED 0 true
)

# Candidate probes share the VPN module tracked by the deployment inventory.
hg_candidate_renderer() {
    cat <<'HG_CANDIDATE_UCODE'
'use strict';

import { stdin } from 'fs';

function reject() {
    warn('vpn-candidate: unsupported or invalid candidate configuration\n');
    exit(2);
}

function matches(value, pattern) {
    return type(value) == 'string' && match(value, pattern) != null;
}

function valid_host(value) {
    return matches(value, /^[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}$/);
}

function valid_path(value) {
    return matches(value, /^\/[[:graph:]]*$/) && length(value) <= 1024;
}

function render(node, listen_port) {
    if (type(node) != 'object' || node.type != 'Xray' || node.protocol != 'vless' ||
        node.tls != '1' || (node.tls_allowInsecure ?? '0') != '0' ||
        !valid_host(node.address) || !valid_host(node.tls_serverName) ||
        !matches(node.port, /^[1-9][0-9]{0,4}$/) || int(node.port) > 65535 ||
        !matches(node.uuid, /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/) ||
        (node.encryption ?? 'none') != 'none')
        reject();

    let supported = [
        'type', 'protocol', 'transport', 'address', 'port', 'uuid', 'tls',
        'tls_allowInsecure', 'tls_serverName', 'encryption', 'alpn', 'utls',
        'fingerprint', 'reality', 'reality_publicKey', 'reality_shortId',
        'reality_spiderX', 'flow', 'xhttp_path', 'xhttp_host', 'xhttp_mode',
        'grpc_serviceName', 'grpc_mode', 'tcp_guise', 'remarks', 'group', 'add_mode', 'timeout'
    ];
    for (let key in keys(node))
        if (index(supported, key) < 0 || type(node[key]) != 'string')
            reject();

    let network = node.transport;
    let stream = { network };
    switch (network) {
    case 'raw':
        if ((node.tcp_guise ?? 'none') != 'none')
            reject();
        break;
    case 'xhttp':
        let mode = node.xhttp_mode ?? 'auto';
        let path = node.xhttp_path ?? '/';
        if (index([ 'auto', 'packet-up', 'stream-up', 'stream-one' ], mode) < 0 ||
            !valid_path(path) ||
            (length(node.xhttp_host ?? '') && !valid_host(node.xhttp_host)))
            reject();
        stream.xhttpSettings = { mode, path, host: node.xhttp_host ?? '' };
        break;
    case 'grpc':
        if (!matches(node.grpc_serviceName, /^[-a-zA-Z0-9_.\/]{1,255}$/) ||
            index([ 'gun', 'multi' ], node.grpc_mode ?? 'gun') < 0)
            reject();
        stream.grpcSettings = {
            serviceName: node.grpc_serviceName,
            multiMode: node.grpc_mode == 'multi'
        };
        break;
    default:
        reject();
    }

    let fingerprint = node.fingerprint;
    if (fingerprint && index([ 'chrome', 'firefox', 'safari', 'ios', 'android', 'edge' ], fingerprint) < 0)
        reject();
    if (node.reality == '1') {
        if (!fingerprint || !matches(node.reality_publicKey, /^[A-Za-z0-9_-]{43}$/) ||
            !matches(node.reality_shortId ?? '', /^([a-fA-F0-9]{2}){0,8}$/) ||
            !valid_path(node.reality_spiderX ?? '/'))
            reject();
        stream.security = 'reality';
        stream.realitySettings = {
            serverName: node.tls_serverName,
            fingerprint,
            password: node.reality_publicKey,
            shortId: node.reality_shortId ?? '',
            spiderX: node.reality_spiderX ?? '/'
        };
    }
    else {
        if ((node.reality ?? '0') != '0' || node.reality_publicKey || node.reality_shortId || node.reality_spiderX)
            reject();
        stream.security = 'tls';
        stream.tlsSettings = { serverName: node.tls_serverName, allowInsecure: false };
        if (node.utls == '1' && fingerprint)
            stream.tlsSettings.fingerprint = fingerprint;
        if (node.alpn) {
            let alpn = split(node.alpn, ',');
            for (let name in alpn)
                if (index([ 'h2', 'http/1.1' ], name) < 0)
                    reject();
            stream.tlsSettings.alpn = alpn;
        }
    }

    let user = { id: node.uuid, encryption: 'none' };
    if (node.flow) {
        if (node.flow != 'xtls-rprx-vision' || network != 'raw')
            reject();
        user.flow = node.flow;
    }
    return {
        log: { loglevel: 'none' },
        inbounds: [{
            listen: '127.0.0.1', port: listen_port, protocol: 'socks',
            settings: { auth: 'noauth', udp: false }
        }],
        outbounds: [{
            protocol: 'vless',
            settings: { vnext: [{ address: node.address, port: int(node.port), users: [ user ] }] },
            streamSettings: stream
        }]
    };
}

// The caller must own the temporary port and keep stdin/stdout private.
if (length(ARGV) != 1 || !matches(ARGV[0], /^[0-9]{5}$/) ||
    int(ARGV[0]) < 49152 || int(ARGV[0]) > 65535)
    reject();
let input = stdin.read(16385);
if (!input || length(input) > 16384)
    reject();
let node;
try { node = json(input); }
catch (e) { reject(); }
printf('%J\n', render(node, int(ARGV[0])));
HG_CANDIDATE_UCODE
}

hg_candidate_check() (
    set -eu
    set -o pipefail

    [ "$#" -eq 1 ] || exit 2
    candidate="$1"
    mode="${2:-plan}"
    case "$candidate" in ''|*[!a-zA-Z0-9_]*) exit 2 ;; esac
    [ "${#candidate}" -le 64 ] || exit 2

    umask 077
    dir="$(mktemp -d /tmp/hg-candidate.XXXXXX)"
    runner=''
    cleanup() {
        if [ -n "$runner" ]; then
            kill -TERM "$runner" 2>/dev/null || :
            wait "$runner" 2>/dev/null || :
        fi
        rm -f "$dir/config.json" "$dir/render.uc"
        rmdir "$dir"
    }
    trap cleanup EXIT
    trap 'exit 70' HUP INT TERM

    port=55182
    if netstat -lnt | grep -E "[.:]$port[[:space:]]" >/dev/null; then
        printf 'CANDIDATE_PORT_BUSY\n'
        exit 70
    fi

    hg_candidate_renderer > "$dir/render.uc"

    # Credentials move between local processes on stdin, never in argv or diagnostics.
    ucode -e '
        import { cursor } from "uci";
        let c = cursor();
        let backups = c.get("passwall2", "socks_P8ART", "autoswitch_backup_node");
        if (type(backups) != "array" || index(backups, ARGV[0]) < 0 ||
            c.get("passwall2", "socks_P8ART", "node") == ARGV[0])
            exit(2);
        let node = c.get_all("passwall2", ARGV[0]);
        if (node == null || node[".type"] != "nodes")
            exit(2);
        for (let field in keys(node))
            if (substr(field, 0, 1) == ".") delete node[field];
        printf("%J", node);
    ' "$candidate" | ucode "$dir/render.uc" "$port" > "$dir/config.json"

    timeout -k 2 15 /usr/bin/xray run -c "$dir/config.json" </dev/null >/dev/null 2>&1 &
    runner=$!
    sleep 1
    pid="$(netstat -lntp 2>/dev/null | awk -v addr="127.0.0.1:$port" '
        $4 == addr && $6 == "LISTEN" && $7 ~ /\/xray$/ { split($7, fields, "/"); print fields[1] }
    ')"
    case "$pid" in ''|*[!0-9]*) printf 'CANDIDATE_LISTENER_UNAVAILABLE\n'; exit 70 ;; esac
    if ! awk -v expected="$runner" '$1 == "PPid:" && $2 == expected { found=1 } END { exit !found }' "/proc/$pid/status"; then
        printf 'CANDIDATE_LISTENER_NOT_OWNED\n'
        exit 70
    fi

    hg_vpn_probe_socks "$port"
)

# Scan the configured reserve list without applying a node.
hg_recovery_scan() (
    set -f
    reserves="$(uci -q get passwall2.socks_P8ART.autoswitch_backup_node)" || return 70
    configured="$(uci -q get passwall2.socks_P8ART.node)" || return 70
    set -- $reserves
    [ "$#" -gt 0 ] && [ "$#" -le 3 ] || return 70
    seen=' '
    for node do
        case "$node" in ''|*[!a-zA-Z0-9_]*) return 70 ;; esac
        [ "${#node}" -le 64 ] && [ "$node" != "$configured" ] || return 70
        case "$seen" in *" $node "*) return 70 ;; esac
        seen="$seen$node "
    done

    passed=0
    for node do
        [ "$(uci -q get passwall2.socks_P8ART.node)" = "$configured" ] &&
            [ "$(uci -q get passwall2.socks_P8ART.autoswitch_backup_node)" = "$reserves" ] || return 70
        if hg_candidate_check "$node" >/dev/null 2>&1; then
            passed=$((passed + 1))
            printf '%s OK\n' "$node"
        else
            printf '%s UNCONFIRMED\n' "$node"
        fi
    done
    [ "$(uci -q get passwall2.socks_P8ART.node)" = "$configured" ] &&
        [ "$(uci -q get passwall2.socks_P8ART.autoswitch_backup_node)" = "$reserves" ] || return 70
    [ "$passed" -gt 0 ] || return 70
)


# HGREL-002: configured-role integrity only. No probes, service or UCI writes.
# The CLI runs this in a bounded child. No raw UCI/nft output leaves the child.
hg_config_check() (
    set +x
    set +e
    set -f
    set -o pipefail
    export LC_ALL=C
    mode="$1"
    ci_scoped="${2:-false}"
    ci_profile_id="${3:-}"
    ci_cfg="${HG_MONITOR_CONFIG_DIR:-/etc/config}"
    # This profile is opt-in. The original CLI validates six configured roles/
    # bindings, not the existence of files in an arbitrary OpenWrt layout.
    ci_uci() {
        if [ "$ci_scoped" = true ]; then
            timeout -k 1 "$1" uci -c "$ci_cfg" -q "$2" "$3"
        else
            timeout -k 1 "$1" uci -q "$2" "$3"
        fi
    }

    ci_inputs() {
        local file digest length after_length
        case "$ci_cfg" in /*) ;; *) return 2 ;; esac
        [ -d "$ci_cfg" ] && [ -x "$ci_cfg" ] && [ ! -L "$ci_cfg" ] || return 2
        # Versioned file manifest for the named policy only. Process-generated
        # JSON is not required for this *configured* (not running) policy.
        for file in network passwall2 dhcp firewall; do
            file="$ci_cfg/$file"
            [ ! -L "$file" ] || return 2
            [ -e "$file" ] || return 1
            [ -f "$file" ] && [ -r "$file" ] && [ -s "$file" ] || return 2
            length="$(timeout -k 1 2 stat -c %s "$file")" || return 2
            case "$length" in ''|*[!0-9]*) return 2 ;; esac
            [ "${#length}" -le 7 ] && [ "$length" -gt 0 ] && [ "$length" -le 1048576 ] || return 2
            # Bound actual bytes even if a writer grows the file after stat.
            # pipefail propagates the reader error; no copy is written to disk.
            digest="$(timeout -k 1 2 head -c 1048577 < "$file" | timeout -k 1 2 sha256sum)" || return 2
            [ ! -L "$file" ] && [ -f "$file" ] || return 2
            after_length="$(timeout -k 1 2 stat -c %s "$file")" || return 2
            [ "$after_length" = "$length" ] || return 2
            digest="${digest%% *}"
            case "$digest" in ''|*[!0-9a-f]*) return 2 ;; esac
            [ "${#digest}" -eq 64 ] || return 2
            printf '%s\n' "$digest"
        done
    }

    ci_bad_input() {
        if [ "$1" -eq 1 ]; then ci_emit UNKNOWN REQUIRED_INPUT_MISSING false 70
        else ci_emit UNKNOWN REQUIRED_INPUT_UNAVAILABLE false 70; fi
    }
    newline="$(printf '\n.')"; newline="${newline%.}"
    cr="$(printf '\r')"

    # Preserve the final LF and detect truncation/multiline scalar values.
    ci_get() {
        local raw rc
        raw="$(ci_uci 2 get "$1" 2>/dev/null | head -c 4098
            rc=$?
            [ "$rc" -eq 0 ] || exit "$rc"
            printf '.')"
        rc=$?
        [ "$rc" -eq 0 ] || return "$rc"
        raw="${raw%.}"
        [ "${#raw}" -le 4097 ] || return 2
        case "$raw" in *"$newline") raw="${raw%"$newline"}" ;; *) return 2 ;; esac
        case "$raw" in *"$newline"*|*"$cr"*) return 2 ;; esac
        printf '%s' "$raw"
    }

    ci_snapshot() {
        local raw
        raw="$(ci_uci 4 show passwall2 2>/dev/null | head -c 1048577
            [ "$?" -eq 0 ] || exit 1
            printf '.')"
        [ "$?" -eq 0 ] || return 1
        raw="${raw%.}"
        [ -n "$raw" ] && [ "${#raw}" -lt 1048576 ] || return 1
        case "$raw" in *"$newline") ;; *) return 1 ;; esac
        printf '%s.' "$raw"
    }

    ci_pending() {
        local raw
        raw="$(ci_uci 2 changes passwall2 2>/dev/null | head -c 4097
            [ "$?" -eq 0 ] || exit 1
            printf '.')"
        [ "$?" -eq 0 ] || return 2
        raw="${raw%.}"
        [ "${#raw}" -lt 4096 ] || return 2
        [ -z "$raw" ] || return 1
    }

    ci_id() {
        case "$1" in ''|*[!a-zA-Z0-9_]*) return 1 ;; esac
        [ "${#1}" -le 64 ]
    }

    ci_has_key() {
        printf '%s' "${before%.}" | awk -F= -v key="$1" '$1==key {found=1} END {exit !found}'
    }

    ci_node() {
        local id="$1" section rc kind proto address port
        if [ "$id" = examplenode ]; then printf PLACEHOLDER_NODE; return; fi
        if ! ci_id "$id"; then printf NODE_NOT_FOUND; return; fi
        section="$(ci_get "passwall2.$id")"; rc=$?
        if [ "$rc" -ne 0 ]; then
            if [ "$rc" -eq 1 ] && ! ci_has_key "passwall2.$id"; then
                printf NODE_NOT_FOUND
            else
                printf OBSERVATION_INVALID
            fi
            return
        fi
        if [ "$section" != nodes ]; then printf ROLE_MISMATCH; return; fi
        address="$(ci_get "passwall2.$id.address")"; rc=$?
        if [ "$rc" -eq 0 ] && [ "$address" = passwall2.github ]; then
            printf PLACEHOLDER_NODE; return
        fi
        kind="$(ci_get "passwall2.$id.type")" || { printf OBSERVATION_INVALID; return; }
        proto="$(ci_get "passwall2.$id.protocol")" || { printf OBSERVATION_INVALID; return; }
        # The installed, audited role family is Xray/VLESS. Other families
        # are not certified by this validator; do not treat them as usable.
        if [ "$kind" != Xray ] || [ "$proto" != vless ]; then
            printf ROLE_MISMATCH; return
        fi
        [ "$rc" -eq 0 ] || { printf OBSERVATION_INVALID; return; }
        if [ -z "$address" ]; then printf ROLE_MISMATCH; return; fi
        port="$(ci_get "passwall2.$id.port")" || { printf OBSERVATION_INVALID; return; }
        case "$port" in ''|*[!0-9]*) printf ROLE_MISMATCH; return ;; esac
        if [ "${#port}" -gt 5 ] || [ "$port" -lt 1 ] || [ "$port" -gt 65535 ]; then
            printf ROLE_MISMATCH; return
        fi
        printf PASS
    }

    ci_profile() {
        local p="$1" expected="$2" section enabled port node global rc
        global="$(ci_get 'passwall2.@global[0].socks_enabled')" || { printf OBSERVATION_INVALID; return; }
        if [ "$global" != 1 ]; then printf PROFILE_DISABLED; return; fi
        section="$(ci_get "passwall2.$p")"; rc=$?
        if [ "$rc" -ne 0 ]; then
            if [ "$rc" -eq 1 ] && ! ci_has_key "passwall2.$p"; then
                printf PROFILE_MISSING
            else
                printf OBSERVATION_INVALID
            fi
            return
        fi
        enabled="$(ci_get "passwall2.$p.enabled")" || { printf OBSERVATION_INVALID; return; }
        port="$(ci_get "passwall2.$p.port")" || { printf OBSERVATION_INVALID; return; }
        if [ "$enabled" != 1 ]; then printf PROFILE_DISABLED; return; fi
        if [ "$section" != socks ] || [ "$port" != "$expected" ]; then printf ROLE_MISMATCH; return; fi
        node="$(ci_get "passwall2.$p.node")"; rc=$?
        if [ "$rc" -ne 0 ]; then
            if [ "$rc" -eq 1 ] && ! ci_has_key "passwall2.$p.node"; then
                printf NODE_NOT_FOUND
            else
                printf OBSERVATION_INVALID
            fi
            return
        fi
        ci_node "$node"
    }

    ci_backups() {
        local pool rc main id seen=' ' count=0 result
        main="$(ci_get passwall2.socks_P8ART.node)"; rc=$?
        if [ "$rc" -ne 0 ]; then
            if [ "$rc" -eq 1 ] && ! ci_has_key passwall2.socks_P8ART.node; then
                printf NODE_NOT_FOUND
            else
                printf OBSERVATION_INVALID
            fi
            return
        fi
        pool="$(ci_get passwall2.socks_P8ART.autoswitch_backup_node)"; rc=$?
        if [ "$rc" -ne 0 ]; then
            if [ "$rc" -eq 1 ] && ! ci_has_key passwall2.socks_P8ART.autoswitch_backup_node; then
                printf BACKUP_POOL_EMPTY
            else
                printf OBSERVATION_INVALID
            fi
            return
        fi
        for id in $pool; do
            count=$((count + 1))
            [ "$count" -le 8 ] || { printf OBSERVATION_INVALID; return; }
            if [ "$id" = "$main" ]; then printf BACKUP_DUPLICATE; return; fi
            case "$seen" in *" $id "*) printf BACKUP_DUPLICATE; return ;; esac
            seen="$seen$id "
            result="$(ci_node "$id")"
            [ "$result" = PASS ] || { printf '%s' "$result"; return; }
        done
        if [ "$count" -eq 0 ]; then printf BACKUP_POOL_EMPTY; else printf PASS; fi
    }

    ci_shunt() {
        local g enabled section protocol default always
        g="$(ci_get 'passwall2.@global[0].node')" || { printf OBSERVATION_INVALID; return; }
        enabled="$(ci_get 'passwall2.@global[0].enabled')" || { printf OBSERVATION_INVALID; return; }
        section="$(ci_get passwall2.rulenode)" || { printf OBSERVATION_INVALID; return; }
        protocol="$(ci_get passwall2.rulenode.protocol)" || { printf OBSERVATION_INVALID; return; }
        default="$(ci_get passwall2.rulenode.default_node)" || { printf OBSERVATION_INVALID; return; }
        always="$(ci_get passwall2.rulenode.PROXY_ALWAYS)" || { printf OBSERVATION_INVALID; return; }
        if [ "$enabled" != 1 ]; then printf PROFILE_DISABLED; return; fi
        if [ "$g" = rulenode ] && [ "$section" = nodes ] && [ "$protocol" = _shunt ] &&
            [ "$default" = socks_P8ART ] && [ "$always" = socks_P8ART ]; then
            printf PASS
        else
            printf SHUNT_INVALID
        fi
    }

    ci_redmi_identity() {
        local sources token ip='' mac=''
        sources="$(ci_get passwall2.acl_A2dNs.sources)" || return 2
        for token in $sources; do
            if printf '%s\n' "$token" | awk -F. 'NF!=4 {exit 1} {for(i=1;i<=4;i++) if($i !~ /^[0-9]+$/ || $i>255 || (length($i)>1 && $i~/^0/)) exit 1}'; then
                [ -z "$ip" ] || return 1
                ip="$token"
            elif printf '%s\n' "$token" | grep -Eq '^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$'; then
                [ -z "$mac" ] || return 1
                mac="$token"
            else
                return 1
            fi
        done
        [ -n "$ip" ] && [ -n "$mac" ] || return 1
        printf '%s' "$ip"
    }

    ci_redmi() {
        local section enabled global remark node rc
        section="$(ci_get passwall2.acl_A2dNs)" || { printf OBSERVATION_INVALID; return; }
        enabled="$(ci_get passwall2.acl_A2dNs.enabled)" || { printf OBSERVATION_INVALID; return; }
        global="$(ci_get 'passwall2.@global[0].acl_enable')" || { printf OBSERVATION_INVALID; return; }
        remark="$(ci_get passwall2.acl_A2dNs.remarks)" || { printf OBSERVATION_INVALID; return; }
        if [ "$section" != acl_rule ] || [ "$enabled" != 1 ] || [ "$global" != 1 ] ||
            [ "$remark" != Redmi-VPN-ONLY ]; then printf ACL_INVALID; return; fi
        ci_redmi_identity >/dev/null; rc=$?
        case "$rc" in 0) ;; 1) printf ACL_INVALID; return ;; *) printf OBSERVATION_INVALID; return ;; esac
        node="$(ci_get passwall2.acl_A2dNs.node)"; rc=$?
        if [ "$rc" -ne 0 ]; then
            # Only the named policy certifies a missing binding. Require a
            # successful scan of the observed ACL section, not just a failed
            # lookup. The enclosing check discards drift or pending edits.
            if [ "$ci_scoped" = true ] && [ "$rc" -eq 1 ] &&
                printf '%s' "${before%.}" | awk -F= -v acl='passwall2.acl_A2dNs' '
                    $1==acl && $2=="acl_rule" {section=1}
                    $1==(acl ".node") {binding=1}
                    END {exit !(section && !binding)}'; then
                printf NODE_NOT_FOUND
            else
                printf OBSERVATION_INVALID
            fi
            return
        fi
        ci_node "$node"
    }

    ci_killswitch() {
        local ip rules
        ip="$(ci_redmi_identity)" || { printf OBSERVATION_INVALID; return; }
        rules="$(timeout -k 1 3 nft list chain inet fw4 forward_lan 2>/dev/null | head -c 262145)" ||
            { printf OBSERVATION_INVALID; return; }
        [ -n "$rules" ] && [ "${#rules}" -lt 262144 ] ||
            { printf OBSERVATION_INVALID; return; }
        # Presence of the observed IPv4 reject rule, NOT evaluation of packet
        # paths, ordering, IPv6, DNS leaks or identity against DHCP.
        if printf '%s\n' "$rules" | awk -v ip="$ip" '
            index($0, "comment \"!fw4: Redmi VPN Kill-Switch\"") {
                sub(/ comment .*/, "")
                src=0; reject=0
                for(i=1;i<=NF;i++) {
                    if($i=="ip" && $(i+1)=="saddr" && $(i+2)==ip) src=1
                    if($i=="jump" && $(i+1)=="reject_to_wan") reject=1
                }
                if(src && reject) found=1
            }
            END {exit !found}'; then printf PASS; else printf KILLSWITCH_MISSING; fi
    }

    ci_emit() {
        local state="$1" reason="$2" valid="$3" rc="$4" checks_ready="${5:-$3}"
        if [ "$mode" = --json ]; then
            printf '{"schema_version":1,"state":"%s","observation_valid":%s,"observation_only":true,"changes_applied":false,"reason":"%s","checks":{' "$state" "$valid" "$reason"
            if [ "$checks_ready" = true ]; then
                printf '"main_binding":"%s","backup_pool":"%s","torrent_binding":"%s","redmi_binding":"%s","shunt_policy":"%s","ipv4_killswitch_presence":"%s"' \
                    "$main_result" "$backup_result" "$torrent_result" "$redmi_result" "$shunt_result" "$kill_result"
            fi
            printf '}}\n'
        else
            printf 'config-check: %s (%s)\n' "$state" "$reason"
            if [ "$checks_ready" = true ]; then
                printf 'MAIN: %s\nBACKUP: %s\nTORRENT: %s\nREDMI: %s\nSHUNT: %s\nIPv4 rule presence: %s\n' \
                    "$main_result" "$backup_result" "$torrent_result" "$redmi_result" "$shunt_result" "$kill_result"
            fi
        fi
        exit "$rc"
    }

    if [ "$ci_scoped" = true ]; then
        [ "$ci_profile_id" = cudy-tr3000-policy-v1 ] || ci_emit UNKNOWN UNSUPPORTED_PROFILE false 70
        inputs_before="$(ci_inputs)" || ci_bad_input "$?"
    fi
    ci_pending
    case "$?" in 0) ;; 1) ci_emit UNKNOWN UNCOMMITTED_CONFIG false 70 ;; *) ci_emit UNKNOWN OBSERVATION_INVALID false 70 ;; esac
    before="$(ci_snapshot)" || ci_emit UNKNOWN OBSERVATION_INVALID false 70
    main_result="$(ci_profile socks_P8ART 1082)"
    backup_result="$(ci_backups)"
    torrent_result="$(ci_profile socks_hLPwH 1081)"
    redmi_result="$(ci_redmi)"
    shunt_result="$(ci_shunt)"
    kill_result="$(ci_killswitch)"
    after="$(ci_snapshot)" || ci_emit UNKNOWN OBSERVATION_INVALID false 70
    [ "$before" = "$after" ] || ci_emit UNKNOWN CONFIG_DRIFT false 70
    ci_pending
    case "$?" in 0) ;; 1) ci_emit UNKNOWN CONFIG_DRIFT false 70 ;; *) ci_emit UNKNOWN OBSERVATION_INVALID false 70 ;; esac
    if [ "$ci_scoped" = true ]; then
        inputs_after="$(ci_inputs)" || ci_bad_input "$?"
        [ "$inputs_before" = "$inputs_after" ] || ci_emit UNKNOWN CONFIG_DRIFT false 70
    fi
    result=OK
    for check in "$main_result" "$backup_result" "$torrent_result" "$redmi_result" "$shunt_result" "$kill_result"; do
        case "$check" in
            PASS) ;;
            OBSERVATION_INVALID|'') result=UNKNOWN ;;
            *) [ "$result" = UNKNOWN ] || result=INVALID ;;
        esac
    done
    case "$result" in
        OK) ci_emit OK CHECKS_PASSED true 0 ;;
        INVALID) ci_emit INVALID INTEGRITY_VIOLATION true 1 ;;
        *) ci_emit UNKNOWN INCOMPLETE_CHECKS false 70 true ;;
    esac
)
