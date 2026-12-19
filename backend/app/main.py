# -*- coding: utf-8 -*-
"""
Pattern Search Engine (PSE) - FastAPI 核心接口微服务
职责：提供面向前端/客户端的布林编排扫描、个股走势看盘、行情数据仓库同步、收藏夹与通达信导出等 RESTful API。
"""

from fastapi import FastAPI, Query, Path, BackgroundTasks, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from datetime import datetime, date
import logging
import threading
import pandas as pd

from backend.app.core.config import settings
from backend.app.core import db
from backend.app.core.timeutil import isoformat_beijing, today_beijing

# -------------------------------------------------------------------------
# 统一日志文件与控制台滚动输出配置 (完美解决 Windows 平台下的中文乱码)
# -------------------------------------------------------------------------
import os
from logging.handlers import TimedRotatingFileHandler

# 1. 确保 logs 目录存在
log_dir = "logs"
if not os.path.exists(log_dir):
    os.makedirs(log_dir)
log_file = os.path.join(log_dir, "backend_app.log")

# 2. 配置格式 (包含时间、日志级别、命名空间、具体消息)
log_formatter = logging.Formatter('%(asctime)s [%(levelname)s] [%(name)s] %(message)s')

# 3. 控制台输出 Handler
console_handler = logging.StreamHandler()
console_handler.setFormatter(log_formatter)
console_handler.setLevel(logging.INFO)

# 4. 本地文件追加输出 Handler (每日午夜自动滚动按日期分割，最多保留最近 30 天历史日志)
file_handler = TimedRotatingFileHandler(
    log_file, 
    when="midnight", 
    interval=1, 
    backupCount=30, 
    encoding="utf-8"
)
# 自定义滚动生成的日志文件日期后缀：如 backend_app.log.2026-07-19
file_handler.suffix = "%Y-%m-%d"
file_handler.setFormatter(log_formatter)
file_handler.setLevel(logging.INFO)

# 5. 配置 Root 根 Logger 确保捕获全子模块传播的日志事实
root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)
root_logger.handlers = []
root_logger.addHandler(console_handler)
root_logger.addHandler(file_handler)

# 6. 获取 MicroService 命名空间的 Logger
logger = logging.getLogger("MicroService")

# 应用生命周期：启动时检查初始化基础表结构；关闭时释放数据库连接池（替代已废弃的 on_event）
from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("⚡ PSE API 接口微服务正在启动，启动预先初始化检查...")
    try:
        from backend.app.boll_pattern.scanner import BollPatternScanner
        BollPatternScanner().ensure_tables()
        logger.info("⚡ 布林编排命中/收藏表结构检查完成")
    except Exception as ex:
        logger.warning("布林编排表结构补缺跳过（库可能未就绪）: %s", ex)
    try:
        from backend.app.boll_pattern.repository import seed_from_yaml
        seed_info = seed_from_yaml()
        logger.info("⚡ 布林编排种子补缺完成: %s", seed_info)
    except Exception as ex:
        logger.warning("布林编排种子补缺跳过（库可能未就绪）: %s", ex)
    try:
        from backend.app.core.pinyin_abbr import ensure_stocks_pinyin_column
        py_info = ensure_stocks_pinyin_column(backfill=True)
        logger.info("⚡ 股票拼音首字母列检查完成: %s", py_info)
    except Exception as ex:
        logger.warning("股票拼音首字母列补缺跳过（库可能未就绪）: %s", ex)
    try:
        from backend.app.stock_favorites import ensure_stock_favorite_table
        ensure_stock_favorite_table()
        logger.info("⚡ 个股收藏表检查完成")
    except Exception as ex:
        logger.warning("个股收藏表补缺跳过（库可能未就绪）: %s", ex)
    logger.info("⚡ 启动初始化检查通过，准备对外提供行情计算与布林编排服务！")
    yield
    db.closeall()
    logger.info("⚡ PSE API 接口微服务已关闭，数据库连接池已释放。")

app = FastAPI(
    title="Pattern Search Engine (PSE) API Service",
    description="PSE 布林形态编排选股与行情看盘平台微服务接口",
    version=settings.VERSION,
    lifespan=lifespan,
)

# 【神级全域跨域中间件】
# 100% 杜绝前端开发调试、生产部署时因 CORS 域名端口不同引起的跨域拦截，直接起飞！
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from backend.app.pse.router import router as pse_v1_router

app.include_router(pse_v1_router)

# -------------------------------------------------------------------------
# 0. 常用 Pydantic 数据模式
# -------------------------------------------------------------------------
class APIResponse(BaseModel):
    success: bool = True
    data: dict = {}
    error: str = None

class SyncMarketDataPayload(BaseModel):
    max_workers: int = Field(default=8, example=8)
    retry_limit: int = Field(default=3, example=3)
    delay_min: int = Field(default=100, example=100)
    delay_max: int = Field(default=300, example=300)

class BollPatternScanPayload(BaseModel):
    window_days: int = Field(default=60, example=60, description="匹配窗口：当前周期 K 根数（日/周/月）")
    period: str = Field(default="daily", description="扫描周期 daily|weekly|monthly；一次任务只跑该周期编排")
    codes: list[str] | None = Field(default=None, example=None, description="可选股票子集；为空则扫非ST非停牌全市场")
    scan_date: str | None = Field(default=None, example=None, description="扫描截止日 YYYY-MM-DD；默认取 daily_bars 最大日期")

class BollPatternPreviewPayload(BaseModel):
    code: str = Field(..., description="股票代码，如 sz000002")
    as_of: str | None = Field(
        default=None,
        description="截止日 YYYY-MM-DD；空则取 daily_bars 最大日期（与正式扫描一致）",
    )
    window_days: int = Field(default=60, ge=1, le=500, description="匹配窗口：当前周期 K 根数")
    period: str | None = Field(
        default=None,
        description="试跑周期；空则用编排 period（草稿默认 daily）",
    )
    pattern_id: str | None = Field(default=None, description="可选；未保存草稿可空，仅用于展示")
    pattern_name: str | None = Field(default=None, description="展示用名称；空则用草稿/id")
    regex: str = Field(..., description="编排正则（可用未保存草稿）")
    min_total_days: int = Field(default=0, ge=0)
    zone_thresholds: dict = Field(..., description="effective 分区阈值（含页面未保存的全局草稿合并结果）")
    denoise_min_len: int = Field(default=0, ge=0, description="effective 去抖最短持续天数")
    edges: list[dict] | None = Field(
        default=None,
        description="可选转移边条件，如 [{from:L,to:M,when:limit_up}]；空/省略=不启用；仅日线",
    )
    indicators: list[dict] | None = Field(
        default=None,
        description="可选指标硬过滤，如 [{type:kdj_golden_cross},{type:j_above_kd,max_breach_bars:1}]；空/省略=不启用",
    )

class BollPatternCreatePayload(BaseModel):
    id: str | None = Field(
        default=None,
        description="可选；省略则服务端自动生成 bp_xxxxxxxx；创建后不可改",
    )
    name: str = Field(..., description="编排名称（必填）")
    regex: str = Field(...)
    period: str = Field(default="daily", description="Bar Period：daily|weekly|monthly；创建后不可改")
    min_total_days: int = Field(default=0)
    enabled: bool = Field(default=True)
    zone_thresholds: dict | None = Field(default=None, description="稀疏覆盖；null 用全局")
    denoise_min_len: int | None = Field(default=None, description="稀疏覆盖；null 用全局")
    edges: list[dict] | None = Field(default=None, description="转移边条件；null/[]=无；仅日线可配")
    indicators: list[dict] | None = Field(
        default=None,
        description="指标硬过滤；null/[]=无；日/周/月均可",
    )

