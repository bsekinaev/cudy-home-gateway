#!/bin/sh
# Read-only DNS и AdBlock-Fast статус CUDY Home Gateway.

hg_dns_probe() {
    local domain="${1:-}" port="${2:-}" output name label rc detail
    HG_DNS_PROBE_STATE='UNKNOWN'
    HG_DNS_PROBE_DETAIL='NOT_RUN'
    HG_DNS_PROBE_REASON='invalid_endpoint'
    case "$port" in ''|0*|*[!0-9]*) return 0 ;; esac
    [ "${#port}" -le 5 ] && [ "$port" -le 65535 ] || return 0

    HG_DNS_PROBE_REASON='invalid_domain'
    case "$domain" in ''|-*|*[!a-zA-Z0-9.-]*) return 0 ;; esac
    [ "${#domain}" -le 253 ] || return 0
    name="${domain%.}"
    while :; do
        label="${name%%.*}"
        [ -n "$label" ] && [ "${#label}" -le 63 ] || return 0
        case "$label" in -*|*-) return 0 ;; esac
        case "$name" in *.*) name="${name#*.}" ;; *) break ;; esac
    done

    HG_DNS_PROBE_REASON='tool_unavailable'
    command -v busybox >/dev/null 2>&1 || return 0
    busybox nslookup --help 2>&1 | grep -q -- '-type=' || return 0
    command -v timeout >/dev/null 2>&1 || return 0
    command -v awk >/dev/null 2>&1 || return 0
    timeout --help 2>&1 | grep -q -- '-k' || return 0
    awk 'BEGIN { exit 0 }' </dev/null 2>/dev/null || return 0

    HG_DNS_PROBE_STATE='DOWN'
    HG_DNS_PROBE_REASON='query_failed'
    HG_DNS_PROBE_DETAIL='UNKNOWN'
    rc=0
    output="$(timeout -k 1 3 busybox nslookup -type=A "$domain" "127.0.0.1:$port" 2>/dev/null)" || rc=$?
    # Pinned BusyBox prints a specific resolver header + exact negative qname
    # on rc=1. Never guess from timeout/transport error, silence or other names.
    if [ "$rc" -ne 0 ]; then
        if [ "$rc" -eq 1 ]; then
            detail="$(printf '%s\n' "$output" | awk -v server="127.0.0.1:$port" \
                -v prefix="** server can't find $domain: " '
                    NF {
                        count++
                        if (count == 1 && NF == 2 && $1 == "Server:" && $2 == server) next
                        if (count == 2 && NF == 2 && $1 == "Address:" && $2 == server) next
                        if (count == 3 && $0 == prefix "NXDOMAIN") { result = "NXDOMAIN"; next }
                        if (count == 3 && $0 == prefix "SERVFAIL") { result = "SERVFAIL"; next }
                        bad = 1
                    }
                    END { if (!bad && count == 3) print result }
                ')" || detail=''
            case "$detail" in NXDOMAIN|SERVFAIL) HG_DNS_PROBE_DETAIL="$detail" ;; esac
        fi
        return 0
    fi
    # rc=0 is not a DNS answer. Accept only the observed BusyBox text wire:
    # configured-server headers, optional non-authoritative marker, a finite
    # ordered alias chain, then one or more complete terminal Name/A pairs.
    # An incoherent/unsupported positive stream is UNKNOWN, not a legacy OK.
    HG_DNS_PROBE_STATE='UNKNOWN'
    detail="$(printf '%s\n' "$output" | awk -v query="$domain" -v server="127.0.0.1:$port" '
        function norm(value, pieces, n, i) {
            sub(/\.$/, "", value)
            if (length(value) < 1 || length(value) > 253) return ""
            n = split(value, pieces, ".")
            for (i = 1; i <= n; i++) {
                if (length(pieces[i]) < 1 || length(pieces[i]) > 63 ||
                    pieces[i] !~ /^[A-Za-z0-9-]+$/ || pieces[i] ~ /^-/ || pieces[i] ~ /-$/)
                    return ""
            }
            return tolower(value)
        }
        function ipv4(value, pieces, n, i) {
            n = split(value, pieces, ".")
            if (n != 4) return 0
            for (i = 1; i <= n; i++)
                if (pieces[i] !~ /^[0-9]+$/ || length(pieces[i]) > 3 || pieces[i] > 255) return 0
            return 1
        }
        BEGIN {
            expected = norm(query)
            if (expected == "") bad = 1
            seen[expected] = 1
        }
        NF {
            if (++count > 128) { bad = 1; next }
            if (count == 1) {
                if (NF != 2 || $1 != "Server:" || $2 != server) bad = 1
                next
            }
            if (count == 2) {
                if (NF != 2 || $1 != "Address:" || $2 != server) bad = 1
                next
            }
            if (count == 3 && $0 == "Non-authoritative answer:") next
            if (NF == 5 && $2 == "canonical" && $3 == "name" && $4 == "=") {
                target = norm($5)
                if (pending || answers || norm($1) != expected || target == "" ||
                    target in seen || ++aliases > 16) bad = 1
                else { seen[target] = 1; expected = target }
                next
            }
            if (NF == 2 && $1 == "Name:") {
                if (pending || norm($2) != expected) bad = 1
                pending = 1
                next
            }
            if (NF == 2 && $1 == "Address:") {
                if (!pending || !ipv4($2) || ++answers > 32) bad = 1
                pending = 0
                next
            }
            bad = 1
        }
        END {
            if (bad || count < 2 || pending || (!answers && aliases)) print "UNKNOWN"
            else if (answers) print "ANSWER"
            else print "EMPTY"
        }
    ')" || return 0
    case "$detail" in
        ANSWER) HG_DNS_PROBE_STATE='OK'; HG_DNS_PROBE_REASON='answer'; HG_DNS_PROBE_DETAIL='ANSWER' ;;
        EMPTY) HG_DNS_PROBE_STATE='DOWN' ;;
    esac
}

