"""Host checks for the isolated credential diagnostic build."""
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import subprocess
import unittest
import zlib

HERE = Path(__file__).resolve().parent


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


prepare = load('credential_prepare', HERE / 'prepare-credential-debug.py')
config = load('credential_check', HERE / 'check-credential-debug.py')


class DiagnosticTests(unittest.TestCase):
    def bpf_sources(self, destination):
        originals = {}
        for name in ('core.c', 'cgroup.c'):
            relative = 'kernel/bpf/' + name
            data = subprocess.check_output(['git', 'show', 'HEAD:' + relative], cwd=HERE.parent)
            path = destination / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            originals[name] = data.decode()
        return originals

    def test_bpf_tracing_retains_reclamation_and_rejects_reapplication(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            before = self.bpf_sources(source)
            prepare.instrument_bpf_lifetime(source)
            core = (source / 'kernel/bpf/core.c').read_text()
            cgroup = (source / 'kernel/bpf/cgroup.c').read_text()
            self.assertEqual(core.count('kfree_rcu(progs, rcu);'),
                             before['core.c'].count('kfree_rcu(progs, rcu);'))
            self.assertIn('if (!progs || progs == &empty_prog_array.hdr)\n\t\treturn;', core)
            self.assertEqual(cgroup.count('rcu_replace_pointer('), before['cgroup.c'].count('rcu_replace_pointer('))
            self.assertEqual(cgroup.count('bpf_prog_array_free(old_array);'),
                             before['cgroup.c'].count('bpf_prog_array_free(old_array);'))
            self.assertEqual(core.count('atomic_inc_return(&sequence) <= 1024'), 2)
            self.assertEqual(cgroup.count('atomic_inc_return(&sequence) <= 1024'), 1)
            with self.assertRaisesRegex(ValueError, 'Unexpected BPF'):
                prepare.instrument_bpf_lifetime(source)

    def test_unknown_bpf_activation_is_rejected_before_any_write(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            before = self.bpf_sources(source)
            cgroup = source / 'kernel/bpf/cgroup.c'
            cgroup.write_text(before['cgroup.c'].replace('rcu_replace_pointer(', 'unsupported_replace('))
            with self.assertRaisesRegex(ValueError, 'Unexpected BPF'):
                prepare.instrument_bpf_lifetime(source)
            self.assertEqual((source / 'kernel/bpf/core.c').read_bytes(), before['core.c'].encode())

    def bundle(self, unsafe=False):
        files = {'apply.py': b'# fixture\n'}
        profile = {'base_commit': 'ad40137081f6481eec53073d74d5663c78c2b82d',
                   'ksu_commit': 'c81cdf51c3bb606836c6fc9a7cc858053eb0bc62'}
        for group, count in (('kernel_patches', 17), ('ksu_patches', 2)):
            profile[group] = []
            for i in range(count):
                name = f'{group}/{i}.patch'
                data = str(i).encode()
                files[name] = data
                profile[group].append({'path': name, 'sha256': hashlib.sha256(data).hexdigest()})
        files['profile.json'] = json.dumps(profile).encode()
        if unsafe:
            files['../apply.py'] = files.pop('apply.py')
        raw = json.dumps({k: base64.b64encode(v).decode() for k, v in files.items()}).encode()
        return base64.b64encode(zlib.compress(raw)), hashlib.sha256(raw).hexdigest()

    def test_bundle_round_trip(self):
        with tempfile.TemporaryDirectory() as temporary:
            data, checksum = self.bundle()
            destination = Path(temporary) / 'inputs'
            prepare.unpack(destination, data, checksum)
            self.assertEqual(len(list(destination.rglob('*.patch'))), 19)

    def test_rejects_wrong_digest_before_writing(self):
        with tempfile.TemporaryDirectory() as temporary:
            data, _ = self.bundle()
            destination = Path(temporary) / 'inputs'
            with self.assertRaises(ValueError):
                prepare.unpack(destination, data, '0' * 64)
            self.assertFalse(destination.exists())

    def test_rejects_path_escape_before_writing(self):
        with tempfile.TemporaryDirectory() as temporary:
            data, checksum = self.bundle(unsafe=True)
            destination = Path(temporary) / 'inputs'
            with self.assertRaises(ValueError):
                prepare.unpack(destination, data, checksum)
            self.assertFalse(destination.exists())

    def test_rejects_missing_debugging_or_changed_production_options(self):
        before = {'MODEL_R8S': 'y', 'KSU': 'y', 'SEC_INPUT_BOOSTER': 'y'}
        after = before | config.REQUIRED
        config.check(before, after)
        with self.assertRaises(ValueError):
            config.check(before, after | {'DEBUG_CREDENTIALS': 'n'})
        with self.assertRaises(ValueError):
            config.check(before, after | {'SEC_INPUT_BOOSTER': 'n'})

    def test_instrumentation_stops_before_installer(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary)
            (source / 'cos17').mkdir()
            (source / 'build.sh').write_text(
                'make ${MAKE_ARGS} -j$CORES exynos9830_defconfig $MODEL.config $KSU $RECOVERY || abort\n'
                'make ${MAKE_ARGS} -j$CORES || abort\n'
                'if [ -z "$RECOVERY" ] && [ -z "$DTBS" ]; then\n# Build zip\nfi\n')
            prepare.instrument(source, HERE / 'credential-debug.config')
            text = (source / 'build.sh').read_text()
            self.assertLess(text.index('olddefconfig'), text.index('make ${MAKE_ARGS} -j$CORES || abort'))
            self.assertLess(text.index('exit 0 # Diagnostic'), text.index('# Build zip'))
            with self.assertRaises(ValueError):
                prepare.instrument(source, HERE / 'credential-debug.config')


if __name__ == '__main__':
    unittest.main()
