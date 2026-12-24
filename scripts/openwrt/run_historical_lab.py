"""Run a pinned historical scenario using *only* the candidate's lab package pins.

Both the report parser and expected checks come from the original runner. The
historical checkout remains clean: old builders execute in their original root.
No CLI path to an alternate package policy; the candidate's existing reviewed
PACKAGE_SHA literal is read from a Git object, never from downloaded artifacts.
"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re
import subprocess
import types

REPO = Path(__file__).resolve().parents[2]
RUNNER = 'scripts/openwrt/run_vm.py'
HISTORY = {
    'owner-monitor': '1fc822c3bddc1021a1d641c7d7cce71fab7332b8',
    'owner-wan': 'a277d07486ae10844aa76f10dac39f60d4b1d1d7',
}
NAMES = {'packages.adb', 'coreutils-9.9-r2.apk', 'coreutils-base64-9.9-r2.apk',
         'coreutils-stat-9.9-r2.apk', 'coreutils-timeout-9.9-r2.apk'}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.PIPE)


def package_policy(raw):
    # Parse one versioned data literal. Never run candidate code as past code.
    try:
        values = [n.value for n in ast.parse(raw).body if isinstance(n, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id == 'PACKAGE_SHA' for t in n.targets)]
    except (SyntaxError, ValueError):
        raise ValueError('PACKAGE_POLICY') from None
    require(len(values) == 1 and isinstance(values[0], ast.Dict), 'PACKAGE_POLICY')
    node = values[0]
    require(len(node.keys) == len(NAMES) and
            all(isinstance(k, ast.Constant) and isinstance(k.value, str) for k in node.keys) and
            all(isinstance(v, ast.Constant) and isinstance(v.value, str) and
                re.fullmatch('[a-f0-9]{64}', v.value) for v in node.values), 'PACKAGE_POLICY')
    pins = ast.literal_eval(node)
    require(set(pins) == NAMES, 'PACKAGE_POLICY')
    return pins


def load_runner(candidate, candidate_sha, source, scenario, product_sha):
    require(re.fullmatch('[a-f0-9]{40}', candidate_sha) and
            git(candidate, 'rev-parse', 'HEAD').decode().strip() == candidate_sha, 'CANDIDATE_IDENTITY')
    require(HISTORY.get(scenario) == product_sha and
            git(source, 'rev-parse', 'HEAD').decode().strip() == product_sha, 'HISTORICAL_IDENTITY')
    require(not git(source, 'status', '--porcelain', '--untracked-files=all'), 'SOURCE_DIRTY')
    policy = package_policy(git(candidate, 'show', candidate_sha + ':' + RUNNER))
    raw = git(source, 'show', product_sha + ':' + RUNNER)
    # Execute the known historical object. No candidate product, source rewrite,
    # import cache or generated Python files in the clean product checkout.
    runner = types.ModuleType('historical_openwrt_lab')
    runner.__file__ = str(source.resolve() / RUNNER)
    exec(compile(raw, runner.__file__, 'exec'), runner.__dict__)
    require(set(runner.PACKAGE_SHA) == set(policy), 'PACKAGE_POLICY')
    runner.PACKAGE_SHA = policy
    return runner, dict(product_commit=product_sha, runner_sha256=hashlib.sha256(raw).hexdigest(),
                        input_policy_commit=candidate_sha,
                        input_policy_origin=RUNNER + ':PACKAGE_SHA')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--candidate-ref', required=True)
    parser.add_argument('--ref', required=True)
    parser.add_argument('--scenario', required=True, choices=HISTORY)
    parser.add_argument('--kernel', required=True, type=Path)
    parser.add_argument('--rootfs', required=True, type=Path)
    parser.add_argument('--packages-directory', required=True, type=Path)
    parser.set_defaults(qemu='qemu-system-x86_64', qemu_data=None, bios=None, diagnostic_log=None)
    args = parser.parse_args()
    evidence = {}
    runner = None
    try:
        runner, evidence = load_runner(REPO, args.candidate_ref, args.source, args.scenario, args.ref)
        report = runner.run(args)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        if runner is not None:
            report = runner.failure_report(error)
        else:
            codes = {'CANDIDATE_IDENTITY', 'HISTORICAL_IDENTITY', 'SOURCE_DIRTY', 'PACKAGE_POLICY'}
            report = dict(status='VM_FAILED', schema_version=1, scope='ISOLATED_X86_NOT_CUDY',
                          production_supported=False,
                          reason=str(error) if str(error) in codes else 'HISTORICAL_SETUP_FAILED')
    report['historical_lab'] = evidence
    print(json.dumps(report, sort_keys=True))
    return 0 if report['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
