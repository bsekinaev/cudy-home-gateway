"""The protected qualification route must serve exactly the approved Git bytes."""
import base64
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import unittest
from unittest.mock import patch

from build import build
import test_build
from verify import verify

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts/deploy'))
from fetch_release import validate_run
from transport import PATHS, encode
import qualification


class WorkflowTests(unittest.TestCase):
    def test_qualification_requires_successful_main_ci_for_same_repo_and_commit(self):
        commit = 'c' * 40
        run = dict(conclusion='success', status='completed', head_sha=commit, head_branch='main',
                   event='workflow_dispatch', path='.github/workflows/ci.yml',
                   head_repository={'full_name': 'owner/repo'})
        with patch.object(qualification, 'api', return_value=run) as api:
            qualification.check_ci('owner/repo', '812', commit)
            api.assert_called_once_with('repos/owner/repo/actions/runs/812')
            for malformed in ('', '../', '18/77'):
                with self.assertRaises(ValueError):
                    qualification.check_ci('owner/repo', malformed, commit)
            api.assert_called_once()
            for field, bad in [('head_branch', 'feature/other'), ('head_sha', 'd' * 40),
                               ('conclusion', 'failure'), ('event', 'pull_request'),
                               ('path', '.github/workflows/qualification.yml'),
                               ('head_repository', {'full_name': 'fork/repo'})]:
                with self.subTest(field=field), self.assertRaises(ValueError):
                    api.return_value = dict(run, **{field: bad})
                    qualification.check_ci('owner/repo', '812', commit)

    def test_validation_only_dispatch_runs_tests_and_skips_the_entire_release_job(self):
        flow = (ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8')
        validation, sep, remainder = flow.partition('\n  release-bundle:\n')
        self.assertTrue(sep, 'Release packaging must be separate from CI validation')
        self.assertIn('validation_only:', validation)
        self.assertIn('default: false', validation)
        self.assertIn('Run repository CI checks', validation)
        self.assertNotIn('scripts/release/build.py --ref', validation)
        # The candidate must also be able to reach main via a green required PR check.
        self.assertIn('stable_1_0_0:', validation)
        self.assertIn("HG_VERSION='1.0.0'", validation)
        release = remainder.split('\n  isolated-openwrt:', 1)[0]
        self.assertIn("github.event_name != 'workflow_dispatch' || !inputs.validation_only", release)
        self.assertIn("github.event_name != 'pull_request' || needs.validate.outputs.stable_1_0_0 != 'true'", release)
        self.assertIn('needs: validate', release)
        self.assertIn('scripts/release/build.py --ref', release)
        self.assertIn('scripts/release/verify.py', release)
        self.assertIn('name: home-gateway-', release)
        self.assertIn('fetch-depth: 0', release)

    def test_manual_protected_stage_and_pinned_delivery(self):
        flow = (ROOT / '.github/workflows/qualification.yml').read_text(encoding='utf-8')
        for text in ('workflow_dispatch:', 'default: stage', 'environment: production',
                     'group: cudy-production-deploy', 'cancel-in-progress: false', 'contents: read',
                     'refs/heads/main', 'persist-credentials: false', 'fetch-depth: 0',
                     '"$CANDIDATE" == "$GITHUB_SHA"', 'qualification.py stage', '--ci-run-id "$CI_RUN_ID"',
                     'qualification.py verify', 'cudy-qualification-', 'tag:cd'):
            self.assertIn(text, flow)
        self.assertNotRegex(flow, r'(?m)^  (?:push|pull_request|workflow_call):')
        self.assertNotIn('contents: write', flow)
        self.assertNotIn('home-gateway-${{', flow)
        self.assertLess(flow.index('qualification.py verify'), flow.index('uses: tailscale/'))
        for step in flow.split('      - ')[1:]:
            if 'uses: tailscale/' in step or 'secrets.CUDY_' in step or 'qualification.py "$OPERATION"' in step:
                self.assertIn("if: inputs.operation == 'plan' || inputs.operation == 'apply'", step)
        for target in re.findall(r'uses: (\S+)', flow):
            self.assertRegex(target, r'@[0-9a-f]{40}$')


class QualificationTests(unittest.TestCase):
    git = test_build.BundleTests.git

    def setUp(self):
        test_build.BundleTests.setUp(self)
        for name in PATHS:
            path = self.repo / 'src' / name
            if not path.exists():
                path.write_bytes(b'# qualification fixture\n')
        (self.repo / 'src/usr/lib/home-gateway/common.sh').write_bytes(b"HG_VERSION='1.0.0'\n")
        self.git('add', 'src')
        for name in PATHS[:3]:
            self.git('update-index', '--chmod=+x', 'src/' + name)
        self.git('commit', '-qm', 'qualification fixture')
        self.commit = self.git('rev-parse', 'HEAD').decode().strip()
        self.tree = self.git('rev-parse', 'HEAD:src').decode().strip()
        self.archive = self.root / 'candidate.tar'

    def stage(self):
        return qualification.stage(self.repo, self.commit, self.tree, self.archive)

    def verified(self, digest):
        return qualification.verified_request(self.repo, self.commit, self.tree, self.archive, digest)

    def test_qualifies_exact_runtime_before_public_evidence_exists(self):
        with self.assertRaisesRegex(ValueError, 'STABLE_ACCEPTANCE_'):
            build(self.repo, self.commit, self.root / 'public')
        digest = self.stage()
        self.assertEqual(digest, hashlib.sha256(self.archive.read_bytes()).hexdigest())
        (self.repo / 'src/usr/bin/gateway').write_bytes(b'LOCAL DIRTY BYTES\n')
        wire = self.verified(digest).splitlines()
        self.assertEqual(wire[0], f'HGDEPLOY2 {self.commit}'.encode())
        self.assertEqual(wire[-1], b'END')
        self.assertEqual(len(wire), 2 * len(PATHS) + 2)
        with tarfile.open(self.archive, 'r:') as archive:
            self.assertEqual(set(archive.getnames()), {'qualification.json'} | {'payload/' + p for p in PATHS})
            manifest = json.load(archive.extractfile('qualification.json'))
            self.assertEqual((manifest['version'], manifest['commit'], manifest['runtime_tree']),
                             ('1.0.0', self.commit, self.tree))
            for n, name in enumerate(PATHS):
                member = archive.getmember('payload/' + name)
                expected = self.git('show', self.commit + ':src/' + name)
                self.assertEqual(archive.extractfile(member).read(), expected)
                self.assertEqual(base64.b64decode(wire[2 + 2*n], validate=True), expected)
                self.assertEqual(wire[1 + 2*n].split()[0], f'{member.mode:04o}'.encode())
        with self.assertRaises(FileExistsError):
            self.stage()

    def test_cannot_pass_public_verifier_deploy_or_fetch_even_recompressed_and_renamed(self):
        self.stage()
        for name, payload in [('candidate.tar', self.archive.read_bytes()),
                              ('cudy-home-gateway-1.0.0.tar.gz', gzip.compress(self.archive.read_bytes()))]:
            with self.subTest(name=name):
                path = self.root / name
                path.write_bytes(payload)
                for checker in (verify, encode):
                    with self.assertRaises((ValueError, tarfile.ReadError)):
                        checker(path, self.commit, hashlib.sha256(payload).hexdigest())
        run = dict(conclusion='success', status='completed', head_sha=self.commit, head_branch='main',
                   event='workflow_dispatch', path='.github/workflows/qualification.yml',
                   head_repository={'full_name': 'owner/repo'})
        with self.assertRaisesRegex(ValueError, 'successful CI'):
            validate_run(run, 'owner/repo', self.commit, 'main')

    def test_self_consistent_forged_payload_and_manifest_are_rejected(self):
        self.stage()
        with self.assertRaisesRegex(ValueError, 'SHA256'):
            self.verified('0' * 64)
        with tarfile.open(self.archive, 'r:') as original:
            files = [(m, original.extractfile(m).read()) for m in original]
        location = 'usr/bin/gateway'
        updated = b'foreign runtime\n'
        with tarfile.open(self.archive, 'w', format=tarfile.USTAR_FORMAT) as forged:
            for member, content in files:
                if member.name == 'qualification.json':
                    manifest = json.loads(content)
                    record = next(r for r in manifest['files'] if r['path'] == location)
                    record.update(sha256=hashlib.sha256(updated).hexdigest(), size=len(updated))
                    content = (json.dumps(manifest, sort_keys=True, indent=2) + '\n').encode()
                if member.name == 'payload/' + location:
                    content = updated
                member.size = len(content)
                forged.addfile(member, io.BytesIO(content))
        with self.assertRaisesRegex(ValueError, 'Git'):
            self.verified(hashlib.sha256(self.archive.read_bytes()).hexdigest())

    def test_wrong_tree_ref_prerelease_or_tag_rejected_before_writing(self):
        previous = self.git('rev-parse', 'HEAD^').decode().strip()
        previous_tree = self.git('rev-parse', 'HEAD^:src').decode().strip()
        for commit, tree in ((self.commit, previous_tree), ('HEAD', self.tree), (previous, previous_tree)):
            with self.subTest(commit=commit, tree=tree), self.assertRaises(ValueError):
                qualification.stage(self.repo, commit, tree, self.archive)
            self.assertFalse(self.archive.exists())
        self.git('tag', '-a', 'v1.0.0', '-m', 'already tagged')
        with self.assertRaisesRegex(ValueError, 'tag'):
            self.stage()
        self.assertFalse(self.archive.exists())

    def test_incompatible_inventory_refused_before_staging(self):
        (self.repo / 'src/usr/lib/home-gateway/addition.sh').write_bytes(b'#!/bin/sh\n')
        self.git('add', 'src/usr/lib/home-gateway/addition.sh')
        self.git('commit', '-qm', 'receiver cannot install these bytes')
        self.commit = self.git('rev-parse', 'HEAD').decode().strip()
        self.tree = self.git('rev-parse', 'HEAD:src').decode().strip()
        with self.assertRaisesRegex(ValueError, 'inventory changed'):
            self.stage()
        self.assertFalse(self.archive.exists())

    @unittest.skipUnless(os.name == 'posix' and shutil.which('busybox'), 'Linux receiver fixture with BusyBox')
    def test_qualified_request_installs_and_rolls_back_on_isolated_receiver(self):
        root = self.root / 'router'
        root.mkdir()
        (root / '.hg-deploy-test-root').touch()
        (root / 'etc/home-gateway-deploy').mkdir(parents=True)
        (root / 'tmp').mkdir()
        tools = root / 'test-bin'
        tools.mkdir()
        for name in ('ucode', 'sync'):
            helper = tools / name
            helper.write_bytes(b'#!/bin/sh\nexit 0\n')
            helper.chmod(0o755)
        (tools / 'busybox').symlink_to(shutil.which('busybox'))
        # Both revisions have a synthetic stopped Telegram service.
        service = self.repo / 'src' / PATHS[0]
        service.write_bytes(b'#!/bin/sh\n[ "$1" != running ]\n')
        self.git('add', 'src/' + PATHS[0])
        self.git('update-index', '--chmod=+x', 'src/' + PATHS[0])
        self.git('commit', '-qm', 'stopped service fixture')
        self.commit = self.git('rev-parse', 'HEAD').decode().strip()
        self.tree = self.git('rev-parse', 'HEAD:src').decode().strip()
        for path in PATHS:
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.git('show', self.commit + ':src/' + path))
            target.chmod(0o755 if path in PATHS[:3] else 0o644)
        common = root / 'usr/lib/home-gateway/common.sh'
        common.write_bytes(b"HG_VERSION='1.0.0-rc.2'\n")
        before = {p: (root / p).read_bytes() for p in PATHS}
        request = self.verified(self.stage())
        engine = ['/bin/sh', str(ROOT / 'scripts/deploy/engine.sh'), '--test-root', str(root)]

        def receiver(operation):
            args = [operation]
            if operation in ('plan', 'apply'):
                args += [self.commit, hashlib.sha256(request).hexdigest()]
            result = subprocess.run(engine + args, input=request if len(args) > 1 else b'',
                                    capture_output=True, timeout=30, env=dict(os.environ, HG_TEST_BIN=str(tools)))
            self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
            return result.stdout

        self.assertIn(b'CHANGED=1', receiver('plan'))
        self.assertEqual(common.read_bytes(), before['usr/lib/home-gateway/common.sh'])
        self.assertIn(b'DEPLOY_RESULT=PASS', receiver('apply'))
        for path in PATHS:
            self.assertEqual((root / path).read_bytes(), self.git('show', self.commit + ':src/' + path))
        self.assertIn(b'DEPLOY_RESULT=ROLLED_BACK', receiver('rollback'))
        self.assertEqual({p: (root / p).read_bytes() for p in PATHS}, before)
