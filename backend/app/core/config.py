# -*- coding: utf-8 -*-
"""
Pattern Search Engine (PSE) - 核心配置管理模块
"""

import os
import urllib.request

# 代理屏蔽：本地抓取 akshare 行情时，requests/urllib 会读取系统代理（IE/注册表、
# 环境变量）导致 ProxyError。此处主动清空代理获取函数与环境变量，强制直连。
# 注意：这是环境特定的兼容补丁，保留以防本地代理/梯子干扰行情抓取。
try:
    import requests
    import requests.utils
    import requests.sessions

    # 清空 requests 的代理获取函数
    requests.utils.get_environ_proxies = lambda url, no_proxy=None: {}
    requests.sessions.get_environ_proxies = lambda url, no_proxy=None: {}

    requests.Session.trust_env = False  # 关闭 Session 自动信任环境代理，强制直连
except ImportError:
    pass

urllib.request.getproxies = lambda: {}

# 清空本地抓包或梯子相关的代理环境变量，避免 ProxyError 冲突
os.environ.pop("HTTP_PROXY", None)
os.environ.pop("HTTPS_PROXY", None)
os.environ.pop("http_proxy", None)
os.environ.pop("https_proxy", None)
os.environ.pop("ALL_PROXY", None)
os.environ.pop("all_proxy", None)

from dotenv import load_dotenv

# 自动加载本地 .env 文件
load_dotenv()

class Settings:
    PROJECT_NAME: str = "Pattern Search Engine (PSE)"
    VERSION: str = "1.0.0"

    # 数据库连接配置：仅从环境变量/.env 读取，不再在源码中硬编码默认密码（凭据不进版本库）。
    # 缺失时由连接池层在首次使用时抛出清晰错误。
    DATABASE_URL: str = os.getenv("DATABASE_URL")

    # 行情获取相关并发配置
    MAX_CONCURRENT_REQUESTS: int = 5     # 最大并发拉取线程数（防爬封锁限制）
    REQUEST_RETRY_LIMIT: int = 4         # 单只个股最大请求次数（含首次，即最多重试 3 次）
    REQUEST_BACKOFF_FACTOR: float = 1.0  # 指数退避倍率
    BATCH_RETRY_COOLDOWN_SEC: float = 10.0  # 批量同步首轮失败后，补拉前的冷却秒数

    # 布林编排全市场扫描并发（2 核+同机 PG 建议 2～4；默认 3）
    try:
        BOLL_SCAN_WORKERS: int = int(os.getenv("BOLL_SCAN_WORKERS", "3") or "3")
    except ValueError:
        BOLL_SCAN_WORKERS: int = 3

    # 除权检测阈值（集中管理，避免散落魔法数字）
    DIRTY_FACTOR_PRICE_DIFF: float = 0.015   # 前复权收盘价自交叉比对差分阈值，超过视为发生除权

    # PSE 选股进化系统：正式发布开关（默认关闭；测试环境或确认启用后再打开）
    PSE_PUBLICATION_ENABLED: bool = os.getenv("PSE_PUBLICATION_ENABLED", "false").strip().lower() in ("1", "true", "yes")

settings = Settings()
