#!/usr/bin/env bash
set -e

echo "=== Instalando dependencias en Raspberry Pi ==="
sudo apt-get update
sudo apt-get install -y ffmpeg python3

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ ! -f "$APP_DIR/config.json" ]; then
  cp "$APP_DIR/config.example.json" "$APP_DIR/config.json"
  echo "Se creó config.json desde config.example.json. Editalo con tu RTSP URL y Stream Key."
fi

SERVICE_FILE="/etc/systemd/system/vivoyoutube.service"
sudo tee "$SERVICE_FILE" > /dev/null <<EOF
[Unit]
Description=VivoYouTube Hikvision Streamer
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$APP_DIR
ExecStart=/usr/bin/python3 $APP_DIR/web_ui.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable vivoyoutube
sudo systemctl restart vivoyoutube

echo "=== Listo ==="
echo "Panel web: http://$(hostname -I | awk '{print $1}'):5000"
echo "Ver logs: sudo journalctl -u vivoyoutube -f"
