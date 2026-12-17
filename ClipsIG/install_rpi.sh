#!/usr/bin/env bash
set -euo pipefail

echo "=== Instalando dependencias para Raspberry Pi 5 (ClipsIG Pádel) ==="
sudo apt-get update
sudo apt-get install -y ffmpeg python3 python3-pip python3-gpiozero python3-lgpio python3-yaml python3-psutil python3-opencv rclone tzdata

echo "=== Instalando dependencias Python de IA (PyTorch CPU + Ultralytics / Supervision / Trackers) ==="
python3 -m pip install --break-system-packages --upgrade torch torchvision --index-url https://download.pytorch.org/whl/cpu || true
python3 -m pip install --break-system-packages --upgrade ultralytics supervision trackers ncnn pnnx || true

if command -v timedatectl >/dev/null 2>&1; then
  sudo timedatectl set-timezone America/Argentina/Salta || true
fi

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
mkdir -p "$APP_DIR/clips"

if [ ! -f "$APP_DIR/config.json" ]; then
  cp "$APP_DIR/config.example.json" "$APP_DIR/config.json"
  echo "Se creó config.json desde config.example.json. Editalo desde el panel web o por terminal."
fi

SERVICE_FILE="/etc/systemd/system/clipsig.service"
sudo tee "$SERVICE_FILE" > /dev/null <<EOF
[Unit]
Description=ClipsIG - Hikvision Replay & Google Drive Uploader
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$APP_DIR
Environment=PYTHONUNBUFFERED=1
ExecStart=/usr/bin/python3 $APP_DIR/web_ui.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable clipsig
sudo systemctl restart clipsig

IP_LOCAL="$(hostname -I | awk '{print $1}')"
echo ""
echo "=== Instalación completa ==="
echo "Panel web: http://${IP_LOCAL:-localhost}:5000"
echo "Ver logs en vivo: sudo journalctl -u clipsig -f"
echo ""
if ! rclone listremotes 2>/dev/null | grep -q '^gdrive:'; then
  echo "IMPORTANTE: Todavía falta vincular Google Drive con rclone."
  echo "Ejecutá: rclone config"
  echo "Creá un remote llamado 'gdrive' de tipo 'drive' (Google Drive)."
fi
