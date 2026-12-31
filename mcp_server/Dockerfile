FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

ARG PIP_INDEX_URL=https://pypi.org/simple
RUN pip install --no-cache-dir -i "${PIP_INDEX_URL}" --upgrade pip

# 可选 Debian 镜像源（国内/内网环境可传 --build-arg APT_MIRROR=https://mirrors.tuna.tsinghua.edu.cn，留空走官方源）
ARG APT_MIRROR=
# SVG → PNG 光栅化（cairosvg 依赖 libcairo/libpango）与 PPT 图示中的中文字体
RUN if [ -n "${APT_MIRROR}" ]; then \
        sed -i "s|http://deb.debian.org|${APT_MIRROR%/}|g" /etc/apt/sources.list.d/debian.sources; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        libcairo2 libpango-1.0-0 libpangocairo-1.0-0 libgdk-pixbuf-2.0-0 shared-mime-info fontconfig fonts-wqy-zenhei \
    && printf '<?xml version="1.0"?>\n<!DOCTYPE fontconfig SYSTEM "fonts.dtd">\n<fontconfig>\n  <alias><family>sans-serif</family><prefer><family>WenQuanYi Zen Hei</family></prefer></alias>\n  <alias><family>Microsoft YaHei</family><prefer><family>WenQuanYi Zen Hei</family></prefer></alias>\n  <alias><family>PingFang SC</family><prefer><family>WenQuanYi Zen Hei</family></prefer></alias>\n  <alias><family>Noto Sans CJK SC</family><prefer><family>WenQuanYi Zen Hei</family></prefer></alias>\n</fontconfig>\n' > /etc/fonts/local.conf \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --no-cache-dir -i "${PIP_INDEX_URL}" -r requirements.txt

COPY . ./
RUN mkdir -p /app/exports && python templates/init_word_template.py

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["python", "server.py"]
