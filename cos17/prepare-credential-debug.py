"""Prepare an isolated diagnostic checkout using checksum-pinned private inputs."""
import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import zlib


def unpack(destination, encoded, expected):
    raw = zlib.decompress(base64.b64decode(encoded, validate=True))
    if not re.fullmatch(r'[0-9a-f]{64}', expected) or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('Diagnostic input checksum mismatch')
    files = json.loads(raw)
    if len(files) != 21 or not {'profile.json', 'apply.py'} <= files.keys():
        raise ValueError('Incomplete diagnostic inputs')
    decoded = {}
    for name, content in files.items():
        path = PurePosixPath(name)
        if path.is_absolute() or '..' in path.parts or '\\' in name or ':' in name:
            raise ValueError('Unsafe diagnostic input path')
        data = base64.b64decode(content, validate=True)
        if len(data) > 2 * 1024 * 1024:
            raise ValueError('Oversized diagnostic input')
        decoded[name] = data
    profile = json.loads(decoded['profile.json'])
    if profile['base_commit'] != 'ad40137081f6481eec53073d74d5663c78c2b82d' or profile['ksu_commit'] != 'c81cdf51c3bb606836c6fc9a7cc858053eb0bc62':
        raise ValueError('Unexpected diagnostic source pins')
    for group, count in (('kernel_patches', 17), ('ksu_patches', 2)):
        if len(profile[group]) != count:
            raise ValueError('Unexpected diagnostic patch count')
        for item in profile[group]:
            if hashlib.sha256(decoded[item['path']]).hexdigest() != item['sha256']:
                raise ValueError('Diagnostic patch checksum mismatch')
    for name, data in decoded.items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return profile


def instrument(source, fragment):
    path = source / 'build.sh'
    text = path.read_text()
    anchor = 'make ${MAKE_ARGS} -j$CORES exynos9830_defconfig $MODEL.config $KSU $RECOVERY || abort\n'
    stop = 'if [ -z "$RECOVERY" ] && [ -z "$DTBS" ]; then\n'
    if text.count(anchor) != 1 or text.count(stop) != 1 or 'Diagnostic checkout only:' in text:
        raise ValueError('Unexpected kernel build entry point')
    (source / 'cos17/credential-debug.config').write_bytes(fragment.read_bytes())
    extra = '''
# Diagnostic checkout only: retain the production r8s settings before merging.
cp out/.config out/release.config
ARCH=arm64 KCONFIG_CONFIG=out/.config scripts/kconfig/merge_config.sh -m out/.config cos17/credential-debug.config || abort
make ${MAKE_ARGS} olddefconfig || abort
python3 cos17/check-credential-debug.py out/release.config out/.config || abort
'''
    text = text.replace(anchor, anchor + extra)
    # Stop after producing Image, DTB and DTBO; no installer or foreign ramdisk.
    text = text.replace(stop, 'exit 0 # Diagnostic components only.\n\n' + stop)
    path.write_text(text, newline='\n')


if __name__ == '__main__':
    destination, source, fragment = map(Path, sys.argv[1:])
    encoded = ''.join(os.environ['R8S_DIAGNOSTIC_PROFILE_' + str(i)] for i in (1, 2, 3))
    unpack(destination, encoded, os.environ['R8S_DIAGNOSTIC_SHA256'])
    instrument(source, fragment)
    print('Pinned diagnostic inputs and instrumentation verified')