class BollPatternUpdatePayload(BaseModel):
    name: str | None = None
    regex: str | None = None
    min_total_days: int | None = None
    enabled: bool | None = None
    zone_thresholds: dict | None = Field(
        default=None,
        description="传入 dict 覆盖；显式 JSON null 可清空覆盖（用全局）",
    )
    denoise_min_len: int | None = Field(
        default=None,
        description="传入 int 覆盖；需清空时配合 clear_denoise_override",
    )
    edges: list[dict] | None = Field(
        default=None,
        description="传入则整体替换；省略则保留原 edges（仍会与新 regex 交叉校验）",
    )
    indicators: list[dict] | None = Field(
        default=None,
        description="传入则整体替换；省略则保留原 indicators",
    )
    clear_zone_override: bool = Field(default=False, description="为 true 时清空 zone 覆盖")
    clear_denoise_override: bool = Field(default=False, description="为 true 时清空 denoise 覆盖")


class BollFavoriteCreatePayload(BaseModel):
    """命中快照收藏；按 (code, pattern_id, start_date, end_date) 去重。"""
    code: str
    pattern_id: str
    start_date: str
    end_date: str
    pattern_name: str | None = None
    period: str = "daily"
    name: str | None = None
    matched_states: str = ""
    score: float | None = None
    score_detail: dict | None = None
    edge_hits: list | None = None
    indicator_hits: list | None = None
    scan_date: str | None = None
    window_days: int | None = None
    source_match_id: int | None = None
    id: int | None = Field(default=None, description="兼容：命中行 id，写入 source_match_id")
    note: str | None = None


class BollFavoriteNotePayload(BaseModel):
    note: str = ""


class StockFavoriteCreatePayload(BaseModel):
    """个股收藏；按 code 去重，供通达信 PSE收藏板块同步。"""
    code: str
    name: str | None = None
    note: str | None = None


class BollPatternSettingsPayload(BaseModel):
    zone_thresholds: dict | None = None
    denoise_min_len: int | None = None


class BollPatternReorderPayload(BaseModel):
    ordered_ids: list[str] = Field(..., description="全部编排 id 的新全局顺序")


class TdxExportPayload(BaseModel):
    codes: list[str] = Field(..., description="股票代码列表（6 位或带市场前缀）")
    tdx_root: str = Field(..., description="通达信安装根目录，或 T0002/blocknew 路径")
    block_name: str = Field("PSE布林", description="自定义板块显示名")
    block_abbr: str = Field("PSE", description="板块简称兼 .blk 文件名")


class TdxBridgePushPayload(BaseModel):
    codes: list[str] = Field(..., description="股票代码列表")
    block_name: str = Field("PSE布林", description="自定义板块显示名")
    block_abbr: str = Field("PSE", description="板块简称兼 .blk 文件名")


class TdxBridgeAckPayload(BaseModel):
    id: str = Field(..., description="任务 id")


# 辅助数据库连接（走统一连接池，返回字典游标）
def get_db_connection():
    return db.acquire(dict_cursor=True)


# -------------------------------------------------------------------------
# 1. 全市场行情异步强制同步定时任务接口 (支持新参数热重载与手抖重叠过滤)
# -------------------------------------------------------------------------
# 全局同步运行状态锁和上一任参数备份，支持新参数热插拔与连续手抖去重
IS_SYNCING_LOCKED = False
LAST_ACTIVE_PAYLOAD = None
# 串行化同步状态读改写的进程内锁，消除并发请求竞态（跨进程不可见，仅单 worker 部署生效）
_SYNC_LOCK = threading.Lock()

