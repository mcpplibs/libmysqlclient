#!/usr/bin/env bash
# Start a throw-away MySQL server on this CI runner and print the environment the
# consumer test reads. Linux uses the official image; macOS uses Homebrew's
# server; Windows uses Chocolatey's. Only for disposable CI machines.
set -euo pipefail

password=mcpp-ci
grant="CREATE USER 'mcpp'@'%' IDENTIFIED BY '$password'; GRANT ALL ON *.* TO 'mcpp'@'%';"

wait_for() {  # <command...>
    for _ in $(seq 1 90); do
        if "$@" >/dev/null 2>&1; then return 0; fi
        sleep 2
    done
    echo "the server did not come up: $*" >&2
    return 1
}

case "$(uname -s)" in
Linux)
    docker run -d --name mcpp-mysql -e MYSQL_ROOT_PASSWORD="$password" \
        -p 3306:3306 -p 33060:33060 mysql:8.4 >/dev/null
    # The image restarts the server once after initialising: wait for TCP.
    wait_for docker exec mcpp-mysql mysql -h127.0.0.1 -P3306 -uroot -p"$password" -e 'SELECT 1'
    docker exec mcpp-mysql mysql -uroot -p"$password" -e "$grant"
    ;;
Darwin)
    brew install --quiet mysql@8.4 >&2
    prefix=$(brew --prefix mysql@8.4)
    data=$(mktemp -d)/db
    "$prefix/bin/mysqld" --initialize-insecure --datadir="$data" >&2
    nohup "$prefix/bin/mysqld" --datadir="$data" --port=3306 --mysqlx-port=33060 \
        --socket="$data.sock" --mysqlx-socket="$data.x.sock" >"$data.log" 2>&1 &
    wait_for "$prefix/bin/mysql" --socket="$data.sock" -uroot -e 'SELECT 1'
    "$prefix/bin/mysql" --socket="$data.sock" -uroot -e "$grant"
    ;;
MINGW* | MSYS* | CYGWIN*)
    choco install mysql -y --no-progress >&2
    mysql=$(ls /c/tools/mysql/current/bin/mysql.exe /c/tools/mysql/*/bin/mysql.exe 2>/dev/null | head -1)
    [ -n "$mysql" ] || { echo "mysql.exe not found" >&2; exit 1; }
    wait_for "$mysql" -uroot -e 'SELECT 1'
    "$mysql" -uroot -e "$grant"
    ;;
*)
    echo "unsupported system" >&2
    exit 1
    ;;
esac

printf 'MYSQL_TEST_HOST=127.0.0.1\nMYSQL_TEST_PORT=3306\nMYSQL_TEST_USER=mcpp\nMYSQL_TEST_PASSWORD=%s\n' "$password"
