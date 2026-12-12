"""Build isolated Atmosphere 1.12.2 FEXTendo Standard and optional HOC 2.6.1 payloads.

The kernel and loader stay on the upstream 1.12.2 commit (4e3f37038d9e82dde7054897213ab32b2ecf651f).
Only the versioned FEXTendo low-window memory ABI (fxtmem-v1 / fxtauto-v1) and
official Horizon-OC 2.6.1 (branch 2.6.0 commit d6463d0986dcf80c96b8a8fe4042f56071e63bc9)
sources are ported; all prior bundles remain untouched.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess

from build_ams112 import ROOT, OLD, git, replace, run, sha

REVISION = '4e3f37038d9e82dde7054897213ab32b2ecf651f'
HOC_REPOSITORY = 'https://github.com/Horizon-OC/Horizon-OC'
HOC_REVISION = 'd6463d0986dcf80c96b8a8fe4042f56071e63bc9'
LIBNX_REVISION = 'b156b4774fb2df7b93402169509266da7547fc4c'
HOC_CUST_REV = 7
HOC_KIP_VERSION = 261
HOC_SETTINGS_BYTES = 26824
HOC_SETTINGS_SHA256 = '0048228724e71d7bf5a8e64c30074f31bdba667b3eed9c4aaf60f9858aac7cef'
BUILD = Path('out/nintendo_nx_arm64_armv8a/release')


def prepare(tree):
    assert git(tree, 'rev-parse', 'HEAD').decode().strip() == REVISION
    assert not git(tree, 'status', '--porcelain').strip(), 'Use a clean 1.12.2 checkout'
    svc = tree / 'libraries/libvapours/include/vapours/svc'
    abi = OLD / 'source/src/experimental/low_window'
    shutil.copy2(abi / 'fextendo_memory_abi.hpp', svc / 'svc_fextendo_memory.hpp')
    header = svc / 'svc_types_common.hpp'
    replace(header, '#include <vapours/svc/svc_common.hpp>',
            '#include <vapours/svc/svc_common.hpp>\n#include <vapours/svc/svc_fextendo_memory.hpp>')
    replace(header, '        /* Mask of all flags. */\n        CreateProcessParameterFlag_All',
            '        /* Private FEXTendo ABI; never an NPDM flag. */\n'
            '        CreateProcessParameterFlag_FextendoLowWindow = fextendo::RequestFlag,\n\n'
            '        /* Mask of all flags. */\n        CreateProcessParameterFlag_All')
    replace(header, '                                CreateProcessParameterFlag_EnableShadowStack,',
            '                                CreateProcessParameterFlag_EnableShadowStack |\n'
            '                                CreateProcessParameterFlag_FextendoLowWindow,')
    replace(header, '    /* Debug types. */', '''    static_assert(CreateProcessParameterFlag_64Bit == 1);
    static_assert(CreateProcessParameterFlag_AddressSpaceMask == 0x0e);
    static_assert(CreateProcessParameterFlag_AddressSpace32BitNoReserved == 4);
    static_assert(CreateProcessParameterFlag_AddressSpace64Bit39 == 6);
    static_assert(CreateProcessParameterFlag_AddressSpace64Bit42 == 8);
    static_assert(CreateProcessParameterFlag_IsApplication == 0x40);
    static_assert(CreateProcessParameterFlag_PoolPartitionMask == 0x780);
    static_assert(CreateProcessParameterFlag_PoolPartitionApplication == 0);
    static_assert(CreateProcessParameterFlag_EnableAddressSanitizer == 0x2000);
    static_assert(CreateProcessParameterFlag_EnableShadowStack == 0x20000);
    static_assert((CreateProcessParameterFlag_All & ~CreateProcessParameterFlag_FextendoLowWindow) == 0x23fff);

    /* Debug types. */''')
    kernel = tree / 'libraries/libmesosphere/source/svc/kern_svc_process.cpp'
    replace(kernel, '            /* Validate that 64-bit process is okay. */', '''            /* Enforce the descriptor contract independently of the loader. */
            if (ams::svc::fextendo::Requested(params.flags)) {
                R_UNLESS(ams::svc::fextendo::CompatibleFlags(params.flags), svc::ResultInvalidCombination());
                R_UNLESS(params.code_address >= ams::svc::fextendo::NativeStart, svc::ResultInvalidAddress());
            }

            /* Validate that 64-bit process is okay. */''')
    page = tree / 'libraries/libmesosphere/source/kern_k_page_table_base.cpp'
    replace(page, '            process_code_start                    = util::AlignDown(GetInteger(code_address), RegionAlignment);', '''            if (ams::svc::fextendo::Requested(flags)) {
                R_UNLESS(address_space_width == 39 && ams::svc::fextendo::CompatibleFlags(flags), svc::ResultInvalidCombination());
                R_UNLESS(code_address >= ams::svc::fextendo::NativeStart, svc::ResultInvalidAddress());
                m_code_region_start       = ams::svc::fextendo::NativeStart;
                m_alias_code_region_start = ams::svc::AddressSmallMap32Start;
            }

            process_code_start                    = util::AlignDown(GetInteger(code_address), RegionAlignment);''')
    loader = tree / 'stratosphere/loader/source'
    (loader / 'ldr_fextendo_memory.inc').write_text((abi / 'ldr_fextendo_memory.inc').read_text().replace(
        'CreateProcessFlag_FextendoLowWindow', 'CreateProcessParameterFlag_FextendoLowWindow'))
    path = loader / 'ldr_process_creation.cpp'
    replace(path, '        /* Convenience defines. */',
            '        #include "ldr_fextendo_memory.inc"\n\n        /* Convenience defines. */')
    replace(path, '            R_TRY(GetCreateProcessParameter(std::addressof(param), meta, flags, resource_limit));',
            '            R_TRY(GetCreateProcessParameter(std::addressof(param), meta, flags, resource_limit));\n'
            '            R_TRY(ApplyFextendoMemoryDescriptor(std::addressof(param)));')
    replace(path, '                        aslr_size  = svc::AddressMap39Size;\n                        break;',
            '                        aslr_size  = svc::AddressMap39Size;\n'
            '                        if (svc::fextendo::Requested(out_param->flags)) {\n'
            '                            aslr_start = svc::fextendo::NativeStart;\n'
            '                            aslr_size  = svc::AddressMap39End - aslr_start;\n'
            '                        }\n                        break;')


def add_hoc(tree, hoc_tree):
    assert git(hoc_tree, 'rev-parse', 'HEAD').decode().strip() == HOC_REVISION
    assert not git(hoc_tree, 'status', '--porcelain').strip(), 'Use a clean Horizon-OC 2.6.1 checkout'
    oc_src = hoc_tree / 'Source/Atmosphere/stratosphere/loader/source/oc'
    oc_dst = tree / 'stratosphere/loader/source/oc'
    if oc_dst.exists():
        shutil.rmtree(oc_dst)
    shutil.copytree(oc_src, oc_dst)

    # Add PCV MMIO register mapping capability to loader.json without overwriting upstream file.
    loader_json = tree / 'stratosphere/loader/loader.json'
    replace(loader_json,
            '                "svcCallSecureMonitor"               : "0x7F"\n'
            '            }\n'
            '        }\n'
            '    ]\n'
            '}',
            '                "svcCallSecureMonitor"               : "0x7F"\n'
            '            }\n'
            '        }, {\n'
            '\t\t\t"type":\t"map",\n'
            '\t\t\t"value":\t{\n'
            '\t\t\t\t"address":\t"0x7000F000",\n'
            '\t\t\t\t"is_ro":\tfalse,\n'
            '\t\t\t\t"size":\t"0x00001000",\n'
            '\t\t\t\t"is_io":\ttrue\n'
            '\t\t\t}\n'
            '        }\n'
            '    ]\n'
            '}')

    # Port only the HOC 2.6.1 PCV/PTM hooks, arena reservation, and cave patching onto upstream 1.12.2 loader.
    path = tree / 'stratosphere/loader/source/ldr_process_creation.cpp'
    replace(path, '#include "ldr_ro_manager.hpp"',
            '#include "ldr_ro_manager.hpp"\n#include "oc/oc_loader.hpp"')
    replace(path, '        NsoHeader g_nso_headers[Nso_Count];',
            '        NsoHeader g_nso_headers[Nso_Count];\n\n'
            '        /* Pcv/Ptm check cache */\n'
            '        bool g_is_pcv;\n'
            '        bool g_is_ptm;')
    replace(path, '            /* If we have data to validate, validate it. */',
            '            /* Check if NCA is PCV or PTM */\n'
            '            g_is_pcv = meta->aci->program_id == ncm::SystemProgramId::Pcv;\n'
            '            g_is_ptm = meta->aci->program_id == ncm::SystemProgramId::Ptm;\n\n'
            '            /* If we have data to validate, validate it. */')
    replace(path, '                out->nso_size[i] += static_cast<size_t>(ctx.headers[i].bss_size);',
            '                out->nso_size[i] += static_cast<size_t>(ctx.headers[i].bss_size);\n\n'
            '                /* Reserve hook arena memory past pcv\'s bss. */\n'
            '                if (g_is_pcv && i == ctx.main_nso_idx) {\n'
            '                    out->nso_size[i] = util::AlignUp(out->nso_size[i], os::MemoryPageSize) + hoc::pcv::PcvDataArenaSize;\n'
            '                }')
    replace(path, '            const bool is_zbic = (nso_header->flags & NsoHeader::Flag_UseZbicCompression) != 0;',
            '            const bool is_zbic = (nso_header->flags & NsoHeader::Flag_UseZbicCompression) != 0;\n\n'
            '            const size_t module_size = static_cast<size_t>(nso_header->rw_dst_offset) + util::AlignUp(nso_header->rw_size + nso_header->bss_size, os::MemoryPageSize);\n'
            '            const size_t arena_size  = (nso_size > module_size) ? (nso_size - module_size) : 0;')
    replace(path, '                LocateAndApplyIpsPatchesToModule(nso_header->module_id, map_address, nso_size);',
            '                LocateAndApplyIpsPatchesToModule(nso_header->module_id, map_address, nso_size);\n\n'
            '                /* Apply PCV and PTM patches */\n'
            '                if (g_is_pcv) {\n'
            '                    const size_t text_end  = static_cast<size_t>(nso_header->text_size);\n'
            '                    const size_t rx_end    = util::AlignUp(text_end, os::MemoryPageSize);\n'
            '                    const size_t ro_start  = static_cast<size_t>(nso_header->ro_dst_offset);\n'
            '                    const size_t cave_end  = (rx_end < ro_start) ? rx_end : ro_start;\n'
            '                    const uintptr_t cave   = map_address + text_end;\n'
            '                    const size_t cave_size = (cave_end > text_end) ? (cave_end - text_end) : 0;\n\n'
            '                    /* module_size is used rather than nso_size to exclude the extra data section. */\n'
            '                    hoc::pcv::Patch(map_address, module_size, cave, cave_size, nso_address, arena_size ? (map_address + module_size) : 0);\n'
            '                }\n\n'
            '                if (g_is_ptm) {\n'
            '                    hoc::ptm::Patch(map_address, nso_size);\n'
            '                }')
    replace(path, '            const size_t rw_size   = util::AlignUp(nso_header->rw_size + nso_header->bss_size, os::MemoryPageSize);',
            '            const size_t rw_size   = util::AlignUp(nso_header->rw_size + nso_header->bss_size, os::MemoryPageSize) + arena_size;')


def artifact(tree, target, name):
    path = tree / target / BUILD / name
    assert path.is_file(), f'Missing build artifact: {path}'
    return path


def toolchain_info():
    gcc = subprocess.check_output(['/opt/devkitpro/devkitA64/bin/aarch64-none-elf-gcc', '--version'], text=True).splitlines()[0]
    info = {'aarch64_none_elf_gcc': gcc}
    dkp = subprocess.run(['dkp-pacman', '-Q', 'devkitA64', 'libnx', 'switch-curl', 'switch-zlib'],
                         capture_output=True, text=True)
    if dkp.returncode == 0:
        info['dkp_packages'] = dkp.stdout.strip().splitlines()
    return info


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ['tree', 'hoc-tree', 'output', 'libnx', 'hactool']:
        p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--hoc-ref', type=Path, help='Optional official HOC 2.6.1 hoc.kip to cross-check CUST block bytes')
    p.add_argument('--jobs', type=int, default=4)
    p.add_argument('--resume-prepared', action='store_true')
    a = p.parse_args()

    tree = a.tree.resolve()
    hoc_tree = a.hoc_tree.resolve()
    out = a.output.resolve()
    nx = a.libnx.resolve()

    assert git(nx, 'rev-parse', 'HEAD').decode().strip() == LIBNX_REVISION
    assert not git(nx, 'status', '--porcelain').strip(), 'libnx source must be unmodified'
    assert (nx / 'nx/lib/libnx.a').is_file(), 'Build the pinned libnx first'
    out.mkdir(parents=True, exist_ok=True)

    stamp = out / 'prepared.json'
    if not stamp.exists():
        prepare(tree)
        run('git', '-C', tree, 'add', '-N', '.')
        patch = git(tree, 'diff', '--binary', 'HEAD')
        (out / 'atmosphere-1.12.2-standard.patch').write_bytes(patch)
        paths = git(tree, 'diff', '--name-only', 'HEAD').decode().splitlines()
        stamp.write_text(json.dumps(dict(
            revision=REVISION,
            builder_sha256=sha(Path(__file__)),
            patch_sha256=hashlib.sha256(patch).hexdigest(),
            files={n: sha(tree / n) for n in paths},
        ), indent=2) + '\n')

    prepared = json.loads(stamp.read_text())
    assert prepared['builder_sha256'] == sha(Path(__file__)) or a.resume_prepared, 'Builder changed; use a fresh checkout or --resume-prepared'
    assert git(tree, 'rev-parse', 'HEAD').decode().strip() == REVISION

    hoc_stamp = out / 'hoc-prepared.json'
    expected_patch_sha = json.loads(hoc_stamp.read_text())['patch_sha256'] if hoc_stamp.exists() else prepared['patch_sha256']
    assert hashlib.sha256(git(tree, 'diff', '--binary', 'HEAD')).hexdigest() == expected_patch_sha

    env = dict(os.environ,
               DEVKITPRO='/opt/devkitpro',
               DEVKITA64='/opt/devkitpro/devkitA64',
               DEVKITARM='/opt/devkitpro/devkitARM',
               LIBNX=str(nx / 'nx'),
               TMPDIR=str(out), TMP=str(out), TEMP=str(out))
    env['PATH'] = '/opt/devkitpro/devkitA64/bin:/opt/devkitpro/tools/bin:' + env.get('PATH', '')
    env['CPLUS_INCLUDE_PATH'] = env['C_INCLUDE_PATH'] = str(nx / 'nx/external/bsd/include')

    def build(target, log_name):
        print('Building ' + log_name, flush=True)
        with (out / (log_name + '.log')).open('w') as log:
            run('make', '-s', '-C', tree / target, '-j' + str(a.jobs),
                env=env, stdout=log, stderr=subprocess.STDOUT)

    if not hoc_stamp.exists():
        build('mesosphere', 'kernel')
        shutil.copy2(artifact(tree, 'mesosphere', 'mesosphere.bin'), out / 'mesosphere.bin')
        kernel_elf_sha = sha(artifact(tree, 'mesosphere/kernel', 'kernel.elf'))

        build('stratosphere/loader', 'loader-standard')
        kip = artifact(tree, 'stratosphere/loader', 'loader.kip')
        stock_elf_sha = sha(kip.with_suffix('.elf'))
        symbols = subprocess.check_output(['/opt/devkitpro/devkitA64/bin/aarch64-none-elf-nm', '-C',
                                           str(kip.with_suffix('.elf'))]).decode()
        assert 'ams::ldr::hoc::' not in symbols, 'Standard loader must not contain HOC symbols'
        assert not git(tree, 'diff', '--', 'stratosphere/loader/loader.json').strip()
        shutil.copy2(kip, out / 'loader-stock.kip')

        add_hoc(tree, hoc_tree)
        run('git', '-C', tree, 'add', '-N', '.')
        patch = git(tree, 'diff', '--binary', 'HEAD')
        (out / 'atmosphere-1.12.2-hoc.patch').write_bytes(patch)
        paths = git(tree, 'diff', '--name-only', 'HEAD').decode().splitlines()
        hoc_stamp.write_text(json.dumps(dict(
            revision=REVISION,
            hoc_revision=HOC_REVISION,
            patch_sha256=hashlib.sha256(patch).hexdigest(),
            kernel_elf_sha256=kernel_elf_sha,
            loader_stock_elf_sha256=stock_elf_sha,
            files={n: sha(tree / n) for n in paths},
        ), indent=2) + '\n')

    hoc_prepared = json.loads(hoc_stamp.read_text())
    build('stratosphere/loader', 'loader-hoc')
    hoc_kip_comp = artifact(tree, 'stratosphere/loader', 'loader.kip')
    hoc_elf_sha = sha(hoc_kip_comp.with_suffix('.elf'))
    run(a.hactool, '-t', 'kip1', '--uncompressed=' + str(out / 'loader-hoc.kip'),
        hoc_kip_comp, stdout=subprocess.DEVNULL)

    data = (out / 'loader-hoc.kip').read_bytes()
    assert data[:4] == b'KIP1' and not (data[31] & 7), 'HOC loader must be uncompressed KIP1'
    at = data.index(b'CUST', 256)
    assert data.find(b'CUST', at + 4) == -1, 'Multiple CUST markers found'
    cust_rev, kip_ver = struct.unpack_from('<II', data, at + 4)
    assert cust_rev == HOC_CUST_REV and kip_ver == HOC_KIP_VERSION, (cust_rev, kip_ver)
    settings = data[at:at + HOC_SETTINGS_BYTES]
    settings_sha = hashlib.sha256(settings).hexdigest()
    assert settings_sha == HOC_SETTINGS_SHA256, f'CUST block mismatch: {settings_sha} != {HOC_SETTINGS_SHA256}'

    hoc_ref_sha = None
    if a.hoc_ref is not None:
        ref = a.hoc_ref.read_bytes()
        ref_at = ref.index(b'CUST', 256)
        assert ref.find(b'CUST', ref_at + 4) == -1
        assert settings == ref[ref_at:ref_at + HOC_SETTINGS_BYTES], 'Built CUST block differs from official HOC 2.6.1 hoc.kip'
        hoc_ref_sha = hashlib.sha256(ref).hexdigest()

    for name in ['loader-stock.kip', 'loader-hoc.kip']:
        d = (out / name).read_bytes()
        assert d[:4] == b'KIP1' and int.from_bytes(d[16:24], 'little') == 0x0100000000000001

    receipt = dict(
        version='1.4.0',
        atmosphere='1.12.2',
        atmosphere_repository='https://github.com/Atmosphere-NX/Atmosphere',
        revision=REVISION,
        abi='fxtmem-v1',
        extension='fxtauto-v1',
        reference_hos='23.5.0',
        hoc='2.6.1',
        hoc_repository=HOC_REPOSITORY,
        hoc_revision=HOC_REVISION,
        hoc_port=True,
        hoc_configuration='official-release-default',
        hoc_cust_rev=cust_rev,
        hoc_kip_version=kip_ver,
        hoc_settings_bytes=HOC_SETTINGS_BYTES,
        hoc_settings_output_offset=at,
        hoc_settings_sha256=settings_sha,
        hoc_official_kip_sha256=hoc_ref_sha,
        hardware_tested=False,
        title_id_allowlist=None,
        stock_hoc_symbols=False,
        builder_sha256=sha(Path(__file__)),
        libnx_revision=LIBNX_REVISION,
        libnx_archive_sha256=sha(nx / 'nx/lib/libnx.a'),
        toolchain=toolchain_info(),
        build_commands={
            'mesosphere': 'make -s -C mesosphere -j4',
            'loader_standard': 'make -s -C stratosphere/loader -j4',
            'loader_hoc': 'make -s -C stratosphere/loader -j4 && hactool -t kip1 --uncompressed=loader-hoc.kip out/nintendo_nx_arm64_armv8a/release/loader.kip',
        },
        files={n: sha(out / n) for n in ['mesosphere.bin', 'loader-stock.kip', 'loader-hoc.kip']},
        elfs={
            'kernel': hoc_prepared['kernel_elf_sha256'],
            'loader_stock': hoc_prepared['loader_stock_elf_sha256'],
            'loader_hoc': hoc_elf_sha,
        },
        patches={n: sha(out / n) for n in ['atmosphere-1.12.2-standard.patch', 'atmosphere-1.12.2-hoc.patch']},
    )
    (out / 'build.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print('Built 1.12.2 kernel and both loaders; official HOC 2.6.1 CUST defaults byte-identical.', flush=True)


if __name__ == '__main__':
    main()
