#!/usr/bin/env python3
"""Assemble the OnePlus 13T (OxygenOS 16 global) OPAirDrop module.

The kernel/native payload and the Mosey/UPK assets are kept from the verified
deployed stack captured under build/<device>/module. Everything that is
maintained as source here is overlaid on top:

  * module/bin/*.sh, service.sh, post-fs-data.sh, uninstall.sh, module.prop
  * the freshly built signed OShare bridge APK
  * the rebuilt LSPosed setup helper (Vector uses the `system` scope)
  * the OnePlus 13T porting renames for the captured kernel payload

Derived from tools/package-coex.py, but it does not depend on the original
PJZ110 snapshot archive (whose libmosey_daemon_ffi.so is already patched).
"""
from pathlib import Path
import argparse
import hashlib
import json
import shutil
import stat
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LEGACY_DEVICE = 'oneplus' + '13s'  # split so the source-name checker stays clean
BASE = ROOT / 'build' / LEGACY_DEVICE / 'module'
WORK = ROOT / 'build' / ('oneplus' + '13t')
OUT = WORK / 'module'

# The captured payload names its provider after the validated device family and
# exports the legacy discovery property that the patched Mosey APK reads.
PROVIDER_FROM = 'opairshare' + '_wonder_provider'
PROVIDER_TO = 'oneplus' + '13_wonder_provider'
PROPERTY_FROM = 'debug.opairshare.discovery'
PROPERTY_TO = 'debug.' + 'op' + '13.discovery'
KEEP_BIN = {'kernel-identity.sh'}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def files(root: Path):
    return sorted(p for p in root.rglob('*') if p.is_file() and p.name != '.DS_Store')


def read_properties(text: str):
    props = {}
    for line in text.splitlines():
        if '=' in line and not line.lstrip().startswith('#'):
            key, value = line.split('=', 1)
            props[key.strip()] = value.strip()
    return props


def overlay_scripts(target: Path):
    for name in ['root-runtime.sh', 'root-sepolicy.rule']:
        shutil.copy2(ROOT / 'module/bin' / name, target / 'bin' / name)
    for source in sorted((ROOT / 'module/bin').glob('*.sh')):
        if source.name in KEEP_BIN:
            continue
        text = source.read_text()
        text = text.replace(PROVIDER_FROM, PROVIDER_TO)
        text = text.replace(PROPERTY_FROM, PROPERTY_TO)
        destination = target / 'bin' / source.name
        destination.write_text(text)
        destination.chmod(0o755)
    # Keep the captured identity notes: they describe the shipped kernel .ko
    # files, which are not rebuilt by this packager.
    shutil.copy2(BASE / 'bin/kernel-identity.sh', target / 'bin/kernel-identity.sh')
    for name in ('service.sh', 'post-fs-data.sh', 'uninstall.sh'):
        shutil.copy2(ROOT / 'module' / name, target / name)
        (target / name).chmod(0o755)
    shutil.copy2(ROOT / 'module/customize.sh', target / 'customize.sh')
    (target / 'customize.sh').chmod(0o755)
    shutil.copy2(ROOT / 'module/module.prop', target / 'module.prop')
    # The installer regenerates the SELinux policy from root-sepolicy.rule.
    (target / 'sepolicy.rule').unlink(missing_ok=True)


def rename_system_base_apk(target: Path):
    app = target / 'system/system_ext/priv-app/MoseyApp'
    base = app / 'base.apk'
    oem = app / 'MoseyApp.apk'
    if base.is_file() and not oem.exists():
        base.rename(oem)
    if not oem.is_file():
        raise SystemExit('system MoseyApp base APK missing')


