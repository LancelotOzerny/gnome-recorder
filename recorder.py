#!/usr/bin/env python3
"""GNOME Recorder: GTK3/AppIndicator screen and audio recorder for Wayland."""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

# A terminal launched by VS Code's Snap can export its private GTK modules,
# schema directory and XDG data directories. They may be incompatible with the
# system GTK/GNOME libraries, causing GTK to abort before our window is created.
snap_original_data_dirs = os.environ.pop('XDG_DATA_DIRS_VSCODE_SNAP_ORIG', None)
if snap_original_data_dirs:
    os.environ['XDG_DATA_DIRS'] = snap_original_data_dirs
for env_name in ('GSETTINGS_SCHEMA_DIR', 'GTK_PATH', 'GTK_EXE_PREFIX',
                 'GIO_MODULE_DIR', 'GIO_EXTRA_MODULES', 'GTK_IM_MODULE_FILE'):
    os.environ.pop(env_name, None)

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gst', '1.0')
from gi.repository import Gtk, GLib, Gio, Gst, Gdk, GdkPixbuf

try:
    gi.require_version('AyatanaAppIndicator3', '0.1')
    from gi.repository import AyatanaAppIndicator3 as AppIndicator
except (ImportError, ValueError):
    try:
        gi.require_version('AppIndicator3', '0.1')
        from gi.repository import AppIndicator3 as AppIndicator
    except (ImportError, ValueError):
        AppIndicator = None

