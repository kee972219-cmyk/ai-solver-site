# 云端 API 模式站点（无 GPU、无本地模型）：FastAPI + 静态前端
# 供 Render / Koyeb 等支持 Dockerfile 的免费容器托管使用
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SITE_HOST=0.0.0.0 \
    SITE_MODE=api

WORKDIR /srv/site

COPY requirements-site.txt ./
RUN pip install --no-cache-dir -r requirements-site.txt

COPY app ./app
COPY web ./web

RUN useradd --create-home --uid 10001 appuser
USER appuser

# 监听端口：平台注入 PORT（Render 默认 10000），未注入时程序默认 8787。
# 注意不要在本文件设置 SITE_PORT，否则会覆盖平台注入的 PORT。
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT', '8787'), timeout=2)"

CMD ["python", "-m", "app.public_site"]
