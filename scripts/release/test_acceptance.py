"""Stable acceptance gates use immutable Git evidence, never working-tree claims."""
import copy
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from acceptance import GATES, validate
import test_build
from build import build


class AcceptanceTests(unittest.TestCase):
    git = test_build.BundleTests.git

    def setUp(self):
        test_build.BundleTests.setUp(self)
        for name in self.runtime[:3]:
            (self.repo / 'src' / name).chmod(0o755)

    def stable(self):
        (self.repo / 'src/usr/lib/home-gateway/common.sh').write_bytes(b"HG_VERSION='1.0.0'\n")
        self.git('add', 'src'); self.git('commit', '-qm', 'synthetic stable runtime')

    # Deliberately independent of the production additional-gate constant.
    EXTRA = {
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
    OLD = {'ci_review', 'migration_boot_recovery', 'vtest_ownership_limits',
           'main_transactions_rollback', 'backup_snapshot_restore',
           'asata_writer_coordination', 'installed_runtime_smoke', 'telegram_delivery',
           'safe_actions', 'sysupgrade_persistence', 'lan_recovery',
           'reboot_restore', 'soak', 'owner_release_approval'}
    PAIR = {'signum_pair_lab', 'signum_direct_notification_live'}

    def v1_record(self):
        self.assertEqual(set(GATES), self.OLD)
        return dict(schema_version=1, version='1.0.0',
                    runtime_tree=self.git('rev-parse', 'HEAD:src').decode().strip(),
                    gates={name: dict(status='PASS', scope=scope,
                         reference='https://github.com/bsekinaev/cudy-home-gateway/issues/7#issuecomment-1')
                         for name, scope in GATES.items()})

    def record(self):
        record = self.v1_record()
        q = self.git('rev-parse', 'HEAD').decode().strip()
        tree = self.git('rev-parse', 'HEAD^{tree}').decode().strip()
        runtime = record['runtime_tree']
        record.update(schema_version=2, qualified_source_sha=q, qualified_source_tree=tree,
                      signum_source_sha='a'*40, qualification_archive_sha256='b'*64,
                      input_manifest_sha256='c'*64, installed_receipt_sha256='d'*64,
                      soak_evidence=dict(started_utc='2026-01-01T00:00:00Z',
                                         ended_utc='2026-01-08T00:00:00Z',
                                         installed_runtime_tree=runtime, sample_interval_seconds=60,
                                         expected_samples=10080, observed_samples=10080,
                                         unresolved_gaps=0, critical_violations=0,
                                         detection_eligible_count=0, detection_measured_count=0,
                                         detection_state='NOT_MEASURED', max_detection_seconds=None,
                                         recovery_eligible_count=0, recovery_measured_count=0,
                                         recovery_state='NOT_MEASURED', max_recovery_seconds=None,
                                         incident_receipt_sha256=None))
        for gate, scope in {**GATES, **self.EXTRA}.items():
            row = dict(status='PASS', scope=scope,
                       reference='https://github.com/bsekinaev/cudy-home-gateway/issues/7#issuecomment-1',
                       receipt_sha256='e'*64, tested_source_sha=q, runtime_tree=runtime)
            if gate in self.PAIR:
                row['signum_source_sha'] = record['signum_source_sha']
            record['gates'][gate] = row
        return record

    def save(self, record):
        path = self.repo / 'docs/release-acceptance.json'
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(record))
        self.git('add', 'docs'); self.git('commit', '-qm', 'synthetic acceptance evidence')

    def test_stable_without_evidence_fails_before_artifact_creation(self):
        self.stable()
        with self.assertRaisesRegex(ValueError, 'STABLE_ACCEPTANCE_MISSING'):
            build(self.repo, 'HEAD', self.root / 'out')
        self.assertFalse((self.root / 'out').exists())

    def test_dev_runtime_under_stable_tag_is_rejected(self):
        self.git('tag', 'v1.0.0')
        with self.assertRaisesRegex(ValueError, 'STABLE_TAG_RUNTIME_VERSION_MISMATCH'):
            build(self.repo, 'v1.0.0', self.root / 'out')

    def test_head_and_sha_cannot_bypass_stable_tag_version_mismatch(self):
        self.stable(); self.save(self.record())
        self.git('tag', '-a', 'v1.0.1', '-m', 'synthetic mismatched stable tag')
        for ref in ('HEAD', self.git('rev-parse', 'HEAD').decode().strip()):
            with self.subTest(ref=ref), self.assertRaisesRegex(ValueError, 'STABLE_TAG_RUNTIME_VERSION_MISMATCH'):
                build(self.repo, ref, self.root / 'out')
        self.assertFalse((self.root / 'out').exists())

    def test_every_critical_gate_must_pass_in_required_scope(self):
        self.stable(); record = self.record()
        for gate in record["gates"]:
            for field, bad in (('status', 'BLOCKED'), ('scope', 'HOST_TEST'), ('reference', '')):
                mutated = copy.deepcopy(record); mutated['gates'][gate][field] = bad
                with self.subTest(gate=gate, field=field), self.assertRaises(ValueError):
                    validate(mutated, '1.0.0', record['runtime_tree'])

    def test_bound_runtime_drift_is_rejected(self):
        self.stable(); self.save(self.record())
        (self.repo / 'src/usr/bin/gateway').write_bytes(b'#!/bin/sh\nexit 1\n')
        self.git('add', 'src'); self.git('commit', '-qm', 'changed runtime')
        with self.assertRaisesRegex(ValueError, 'STABLE_ACCEPTANCE_RUNTIME_IDENTITY'):
            build(self.repo, 'HEAD', self.root / 'out')

    def test_uncommitted_evidence_cannot_enable_stable(self):
        self.stable()
        path = self.repo / 'docs/release-acceptance.json'; path.parent.mkdir()
        path.write_text(json.dumps(self.record()))
        with self.assertRaisesRegex(ValueError, 'STABLE_ACCEPTANCE_MISSING'):
            build(self.repo, 'HEAD', self.root / 'out')

    def test_synthetic_complete_evidence_allows_exact_runtime_only(self):
        self.stable(); self.save(self.record())
        self.assertTrue(build(self.repo, 'HEAD', self.root / 'out').is_file())

    def test_missing_extra_and_duplicate_gate_keys_fail(self):
        self.stable(); record = self.record()
        del record['gates']['soak']; self.save(record)
        with self.assertRaisesRegex(ValueError, 'STABLE_ACCEPTANCE_INCOMPLETE'):
            build(self.repo, 'HEAD', self.root / 'out')
        raw = json.dumps(self.record()).replace('"status": "PASS"', '"status": "BLOCKED", "status": "PASS"', 1)
        path = self.repo / 'docs/release-acceptance.json'; path.write_text(raw)
        self.git('add', 'docs'); self.git('commit', '-qm', 'duplicate evidence key')
        with self.assertRaisesRegex(ValueError, 'STABLE_ACCEPTANCE_SCHEMA'):
            build(self.repo, 'HEAD', self.root / 'out')

    def test_legacy_green_14_gate_record_is_not_a_stable_v2_receipt(self):
        self.stable(); self.save(self.v1_record())
        with self.assertRaisesRegex(ValueError, 'STABLE_ACCEPTANCE_SCHEMA'):
            build(self.repo, 'HEAD', self.root / 'out')
        self.assertFalse((self.root / 'out').exists())

    def test_v2_missing_each_gate_or_mismatched_receipt_fails_closed(self):
        self.stable(); r = self.record()
        for gate in r['gates']:
            bad=copy.deepcopy(r); del bad['gates'][gate]
            with self.subTest(gate=gate), self.assertRaisesRegex(ValueError,'STABLE_ACCEPTANCE_INCOMPLETE'):
                validate(bad,'1.0.0',r['runtime_tree'])
            for field,value in [('tested_source_sha','3'*40), ('runtime_tree','4'*40),
                                ('receipt_sha256','NOT_A_DIGEST')]:
                bad=copy.deepcopy(r);bad['gates'][gate][field]=value
                with self.subTest(gate=gate,field=field), self.assertRaises(ValueError):
                    validate(bad,'1.0.0',r['runtime_tree'])
        for gate in self.PAIR:
            bad=copy.deepcopy(r);bad['gates'][gate]['signum_source_sha']='3'*40
            with self.subTest(gate=gate), self.assertRaises(ValueError):
                validate(bad,'1.0.0',r['runtime_tree'])
        self.assertTrue(validate(r,'1.0.0',r['runtime_tree']))

    def test_source_full_tree_non_runtime_change_rejected(self):
        self.stable()
        (self.repo/'README.md').write_text('synthetic qualification docs')
        self.git('add','README.md');self.git('commit','-qm','baseline docs')
        r=self.record()
        for mode in ('new_file','changed_mode','rename'):
            with self.subTest(mode=mode):
                q=r['qualified_source_sha']
                self.git('reset','--hard',q)  # disposable temporary Git fixture only
                if mode=='new_file':
                    (self.repo/'ci-change').write_text('different CI')
                    self.git('add','ci-change')
                elif mode=='changed_mode':
                    self.git('update-index','--chmod=+x','README.md')
                else:
                    self.git('mv','README.md','README2.md')
                self.git('commit','-qm','not acceptance-only')
                self.save(r)
                with self.assertRaisesRegex(ValueError,'STABLE_ACCEPTANCE_SOURCE'):
                    build(self.repo,'HEAD',self.root/'out')
                self.assertFalse((self.root/'out').exists())

    def test_source_rejects_missing_tree_and_non_commit(self):
        self.stable(); r=self.record()
        for field,value in [('qualified_source_sha','9'*40),
                            ('qualified_source_sha',r['qualified_source_tree']),
                            ('qualified_source_tree','3'*40),
                            ('qualified_source_sha',True)]:
            with self.subTest(field=field,value=value):
                bad=copy.deepcopy(r); bad[field]=value
                if field=='qualified_source_sha':
                    for row in bad['gates'].values(): row['tested_source_sha']=value
                self.save(bad)
                with self.assertRaises(ValueError):
                    build(self.repo,'HEAD',self.root/'out')
                self.assertFalse((self.root/'out').exists())

    def test_source_not_ancestor_is_rejected(self):
        self.stable(); q=self.record()
        # A separate parentless commit of the same tree is not the qualified ancestor.
        other=self.git('commit-tree',q['qualified_source_tree'],'-m','unrelated source').decode().strip()
        q['qualified_source_sha']=other
        for row in q['gates'].values(): row['tested_source_sha']=other
        self.save(q)
        with self.assertRaisesRegex(ValueError,'STABLE_ACCEPTANCE_SOURCE'):
            build(self.repo,'HEAD',self.root/'out')

    def test_v2_invalid_soak_bounds_and_types(self):
        self.stable(); r=self.record()
        self.assertTrue(validate(r,'1.0.0',r['runtime_tree']))
        for field,value in [('ended_utc','2026-01-07T23:59:59Z'),
                            ('started_utc','2026-01-01 00:00:00'),
                            ('sample_interval_seconds',True), ('sample_interval_seconds',61),
                            ('expected_samples',1), ('observed_samples',9999),
                            ('unresolved_gaps',1), ('critical_violations',1),
                            ('installed_runtime_tree','f'*40), ('detection_eligible_count',True),
                            ('max_detection_seconds',0), ('max_recovery_seconds',0),
                            ('detection_state','PASS'), ('recovery_eligible_count',1),
                            ('incident_receipt_sha256','e'*64)]:
            bad=copy.deepcopy(r);bad['soak_evidence'][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):
                validate(bad,'1.0.0',r['runtime_tree'])

    def test_v2_measured_eligible_incidents_require_both_counts_and_slo(self):
        self.stable(); r=self.record()
        r['soak_evidence'].update(detection_eligible_count=2,detection_measured_count=2,
                                 detection_state='PASS',max_detection_seconds=60,
                                 recovery_eligible_count=1,recovery_measured_count=1,
                                 recovery_state='PASS',max_recovery_seconds=120,
                                 incident_receipt_sha256='f'*64)
        self.assertTrue(validate(r,'1.0.0',r['runtime_tree']))
        for field,value in [('detection_measured_count',1),('max_detection_seconds',61),
                            ('max_recovery_seconds',121),('recovery_eligible_count',3),
                            ('recovery_measured_count',False),('incident_receipt_sha256',None)]:
            bad=copy.deepcopy(r);bad['soak_evidence'][field]=value
            with self.subTest(field=field),self.assertRaises(ValueError):
                validate(bad,'1.0.0',r['runtime_tree'])

    def test_build_ignores_local_git_replace_objects_to_keep_same_runtime(self):
        self.stable(); self.save(self.record())
        release=self.git('rev-parse','HEAD').decode().strip()
        expected=build(self.repo,release,self.root/'out1').read_bytes()
        (self.repo/'src/usr/bin/gateway').write_bytes(b'#!/bin/sh\nexit 1\n')
        self.git('add','src');self.git('commit','-qm','changed replacement runtime')
        replacement=self.git('rev-parse','HEAD').decode().strip()
        self.git('replace',release,replacement)
        actual=build(self.repo,release,self.root/'out2').read_bytes()
        self.assertEqual(expected,actual)

    def test_v2_duplicate_or_nonfinite_JSON_refused_before_build(self):
        self.stable()
        record=self.record()
        for raw in (json.dumps(record).replace('"receipt_sha256":', '"extra": NaN, "receipt_sha256":',1),
                    json.dumps(record).replace('"schema_version": 2','"schema_version": Infinity',1),
                    json.dumps(record).replace('"tested_source_sha":','"tested_source_sha": null, "tested_source_sha":',1)):
            path=self.repo/'docs/release-acceptance.json';path.parent.mkdir(exist_ok=True)
            path.write_text(raw);self.git('add','docs');self.git('commit','-qm','malformed fixture')
            with self.assertRaisesRegex(ValueError,'STABLE_ACCEPTANCE_SCHEMA'):
                build(self.repo,'HEAD',self.root/'out')
            self.assertFalse((self.root/'out').exists())

    def test_committed_project_template_requires_all_rows_and_remains_blocked(self):
        path=Path(__file__).resolve().parents[2]/'docs/release-acceptance.json'
        template=json.loads(path.read_text())
        self.assertEqual(template['schema_version'],2)
        self.assertEqual(set(template['gates']),self.OLD | set(self.EXTRA))
        self.assertIsNone(template['qualified_source_sha'])
        self.assertTrue(all(row['status']=='BLOCKED' and row['reference'] is None and
                            row['receipt_sha256'] is None for row in template['gates'].values()))
        with self.assertRaises(ValueError):
            validate(template,'1.0.0','c'*40)

    def test_local_and_env_git_graft_cannot_fake_qualified_ancestry(self):
        self.stable(); r=self.record()
        other=self.git('commit-tree',r['qualified_source_tree'],'-m','unrelated source').decode().strip()
        r['qualified_source_sha']=other
        for row in r['gates'].values(): row['tested_source_sha']=other
        self.save(r)
        release=self.git('rev-parse','HEAD').decode().strip()
        graft=self.repo/'.git/info/grafts'
        text=f'{release} {other}\n'
        graft.write_text(text)
        # Demonstrate the local Git ancestry injection takes effect in the fixture.
        self.git('merge-base','--is-ancestor',other,release)
        with self.subTest(origin='local'),self.assertRaisesRegex(ValueError,'STABLE_ACCEPTANCE_SOURCE'):
            build(self.repo,release,self.root/'out')
        graft.unlink()
        env_graft=self.root/'grafts';env_graft.write_text(text)
        with patch.dict(os.environ, {'GIT_GRAFT_FILE':str(env_graft)}):
            self.git('merge-base','--is-ancestor',other,release)
            with self.subTest(origin='env'),self.assertRaisesRegex(ValueError,'STABLE_ACCEPTANCE_SOURCE'):
                build(self.repo,release,self.root/'out')

    def test_stable_build_metadata_is_not_a_release_gate_bypass(self):
        for version in ('1.0.0+build.1','1.2.3+sha-abc'):
            with self.subTest(version=version):
                path=self.repo/'src/usr/lib/home-gateway/common.sh'
                path.write_bytes(f"HG_VERSION='{version}'\n".encode())
                self.git('add','src');self.git('commit','-qm','unsupported stable metadata')
                with self.assertRaisesRegex(ValueError,'STABLE_BUILD_METADATA_UNSUPPORTED'):
                    build(self.repo,'HEAD',self.root/'out')
                self.assertFalse((self.root/'out').exists())

    def test_stable_build_metadata_tag_does_not_package_pre_release_runtime(self):
        self.git('tag','v1.0.0+build.1')
        with self.assertRaisesRegex(ValueError,'STABLE_BUILD_METADATA_UNSUPPORTED'):
            build(self.repo,'HEAD',self.root/'out')
        with self.assertRaisesRegex(ValueError,'STABLE_BUILD_METADATA_UNSUPPORTED'):
            build(self.repo,'v1.0.0+build.1',self.root/'out')


if __name__ == '__main__': unittest.main()
