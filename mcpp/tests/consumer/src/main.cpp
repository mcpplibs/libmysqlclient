// What a user's program does with the client. With MYSQL_TEST_HOST set it talks
// to that server: plaintext and TLS connections, a prepared statement, and
// protocol compression with zlib and zstd. Without it only the ABI is checked,
// unless MYSQL_TEST_REQUIRE_SERVER is set.
#include <mysql.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

bool module_agrees();

namespace {

const char* env(const char* name, const char* fallback = "") {
    const char* v = std::getenv(name);
    return v ? v : fallback;
}

int fail(const char* what, MYSQL* db = nullptr) {
    std::printf("FAIL: %s %s\n", what, db ? mysql_error(db) : "");
    return 1;
}

std::string one_value(MYSQL* db, const char* sql, unsigned column = 0) {
    if (mysql_query(db, sql) != 0) return {};
    MYSQL_RES* result = mysql_store_result(db);
    if (!result) return {};
    MYSQL_ROW row = mysql_fetch_row(result);
    std::string value = row && row[column] ? row[column] : "";
    mysql_free_result(result);
    return value;
}

MYSQL* connect(mysql_ssl_mode ssl, const char* compression) {
    MYSQL* db = mysql_init(nullptr);
    if (!db) return nullptr;
    unsigned int mode = ssl, timeout = 20;
    bool server_key = true;  // caching_sha2_password without TLS
    mysql_options(db, MYSQL_OPT_SSL_MODE, &mode);
    mysql_options(db, MYSQL_OPT_CONNECT_TIMEOUT, &timeout);
    mysql_options(db, MYSQL_OPT_GET_SERVER_PUBLIC_KEY, &server_key);
    if (compression) mysql_options(db, MYSQL_OPT_COMPRESSION_ALGORITHMS, compression);
    if (!mysql_real_connect(db, env("MYSQL_TEST_HOST"), env("MYSQL_TEST_USER", "root"),
                            env("MYSQL_TEST_PASSWORD"), nullptr,
                            static_cast<unsigned>(std::atoi(env("MYSQL_TEST_PORT", "3306"))), nullptr, 0)) {
        std::printf("connect: %s\n", mysql_error(db));
        mysql_close(db);
        return nullptr;
    }
    return db;
}

int prepared(MYSQL* db) {
    MYSQL_STMT* stmt = mysql_stmt_init(db);
    const char sql[] = "SELECT ? + 1";
    if (!stmt || mysql_stmt_prepare(stmt, sql, sizeof sql - 1) != 0) return fail("prepare", db);
    int in = 41;
    long long out = 0;
    MYSQL_BIND param{}, result{};
    param.buffer_type = MYSQL_TYPE_LONG;
    param.buffer = &in;
    result.buffer_type = MYSQL_TYPE_LONGLONG;
    result.buffer = &out;
    if (mysql_stmt_bind_param(stmt, &param) || mysql_stmt_execute(stmt)
        || mysql_stmt_bind_result(stmt, &result) || mysql_stmt_fetch(stmt) != 0)
        return fail("execute", db);
    mysql_stmt_close(stmt);
    return out == 42 ? 0 : fail("prepared result");
}

int server_checks() {
    MYSQL* plain = connect(SSL_MODE_DISABLED, nullptr);
    if (!plain) return fail("plaintext connection");
    if (one_value(plain, "SELECT 'mcpp'") != "mcpp") return fail("select", plain);
    if (!one_value(plain, "SHOW SESSION STATUS LIKE 'Ssl_cipher'", 1).empty()) return fail("unexpected TLS");
    if (int r = prepared(plain)) return r;
    std::printf("server %s, plaintext ok\n", mysql_get_server_info(plain));
    mysql_close(plain);

    MYSQL* tls = connect(SSL_MODE_REQUIRED, nullptr);
    if (!tls) return fail("TLS connection");
    const std::string cipher = one_value(tls, "SHOW SESSION STATUS LIKE 'Ssl_cipher'", 1);
    if (cipher.empty()) return fail("no TLS cipher", tls);
    std::printf("TLS ok: %s\n", cipher.c_str());
    mysql_close(tls);

    for (const char* algorithm : {"zlib", "zstd"}) {
        MYSQL* db = connect(SSL_MODE_REQUIRED, algorithm);
        if (!db) return fail("compressed connection");
        if (one_value(db, "SHOW SESSION STATUS LIKE 'Compression_algorithm'", 1) != algorithm)
            return fail("compression not negotiated", db);
        const std::string big = one_value(db, "SELECT REPEAT('mcpp', 100000)");
        if (big.size() != 400000) return fail("compressed result", db);
        std::printf("%s ok\n", algorithm);
        mysql_close(db);
    }
    return 0;
}

}  // namespace

int main() {
    static_assert(MYSQL_VERSION_ID == 80406);
    if (mysql_get_client_version() != 80406) return fail("client version");
    if (!module_agrees()) return fail("module");
    MYSQL* db = mysql_init(nullptr);
    if (!db) return fail("mysql_init");
    mysql_close(db);
    if (*env("MYSQL_TEST_HOST")) {
        if (int r = server_checks()) return r;
    } else if (*env("MYSQL_TEST_REQUIRE_SERVER")) {
        return fail("MYSQL_TEST_HOST is not set");
    }
    std::printf("ok\n");
    return 0;
}
