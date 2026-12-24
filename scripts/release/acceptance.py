"""Offline documentary gate for stable bundles; no network or router operations.

The gate checks exact immutable runtime identity and recorded acceptance. It does
not authenticate external evidence: maintainers must verify the linked results.
"""
import datetime as dt
import json
import os
import re
import subprocess


GATES = {
    'ci_review': 'CI',
    'migration_boot_recovery': 'ISOLATED_OPENWRT',
    'vtest_ownership_limits': 'ISOLATED_OPENWRT',
    'main_transactions_rollback': 'ISOLATED_OPENWRT',
    'backup_snapshot_restore': 'ISOLATED_OPENWRT',
    'asata_writer_coordination': 'ISOLATED_OPENWRT',
    'installed_runtime_smoke': 'LIVE',
    'telegram_delivery': 'LIVE',
    'safe_actions': 'LIVE',
    'sysupgrade_persistence': 'LIVE',
    'lan_recovery': 'LIVE',
    'reboot_restore': 'LIVE',
    'soak': 'LIVE',
    'owner_release_approval': 'OWNER',
}
EXTRA_GATES = {
    'writer_baseline': 'LIVE',
    'node_registry_config_integrity': 'ISOLATED_OPENWRT',
    'health_recovery_evidence': 'ISOLATED_OPENWRT',
    'redmi_fail_closed_lab': 'ISOLATED_OPENWRT',
    'redmi_fail_closed_live': 'LIVE',
    'subscription_lifecycle': 'ISOLATED_OPENWRT',
    'diagnostic_and_retention_limits': 'ISOLATED_OPENWRT',
    'independent_role_recovery_live': 'LIVE',
    'backup_restore_live': 'LIVE',
    'signum_pair_lab': 'CROSS_REPO_LAB',
    'signum_direct_notification_live': 'LIVE',
}
PAIR_GATES = frozenset(('signum_pair_lab', 'signum_direct_notification_live'))
LEDGER_PATH = 'docs/release-acceptance.json'
DIGEST_FIELDS = ('qualification_archive_sha256', 'input_manifest_sha256', 'installed_receipt_sha256')
SOAK_FIELDS = {
    'started_utc', 'ended_utc', 'installed_runtime_tree', 'sample_interval_seconds',
    'expected_samples', 'observed_samples', 'unresolved_gaps', 'critical_violations',
    'detection_eligible_count', 'detection_measured_count', 'detection_state',
    'max_detection_seconds', 'recovery_eligible_count', 'recovery_measured_count',
    'recovery_state', 'max_recovery_seconds', 'incident_receipt_sha256',
}
REFERENCE = re.compile(r'https://github\.com/bsekinaev/cudy-home-gateway/(?:'
                       r'actions/runs/[1-9][0-9]*|issues/7#issuecomment-[1-9][0-9]*|'
                       r'pull/[1-9][0-9]*#pullrequestreview-[1-9][0-9]*)')


def git(repo, *args):
    # Replacement refs and graft files can falsify ancestry and blob identity.
    env = dict(os.environ, GIT_GRAFT_FILE=os.devnull)
    return subprocess.check_output(['git', '--no-replace-objects', '-C', str(repo), *args],
                                   stderr=subprocess.PIPE, env=env)


def require(condition, reason):
    if not condition:
        raise ValueError('STABLE_ACCEPTANCE_' + reason)


def hex_id(value, size):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{%d}' % size, value) is not None


def count(value):
    return type(value) is int and value >= 0


