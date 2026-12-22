# mcpplibs/libmysqlclient

[![Upstream: mysql/mysql-server](https://img.shields.io/badge/upstream-mysql%2Fmysql--server-4479A1?style=for-the-badge&logo=mysql&logoColor=white)](https://github.com/mysql/mysql-server)

The MySQL C API client library packaged as a source library for
[mcpp](https://github.com/mcpp-community/mcpp): mcpp compiles it with your program, on
Linux (glibc), macOS (arm64) and Windows. No CMake, no system MySQL. musl is not supported: the
configuration is generated against glibc and the DNS SRV lookup uses its resolver.
On Linux aarch64 mcpp's default GCC targets musl, so build there with LLVM
(`mcpp build --toolchain llvm@23.1.3`).

## Use it

```toml
[dependencies.wellwei]
libmysqlclient = "8.4.6"
```

```cpp
#include <mysql.h>              // the C API
import wellwei.libmysqlclient;  // or the module, constants under wellwei::libmysqlclient::macros
```

The package is `wellwei.libmysqlclient` in [mcpp-index](https://github.com/mcpplibs/mcpp-index).
It was first packaged by [wellwei](https://gitcode.com/wellwei/libmysqlclient), whose
client tree and C++ module this repository builds from.

## Versions

| Version | Upstream | Download | Uses |
|---|---|---|---|
| **8.4.6** | [MySQL 8.4.6](https://github.com/mysql/mysql-server/tree/mysql-8.4.6) | [v8.4.6-mcpp1](https://github.com/mcpplibs/libmysqlclient/releases/tag/v8.4.6-mcpp1) | OpenSSL 3.5.9, zlib, zstd from the index |

## Documentation

| Document | What it covers |
|---|---|
| [Development](docs/development.md) | How the package is generated and tested, and how to release it |

## Licence

GPL-2.0-only with the Universal FOSS Exception, as MySQL's client is ([LICENSE](LICENSE)).