@app.post("/api/jobs/sync-market-data")
def trigger_market_data_sync(payload: SyncMarketDataPayload, background_tasks: BackgroundTasks):
    """
    一键激活全 A 股 5300+ 行情时序增量抓取异步流水线 (Background Tasks 守护模式，不阻塞返回)
    内置 IS_SYNCING_LOCKED 运行状态锁、LAST_ACTIVE_PAYLOAD 触发备份与自适应世代释放套。
    支持参数发生变动时的【世代代差优雅死刑 + 新参数断点热重启】高级热重载机制！
    """
    global IS_SYNCING_LOCKED, LAST_ACTIVE_PAYLOAD
    from backend.app.data_center.sync import DataCenterSync

    # 转换为 dict 方便进行深度参数对齐比对
    current_payload_dict = payload.dict()

    # 临界区：原子地“检查运行状态 → 必要时递增世代 → 落锁 → 备份参数”，消除并发请求竞态
    with _SYNC_LOCK:
        if IS_SYNCING_LOCKED:
            if LAST_ACTIVE_PAYLOAD == current_payload_dict:
                # 参数完全一致，说明是连续点击，进行手抖拦截
                return {
                    "success": False,
                    "data": None,
                    "error": "🚨 警告：系统当前正有一个参数【完全相同】的同步任务在全速搬运中！为防范频繁重复触发导致您的本地 IP 遭金融网关爬虫拉黑，已自动为您安全拦截。若需要重拉，请微调一下右侧的任何一个反爬延迟或并发数再点击，系统即可自动热切换！"
                }
            else:
                # 参数变了！宣判上一代死刑：原子递增全局世代 ID
                current_task_gen_id = DataCenterSync.next_generation_id()
                logger.info(f"🔄 检测到配置参数发生变更！最新世代已增至 {current_task_gen_id}。系统正在向老任务下达优雅退位指令...")
        else:
            # 如果本来就没有运行，直接落锁，并锚定当前世代
            IS_SYNCING_LOCKED = True
            current_task_gen_id = DataCenterSync.get_generation_id()
        # 备份当前的运行参数
        LAST_ACTIVE_PAYLOAD = current_payload_dict

    try:
        # 包装带 finally 自动释锁的后台任务
        def sync_task_wrapper():
            global IS_SYNCING_LOCKED, LAST_ACTIVE_PAYLOAD
            logger.info(f"🔒 [Sync Guard Gen {current_task_gen_id}] 新世代同步实例已安全落锁起飞。")
            sync_ok = False
            try:
                sync_engine = DataCenterSync(
                    max_concurrent=payload.max_workers,
                    retry_limit=payload.retry_limit,
                    delay_min=payload.delay_min,
                    delay_max=payload.delay_max
                )
                sync_engine.sync_all_daily_bars(max_workers=payload.max_workers)
                sync_ok = True
            except Exception as ex:
                logger.error(f"❌ 后台行情拉取异步任务执行发生未捕获异常: {ex}")
            finally:
                # 安全防误解锁机制：只有当全局最新世代依然是本任务启动时的世代，才去释放状态锁！
                with _SYNC_LOCK:
                    if DataCenterSync.get_generation_id() == current_task_gen_id:
                        IS_SYNCING_LOCKED = False
                        LAST_ACTIVE_PAYLOAD = None
                        logger.info(f"🔓 [Sync Guard Gen {current_task_gen_id}] 全局行情增量同步运行锁已安全释放。")
            if sync_ok:
                _trigger_post_sync_boll_scan()

        background_tasks.add_task(sync_task_wrapper)

        msg = f"🚀 全市场行情同步进程（第 {current_task_gen_id} 世代）点火起飞成功！"
        if current_task_gen_id > 0:
            msg = f"🔄 成功下达老一代优雅退役指令！新世代（第 {current_task_gen_id} 世代）行情数据巨轮已按最新参数（并发:{payload.max_workers}线程）顺利完成断点热重载！"

        return {
            "success": True,
            "message": msg,
            "error": None
        }
    except Exception as e:
        # 如果在点火期就产生异常，安全重置锁
        with _SYNC_LOCK:
            if DataCenterSync.get_generation_id() == current_task_gen_id:
                IS_SYNCING_LOCKED = False
                LAST_ACTIVE_PAYLOAD = None
        logger.error(f"强制触发全市场同步任务点火异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


# -------------------------------------------------------------------------
# 3.9 当日行情数据增量同步接口（快速更新当日最新数据）
# -------------------------------------------------------------------------
@app.post("/api/jobs/sync-today-data")
def trigger_today_data_sync(payload: SyncMarketDataPayload, background_tasks: BackgroundTasks):
    """
    仅同步当日最新股票行情数据。
    预查询已落库当日数据的股票，仅对缺失的个股执行增量抓取，速度快、API 请求量小。
    内置 IS_SYNCING_LOCKED 运行状态锁，防止与全市场同步任务冲突。
    """
    global IS_SYNCING_LOCKED, LAST_ACTIVE_PAYLOAD
    from backend.app.data_center.sync import DataCenterSync

    current_payload_dict = payload.dict()

    # 临界区：原子地“检查 → 必要时递增世代 → 落锁 → 备份参数”
    with _SYNC_LOCK:
        if IS_SYNCING_LOCKED:
            if LAST_ACTIVE_PAYLOAD == current_payload_dict:
                return {
                    "success": False,
                    "data": None,
                    "error": "当前有同步任务正在运行中，请等待完成后再试。"
                }
            else:
                current_task_gen_id = DataCenterSync.next_generation_id()
                logger.info(f"检测到配置参数发生变更！最新世代已增至 {current_task_gen_id}。系统正在向老任务下达优雅退位指令...")
        else:
            IS_SYNCING_LOCKED = True
            current_task_gen_id = DataCenterSync.get_generation_id()
        LAST_ACTIVE_PAYLOAD = current_payload_dict

    try:
        def sync_task_wrapper():
            global IS_SYNCING_LOCKED, LAST_ACTIVE_PAYLOAD
            logger.info(f"[Sync Guard Gen {current_task_gen_id}] 当日数据同步实例已安全落锁起飞。")
            sync_ok = False
            try:
                sync_engine = DataCenterSync(
                    max_concurrent=payload.max_workers,
                    retry_limit=payload.retry_limit,
                    delay_min=payload.delay_min,
                    delay_max=payload.delay_max
                )
                sync_engine.sync_today_data(max_workers=payload.max_workers)
                sync_ok = True
            except Exception as ex:
                logger.error(f"后台当日数据同步任务执行发生未捕获异常: {ex}")
            finally:
                with _SYNC_LOCK:
                    if DataCenterSync.get_generation_id() == current_task_gen_id:
                        IS_SYNCING_LOCKED = False
                        LAST_ACTIVE_PAYLOAD = None
                        logger.info(f"[Sync Guard Gen {current_task_gen_id}] 全局当日数据同步运行锁已安全释放。")
            if sync_ok:
                _trigger_post_sync_boll_scan()

        background_tasks.add_task(sync_task_wrapper)

        msg = f"当日行情数据同步进程（第 {current_task_gen_id} 世代）点火起飞成功！"
        if current_task_gen_id > 0:
            msg = f"成功下达老一代优雅退役指令！新世代（第 {current_task_gen_id} 世代）当日数据同步已按最新参数顺利启动。"

        return {
            "success": True,
            "message": msg,
            "error": None
        }
    except Exception as e:
        with _SYNC_LOCK:
            if DataCenterSync.get_generation_id() == current_task_gen_id:
                IS_SYNCING_LOCKED = False
                LAST_ACTIVE_PAYLOAD = None
        logger.error(f"强制触发当日数据同步任务点火异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


# -------------------------------------------------------------------------

# -------------------------------------------------------------------------
# 4.5 后台同步状态查询接口
# -------------------------------------------------------------------------
@app.get("/api/jobs/sync-status")
def get_sync_status():
    """
    查询后台数据同步状态（支持独立守护进程和 FastAPI BackgroundTasks 两种模式）。
    返回最近一次同步的开始/结束时间、耗时、状态，以及数据库实际最新日K日期。
    """
    try:
        from datetime import date, timedelta
        from psycopg2 import sql
        with db.db_conn() as conn:
            cursor = conn.cursor()
            try:
                # 先确保状态表存在（daemon 未先跑过时也能查询）
                cursor.execute(
                    sql.SQL("""
                        CREATE TABLE IF NOT EXISTS {} (
                            key VARCHAR(32) PRIMARY KEY,
                            value TEXT,
                            updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                        );
                    """).format(sql.Identifier("data_sync_status"))
                )
                cursor.execute("SELECT key, value FROM data_sync_status;")
                rows = cursor.fetchall()
                status_map = {k: v for k, v in rows}

                cursor.execute("SELECT MAX(date) FROM daily_bars;")
                max_row = cursor.fetchone()
                max_bar_date = max_row[0].strftime("%Y-%m-%d") if max_row and max_row[0] else "N/A"

                today = today_beijing()
                weekday = today.weekday()
                expected_latest = today
                if weekday == 5:
                    expected_latest = today - timedelta(days=1)
                elif weekday == 6:
                    expected_latest = today - timedelta(days=2)

                data_is_fresh = (
                    isinstance(max_bar_date, str) and
                    max_bar_date != "N/A" and
                    date.fromisoformat(max_bar_date) >= expected_latest
                )

                return {
                    "success": True,
                    "data": {
                        "sync_status_table": status_map,
                        "actual_latest_bar_date": max_bar_date,
                        "expected_latest_date": expected_latest.strftime("%Y-%m-%d"),
                        "is_fresh": data_is_fresh,
                        "last_sync_status": status_map.get("last_status", "unknown"),
                        "last_sync_mode": status_map.get("last_mode", "none"),
                        "last_sync_duration_sec": status_map.get("last_duration_sec", "none"),
                    },
                    "error": None
                }
            finally:
                cursor.close()
    except Exception as e:
        logger.error(f"查询同步状态异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}

# -------------------------------------------------------------------------
# 2. K 线序列化辅助函数
# -------------------------------------------------------------------------
def _finite_or_none(row, key: str):
    if key not in row or pd.isna(row[key]):
        return None
    return float(row[key])


def _window_to_bars(df_window: pd.DataFrame, *, include_subpanes: bool = False) -> list:
    """将指标窗口 DataFrame 序列化为前端 K 线契约所需的 bar 字典列表。"""
    from backend.app.boll_pattern.pct_b import calc_pct_b

    df = df_window
    if (
        not df.empty
        and "pct_b" not in df.columns
        and "boll_upper" in df.columns
        and "boll_lower" in df.columns
    ):
        df = df.copy()
        df["pct_b"] = calc_pct_b(df["close"], df["boll_upper"], df["boll_lower"])

    bars = []
    for _, row in df.iterrows():
        bar = {
            "date": row["date"].strftime("%Y-%m-%d") if isinstance(row["date"], (date, datetime)) else str(row["date"]),
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row["volume"]),
            "boll_mid": _finite_or_none(row, "boll_mid"),
            "boll_upper": _finite_or_none(row, "boll_upper"),
            "boll_lower": _finite_or_none(row, "boll_lower"),
            "pct_b": _finite_or_none(row, "pct_b"),
        }
        if include_subpanes:
            bar["dif"] = _finite_or_none(row, "dif")
            bar["dea"] = _finite_or_none(row, "dea")
            bar["macd"] = _finite_or_none(row, "macd")
            bar["k"] = _finite_or_none(row, "k")
            bar["d"] = _finite_or_none(row, "d")
            bar["j"] = _finite_or_none(row, "j")
        bars.append(bar)
    return bars


# -------------------------------------------------------------------------
# 4.5 数据库与时序行情状态统计接口
# -------------------------------------------------------------------------
@app.get("/api/stats")
def get_database_statistics():
    """
    一键拉取本地数据仓库当前的宏观运行事实（个股总数、日K总行数、以及时序最大最新交易日）
    """
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        # 1. 统计 stocks 表中记录的股票总数
        cursor.execute("SELECT COUNT(*) as cnt FROM stocks;")
        total_stocks = cursor.fetchone()["cnt"]
        
        # 2. 统计已实际落库 K 线历史的去重个股数量 (完美契合需求)
        cursor.execute("SELECT COUNT(DISTINCT code) as cnt FROM daily_bars;")
        total_bars = cursor.fetchone()["cnt"]
        
        # 3. 统计 daily_bars 中已落库的最大最新日期
        cursor.execute("SELECT MAX(date) as max_dt FROM daily_bars;")
        max_dt_row = cursor.fetchone()
        latest_date = "N/A"
        if max_dt_row and max_dt_row["max_dt"]:
            latest_date = max_dt_row["max_dt"].strftime("%Y-%m-%d") if isinstance(max_dt_row["max_dt"], (date, datetime)) else str(max_dt_row["max_dt"])
            
        return {
            "success": True,
            "data": {
                "total_stocks": total_stocks,
                "total_bars": total_bars,
                "latest_bar_date": latest_date
            },
            "error": None
        }
    except Exception as e:
        logger.error(f"提取本地数据仓库状态事实异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}
    finally:
        cursor.close()
        db.release(conn)


# -------------------------------------------------------------------------
# 4.6 实时服务器日志监控接口
# -------------------------------------------------------------------------
@app.get("/api/logs")
def get_server_logs(lines: int = Query(20, description="读取的尾部日志行数")):
    """
    提取本地运行日志文件 logs/backend_app.log 的尾部行，全力支持前端极客终端实时渲染
    """
    # 限制单次读取行数上限，避免读取超大日志文件造成内存峰值
    lines = max(1, min(int(lines), 200))
    log_file = "logs/backend_app.log"
    if not os.path.exists(log_file):
        return {"success": True, "data": {"logs": ["📝 暂无本地日志事实记录，请先通过同步按钮触发激活。"]}, "error": None}
    try:
        with open(log_file, "r", encoding="utf-8", errors="ignore") as f:
            all_lines = f.readlines()
            tail_lines = all_lines[-lines:]
            tail_lines = [line.strip() for line in tail_lines if line.strip()]
        return {"success": True, "data": {"logs": tail_lines}, "error": None}
    except Exception as e:
        logger.error(f"读取服务端日志异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


# -------------------------------------------------------------------------
# 5. 布林编排（Pattern）API
# -------------------------------------------------------------------------
IS_BOLL_PATTERN_SCANNING = False
_BOLL_PATTERN_SCAN_LOCK = threading.Lock()


def _trigger_post_sync_boll_scan(window_days: int = 60) -> None:
    """行情同步成功后触发编排扫描；与手动 scan job 共用锁，失败仅记日志。"""
    global IS_BOLL_PATTERN_SCANNING
    with _BOLL_PATTERN_SCAN_LOCK:
        if IS_BOLL_PATTERN_SCANNING:
            logger.info("布林编排扫描已在运行，跳过同步下游触发。")
            return
        IS_BOLL_PATTERN_SCANNING = True
    try:
        from backend.app.boll_pattern.scanner import run_post_sync_boll_scan
        logger.info("同步成功，启动下游布林编排扫描 window_days=%s", window_days)
        run_post_sync_boll_scan(window_days=window_days)
        if settings.PSE_PUBLICATION_ENABLED:
            from backend.app.core.timeutil import today_beijing
            from backend.app.pse.runner import run_post_sync_pse_scan
            sync_event_id = str(today_beijing().isoformat())
            try:
                with db.db_cursor(dict_cursor=True) as (_conn, cur):
                    cur.execute("SELECT MAX(date) AS d FROM daily_bars;")
                    r = cur.fetchone()
                    if r and r.get("d"):
                        sync_event_id = str(r["d"])
            except Exception:
                pass
            run_post_sync_pse_scan(
                sync_event_id=f"daily_sync:{sync_event_id}",
                origin="web_sync",
                window_days=window_days,
            )
    except Exception as ex:
        logger.error("同步下游布林编排扫描异常: %s", ex)
    finally:
        with _BOLL_PATTERN_SCAN_LOCK:
            IS_BOLL_PATTERN_SCANNING = False


@app.get("/api/boll-patterns")
def list_boll_patterns(include_disabled: bool = Query(True, description="是否包含已禁用编排")):
    """列出库中布林编排（权威源）；附带 effective 合并结果。"""
    try:
        from backend.app.boll_pattern.loader import thresholds_to_jsonable
        from backend.app.boll_pattern.repository import (
            get_settings,
            list_patterns,
            seed_from_yaml,
            serialize_pattern_for_api,
        )
        seed_from_yaml()
        settings = get_settings()
        patterns = list_patterns(include_disabled=include_disabled)
        return {
            "success": True,
            "data": {
                "patterns": [serialize_pattern_for_api(p, settings) for p in patterns],
                "enabled_count": sum(1 for p in patterns if p.get("enabled")),
                "settings": {
                    "zone_thresholds": thresholds_to_jsonable(settings["zone_thresholds"]),
                    "denoise_min_len": settings["denoise_min_len"],
                },
            },
            "error": None,
        }
    except Exception as e:
        logger.error(f"列出布林编排异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}: {e}"}


@app.post("/api/boll-patterns/preview")
def preview_boll_pattern(payload: BollPatternPreviewPayload):
    """
    单票编排试跑（不落库）：按 as_of + window_days 镜像正式扫描匹配算法，
    使用请求体中的草稿 effective 尺子与 regex。
    """
    try:
        import re as _re
        from datetime import datetime as _dt
        from backend.app.boll_pattern.loader import normalize_zone_thresholds
        from backend.app.boll_pattern.scanner import BollPatternScanner

        code = (payload.code or "").lower().strip()
        if not code:
            return {"success": False, "data": None, "error": "code 不能为空"}
        regex = (payload.regex or "").strip()
        if not regex:
            return {"success": False, "data": None, "error": "regex 不能为空"}
        try:
            _re.compile(regex)
        except _re.error as ex:
            return {"success": False, "data": None, "error": f"regex 无效: {ex}"}
        try:
            zt = normalize_zone_thresholds(payload.zone_thresholds)
        except (TypeError, ValueError) as ex:
            return {"success": False, "data": None, "error": f"zone_thresholds 无效: {ex}"}

        as_of = None
        if payload.as_of:
            try:
                as_of = _dt.strptime(payload.as_of, "%Y-%m-%d").date()
            except ValueError:
                return {"success": False, "data": None, "error": "as_of 须为 YYYY-MM-DD"}

        pattern = {
            "id": (payload.pattern_id or "").strip() or "draft",
            "name": (payload.pattern_name or "").strip()
            or (payload.pattern_id or "").strip()
            or "草稿",
            "regex": regex,
            "min_total_days": int(payload.min_total_days or 0),
            "period": (payload.period or "daily").strip().lower() or "daily",
            "zone_thresholds": zt,
            "denoise_min_len": int(payload.denoise_min_len or 0),
            "edges": payload.edges or [],
            "indicators": payload.indicators or [],
        }
        data = BollPatternScanner().preview_one(
            code,
            pattern,
            window_days=payload.window_days,
            as_of=as_of,
            period=pattern["period"],
        )
        return {"success": True, "data": data, "error": None}
    except ValueError as e:
        return {"success": False, "data": None, "error": str(e)}
    except Exception as e:
        logger.error(f"布林编排试跑异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}: {e}"}


@app.post("/api/boll-patterns")
def create_boll_pattern(payload: BollPatternCreatePayload):
    """新建编排（id 唯一且此后不可改）。"""
    try:
        from backend.app.boll_pattern.repository import create_pattern, get_settings, serialize_pattern_for_api
        row = create_pattern(payload.model_dump())
        return {
            "success": True,
            "data": serialize_pattern_for_api(row, get_settings()),
            "error": None,
        }
    except ValueError as e:
        return {"success": False, "data": None, "error": str(e)}
    except Exception as e:
        logger.error(f"创建布林编排异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}: {e}"}


@app.post("/api/boll-patterns/reorder")
def reorder_boll_patterns(payload: BollPatternReorderPayload):
    """按有序 id 列表重写全局 sort_order；影响管理表与扫描下拉。"""
    try:
        from backend.app.boll_pattern.repository import (
            get_settings,
            reorder_patterns,
            serialize_pattern_for_api,
        )
        rows = reorder_patterns(payload.ordered_ids)
        settings = get_settings()
        return {
            "success": True,
            "data": {
                "patterns": [serialize_pattern_for_api(p, settings) for p in rows],
            },
            "error": None,
        }
    except ValueError as e:
        return {"success": False, "data": None, "error": str(e)}
    except Exception as e:
        logger.error(f"重排布林编排异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}: {e}"}


@app.put("/api/boll-patterns/{pattern_id}")
def update_boll_pattern(pattern_id: str, payload: BollPatternUpdatePayload):
    """更新编排；不可改 id。无物理删除，用 enabled=false 软禁用。"""
    try:
        from backend.app.boll_pattern.repository import (
            get_settings,
            serialize_pattern_for_api,
            update_pattern,
        )
        data = payload.model_dump(exclude_unset=True)
        clear_zone = data.pop("clear_zone_override", False)
        clear_denoise = data.pop("clear_denoise_override", False)
        if clear_zone:
            data["zone_thresholds"] = None
        if clear_denoise:
            data["denoise_min_len"] = None
        # 未传且未 clear 的覆盖字段不要误写成 None
        if "zone_thresholds" not in data and not clear_zone:
            data.pop("zone_thresholds", None)
        if "denoise_min_len" not in data and not clear_denoise:
            data.pop("denoise_min_len", None)
        row = update_pattern(pattern_id, data)
        return {
            "success": True,
            "data": serialize_pattern_for_api(row, get_settings()),
            "error": None,
        }
    except ValueError as e:
        return {"success": False, "data": None, "error": str(e)}
    except Exception as e:
        logger.error(f"更新布林编排异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}: {e}"}


@app.post("/api/boll-patterns/{pattern_id}/disable")
def disable_boll_pattern(pattern_id: str):
    """软禁用编排（不物理删除，历史命中保留）。"""
    try:
        from backend.app.boll_pattern.repository import (
            disable_pattern,
            get_settings,
            serialize_pattern_for_api,
        )
        row = disable_pattern(pattern_id)
        return {
            "success": True,
            "data": serialize_pattern_for_api(row, get_settings()),
            "error": None,
        }
    except ValueError as e:
        return {"success": False, "data": None, "error": str(e)}
    except Exception as e:
        logger.error(f"禁用布林编排异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}: {e}"}


@app.get("/api/boll-pattern-settings")
def get_boll_pattern_settings():
    """全局分区尺子。"""
    try:
        from backend.app.boll_pattern.loader import thresholds_to_jsonable
        from backend.app.boll_pattern.repository import get_settings, seed_from_yaml
        seed_from_yaml()
        s = get_settings()
        return {
            "success": True,
            "data": {
                "zone_thresholds": thresholds_to_jsonable(s["zone_thresholds"]),
                "denoise_min_len": s["denoise_min_len"],
            },
            "error": None,
        }
    except Exception as e:
        logger.error(f"读取编排全局设置异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}: {e}"}


@app.put("/api/boll-pattern-settings")
def put_boll_pattern_settings(payload: BollPatternSettingsPayload):
    """更新全局分区尺子；下次扫描生效。"""
    try:
        from backend.app.boll_pattern.loader import thresholds_to_jsonable
        from backend.app.boll_pattern.repository import update_settings
        s = update_settings(payload.zone_thresholds, payload.denoise_min_len)
        return {
            "success": True,
            "data": {
                "zone_thresholds": thresholds_to_jsonable(s["zone_thresholds"]),
                "denoise_min_len": s["denoise_min_len"],
            },
            "error": None,
        }
    except ValueError as e:
        return {"success": False, "data": None, "error": str(e)}
    except Exception as e:
        logger.error(f"更新编排全局设置异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}: {e}"}


@app.get("/api/jobs/scan-boll-patterns/status")
def get_boll_pattern_scan_status():
    """查询布林编排扫描进度（供前端轮询）。"""
    try:
        from backend.app.boll_pattern.scanner import get_scan_progress
        progress = get_scan_progress()
        # 与进程锁对齐：锁占用时也视为 running
        with _BOLL_PATTERN_SCAN_LOCK:
            locked = IS_BOLL_PATTERN_SCANNING
        if locked and not progress.get("running"):
            progress = {**progress, "running": True, "phase": progress.get("phase") or "preparing"}
        return {"success": True, "data": progress, "error": None}
    except Exception as e:
        logger.error(f"查询布林编排扫描状态异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


@app.post("/api/jobs/scan-boll-patterns")
def trigger_boll_pattern_scan(payload: BollPatternScanPayload, background_tasks: BackgroundTasks):
    """异步触发布林编排扫描（BackgroundTasks）；一次任务只跑一个 period（ADR 0006）。"""
    global IS_BOLL_PATTERN_SCANNING
    if payload.window_days <= 0:
        return {"success": False, "data": None, "error": "window_days 必须 > 0"}
    period = (payload.period or "daily").strip().lower()
    if period not in ("daily", "weekly", "monthly"):
        return {"success": False, "data": None, "error": "period 须为 daily | weekly | monthly"}

    with _BOLL_PATTERN_SCAN_LOCK:
        if IS_BOLL_PATTERN_SCANNING:
            return {
                "success": False,
                "data": None,
                "error": "布林编排扫描任务正在运行中，请稍后再试。",
            }
        IS_BOLL_PATTERN_SCANNING = True

    try:
        from backend.app.boll_pattern.scanner import begin_scan_progress
        begin_scan_progress(
            window_days=payload.window_days,
            scan_date=payload.scan_date,
            period=period,
        )
    except Exception as ex:
        logger.warning("初始化编排扫描进度失败: %s", ex)

    def _scan_wrapper():
        global IS_BOLL_PATTERN_SCANNING
        try:
            from datetime import datetime as _dt
            from backend.app.boll_pattern.scanner import BollPatternScanner
            scan_day = None
            if payload.scan_date:
                scan_day = _dt.strptime(payload.scan_date, "%Y-%m-%d").date()
            scanner = BollPatternScanner()
            summary = scanner.run_scan(
                window_days=payload.window_days,
                codes=payload.codes,
                scan_date=scan_day,
                period=period,
            )
            logger.info("布林编排后台扫描结束: %s", summary)
        except Exception as ex:
            logger.error(f"布林编排后台扫描异常: {ex}")
            try:
                from backend.app.boll_pattern.scanner import get_scan_progress, _update_scan_progress
                from backend.app.core.timeutil import isoformat_beijing, now_beijing
                prog = get_scan_progress()
                if prog.get("running") or prog.get("phase") in ("preparing", "scanning"):
                    _update_scan_progress(
                        running=False,
                        phase="failed",
                        message=f"扫描失败: {ex}",
                        finished_at=isoformat_beijing(now_beijing()),
                        error=str(ex)[:500],
                    )
            except Exception:
                pass
        finally:
            with _BOLL_PATTERN_SCAN_LOCK:
                IS_BOLL_PATTERN_SCANNING = False

    background_tasks.add_task(_scan_wrapper)
    return {
        "success": True,
        "message": f"布林编排扫描已启动（period={period}, window_days={payload.window_days}）",
        "data": {"window_days": payload.window_days, "period": period},
        "error": None,
    }


@app.get("/api/boll-pattern-matches")
def get_boll_pattern_matches(
    pattern_id: str | None = Query(None, description="编排 id 过滤"),
    period: str | None = Query(
        None,
        description="按编排周期过滤 daily|weekly|monthly；空=全部",
    ),
    end_within_days: int | None = Query(
        3,
        description="近端结束：保留 end_date 落在最近 N 根同周期 Bar 内；0=不过滤",
    ),
    scan_date: str | None = Query(None, description="按 scan_date 过滤 YYYY-MM-DD"),
    order_by: str = Query("score", description="排序：score（默认）或 end_date"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    """查询编排命中；end_within 按 period 的 Bar 根数计（ADR 0006）。"""
    conn = get_db_connection()
    cursor = conn.cursor()
    discard_conn = False
    try:
        from backend.app.boll_pattern.scanner import recent_bar_end_dates
        # 读路径不跑 ensure_tables/seed，避免与扫描写库抢连接、DDL 失败拖垮列表

        period_n = None
        if period:
            period_n = period.strip().lower()
            if period_n not in ("daily", "weekly", "monthly"):
                return {"success": False, "data": None, "error": "period 须为 daily | weekly | monthly"}

        clauses = ["1=1"]
        params: list = []
        if pattern_id:
            clauses.append("m.pattern_id = %s")
            params.append(pattern_id)
        if period_n:
            clauses.append("COALESCE(bp.period, 'daily') = %s")
            params.append(period_n)
        if scan_date:
            clauses.append("m.scan_date = %s")
            params.append(scan_date)

        # end_within：同周期最近 N 根 Bar 的结束日
        if end_within_days is not None and end_within_days > 0:
            filter_period = period_n or "daily"
            cutoff_dates = recent_bar_end_dates(filter_period, int(end_within_days))
            if not cutoff_dates:
                return {"success": True, "data": {"items": [], "total": 0}, "error": None}
            clauses.append("m.end_date = ANY(%s)")
            params.append(cutoff_dates)

        where_sql = " AND ".join(clauses)
        if order_by == "end_date":
            order_sql = "m.end_date DESC, m.code ASC"
        else:
            order_sql = "m.score DESC NULLS LAST, m.end_date DESC, m.code ASC"

        # JOIN boll_patterns 以支持 period 过滤与展示；收藏表标星
        join_sql = """
            FROM pattern_match_result m
            LEFT JOIN stocks s ON s.code = m.code
            LEFT JOIN boll_patterns bp ON bp.id = m.pattern_id
            LEFT JOIN pattern_match_favorite f
              ON f.code = m.code AND f.pattern_id = m.pattern_id
             AND f.start_date = m.start_date AND f.end_date = m.end_date
        """

        cursor.execute(
            f"SELECT COUNT(*) AS cnt {join_sql} WHERE {where_sql};",
            params,
        )
        total = int(cursor.fetchone()["cnt"])

        cursor.execute(
            f"""
            SELECT m.id, m.code, s.name, m.pattern_id,
                   COALESCE(bp.name, m.pattern_name) AS pattern_name,
                   COALESCE(bp.period, 'daily') AS period,
                   m.start_date, m.end_date, m.matched_states, m.score, m.score_detail,
                   m.edge_hits, m.indicator_hits, m.scan_date, m.window_days, m.updated_at,
                   f.id AS favorite_id, COALESCE(f.note, '') AS favorite_note
            {join_sql}
            WHERE {where_sql}
            ORDER BY {order_sql}
            LIMIT %s OFFSET %s;
            """,
            params + [limit, offset],
        )
        rows = cursor.fetchall()
        items = []
        for r in rows:
            edge_hits = r.get("edge_hits")
            if isinstance(edge_hits, str):
                import json as _json
                try:
                    edge_hits = _json.loads(edge_hits)
                except Exception:
                    edge_hits = []
            if edge_hits is None:
                edge_hits = []
            indicator_hits = r.get("indicator_hits")
            if isinstance(indicator_hits, str):
                import json as _json
                try:
                    indicator_hits = _json.loads(indicator_hits)
                except Exception:
                    indicator_hits = []
            if indicator_hits is None:
                indicator_hits = []
            score_detail = r.get("score_detail")
            if isinstance(score_detail, str):
                import json as _json
                try:
                    score_detail = _json.loads(score_detail)
                except Exception:
                    score_detail = {}
            if not isinstance(score_detail, dict):
                score_detail = {}
            fav_id = r.get("favorite_id")
            items.append({
                "id": r["id"],
                "code": r["code"],
                "name": r.get("name"),
                "pattern_id": r["pattern_id"],
                "pattern_name": r["pattern_name"],
                "period": r.get("period") or "daily",
                "start_date": r["start_date"].isoformat() if r["start_date"] else None,
                "end_date": r["end_date"].isoformat() if r["end_date"] else None,
                "matched_states": r["matched_states"],
                "score": float(r["score"]) if r["score"] is not None else None,
                "score_detail": score_detail,
                "edge_hits": edge_hits,
                "indicator_hits": indicator_hits,
                "scan_date": r["scan_date"].isoformat() if r["scan_date"] else None,
                "window_days": r["window_days"],
                "updated_at": isoformat_beijing(r.get("updated_at")),
                "favorited": fav_id is not None,
                "favorite_id": fav_id,
                "favorite_note": r.get("favorite_note") or "",
            })
        return {
            "success": True,
            "data": {
                "items": items,
                "total": total,
                "limit": limit,
                "offset": offset,
                "order_by": order_by,
                "period": period_n,
            },
            "error": None,
        }
    except Exception as e:
        import psycopg2
        if isinstance(e, (psycopg2.OperationalError, psycopg2.InterfaceError)):
            discard_conn = True
        logger.error(f"查询布林编排命中异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}
    finally:
        try:
            cursor.close()
        except Exception:
            pass
        db.release(conn, discard=discard_conn)


@app.get("/api/boll-pattern-favorites")
def get_boll_pattern_favorites(
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    """收藏夹列表：按收藏时间倒序。"""
    try:
        from backend.app.boll_pattern.favorites import list_favorites
        items, total = list_favorites(limit=limit, offset=offset)
        return {
            "success": True,
            "data": {"items": items, "total": total, "limit": limit, "offset": offset},
            "error": None,
        }
    except Exception as e:
        logger.error(f"查询布林收藏异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


@app.post("/api/boll-pattern-favorites")
def create_boll_pattern_favorite(payload: BollFavoriteCreatePayload):
    """收藏一条扫描命中（快照）。"""
    try:
        from backend.app.boll_pattern.favorites import add_favorite
        item = add_favorite(payload.model_dump())
        return {"success": True, "data": item, "error": None, "message": "已收藏"}
    except ValueError as e:
        return {"success": False, "data": None, "error": str(e)}
    except Exception as e:
        logger.error(f"收藏布林命中异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


@app.patch("/api/boll-pattern-favorites/{favorite_id}")
def patch_boll_pattern_favorite(favorite_id: int, payload: BollFavoriteNotePayload):
    """更新收藏备注。"""
    try:
        from backend.app.boll_pattern.favorites import update_favorite_note
        item = update_favorite_note(favorite_id, payload.note or "")
        if not item:
            return {"success": False, "data": None, "error": "收藏不存在"}
        return {"success": True, "data": item, "error": None, "message": "备注已保存"}
    except Exception as e:
        logger.error(f"更新布林收藏备注异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


@app.delete("/api/boll-pattern-favorites/{favorite_id}")
def delete_boll_pattern_favorite(favorite_id: int):
    """取消收藏。"""
    try:
        from backend.app.boll_pattern.favorites import delete_favorite
        ok = delete_favorite(favorite_id)
        if not ok:
            return {"success": False, "data": None, "error": "收藏不存在"}
        return {"success": True, "data": {"id": favorite_id}, "error": None, "message": "已取消收藏"}
    except Exception as e:
        logger.error(f"取消布林收藏异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


# -------------------------------------------------------------------------
# 4.8b 个股收藏（通达信 PSE收藏板块）
# -------------------------------------------------------------------------
@app.get("/api/stock-favorites")
def get_stock_favorites(
    limit: int = Query(500, ge=1, le=2000),
    offset: int = Query(0, ge=0),
    code: str | None = Query(None, description="若传入则只查该代码是否已收藏"),
):
    """个股收藏列表；传 code 时返回单条状态。"""
    try:
        from backend.app.stock_favorites import get_stock_favorite, list_stock_favorites

        if code and str(code).strip():
            item = get_stock_favorite(code)
            return {
                "success": True,
                "data": {"favorited": item is not None, "item": item},
                "error": None,
            }
        items, total = list_stock_favorites(limit=limit, offset=offset)
        return {"success": True, "data": {"items": items, "total": total}, "error": None}
    except Exception as e:
        logger.error(f"查询个股收藏异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


@app.post("/api/stock-favorites")
def create_stock_favorite(payload: StockFavoriteCreatePayload):
    """收藏一只股票（按 code upsert）。"""
    try:
        from backend.app.stock_favorites import add_stock_favorite

        item = add_stock_favorite(code=payload.code, name=payload.name, note=payload.note)
        return {"success": True, "data": item, "error": None, "message": "已收藏"}
    except ValueError as e:
        return {"success": False, "data": None, "error": str(e)}
    except Exception as e:
        logger.error(f"收藏个股异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


@app.delete("/api/stock-favorites/{code}")
def delete_stock_favorite_api(code: str):
    """取消个股收藏。"""
    try:
        from backend.app.stock_favorites import delete_stock_favorite

        ok = delete_stock_favorite(code)
        if not ok:
            return {"success": False, "data": None, "error": "收藏不存在"}
        return {"success": True, "data": {"code": code}, "error": None, "message": "已取消收藏"}
    except Exception as e:
        logger.error(f"取消个股收藏异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


@app.get("/api/stocks/{symbol}/bars")
def get_stock_bars_with_boll(
    symbol: str = Path(..., description="股票代码 (如 sz000002)"),
    end_date: str | None = Query(None, description="截止日 YYYY-MM-DD，默认取最新交易日"),
    period: str = Query("daily", description="K 线周期：daily | weekly | monthly（ADR 0005）"),
    lookback_bars: int | None = Query(
        None, ge=30, le=500, description="返回窗口的当前周期 K 根数（优先于 lookback_days）"
    ),
    lookback_days: int = Query(
        120, ge=30, le=500, description="兼容别名：等同 lookback_bars（当前周期根数，非日历日）"
    ),
    forward_bars: int = Query(
        0,
        ge=0,
        le=500,
        description="在 end_date 之后再附带最多 N 根同周期 K（命中详情看后续至最新；无更多数据则为 0）",
    ),
):
    """
    返回个股 OHLCV + 布林三轨 + Chart Subpane（通达信 MACD/KDJ）。
    日/周/月：读时从 daily_bars 聚合；副图在完整暖机序列上计算后再截 lookback_bars（ADR 0003/0005）。
    """
    try:
        from backend.app.chart_subpane import apply_chart_subpanes
        from backend.app.market_pipeline import (
            COMPARE_LOOKBACK_DAYS,
            prepare_chart_bars,
            resolve_chart_forward_end,
        )

        code = symbol.lower().strip()
        period_norm = (period or "daily").strip().lower()
        if period_norm not in ("daily", "weekly", "monthly"):
            return {"success": False, "data": None, "error": "period 须为 daily | weekly | monthly"}
        n_bars = int(lookback_bars if lookback_bars is not None else lookback_days)
        n_forward_req = int(forward_bars or 0)

        if end_date:
            target = datetime.strptime(end_date, "%Y-%m-%d").date()
        else:
            with db.db_cursor(dict_cursor=True) as (conn, cur):
                cur.execute("SELECT MAX(date) AS d FROM daily_bars WHERE code = %s;", (code,))
                row = cur.fetchone()
            if not row or not row.get("d"):
                return {"success": False, "data": None, "error": "该股票暂无行情数据"}
            target = row["d"] if isinstance(row["d"], date) else datetime.strptime(str(row["d"]), "%Y-%m-%d").date()
            # 已是最新截止日时，forward 无意义
            n_forward_req = 0

        effective_end = target
        actual_forward = 0
        if n_forward_req > 0:
            effective_end, actual_forward = resolve_chart_forward_end(
                code,
                target,
                period=period_norm,  # type: ignore[arg-type]
                forward_bars=n_forward_req,
            )

        n_display = n_bars + actual_forward
        df_full = prepare_chart_bars(code, effective_end, period=period_norm, lookback_bars=n_display)
        if df_full.empty:
            return {"success": False, "data": None, "error": "行情数据不足"}

        df_full = apply_chart_subpanes(df_full)
        df_out = df_full.tail(n_display).copy().reset_index(drop=True)
        if df_out.empty:
            return {"success": False, "data": None, "error": "行情数据不足"}

        bars = _window_to_bars(df_out, include_subpanes=True)
        return {
            "success": True,
            "data": {
                "code": code,
                "end_date": effective_end.isoformat(),
                "anchor_end_date": target.isoformat(),
                "period": period_norm,
                "lookback_bars": n_bars,
                "forward_bars": actual_forward,
                "bars": bars,
                "calc_lookback_days": COMPARE_LOOKBACK_DAYS,
            },
            "error": None,
        }
    except Exception as e:
        logger.error(f"查询个股 bars 异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


@app.get("/api/stocks/{symbol}/boll-states")
def get_stock_boll_states_api(
    symbol: str = Path(..., description="股票代码 (如 sz000002)"),
    limit: int = Query(60, ge=1, le=500, description="返回最近多少根当前周期 K 的 zone"),
    period: str = Query("daily", description="K 线周期：daily | weekly | monthly；日线读库，周/月现算"),
):
    """单股 %B/zone 状态序列（验真用）。边条件仍仅日线编排可配。"""
    try:
        from backend.app.boll_pattern.scanner import get_stock_boll_states
        period_norm = (period or "daily").strip().lower()
        if period_norm not in ("daily", "weekly", "monthly"):
            return {"success": False, "data": None, "error": "period 须为 daily | weekly | monthly"}
        states = get_stock_boll_states(symbol, limit=limit, period=period_norm)
        zones = "".join(s["zone"] for s in states)
        return {
            "success": True,
            "data": {
                "code": symbol.lower().strip(),
                "period": period_norm,
                "states": states,
                "state_string": zones,
            },
            "error": None,
        }
    except Exception as e:
        logger.error(f"查询个股布林状态异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


# -------------------------------------------------------------------------
# 4.7 股票模糊搜索（须注册在 /api/stocks/{symbol} 之前，避免 search 被当成代码）
# -------------------------------------------------------------------------
@app.get("/api/stocks/search")
def search_stocks(
    q: str = Query(..., min_length=1, description="名称、代码或拼音首字母关键词"),
    limit: int = Query(10, ge=1, le=50, description="返回条数上限"),
):
    """按 code / name / 拼音首字母前缀匹配股票池，供个股走势联想搜索。"""
    from backend.app.core.pinyin_abbr import ensure_stocks_pinyin_column

    try:
        ensure_stocks_pinyin_column(backfill=True)
    except Exception as ex:
        logger.warning("搜索前拼音列确保失败（继续尝试查询）: %s", ex)

    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        raw = (q or "").strip()
        if not raw:
            return {"success": True, "data": {"items": []}, "error": None}

        needle = raw.lower()
        like = f"%{needle}%"
        name_like = f"%{raw}%"
        digits = "".join(ch for ch in needle if ch.isdigit())
        six = digits if len(digits) == 6 else None
        # 纯字母且长度≥2 才启用拼音前缀（单字母噪音过大）
        letter_only = needle.isalpha()
        use_pinyin = letter_only and len(needle) >= 2
        pinyin_prefix = f"{needle}%" if use_pinyin else None

        # 纯字母：拼音全等/前缀优先；含数字：保持名称/代码优先
        if letter_only:
            order_sql = """
              CASE
                WHEN %s AND name_pinyin_abbr = %s THEN 0
                WHEN %s AND name_pinyin_abbr LIKE %s THEN 1
                WHEN name = %s THEN 2
                WHEN name ILIKE %s THEN 3
                WHEN code = %s THEN 4
                WHEN %s IS NOT NULL AND RIGHT(code, 6) = %s THEN 5
                WHEN code ILIKE %s THEN 6
                ELSE 7
              END
            """
            order_params = (
                use_pinyin,
                needle,
                use_pinyin,
                pinyin_prefix or "",
                raw,
                f"{raw}%",
                needle,
                six,
                six,
                like,
            )
        else:
            order_sql = """
              CASE
                WHEN name = %s THEN 0
                WHEN name ILIKE %s THEN 1
                WHEN code = %s THEN 2
                WHEN %s IS NOT NULL AND RIGHT(code, 6) = %s THEN 3
                WHEN code ILIKE %s THEN 4
                WHEN %s AND name_pinyin_abbr = %s THEN 5
                WHEN %s AND name_pinyin_abbr LIKE %s THEN 6
                ELSE 7
              END
            """
            order_params = (
                raw,
                f"{raw}%",
                needle,
                six,
                six,
                like,
                use_pinyin,
                needle,
                use_pinyin,
                pinyin_prefix or "",
            )

        cursor.execute(
            f"""
            SELECT code, name, board, industry
            FROM stocks
            WHERE code ILIKE %s
               OR name ILIKE %s
               OR (%s IS NOT NULL AND RIGHT(code, 6) = %s)
               OR (%s AND name_pinyin_abbr LIKE %s)
            ORDER BY
              {order_sql},
              code ASC
            LIMIT %s;
            """,
            (
                like,
                name_like,
                six,
                six,
                use_pinyin,
                pinyin_prefix or "",
                *order_params,
                int(limit),
            ),
        )
        rows = cursor.fetchall() or []
        items = [dict(r) for r in rows]
        return {"success": True, "data": {"items": items, "q": raw}, "error": None}
    except Exception as e:
        logger.error(f"股票模糊搜索异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}
    finally:
        cursor.close()
        db.release(conn)


# -------------------------------------------------------------------------
# 4.8 单个股基本面字典极速查询接口
# -------------------------------------------------------------------------
@app.get("/api/stocks/{symbol}")
def get_stock_fundamental_details(symbol: str = Path(..., description="股票代码 (如 sz000002)")):
    """
    拉取本地 Stocks 字典表中单只个股的基础信息（如中文名称、板块分类），支持前端实时校验与回显
    """
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT code, name, board, industry FROM stocks WHERE code = %s;", (symbol.lower().strip(),))
        row = cursor.fetchone()
        if not row:
            return {"success": False, "data": None, "error": f"股票池中暂未找到此代码"}
        return {"success": True, "data": dict(row), "error": None}
    except Exception as e:
        logger.error(f"查询股票基本面异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}
    finally:
        cursor.close()
        db.release(conn)


# -------------------------------------------------------------------------
# 4.9 通达信自定义板块导出
# -------------------------------------------------------------------------
@app.get("/api/tdx/detect")
def detect_tdx_install():
    """探测本机常见通达信安装根目录。"""
    try:
        from backend.app.tdx_export import detect_tdx_root, resolve_blocknew_dir

        root = detect_tdx_root()
        if not root:
            return {"success": True, "data": {"tdx_root": None, "block_dir": None}, "error": None}
        block_dir = resolve_blocknew_dir(root)
        return {
            "success": True,
            "data": {
                "tdx_root": root,
                "block_dir": str(block_dir) if block_dir.is_dir() else None,
            },
            "error": None,
        }
    except Exception as e:
        logger.error(f"探测通达信路径异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


@app.post("/api/tdx/export-block")
def export_tdx_block(payload: TdxExportPayload):
    """将代码列表写入通达信自定义板块 .blk，并注册/更新 blocknew.cfg。"""
    try:
        from backend.app.tdx_export import export_block

        if not payload.codes:
            return {"success": False, "data": None, "error": "codes 不能为空"}
        result = export_block(
            payload.tdx_root,
            payload.codes,
            block_name=payload.block_name,
            block_abbr=payload.block_abbr,
        )
        return {"success": True, "data": result, "error": None}
    except ValueError as e:
        return {"success": False, "data": None, "error": str(e)}
    except FileNotFoundError as e:
        return {"success": False, "data": None, "error": str(e)}
    except Exception as e:
        logger.error(f"通达信板块导出异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}: {e}"}


@app.get("/api/tdx/bridge/status")
def tdx_bridge_status():
    """桥接队列状态（不含口令明文）。"""
    try:
        from backend.app.tdx_bridge import status

        return {"success": True, "data": status(), "error": None}
    except Exception as e:
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


@app.post("/api/tdx/bridge/push")
def tdx_bridge_push(
    payload: TdxBridgePushPayload,
    x_tdx_bridge_token: str | None = Header(None, alias="X-TDX-Bridge-Token"),
    token: str | None = Query(None),
):
    """网页端推送待导入任务；本机助手 pull 后写入通达信。"""
    try:
        from backend.app.tdx_bridge import check_token, push_job

        auth = x_tdx_bridge_token or token
        if not check_token(auth):
            return {"success": False, "data": None, "error": "桥接口令无效，请检查系统设置中的 TDX 桥接口令"}
        data = push_job(
            payload.codes,
            block_name=payload.block_name,
            block_abbr=payload.block_abbr,
        )
        return {"success": True, "data": data, "error": None}
    except ValueError as e:
        return {"success": False, "data": None, "error": str(e)}
    except Exception as e:
        logger.error(f"通达信桥接 push 异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


@app.get("/api/tdx/bridge/pull")
def tdx_bridge_pull(
    x_tdx_bridge_token: str | None = Header(None, alias="X-TDX-Bridge-Token"),
    token: str | None = Query(None),
):
    """本机助手拉取待写入任务（不消费；ack 后清除）。"""
    try:
        from backend.app.tdx_bridge import check_token, peek_job

        auth = x_tdx_bridge_token or token
        if not check_token(auth):
            return {"success": False, "data": None, "error": "桥接口令无效"}
        return {"success": True, "data": {"job": peek_job()}, "error": None}
    except Exception as e:
        logger.error(f"通达信桥接 pull 异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


@app.post("/api/tdx/bridge/ack")
def tdx_bridge_ack(
    payload: TdxBridgeAckPayload,
    x_tdx_bridge_token: str | None = Header(None, alias="X-TDX-Bridge-Token"),
    token: str | None = Query(None),
):
    """本机助手确认已写入，清除队列任务。"""
    try:
        from backend.app.tdx_bridge import ack_job, check_token

        auth = x_tdx_bridge_token or token
        if not check_token(auth):
            return {"success": False, "data": None, "error": "桥接口令无效"}
        ok = ack_job(payload.id)
        return {"success": True, "data": {"acked": ok}, "error": None}
    except Exception as e:
        logger.error(f"通达信桥接 ack 异常: {e}")
        return {"success": False, "data": None, "error": f"操作失败: {type(e).__name__}"}


# -------------------------------------------------------------------------
# 服务器生命周期由上方 lifespan 管理（启动检查表结构与种子、关闭释放连接池）
# -------------------------------------------------------------------------
