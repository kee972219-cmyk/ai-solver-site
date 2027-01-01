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

仓库地址：<https://github.com/kee972219-cmyk/ai-solver-site>（公开仓库，无密钥）

1. Render 控制台 → **New → Web Service → Public Git Repository**。
2. 填 `https://github.com/kee972219-cmyk/ai-solver-site`（只支持 GitHub / GitLab / Bitbucket，不支持 Gitee）。
3. Language 选 Docker，Instance 选 Free，Health Check Path 填 `/healthz`。
4. 环境变量填 6 项（Public Git Repository 不读取 render.yaml，需手填）：

| 变量 | 值 |
|---|---|
| `SITE_MODE` | `api` |
| `SITE_HOST` | `0.0.0.0` |
| `SITE_TRUST_PROXY` | `1` |
| `UPSTREAM_API_BASE` | `https://open.bigmodel.cn/api/paas/v4` |
| `UPSTREAM_MODEL` | `glm-4-flash-250414` |
| `UPSTREAM_API_KEY` | 智谱标准 API Key（只填在 Render 后台，勿提交仓库） |

5. Create Web Service，等首次构建完成后访问 `https://<服务名>.onrender.com`。

> 注意：本机到 github.com 的 git 协议受网络干扰，若无法 `git push`，可改用 GitHub REST API 创建提交。