Gst.init(None)
APP_ID = 'io.github.lancy.GnomeRecorder'
BASE = Path(__file__).resolve().parent
CONFIG = Path.home() / '.config' / 'gnome-recorder' / 'settings.json'
DEFAULTS = {
    'video_dir': str(Path.home() / 'Видео' / 'Записи экрана'),
    'audio_dir': str(Path.home() / 'Музыка' / 'Записи аудио'),
    'cursor': True,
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


def gst_quote(text):
    # GStreamer launch string syntax; paths may include spaces/non-ASCII characters.
    return '"' + str(text).replace('\\', '\\\\').replace('"', '\\"') + '"'


class PortalSession:
    BUS = 'org.freedesktop.portal.Desktop'
    PATH = '/org/freedesktop/portal/desktop'
    IFACE = 'org.freedesktop.portal.ScreenCast'

    def __init__(self, done):
        self.conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.done = done
        self.session = None
        self.fd = None
        self.pending = {}
        self.subscriptions = []
        self.closed_subscription = None

    def _request(self, method, parameters, callback):
        index = 0 if method == 'CreateSession' else (1 if method == 'SelectSources' else 2)
        token = parameters.get_child_value(index).lookup_value(
            'handle_token', GLib.VariantType.new('s')).get_string()
        sender = self.conn.get_unique_name()[1:].replace('.', '_')
        predicted = '/org/freedesktop/portal/desktop/request/' + sender + '/' + token
        # Subscribe before sending: portals can answer immediately.
        sid = self.conn.signal_subscribe(self.BUS, 'org.freedesktop.portal.Request', 'Response',
                                         predicted, None, Gio.DBusSignalFlags.NONE,
                                         self._on_response, token)
        self.subscriptions.append(sid)
        self.pending[token] = (sid, callback)
        def returned(conn, result, _):
            try:
                reply = conn.call_finish(result)
                actual = reply.unpack()[0]
                if actual != predicted:
                    # Usually identical when handle_token is accepted.
                    self.conn.signal_unsubscribe(sid)
                    if token in self.pending:
                        new_sid = self.conn.signal_subscribe(self.BUS, 'org.freedesktop.portal.Request',
                                                             'Response', actual, None,
                                                             Gio.DBusSignalFlags.NONE,
                                                             self._on_response, token)
                        self.pending[token] = (new_sid, callback)
                        self.subscriptions.append(new_sid)
            except Exception as exc:
                pair = self.pending.pop(token, None)
                if pair:
                    self.conn.signal_unsubscribe(pair[0])
                    callback(None, str(exc))
        self.conn.call(self.BUS, self.PATH, self.IFACE, method, parameters,
                       GLib.VariantType.new('(o)'), Gio.DBusCallFlags.NONE, -1,
                       None, returned, None)

    def _on_response(self, conn, sender, path, interface, signal, parameters, token):
        pair = self.pending.pop(token, None)
        if not pair:
            return
        sid, callback = pair
        self.conn.signal_unsubscribe(sid)
        code, result = parameters.unpack()
        if code != 0:
            callback(None, 'Выбор отменён' if code == 1 else 'Портал отказал в доступе')
        else:
            callback(result, None)

    def start(self, mode, cursor):
        token = 'rec' + uuid.uuid4().hex
        self._request('CreateSession', GLib.Variant('(a{sv})', [{
            'handle_token': GLib.Variant('s', token),
            'session_handle_token': GLib.Variant('s', 'sess' + uuid.uuid4().hex),
        }]), lambda result, error: self._created(result, error, mode, cursor))

    def _created(self, result, error, mode, cursor):
        if error:
            self.done(None, error)
            return
        self.session = result['session_handle']
        self.closed_subscription = self.conn.signal_subscribe(self.BUS, 'org.freedesktop.portal.Session',
            'Closed', self.session, None, Gio.DBusSignalFlags.NONE, self._closed)
        # cursor_mode: 1 hidden, 2 embedded; types: 1 monitors, 2 windows.
        opts = {'handle_token': GLib.Variant('s', 'rec' + uuid.uuid4().hex),
                'types': GLib.Variant('u', 2 if mode == 'window' else 1),
                'multiple': GLib.Variant('b', False),
                'cursor_mode': GLib.Variant('u', 2 if cursor else 1)}
        self._request('SelectSources', GLib.Variant('(oa{sv})', [self.session, opts]),
                      self._selected)

    def _selected(self, result, error):
        if error:
            self.close()
            self.done(None, error)
            return
        self._request('Start', GLib.Variant('(osa{sv})', [self.session, '', {
            'handle_token': GLib.Variant('s', 'rec' + uuid.uuid4().hex)}]), self._started)

    def _started(self, result, error):
        if error:
            self.close()
            self.done(None, error)
            return
        try:
            streams = result['streams']
            if not streams:
                raise RuntimeError('Портал не предоставил видеопоток')
            node = int(streams[0][0])
            size = streams[0][1].get('size')
            params = GLib.Variant('(oa{sv})', [self.session, {}])
            reply, fd_list = self.conn.call_with_unix_fd_list_sync(
                self.BUS, self.PATH, self.IFACE, 'OpenPipeWireRemote', params,
                GLib.VariantType.new('(h)'), Gio.DBusCallFlags.NONE, -1, None, None)
            fd_idx = reply.unpack()[0]
            self.fd = fd_list.get(fd_idx)
            self.done((node, self.fd, size), None)
        except Exception as exc:
            self.close()
            self.done(None, str(exc))

    def _closed(self, *args):
        self.session = None

    def close(self):
        if self.session:
            try:
                self.conn.call(self.BUS, self.session, 'org.freedesktop.portal.Session',
                               'Close', None, None, Gio.DBusCallFlags.NONE, -1, None, None, None)
            except Exception:
                pass
            self.session = None
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None
        if self.closed_subscription:
            self.conn.signal_unsubscribe(self.closed_subscription)
            self.closed_subscription = None
        for sid, _ in self.pending.values():
            self.conn.signal_unsubscribe(sid)
        self.pending.clear()


def has_encoder(name):
    return Gst.ElementFactory.find(name) is not None


def audio_mix_chain(sources, encoder):
    """Returns a GStreamer launch string for 1+ audio devices mixed to one stream."""
    if not sources:
        return None
    head = 'audiomixer name=amix ! audioconvert ! audioresample ! ' + encoder
    tails = ' '.join('pulsesrc device=' + gst_quote(src) +
                     ' do-timestamp=true ! queue ! audioconvert ! audioresample ! amix.'
                     for src in sources)
    return head, tails


class Recording:
    def __init__(self, finished, error):
        self.pipelines = []
        self.pending_eos = set()
        self.finished_cb = finished
        self.error_cb = error
        self.paths = []
        self.stopping = False
        self.failed = False
        self.elapsed = 0.0
        self.started_at = None

    def _add(self, description, path):
        pipeline = Gst.parse_launch(description)
        bus = pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect('message', self._bus_msg, pipeline)
        self.pipelines.append(pipeline)
        self.pending_eos.add(pipeline)
        self.paths.append(path)

    def _start(self):
        for pipe in self.pipelines:
            if pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                raise RuntimeError('Не удалось запустить GStreamer')
        self.started_at = time.monotonic()

    def begin_audio(self, settings, sources):
        if not sources:
            raise ValueError('Выберите хотя бы одно аудиоустройство')
        fmt = settings['audio_format']
        encoder = 'wavenc' if fmt == 'wav' else 'lamemp3enc target=quality quality=2'
        if not has_encoder('wavenc' if fmt == 'wav' else 'lamemp3enc'):
            raise RuntimeError('Не найден аудиокодер для ' + fmt)
        directory = Path(settings['audio_dir']).expanduser()
        directory.mkdir(parents=True, exist_ok=True)
        dest = directory / ('Аудио ' + datetime.now().strftime('%Y-%m-%d %H-%M-%S') + '.' + fmt)
        chain = audio_mix_chain(sources, encoder)
        self._add(chain[0] + ' ! filesink location=' + gst_quote(dest) + ' ' + chain[1], dest)
        self._start()

    def begin_video(self, settings, sources, node, fd, mode, stream_size=None):
        if not has_encoder('x264enc'):
            raise RuntimeError('Не найден x264enc. Установите gstreamer1.0-plugins-ugly')
        directory = Path(settings['video_dir']).expanduser()
        directory.mkdir(parents=True, exist_ok=True)
        base = 'Видео ' + datetime.now().strftime('%Y-%m-%d %H-%M-%S')
        dest = directory / (base + '.mp4')
        video = ('pipewiresrc fd=' + str(fd) + ' path=' + str(node) +
                 ' do-timestamp=true ! queue ! videoconvert ! videorate ! '
                 'video/x-raw,framerate=30/1 ! ')
        if mode == 'area':
            x, y = max(0, int(settings['area_x'])), max(0, int(settings['area_y']))
            w, h = max(2, int(settings['area_width'])), max(2, int(settings['area_height']))
            if not stream_size or len(stream_size) != 2:
                raise RuntimeError('Портал не сообщил размер экрана: обрезка области недоступна')
            screen_w, screen_h = map(int, stream_size)
            if x + w > screen_w or y + h > screen_h:
                raise ValueError(f'Область выходит за пределы выбранного экрана ({screen_w}×{screen_h})')
            right = screen_w - x - w
            bottom = screen_h - y - h
            video += f'videocrop left={x} top={y} right={right} bottom={bottom} ! '
        video += ('x264enc speed-preset=ultrafast tune=zerolatency bitrate=5000 key-int-max=60 ! '
                  'h264parse ! queue ! mux.')
        selected = list(sources) if settings['audio_in_video'] else []
        if selected and settings['merge_audio_video']:
            aac = next((s for s in ('avenc_aac', 'voaacenc', 'fdkaacenc') if has_encoder(s)), None)
            if not aac:
                raise RuntimeError('Для MP4 со звуком нужен AAC-кодер (gstreamer1.0-libav / plugins-bad)')
            chain = audio_mix_chain(selected, aac + ' ! queue ! mux.')
            desc = 'mp4mux name=mux faststart=true ! filesink location=' + gst_quote(dest) + ' ' + video + ' ' + chain[0] + ' ' + chain[1]
        else:
            desc = 'mp4mux name=mux faststart=true ! filesink location=' + gst_quote(dest) + ' ' + video
        self._add(desc, dest)
        if selected and not settings['merge_audio_video']:
            fmt = settings['audio_format']
            encoder = 'wavenc' if fmt == 'wav' else 'lamemp3enc target=quality quality=2'
            if not has_encoder('wavenc' if fmt == 'wav' else 'lamemp3enc'):
                raise RuntimeError('Отсутствует аудиокодер: ' + fmt)
            audio_dest = directory / (base + '.' + fmt)
            chain = audio_mix_chain(selected, encoder)
            self._add(chain[0] + ' ! filesink location=' + gst_quote(audio_dest) + ' ' + chain[1], audio_dest)
        self._start()

    def pause(self):
        if self.stopping:
            return
        if self.started_at is not None:
            self.elapsed += time.monotonic() - self.started_at
            self.started_at = None
            for pipe in self.pipelines:
                pipe.set_state(Gst.State.PAUSED)
        else:
            for pipe in self.pipelines:
                pipe.set_state(Gst.State.PLAYING)
            self.started_at = time.monotonic()

    def seconds(self):
        return self.elapsed + (time.monotonic() - self.started_at if self.started_at else 0)

    def stop(self):
        if self.stopping:
            return
        self.stopping = True
        if self.started_at is None:
            for pipe in self.pipelines:
                pipe.set_state(Gst.State.PLAYING)
        for pipe in self.pipelines:
            pipe.send_event(Gst.Event.new_eos())
        GLib.timeout_add_seconds(12, self._stop_timeout)

    def _stop_timeout(self):
        if self.pending_eos:
            self.failed = True
            self.error_cb('Превышено время ожидания завершения записи')
            self._cleanup()
        return False

    def _bus_msg(self, bus, msg, pipeline):
        if msg.type == Gst.MessageType.ERROR:
            err, debug = msg.parse_error()
            self.failed = True
            self.error_cb(str(err) + ('\n' + debug if debug else ''))
            self._cleanup()
        elif msg.type == Gst.MessageType.EOS:
            self.pending_eos.discard(pipeline)
            pipeline.set_state(Gst.State.NULL)
            if not self.pending_eos:
                self._cleanup()

    def _cleanup(self):
        if not self.pipelines:
            return
        for pipe in self.pipelines:
            pipe.set_state(Gst.State.NULL)
        self.pipelines.clear()
        self.pending_eos.clear()
        self.finished_cb(self.paths if not self.failed else [])


class MainApp:
    def __init__(self):
        self.settings = load_settings()
        self.recording = None
        self.portal = None
        self.mode = 'screen'
        self.capture_kind = 'video'
        self.selected_capture = 'screen'
        self.status = 'Готово'
        self._build_window()
        self._build_launcher()
        self._build_indicator()
        self._make_actions()
        GLib.timeout_add(400, self._tick)

    def _build_window(self):
        self.window = Gtk.Window(title='GNOME Recorder')
        self.window.set_default_size(570, 600)
        self.window.set_border_width(16)
        self.window.connect('delete-event', self._on_close)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.window.add(outer)
        title = Gtk.Label()
        title.set_markup('<span size="x-large" weight="bold">GNOME Recorder</span>')
        title.set_halign(Gtk.Align.START)
        outer.pack_start(title, False, False, 0)
        self.notice = Gtk.Label(label=self.status, xalign=0)
        self.notice.set_line_wrap(True)
        outer.pack_start(self.notice, False, False, 0)
        notebook = Gtk.Notebook()
        outer.pack_start(notebook, True, True, 0)

        video_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=12)
        notebook.append_page(video_box, Gtk.Label(label='Видео'))
        self.mode_combo = Gtk.ComboBoxText()
        for key, label in [('screen', 'Экран / монитор'), ('window', 'Окно'),
                           ('area', 'Область (координаты)')]:
            self.mode_combo.append(key, label)
        self.mode_combo.set_active_id('screen')
        self._row(video_box, 'Источник изображения', self.mode_combo)
        self.cursor_check = Gtk.CheckButton(label='Показывать курсор')
        self.cursor_check.set_active(self.settings['cursor'])
        video_box.pack_start(self.cursor_check, False, False, 0)
        self.video_audio_check = Gtk.CheckButton(label='Записывать аудио вместе с видео')
        self.video_audio_check.set_active(self.settings['audio_in_video'])
        video_box.pack_start(self.video_audio_check, False, False, 0)
        info = Gtk.Label(label='Выбор монитора или окна выполняется в системном диалоге Wayland.\n'
                               'Для области задайте координаты в настройках ниже.', xalign=0)
        info.set_line_wrap(True)
        video_box.pack_start(info, False, False, 0)

        audio_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12)
        notebook.append_page(audio_box, Gtk.Label(label='Аудио'))
        audio_box.pack_start(Gtk.Label(label='Выбранные источники применяются к видео и аудиозаписи.', xalign=0), False, False, 0)
        self.sources_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(160)
        scroll.add(self.sources_box)
        audio_box.pack_start(scroll, True, True, 0)
        self.source_checks = {}
        self._reload_sources()
        refresh = Gtk.Button(label='Обновить список устройств')
        refresh.connect('clicked', lambda *_: self._reload_sources())
        audio_box.pack_start(refresh, False, False, 0)

        settings_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7, margin=12)
        notebook.append_page(settings_box, Gtk.Label(label='Настройки'))
        self.video_dir = Gtk.FileChooserButton(title='Папка для видео', action=Gtk.FileChooserAction.SELECT_FOLDER)
        self.audio_dir = Gtk.FileChooserButton(title='Папка для аудио', action=Gtk.FileChooserAction.SELECT_FOLDER)
        for field, key in ((self.video_dir, 'video_dir'), (self.audio_dir, 'audio_dir')):
            folder = Path(self.settings[key]).expanduser()
            folder.mkdir(parents=True, exist_ok=True)
            field.set_filename(str(folder))
        self._row(settings_box, 'Папка видео', self.video_dir)
        self._row(settings_box, 'Папка аудио', self.audio_dir)
        self.merge_check = Gtk.CheckButton(label='Объединять видео и аудио (в один MP4)')
        self.merge_check.set_active(self.settings['merge_audio_video'])
        settings_box.pack_start(self.merge_check, False, False, 0)
        self.audio_format = Gtk.ComboBoxText()
        for f in ('wav', 'mp3'):
            self.audio_format.append(f, f.upper())
        self.audio_format.set_active_id(self.settings['audio_format'])
        self._row(settings_box, 'Формат аудио', self.audio_format)
        settings_box.pack_start(Gtk.Label(label='Формат видео: MP4 (H.264)', xalign=0), False, False, 0)
        self.open_folder = Gtk.CheckButton(label='Открывать папку после завершения')
        self.open_folder.set_active(self.settings['open_folder'])
        settings_box.pack_start(self.open_folder, False, False, 0)

        expander = Gtk.Expander(label='Область видеозаписи — координаты и размер')
        grid = Gtk.Grid(column_spacing=8, row_spacing=6, margin=8)
        expander.add(grid)
        self.area_spins = {}
        for i, (key, caption) in enumerate([('area_x', 'X'), ('area_y', 'Y'),
                                             ('area_width', 'Ширина'), ('area_height', 'Высота')]):
            spin = Gtk.SpinButton.new_with_range(0 if 'area_' in key and key in ('area_x', 'area_y') else 2,
                                                 16000, 1)
            spin.set_value(int(self.settings[key]))
            grid.attach(Gtk.Label(label=caption, xalign=0), 0, i, 1, 1)
            grid.attach(spin, 1, i, 1, 1)
            self.area_spins[key] = spin
        settings_box.pack_start(expander, False, False, 0)
        settings_box.pack_start(Gtk.Label(label='Горячие клавиши (добавляются при установке):\n'
                                           'Ctrl+Alt+R — начать, Ctrl+Alt+P — пауза, Ctrl+Alt+S — стоп.\n'
                                           'Изменять их можно в настройках клавиатуры GNOME.',
                                           xalign=0), False, False, 0)
        save = Gtk.Button(label='Сохранить настройки')
        save.connect('clicked', self._save_click)
        settings_box.pack_start(save, False, False, 0)

        self._button_states()


    def _build_launcher(self):
        """Компактное окно записи с доступом к существующим настройкам."""
        provider = Gtk.CssProvider()
        provider.load_from_data(b"""
        #capture-panel { background: #222; }
        .capture-tile { background: #333; border: 0; border-radius: 5px; color: #aaa; box-shadow: none; }
        .capture-tile:hover { background: #444; }
        .capture-tile.selected-capture { background: #505050; }
        .capture-tile:focus, .round-button:focus, .mode-button:focus, .record-button:focus {
            outline: none; box-shadow: none; border-color: transparent;
        }
        .round-button { background: #333; border: 0; border-radius: 20px; box-shadow: none; padding: 0; margin: 0; min-width: 40px; min-height: 40px; }
        .round-button:checked { background: #555; }
        .round-button:hover { background: #444; }
        .round-button:checked:hover { background: #666; }
        .option-toggle { background: transparent; }
        .option-toggle:checked { background: #555; }
        .record-button { background: #333; border: 0; border-radius: 32px; box-shadow: none; padding: 0; margin: 0; min-width: 64px; min-height: 64px; }
        .record-button:hover { background: #444; }
        .record-button:checked { background: #d62c32; }
        .record-button:checked:hover { background: #e33b40; }
        .mode-group { background: transparent; border: 0; }
        .mode-button { background: transparent; border: 0; border-radius: 0; box-shadow: none; padding: 0; margin: 0; min-width: 40px; min-height: 40px; }
        .mode-button:first-child { border-radius: 20px 0 0 20px; }
        .mode-button:last-child { border-radius: 0 20px 20px 0; }
        .mode-button:checked { background: #555; }
        .capture-separator { background: #393939; min-height: 2px; }
        """)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.launcher = Gtk.Window(title='GNOME Recorder')
        self.launcher.set_decorated(False)
        self.launcher.set_resizable(False)
        self.launcher.set_default_size(460, 288)
        self.launcher.set_size_request(460, 288)
        self.launcher.set_keep_above(True)
        self.launcher.connect('delete-event', self._launcher_close)
        self.launcher.connect('realize', self._position_launcher)
        self.launcher.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.launcher.connect('button-press-event', self._drag_launcher)
        overlay = Gtk.Overlay()
        overlay.set_name('capture-panel')
        self.launcher.add(overlay)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.set_margin_start(25)
        content.set_margin_end(25)
        content.set_margin_top(25)
        content.set_margin_bottom(15)
        overlay.add(content)
        tiles = Gtk.Box(spacing=25)
        tiles.set_halign(Gtk.Align.CENTER)
        content.pack_start(tiles, False, False, 0)
        self.capture_tiles = {}
        for mode, text, icon in [('area', 'область', 'Area.png'),
                                 ('window', 'окно', 'Window.png'),
                                 ('screen', 'экран', 'Screen.png')]:
            btn = Gtk.Button()
            btn.set_size_request(120, 80)
            btn.get_style_context().add_class('capture-tile')
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            inner.set_halign(Gtk.Align.CENTER)
            inner.set_valign(Gtk.Align.CENTER)
            inner.pack_start(self._icon(icon, 38), False, False, 0)
            inner.pack_start(Gtk.Label(label=text), False, False, 0)
            btn.add(inner)
            btn.connect('clicked', lambda _btn, selected=mode: self._capture(selected))
            tiles.pack_start(btn, False, False, 0)
            self.capture_tiles[mode] = btn
        line = Gtk.Box()
        line.set_size_request(-1, 2)
        line.get_style_context().add_class('capture-separator')
        line.set_margin_top(25)
        line.set_margin_bottom(10)
        content.pack_start(line, False, False, 0)
        self.options_row = Gtk.Box(spacing=10)
        self.options_row.set_halign(Gtk.Align.START)
        content.pack_start(self.options_row, False, False, 0)
        self.launcher_audio = Gtk.ToggleButton()
        self.launcher_audio.set_size_request(40, 40)
        self.launcher_audio.get_style_context().add_class('round-button')
        self.launcher_audio.get_style_context().add_class('option-toggle')
        self.launcher_audio.add(self._button_icon('music.png', 40, ratio=0.6))
        self.launcher_audio.set_tooltip_text('Запись звука')
        self.launcher_audio.set_active(self.video_audio_check.get_active())
        self.launcher_audio.connect('toggled', self._launcher_option_changed, self.video_audio_check)
        self.video_audio_check.connect('toggled', self._launcher_option_changed, self.launcher_audio)
        self.options_row.pack_start(self.launcher_audio, False, False, 0)
        self.launcher_cursor = Gtk.ToggleButton()
        self.launcher_cursor.set_size_request(40, 40)
        self.launcher_cursor.get_style_context().add_class('round-button')
        self.launcher_cursor.get_style_context().add_class('option-toggle')
        self.launcher_cursor.add(self._button_icon('cursor.png', 40, ratio=0.6))
        self.launcher_cursor.set_tooltip_text('Показывать курсор')
        self.launcher_cursor.set_active(self.cursor_check.get_active())
        self.launcher_cursor.connect('toggled', self._launcher_option_changed, self.cursor_check)
        self.cursor_check.connect('toggled', self._launcher_option_changed, self.launcher_cursor)
        self.options_row.pack_start(self.launcher_cursor, False, False, 0)
        self.sources_button = Gtk.MenuButton(label='Источники звука')
        self.sources_popover = Gtk.Popover.new(self.sources_button)
        self.sources_button.set_popover(self.sources_popover)
        self.sources_button.connect('clicked', self._show_launcher_sources)
        self.options_row.pack_start(self.sources_button, False, False, 0)
        self.source_hint = Gtk.Label()
        self.options_row.pack_start(self.source_hint, False, False, 0)
        for option in (self.launcher_audio, self.launcher_cursor, self.sources_button, self.source_hint):
            option.show_all()
            option.set_no_show_all(True)
        line2 = Gtk.Box()
        line2.set_size_request(-1, 2)
        line2.get_style_context().add_class('capture-separator')
        line2.set_margin_top(10)
        line2.set_margin_bottom(15)
        content.pack_start(line2, False, False, 0)
        footer = Gtk.Overlay()
        # Match the combined width of the three capture tiles above.
        footer.set_size_request(410, 64)
        footer.set_halign(Gtk.Align.CENTER)
        content.pack_start(footer, False, False, 0)
        bottom = Gtk.Box(spacing=0)
        bottom.set_size_request(410, 64)
        bottom.set_valign(Gtk.Align.CENTER)
        footer.add(bottom)

        # GTK equivalent of flex: 1 1 auto / justify-content: space-between.
        # Groups keep their natural size; two spacers share only free space.
        mode_group = Gtk.Box(spacing=0)
        mode_group.get_style_context().add_class('mode-group')
        self.kind_buttons = {}
        first_mode = None
        for kind, icon in [('video', 'Video.png'), ('audio', 'Microphone.png'),
                           ('photo', 'Photo.png')]:
            btn = Gtk.RadioButton.new_from_widget(first_mode)
            if first_mode is None:
                first_mode = btn
            btn.set_mode(False)
            btn.set_size_request(40, 40)
            btn.get_style_context().add_class('mode-button')
            ratio = 0.6
            btn.add(self._button_icon(icon, 40, ratio=ratio))
            btn.set_valign(Gtk.Align.CENTER)
            btn.set_tooltip_text({'video': 'Видео', 'audio': 'Запись звука',
                                  'photo': 'Фото'}[kind])
            btn.connect('toggled', self._select_kind, kind)
            mode_group.pack_start(btn, False, False, 0)
            self.kind_buttons[kind] = btn

        record_group = Gtk.Box()
        self.record_button = Gtk.ToggleButton()
        self.record_button.set_size_request(64, 64)
        self.record_button.set_valign(Gtk.Align.CENTER)
        self.record_button.set_halign(Gtk.Align.CENTER)
        self.record_button.get_style_context().add_class('record-button')
        self.record_button.add(self._button_icon('Record.png', 80, ratio=0.8))
        self.record_button.set_tooltip_text('Начать запись / остановить запись')
        self.record_button.connect('clicked', self._record_clicked)
        record_group.pack_start(self.record_button, False, False, 0)

        action_group = Gtk.Box(spacing=10)
        settings_btn = Gtk.Button()
        settings_btn.set_size_request(40, 40)
        settings_btn.get_style_context().add_class('round-button')
        settings_btn.add(self._button_icon('Settings.png', 40, ratio=0.6))
        settings_btn.set_valign(Gtk.Align.CENTER)
        settings_btn.connect('clicked', lambda *_: self.show_settings())
        action_group.pack_start(settings_btn, False, False, 0)
        close = Gtk.Button()
        close.set_size_request(40, 40)
        close.get_style_context().add_class('round-button')
        close.add(self._button_icon('Close.png', 40, ratio=0.425))
        close.set_valign(Gtk.Align.CENTER)
        close.set_tooltip_text('Скрыть панель')
        close.connect('clicked', lambda *_: self.launcher.hide())
        action_group.pack_start(close, False, False, 0)

        bottom.pack_start(mode_group, False, False, 0)
        bottom.pack_start(Gtk.Box(), True, True, 0)
        bottom.pack_start(record_group, False, False, 0)
        bottom.pack_start(Gtk.Box(), True, True, 0)
        bottom.pack_start(action_group, False, False, 0)
        self.kind_buttons['video'].set_active(True)
        self._capture(self.selected_capture)
        self._launcher_states()

    @staticmethod
    def _icon(filename, size):
        path = BASE / 'icons' / filename
        if path.is_file():
            try:
                pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), size, size, True)
                return Gtk.Image.new_from_pixbuf(pix)
            except GLib.Error:
                pass
        return Gtk.Image.new_from_icon_name('image-missing', Gtk.IconSize.BUTTON)

    @classmethod
    def _button_icon(cls, filename, button_size, ratio=0.64):
        """Keep room for the radio indicator and an even visual 80% footprint."""
        # Radio buttons reserve space for their round state indicator. A 64% PNG
        # plus that indicator gives the requested 80% visual footprint.
        icon = cls._icon(filename, round(button_size * ratio))
        icon.set_halign(Gtk.Align.CENTER)
        icon.set_valign(Gtk.Align.CENTER)
        return icon

    def _position_launcher(self, *_):
        # GNOME Wayland может запрещать приложению задавать координаты окна.
        screen = self.launcher.get_screen()
        monitor = screen.get_monitor_at_window(self.launcher.get_window())
        rect = screen.get_monitor_geometry(monitor)
        width, height = self.launcher.get_size()
        self.launcher.move(rect.x + (rect.width-width)//2,
                           rect.y + rect.height-height-50)

    def _drag_launcher(self, _widget, event):
        if event.button == 1 and event.window == self.launcher.get_window():
            self.launcher.begin_move_drag(1, int(event.x_root), int(event.y_root), event.time)
            return True
        return False

    def _launcher_close(self, *_):
        self.launcher.hide()
        return True

    def _select_kind(self, button, kind):
        if button.get_active():
            self.capture_kind = kind
            if kind == 'photo':
                # One selection of photo mode permits exactly one screenshot.
                self._photo_completed = False
            self._launcher_states()

    def _launcher_option_changed(self, button, other):
        if other.get_active() != button.get_active():
            other.set_active(button.get_active())

    def _show_launcher_sources(self, *_):
        old = self.sources_popover.get_child()
        if old:
            self.sources_popover.remove(old)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin=10)
        for name, check in self.source_checks.items():
            item = Gtk.CheckButton(label=check.get_label())
            item.set_active(check.get_active())
            item.connect('toggled', self._launcher_option_changed, check)
            box.pack_start(item, False, False, 0)
        if not self.source_checks:
            box.pack_start(Gtk.Label(label='Устройства не найдены'), False, False, 0)
        self.sources_popover.add(box)
        box.show_all()

    def _capture(self, mode):
        # Плитки выбирают источник; запуск выполняет центральная кнопка.
        self.selected_capture = mode
        self.mode = mode
        for key, tile in self.capture_tiles.items():
            context = tile.get_style_context()
            if key == mode:
                context.add_class('selected-capture')
            else:
                context.remove_class('selected-capture')
        self._update_options()

    def _update_options(self):
        if not hasattr(self, 'options_row'):
            return
        video = self.capture_kind == 'video'
        audio = self.capture_kind == 'audio'
        self.launcher_audio.set_visible(video)
        self.launcher_cursor.set_visible(video)
        self.sources_button.set_visible(audio)
        self.source_hint.set_visible(not video and not audio and self.selected_capture in ('window', 'screen'))
        self.source_hint.set_text('Выбор при запуске' if video else 'Снимок всего экрана')

    def _record_clicked(self, _button):
        if self.recording or self.portal:
            self.stop()
        elif getattr(self, '_photo_pending', False):
            return
        elif self.capture_kind == 'video':
            self.start_video(self.selected_capture)
        elif self.capture_kind == 'photo' and not getattr(self, '_photo_completed', False):
            self.take_photo(self.selected_capture)
        elif self.capture_kind == 'audio':
            self.start_audio()
        self._launcher_states()

    def _set_record_button(self, active):
        if not hasattr(self, 'record_button'):
            return
        self._syncing_record = True
        try:
            self.record_button.set_active(active)
        finally:
            self._syncing_record = False

    def _launcher_states(self):
        if not hasattr(self, 'capture_tiles'):
            return
        busy = self.recording is not None or self.portal is not None or getattr(self, '_photo_pending', False)
        self._update_options()
        self.options_row.set_sensitive(not busy)
        for tile in self.capture_tiles.values():
            tile.set_sensitive(not busy and self.capture_kind != 'audio')
        for button in self.kind_buttons.values():
            button.set_sensitive(not busy)
        if hasattr(self, 'record_button'):
            recording_active = self.recording is not None and not self.recording.stopping
            pending = self.portal is not None or getattr(self, '_photo_pending', False)
            self._set_record_button(recording_active or pending)
            self.record_button.set_sensitive(
                recording_active or self.portal is not None or
                (not busy and self.capture_kind in ('video', 'photo', 'audio')))

    def show_settings(self):
        self.window.show_all()
        self.window.present()

    def take_photo(self, mode):
        """Снимок через портал GNOME (область выбирается системным диалогом)."""
        if self.recording or self.portal or getattr(self, '_photo_pending', False):
            return
        self._photo_pending = True
        self._launcher_states()
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            token = 'photo' + uuid.uuid4().hex
            sender = bus.get_unique_name()[1:].replace('.', '_')
            path = '/org/freedesktop/portal/desktop/request/' + sender + '/' + token
            sid = bus.signal_subscribe('org.freedesktop.portal.Desktop',
                'org.freedesktop.portal.Request', 'Response', path, None,
                Gio.DBusSignalFlags.NONE, self._photo_response, None)
            self._photo_request = (bus, sid)
            args = GLib.Variant('(sa{sv})', ['', {
                'handle_token': GLib.Variant('s', token),
                # A photo must be captured once without opening GNOME's
                # interactive recording/screenshot overlay.
                'interactive': GLib.Variant('b', False)}])
            bus.call('org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop',
                     'org.freedesktop.portal.Screenshot', 'Screenshot', args,
                     GLib.VariantType.new('(o)'), Gio.DBusCallFlags.NONE,
                     -1, None, self._photo_started, None)
            self._status('Выберите снимок в системном диалоге…')
        except Exception as exc:
            self._finish_photo()
            self._error(str(exc))

    def _photo_started(self, bus, response, _data):
        try:
            bus.call_finish(response)
        except Exception as exc:
            self._finish_photo()
            self._error(str(exc))

    def _photo_response(self, _bus, _sender, _path, _iface, _signal, args, _data):
        # A portal response is terminal. Unsubscribe before touching the file so
        # duplicate D-Bus notifications cannot create a sequence of screenshots.
        self._clear_photo_request()
        try:
            code, info = args.unpack()
            if code:
                self._status('Снимок отменён')
                return
            uri = info.get('uri')
            if not uri:
                raise RuntimeError('Портал не вернул файл снимка')
            directory = Path(self.settings['video_dir']).expanduser()
            directory.mkdir(parents=True, exist_ok=True)
            dest = directory / ('Снимок ' + datetime.now().strftime('%Y-%m-%d %H-%M-%S-%f') + '.png')
            Gio.File.new_for_uri(uri).copy(Gio.File.new_for_path(str(dest)),
                Gio.FileCopyFlags.NONE, None, None)
            self._status('Снимок сохранён: ' + str(dest))
        except Exception as exc:
            self._error(str(exc))
        finally:
            self._finish_photo()

    def _finish_photo(self):
        self._clear_photo_request()
        self._photo_completed = True
        self._photo_pending = False
        self._set_record_button(False)
        self._launcher_states()

    def _clear_photo_request(self):
        request = getattr(self, '_photo_request', None)
        if request:
            request[0].signal_unsubscribe(request[1])
            self._photo_request = None

    @staticmethod
    def _row(parent, text, widget):
        label = Gtk.Label(label=text, xalign=0)
        parent.pack_start(label, False, False, 0)
        parent.pack_start(widget, False, False, 0)

    def _reload_sources(self):
        for child in self.sources_box.get_children():
            self.sources_box.remove(child)
        old = self.get_sources() if self.source_checks else self.settings['audio_sources']
        self.source_checks = {}
        for name, label in audio_devices():
            cb = Gtk.CheckButton(label=label)
            cb.set_active(name in old)
            self.sources_box.pack_start(cb, False, False, 0)
            self.source_checks[name] = cb
        if not self.source_checks:
            self.sources_box.pack_start(Gtk.Label(label='Устройства не найдены. Проверьте pactl.'), False, False, 0)
        self.sources_box.show_all()

    def get_sources(self):
        return [k for k, cb in self.source_checks.items() if cb.get_active()]

    def _save(self):
        for k, v in (('cursor', self.cursor_check.get_active()),
                     ('audio_in_video', self.video_audio_check.get_active()),
                     ('merge_audio_video', self.merge_check.get_active()),
                     ('open_folder', self.open_folder.get_active())):
            self.settings[k] = v
        self.settings['audio_sources'] = self.get_sources()
        if hasattr(self, 'sound_button') and self.capture_kind == 'video':
            self._set_sound_button(self.video_audio_check.get_active())
        self.settings['audio_format'] = self.audio_format.get_active_id() or 'wav'
        self.settings['video_dir'] = self.video_dir.get_filename() or DEFAULTS['video_dir']
        self.settings['audio_dir'] = self.audio_dir.get_filename() or DEFAULTS['audio_dir']
        for k, spin in self.area_spins.items():
            self.settings[k] = spin.get_value_as_int()
        save_settings(self.settings)

    def _save_click(self, *_):
        self._save()
        self._status('Настройки сохранены')

    def _build_indicator(self):
        self.indicator = None
        if AppIndicator is not None:
            self.indicator = AppIndicator.Indicator.new(
                APP_ID, 'media-record', AppIndicator.IndicatorCategory.APPLICATION_STATUS)
            self.indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
            menu = Gtk.Menu()
            items = [
                ('Запись экрана', self.start_screen),
                ('Запись окна', self.start_window),
                ('Запись области', self.start_area),
                ('Запись аудио', self.start_audio),
                ('Пауза / продолжить', self.pause),
                ('Остановить', self.stop),
                ('Настройки / окно', self.show_window),
                ('Выход', self.quit),
            ]
            self.menu_items = {}
            for label, callback in items:
                if label in ('Пауза / продолжить', 'Настройки / окно'):
                    menu.append(Gtk.SeparatorMenuItem())
                item = Gtk.MenuItem(label=label)
                item.connect('activate', lambda _item, func=callback: func())
                menu.append(item)
                self.menu_items[label] = item
            menu.show_all()
            self.indicator.set_menu(menu)
        else:
            self.menu_items = {}

    def _make_actions(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        # Allow external commands (GNOME shortcuts) without requiring additional packages.
        self.owner_id = Gio.bus_own_name_on_connection(
            self.bus, APP_ID, Gio.BusNameOwnerFlags.NONE, None, None)
        xml = '''<node><interface name="io.github.lancy.GnomeRecorder.Control">
        <method name="Start"/><method name="Pause"/><method name="Stop"/>
        <method name="Show"/></interface></node>'''
        node = Gio.DBusNodeInfo.new_for_xml(xml)
        self.registration_id = self.bus.register_object(
            '/io/github/lancy/GnomeRecorder', node.interfaces[0], self._on_dbus_call, None, None)

    def _on_dbus_call(self, conn, sender, path, iface, method, params, invocation):
        invocation.return_value(GLib.Variant('()', ()))
        if method == 'Start':
            self.start_video()
        elif method == 'Pause':
            self.pause()
        elif method == 'Stop':
            self.stop()
        elif method == 'Show':
            self.show_window()

    def show_window(self):
        self.launcher.show_all()
        self.launcher.present()

    def _on_close(self, *_):
        self._save()
        if self.indicator:
            self.window.hide()
            return True
        if self.recording:
            self.window.hide()
            return True
        Gtk.main_quit()
        return True

    def _status(self, message):
        self.status = message
        self.notice.set_text(message)
        print(message, flush=True)

    def _button_states(self):
        active = self.recording is not None or self.portal is not None
        self._launcher_states()
        for label, item in self.menu_items.items() if hasattr(self, 'menu_items') else []:
            if label.startswith('Запись'):
                item.set_sensitive(not active)
            if label == 'Пауза / продолжить':
                item.set_sensitive(self.recording is not None and not self.recording.stopping)
            if label == 'Остановить':
                item.set_sensitive(active)

    def _tick(self):
        if self.recording:
            secs = int(self.recording.seconds())
            text = f'● Запись: {secs // 3600:02}:{(secs // 60) % 60:02}:{secs % 60:02}'
            if self.recording.started_at is None and not self.recording.stopping:
                text += ' (пауза)'
            self.notice.set_text(text)
            if self.indicator:
                self.indicator.set_icon_full('media-playback-stop' if self.recording.stopping else 'media-record', text)
        return True

    def _error(self, msg):
        self._status('Ошибка: ' + msg)
        dialog = Gtk.MessageDialog(transient_for=self.launcher, flags=0,
            message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.OK,
            text='Ошибка записи')
        dialog.format_secondary_text(str(msg))
        dialog.run()
        dialog.destroy()

    def start_screen(self):
        self.start_video('screen')

    def start_window(self):
        self.start_video('window')

    def start_area(self):
        self.start_video('area')

    def start_video(self, mode=None):
        if self.portal or self.recording:
            return
        self._save()
        mode = mode or self.mode_combo.get_active_id() or 'screen'
        self.mode = mode
        sources = self.get_sources() if self.settings['audio_in_video'] else []
        if self.settings['audio_in_video'] and not sources:
            self._error('Включена запись звука, но не выбрано ни одного устройства. Выберите устройство на вкладке «Аудио» или выключите звук.')
            return
        self._status('Выберите экран или окно в системном диалоге…')
        self.portal = PortalSession(lambda info, error: self._portal_done(info, error, sources, mode))
        self._button_states()
        try:
            self.portal.start(mode, self.settings['cursor'])
        except Exception as exc:
            self.portal.close()
            self.portal = None
            self._button_states()
            self._error(str(exc))

    def _portal_done(self, info, error, sources, mode):
        if error:
            if self.portal:
                self.portal.close()
                self.portal = None
            self._button_states()
            if error != 'Выбор отменён':
                self._error(error)
            else:
                self._status('Выбор отменён')
            return
        node, fd, size = info
        self.recording = Recording(self._finished, self._error)
        try:
            self.recording.begin_video(self.settings, sources, node, fd, mode, size)
            self._status('Запись видео запущена')
        except Exception as exc:
            self.recording._cleanup()
            self.recording = None
            self.portal.close()
            self.portal = None
            self._error(str(exc))
        self._button_states()

    def start_audio(self):
        if self.portal or self.recording:
            return
        self._save()
        sources = self.get_sources()
        self.recording = Recording(self._finished, self._error)
        try:
            self.recording.begin_audio(self.settings, sources)
            self._status('Запись аудио запущена')
        except Exception as exc:
            self.recording._cleanup()
            self.recording = None
            self._error(str(exc))
        self._button_states()

    def pause(self):
        if self.recording:
            self.recording.pause()

    def stop(self):
        if self.recording:
            self.recording.stop()
            self._status('Сохраняем файл…')
        elif self.portal:
            self.portal.close()
            self.portal = None
            self._status('Выбор отменён')
            self._button_states()

    def _finished(self, paths):
        self.recording = None
        if self.portal:
            self.portal.close()
            self.portal = None
        self._button_states()
        if self.indicator:
            self.indicator.set_icon_full('media-record', 'GNOME Recorder')
        if paths:
            self._status('Сохранено: ' + ', '.join(str(p) for p in paths))
            if self.settings['open_folder']:
                subprocess.Popen(['xdg-open', str(paths[0].parent)])

    def quit(self):
        if self.recording:
            self.stop()
            GLib.timeout_add_seconds(2, self._exit_after_stop)
        else:
            if self.portal:
                self.portal.close()
            Gtk.main_quit()

    def _exit_after_stop(self):
        if self.recording:
            return True
        Gtk.main_quit()
        return False


def send_command(action):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    try:
        bus.call_sync(APP_ID, '/io/github/lancy/GnomeRecorder',
            'io.github.lancy.GnomeRecorder.Control', action,
            None, GLib.VariantType.new('()'), Gio.DBusCallFlags.NONE, 2000, None)
        return 0
    except GLib.Error as exc:
        print('Не удалось связаться с GNOME Recorder:', exc, file=sys.stderr)
        return 1


def main():
    action = sys.argv[1].removeprefix('--').capitalize() if len(sys.argv) > 1 else None
    if action in ('Start', 'Stop', 'Pause', 'Show'):
        return send_command(action)
    app = MainApp()
    app.show_window()
    Gtk.main()
    return 0


if __name__ == '__main__':
    sys.exit(main())
