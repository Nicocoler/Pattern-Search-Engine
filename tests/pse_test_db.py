# -*- coding: utf-8 -*-
"""隔离测试 PostgreSQL 数据库辅助工具。

严禁连接或写入日常库 stock_datas。每次测试使用独立临时数据库，
并临时切换 backend.app.core.config.settings.DATABASE_URL 与连接池。
"""

from __future__ import annotations

import os
import re
from contextlib import contextmanager
from datetime import date
from uuid import uuid4
from urllib.parse import urlparse, urlunparse

import psycopg2

from backend.app.core import db as db_pool
from backend.app.core.config import settings

FORBIDDEN_DBS = frozenset({"stock_datas", "postgres", "template0", "template1"})


def _base_database_url() -> str:
    url = os.getenv("PSE_TEST_ADMIN_URL") or ""
    parsed = urlparse(url)
    if (parsed.scheme not in ("postgresql", "postgres") or not parsed.hostname
            or not re.fullmatch(r"/pse_test_[a-zA-Z0-9_]+", parsed.path) or parsed.query):
        raise RuntimeError("请显式配置隔离实例的 PSE_TEST_ADMIN_URL，数据库名须以 pse_test_ 开头")
    return url


def _replace_db_name(url: str, db_name: str) -> str:
    p = urlparse(url)
    return urlunparse(p._replace(path=f"/{db_name}"))


def _safe_db_name(name: str) -> str:
    clean = re.sub(r"[^a-z0-9_]", "_", name.lower()).strip("_")
    if not clean.startswith("pse_test_"):
        clean = f"pse_test_{clean}"
    if clean in FORBIDDEN_DBS:
        raise RuntimeError(f"拒绝使用非测试数据库: {clean}")
    return clean[:55]


@contextmanager
def isolated_test_db(suffix: str = "m1"):
    """创建独立临时数据库，切换连接池指向它，退出时删除。"""
    base_url = _base_database_url()
    admin_url = _replace_db_name(base_url, "postgres")
    test_db_name = _safe_db_name(f"pse_test_{uuid4().hex[:12]}_{suffix}")
    test_url = _replace_db_name(base_url, test_db_name)

    admin_conn = psycopg2.connect(admin_url)
    admin_conn.autocommit = True
    try:
        with admin_conn.cursor() as cur:
            cur.execute(f'CREATE DATABASE "{test_db_name}";')
    finally:
        admin_conn.close()

    old_url = settings.DATABASE_URL
    db_pool.closeall()
    settings.DATABASE_URL = test_url
    try:
        yield test_url, test_db_name
    finally:
        db_pool.closeall()
        settings.DATABASE_URL = old_url
        admin_conn = psycopg2.connect(admin_url)
        admin_conn.autocommit = True
        try:
            with admin_conn.cursor() as cur:
                cur.execute(f'DROP DATABASE IF EXISTS "{test_db_name}" WITH (FORCE);')
        finally:
            admin_conn.close()


def apply_legacy_init_sql(conn) -> None:
    """在空测试库中执行 init_db.sql 基线（去掉 owner 语句以兼容任意用户）。"""
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sql_path = os.path.join(repo_root, "init_db.sql")
    with open(sql_path, "r", encoding="utf-8") as f:
        sql = f.read()
    lines = [
        line for line in sql.splitlines()
        if not line.strip().lower().startswith("alter table ") or "owner to" not in line.lower()
    ]
    with conn.cursor() as cur:
        cur.execute("\n".join(lines))
    conn.commit()

def seed_latest_day(day: date) -> None:
    """仅有 PSE 表的单元测试使用最小行情日期表。"""
    with db_pool.db_cursor() as (conn, cur):
        cur.execute("CREATE TABLE IF NOT EXISTS daily_bars(date date)")
        cur.execute("INSERT INTO daily_bars VALUES (%s)", (day,))
        conn.commit()
