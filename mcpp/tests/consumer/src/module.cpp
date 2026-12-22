// The module surface, in its own translation unit: the header one is main.cpp.
import wellwei.libmysqlclient;

bool module_agrees() {
    namespace constants = wellwei::libmysqlclient::macros;
    static_assert(constants::MYSQL_VERSION_ID == 80406);
    return mysql_get_client_version() == constants::MYSQL_VERSION_ID;
}
