# AI 数学解题助手 · 云端 API 站点

FastAPI 后端 + 原生静态前端。推理走云端 OpenAI 兼容接口（默认智谱免费思考模型 `glm-4.7-flash`），
本仓库只含站点代码（无模型权重、无密钥）。

## 本地运行

```bash
pip install -r requirements-site.txt
export SITE_MODE=api
export UPSTREAM_API_BASE=https://open.bigmodel.cn/api/paas/v4
export UPSTREAM_MODEL=glm-4.7-flash
export UPSTREAM_API_KEY=你的密钥
export UPSTREAM_TIMEOUT=240
export UPSTREAM_MAX_TOKENS=1024,2048,16384
export UPSTREAM_TEMPERATURE=1.0
export UPSTREAM_EXTRA_BODY='{"thinking":{"type":"enabled"}}'
export UPSTREAM_RETRIES=4
export UPSTREAM_RETRY_BACKOFF=2.5
export UPSTREAM_FALLBACK_MODELS=glm-4.5-flash,glm-4-flash-250414
# 可选：全网累计解题次数持久化到仓库 stats 分支（不设则仅内存计数，重启归零）
# export STATS_GITHUB_REPO=kee972219-cmyk/ai-solver-site
# export STATS_GITHUB_TOKEN=你的 GitHub 令牌（该仓库 Contents 读写）
# 可选：相同题目答案缓存（默认开启 256 条 / 24 小时；命中不再调上游）
# export SITE_CACHE_SIZE=256
# export SITE_CACHE_TTL=86400
# 可选：内部评测令牌（请求头 X-Solver-Eval 匹配时不计全网解题次数、不写缓存）
# export SITE_EVAL_TOKEN=随机串
python -m app.public_site     # 打开 http://127.0.0.1:8787
```

## 部署到 Render（免费）

公开仓库：<https://github.com/kee972219-cmyk/ai-solver-site>

1. Render 控制台 → **New → Web Service → Public Git Repository**（只支持 GitHub / GitLab / Bitbucket）。
2. 填 `https://github.com/kee972219-cmyk/ai-solver-site`，Language 选 Docker，Instance 选 Free，Health Check Path 填 `/healthz`。
3. Public Git Repository 方式不会读取 render.yaml，需要手动添加下列环境变量：

