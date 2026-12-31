FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    DISPLAY=:99 \
    QT_ACCESSIBILITY=1 \
    QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 \
    LANG=zh_CN.UTF-8 \
    LC_ALL=zh_CN.UTF-8

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    wget \
    locales \
    xvfb \
    openbox \
    x11vnc \
    novnc \
    websockify \
    xdotool \
    xclip \
    scrot \
    x11-utils \
    dbus-x11 \
    at-spi2-core \
    fonts-noto-cjk \
    fonts-wqy-zenhei \
    python3 \
    python3-pip \
    python3-pil \
    python3-gi \
    gir1.2-atspi-2.0 \
    libnss3 \
    libnspr4 \
    libatk1.0-0 \
    libatk-bridge2.0-0 \
    libcups2 \
    libdrm2 \
    libxkbcommon-x11-0 \
    libxcb-icccm4 \
    libxcb-image0 \
    libxcb-keysyms1 \
    libxcb-randr0 \
    libxcb-render-util0 \
    libxcb-shape0 \
    libxcb-xfixes0 \
    libxcb-glx0 \
    libxcomposite1 \
    libxdamage1 \
    libxfixes3 \
    libxrandr2 \
    libgbm1 \
    libasound2t64 \
    libpango-1.0-0 \
    libcairo2 \
    libglib2.0-0 \
    libatomic1 \
    libopengl0 \
    libgl1 \
    libegl1 \
    libxss1 \
    libxtst6 \
    libxkbfile1 \
    libvulkan1 \
    libpulse0 \
    libwayland-egl1 \
    libwayland-client0 \
    libwayland-cursor0 \
    libgl1-mesa-dri \
    libxcb-cursor0 \
    libxi6 \
    libxcursor1 \
    && locale-gen zh_CN.UTF-8 \
    && rm -rf /var/lib/apt/lists/*

# Compatibility symlink for Ubuntu 24.04 libtiff6 if needed by WeChat
RUN if [ ! -e /usr/lib/x86_64-linux-gnu/libtiff.so.5 ] && [ -e /usr/lib/x86_64-linux-gnu/libtiff.so.6 ]; then \
      ln -s /usr/lib/x86_64-linux-gnu/libtiff.so.6 /usr/lib/x86_64-linux-gnu/libtiff.so.5; \
    fi

# Download and install official Tencent WeChat for Linux (x86_64)
RUN wget -q -O /tmp/WeChatLinux_x86_64.deb "https://dldir1v6.qq.com/weixin/Universal/Linux/WeChatLinux_x86_64.deb" \
    && apt-get update \
    && (dpkg -i /tmp/WeChatLinux_x86_64.deb || apt-get install -f -y --no-install-recommends) \
    && rm -f /tmp/WeChatLinux_x86_64.deb \
    && rm -rf /var/lib/apt/lists/*

# Lightweight Python API server inside desktop container
RUN pip3 install --no-cache-dir --break-system-packages --ignore-installed fastapi uvicorn pydantic

WORKDIR /opt/wechat-daemon
COPY share/ /opt/xmas-share/
COPY daemon.py /opt/wechat-daemon/daemon.py
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 18400 6080

ENTRYPOINT ["/entrypoint.sh"]
