# VivoYouTube - Transmisión en vivo de Cámara IP Hikvision a YouTube

Sistema liviano en **Python + FFmpeg** (sin dependencias externas) diseñado para probarse en Windows y desplegarse luego en una **Raspberry Pi**.

## 1. Configuración de la Cámara Hikvision (Importante)
Para que la Raspberry Pi transmita sin consumir CPU:
1. Entrá a la interfaz web de tu cámara Hikvision (**Configuración -> Video/Audio**).
2. En el flujo que vayas a usar (ej. Main Stream o Sub Stream):
   - **Codificación de video**: elegí **H.264** (YouTube no acepta H.265 por RTMP sin recodificar).
   - **FPS**: 25 o 30.
   - **I-Frame Interval**: 50 o 60 (cada 2 segundos).
3. URL RTSP típica de Hikvision (Doble Lente):
   - Lente 1 (Main Stream): `rtsp://admin:TU_PASSWORD@IP_CAMARA:554/Streaming/Channels/101`
   - Lente 1 (Sub Stream): `rtsp://admin:TU_PASSWORD@IP_CAMARA:554/Streaming/Channels/102`
   - Lente 2 (Main Stream): `rtsp://admin:TU_PASSWORD@IP_CAMARA:554/Streaming/Channels/201`

## 2. Uso en Windows (Pruebas)
1. Instalá **FFmpeg** (si no lo tenés):
   ```powershell
   winget install Gyan.FFmpeg
   ```
   *(Reiniciá la terminal después de instalarlo).*
2. Iniciá el panel web:
   ```powershell
   python web_ui.py
   ```
3. Abrí `http://localhost:5000` en tu navegador, pegá tu **RTSP URL** y tu **YouTube Stream Key**, guardá y hacé clic en **Iniciar Vivo**.

*(También podés correrlo directo por consola sin panel web con `python streamer.py`).*

## 3. Despliegue en Raspberry Pi
1. Copiá esta carpeta a la Raspberry Pi (por `scp`, `git`, o pendrive).
2. Ejecutá el instalador:
   ```bash
   chmod +x install_rpi.sh
   ./install_rpi.sh
   ```
3. El servicio `vivoyoutube` quedará corriendo automáticamente al encender la Raspberry Pi, y vas a poder controlarlo desde cualquier dispositivo en tu red entrando a `http://IP_DE_TU_RASPBERRY:5000`.

## 4. Transmisión a Instagram Live (o YouTube + Instagram en simultáneo)
Desde el **panel web** (`web_ui.py`) o por **CLI** (`raspberry.py`), podés elegir destino:
- `youtube`: solo YouTube Live.
- `instagram`: solo Instagram Live (`rtmps://live-upload.instagram.com:443/rtmp/`), reencuadrado a **9:16 vertical con bandas negras** (`720x1280` o `1080x1920`).
- `both`: ambos en simultáneo desde un mismo proceso FFmpeg.

Ejemplos con `raspberry.py` (probando con `ejemplo.mp4` en `--dry-run`):
```powershell
python raspberry.py --target instagram --ig-rotate 90 -i ejemplo.mp4 -d 5 --dry-run
python raspberry.py --target both --encoder copy --ig-rotate 90 -i ejemplo.mp4 -d 5 --dry-run
```
Para transmitir en vivo a Instagram (pegando la Stream Key de Instagram Live Producer):
```bash
python3 raspberry.py --target both --encoder copy --ig-rotate 90 --key TU_KEY_YT --ig-key "TU_KEY_IG"
```

## 5. Guardar jugadas en Google Drive (1x=20s, 2x=40s, 3x=60s)
Durante el vivo se mantiene un buffer circular liviano (`-c:v copy` en `replay_buffer/`).
Al apretar **Guardar Jugada** en el panel web (o un botón físico GPIO en Raspberry Pi conectado entre el pin BCM configurado y GND):
- **1 pulsación:** guarda los últimos **20 segundos**.
- **2 pulsaciones:** guarda los últimos **40 segundos**.
- **3 pulsaciones:** guarda los últimos **60 segundos**.

Los clips `.mp4` se guardan en `clips/` y se suben automáticamente a Google Drive usando `rclone`:
- En Windows: `winget install Rclone.Rclone` y luego `rclone config` (crear remote llamado `gdrive` de tipo Google Drive).
- En Raspberry Pi: `sudo apt install -y rclone python3-gpiozero` y luego `rclone config`.
