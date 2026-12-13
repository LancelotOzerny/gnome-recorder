#!/usr/bin/env python3
"""GNOME Recorder: GTK3/AppIndicator screen and audio recorder for Wayland."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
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

Gst.init(None)
from recorder_config import APP_ID, BASE, CONFIG, DEFAULTS, load_settings, save_settings, audio_devices

def gst_quote(text):
    # GStreamer launch string syntax; paths may include spaces/non-ASCII characters.
    return '"' + str(text).replace('\\', '\\\\').replace('"', '\\"') + '"'


def visible_alpha_bounds(pixels, width, height, rowstride, threshold=128):
    """Find the solid window bounds while excluding translucent shadows."""
    alpha_mask = bytes(255 if value >= threshold else 0 for value in range(256))
    left, top, right, bottom = width, height, 0, 0
    for y in range(height):
        alpha = pixels[y * rowstride + 3:y * rowstride + width * 4:4].translate(alpha_mask)
        visible = alpha.strip(b'\x00')
        if not visible:
            continue
        x = len(alpha) - len(alpha.lstrip(b'\x00'))
        left = min(left, x)
        right = max(right, x + len(visible))
        top = min(top, y)
        bottom = y + 1
    return (left, top, right - left, bottom - top) if right > left else None


def crop_window_photo(path):
    """Remove the transparent desktop surrounding a Mutter window stream."""
    image = GdkPixbuf.Pixbuf.new_from_file(str(path))
    if not image.get_has_alpha() or image.get_n_channels() != 4:
        return
    width, height = image.get_width(), image.get_height()
    bounds = visible_alpha_bounds(image.get_pixels(), width, height, image.get_rowstride())
    if bounds is None:
        bounds = visible_alpha_bounds(image.get_pixels(), width, height, image.get_rowstride(), threshold=1)
    if bounds is None:
        raise RuntimeError('Получен пустой снимок окна. Попробуйте ещё раз.')
    if bounds == (0, 0, width, height):
        return
    cropped = image.new_subpixbuf(*bounds)
    with tempfile.NamedTemporaryFile(suffix='.png', dir=path.parent, delete=False) as temp:
        temp_path = Path(temp.name)
    try:
        cropped.savev(str(temp_path), 'png', [], [])
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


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
    """Keep native audio timestamps and buffer each input before encoding."""
    if not sources:
        return None
    queue = 'queue max-size-buffers=0 max-size-bytes=0 max-size-time=3000000000'
    def input_chain(src):
        return ('pulsesrc device=' + gst_quote(src) +
                ' buffer-time=200000 latency-time=20000 ! ' + queue +
                ' ! audioconvert ! audioresample ! audio/x-raw,rate=48000,channels=2')
    if len(sources) == 1:
        return input_chain(sources[0]) + ' ! ' + encoder, ''
    head = ('audiomixer name=amix latency=200000000 ! audioconvert ! audioresample ! '
            + queue + ' ! ' + encoder)
    tails = ' '.join(input_chain(src) + ' ! amix.' for src in sources)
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
        dest = directory / ('Аудио ' + datetime.now().strftime('%Y-%m-%d %H-%M-%S-%f') + '.' + fmt)
        chain = audio_mix_chain(sources, encoder)
        self._add(chain[0] + ' ! filesink location=' + gst_quote(dest) + ' ' + chain[1], dest)
        self._start()

    def begin_video(self, settings, sources, node, fd, mode, stream_size=None):
        if not has_encoder('x264enc'):
            raise RuntimeError('Не найден x264enc. Установите gstreamer1.0-plugins-ugly')
        directory = Path(settings['video_dir']).expanduser()
        directory.mkdir(parents=True, exist_ok=True)
        base = 'Видео ' + datetime.now().strftime('%Y-%m-%d %H-%M-%S-%f')
        dest = directory / (base + '.mp4')
        video = ('pipewiresrc ' + (('fd=' + str(fd) + ' ') if fd is not None else '') + 'path=' + str(node) +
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
        if msg.type == Gst.MessageType.WARNING:
            warning, debug = msg.parse_warning()
            print('GStreamer warning:', warning, debug or '', flush=True)
        elif msg.type == Gst.MessageType.ERROR:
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


from ui.settings_window import SettingsWindowMixin
from ui.launcher import LauncherMixin
from mutter_capture import MutterSession
from ui.area_selector import AreaSelector
from ui.capture_sources import list_monitors, list_windows
from ui.indicator import IndicatorMixin
from ui.feedback import FeedbackMixin


class MainApp(SettingsWindowMixin, LauncherMixin, IndicatorMixin, FeedbackMixin):
    def __init__(self):
        self.settings = load_settings()
        self.recording = None
        self.portal = None
        self._area_selector = None
        self._selected_area = None
        self._area_border_timer = 0
        self._area_border_active = False
        self._countdown_id = 0
        self._countdown_dialog = None
        self.mode = 'screen'
        self.capture_kind = 'video'
        self.selected_capture = 'screen'
        self.status = 'Готово'
        self._build_window()
        self._build_launcher()
        self._build_indicator()
        self._make_actions()
        GLib.timeout_add(400, self._tick)

    def take_photo(self, mode):
        """Capture one frame from the same selected source used by video."""
        if (self.recording or self.portal or self._area_selector or self._countdown_id
                or getattr(self, '_photo_pending', False)):
            return
        if mode == 'area' and self._selected_area is None:
            self._photo_after_area = True
            self.select_area()
            return
        self._save()
        source = self._capture_source(mode)
        if source is None:
            return
        self._photo_pending = True
        self._photo_mode = mode
        self._photo_pipeline = None
        self._photo_bus_handler = None
        self._photo_timeout = 0
        self._photo_was_visible = self.launcher.get_visible()
        self.launcher.hide()
        self._button_states()
        self._status('Подготовка снимка…')
        self._photo_delay = GLib.timeout_add(300, self._start_photo, mode, source)

    def _start_photo(self, mode, source):
        self._photo_delay = 0
        if not self._photo_pending:
            return False
        direct = source != 'portal'
        session = None
        def ready(info, error):
            if self._photo_pending and self.portal is session:
                self._photo_stream_ready(info, error)
        try:
            session = MutterSession(ready, self._photo_session_ended) if direct else PortalSession(ready)
            self.portal = session
            if direct:
                session.start(mode, self.settings['cursor'], source)
            else:
                session.start(mode, self.settings['cursor'])
        except Exception as exc:
            self._finish_photo(str(exc))
        return False

    def _photo_session_ended(self):
        if self._photo_pending:
            self._finish_photo('Сеанс захвата снимка закрыт')

    def _photo_stream_ready(self, info, error):
        if error:
            self._finish_photo(error if error != 'Выбор отменён' else None,
                               cancelled=error == 'Выбор отменён')
            return
        try:
            node, fd, _size = info
            directory = Path(self.settings['video_dir']).expanduser()
            directory.mkdir(parents=True, exist_ok=True)
            self._photo_path = directory / ('Снимок ' + datetime.now().strftime('%Y-%m-%d %H-%M-%S-%f') + '.png')
            desc = ('pipewiresrc ' + (('fd=' + str(fd) + ' ') if fd is not None else '')
                    + 'path=' + str(node) + ' num-buffers=1 do-timestamp=true ! '
                    + 'videoconvert ! pngenc ! filesink location=' + gst_quote(self._photo_path))
            self._photo_pipeline = Gst.parse_launch(desc)
            bus = self._photo_pipeline.get_bus()
            bus.add_signal_watch()
            self._photo_bus_handler = bus.connect('message', self._photo_bus_message)
            self._photo_timeout = GLib.timeout_add_seconds(15, self._photo_timed_out)
            if self._photo_pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                raise RuntimeError('Не удалось запустить получение снимка')
        except Exception as exc:
            self._finish_photo(str(exc))

    def _photo_bus_message(self, _bus, message):
        if not self._photo_pending:
            return
        if message.type == Gst.MessageType.ERROR:
            error, debug = message.parse_error()
            self._finish_photo(str(error) + ('\n' + debug if debug else ''))
        elif message.type == Gst.MessageType.EOS:
            try:
                if self._photo_mode == 'window':
                    crop_window_photo(self._photo_path)
                self._finish_photo()
            except Exception as exc:
                self._finish_photo(str(exc))

    def _photo_timed_out(self):
        self._photo_timeout = 0
        self._finish_photo('Превышено время ожидания снимка')
        return False

    def _finish_photo(self, error=None, cancelled=False):
        if not self._photo_pending:
            return
        self._photo_pending = False
        if getattr(self, '_photo_delay', 0):
            GLib.source_remove(self._photo_delay)
            self._photo_delay = 0
        if self._photo_timeout:
            GLib.source_remove(self._photo_timeout)
            self._photo_timeout = 0
        pipeline, self._photo_pipeline = self._photo_pipeline, None
        if pipeline:
            bus = pipeline.get_bus()
            if self._photo_bus_handler is not None:
                bus.disconnect(self._photo_bus_handler)
            bus.remove_signal_watch()
            pipeline.set_state(Gst.State.NULL)
        self._close_capture()
        if self._photo_was_visible:
            self.launcher.show()
            self.launcher.present()
        self._set_record_button(False)
        self._button_states()
        if error:
            self._error(error)
        elif cancelled:
            self._status('Снимок отменён')
        else:
            self._status('Снимок сохранён: ' + str(self._photo_path))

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

    def start_screen(self):
        self.start_video('screen')

    def start_window(self):
        self.start_video('window')

    def start_area(self):
        self.start_video('area')

    def start_video(self, mode=None):
        if self.portal or self.recording or self._area_selector or self._countdown_id or getattr(self, '_photo_pending', False):
            return
        self._save()
        mode = mode or self.selected_capture or 'screen'
        self.mode = mode
        sources = self.get_sources() if self.settings['audio_in_video'] else []
        if self.settings['audio_in_video'] and not sources:
            self._error('Включена запись звука, но не выбрано ни одного устройства. Выберите устройство на вкладке «Аудио» или выключите звук.')
            return
        source = self._capture_source(mode)
        if source is not None:
            self._schedule_video(mode, source, sources)

    def _capture_source(self, mode):
        source = getattr(self, '_selected_sources', {}).get(mode)
        if mode == 'screen':
            entries, default = list_monitors()
            if source is None:
                source = default
            if source not in dict(entries):
                self._error('Выбранный экран недоступен. Выберите экран снова.')
                return
        elif mode == 'window':
            if source in (None, 'none'):
                self._error('Выберите окно на панели записи.')
                return
            if source.startswith('legacy:'):
                self._error('Список окон получен от старой версии расширения. Выйдите из сеанса GNOME и войдите снова для прямой записи.')
                return
            if source != 'portal':
                entries, error = list_windows()
                if error or source not in dict(entries):
                    self._error('Выбранное окно недоступно. Выберите окно снова.')
                    return
        if mode == 'area':
            source = self._selected_area
            if source is None:
                self._error('Сначала выделите область на панели записи.')
                return
        return source

    def select_area(self):
        if (self.portal or self.recording or self._area_selector or self._countdown_id
                or getattr(self, '_photo_pending', False)):
            return
        self._area_panel_visible = self.launcher.get_visible()
        self.launcher.hide()
        try:
            self._area_selector = AreaSelector(self.launcher, self._area_done, self._error)
            self._button_states()
        except Exception as exc:
            self._photo_after_area = False
            if self._area_panel_visible:
                self.launcher.show()
            self._error(str(exc))

    def _area_done(self, rect):
        self._area_selector = None
        take_photo = getattr(self, '_photo_after_area', False)
        self._photo_after_area = False
        if rect is not None:
            self._selected_area = rect
            self._status(f'Область: {rect[2]}×{rect[3]}')
        else:
            self._status('Выбор области отменён')
        self._button_states()
        if self._area_panel_visible:
            self.launcher.show()
            self.launcher.present()
        if take_photo and rect is not None:
            self.take_photo('area')

    def _schedule_video(self, mode, source, sources):
        seconds = self.settings['countdown']
        if seconds not in (3, 5):
            if mode != 'area':
                self._start_video_capture(mode, source, sources)
                return
            self._countdown_id = GLib.timeout_add(200, self._countdown_ready, mode, source, sources)
        else:
            self._countdown_remaining = seconds
            dialog = Gtk.Window(title='Начало записи')
            dialog.set_decorated(False)
            dialog.set_keep_above(True)
            dialog.set_default_size(180, 100)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=12)
            dialog.add(box)
            self._countdown_label = Gtk.Label()
            box.pack_start(self._countdown_label, True, True, 0)
            cancel = Gtk.Button(label='Отмена')
            cancel.connect('clicked', lambda *_: self.stop())
            box.pack_start(cancel, False, False, 0)
            dialog.connect('delete-event', self._countdown_close)
            self._countdown_dialog = dialog
            self._countdown_label.set_markup(f'<span size="xx-large">{seconds}</span>')
            self._countdown_id = GLib.timeout_add_seconds(1, self._countdown_tick, mode, source, sources)
            dialog.show_all()
            self._status(f'Запись через {seconds} сек.')
        self._button_states()

    def _countdown_close(self, *_):
        self.stop()
        return True

    def _countdown_tick(self, mode, source, sources):
        self._countdown_remaining -= 1
        if self._countdown_remaining > 0:
            self._countdown_label.set_markup(f'<span size="xx-large">{self._countdown_remaining}</span>')
            return True
        self._destroy_countdown()
        self._countdown_id = GLib.timeout_add(200, self._countdown_ready, mode, source, sources)
        return False

    def _destroy_countdown(self):
        dialog, self._countdown_dialog = self._countdown_dialog, None
        if dialog:
            dialog.destroy()

    def _countdown_ready(self, mode, source, sources):
        self._countdown_id = 0
        self._start_video_capture(mode, source, sources)
        return False

    def _start_video_capture(self, mode, source, sources):
        direct = mode in ('screen', 'window', 'area') and source != 'portal'
        def callback(info, error):
            if self.portal is session:
                self._portal_done(info, error, sources, 'screen' if mode == 'area' else mode)
        self._status('Подключение к выбранному источнику…' if direct else
                     'Выберите источник в системном диалоге…')
        session = None
        try:
            session = MutterSession(callback, self.stop) if direct else PortalSession(callback)
            self.portal = session
            self._button_states()
            if self.portal is not session:
                return
            if direct:
                session.start(mode, self.settings['cursor'], source)
            else:
                session.start(mode, self.settings['cursor'])
        except Exception as exc:
            if self.portal:
                self.portal.close()
            self.portal = None
            self._button_states()
            self._error(str(exc))

    def _portal_done(self, info, error, sources, mode):
        if error:
            self._close_capture()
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
            if self.mode == 'area' and self._selected_area:
                self._start_area_border()
        except Exception as exc:
            recording = self.recording
            if recording:
                recording.failed = True
                recording._cleanup()
            self.recording = None
            self._close_capture()
            self._error(str(exc))
        self._button_states()

    def start_audio(self):
        if (self.portal or self.recording or self._area_selector or self._countdown_id
                or getattr(self, '_photo_pending', False)):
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
        if getattr(self, '_photo_pending', False):
            self._finish_photo(cancelled=True)
        elif self._area_selector:
            self._area_selector.finish(None)
        elif self._countdown_id:
            GLib.source_remove(self._countdown_id)
            self._countdown_id = 0
            self._destroy_countdown()
            self._status('Запись отменена')
            self._button_states()
        elif self.recording:
            self.recording.stop()
            self._status('Сохраняем файл…')
        elif self.portal:
            self._close_capture()
            self._status('Выбор отменён')
            self._button_states()

    def _area_border_call(self, method, params=None):
        try:
            self.bus.call_sync('org.gnome.Shell', '/io/github/lancy/GnomeRecorder/Sources',
                'io.github.lancy.GnomeRecorder.Sources', method, params,
                None, Gio.DBusCallFlags.NONE, 500, None)
            return True
        except GLib.Error as exc:
            print('Area border:', exc, flush=True)
            return False

    def _start_area_border(self):
        if self._area_border_timer:
            return
        self._area_border_active = self._area_border_call(
            'ShowAreaBorder', GLib.Variant('(iiii)', self._selected_area))
        if self._area_border_active:
            self._area_border_timer = GLib.timeout_add_seconds(1, self._refresh_area_border)

    def _refresh_area_border(self):
        if not self.recording or not self._area_border_call(
                'ShowAreaBorder', GLib.Variant('(iiii)', self._selected_area)):
            self._area_border_timer = 0
            return False
        return True

    def _hide_area_border(self):
        if self._area_border_timer:
            GLib.source_remove(self._area_border_timer)
            self._area_border_timer = 0
        if self._area_border_active:
            self._area_border_call('HideAreaBorder')
            self._area_border_active = False

    def _close_capture(self):
        self._hide_area_border()
        session, self.portal = self.portal, None
        if session:
            session.close()

    def _finished(self, paths):
        self.recording = None
        self._close_capture()
        self._button_states()
        if self.indicator:
            self.indicator.set_icon_full('media-record', 'GNOME Recorder')
        if paths:
            self._status('Сохранено: ' + ', '.join(str(p) for p in paths))
            if self.settings['open_folder']:
                subprocess.Popen(['xdg-open', str(paths[0].parent)])

    def quit(self):
        if getattr(self, '_photo_pending', False):
            self._finish_photo(cancelled=True)
        if self._area_selector or self._countdown_id:
            self.stop()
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
