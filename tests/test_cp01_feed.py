"""Standard-library CP01 preflight controls (no network, no cryptographic mocks in release qualification)."""
import ast
import hashlib
import io
from contextlib import redirect_stdout
import importlib.util
import json
from pathlib import Path
from subprocess import CompletedProcess
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts/openwrt'
loader = importlib.util.spec_from_file_location('cp01_feed', SCRIPTS/'prepare_cp01_feed.py')
prepare = importlib.util.module_from_spec(loader)
loader.loader.exec_module(prepare)

native_loader = importlib.util.spec_from_file_location('cp01_native',SCRIPTS/'verify_cp01_native.py')
native = importlib.util.module_from_spec(native_loader)
native_loader.loader.exec_module(native)


class FeedControls(unittest.TestCase):
    def test_literal_policy_matches_pinned_inputs(self):
        manifest=prepare.get_spec(); rows=manifest['inputs']
        assignments={n.targets[0].id:ast.literal_eval(n.value) for n in ast.parse((SCRIPTS/'run_vm.py').read_text()).body
                     if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id in ('KERNEL_SHA','ROOTFS_SHA','PACKAGE_SHA')}
        self.assertEqual(assignments['KERNEL_SHA'],rows[prepare.KERNEL]['sha256'])
        self.assertEqual(assignments['ROOTFS_SHA'],rows[prepare.ROOTFS]['sha256'])
        self.assertEqual(assignments['PACKAGE_SHA'],{n:rows[n]['sha256'] for n in ['packages.adb',*prepare.APKS]})

    def test_source_data_is_bounded_and_authenticated(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d); src=base/'src'; dest=base/'dest'; src.mkdir();dest.mkdir()
            good=b'1234'; row={'bytes':4,'sha256':hashlib.sha256(good).hexdigest()}
            f=src/'sample'
            for data in (b'123',b'1234z',b'abcd'):
                f.write_bytes(data)
                with self.assertRaisesRegex(ValueError,'byte identity'):prepare.materialize('sample',row,src,dest)
                self.assertFalse((dest/'sample').exists())
            f.write_bytes(good)
            prepare.materialize('sample',row,src,dest)
            self.assertEqual((dest/'sample').read_bytes(),good)

    def test_no_unknown_files_wrong_host_or_signer(self):
        with tempfile.TemporaryDirectory() as d,patch.object(prepare,'HERE',Path(d)):
            src=json.loads((SCRIPTS/'cp01_feed.json').read_text())
            for variant in ('extra','url','signer'):
                obj=json.loads(json.dumps(src))
                if variant=='extra':obj['inputs']['../more']={}
                elif variant=='url':obj['inputs']['packages.adb']['url']='https://example.org/packages.adb'
                else:obj['release_pgp_signer']='A'*40
                (Path(d)/'cp01_feed.json').write_text(json.dumps(obj))
                with self.assertRaises(ValueError):prepare.get_spec()

    def test_existing_output_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/'ready';out.mkdir();(out/'marker').write_text('keep')
            with patch('sys.argv',['prepare','--output',str(out)]),self.assertRaisesRegex(ValueError,'overwrite'):
                prepare.main()
            self.assertEqual((out/'marker').read_text(),'keep')

    def test_no_partial_output_after_failed_input(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/'ready'
            with patch('sys.argv',['prepare','--source',d,'--output',str(out)]),self.assertRaisesRegex(ValueError,'missing'):
                prepare.main()
            self.assertEqual(list(Path(d).iterdir()),[])


class NativeNegativeReceipts(unittest.TestCase):
    def assert_rejection(self,validator,rc,lines,*args):
        process=CompletedProcess(['apk'],rc,stdout='\n'.join(lines)+'\n')
        with redirect_stdout(io.StringIO()),self.assertRaises(RuntimeError):
            validator(process,*args)

    def test_tampered_requires_specific_single_error_and_exit(self):
        err='ERROR: coreutils-base64-9.9-r2: file integrity error'
        cases=[
            (1,['ERROR: network unavailable','(2/4) Installing coreutils-base64 (9.9-r2)']),
            (2,[err]),(0,[err]),(-9,[err]),
            (1,['ERROR: coreutils-base64-9.9-r2: ADB integrity error']),
            (1,[err,'ERROR: unrelated failure']),
            (1,[err,err]),(1,[err+' (other)'])]
        for rc,lines in cases:
            with self.subTest(rc=rc,lines=lines):self.assert_rejection(native.expect_tampered_payload,rc,lines)
        with redirect_stdout(io.StringIO()):
            native.expect_tampered_payload(CompletedProcess(['apk'],1,stdout=err+'\n'))

    def test_mismatch_requires_all_four_and_no_other_errors(self):
        errors=[f'ERROR: {name}-9.9-r2: ADB integrity error' for name in native.pkgs]
        cases=[(1,errors),(0,errors),(-9,errors),(4,errors[:-1]),(4,errors+[errors[0]]),
               (4,errors+['ERROR: unrelated failure']),
               (4,[err.replace('ADB integrity error','IO error') for err in errors])]
        for rc,lines in cases:
            with self.subTest(rc=rc,lines=lines):self.assert_rejection(native.expect_index_mismatch,rc,lines)
        with redirect_stdout(io.StringIO()):
            native.expect_index_mismatch(CompletedProcess(['apk'],4,stdout='\n'.join(errors)+'\n'))

    def test_unsigned_requires_path_exact_marker_and_exit(self):
        p=Path('/tmp/unsigned/packages.adb'); expected=f'{p}: UNTRUSTED signature'
        for rc,lines in [(2,[expected]),(0,[expected]),(-9,[expected]),
                         (1,['UNTRUSTED signature']),
                         (1,['/tmp/other/packages.adb: UNTRUSTED signature']),
                         (1,[expected+' (other)']),
                         (1,[expected,'ERROR: unrelated failure'])]:
            with self.subTest(rc=rc,lines=lines):self.assert_rejection(native.expect_bad_index,rc,lines,p)
        with redirect_stdout(io.StringIO()):
            native.expect_bad_index(CompletedProcess(['apk'],1,stdout=expected+'\n'),p)


if __name__=='__main__':
    unittest.main()