| 变量 | 值 |
|---|---|
| `SITE_MODE` | `api` |
| `SITE_HOST` | `0.0.0.0` |
| `SITE_TRUST_PROXY` | `1` |
| `UPSTREAM_API_BASE` | `https://open.bigmodel.cn/api/paas/v4` |
| `UPSTREAM_MODEL` | `glm-4.7-flash`（更强可换 `glm-5.3-flash` / `glm-5.3` / `glm-5.4`，需余额） |
| `UPSTREAM_TIMEOUT` | `240`（思考模型单题可能 30~200 秒；超时按可重试错误处理） |
| `UPSTREAM_MAX_TOKENS` | `1024,2048,16384`（思考 token 也计入上限；三档 L1,L2,L3，L3 放大到 16384 防答案行前截断） |
| `UPSTREAM_TEMPERATURE` | `1.0`（智谱 4.7/5.x 推荐） |
| `UPSTREAM_EXTRA_BODY` | `{"thinking":{"type":"enabled"}}` |
| `UPSTREAM_RETRIES` | `4`（上限 429/5xx/超时且尚未输出正文时重试，共 5 次） |
| `UPSTREAM_RETRY_BACKOFF` | `2.5`（第 n 次重试等 n×2.5 秒，单次上限 8 秒；约 23 秒后才降级） |
| `UPSTREAM_FALLBACK_MODELS` | `glm-4.5-flash,glm-4-flash-250414`（主模型限流/额度用尽时按顺序降级：先同代免费模型 `glm-4.5-flash`（128K/96K），仍失败再老模型 `glm-4-flash-250414`；后备温度 0、max_tokens 与主模型同档、智谱接口默认关思考 `{"thinking":{"type":"disabled"}}`；可用 `UPSTREAM_FALLBACK_MAX_TOKENS` / `_TEMPERATURE` / `_EXTRA_BODY` 覆盖） |
| `STATS_GITHUB_REPO` | `kee972219-cmyk/ai-solver-site`（全网累计解题次数的持久化仓库；与 `STATS_GITHUB_TOKEN` 同时设置才生效，数据写在仓库 `stats` 分支 `data/stats.json`） |
| `STATS_GITHUB_TOKEN` | 你的 GitHub 令牌（建议 fine-grained，只授权该仓库 Contents: Read and write；不填则计数只存内存、实例重启归零） |
| `SITE_CACHE_SIZE` | `256`（可选：相同题目答案缓存条数上限，0 关闭；只缓存首轮、无追问、非降级的回答） |
| `SITE_CACHE_TTL` | `86400`（可选：缓存有效期秒，默认 24 小时） |
| `SITE_FINALIZE_ANSWER` | `1`（可选：首轮回答被截断或缺少「答案：」行时，用同一模型补一次收尾结论；`0` 关闭） |
| `SITE_EVAL_TOKEN` | （可选）内部评测令牌：请求头 `X-Solver-Eval` 与之相同的请求正常答题但不计全网解题次数、不写缓存；不设则关闭 |
| `DOWNLOAD_GITHUB_REPO` | `kee972219-cmyk/ai-solver-site`（可选：桌面版安装包所在 Release 的仓库；`/download/windows` 由此流式代理） |
| `DOWNLOAD_ASSET_NAME` | `TipoPlan-Desktop.exe`（可选：Release 里的安装包文件名） |
| `DOWNLOAD_TAG` | （可选）指定 Release tag，如 `desktop-v1.0.0`；留空取最新正式版 |
| `DOWNLOAD_GITHUB_TOKEN` | （可选）只读 GitHub 令牌；留空用 `STATS_GITHUB_TOKEN` 或匿名（匿名有速率限制） |
| `UPSTREAM_API_KEY` | 你的密钥（只填控制台，不要写进仓库） |

4. 部署完成后访问 `https://<服务名>.onrender.com/healthz` 应返回 `{"ok":true}`。

## 说明

- 免费实例无访问约 15 分钟后休眠，首次访问需要等 30~60 秒冷启动；
- 全网累计解题次数显示在页面底部（`GET /api/stats` 可查）：配置 `STATS_GITHUB_REPO` + `STATS_GITHUB_TOKEN` 后
  计数存到仓库 `stats` 分支，重启/重新部署自动恢复；未配置则只存内存（重启归零）；
- 相同题目（同档位、无追问）重复提问会命中答案缓存（默认 256 条 / 24 小时），秒回且不消耗上游额度；
  `/api/ask` 与 SSE `done` 事件会标注 `model_used` / `degraded`（是否降级）/ `cached`（是否缓存命中）；
- 站长自测/评测可在请求头带 `X-Solver-Eval: <SITE_EVAL_TOKEN>`：照常答题但不计全网解题次数、不写缓存；
- 桌面版客户端下载：页面右上角「下载桌面版」→ `GET /download/windows`，由服务端从 GitHub Release 流式代理安装包
  （`TipoPlan-Desktop.exe`，约 36 MB，轻量在线客户端，不含模型权重）；桌面版解题走本站 `/api/ask/stream`，
  以普通访客身份发出，成功解题同样计入全网累计次数；发布/更新安装包用 `scripts/build_desktop_client.py` +
  `scripts/release_desktop_client.py`；
  首页顶栏 logo 右侧为站名「题破计划」；
- 监听端口取平台注入的 `PORT`，未注入时默认 8787；
- 密钥只从服务端环境变量读取，不会出现在页面、接口响应或错误信息中；
- 思考型模型会先推理再输出正文，页面会显示「思考中 · Xs」计时；服务端每 5 秒发 SSE 心跳保活；
- 免费模型高峰期会被上游限流（智谱 1302/1305 → HTTP 429）：站点自动退避重试（最多 3 次），仍失败则降级到后备模型；
  `/api/status` 的 `upstream` 字段可看当前模型链与最近一次上游错误码。
