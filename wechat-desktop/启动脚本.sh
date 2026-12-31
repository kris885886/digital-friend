#!/bin/bash
set -e

rm -f /tmp/.X99-lock /tmp/.X11-unix/X99

export DISPLAY=:99
export QT_ACCESSIBILITY=1
export QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1
export XDG_RUNTIME_DIR=/tmp/runtime-root
mkdir -p "$XDG_RUNTIME_DIR" && chmod 700 "$XDG_RUNTIME_DIR"

# Ensure valid machine-id for D-Bus and Chromium/WeChat
dbus-uuidgen > /etc/machine-id
mkdir -p /var/lib/dbus
cp /etc/machine-id /var/lib/dbus/machine-id

# Start DBus session
eval "$(dbus-launch --sh-syntax)"
export DBUS_SESSION_BUS_ADDRESS

# Start virtual X11 display (1280x800, 24-bit color)
Xvfb :99 -screen 0 1280x800x24 -ac +extension GLX +render -noreset > /tmp/xvfb.log 2>&1 &
sleep 1.5

# Start lightweight window manager
openbox > /tmp/openbox.log 2>&1 &
sleep 1

# Start x11vnc bound to localhost inside container (proxied via websockify / noVNC)
x11vnc -display :99 -forever -shared -nopw -rfbport 5900 -listen 127.0.0.1 -bg -o /tmp/x11vnc.log

# Start noVNC / websockify on 6080 (proxied through digital-friend with auth lock)
websockify --web=/usr/share/novnc/ 6080 127.0.0.1:5900 > /tmp/novnc.log 2>&1 &

# Launch official WeChat in background
mkdir -p /root/.xwechat /root/xwechat_files
/opt/wechat/wechat --no-sandbox --disable-gpu > /tmp/wechat.log 2>&1 &

# Run control daemon in foreground
exec python3 -m uvicorn daemon:app --host 0.0.0.0 --port 18400
