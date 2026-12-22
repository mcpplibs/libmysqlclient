#!/usr/bin/env python3
"""Build tooling for mcpplibs/libmysqlclient.

The package is the MySQL 8.4.6 client, built by mcpp from source. The input is
the client tree extracted from MySQL (pinned below by sha256); its own CMake
decides what is compiled and with which macros. Four subcommands:

  fetch      download the input, check it against the pinned sha256, unpack it
  configure  on one platform: run the input's CMake, build and install it, and
             record the sources, the macros, `my_config.h` and the headers
  assemble   merge the platforms into a source tree with an `mcpp.toml`
  pack       write the release archive from that tree

Python 3 standard library only; run with `python3 -I`.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import urllib.request

VERSION = "8.4.6"
# The tree wellwei extracted from MySQL, byte for byte, as a release asset of this
# repository (mirrored at gitcode.com/mcpp-res/libmysqlclient, same tag).
INPUT_URL = (f"https://github.com/mcpplibs/libmysqlclient/releases/download/input-{VERSION}/"
             f"libmysqlclient-{VERSION}.tar.gz")
INPUT_SHA256 = "536300b0a5f5bbc6a28877dda1fa4e54ae646ad88d9a611fef22c0e39549bc84"
TOP = f"libmysqlclient-{VERSION}"

PLATFORMS = {
    "linux-x86_64": "linux",
    "linux-aarch64": "linux",
    "macos-arm64": "macos",
    "macos-x86_64": "macos",
    "windows-x86_64": "windows",
}
# The C++ standard upstream's CMake sets (CMAKE_CXX_STANDARD 20, extensions on).
# The standard is graph-wide in mcpp and follows the consumer, so the package
# pins its own sources to this one (see the README).
STANDARD = "gnu++20"
STANDARD_VALUE = "202002L"
# The parts of the input's mysql/ directory the client is compiled from; zlib and
# zstd come from the index instead of extra/.
MYSQL_DIRS = ("include", "libs", "libmysql", "mysys", "sql", "sql-common", "strings", "vio")
SYSTEM_LIBRARIES = {
    "linux": ["resolv", "dl", "pthread"],
    "macos": ["resolv"],
    # shell32: mysys/my_conio.cc calls CommandLineToArgvW. A source package links
    # every object, so the reference is there whether or not a program uses it.
    "windows": ["dnsapi", "secur32", "ws2_32", "crypt32", "bcrypt", "shlwapi", "shell32"],
}
DEPENDENCIES = {"openssl": "3.5.9", "zlib": "1.3.2", "zstd": "1.5.7"}

# Source patches, each an exact text that must occur once: (file, before, after).
PATCHES = [
    # std::malloc and friends are used without <cstdlib>; libc++ does not bring
    # it in through the other headers.
    ("mysql/mysys/my_malloc.cc", "#include <stdlib.h>\n", "#include <stdlib.h>\n#include <cstdlib>\n"),
]


def die(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def run(cmd, cwd=None):
    print("+", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=cwd)
    if r.returncode:
        die(f"command failed ({r.returncode}): {' '.join(cmd)}")


def read(path):
    with open(path, "rb") as f:
        return f.read().replace(b"\r\n", b"\n")


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))


def replace_once(path, before, after):
    text = read(path).decode("utf-8")
    if text.count(before) != 1:
        die(f"patch anchor not found exactly once in {path}: {before!r} ({text.count(before)})")
    write(path, text.replace(before, after))


def files_under(root):
    out = []
    for d, dirs, files in os.walk(root):
        dirs.sort()
        out += [os.path.relpath(os.path.join(d, f), root).replace(os.sep, "/") for f in files]
    return sorted(out)


# ----------------------------------------------------------------------- fetch
def cmd_fetch(a):
    os.makedirs(a.dest, exist_ok=True)
    tgz = os.path.join(a.dest, TOP + ".tar.gz")
    if not os.path.exists(tgz):
        print(f"fetch {INPUT_URL}")
        with urllib.request.urlopen(INPUT_URL) as r, open(tgz, "wb") as f:
            shutil.copyfileobj(r, f)
    with open(tgz, "rb") as f:
        got = hashlib.sha256(f.read()).hexdigest()
    if got != INPUT_SHA256:
        die(f"sha256 mismatch for {tgz}: expected {INPUT_SHA256}, downloaded {got}")
    tree = os.path.join(a.dest, TOP)
    if not os.path.isdir(tree):
        with tarfile.open(tgz) as t:
            t.extractall(a.dest, filter="data") if sys.version_info >= (3, 12) else t.extractall(a.dest)
    print(tree)


# ------------------------------------------------------------------- configure
def words(command, windows):
    if not windows:
        return shlex.split(command)
    # Windows command lines keep backslashes; only quotes and \" matter.
    tokens = re.findall(r'(?:\\"|"(?:\\.|[^"\\])*"|[^\s"])+', command)
    return [t.replace('\\"', "\x00").replace('"', "").replace("\x00", '"') for t in tokens]


def compile_flags(entry, windows):
    """The macros and target options CMake gives one translation unit."""
    argv = entry.get("arguments") or words(entry["command"], windows)
    flags = []
    for i, w in enumerate(argv):
        if w in ("-D", "/D"):
            flags.append("-D" + argv[i + 1])
        elif w.startswith(("-D", "/D")) and len(w) > 2 and not (w.startswith("/D") and os.path.isfile(w)):
            flags.append("-D" + w[2:])
        elif w.startswith("-march="):
            flags.append(w)
    return list(dict.fromkeys(flags))


def cmd_configure(a):
    windows = a.platform.startswith("windows")
    work = os.path.abspath(a.work)
    out = os.path.abspath(a.out)
    for d in (work, out):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
    src = os.path.join(work, "src")
    shutil.copytree(a.src, src)
    if windows:
        # MSVC has no P_tmpdir.
        replace_once(os.path.join(src, "mysql/CMakeLists.txt"),
                     "set(DEFAULT_TMPDIR P_tmpdir)", 'set(DEFAULT_TMPDIR [=[""]=])')
    build = os.path.join(work, "build")
    options = ["-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
               "-DOPENSSL_USE_STATIC_LIBS=ON"]
    if windows:
        options += ["-G", "Ninja"]
    if a.platform.startswith("macos"):
        options.append("-DCMAKE_OSX_DEPLOYMENT_TARGET=14.0")
    if a.openssl_root:
        options.append("-DOPENSSL_ROOT_DIR=" + a.openssl_root)
    run(["cmake", "-S", src, "-B", build, *options])
    run(["cmake", "--build", build, "--config", "Release", "--target", "mysqlclient",
         "--parallel", str(os.cpu_count() or 4)])
    install = os.path.join(out, "install")
    run(["cmake", "--install", build, "--config", "Release", "--prefix", install])

    with open(os.path.join(build, "compile_commands.json")) as f:
        entries = json.load(f)
    sources = {}
    root = os.path.realpath(src)
    for entry in entries:
        rel = os.path.relpath(os.path.realpath(entry["file"]), root).replace(os.sep, "/")
        if rel.startswith("mysql/extra/"):
            continue
        if not rel.startswith("mysql/") or rel.startswith(".."):
            die(f"a source outside mysql/: {entry['file']}")
        sources[rel] = compile_flags(entry, windows)
    write(os.path.join(out, "my_config.h"), read(os.path.join(build, "mysql", "my_config.h")))
    with open(os.path.join(out, "variant.json"), "w") as f:
        json.dump({"platform": a.platform, "sources": sources}, f, indent=1, sort_keys=True)
    print(f"{a.platform}: {len(sources)} sources")


# -------------------------------------------------------------------- assemble
CONFIG_DISPATCH = """\
/* mcpplibs/libmysqlclient: the my_config.h MySQL's CMake wrote for this platform. */
#ifndef MCPP_LIBMYSQLCLIENT_CONFIG_H
# define MCPP_LIBMYSQLCLIENT_CONFIG_H
# if defined(__linux__)
#  include <features.h>
#  if !defined(__GLIBC__)
#   error "wellwei.libmysqlclient needs glibc. On Linux aarch64 mcpp's default gcc targets musl: use an llvm toolchain."
#  endif
# endif
# if defined(_WIN32)
#  include "windows-x86_64/my_config.h"
# elif defined(__APPLE__) && defined(__aarch64__)
#  include "macos-arm64/my_config.h"
# elif defined(__APPLE__)
#  include "macos-x86_64/my_config.h"
# elif defined(__x86_64__)
#  include "linux-x86_64/my_config.h"
# else
#  include "linux-aarch64/my_config.h"
# endif
#endif
"""

STANDARD_GUARD = """\
// The package's C++ sources are compiled as upstream compiles them, by a per-file
// `-std=` in mcpp.toml. This file matches the same pattern: if mcpp ever stops
// honouring it, the build fails here instead of producing a library that was
// compiled at the consumer's standard.
#if defined(_MSC_VER) && !defined(__clang__)
// cl.exe takes no `-std=`.
#elif __cplusplus != %s
#error "mcpplibs/libmysqlclient: the per-file -std=%s did not take effect"
#endif
namespace mcpp_libmysqlclient { int standard_guard = 0; }
""" % (STANDARD_VALUE, STANDARD)


def toml_list(items):
    return "[\n" + "".join(f"  {json.dumps(i)},\n" for i in items) + "]"


def globs_for(files, sources):
    """`dir/*.cc` where every source of a directory is in `files`, else the files."""
    wanted, out = set(files), []
    for d in sorted({f.rsplit("/", 1)[0] for f in files}):
        members = [f for f in sources if f.rsplit("/", 1)[0] == d]
        if all(f in wanted for f in members):
            out.append(f"{d}/*.cc")
        else:
            out += sorted(f for f in members if f in wanted)
    return out


def per_os(variants):
    """The sources and flags of each operating system, and what one of its
    architectures adds. An operating system's architectures must compile the same
    files; a flag only one of them has must be on all of its files (MySQL's CMake
    adds `-march=armv8-a+crc` to the whole build on linux aarch64)."""
    names = {}
    for name, os_name in PLATFORMS.items():
        names.setdefault(os_name, []).append(name)
    by_os, arch_flags = {}, {}
    for os_name, platforms in names.items():
        first = variants[platforms[0]]["sources"]
        for name in platforms[1:]:
            differ = set(first) ^ set(variants[name]["sources"])
            if differ:
                die(f"{os_name}: its architectures compile different sources: {sorted(differ)[:20]}")
        by_os[os_name] = {f: [x for x in flags if all(x in variants[n]["sources"][f] for n in platforms)]
                          for f, flags in first.items()}
        for name in platforms:
            sources = variants[name]["sources"]
            own = [{x for x in sources[f] if x not in by_os[os_name][f]} for f in sources]
            added = set.union(*own)
            if not added:
                continue
            if any(extra != added for extra in own):
                die(f"{name}: flags of this architecture alone are not on all of its files: {sorted(added)}")
            arch = name.split("-", 1)[1].replace("arm64", "aarch64")
            arch_flags.setdefault(os_name, {})[arch] = sorted(added)
    return by_os, arch_flags


def make_manifest(variants):
    by_os, arch_flags = per_os(variants)
    common_files = set.intersection(*(set(s) for s in by_os.values()))
    everything = [f for s in by_os.values() for f in s.values()]
    common_flags = [f for f in everything[0] if all(f in other for other in everything)]
    lines = [
        "[package]",
        'namespace   = "wellwei"',
        'name        = "libmysqlclient"',
        f'version     = "{VERSION}"',
        'description = "MySQL C API client library and C++23 module (static)"',
        'license     = "GPL-2.0-only"',
        'repo        = "https://github.com/mcpplibs/libmysqlclient"',
        'mcpp        = ">=2026.9.17.1"',
        "",
        "[language]",
        "import_std = false",
        "",
        "[targets.mysqlclient]",
        'kind = "lib"',
        "",
        "[build]",
        "# Only include/ reaches a consumer: the headers MySQL's own install step writes.",
        'include_dirs = ["config", "mysql/include", "mysql", "mysql/libs", "include"]',
        'private_include_dirs = ["config", "mysql/include", "mysql", "mysql/libs"]',
        "cxxflags = " + toml_list(common_flags),
        "sources = " + toml_list(["src/libmysqlclient.cppm", "src/mcpp_std_guard.cc"] + sorted(common_files)),
        f'flags = [ {{ glob = "**/*.cc", cxxflags = ["-std={STANDARD}"] }} ]',
        "",
        "# MySQL builds itself optimized whatever the program that uses it is built",
        "# with. `default-features = false` follows the consumer's profile instead.",
        "[features]",
        'default   = ["optimized"]',
        'optimized = { flags = [ { glob = "**/*.cc", cxxflags = ["-O3"] } ] }',
        "",
        "[dependencies.compat]",
    ]
    lines += [f'{k} = "{v}"' for k, v in DEPENDENCIES.items()]
    lines.append("")
    for os_name, sources in by_os.items():
        own = sorted(set(sources) - common_files)
        # Files that need macros or target options beyond the common ones.
        groups = {}
        for f, flags in sorted(sources.items()):
            extra = tuple(x for x in flags if x not in common_flags)
            if extra:
                groups.setdefault(extra, []).append(f)
        if own or groups:
            lines.append(f"[target.'cfg({os_name})'.build]")
            if own:
                lines.append("sources = " + toml_list(own))
            if groups:
                entries = [f"  {{ glob = {json.dumps(g)}, cxxflags = {json.dumps(list(extra))} }},"
                           for extra, fs in groups.items() for g in globs_for(fs, sources)]
                lines.append("flags = [\n" + "\n".join(entries) + "\n]")
            lines.append("")
        for arch, flags in arch_flags.get(os_name, {}).items():
            lines.append(f"[target.'cfg(all({os_name}, arch = \"{arch}\"))'.build]")
            # Not on the module interface: clang refuses to import a module built
            # with a target feature that the importing unit does not have.
            lines.append(f'flags = [ {{ glob = "**/*.cc", cxxflags = {json.dumps(flags)} }} ]')
            lines.append("")
        lines.append(f"[target.'cfg({os_name})'.runtime]")
        lines.append("libraries = " + json.dumps(SYSTEM_LIBRARIES[os_name]))
        lines.append("")
    lines += ["[[runtime.deploy]]", 'from = "mysql/LICENSE"', 'to   = "licenses/libmysqlclient"', ""]
    return "\n".join(lines)


NOTICE = f"""\
# mcpplibs/libmysqlclient {VERSION}

