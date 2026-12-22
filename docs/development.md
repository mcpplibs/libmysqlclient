# Development

## How the package is made

The input is the client tree extracted from MySQL 8.4.6, pinned by sha256 in
`mcpp/tools/package.py`. Its own CMake decides what is compiled:

1. `configure`, on each of the five platforms, runs that CMake, builds and installs
   the library, and records the sources, the macros, `my_config.h` and the installed
   headers.
2. `assemble` merges the platforms into a source tree with an `mcpp.toml`. The installed
   headers are the public ones and must be the same everywhere; `my_config.h` ships
   once per platform behind a dispatcher.
3. `pack` writes a deterministic archive.

## The C++ standard

The standard is graph-wide in mcpp and follows the consumer. The package compiles its
own sources as upstream does, with a per-file `-std=gnu++20` in `flags`.
`src/mcpp_std_guard.cc` matches the same pattern and fails the build if that ever stops
taking effect. mcpp documents `-std=` as something not to put in `cxxflags`, so this is
behaviour it does not promise.

## Changes to upstream

- `mysql/mysys/my_malloc.cc` includes `<cstdlib>`: libc++ needs it.
- The module is named `wellwei.libmysqlclient`.
- Windows: `DEFAULT_TMPDIR` is `""`.

## Tests

The workflow generates the archive on the five platforms, then builds a consumer
against it and runs it with a real MySQL server: plaintext and TLS connections, a
prepared statement, zlib and zstd protocol compression, the headers and the module.
Linux GCC, LLVM and aarch64 (LLVM: the default GCC there targets musl), a `c++26` consumer, macOS arm64, Windows. macOS x86_64 is
packaged and not built: mcpp has no release for that host.

## Releasing

1. Take `libmysqlclient-8.4.6-mcpp.tar.gz` from a green run of the workflow.
2. Rename it `libmysqlclient-8.4.6-mcpp<N>.tar.gz`, tag `v8.4.6-mcpp<N>` (never moved),
   and create the release with the archive and its `.sha256`.
3. Mirror it to GitCode `mcpp-res/libmysqlclient` and register it in the index.