hg_dns_collect() {
    HG_DNS_STATE='UNKNOWN'
    HG_DNS_DNSMASQ_STATE='UNKNOWN'
    HG_DNS_PORT=''
    HG_DNS_RESOLUTION_STATE='UNKNOWN'
    HG_DNS_RESOLUTION_DETAIL='NOT_RUN'
    HG_DNS_PROBE_DOMAIN="${HG_DNS_PROBE_DOMAIN:-openwrt.org}"
    HG_DNS_RESOLV_FILE=''
    HG_DNS_UPSTREAM_SERVERS=''

    HG_DNS_ADBLOCK_STATE='UNKNOWN'
    HG_DNS_ADBLOCK_CONFIGURED='unknown'
    HG_DNS_ADBLOCK_AUTOSTART='unknown'
    HG_DNS_ADBLOCK_BACKEND=''
    HG_DNS_ADBLOCK_RUNTIME_FILE=''
    HG_DNS_ADBLOCK_RUNTIME_LINES=''
    HG_DNS_ADBLOCK_RUNTIME_BYTES=''
    HG_DNS_ADBLOCK_ATTACHED='unknown'
    HG_DNS_ADBLOCK_ATTACHED_CONFIGS=''

    if command -v uci >/dev/null 2>&1; then
        HG_DNS_PORT="$(uci -q get 'dhcp.@dnsmasq[0].port' 2>/dev/null || true)"
        HG_DNS_RESOLV_FILE="$(uci -q get 'dhcp.@dnsmasq[0].resolvfile' 2>/dev/null || true)"
    fi

    # Пустой port в UCI означает стандартный DNS-порт dnsmasq.
    [ -n "$HG_DNS_PORT" ] || HG_DNS_PORT='53'
    [ -n "$HG_DNS_RESOLV_FILE" ] || HG_DNS_RESOLV_FILE='/tmp/resolv.conf.d/resolv.conf.auto'

    if ps w 2>/dev/null | grep -q '[u]sr/sbin/dnsmasq'; then
        HG_DNS_DNSMASQ_STATE='OK'
    else
        HG_DNS_DNSMASQ_STATE='DOWN'
    fi

    if [ "$HG_DNS_DNSMASQ_STATE" = 'OK' ]; then
        hg_dns_probe "$HG_DNS_PROBE_DOMAIN" "$HG_DNS_PORT"
        HG_DNS_RESOLUTION_STATE="$HG_DNS_PROBE_STATE"
        HG_DNS_RESOLUTION_DETAIL="$HG_DNS_PROBE_DETAIL"
    else
        HG_DNS_RESOLUTION_STATE='DOWN'
    fi

    if [ -r "$HG_DNS_RESOLV_FILE" ]; then
        HG_DNS_UPSTREAM_SERVERS="$(
            awk '/^[[:space:]]*nameserver[[:space:]]+/ { print $2 }' "$HG_DNS_RESOLV_FILE" 2>/dev/null |
                awk 'NF { if (out != "") out = out " "; out = out $1 } END { print out }'
        )"
    fi

    # AdBlock-Fast — генератор правил для dnsmasq, а не обязательный постоянный daemon.
    # Поэтому /etc/init.d/adblock-fast running не используется как health-сигнал.
    if command -v uci >/dev/null 2>&1; then
        adblock_enabled="$(uci -q get adblock-fast.config.enabled 2>/dev/null || true)"
        HG_DNS_ADBLOCK_BACKEND="$(uci -q get adblock-fast.config.dns 2>/dev/null || true)"

        case "$adblock_enabled" in
            1) HG_DNS_ADBLOCK_CONFIGURED='true' ;;
            0) HG_DNS_ADBLOCK_CONFIGURED='false' ;;
        esac
    fi

    if [ -x /etc/init.d/adblock-fast ]; then
        if /etc/init.d/adblock-fast enabled >/dev/null 2>&1; then
            HG_DNS_ADBLOCK_AUTOSTART='true'
        else
            HG_DNS_ADBLOCK_AUTOSTART='false'
        fi
    fi

    if [ -n "${HG_ADBLOCK_RUNTIME_FILE:-}" ]; then
        HG_DNS_ADBLOCK_RUNTIME_FILE="$HG_ADBLOCK_RUNTIME_FILE"
    elif [ -n "$HG_DNS_ADBLOCK_BACKEND" ]; then
        HG_DNS_ADBLOCK_RUNTIME_FILE="/var/run/adblock-fast/${HG_DNS_ADBLOCK_BACKEND}"
    else
        HG_DNS_ADBLOCK_RUNTIME_FILE='/var/run/adblock-fast/dnsmasq.servers'
    fi

    if [ -s "$HG_DNS_ADBLOCK_RUNTIME_FILE" ]; then
        HG_DNS_ADBLOCK_RUNTIME_LINES="$(wc -l <"$HG_DNS_ADBLOCK_RUNTIME_FILE" 2>/dev/null | awk '{print $1}')"
        HG_DNS_ADBLOCK_RUNTIME_BYTES="$(wc -c <"$HG_DNS_ADBLOCK_RUNTIME_FILE" 2>/dev/null | awk '{print $1}')"
    fi

    if grep -qF "servers-file=$HG_DNS_ADBLOCK_RUNTIME_FILE" /var/etc/dnsmasq.conf.* 2>/dev/null; then
        HG_DNS_ADBLOCK_ATTACHED='true'
    else
        HG_DNS_ADBLOCK_ATTACHED='false'
    fi

    HG_DNS_ADBLOCK_ATTACHED_CONFIGS="$(
        grep -lF "servers-file=$HG_DNS_ADBLOCK_RUNTIME_FILE" \
            /var/etc/dnsmasq.conf.* \
            /var/etc/passwall2/acl/*_dnsmasq.conf \
            2>/dev/null |
            wc -l |
            awk '{print $1}'
    )"

    case "$HG_DNS_ADBLOCK_CONFIGURED" in
        true)
            if [ -n "$HG_DNS_ADBLOCK_RUNTIME_LINES" ] && \
               [ "$HG_DNS_ADBLOCK_ATTACHED" = 'true' ]; then
                HG_DNS_ADBLOCK_STATE='OK'
            else
                HG_DNS_ADBLOCK_STATE='DEGRADED'
            fi
            ;;
        false)
            HG_DNS_ADBLOCK_STATE='DOWN'
            ;;
        *)
            HG_DNS_ADBLOCK_STATE='UNKNOWN'
            ;;
    esac

    case "$HG_DNS_DNSMASQ_STATE:$HG_DNS_RESOLUTION_STATE" in
        OK:OK)
            HG_DNS_STATE='OK'
            ;;
        DOWN:*|*:DOWN)
            HG_DNS_STATE='DOWN'
            ;;
        OK:UNKNOWN)
            HG_DNS_STATE='DEGRADED'
            ;;
        *)
            HG_DNS_STATE='UNKNOWN'
            ;;
    esac
}
