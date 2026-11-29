#!/bin/sh
# NAS 友好入口：以 root 启动，修正 /data 属主后降到 PUID/PGID 运行。
# 兼容 Debian slim 和 Alpine（Alpine 无 usermod/groupmod，改用 sed）。
set -e

PUID="${PUID:-1000}"
PGID="${PGID:-1000}"

if [ "$(id -u)" = "0" ]; then
    # 用 sed 直接修改 /etc/passwd 和 /etc/group，兼容 Alpine 与 Debian
    sed -i "s|^\(geobank:x:\)[0-9]*:\([0-9]*\)|\1${PUID}:\2|" /etc/passwd 2>/dev/null || true
    sed -i "s|^\(geobank:x:\)[0-9]*:\([0-9]*\)|\1${PGID}:\2|" /etc/group 2>/dev/null || true
    # 首次启动或换 PUID 时，旧文件属主可能不匹配；统一修正后降权
    chown -R "$PUID:$PGID" /data 2>/dev/null || true
    exec gosu "$PUID:$PGID" "$@"
fi

exec "$@"
