"""Stage or verify an unpublished 1.0.0 runtime against the trusted Git checkout."""
import argparse
import hashlib
import io
import os
from pathlib import Path
import re
import subprocess
import sys

from build import git, read_runtime, runtime_manifest, write_tar

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts/deploy'))
from fetch_release import api, validate_run
from transport import MAX_WIRE_FILE, encode_files, send_request


def check_ci(repository, run_id, commit):
    if not re.fullmatch(r'[1-9][0-9]*', run_id):
        raise ValueError('Invalid CI run ID')
    run = api(f'repos/{repository}/actions/runs/{run_id}')
    validate_run(run, repository, commit, 'main')


def candidate(repo, commit, tree):
    if not all(re.fullmatch(r'[0-9a-f]{40}', pin) for pin in (commit, tree)):
        raise ValueError('Full lowercase Git commit and src tree IDs are required')
    if git(repo, 'cat-file', '-t', commit).strip() != b'commit':
        raise ValueError('Expected a Git commit')
    if git(repo, 'rev-parse', commit + ':src').decode().strip() != tree:
        raise ValueError('Git src tree mismatch')
    if git(repo, 'tag', '--points-at', commit).strip():
        raise ValueError('Qualification requires an untagged candidate')
    version, files = read_runtime(repo, commit, max_file_size=MAX_WIRE_FILE)
    if version != '1.0.0':
        raise ValueError('Qualification requires exact HG_VERSION 1.0.0')
    request = encode_files(commit, {path: (mode, data) for path, mode, data in files})
    timestamp = int(git(repo, 'show', '-s', '--format=%ct', commit))
    manifest = runtime_manifest('cudy-home-gateway-qualification', version, commit, timestamp, files)
    manifest['runtime_tree'] = tree
    bundle = io.BytesIO()
    write_tar(bundle, 'qualification.json', manifest, files)
    return bundle.getvalue(), request


def stage(repo, commit, tree, archive):
    raw, _ = candidate(repo, commit, tree)
    with archive.open('xb') as output:
        output.write(raw)
    return hashlib.sha256(raw).hexdigest()


def verified_request(repo, commit, tree, archive, digest):
    # Never parse or execute the supplied tar. Reconstruct every byte from Git
    # and encode the request from those same checked blobs.
    if not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise ValueError('Full lowercase qualification SHA256 is required')
    expected, request = candidate(repo, commit, tree)
    with archive.open('rb') as source:
        raw = source.read(len(expected) + 1)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('Qualification SHA256 mismatch')
    if raw != expected:
        raise ValueError('Qualification archive differs from Git')
    return request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('stage', 'verify', 'plan', 'apply'))
    parser.add_argument('--archive', required=True, type=Path)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--runtime-tree', required=True)
    parser.add_argument('--ci-run-id', help='Check provenance of a successful CI run before staging')
    parser.add_argument('--sha256')
    parser.add_argument('--key', type=Path)
    parser.add_argument('--known-hosts', type=Path)
    args = parser.parse_args()
    pins = (ROOT, args.commit, args.runtime_tree, args.archive)
    if args.operation == 'stage':
        if args.ci_run_id is not None:
            check_ci(os.environ['GITHUB_REPOSITORY'], args.ci_run_id, args.commit)
        digest = stage(*pins)
    else:
        if args.sha256 is None:
            parser.error('--sha256 is required for verify/plan/apply')
        digest = args.sha256
        request = verified_request(*pins, digest)
        if args.operation in ('plan', 'apply'):
            if not (args.key and args.known_hosts):
                parser.error('Protected SSH key and known hosts are required')
            print(f'QUALIFICATION_{args.operation.upper()} commit={args.commit} '
                  f'runtime_tree={args.runtime_tree} sha256={digest}', flush=True)
            return send_request(args.operation, request, args.commit, args.key, args.known_hosts)
    print(f'QUALIFICATION_{args.operation.upper()} commit={args.commit} '
          f'runtime_tree={args.runtime_tree} sha256={digest}')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f'Qualification failed: {error}')
