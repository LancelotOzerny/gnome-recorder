"""Shared application settings and audio device discovery."""
import json
import subprocess
from pathlib import Path

APP_ID = 'io.github.lancy.GnomeRecorder'
BASE = Path(__file__).resolve().parent
CONFIG = Path.home() / '.config' / 'gnome-recorder' / 'settings.json'
DEFAULTS = {
    'video_dir': str(Path.home() / 'Видео' / 'Записи экрана'),
    'audio_dir': str(Path.home() / 'Музыка' / 'Записи аудио'),
    'cursor': True,
    'countdown': 0,
    'audio_in_video': False,
    'merge_audio_video': True,
    'audio_format': 'wav',
    'video_format': 'mp4',
    'open_folder': False,
    'audio_sources': [],
    'shortcut_start': '<Control><Alt>r',
    'shortcut_pause': '<Control><Alt>p',
    'shortcut_stop': '<Control><Alt>s',
    'area_x': 0, 'area_y': 0, 'area_width': 1280, 'area_height': 720,
}


def load_settings():
    data = dict(DEFAULTS)
    try:
        saved = json.loads(CONFIG.read_text(encoding='utf-8'))
        if isinstance(saved, dict):
            data.update({k: v for k, v in saved.items() if k in data})
    except (OSError, ValueError):
        pass
    return data


def save_settings(data):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def audio_devices():
    """Return PulseAudio/PipeWire sources with their user-facing device names."""
    try:
        out = subprocess.check_output(
            ['pactl', '--format=json', 'list', 'sources'], text=True, timeout=5)
        sources = json.loads(out)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError):
        return []
    if not isinstance(sources, list):
        return []

    result = []
    for source in sources:
        name = source.get('name')
        if not name:
            continue
        properties = source.get('properties', {})
        # device.description is the name shown by GNOME/PipeWire, e.g. "TDS Core".
        # Keep the technical source name as the value used by pulsesrc only.
        description = (properties.get('device.description')
                       or properties.get('node.description')
                       or properties.get('device.product.name')
                       or name)
        is_monitor = name.endswith('.monitor') or 'monitor_of_sink' in source
        kind = 'Системный звук' if is_monitor else 'Микрофон'
        label = f'{kind}: {description}'
        result.append((name, label))
    return result


