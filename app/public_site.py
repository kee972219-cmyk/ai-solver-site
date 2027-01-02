"""公网问答站后端（FastAPI + SSE 流式 + 静态前端）。

启动：
    .venv\\Scripts\\python.exe -m app.public_site
    浏览器打开 http://127.0.0.1:8787

接口：
    GET  /healthz          存活探针（{"ok": true}）
    GET  /api/status       模型/队列状态与前端限制
    POST /api/ask          同步返回 {"answer", "elapsed_ms", "backend"}
    POST /api/ask/stream   SSE：meta / delta / done / error
    GET  /api/desktop/latest  桌面版最新 Release 版本信息（客户端检查更新用）
    GET  /download/windows    桌面版安装包下载（代理 GitHub Release 资产）
    静态资源              web/ 目录（index.html / style.css / app.js）

推理模式（SITE_MODE）：
    local（默认）  本机 llama.cpp Q4_K_M（失败自动回退 transformers 4bit）
    api            OpenAI 兼容的云端 /chat/completions（适合无 GPU 的云主机）

安全与密钥保护：
    - llama-server 只监听 127.0.0.1，浏览器永远接触不到模型端口；
    - SITE_MODE=api 时密钥只从服务端环境变量 UPSTREAM_API_KEY 读取，
      不写进前端、不回显到错误信息、不落日志；
    - 按 IP 滑动窗口限流 + 单题字数上限 + 历史轮数上限 + 全局单并发排队；
    - 默认不记录题目正文；错误信息只回显中文提示，细节仅写服务端日志；
    - 统一安全响应头（CSP 仅允许同源脚本，禁止被 iframe 嵌入）。

说明：本模块故意不在顶层导入 app.solver（它会加载 torch），
这样 SITE_MODE=api 时可在只装了 fastapi + uvicorn 的轻量云主机运行。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import queue
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from starlette.background import BackgroundTask  # noqa: E402
from starlette.concurrency import run_in_threadpool  # noqa: E402
from starlette.datastructures import MutableHeaders  # noqa: E402

from app.prompts import LEVEL_MAX_TOKENS, build_messages  # noqa: E402

logger = logging.getLogger("ai_solver_site")

APP_VERSION = "1.14.0"
WEB_DIR = ROOT / "web"

# ---------------- 配置（全部可用环境变量覆盖） ----------------
HOST = os.environ.get("SITE_HOST", "127.0.0.1")
# SITE_PORT 优先；兼容 Render / Fly / Railway 等平台注入的 PORT
PORT = int(os.environ.get("SITE_PORT") or os.environ.get("PORT") or "8787")
MODE = os.environ.get("SITE_MODE", "local").strip().lower()  # local | api
AUTOLOAD = os.environ.get("SITE_AUTOLOAD", "1") not in ("0", "false", "False")
DEBUG = os.environ.get("SITE_DEBUG", "0") == "1"

MAX_QUESTION_CHARS = int(os.environ.get("SITE_MAX_QUESTION_CHARS", "1500"))
MAX_HISTORY_ROUNDS = int(os.environ.get("SITE_MAX_HISTORY_ROUNDS", "3"))
MAX_HISTORY_CHARS = int(os.environ.get("SITE_MAX_HISTORY_CHARS", "6000"))
MAX_BODY_BYTES = int(os.environ.get("SITE_MAX_BODY_BYTES", str(64 * 1024)))
DEFAULT_LEVEL = int(os.environ.get("SITE_DEFAULT_LEVEL", "3"))

RATE_LIMIT = int(os.environ.get("SITE_RATE_LIMIT", "12"))
RATE_WINDOW = float(os.environ.get("SITE_RATE_WINDOW", "60"))
QUEUE_WAIT = float(os.environ.get("SITE_QUEUE_WAIT", "25"))
# auto：仅当直连方是本机/内网（cloudflared、nginx、docker 代理）时才信任代理头
TRUST_PROXY = os.environ.get("SITE_TRUST_PROXY", "auto").strip().lower()
ENABLE_DOCS = os.environ.get("SITE_ENABLE_DOCS", "0") == "1"

# 云端 API 模式（SITE_MODE=api）
UPSTREAM_API_BASE = os.environ.get("UPSTREAM_API_BASE", "").strip().rstrip("/")
UPSTREAM_API_KEY = os.environ.get("UPSTREAM_API_KEY", "").strip()
UPSTREAM_MODEL = os.environ.get("UPSTREAM_MODEL", "").strip()
UPSTREAM_TIMEOUT = float(os.environ.get("UPSTREAM_TIMEOUT", "240"))
# 可选：追加到 /chat/completions 请求体的 JSON 对象字符串，例如 {"enable_thinking": false}
# 用于各家模型的开关参数（Qwen 混合思考模型需关闭思考，否则只产出 reasoning_content 导致前端空白）
UPSTREAM_EXTRA_BODY = os.environ.get("UPSTREAM_EXTRA_BODY", "").strip()
# 思考型模型（GLM-5.x 等）适配：
#   UPSTREAM_MAX_TOKENS  覆盖各档 max_tokens，支持 "8192" 或三档 "1024,2048,16384"
#                        （思考 token 也计入 max_tokens，思考模型需要更大的上限；
#                          L3=16384 避免长题在答案行之前被截断，2027-01-01 线上实测 8192 截断 2/41）
#   UPSTREAM_TEMPERATURE 覆盖温度；不设时沿用 0（GLM-5.x 官方推荐 1.0）
#   SITE_SSE_HEARTBEAT   思考期间 SSE 注释心跳间隔秒数，避免长时间无输出被中间代理断开
UPSTREAM_MAX_TOKENS = os.environ.get("UPSTREAM_MAX_TOKENS", "1024,2048,16384").strip()
# 上限保护：智谱任一免费模型的输出上限最大 16K（glm-4-flash-250414 为 16K），超限值上游直接 400（code 1210）。
# 环境变量填错（如 163842）时截断到此值，避免主模型与后备模型全部失败。
MAX_TOKENS_CAP = 16384
UPSTREAM_TEMPERATURE = os.environ.get("UPSTREAM_TEMPERATURE", "").strip()
SSE_HEARTBEAT = float(os.environ.get("SITE_SSE_HEARTBEAT", "5") or "5")
# 上游限流/过载时的韧性（免费模型高峰期经常 429/1302/1305）：
#   UPSTREAM_RETRIES         同一模型在「尚未输出正文」时遇到可重试错误的重试次数，默认 4（即最多 5 次）
#   UPSTREAM_RETRY_BACKOFF   第 n 次重试前等待 n * 该秒数（默认 2.5，上限 8 秒）
#   UPSTREAM_FALLBACK_MODELS 逗号分隔的后备模型；主模型限流/额度用尽时按顺序降级（同一 Key 与 Base）
#                            建议 glm-4.5-flash,glm-4-flash-250414（先同代免费模型，再老模型兜底）
#                            实测降级后正确率远低于主模型（3/9 vs 29/32），所以宁可多等几轮再降级
UPSTREAM_RETRIES = max(0, int(os.environ.get("UPSTREAM_RETRIES", "4") or "0"))
UPSTREAM_RETRY_BACKOFF = max(0.0, float(os.environ.get("UPSTREAM_RETRY_BACKOFF", "2.5") or "0"))
UPSTREAM_FALLBACK_MODELS = os.environ.get("UPSTREAM_FALLBACK_MODELS", "").strip()
# 后备模型沿用温度 0；max_tokens 默认与主模型同档（不额外收紧，避免后备模型写到一半被截断）。
# 智谱接口下后备模型默认关闭思考（{"thinking":{"type":"disabled"}}）：实测 glm-4.5-flash 开着思考时
# 120 秒才写 200 多字就被 max_tokens 截断在答案行之前；需要时可用下面三项显式覆盖。
UPSTREAM_FALLBACK_MAX_TOKENS = os.environ.get("UPSTREAM_FALLBACK_MAX_TOKENS", "").strip()
UPSTREAM_FALLBACK_TEMPERATURE = os.environ.get("UPSTREAM_FALLBACK_TEMPERATURE", "").strip()
UPSTREAM_FALLBACK_EXTRA_BODY = os.environ.get("UPSTREAM_FALLBACK_EXTRA_BODY", "").strip()
# 首轮回答被 max_tokens 截断（或没写出「答案：」行）时，用同一模型补一次收尾结论（关思考、512 token）；
# 设为 0 关闭。2027-01-01 线上实测 8192 上限时 2/41 题截断在答案行之前。
FINALIZE_ENABLED = os.environ.get("SITE_FINALIZE_ANSWER", "1").strip().lower() not in ("0", "false", "no")

# ---------------- 全站累计解题次数 ----------------
# 每次「成功给出回答」的解题 +1，页面底部显示「全网已累计解答 N 次」，/api/stats 可查。
#   STATS_GITHUB_REPO   持久化仓库 owner/repo；与 STATS_GITHUB_TOKEN 同时设置才启用持久化
#                       （数据写在仓库的 stats 分支 data/stats.json，每次强制单提交、不污染 main 历史）
#   STATS_GITHUB_TOKEN  GitHub 令牌（只需该仓库 Contents: Read and write）；不设则仅内存计数（重启归零）
#   STATS_GITHUB_API    GitHub API 基址，仅测试用
#   STATS_FILE          计数文件路径（stats 分支内），默认 data/stats.json
#   STATS_SYNC_INTERVAL 两次回写远端的最小间隔（秒）；期间的增量累积到下次一起写，默认 30
STATS_GITHUB_REPO = os.environ.get("STATS_GITHUB_REPO", "").strip()
STATS_GITHUB_TOKEN = os.environ.get("STATS_GITHUB_TOKEN", "").strip()
STATS_GITHUB_API = os.environ.get("STATS_GITHUB_API", "https://api.github.com").strip().rstrip("/")
STATS_FILE = os.environ.get("STATS_FILE", "data/stats.json").strip() or "data/stats.json"
STATS_SYNC_INTERVAL = max(0.0, float(os.environ.get("STATS_SYNC_INTERVAL", "30") or "30"))
STATS_BRANCH = "stats"

# ---------------- 相同题目答案缓存 ----------------
# 仅缓存「首轮、无追问」的完整回答：同题同档位再次提问直接命中，不消耗上游额度、秒回。
#   SITE_CACHE_SIZE 缓存条数上限（LRU），0 关闭，默认 256
#   SITE_CACHE_TTL  缓存有效期（秒），默认 86400（24 小时）
# 降级（后备模型给出）的回答不写入缓存，避免较弱模型的答案长期停留。
SITE_CACHE_SIZE = max(0, int(os.environ.get("SITE_CACHE_SIZE", "256") or "256"))
SITE_CACHE_TTL = max(0.0, float(os.environ.get("SITE_CACHE_TTL", "86400") or "86400"))

# ---------------- 内部评测免计数 ----------------
# 请求头 X-Solver-Eval 等于 SITE_EVAL_TOKEN 时视为站长自测/评测请求：正常答题，
# 但不计入全网解题次数、不计缓存命中、不写入答案缓存，避免评测抬高对外展示的计数。
# 不设 SITE_EVAL_TOKEN 则此通道关闭（任何人带该头都按普通访客处理）。
EVAL_TOKEN = os.environ.get("SITE_EVAL_TOKEN", "").strip()

# ---------------- 桌面版客户端下载 ----------------
# 页面右上角「下载桌面版」链接到 /download/windows：安装包只存一份在 GitHub Release，
# 由本站服务端流式代理给浏览器（访客无需能直连 github.com）；查询失败时 302 回退到 Releases 页。
# 桌面版是轻量在线客户端（不含模型权重），解题走本站 /api/ask/stream，成功同样计入全网累计次数。
#   DOWNLOAD_GITHUB_REPO   存放 Release 的仓库，默认 kee972219-cmyk/ai-solver-site
#   DOWNLOAD_ASSET_NAME    Release 里的文件名，默认 TipoPlan-Desktop.exe
#   DOWNLOAD_TAG           指定 tag（如 desktop-v1.0.0）；留空 = 最新正式版
#   DOWNLOAD_GITHUB_TOKEN  可选：读取 Release 用的只读令牌；留空则用 STATS_GITHUB_TOKEN 或匿名
DOWNLOAD_GITHUB_REPO = os.environ.get("DOWNLOAD_GITHUB_REPO", "kee972219-cmyk/ai-solver-site").strip() \
    or "kee972219-cmyk/ai-solver-site"
DOWNLOAD_ASSET_NAME = os.environ.get("DOWNLOAD_ASSET_NAME", "TipoPlan-Desktop.exe").strip() or "TipoPlan-Desktop.exe"
DOWNLOAD_TAG = os.environ.get("DOWNLOAD_TAG", "").strip()
DOWNLOAD_GITHUB_TOKEN = os.environ.get("DOWNLOAD_GITHUB_TOKEN", "").strip()
DOWNLOAD_CACHE_TTL = 600.0
_download_lock = threading.Lock()
_download_cache: dict = {"asset": None, "exp": 0.0}

# ---------------- 运行状态 ----------------
_state: dict = {
    "ready": False,
    "loading": False,
    "error": None,
    "error_detail": None,
    "backend": None,
    "model": None,
    "solver": None,
    "upstream_error": None,
    "cache_hits": 0,
}
_load_lock = threading.Lock()
_loader_lock = threading.Lock()
_loader_thread: threading.Thread | None = None
_infer_lock = threading.Lock()  # GPU 单并发：同一时刻只生成一段回答
_waiting = 0
_waiting_lock = threading.Lock()


class ApiError(Exception):
    """带 HTTP 状态码与中文提示的业务错误。"""

    def __init__(self, status_code: int, code: str, message: str, headers: dict | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers or {}


class UpstreamError(RuntimeError):
    """云端接口失败：带面向用户的中文提示与建议 HTTP 状态码（细节只进日志）。"""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 502,
        headers: dict | None = None,
        retryable: bool = False,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.headers = headers or {}
        self.retryable = retryable


# ---------------- 限流 ----------------
class RateLimiter:
    """按 key（通常是客户端 IP）的滑动窗口限流器，内存实现，单进程有效。"""

    def __init__(self, limit: int, window: float):
        self.limit = max(1, int(limit))
        self.window = max(1.0, float(window))
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                q = self._hits[key] = deque()
            cutoff = now - self.window
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= self.limit:
                retry_after = max(1, int(self.window - (now - q[0])) + 1)
                return False, retry_after
            q.append(now)
            if len(self._hits) > 4096:
                self._prune(now)
            return True, 0

    def _prune(self, now: float) -> None:
        cutoff = now - self.window
        for key in [k for k, q in self._hits.items() if not q or q[-1] <= cutoff]:
            del self._hits[key]


_limiter = RateLimiter(RATE_LIMIT, RATE_WINDOW)


def _is_internal_peer(peer: str) -> bool:
    try:
        addr = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return addr.is_loopback or addr.is_private


def _client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    trust = TRUST_PROXY == "1" or (TRUST_PROXY == "auto" and _is_internal_peer(peer))
    if trust:
        cf = request.headers.get("cf-connecting-ip")
        if cf and cf.strip():
            return cf.strip()
        xff = request.headers.get("x-forwarded-for")
        if xff:
            first = xff.split(",")[0].strip()
            if first:
                return first
        real = request.headers.get("x-real-ip")
        if real and real.strip():
            return real.strip()
    return peer


def _check_rate(request: Request) -> None:
    allowed, retry_after = _limiter.allow(_client_ip(request))
    if not allowed:
        raise ApiError(
            429,
            "rate_limited",
            f"提问有点频繁，请 {retry_after} 秒后再试。",
            headers={"Retry-After": str(retry_after)},
        )


# ---------------- 模型装载 ----------------
def _load_model() -> None:
    with _load_lock:
        if _state["ready"] or _state["loading"]:
            return
        _state["loading"] = True
        _state["error"] = None
        _state["error_detail"] = None
        try:
            if MODE == "api":
                missing = [
                    name
                    for name, value in (
                        ("UPSTREAM_API_BASE", UPSTREAM_API_BASE),
                        ("UPSTREAM_API_KEY", UPSTREAM_API_KEY),
                        ("UPSTREAM_MODEL", UPSTREAM_MODEL),
                    )
                    if not value
                ]
                if missing:
                    raise RuntimeError("缺少环境变量：" + ", ".join(missing))
                _state.update(ready=True, backend="api", model=UPSTREAM_MODEL)
                logger.info("[site] API 模式就绪 model=%s base=%s", UPSTREAM_MODEL, UPSTREAM_API_BASE)
            else:
                from app.solver import ADAPTER, BASE_MODEL, Solver

                solver = Solver()
                backend = getattr(solver, "backend", "transformers")
                model_name = Path(BASE_MODEL).name
                if ADAPTER:
                    model_name += "+" + Path(ADAPTER).name
                _state.update(
                    solver=solver, backend=backend, model=model_name, ready=True
                )
                logger.info("[site] 本地模型就绪 backend=%s model=%s", backend, model_name)
        except Exception as exc:  # 细节写日志，前端只看到友好提示
            logger.exception("[site] 模型加载失败")
            _state["error"] = "AI 模型加载失败，请稍后刷新重试。"
            _state["error_detail"] = f"{type(exc).__name__}: {exc}"
        finally:
            _state["loading"] = False


def _start_loader() -> None:
    """幂等地在后台线程装载模型。"""
    global _loader_thread
    if not AUTOLOAD or _state["ready"]:
        return
    with _loader_lock:
        if _state["loading"] or _state["error"]:
            return
        if _loader_thread is not None and _loader_thread.is_alive():
            return
        _loader_thread = threading.Thread(target=_load_model, daemon=True, name="model-loader")
        _loader_thread.start()


def _require_ready() -> None:
    if _state["ready"]:
        return
    if _state["loading"]:
        raise ApiError(
            503,
            "model_loading",
            "AI 模型正在加载，请稍等几秒再试。",
            headers={"Retry-After": "5"},
        )
    if _state["error"]:
        raise ApiError(503, "model_unavailable", "AI 模型暂时不可用，请稍后再试。")
    _start_loader()
    raise ApiError(
        503,
        "model_loading",
        "AI 模型正在启动，请稍等几秒再试。",
        headers={"Retry-After": "5"},
    )


# ---------------- 并发排队 ----------------
def _acquire_slot(timeout: float) -> bool:
    global _waiting
    with _waiting_lock:
        _waiting += 1
    try:
        return _infer_lock.acquire(timeout=timeout)
    finally:
        with _waiting_lock:
            _waiting -= 1


class _Slot:
    """保证同一请求只释放一次推理锁（生成器收尾与后台任务都会调用 release）。"""

    def __init__(self) -> None:
        self._released = False
        self._lock = threading.Lock()

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
            try:
                _infer_lock.release()
            except RuntimeError:
                pass


# ---------------- 请求解析 ----------------
async def _read_json(request: Request) -> dict:
    length = request.headers.get("content-length")
    if length:
        try:
            if int(length) > MAX_BODY_BYTES:
                raise ApiError(413, "payload_too_large", "题目内容过长，请精简后再试。")
        except ValueError:
            pass
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise ApiError(413, "payload_too_large", "题目内容过长，请精简后再试。")
    if not raw:
        raise ApiError(400, "empty_body", "请求内容为空。")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ApiError(400, "invalid_json", "请求格式错误，请刷新页面后重试。")
    if not isinstance(data, dict):
        raise ApiError(400, "invalid_json", "请求格式错误，请刷新页面后重试。")
    return data


def _normalize_history(raw: object, max_rounds: int) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role in ("user", "assistant") and isinstance(content, str) and content.strip():
            out.append({"role": role, "content": content.strip()[:MAX_HISTORY_CHARS]})
    out = out[-max_rounds * 2:]
    while out and out[0]["role"] != "user":  # 历史必须从用户发言开始
        out.pop(0)
    return out


def _parse_ask(data: dict) -> tuple[str, int, list[dict]]:
    raw_q = data.get("question")
    if not isinstance(raw_q, str) or not raw_q.strip():
        raise ApiError(400, "empty_question", "请先输入题目。")
    question = raw_q.strip()
    if len(question) > MAX_QUESTION_CHARS:
        raise ApiError(
            400,
            "question_too_long",
            f"题目太长了（{len(question)} 字），请控制在 {MAX_QUESTION_CHARS} 字以内。",
        )
    try:
        level = int(data.get("level", DEFAULT_LEVEL))
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_level", "回答详细程度参数错误。")
    if level not in (1, 2, 3):
        raise ApiError(400, "invalid_level", "回答详细程度只能是 1、2 或 3。")
    history = _normalize_history(data.get("history"), MAX_HISTORY_ROUNDS)
    return question, level, history


# ---------------- 推理：本地 llama.cpp ----------------
def _local_deltas(question: str, level: int, history: list[dict]):
    solver = _state["solver"]
    gen = solver.answer_stream(question, level=level, history=history)
    try:
        for piece in gen:
            if piece:
                yield piece
    finally:
        gen.close()


# ---------------- 推理：云端 OpenAI 兼容接口 ----------------
def _parse_extra_body(raw: str, label: str) -> dict:
    """解析追加请求体（JSON 对象）；非法或受保护字段直接丢弃。"""
    if not raw:
        return {}
    try:
        extra = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("[site] %s 不是合法 JSON，已忽略", label)
        return {}
    if not isinstance(extra, dict):
        logger.warning("[site] %s 必须是 JSON 对象，已忽略", label)
        return {}
    locked = {"model", "messages", "stream", "temperature", "max_tokens"}
    return {k: v for k, v in extra.items() if k not in locked}


def _upstream_extra_body() -> dict:
    return _parse_extra_body(UPSTREAM_EXTRA_BODY, "UPSTREAM_EXTRA_BODY")


def _zhipu_api() -> bool:
    """当前是否走智谱（BigModel / z.ai）接口：其 glm-4.5+ 模型支持 thinking 开关。"""
    base = UPSTREAM_API_BASE.lower()
    return "bigmodel.cn" in base or "z.ai" in base


def _fallback_extra_body() -> dict:
    if UPSTREAM_FALLBACK_EXTRA_BODY:
        return _parse_extra_body(UPSTREAM_FALLBACK_EXTRA_BODY, "UPSTREAM_FALLBACK_EXTRA_BODY")
    # 智谱后备模型默认关思考：避免思考 token 吃掉 max_tokens，正文还没写到「答案：」就被截断
    return {"thinking": {"type": "disabled"}} if _zhipu_api() else {}


def _scrub(text: str) -> str:
    """日志脱敏：万一上游回显请求头，也不让密钥落盘。"""
    key = UPSTREAM_API_KEY
    if key:
        text = text.replace(key, "***")
    return text


# 智谱/OpenAI 兼容接口 body.error.code 里的「额度/权益」类错误：重试无意义，应换模型或等额度重置
_QUOTA_CODES = {
    "1113",  # 余额不足/无资源包
    "1308", "1309", "1310", "1311", "1314", "1315",  # 用量/套餐上限、套餐不含该模型
    "1316", "1317", "1318", "1319", "1320", "1321",  # 5 小时 / 7 天用量上限
}


def _map_http_error(status: int, upstream_code: str = "") -> UpstreamError:
    code = (upstream_code or "").strip()
    if code in _QUOTA_CODES:
        return UpstreamError(
            "upstream_quota",
            "AI 服务额度已用尽（当前模型限流或免费额度用完），请稍后再试或联系站点管理员。",
            429,
            {"Retry-After": "30"},
            retryable=False,
        )
    if status in (401, 403):
        return UpstreamError(
            "upstream_auth", "AI 服务配置异常（密钥无效或无权限），请联系站点管理员。", 503
        )
    if status == 404:
        return UpstreamError(
            "upstream_config", "AI 服务配置异常（模型或接口地址不可用），请联系站点管理员。", 503
        )
    if status == 429:
        return UpstreamError(
            "upstream_rate_limited",
            "AI 服务当前繁忙（上游限流），请稍后再试。",
            429,
            {"Retry-After": "3"},
            retryable=True,
        )
    if status == 408:
        return UpstreamError(
            "upstream_timeout", "AI 服务响应超时，请稍后再试。", 504, {"Retry-After": "2"}, retryable=True
        )
    if 400 <= status < 500:
        return UpstreamError("upstream_rejected", "AI 服务没有接受这次请求，请换个问法或稍后重试。", 502)
    return UpstreamError(
        "upstream_unavailable",
        "AI 服务暂时不可用，请稍后再试。",
        503,
        {"Retry-After": "3"},
        retryable=True,
    )


def _parse_max_tokens(raw: str, level: int, label: str) -> int:
    """max_tokens 覆盖值：单值（所有档位同值）或逗号分隔三档（L1,L2,L3）；非法回退提示词表。

    超过 MAX_TOKENS_CAP 视为填错（如多打一位）并截断：上游对超限值直接 400（code 1210），
    会让主模型与沿用该值的后备模型全部失败。
    """
    default = LEVEL_MAX_TOKENS.get(level, LEVEL_MAX_TOKENS[3])
    if not raw:
        return default
    parts = [x.strip() for x in raw.split(",") if x.strip()]
    try:
        if len(parts) == 1:
            value = int(parts[0])
        else:
            idx = min(max(level, 1), len(parts)) - 1
            value = int(parts[idx])
    except ValueError:
        logger.warning("[site] %s 格式非法，已回退提示词默认值", label)
        return default
    value = max(1, value)
    if value > MAX_TOKENS_CAP:
        logger.warning("[site] %s=%d 超过上限 %d，已按 %d 处理", label, value, MAX_TOKENS_CAP, MAX_TOKENS_CAP)
        value = MAX_TOKENS_CAP
    return value


def _parse_temperature(raw: str, label: str) -> float:
    if not raw:
        return 0
    try:
        return float(raw)
    except ValueError:
        logger.warning("[site] %s 不是数字，已回退 0", label)
        return 0


def _cloud_max_tokens(level: int) -> int:
    """主模型 max_tokens：未设 UPSTREAM_MAX_TOKENS 时沿用提示词表（本地/云端一致）。"""
    return _parse_max_tokens(UPSTREAM_MAX_TOKENS, level, "UPSTREAM_MAX_TOKENS")


def _cloud_temperature() -> float:
    return _parse_temperature(UPSTREAM_TEMPERATURE, "UPSTREAM_TEMPERATURE")


def _fallback_max_tokens(level: int) -> int:
    """后备模型 max_tokens：未单独设置时与主模型同档（不收紧上限，避免写到一半被截断）。"""
    if UPSTREAM_FALLBACK_MAX_TOKENS:
        return _parse_max_tokens(UPSTREAM_FALLBACK_MAX_TOKENS, level, "UPSTREAM_FALLBACK_MAX_TOKENS")
    return _cloud_max_tokens(level)


def _fallback_temperature() -> float:
    return _parse_temperature(UPSTREAM_FALLBACK_TEMPERATURE, "UPSTREAM_FALLBACK_TEMPERATURE")


def _api_models() -> list[str]:
    """主模型 + 后备模型（去重、保序）。"""
    models: list[str] = [UPSTREAM_MODEL] if UPSTREAM_MODEL else []
    for name in UPSTREAM_FALLBACK_MODELS.split(","):
        name = name.strip()
        if name and name not in models:
            models.append(name)
    return models


def _upstream_error_code(detail: str) -> str:
    """从上游错误响应里取 error.code（智谱为字符串数字，如 "1305"）。"""
    try:
        obj = json.loads(detail)
    except (TypeError, ValueError):
        return ""
    err = obj.get("error") if isinstance(obj, dict) else None
    if isinstance(err, dict):
        return str(err.get("code") or "")
    if isinstance(err, str):
        return err
    return ""


def _api_call_once(
    model: str,
    messages: list[dict],
    *,
    temperature: float,
    max_tokens: int,
    extra_body: dict,
    timeout: float | None = None,
    stat: dict | None = None,
):
    """向云端发一次流式请求；失败抛 UpstreamError（retryable 表示是否值得重试/降级）。

    stat 用于回传 finish_reason（供调用方判断是否被 max_tokens 截断）。
    """
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }
    payload.update(extra_body)
    req = urllib.request.Request(
        UPSTREAM_API_BASE + "/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {UPSTREAM_API_KEY}",
            "Accept": "text/event-stream",
        },
        method="POST",
    )
    produced = False
    try:
        with urllib.request.urlopen(req, timeout=timeout or UPSTREAM_TIMEOUT) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                body = line[5:].strip()
                if not body or body == "[DONE]":
                    continue
                try:
                    obj = json.loads(body)
                except json.JSONDecodeError:
                    continue
                choices = obj.get("choices") or []
                if not choices:
                    continue
                choice = choices[0]
                if stat is not None and choice.get("finish_reason"):
                    stat["finish_reason"] = choice.get("finish_reason")
                piece = (choice.get("delta") or {}).get("content") or ""
                if piece:
                    produced = True
                    yield piece
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "ignore")[:300]
        except Exception:
            pass
        up_code = _upstream_error_code(detail)
        logger.error(
            "[site] 上游 API(%s) 返回 HTTP %s code=%s: %s", model, exc.code, up_code or "-", _scrub(detail)
        )
        _state["upstream_error"] = {
            "http": exc.code,
            "code": up_code or None,
            "model": model,
            "at": int(time.time()),
        }
        raise _map_http_error(exc.code, up_code) from None
    except UpstreamError:
        raise
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            logger.error("[site] 上游 API 超时 model=%s", model)
            raise UpstreamError(
                "upstream_timeout", "AI 服务响应超时，请稍后再试。", 504, {"Retry-After": "2"}, retryable=True
            ) from None
        logger.error("[site] 上游 API 连接失败: %s", type(reason).__name__)
        raise UpstreamError(
            "upstream_unreachable", "暂时连不上 AI 服务，请稍后再试。", 502, retryable=True
        ) from None
    except (TimeoutError, socket.timeout):
        logger.error("[site] 上游 API 读取超时 model=%s", model)
        raise UpstreamError(
            "upstream_timeout", "AI 服务响应超时，请稍后再试。", 504, {"Retry-After": "2"}, retryable=True
        ) from None
    except Exception as exc:
        logger.error("[site] 上游 API 调用失败: %s", type(exc).__name__)
        raise UpstreamError("upstream_error", "AI 服务调用失败，请稍后再试。", 502, retryable=produced) from None
    if not produced:
        raise UpstreamError(
            "upstream_empty", "模型没有给出回答，请换个问法试试。", 502, retryable=True
        )
    _state["upstream_error"] = None


# 截断/缺答案时的收尾提示：只让模型补一行最终结论，不再重复解析
FINALIZE_PROMPT = (
    "你上一次的回答因篇幅限制被截断（或还没有写出最终结论）。"
    "不要重复解析过程，只输出一行最终结论，格式严格为：答案：X"
    "（选择题只写选项字母，如「答案：B」；解答题写最终结果）。"
)
FINALIZE_MAX_TOKENS = 512


def _api_stream_once(
    model: str, messages: list[dict], level: int, fallback: bool = False, stat: dict | None = None
):
    """按主模型/后备模型各自参数发起一次流式请求。"""
    if fallback:
        return _api_call_once(
            model,
            messages,
            temperature=_fallback_temperature(),
            max_tokens=_fallback_max_tokens(level),
            extra_body=_fallback_extra_body(),
            stat=stat,
        )
    return _api_call_once(
        model,
        messages,
        temperature=_cloud_temperature(),
        max_tokens=_cloud_max_tokens(level),
        extra_body=_upstream_extra_body(),
        stat=stat,
    )


def _has_answer_line(text: str) -> bool:
    return bool(re.search(r"答案\s*[:：]", text))


def _api_finalize(
    model: str, question: str, level: int, history: list[dict], partial: str, fallback: bool
) -> str:
    """回答被截断或没写出「答案：」行时，用同一模型补一次收尾结论（关思考、短上限）。

    任何失败都返回空串（已流出的正文照常展示），绝不因为收尾失败影响主流程。
    """
    messages = build_messages(question, level, history)
    tail = partial[-4000:] if len(partial) > 4000 else partial
    messages = [
        *messages,
        {"role": "assistant", "content": tail},
        {"role": "user", "content": FINALIZE_PROMPT},
    ]
    extra = {"thinking": {"type": "disabled"}} if _zhipu_api() else {}
    try:
        chunks: list[str] = []
        for piece in _api_call_once(
            model,
            messages,
            temperature=0,
            max_tokens=FINALIZE_MAX_TOKENS,
            extra_body=extra,
            timeout=min(UPSTREAM_TIMEOUT, 120.0),
            stat={},
        ):
            chunks.append(piece)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[site] 收尾补答案失败 model=%s: %s", model, type(exc).__name__)
        return ""
    text = "".join(chunks).strip()
    if not text:
        return ""
    if not _has_answer_line(text):
        text = "答案：" + text.lstrip("：: ")
    logger.info("[site] 回答被截断/缺答案行，已用 %s 补出最终答案", model)
    return text


def _api_deltas(question: str, level: int, history: list[dict], meta: dict | None = None):
    """云端生成：主模型限流/过载时按退避重试，仍失败则降级到后备模型。

    只在「尚未向用户输出任何正文」时重试/降级，避免内容重复。
    正常结束后若首轮回答缺少「答案：」行（多因 max_tokens 截断），再用同一模型补一次最终结论。
    meta 记录本次实际产出答案的模型（model）、是否走了降级（fallback）、是否做了收尾补答案（finalized）。
    """
    messages = build_messages(question, level, history)
    models = _api_models()
    if not models:
        raise UpstreamError(
            "upstream_config", "AI 服务配置异常（模型或接口地址不可用），请联系站点管理员。", 503
        )
    last_err: UpstreamError | None = None
    for mi, model in enumerate(models):
        has_next = mi + 1 < len(models)
        attempt = 0
        while attempt <= UPSTREAM_RETRIES:
            produced = False
            stat: dict = {}
            parts: list[str] = []
            try:
                for piece in _api_stream_once(model, messages, level, fallback=mi > 0, stat=stat):
                    produced = True
                    parts.append(piece)
                    yield piece
                if meta is not None:
                    meta["model"] = model
                    meta["fallback"] = mi > 0
                text = "".join(parts)
                if FINALIZE_ENABLED and not history and text and not _has_answer_line(text):
                    rescued = _api_finalize(model, question, level, history, text, mi > 0)
                    if rescued:
                        yield "\n\n" + rescued
                        if meta is not None:
                            meta["finalized"] = True
                return
            except UpstreamError as exc:
                last_err = exc
                if produced:
                    raise  # 已经输出正文，重试会造成重复内容
                if exc.code == "upstream_auth":
                    raise  # 密钥/权限问题换模型无济于事
                attempt += 1
                can_retry_same = exc.retryable and attempt <= UPSTREAM_RETRIES
                if can_retry_same:
                    wait = min(8.0, UPSTREAM_RETRY_BACKOFF * attempt)
                    logger.warning(
                        "[site] 上游模型 %s 第 %d 次失败 code=%s，%.1fs 后重试",
                        model, attempt, exc.code, wait,
                    )
                    if wait > 0:
                        time.sleep(wait)
                    continue
                if has_next:
                    wait = min(5.0, UPSTREAM_RETRY_BACKOFF)
                    logger.warning(
                        "[site] 上游模型 %s 放弃（code=%s），%.1fs 后降级到 %s",
                        model, exc.code, wait, models[mi + 1],
                    )
                    if wait > 0:
                        time.sleep(wait)
                    break
                raise
    assert last_err is not None
    raise last_err


def _deltas(question: str, level: int, history: list[dict], meta: dict | None = None):
    if MODE == "api":
        yield from _api_deltas(question, level, history, meta)
    else:
        yield from _local_deltas(question, level, history)


def _collect(question: str, level: int, history: list[dict], meta: dict | None = None) -> str:
    gen = _deltas(question, level, history, meta)
    try:
        return "".join(piece for piece in gen if piece).strip()
    finally:
        gen.close()


# ---------------- 全站累计解题次数 ----------------
def _new_stats_state() -> dict:
    return {
        "solve_total": 0,   # 对外展示的累计解题次数
        "synced_total": 0,  # 最近一次成功同步到远端时的数值
        "loaded": False,    # 是否已尝试加载远端计数
        "loading": False,
        "load_ok": False,   # 远端计数加载成功（或未启用持久化）才允许回写，避免覆盖远端大值
        "persisted": False, # 最近一次是否已持久化到远端
        "syncing": False,
        "last_sync_ts": 0.0,
        "updated_at": None,
        "last_error": None,
    }


_stats_lock = threading.Lock()
_stats: dict = _new_stats_state()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _stats_enabled() -> bool:
    return bool(STATS_GITHUB_REPO and STATS_GITHUB_TOKEN)


def _github_api(method: str, path: str, payload: dict | None = None, timeout: float = 10.0) -> dict:
    """调用 GitHub REST API（仅后台线程使用；令牌只进请求头，不写日志）。"""
    url = STATS_GITHUB_API + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "ai-solver-site-stats",
        "X-GitHub-Api-Version": "2022-11-28",
        "Authorization": f"Bearer {STATS_GITHUB_TOKEN}",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read()
    return json.loads(body.decode("utf-8")) if body else {}


def _stats_contents_path() -> str:
    return f"/repos/{STATS_GITHUB_REPO}/contents/{quote(STATS_FILE, safe='/')}?ref={STATS_BRANCH}"


def _stats_schedule_sync() -> None:
    threading.Thread(target=_stats_sync, daemon=True, name="stats-sync").start()


def _stats_load() -> None:
    """读取远端累计计数（每进程一次）；失败则本次进程只做内存计数、绝不回写。"""
    remote = 0
    updated_at = None
    ok = False
    if not _stats_enabled():
        ok = True
    else:
        try:
            obj = _github_api("GET", _stats_contents_path())
            raw = base64.b64decode(obj.get("content") or "").decode("utf-8")
            data = json.loads(raw) if raw.strip() else {}
            remote = max(0, int(data.get("solve_total") or 0))
            updated_at = data.get("updated_at") or None
            ok = True
        except urllib.error.HTTPError as exc:
            if exc.code == 404:  # stats 分支或文件还不存在：从 0 开始
                ok = True
            else:
                logger.warning("[stats] 读取远端计数失败：HTTP %s，本次进程仅内存计数", exc.code)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[stats] 读取远端计数失败：%s，本次进程仅内存计数", type(exc).__name__)
    schedule = False
    with _stats_lock:
        delta = _stats["solve_total"] - _stats["synced_total"]  # 加载前本进程已累计的增量
        _stats["synced_total"] = remote
        _stats["solve_total"] = remote + delta
        _stats["loaded"] = True
        _stats["loading"] = False
        _stats["load_ok"] = ok
        _stats["persisted"] = ok and _stats_enabled()
        if ok and updated_at:
            _stats["updated_at"] = updated_at
        if ok and _stats_enabled() and delta > 0 and not _stats["syncing"]:
            _stats["syncing"] = True
            schedule = True
    if schedule:
        _stats_schedule_sync()


def _stats_ensure_loaded() -> None:
    with _stats_lock:
        if _stats["loaded"] or _stats["loading"]:
            return
        _stats["loading"] = True
    threading.Thread(target=_stats_load, daemon=True, name="stats-load").start()


def _stats_write_remote(total: int) -> str:
    """把累计值写入 stats 分支（无父提交 + 强制更新：仓库历史始终只有一个计数提交）。"""
    updated_at = _now_iso()
    body = json.dumps({"solve_total": total, "updated_at": updated_at}, ensure_ascii=False)
    base = f"/repos/{STATS_GITHUB_REPO}/git"
    blob = _github_api("POST", f"{base}/blobs", {"content": body, "encoding": "utf-8"})
    tree = _github_api(
        "POST",
        f"{base}/trees",
        {"tree": [{"path": STATS_FILE, "mode": "100644", "type": "blob", "sha": blob["sha"]}]},
    )
    commit = _github_api(
        "POST",
        f"{base}/commits",
        {"message": f"stats: solve_total={total}", "tree": tree["sha"], "parents": []},
    )
    ref_path = f"/repos/{STATS_GITHUB_REPO}/git/refs/heads/{STATS_BRANCH}"
    try:
        _github_api("PATCH", ref_path, {"sha": commit["sha"], "force": True})
    except urllib.error.HTTPError as exc:
        if exc.code != 422:  # 422 = 分支还不存在，创建它
            raise
        _github_api("POST", f"{base}/refs", {"ref": f"refs/heads/{STATS_BRANCH}", "sha": commit["sha"]})
    return updated_at


def _stats_sync() -> None:
    """后台把当前累计值写回远端；失败保留增量，下次再试。"""
    with _stats_lock:
        total = _stats["solve_total"]
    ok = False
    updated_at = None
    try:
        updated_at = _stats_write_remote(total)
        ok = True
    except Exception as exc:  # noqa: BLE001
        err = f"HTTP {exc.code}" if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__
        logger.warning("[stats] 回写远端计数失败：%s（增量保留，下次重试）", err)
    with _stats_lock:
        _stats["syncing"] = False
        _stats["last_sync_ts"] = time.time()
        if ok:
            _stats["synced_total"] = max(_stats["synced_total"], total)
            _stats["persisted"] = True
            _stats["updated_at"] = updated_at
            _stats["last_error"] = None
        else:
            _stats["persisted"] = False
            _stats["last_error"] = "sync_failed"


def _record_solve() -> int:
    """一次解题成功（完整给出回答）：累计 +1，并按间隔异步回写远端。"""
    _stats_ensure_loaded()
    start = False
    with _stats_lock:
        _stats["solve_total"] += 1
        total = _stats["solve_total"]
        if (
            _stats["loaded"]
            and _stats["load_ok"]
            and _stats_enabled()
            and not _stats["syncing"]
            and _stats["solve_total"] > _stats["synced_total"]
            and (time.time() - _stats["last_sync_ts"]) >= STATS_SYNC_INTERVAL
        ):
            _stats["syncing"] = True
            start = True
    if start:
        _stats_schedule_sync()
    return total


def _stats_snapshot() -> dict:
    _stats_ensure_loaded()
    with _stats_lock:
        return {
            "solve_total": _stats["solve_total"],
            "persisted": bool(_stats["persisted"]),
            "storage": "github" if _stats_enabled() else "memory",
            "updated_at": _stats["updated_at"],
        }


# ---------------- 相同题目答案缓存（LRU + TTL） ----------------
_cache_lock = threading.Lock()
_cache: "OrderedDict[str, tuple[float, str, str | None]]" = OrderedDict()


def _cache_key(question: str, level: int) -> str:
    norm = " ".join(question.split())
    return hashlib.sha256(f"{level}|{norm}".encode("utf-8")).hexdigest()


def _cache_get(question: str, level: int, history: list[dict]) -> dict | None:
    """仅首轮（无追问）可命中；返回 {"answer", "model"} 或 None。"""
    if SITE_CACHE_SIZE <= 0 or SITE_CACHE_TTL <= 0 or history:
        return None
    key = _cache_key(question, level)
    now = time.time()
    with _cache_lock:
        item = _cache.get(key)
        if item is None:
            return None
        ts, answer, model = item
        if now - ts > SITE_CACHE_TTL:
            _cache.pop(key, None)
            return None
        _cache.move_to_end(key)
        return {"answer": answer, "model": model}


def _cache_put(
    question: str, level: int, history: list[dict], answer: str, model: str | None
) -> None:
    if SITE_CACHE_SIZE <= 0 or SITE_CACHE_TTL <= 0 or history or not answer:
        return
    key = _cache_key(question, level)
    with _cache_lock:
        _cache[key] = (time.time(), answer, model)
        _cache.move_to_end(key)
        while len(_cache) > SITE_CACHE_SIZE:
            _cache.popitem(last=False)


def _cache_info() -> dict:
    with _cache_lock:
        size = len(_cache)
    return {
        "size": size,
        "max": SITE_CACHE_SIZE,
        "ttl": int(SITE_CACHE_TTL),
        "hits": int(_state.get("cache_hits") or 0),
    }


def _is_eval_request(request: Request) -> bool:
    """站长自测/评测请求（带正确 X-Solver-Eval 头）：正常答题但不计数、不写缓存。"""
    if not EVAL_TOKEN:
        return False
    token = (request.headers.get("x-solver-eval") or "").strip()
    return bool(token) and hmac.compare_digest(token, EVAL_TOKEN)


def _sse(obj: dict) -> bytes:
    return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8")


def _sse_stream(
    question: str, level: int, history: list[dict], t0: float, slot: _Slot, record: bool = True
):
    meta: dict = {}
    parts: list[str] = []
    try:
        yield _sse({"type": "meta", "backend": _state.get("backend") or "local"})
        if MODE == "api":
            # 云端思考模型可能十几秒不出正文：后台线程跑上游，主线程按心跳保活连接
            q: "queue.Queue[tuple[str, object]]" = queue.Queue(maxsize=128)

            def _worker() -> None:
                try:
                    for delta in _deltas(question, level, history, meta):
                        q.put(("delta", delta))
                    q.put(("done", None))
                except UpstreamError as exc:  # 交给主线程按 SSE error 事件转发
                    q.put(("upstream_error", exc))
                except Exception:  # noqa: BLE001
                    q.put(("failed", None))

            threading.Thread(target=_worker, daemon=True, name="sse-worker").start()
            while True:
                try:
                    kind, value = q.get(timeout=max(0.05, SSE_HEARTBEAT))
                except queue.Empty:
                    yield b": ping\n\n"  # SSE 注释行：前端解析器会忽略，仅用于保活
                    continue
                if kind == "delta":
                    parts.append(str(value))
                    yield _sse({"type": "delta", "text": value})
                elif kind == "done":
                    break
                elif kind == "upstream_error":
                    raise value  # type: ignore[misc]
                else:
                    raise RuntimeError("upstream worker failed")
        else:
            for delta in _deltas(question, level, history, meta):
                parts.append(delta)
                yield _sse({"type": "delta", "text": delta})
        answer = "".join(parts).strip()
        degraded = bool(meta.get("fallback"))
        if answer and not degraded and record:
            _cache_put(question, level, history, answer, meta.get("model") or _state.get("model"))
        if record:
            try:
                _record_solve()
            except Exception:  # noqa: BLE001
                logger.exception("[stats] 记录解题次数失败")
        yield _sse(
            {
                "type": "done",
                "elapsed_ms": int((time.time() - t0) * 1000),
                "cached": False,
                "model_used": meta.get("model") or _state.get("model"),
                "degraded": degraded,
                "finalized": bool(meta.get("finalized")),
            }
        )
    except UpstreamError as exc:
        logger.error("[site] 生成失败（上游）code=%s", exc.code)
        yield _sse({"type": "error", "code": exc.code, "message": exc.message})
    except Exception:
        logger.exception("[site] 生成失败")
        yield _sse(
            {
                "type": "error",
                "code": "generation_failed",
                "message": "AI 回答生成失败，请稍后重试。",
            }
        )
    finally:
        slot.release()


def _cached_sse_stream(cached: dict, t0: float, record: bool = True):
    """缓存命中的流式回复：直接回放缓存答案（不占并发槽、不调上游）。"""
    try:
        yield _sse({"type": "meta", "backend": _state.get("backend") or "local", "cached": True})
        text = cached.get("answer") or ""
        for i in range(0, len(text), 160):
            yield _sse({"type": "delta", "text": text[i : i + 160]})
        if record:
            try:
                _record_solve()
            except Exception:  # noqa: BLE001
                logger.exception("[stats] 记录解题次数失败")
        yield _sse(
            {
                "type": "done",
                "elapsed_ms": int((time.time() - t0) * 1000),
                "cached": True,
                "model_used": cached.get("model"),
                "degraded": False,
                "finalized": False,
            }
        )
    except Exception:  # noqa: BLE001
        logger.exception("[site] 缓存回放失败")


# ---------------- FastAPI 应用 ----------------
@asynccontextmanager
async def lifespan(_app: FastAPI):
    if AUTOLOAD:
        threading.Thread(target=_load_model, daemon=True, name="model-loader").start()
    _stats_ensure_loaded()
    yield


app = FastAPI(
    title="AI 数学解题助手",
    version=APP_VERSION,
    docs_url="/docs" if ENABLE_DOCS else None,
    redoc_url=None,
    openapi_url="/openapi.json" if ENABLE_DOCS else None,
    lifespan=lifespan,
)


@app.exception_handler(ApiError)
async def _handle_api_error(_request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.message}},
        headers=exc.headers,
    )


@app.exception_handler(Exception)
async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("[site] 未处理异常 %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"error": {"code": "internal_error", "message": "服务开小差了，请稍后重试。"}},
    )


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True}


@app.get("/api/status")
async def api_status() -> dict:
    payload = {
        "ready": bool(_state["ready"]),
        "loading": bool(_state["loading"]),
        "error": _state["error"],
        "mode": MODE,
        "backend": _state.get("backend"),
        "model": _state.get("model"),
        "queue": {"busy": _infer_lock.locked(), "waiting": _waiting},
        "limits": {
            "max_question_chars": MAX_QUESTION_CHARS,
            "rate_limit": RATE_LIMIT,
            "rate_window": int(RATE_WINDOW),
            "levels": [1, 2, 3],
            "default_level": DEFAULT_LEVEL,
            "max_history_rounds": MAX_HISTORY_ROUNDS,
        },
        "generation": {
            "max_tokens": [_cloud_max_tokens(1), _cloud_max_tokens(2), _cloud_max_tokens(3)],
            "temperature": _cloud_temperature(),
            "timeout": int(UPSTREAM_TIMEOUT),
        },
        # 上游诊断：当前模型链、重试次数、最近一次上游错误（只含数字码与时间，不含密钥/正文）
        "upstream": {
            "models": _api_models(),
            "retries": UPSTREAM_RETRIES,
            "last_error": _state.get("upstream_error"),
        }
        if MODE == "api"
        else None,
        "solve_total": _stats["solve_total"],
        "cache": _cache_info(),
        "eval_bypass": bool(EVAL_TOKEN),
        "version": APP_VERSION,
    }
    if DEBUG and _state.get("error_detail"):
        payload["error_detail"] = _state["error_detail"]
    return payload


@app.get("/api/stats")
async def api_stats() -> dict:
    """全网累计解题次数（页面底部展示；站长也可直接看）。"""
    return _stats_snapshot()


def _download_api_headers(accept: str) -> dict:
    headers = {
        "Accept": accept,
        "User-Agent": "ai-solver-site-download",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = DOWNLOAD_GITHUB_TOKEN or STATS_GITHUB_TOKEN
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _fetch_release_asset() -> dict | None:
    """在 GitHub Release 里按文件名查找桌面版安装包，返回 {id, name, size, tag, published_at}；没有则 None。"""
    ref = f"tags/{quote(DOWNLOAD_TAG, safe='')}" if DOWNLOAD_TAG else "latest"
    url = f"{STATS_GITHUB_API}/repos/{DOWNLOAD_GITHUB_REPO}/releases/{ref}"
    req = urllib.request.Request(url, headers=_download_api_headers("application/vnd.github+json"))
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    for asset in data.get("assets") or []:
        if isinstance(asset, dict) and asset.get("name") == DOWNLOAD_ASSET_NAME:
            return {
                "id": int(asset.get("id") or 0),
                "name": str(asset.get("name") or DOWNLOAD_ASSET_NAME),
                "size": int(asset.get("size") or 0),
                "tag": str(data.get("tag_name") or ""),
                "published_at": str(data.get("published_at") or ""),
            }
    return None


def desktop_version_from_tag(tag: str) -> str:
    """从 Release tag 解析桌面版版本号：desktop-v1.4.0 -> 1.4.0；无法解析返回空串。"""
    raw = str(tag or "").strip()
    if raw.startswith("desktop-v"):
        raw = raw[len("desktop-v"):]
    elif raw.startswith("desktop-"):
        raw = raw[len("desktop-"):]
    elif raw[:1] in ("v", "V"):
        raw = raw[1:]
    return raw if re.fullmatch(r"\d+(?:\.\d+)*", raw) else ""


def _download_asset_meta() -> dict | None:
    """带内存缓存的 Release 资产查询（成功缓存 10 分钟、失败缓存 60 秒）。"""
    now = time.time()
    with _download_lock:
        cached = _download_cache.get("asset")
        if cached and now < float(_download_cache.get("exp") or 0):
            return cached
    try:
        asset = _fetch_release_asset()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[download] 查询 Release 失败：%s", type(exc).__name__)
        asset = None
    with _download_lock:
        _download_cache["asset"] = asset
        _download_cache["exp"] = now + (DOWNLOAD_CACHE_TTL if asset else 60.0)
    return asset


def _open_download_stream(asset: dict):
    """打开 Release 资产的下载流（GitHub API 302 到 CDN，urlopen 自动跟随）。"""
    url = f"{STATS_GITHUB_API}/repos/{DOWNLOAD_GITHUB_REPO}/releases/assets/{int(asset['id'])}"
    req = urllib.request.Request(url, headers=_download_api_headers("application/octet-stream"))
    return urllib.request.urlopen(req, timeout=60)


def _download_fallback_url() -> str:
    if DOWNLOAD_TAG:
        return f"https://github.com/{DOWNLOAD_GITHUB_REPO}/releases/tag/{quote(DOWNLOAD_TAG, safe='')}"
    return f"https://github.com/{DOWNLOAD_GITHUB_REPO}/releases/latest"


@app.get("/download/windows")
def download_windows():
    """下载桌面版客户端（Windows 单文件 exe）：流式代理 GitHub Release 安装包。"""
    fallback = _download_fallback_url()
    asset = _download_asset_meta()
    if not asset:
        return RedirectResponse(fallback, status_code=302)
    try:
        resp = _open_download_stream(asset)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[download] 拉取安装包失败：%s", type(exc).__name__)
        return RedirectResponse(fallback, status_code=302)

    def _iter_chunks(chunks=64 * 1024):
        try:
            while True:
                chunk = resp.read(chunks)
                if not chunk:
                    break
                yield chunk
        finally:
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                pass

    headers = {
        "Content-Disposition": f'attachment; filename="{DOWNLOAD_ASSET_NAME}"',
        "Cache-Control": "public, max-age=300",
    }
    length = resp.headers.get("Content-Length")
    if length and str(length).isdigit():
        headers["Content-Length"] = str(length)
    return StreamingResponse(_iter_chunks(), media_type="application/octet-stream", headers=headers)


@app.get("/api/desktop/latest")
async def api_desktop_latest() -> dict:
    """桌面版客户端「检查更新」用：返回最新 Release 的版本号、大小与下载路径。"""
    asset = await run_in_threadpool(_download_asset_meta)
    version = desktop_version_from_tag((asset or {}).get("tag") or "")
    if not asset or not version:
        raise ApiError(503, "update_unavailable", "暂时无法获取桌面版更新信息，请稍后再试。")
    return {
        "version": version,
        "tag": str(asset.get("tag") or ""),
        "asset_name": str(asset.get("name") or DOWNLOAD_ASSET_NAME),
        "size": int(asset.get("size") or 0),
        "published_at": str(asset.get("published_at") or ""),
        "download_url": "/download/windows",
    }


@app.post("/api/ask")
async def api_ask(request: Request) -> dict:
    _check_rate(request)
    data = await _read_json(request)
    question, level, history = _parse_ask(data)
    internal = _is_eval_request(request)
    cached = _cache_get(question, level, history)
    if cached is not None:
        if not internal:
            _state["cache_hits"] = int(_state.get("cache_hits") or 0) + 1
            try:
                await run_in_threadpool(_record_solve)
            except Exception:  # noqa: BLE001
                logger.exception("[stats] 记录解题次数失败")
        return {
            "answer": cached["answer"],
            "elapsed_ms": 0,
            "backend": _state.get("backend"),
            "model_used": cached.get("model"),
            "cached": True,
            "finalized": False,
        }
    await run_in_threadpool(_require_ready)

    acquired = await run_in_threadpool(_acquire_slot, QUEUE_WAIT)
    if not acquired:
        raise ApiError(
            429,
            "busy",
            "当前提问的人比较多，请稍等几秒再试。",
            headers={"Retry-After": "3"},
        )
    slot = _Slot()
    t0 = time.time()
    meta: dict = {}
    try:
        answer = await run_in_threadpool(_collect, question, level, history, meta)
    except UpstreamError as exc:
        raise ApiError(exc.status_code, exc.code, exc.message, headers=exc.headers) from exc
    finally:
        slot.release()
    model_used = meta.get("model") or _state.get("model")
    if answer:
        if not meta.get("fallback") and not internal:
            _cache_put(question, level, history, answer, model_used)
        if not internal:
            try:
                await run_in_threadpool(_record_solve)
            except Exception:  # noqa: BLE001
                logger.exception("[stats] 记录解题次数失败")
    return {
        "answer": answer or "（模型没有给出回答，请换个问法试试）",
        "elapsed_ms": int((time.time() - t0) * 1000),
        "backend": _state.get("backend"),
        "model_used": model_used,
        "cached": False,
        "finalized": bool(meta.get("finalized")),
    }


@app.post("/api/ask/stream")
async def api_ask_stream(request: Request):
    _check_rate(request)
    data = await _read_json(request)
    question, level, history = _parse_ask(data)
    internal = _is_eval_request(request)
    cached = _cache_get(question, level, history)
    if cached is not None:
        if not internal:
            _state["cache_hits"] = int(_state.get("cache_hits") or 0) + 1
        t0 = time.time()
        return StreamingResponse(
            _cached_sse_stream(cached, t0, record=not internal),
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )
    await run_in_threadpool(_require_ready)

    acquired = await run_in_threadpool(_acquire_slot, QUEUE_WAIT)
    if not acquired:
        raise ApiError(
            429,
            "busy",
            "当前提问的人比较多，请稍等几秒再试。",
            headers={"Retry-After": "3"},
        )
    slot = _Slot()
    t0 = time.time()
    return StreamingResponse(
        _sse_stream(question, level, history, t0, slot, record=not internal),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
        background=BackgroundTask(slot.release),
    )


# ---------------- 安全响应头 ----------------
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


class SecurityHeadersMiddleware:
    """纯 ASGI 中间件（不缓冲响应体，兼容 SSE 流式）。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("Content-Security-Policy", CSP)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                headers.setdefault("X-Frame-Options", "DENY")
                headers.setdefault("Referrer-Policy", "no-referrer")
                headers.setdefault(
                    "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
                )
                if scope.get("path", "").startswith("/api/"):
                    headers.setdefault("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, send_with_headers)


app.add_middleware(SecurityHeadersMiddleware)

# 静态前端挂在最后，保证 /api/* 优先匹配
if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")


def main() -> None:
    import uvicorn

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logger.info("[site] 启动 http://%s:%s（mode=%s）", HOST, PORT, MODE)
    uvicorn.run(app, host=HOST, port=PORT, log_level="info", access_log=True)


if __name__ == "__main__":
    main()
