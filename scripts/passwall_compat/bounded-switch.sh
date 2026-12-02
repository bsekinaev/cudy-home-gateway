test_auto_switch() {
	local now_node status candidates node tried_main=
	now_node=${2:-$(get_cache_var "$id")}
	valid_switch_node "$now_node" || return 1
	if [ "$flag" = 0 ]; then
		main_node=$now_node
		flag=1
	fi
	valid_switch_node "$main_node" || return 1
	status=$(test_proxy)
	case "$status" in
		2)
			log_i18n 0 "Socks switch detection: Unable to connect to the network. Please check if the network is working properly!"
			return 2 ;;
		0|1) ;;
		*) return 1 ;;
	esac
	candidates=$(ordered_switch_nodes "$1" "$now_node" "$main_node") || {
		log_i18n 0 "Socks switch detection: Invalid or oversized backup node list."
		return 1
	}
	if [ "$restore_switch" = 1 ] && [ "$now_node" != "$main_node" ]; then
		tried_main=$main_node
		if test_node "$main_node"; then
			switch_verified_node "$main_node"
			return $?
		fi
	fi
	[ "$status" = 0 ] && return 0
	for node in $candidates; do
		[ "$node" = "$tried_main" ] && continue
		if test_node "$node"; then
			switch_verified_node "$node"
			return $?
		fi
	done
	log_i18n 0 "Socks switch detection: Backup nodes exhausted; wait for the next check."
	return 1
}

valid_switch_node() {
	case "$1" in ''|*[!A-Za-z0-9_]*) return 1 ;; esac
	[ "${#1}" -le 64 ]
}

ordered_switch_nodes() (
	# Keep the caller's pathname expansion mode and primary-node state intact.
	set -f
	local current=$2 primary=$3 node seen=' ' before= after= passed=0
	[ "${#1}" -le 4096 ] || return 1
	set -- $1
	[ "$#" -ge 1 ] && [ "$#" -le 32 ] || return 1
	# A single backup may fall back to the primary. The vendor also includes
	# the primary for multiple backups when primary restoration is disabled.
	if [ "$#" -eq 1 ] || [ "$restore_switch" != 1 ]; then
		set -- "$@" "$primary"
	fi
	for node do
		valid_switch_node "$node" || return 1
		case "$seen" in *" $node "*) continue ;; esac
		seen="$seen$node "
		if [ "$node" = "$current" ]; then
			passed=1
		elif [ "$passed" = 1 ]; then
			after="$after $node"
		else
			before="$before $node"
		fi
	done
	printf '%s\n' "$after $before"
)

switch_verified_node() {
	local node=$1
	check_process
	log_i18n 0 "Socks switch detection: %s 【%s:[%s]】 normal, switch to this node!" "$id" "$(config_n_get "$node" type)" "$(config_n_get "$node" remarks)"
	"$APP_FILE" socks_node_switch "flag=$id" "new_node=$node" || return 1
	log_i18n 0 "Socks switch detection: %s node switch complete!" "$id"
	return 0
}
