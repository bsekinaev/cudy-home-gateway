"""The protected qualification route must serve exactly the approved Git bytes."""
import base64
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import tarfile
import unittest

from build import build
import test_build
from verify import verify

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts/deploy'))
from fetch_release import validate_run
from transport import PATHS, encode
import qualification


class WorkflowTests(unittest.TestCase):
    def test_manual_protected_stage_and_pinned_delivery(self):
        flow = (ROOT / '.github/workflows/qualification.yml').read_text(encoding='utf-8')
        for text in ('workflow_dispatch:', 'default: stage', 'environment: production',
                     'group: cudy-production-deploy', 'cancel-in-progress: false', 'contents: read',
                     'refs/heads/main', 'persist-credentials: false', 'fetch-depth: 0',
                     '"$CANDIDATE" == "$GITHUB_SHA"', 'qualification.py stage',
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
