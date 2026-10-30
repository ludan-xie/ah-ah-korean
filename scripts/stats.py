# -*- coding: utf-8 -*-
"""
查看站点数据：注册用户 / 日浏览量 / 练习量 / AI 调用量。

用法（服务器上，项目根目录）:
    venv/bin/python scripts/stats.py              # 最近 14 天
    venv/bin/python scripts/stats.py --days 30
    venv/bin/python scripts/stats.py --log /var/log/nginx/access.log

设计要点:
- 数据库以 read-only 模式打开（URI mode=ro），不会误改线上数据。
- DB 里的 created_at 是 SQLite CURRENT_TIMESTAMP，即 **UTC**。下面所有按天聚合
  都统一 +8 小时转成北京时间，否则北京时间 0:00-7:59 的记录会被算到前一天。
- PV/UV 来自 access log，不是数据库：项目没有任何埋点。
  客户端 IP 只有 nginx 日志有，gunicorn 日志的 IP 恒为 127.0.0.1（被 nginx 反代），
  所以优先找 nginx 日志；找不到就退回 gunicorn 日志，此时 UV 一栏显示为 "-"。
- 只统计首页 GET /（PV），/api/* 与静态资源不算浏览量。
"""
import argparse
import glob
import gzip
import os
import re
import sqlite3
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DB_PATH = BASE / 'instance' / 'data.db'
TZ = timezone(timedelta(hours=8))  # 北京时间

# 同时兼容 nginx combined 与 gunicorn access log 两种格式：
#   127.0.0.1 - - [30/Oct/2026:21:41:00 +0800] "GET / HTTP/1.1" 200 3421 "-" "UA"
LOG_RE = re.compile(r'^(\S+) \S+ \S+ \[([^\]]+)\] "([^"]*)" \d{3} \S+')

DEFAULT_LOGS = [
    '/var/log/nginx/access.log',
    str(BASE / 'logs' / 'gunicorn_access.log'),
    '/home/ubuntu/ah-ah-korean/logs/gunicorn_access.log',
]


def find_log(explicit=None):
    if explicit:
        return explicit if os.path.exists(explicit) else None
    for p in DEFAULT_LOGS:
        if os.path.exists(p):
            try:
                with open(p, 'rb') as f:
                    f.read(1)
                return p
            except PermissionError:
                print(f'⚠️  {p} 无读取权限，试试 sudo python scripts/stats.py', file=sys.stderr)
    return None


def _open_any(path):
    return gzip.open(path, 'rt', encoding='utf-8', errors='replace') if path.endswith('.gz') \
        else open(path, 'r', encoding='utf-8', errors='replace')


def scan_logs(log_path, since_day):
    """返回 (每日PV Counter, 每日独立IP Counter, 每日 /api/generate 次数 Counter)。"""
    pv = Counter()
    ips = defaultdict(set)
    gen = Counter()

    # nginx 默认 logrotate 会把历史切走，主日志只有当天，所以要连带 *.1 / *.gz 一起读
    candidates = [log_path] + sorted(glob.glob(log_path + '.*'))
    for path in candidates:
        if not os.path.exists(path):
            continue
        try:
            with _open_any(path) as f:
                for line in f:
                    m = LOG_RE.match(line)
                    if not m:
                        continue
                    stamp = m.group(2)
                    try:
                        dt = datetime.strptime(stamp[:20], '%d/%b/%Y:%H:%M:%S')
                    except ValueError:
                        continue
                    day = dt.strftime('%Y-%m-%d')
                    if day < since_day:
                        continue
                    parts = m.group(3).split()
                    if len(parts) < 2:
                        continue
                    method, url = parts[0], parts[1].split('?')[0]
                    if method == 'GET' and url == '/':
                        pv[day] += 1
                        ips[day].add(m.group(1))
                    elif method == 'POST' and url == '/api/generate':
                        gen[day] += 1
        except (OSError, EOFError) as e:
            print(f'⚠️  读取 {path} 失败: {e}', file=sys.stderr)
    return pv, {d: len(s) for d, s in ips.items()}, gen


