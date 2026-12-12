"""Import verified Atmosphere 1.12.2 kernel and Standard/HOC 2.6.1 loaders into the 1.4.0 catalog."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

from build_ams112 import ROOT, sha
from build_ams1122 import (
    REVISION, HOC_REVISION, LIBNX_REVISION,
    HOC_CUST_REV, HOC_KIP_VERSION, HOC_SETTINGS_BYTES, HOC_SETTINGS_SHA256,
)

OFFICIAL_PACKAGE3_SHA256 = '946bb5a85c35b1204dfeae230ad3415803e0848745bb41f8e0ccee4ff27a96f9'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('build', type=Path)
    p.add_argument('--package-audit', type=Path, required=True)
    p.add_argument('--libnx-license', type=Path)
    a = p.parse_args()
    out = a.build

    r = json.loads((out / 'build.json').read_text())
    audit = json.loads(a.package_audit.read_text())

    assert r['revision'] == REVISION and r['atmosphere'] == '1.12.2' and r['version'] == '1.4.0'
    assert r['libnx_revision'] == LIBNX_REVISION and r['title_id_allowlist'] is None
    assert r['abi'] == 'fxtmem-v1' and r['extension'] == 'fxtauto-v1' and not r['stock_hoc_symbols']
    assert r['hoc'] == '2.6.1' and r['hoc_revision'] == HOC_REVISION
    assert r['hoc_configuration'] == 'official-release-default'
    assert r['hoc_cust_rev'] == HOC_CUST_REV and r['hoc_kip_version'] == HOC_KIP_VERSION
    assert r['builder_sha256'] == sha(ROOT / 'tools/build_ams1122.py')
    assert r['host_validation']['passed'] and r['host_validation']['checker_sha256'] == sha(ROOT / 'tools/check_ams1122.py')
    assert sha(out / 'host-validation.txt') == r['host_validation']['evidence_sha256']

    for items in [r['files'], r['patches'], r['host_validation']['harnesses']]:
        for name, digest in items.items():
            assert sha(out / name) == digest

    d = (out / 'loader-hoc.kip').read_bytes()
    at = r['hoc_settings_output_offset']
    n = r['hoc_settings_bytes']
    assert n == HOC_SETTINGS_BYTES
    assert hashlib.sha256(d[at:at + n]).hexdigest() == r['hoc_settings_sha256'] == HOC_SETTINGS_SHA256

    assert audit['user_matches_official'] and audit['revision'] == REVISION[:8]
    assert audit['official_package3_sha256'] == audit['user_package3_sha256'] == OFFICIAL_PACKAGE3_SHA256

    catalog = ROOT / 'romfs/catalog.json'
    c = json.loads(catalog.read_text())
    assert c['min_app_version'] == '1.3.0'
    c['catalog_version'] = '1.4.0'

    # Remove any prior unpublished 1.12.2 draft entries while keeping all published bundles immutable.
    c['bundles'] = [b for b in c['bundles'] if b['atmosphere'] != '1.12.2']

    copies = {}
    for kind in ['stock', 'hoc']:
        b = dict(
            version='1.4.0',
            atmosphere='1.12.2',
            revision=REVISION[:8],
            hoc='2.6.1' if kind == 'hoc' else '',
            tested_hos=r['reference_hos'],
            hoc_configuration='official-release-default' if kind == 'hoc' else 'not-applicable',
        )
        if kind == 'stock':
            b['loader_kind'] = 'stock'
        for key, src, dst in [
            ('kernel', 'mesosphere.bin', 'mesosphere-1.12.2.bin'),
            ('loader', 'loader-' + kind + '.kip', 'loader-' + kind + '-1.12.2-auto-v1.4.0.kip'),
        ]:
            dest = ROOT / 'romfs/boot' / dst
            b[key] = dict(asset=dst, bytes=(out / src).stat().st_size, sha256=r['files'][src])
            copies[src] = dest
        c['bundles'].append(b)

    for src, dest in copies.items():
        shutil.copy2(out / src, dest)

    # Remove superseded unpublished v1.3.0 1.12.2 loader filenames if present.
    for old_name in ['loader-stock-1.12.2-auto-v1.3.0.kip', 'loader-hoc-1.12.2-auto-v1.3.0.kip']:
        old_path = ROOT / 'romfs/boot' / old_name
        if old_path.exists():
            old_path.unlink()

    catalog.write_text(json.dumps(c, indent=2) + '\n')

    dest = ROOT / 'provenance/ams-1.12.2'
    dest.mkdir(parents=True, exist_ok=True)
    for name in [
        'build.json', 'prepared.json', 'hoc-prepared.json',
        'atmosphere-1.12.2-standard.patch', 'atmosphere-1.12.2-hoc.patch',
        'host-validation.txt', 'auto-host.cpp', 'layout-host.cpp',
    ]:
        shutil.copy2(out / name, dest / name)
    if a.package_audit.resolve() != (dest / 'package3-audit.json').resolve():
        shutil.copy2(a.package_audit, dest / 'package3-audit.json')
    if a.libnx_license is not None and a.libnx_license.is_file():
        shutil.copy2(a.libnx_license, dest / 'LICENSE.libnx')
    elif (ROOT / 'provenance/ams-1.12.0/LICENSE.libnx').is_file():
        shutil.copy2(ROOT / 'provenance/ams-1.12.0/LICENSE.libnx', dest / 'LICENSE.libnx')

    print('Imported Atmosphere 1.12.2 Standard and HOC 2.6.1 into 1.4.0 catalog; prior bundles untouched.')


if __name__ == '__main__':
    main()