def utc(value):
    require(isinstance(value, str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z', value), 'SOAK')
    try:
        return dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise ValueError('STABLE_ACCEPTANCE_SOAK') from None


def validate_soak(soak, runtime_tree):
    require(isinstance(soak, dict) and set(soak) == SOAK_FIELDS, 'SOAK')
    require(soak['installed_runtime_tree'] == runtime_tree, 'SOAK')
    duration = int((utc(soak['ended_utc']) - utc(soak['started_utc'])).total_seconds())
    cadence = soak['sample_interval_seconds']
    require(type(cadence) is int and 1 <= cadence <= 60 and
            duration >= 7 * 86400 and duration % cadence == 0, 'SOAK')
    require(count(soak['expected_samples']) and soak['expected_samples'] == duration // cadence and
            count(soak['observed_samples']) and soak['observed_samples'] == soak['expected_samples'] and
            count(soak['unresolved_gaps']) and soak['unresolved_gaps'] == 0 and
            count(soak['critical_violations']) and soak['critical_violations'] == 0, 'SOAK')
    for axis, maximum in (('detection', 60), ('recovery', 120)):
        eligible = soak[axis + '_eligible_count']
        measured = soak[axis + '_measured_count']
        state = soak[axis + '_state']
        seconds = soak['max_' + axis + '_seconds']
        require(count(eligible) and count(measured) and measured == eligible, 'SOAK')
        if eligible == 0:
            require(state == 'NOT_MEASURED' and seconds is None, 'SOAK')
        else:
            require(state == 'PASS' and count(seconds) and seconds <= maximum, 'SOAK')
    require(soak['recovery_eligible_count'] <= soak['detection_eligible_count'], 'SOAK')
    if soak['detection_eligible_count'] > 0:
        require(hex_id(soak['incident_receipt_sha256'], 64), 'SOAK')
    else:
        require(soak['incident_receipt_sha256'] is None, 'SOAK')


def validate(record, version, runtime_tree):
    fields = {'schema_version', 'version', 'runtime_tree', 'gates',
              'qualified_source_sha', 'qualified_source_tree', 'signum_source_sha',
              'soak_evidence', *DIGEST_FIELDS}
    require(isinstance(record, dict) and set(record) == fields, 'SCHEMA')
    require(type(record['schema_version']) is int and record['schema_version'] == 2, 'SCHEMA')
    require(record['version'] == version and hex_id(runtime_tree, 40) and
            record['runtime_tree'] == runtime_tree, 'RUNTIME_IDENTITY')
    for field in ('qualified_source_sha', 'qualified_source_tree', 'signum_source_sha'):
        require(hex_id(record[field], 40), 'SOURCE')
    for field in DIGEST_FIELDS:
        require(hex_id(record[field], 64), 'RECEIPT')
    rows = record['gates']
    gates = {**GATES, **EXTRA_GATES}
    require(isinstance(rows, dict) and set(rows) == set(gates), 'INCOMPLETE')
    for gate, scope in gates.items():
        row = rows[gate]
        row_fields = {'status', 'scope', 'reference', 'tested_source_sha', 'runtime_tree', 'receipt_sha256'}
        if gate in PAIR_GATES:
            row_fields.add('signum_source_sha')
        require(isinstance(row, dict) and set(row) == row_fields, 'SCHEMA')
        require(row['status'] == 'PASS' and row['scope'] == scope, 'BLOCKED')
        require(isinstance(row['reference'], str) and REFERENCE.fullmatch(row['reference']), 'REFERENCE')
        require(row['tested_source_sha'] == record['qualified_source_sha'] and
                row['runtime_tree'] == runtime_tree and hex_id(row['receipt_sha256'], 64), 'RECEIPT')
        if gate in PAIR_GATES:
            require(row['signum_source_sha'] == record['signum_source_sha'], 'RECEIPT')
    validate_soak(record['soak_evidence'], runtime_tree)
    return True


def validate_source(repo, commit, record):
    source = record['qualified_source_sha']
    try:
        require(source != commit and git(repo, 'cat-file', '-t', source) == b'commit\n', 'SOURCE')
        require(git(repo, 'rev-parse', source + '^{tree}').decode().strip() ==
                record['qualified_source_tree'], 'SOURCE')
        require(git(repo, 'rev-parse', source + ':src').decode().strip() ==
                record['runtime_tree'], 'SOURCE')
        git(repo, 'merge-base', '--is-ancestor', source, commit)
        # Compare *all* tracked paths, including modes, and don't mask renames.
        changed = git(repo, 'diff', '--name-only', '-z', '--no-renames',
                      '--no-ext-diff', '--ignore-submodules=none', source, commit, '--')
        require(changed == LEDGER_PATH.encode() + b'\0', 'SOURCE')
    except (subprocess.CalledProcessError, UnicodeError):
        raise ValueError('STABLE_ACCEPTANCE_SOURCE') from None


def check(repo, commit, version):
    tree = git(repo, 'rev-parse', commit + ':src').decode().strip()
    try:
        entry = git(repo, 'ls-tree', commit, '--', LEDGER_PATH).decode().strip()
        if not entry.startswith('100644 blob '):
            raise ValueError('STABLE_ACCEPTANCE_MISSING')
        raw = git(repo, 'show', commit + ':' + LEDGER_PATH)
        if len(raw) > 16384:
            raise ValueError('STABLE_ACCEPTANCE_SCHEMA')
        # Duplicate keys must not silently replace a BLOCKED evidence row.
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError('STABLE_ACCEPTANCE_SCHEMA')
                result[key] = value
            return result
        def reject_constant(_):
            raise ValueError('STABLE_ACCEPTANCE_SCHEMA')
        record = json.loads(raw, object_pairs_hook=unique, parse_constant=reject_constant)
    except (subprocess.CalledProcessError, UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError('STABLE_ACCEPTANCE_MISSING_OR_INVALID') from None
    validate(record, version, tree)
    validate_source(repo, commit, record)
    return True