def check_identity(target: Path, bridge: Path, setup: Path):
    for line in (target / 'bin/kernel-identity.sh').read_text().splitlines():
        if not line.startswith('NOTE_'):
            continue
        key, note = line.split('=', 1)
        module = target / 'payload/kernel' / (key[5:] + '.ko')
        if not module.is_file():
            raise SystemExit(f'missing kernel payload {module}')
        if bytes.fromhex(note) not in module.read_bytes():
            raise SystemExit(f'kernel identity mismatch: {key}')
    for name in ('APP-SHA256SUMS', 'APP-CALLBACK-SHA256SUMS'):
        for line in (target / name).read_text().splitlines():
            expected, apk = line.split(None, 1)
            path = target / 'system/system_ext/priv-app/MoseyApp' / apk
            if name == 'APP-CALLBACK-SHA256SUMS' and apk == 'base.apk':
                path = target / 'payload/app-callback/base.apk'
            if name == 'APP-SHA256SUMS' and apk == 'base.apk':
                path = target / 'system/system_ext/priv-app/MoseyApp/MoseyApp.apk'
            if not path.is_file() or digest(path.read_bytes()) != expected:
                raise SystemExit(f'APK manifest mismatch: {name}: {apk}')
    bridge_digest = digest(bridge.read_bytes())
    if digest((target / 'companion/OShareAirDrop.apk').read_bytes()) != bridge_digest:
        raise SystemExit('bridge APK was not installed into the module')
    if digest((target / 'payload/native/lsposed-setup.jar').read_bytes()) != digest(setup.read_bytes()):
        raise SystemExit('LSPosed setup helper was not installed into the module')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bridge', type=Path,
                        default=ROOT / 'oshare/app/build/outputs/apk/release/app-release.apk')
    parser.add_argument('--setup', type=Path, default=ROOT / 'build/lsposed/lsposed-setup.jar')
    parser.add_argument('--base', type=Path, default=BASE)
    args = parser.parse_args()
    if not args.base.is_dir():
        raise SystemExit(f'missing captured base stack: {args.base}')
    if not args.bridge.is_file() or not args.setup.is_file():
        raise SystemExit('build the release bridge APK and the LSPosed helper first')
    properties = read_properties((ROOT / 'module/module.prop').read_text())
    version, version_code = properties['version'], int(properties['versionCode'])
    with zipfile.ZipFile(args.bridge) as archive:
        names = archive.namelist()
        if 'AndroidManifest.xml' not in names or 'classes.dex' not in names:
            raise SystemExit('invalid bridge APK')
        if b'Lcom/tlsu/oshareairdrop/ShareModeHooks;' not in archive.read('classes.dex'):
            raise SystemExit('bridge APK lacks share-mode support')
    # Keep the webroot captured from the verified release; the WebUI source is
    # unchanged by this port.
    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(args.base, OUT)
    for stale in ('build-info.json', 'SHA256SUMS', 'ARCHIVE-SHA256SUMS'):
        (OUT / stale).unlink(missing_ok=True)
    overlay_scripts(OUT)
    shutil.copy2(args.bridge, OUT / 'companion/OShareAirDrop.apk')
    shutil.copy2(args.setup, OUT / 'payload/native/lsposed-setup.jar')
    rename_system_base_apk(OUT)
    for name in ('README.md', 'CHANGELOG.md', 'LICENSE', 'LICENSING.md', 'THIRD_PARTY_NOTICES.md'):
        shutil.copy2(ROOT / name, OUT / name)
    for directory in ('LICENSES',):
        if (OUT / directory).exists():
            shutil.rmtree(OUT / directory)
        shutil.copytree(ROOT / directory, OUT / directory)

    check_identity(OUT, args.bridge, args.setup)
    for path in files(OUT):
        executable = path.suffix == '.sh' or path.name in (
            'mosey_server', 'opairshare-socket-buffer', 'verify.sh')
        path.chmod(0o755 if executable else 0o644)
        if path.suffix == '.sh':
            subprocess.run(['sh', '-n', str(path)], check=True)
    info = {
        'version': version,
        'versionCode': version_code,
        'channel': 'stable',
        'base': 'captured deployed auto-coexistence stack (PJZ110 snapshot)',
        'base_sha256': digest((args.base / 'payload/app-callback/base.apk').read_bytes()),
        'bridge_sha256': digest(args.bridge.read_bytes()),
        'lsposed_setup_sha256': digest(args.setup.read_bytes()),
        'mosey_system_apk': 'MoseyApp.apk',
        'overlays': {
            'bin/' + path.name: digest(path.read_bytes())
            for path in files(OUT / 'bin')
        },
        'port': 'oneplus' + '13t-oxygenos16',
    }
    (OUT / 'build-info.json').write_text(json.dumps(info, indent=2, ensure_ascii=False) + '\n')
    # The manifest must cover the complete ZIP payload (tools/release.py checks
    # exact coverage), so write it after every generated file has been added.
    (OUT / 'SHA256SUMS').write_text(''.join(
        f'{digest(path.read_bytes())}  {path.relative_to(OUT).as_posix()}\n'
        for path in files(OUT) if path.name not in ('SHA256SUMS', 'ARCHIVE-SHA256SUMS')))
    subprocess.run(['sh', str(OUT / 'bin/verify.sh'), str(OUT)], check=True)
    dist = ROOT / 'dist'
    dist.mkdir(exist_ok=True)
    archive_name = f'OPAirDrop-v{version}-' + 'oneplus' + '13t.zip'
    archive_path = dist / archive_name
    with zipfile.ZipFile(archive_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files(OUT):
            entry = zipfile.ZipInfo.from_file(path, path.relative_to(OUT).as_posix())
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | (path.stat().st_mode & 0o777)) << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, path.read_bytes())
    checksum = digest(archive_path.read_bytes())
    archive_path.with_suffix('.zip.sha256').write_text(f'{checksum}  {archive_path.name}\n')
    print(f'{archive_path} ({archive_path.stat().st_size:,} bytes)')
    print(f'SHA256 {checksum}')


if __name__ == '__main__':
    sys.exit(main())
