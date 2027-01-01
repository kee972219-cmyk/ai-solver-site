# AI 数学解题助手 · 云端 API 站点

FastAPI 后端 + 原生静态前端。推理走云端 OpenAI 兼容接口（默认智谱 `glm-4-flash-250414`），
本仓库只含站点代码（无模型权重、无密钥）。

## 本地运行

```bash
pip install -r requirements-site.txt
export SITE_MODE=api
export UPSTREAM_API_BASE=https://open.bigmodel.cn/api/paas/v4
export UPSTREAM_MODEL=glm-4-flash-250414
export UPSTREAM_API_KEY=你的密钥
python -m app.public_site     # 打开 http://127.0.0.1:8787
```

## 部署到 Render（免费）

1. 把本仓库推送到 GitLab（公开或私有均可）。
2. Render 控制台 → New → Blueprint → 选择本仓库 → 填入 `UPSTREAM_API_KEY` → Apply。
   或 New → Web Service → 选择本仓库 → Runtime 选 Docker → 手动添加下列环境变量。
3. 环境变量：

| 变量 | 值 |
|---|---|
| `SITE_MODE` | `api` |
| `SITE_HOST` | `0.0.0.0` |
| `SITE_TRUST_PROXY` | `1` |
| `UPSTREAM_API_BASE` | `https://open.bigmodel.cn/api/paas/v4` |
| `UPSTREAM_MODEL` | `glm-4-flash-250414` |
| `UPSTREAM_API_KEY` | 你的密钥（只填控制台，不要写进仓库） |

4. 部署完成后访问 `https://<服务名>.onrender.com/healthz` 应返回 `{"ok":true}`。

## 说明

- 免费实例无访问约 15 分钟后休眠，首次访问需要等 30~60 秒冷启动；
- 监听端口取平台注入的 `PORT`，未注入时默认 8787；
- 密钥只从服务端环境变量读取，不会出现在页面、接口响应或错误信息中。