def query_db(db_path, days):
    """只读打开数据库，返回 (总用户数, 每日新增, 每日练习次数, 每日练习人数)。"""
    if not db_path.exists():
        return None
    uri = db_path.resolve().as_uri() + '?mode=ro'
    conn = sqlite3.connect(uri, uri=True)
    try:
        since = (datetime.now(TZ) - timedelta(days=days)).strftime('%Y-%m-%d')
        total = conn.execute('SELECT COUNT(*) FROM users').fetchone()[0]
        new_users = dict(conn.execute(
            "SELECT date(created_at, '+8 hours') d, COUNT(*) FROM users "
            "GROUP BY d ORDER BY d DESC LIMIT ?", (days,)))
        practice = dict(conn.execute(
            "SELECT date(created_at, '+8 hours') d, COUNT(*) FROM records "
            "WHERE date(created_at, '+8 hours') >= ? GROUP BY d", (since,)))
        people = dict(conn.execute(
            "SELECT date(created_at, '+8 hours') d, COUNT(DISTINCT user_id) FROM records "
            "WHERE date(created_at, '+8 hours') >= ? GROUP BY d", (since,)))
        return total, new_users, practice, people
    finally:
        conn.close()


def _width(s):
    """按终端显示宽度算长度：中文/全角算 2，避免表格错行。"""
    return sum(2 if unicodedata.east_asian_width(c) in 'WF' else 1 for c in str(s))


def col(value, width, right=False):
    pad = ' ' * max(0, width - _width(value))
    return pad + str(value) if right else str(value) + pad


def main():
    ap = argparse.ArgumentParser(description='查看 Ah-Ah 站点数据（只读）')
    ap.add_argument('--days', type=int, default=14, help='统计最近多少天，默认 14')
    ap.add_argument('--db', default=str(DB_PATH), help='数据库路径')
    ap.add_argument('--log', default=None, help='access log 路径，默认自动探测')
    args = ap.parse_args()

    today = datetime.now(TZ).date()
    days = [(today - timedelta(days=i)).strftime('%Y-%m-%d') for i in range(args.days)]
    ordered = list(reversed(days))

    db = query_db(Path(args.db), args.days)
    log_path = find_log(args.log)
    pv, uv, gen = scan_logs(log_path, min(ordered)) if log_path else ({}, {}, {})
    uv_ok = bool(log_path) and 'gunicorn' not in log_path

    print('=' * 72)
    print(f'  Ah-Ah 站点数据  （{ordered[0]} ~ {ordered[-1]}，数据库/日志按北京时间）')
    print('=' * 72)

    if db is None:
        print(f'❌ 找不到数据库: {args.db}')
    else:
        total, new_users, practice, people = db
        print(f'\n【用户】累计注册 {total} 人')
        recent = sorted(new_users.items())
        if recent:
            print('  每日新增：' + '，'.join(f'{d} +{n}' for d, n in recent))

    print(f'\n【访问】日志源：{log_path or "未找到（无 PV/UV 数据）"}')
    if log_path and not uv_ok:
        print('  注意：读到的是 gunicorn 日志，客户端 IP 恒为 127.0.0.1，UV 不展示。')
    if log_path and not pv:
        print('  这段时间没有任何首页访问记录。')

    headers = [('日期', 12, False), ('PV', 6, True), ('UV', 6, True),
               ('练习次数', 10, True), ('练习人数', 10, True), ('AI生成', 8, True)]
    print()
    print(''.join(col(h, w, r) for h, w, r in headers))
    print('-' * 72)
    for d in ordered:
        pr = db[2].get(d, 0) if db else 0
        pp = db[3].get(d, 0) if db else 0
        cells = [d, pv.get(d) or '-', (uv.get(d) if uv_ok else None) or '-',
                 pr or '-', pp or '-', gen.get(d) or '-']
        print(''.join(col(v, w, r) for v, (_, w, r) in zip(cells, headers)))
    print('-' * 72)

    sum_pv, sum_gen = sum(pv.values()), sum(gen.values())
    print(f'合计：PV {sum_pv}，AI 生成 {sum_gen} 次，'
          f'日均 PV {sum_pv / max(1, len(ordered)):.1f}')
    if sum_gen:
        print(f'提示：AI 生成每次约 400-500 tokens（本地素材库命中时为 0），'
              f'本期估算 {sum_gen * 400 / 1000:.1f}k~{sum_gen * 500 / 1000:.1f}k tokens。')
    print('\n说明：PV 只统计 GET /（首页），不含静态资源与 /api/*；UV 按 IP 去重。')


if __name__ == '__main__':
    main()