The MySQL {VERSION} client library (GPL-2.0-only with the Universal FOSS Exception,
see mysql/LICENSE) packaged as an mcpp source library by
https://github.com/mcpplibs/libmysqlclient from the client tree
{INPUT_URL}
(sha256 {INPUT_SHA256}).

* `mcpp.toml` describes the build to mcpp; zlib, zstd and OpenSSL come from the index.
* `config/<platform>/my_config.h` and `include/` are what MySQL's own CMake wrote.
* `src/libmysqlclient.cppm` names the module `wellwei.libmysqlclient`.
* `mysql/mysys/my_malloc.cc` includes <cstdlib>.
"""


def patch_module(path):
    text = read(path).decode("utf-8")
    for before, after in (("export module compat.libmysqlclient;", "export module wellwei.libmysqlclient;"),
                          ("namespace compat::libmysqlclient::", "namespace wellwei::libmysqlclient::")):
        if before not in text:
            die(f"module source has no {before!r}")
        text = text.replace(before, after)
    # These waitid constants come from Darwin headers only.
    for name in ("P_ALL", "P_PGID", "P_PID"):
        text = text.replace(f"using ::{name};\n", "")
    write(path, text)


def cmd_assemble(a):
    variants = {}
    for name in PLATFORMS:
        with open(os.path.join(a.variants, name, "variant.json")) as f:
            variants[name] = json.load(f)
    out = os.path.abspath(a.out)
    shutil.rmtree(out, ignore_errors=True)
    for d in MYSQL_DIRS:
        shutil.copytree(os.path.join(a.src, "mysql", d), os.path.join(out, "mysql", d))
    shutil.copy(os.path.join(a.src, "mysql", "LICENSE"), os.path.join(out, "mysql", "LICENSE"))
    write(os.path.join(out, "src/libmysqlclient.cppm"), read(os.path.join(a.src, "src/libmysqlclient.cppm")))
    patch_module(os.path.join(out, "src/libmysqlclient.cppm"))
    for name in PLATFORMS:
        write(os.path.join(out, "config", name, "my_config.h"), read(os.path.join(a.variants, name, "my_config.h")))
    write(os.path.join(out, "config/my_config.h"), CONFIG_DISPATCH)

    # The installed headers must be the same everywhere: they are the public API.
    reference = os.path.join(a.variants, "linux-x86_64", "install", "include")
    headers = files_under(reference)
    for name in PLATFORMS:
        other = os.path.join(a.variants, name, "install", "include")
        if files_under(other) != headers:
            die(f"{name} installs other headers than linux-x86_64")
        for h in headers:
            if read(os.path.join(other, h)) != read(os.path.join(reference, h)):
                die(f"{name}: include/{h} differs from linux-x86_64")
    for h in headers:
        write(os.path.join(out, "include", h), read(os.path.join(reference, h)))

    for path, before, after in PATCHES:
        replace_once(os.path.join(out, path), before, after)
    write(os.path.join(out, "src/mcpp_std_guard.cc"), STANDARD_GUARD)
    manifest = make_manifest(variants)
    missing = [s for v in variants.values() for s in v["sources"] if not os.path.isfile(os.path.join(out, s))]
    if missing:
        die("sources missing from the tree: " + ", ".join(sorted(set(missing))[:20]))
    write(os.path.join(out, "mcpp.toml"), manifest)
    write(os.path.join(out, "NOTICE-MCPP.md"), NOTICE)
    print(f"assembled {out}: {len(files_under(out))} files")


# ------------------------------------------------------------------------ pack
def cmd_pack(a):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as t:
        seen = set()

        def add_dir(name):
            if name not in seen:
                seen.add(name)
                ti = tarfile.TarInfo(name)
                ti.type, ti.mode, ti.mtime = tarfile.DIRTYPE, 0o755, 0
                t.addfile(ti)

        add_dir(TOP)
        for rel in files_under(a.tree):
            parts = rel.split("/")
            for i in range(1, len(parts)):
                add_dir(f"{TOP}/" + "/".join(parts[:i]))
            path = os.path.join(a.tree, rel)
            ti = tarfile.TarInfo(f"{TOP}/{rel}")
            ti.size, ti.mode, ti.mtime = os.path.getsize(path), 0o644, 0
            with open(path, "rb") as f:
                t.addfile(ti, f)
    raw = buf.getvalue()
    with open(a.out, "wb") as raw_f:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_f, mtime=0, compresslevel=9) as g:
            g.write(raw)
    with open(a.out, "rb") as f:
        print(f"sha256 {hashlib.sha256(f.read()).hexdigest()}  (archive)")
    print(f"sha256 {hashlib.sha256(raw).hexdigest()}  (uncompressed tar: the reproducible identity)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("fetch"); p.add_argument("dest"); p.set_defaults(fn=cmd_fetch)
    p = sub.add_parser("configure")
    p.add_argument("--src", required=True); p.add_argument("--platform", choices=PLATFORMS, required=True)
    p.add_argument("--work", required=True); p.add_argument("--out", required=True)
    p.add_argument("--openssl-root", default=None); p.set_defaults(fn=cmd_configure)
    p = sub.add_parser("assemble")
    p.add_argument("--src", required=True); p.add_argument("--variants", required=True)
    p.add_argument("--out", required=True); p.set_defaults(fn=cmd_assemble)
    p = sub.add_parser("pack"); p.add_argument("--tree", required=True); p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_pack)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
