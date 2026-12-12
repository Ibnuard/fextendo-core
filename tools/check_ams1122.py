"""Run host checks against the actual prepared 1.12.2 source, not a model port."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from build_ams112 import OLD, git, sha
from build_ams1122 import REVISION, HOC_REVISION, HOC_SETTINGS_BYTES, HOC_SETTINGS_SHA256
from check_ams112 import block


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--tree', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()
    tree, out = a.tree.resolve(), a.output.resolve()

    assert git(tree, 'rev-parse', 'HEAD').decode().strip() == REVISION
    actual = hashlib.sha256(git(tree, 'diff', '--binary', 'HEAD')).hexdigest()
    r = json.loads((out / 'build.json').read_text())
    assert r['revision'] == REVISION and r['atmosphere'] == '1.12.2' and not r['hardware_tested']
    assert r['hoc'] == '2.6.1' and r['hoc_revision'] == HOC_REVISION
    assert actual == r['patches']['atmosphere-1.12.2-hoc.patch']
    for name, digest in r['files'].items():
        assert sha(out / name) == digest
    for name, digest in r['patches'].items():
        assert sha(out / name) == digest

    # Verify HOC 2.6.1 CUST block integrity on the built loader.
    hoc_bytes = (out / 'loader-hoc.kip').read_bytes()
    at = r['hoc_settings_output_offset']
    assert hashlib.sha256(hoc_bytes[at:at + HOC_SETTINGS_BYTES]).hexdigest() == HOC_SETTINGS_SHA256

    svc = tree / 'libraries/libvapours/include/vapours/svc'
    loader = tree / 'stratosphere/loader/source/ldr_process_creation.cpp'
    page = tree / 'libraries/libmesosphere/source/kern_k_page_table_base.cpp'
    abi = OLD / 'source/src/experimental/low_window'
    assert sha(svc / 'svc_fextendo_memory.hpp') == sha(abi / 'fextendo_memory_abi.hpp')

    code = (OLD / 'source/tests/fextendo_auto.cpp').read_text()
    code = code.replace('../src/experimental/low_window/fextendo_memory_abi.hpp', str(svc / 'svc_fextendo_memory.hpp'))
    code = code.replace('../src/experimental/low_window/ldr_fextendo_memory.inc', str(loader.parent / 'ldr_fextendo_memory.inc'))
    code = code.replace('../src/experimental/low_window/forwarder_auto.inc', str(abi / 'forwarder_auto.inc'))
    code = code.replace('CreateProcessFlag_FextendoLowWindow', 'CreateProcessParameterFlag_FextendoLowWindow')
    code = code.replace('flags<0x4000', 'flags<0x40000').replace('16384 flag combinations', '262144 flag combinations')
    (out / 'auto-host.cpp').write_text(code)

    compiler = ['g++', '-std=c++17', '-O1', '-g', '-Wall', '-Wextra', '-Werror', '-fsanitize=undefined']
    subprocess.run([*compiler, str(out / 'auto-host.cpp'), '-o', str(out / 'auto-host')], check=True)
    results = []

    def execute(name):
        v = subprocess.run([str(out / name)], capture_output=True, text=True, check=True)
        assert 'runtime error:' not in v.stderr, v.stderr
        results.append(v.stdout.strip())

    execute('auto-host')

    text = loader.read_text()
    creation = block(text, 'Result CreateProcessAndLoadAutoLoadModules(')
    order = [creation.index(n) for n in ['GetCreateProcessParameter(', 'ApplyFextendoMemoryDescriptor(',
                                         'DecideAddressSpaceLayout(', 'svc::CreateProcess(']]
    assert order == sorted(order)
    switch = block(text, 'switch (out_param->flags & svc::CreateProcessParameterFlag_AddressSpaceMask)')
    optin = block(page.read_text(), 'if (ams::svc::fextendo::Requested(flags))')
    process = (tree / 'libraries/libmesosphere/source/svc/kern_svc_process.cpp').read_text()
    guard = block(process, 'if (ams::svc::fextendo::Requested(params.flags))')
    known = next(line.strip() for line in process.splitlines() if 'R_UNLESS((params.flags & ~ams::svc::CreateProcessParameterFlag_All)' in line)
    enum = block((svc / 'svc_types_common.hpp').read_text(), 'enum CreateProcessParameterFlag : u32') + ';'

    layout = '''#include <cassert>
#include <cstdint>
#include <cstdio>
using u32=uint32_t;using u64=uint64_t;
#include "ABI"
#include "MAP"
namespace ams::svc {
ENUM
int ResultInvalidCombination(){return 1;} int ResultInvalidAddress(){return 2;} int ResultInvalidEnumValue(){return 3;}
}
namespace svc=ams::svc;
#define AMS_UNREACHABLE_DEFAULT_CASE() default: assert(false)
#define R_UNLESS(c,r) do{if(!(c))return r;}while(0)
struct Param {u32 flags;u64 code_address=0;};
int validate(Param params) {
 KNOWN
 GUARD
 return 0;
}
u64 aslr(u32 flags) {
 Param p{flags};auto* out_param=&p;u64 aslr_start=0,aslr_size=0;
 SWITCH
 assert(aslr_size>0);return aslr_start;
}
int page(u32 flags, unsigned address_space_width,u64 code_address,u64& m_code_region_start,u64& m_alias_code_region_start) {
 OPTIN
 return 0;
}
int main(){
 assert(validate({0x40000067,0x100000000})==0);
 assert(validate({0x40020067,0x100000000})==0);
 assert(validate({0x40004067,0x100000000})==3);
 assert(validate({0x40000069,0x100000000})==1);
 assert(validate({0x40000067,0xfffff000})==2);
 assert(validate({0x40000065,0x100000000})==1);
 assert(aslr(0x65)==svc::AddressSmallMap32Start);
 assert(aslr(0x63)==svc::AddressSmallMap36Start);
 assert(aslr(0x67)==svc::AddressMap39Start);
 assert(aslr(0x69)==svc::AddressMap42Start);
 assert(aslr(0x40000067)==0x100000000);
 assert(aslr(0x40020067)==0x100000000);
 u64 code=99,alias=77;
 assert(page(0x67,39,0x100000000,code,alias)==0&&code==99&&alias==77);
 assert(page(0x69,42,0x100000000,code,alias)==0&&code==99&&alias==77);
 assert(page(0x40000067,42,0x100000000,code,alias)==1&&code==99&&alias==77);
 assert(page(0x40000067,39,0xfffff000,code,alias)==2&&code==99&&alias==77);
 assert(page(0x40002067,39,0x100000000,code,alias)==1);
 assert(page(0x400000e7,39,0x100000000,code,alias)==1);
 assert(page(0x40000067,39,0x100000000,code,alias)==0&&code==0x100000000&&alias==svc::AddressSmallMap32Start);
 assert(page(0x40020067,39,0x100000000,code,alias)==0&&code==0x100000000&&alias==svc::AddressSmallMap32Start);
 puts("PASS: 1.12.2 upstream 32/36/39/42 ASLR, opt-in native placement, ShadowStack compatibility, invalid flags/layout rejection, low-code rejection, unchanged unmarked layouts");
}
'''.replace('ABI', str(svc / 'svc_fextendo_memory.hpp')).replace('MAP', str(svc / 'svc_memory_map.hpp')).replace('ENUM', enum).replace('SWITCH', switch).replace('OPTIN', optin).replace('KNOWN', known).replace('GUARD', guard)

    (out / 'layout-host.cpp').write_text(layout)
    stub = out / 'host-include/vapours'
    stub.mkdir(parents=True, exist_ok=True)
    (stub / 'common.hpp').write_text('''#pragma once
#include <cstddef>
#include <cstdint>
constexpr std::size_t operator""_MB(unsigned long long n){return n*1024*1024;}
constexpr std::size_t operator""_GB(unsigned long long n){return n*1024*1024*1024;}
''')
    subprocess.run([*compiler, '-DATMOSPHERE_ARCH_ARM64', '-I' + str(stub.parent), str(out / 'layout-host.cpp'), '-o', str(out / 'layout-host')], check=True)
    execute('layout-host')

    evidence = out / 'host-validation.txt'
    evidence.write_text('\n'.join(results) + '\n')
    r['host_validation'] = dict(
        passed=True,
        evidence_sha256=sha(evidence),
        harnesses={n: sha(out / n) for n in ['auto-host.cpp', 'layout-host.cpp']},
        checker_sha256=sha(Path(__file__)),
    )
    (out / 'build.json').write_text(json.dumps(r, indent=2) + '\n')
    print('\n'.join(results))


if __name__ == '__main__':
    main()
