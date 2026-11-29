#!/usr/bin/env bash
set -euo pipefail

echo 'GNOME Recorder — установка для Ubuntu / GNOME'
if [[ "$EUID" -eq 0 ]]; then
  echo "Запускайте установщик от обычного пользователя, без sudo."
  exit 1
fi
# Зависимости устанавливаются отдельно, чтобы обновление приложения не
# зависело от недоступных сторонних репозиториев APT.
if [[ "${1:-}" == "--deps" ]]; then
  sudo apt update
  sudo apt install -y python3-gi python3-gst-1.0 gir1.2-gtk-3.0 \
    gir1.2-ayatanaappindicator3-0.1 libayatana-appindicator3-1 \
    gstreamer1.0-tools gstreamer1.0-pipewire gstreamer1.0-plugins-base \
    gstreamer1.0-plugins-good gstreamer1.0-plugins-bad \
    gstreamer1.0-plugins-ugly gstreamer1.0-libav \
    pulseaudio-utils xdg-desktop-portal xdg-desktop-portal-gnome
fi

APP_DIR="$HOME/.local/share/gnome-recorder"
mkdir -p "$APP_DIR" "$HOME/.local/share/applications" "$HOME/.config/autostart"
cp "$(dirname "$0")/recorder.py" "$APP_DIR/recorder.py"
cp "$(dirname "$0")/recorder_config.py" "$APP_DIR/recorder_config.py"
cp "$(dirname "$0")/mutter_capture.py" "$APP_DIR/mutter_capture.py"
mkdir -p "$APP_DIR/ui"
cp "$(dirname "$0")"/ui/*.py "$APP_DIR/ui/"
# Копируем иконки интерфейса вместе с программой.
mkdir -p "$APP_DIR/icons"
cp "$(dirname "$0")"/icons/*.png "$APP_DIR/icons/"
chmod +x "$APP_DIR/recorder.py"
cat > "$HOME/.local/share/applications/io.github.lancy.GnomeRecorder.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=GNOME Recorder
Name[ru]=Запись экрана и аудио
Comment=Screen and audio recorder for GNOME Wayland
Exec=/usr/bin/python3 $APP_DIR/recorder.py
Icon=media-record
Terminal=false
Categories=AudioVideo;Recorder;
StartupNotify=false
EOF
cp "$HOME/.local/share/applications/io.github.lancy.GnomeRecorder.desktop" \
   "$HOME/.config/autostart/io.github.lancy.GnomeRecorder.desktop"

# Optional read-only GNOME Shell integration for native Wayland windows.
EXT_UUID="recorder-sources@lancy-dev.ru"
EXT_DIR="$HOME/.local/share/gnome-shell/extensions/$EXT_UUID"
mkdir -p "$EXT_DIR"
cp "$(dirname "$0")/extension/metadata.json" "$(dirname "$0")/extension/extension.js" "$EXT_DIR/"
echo "Расширение установлено: $EXT_DIR"
echo "После обновления расширения требуется повторный вход в сеанс GNOME."
if command -v gnome-extensions >/dev/null; then
  if ! gnome-extensions enable "$EXT_UUID"; then
    echo "Для списка окон выйдите из сеанса, войдите снова и выполните: gnome-extensions enable $EXT_UUID"
  fi
fi

# GSettings customized shortcuts (do not overwrite existing bindings).
python3 "$(dirname "$0")/shortcuts.py" install "$APP_DIR/recorder.py"
echo
echo 'Установка завершена.'
echo "Запуск: /usr/bin/python3 $APP_DIR/recorder.py"
echo 'Вход в систему: автозапуск включён (можно отключить в Приложениях автозагрузки).'
echo 'Горячие клавиши: Ctrl+Alt+R, Ctrl+Alt+P, Ctrl+Alt+S.'

