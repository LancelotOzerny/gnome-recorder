import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# The logic tests run without a GNOME desktop or GStreamer installation.
gi = types.ModuleType('gi')
gi.require_version = lambda *_: None
repository = types.ModuleType('gi.repository')
for name in ('Gtk', 'GLib', 'Gio', 'Gst', 'Gdk', 'GdkPixbuf', 'Pango',
             'AyatanaAppIndicator3', 'AppIndicator3'):
    setattr(repository, name, MagicMock())
gi.repository = repository
sys.modules.setdefault('gi', gi)
sys.modules.setdefault('gi.repository', repository)

import recorder
from ui.launcher import LauncherMixin
from ui import area_selector


class FakeSession:
    instances = []

    def __init__(self, done, ended):
        self.done, self.ended = done, ended
        self.closed = False
        self.instances.append(self)

    def start(self, mode, cursor, source):
        self.args = mode, cursor, source
        self.done((42, None, None), None)

    def close(self):
        self.closed = True


class PhotoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = recorder.MainApp.__new__(recorder.MainApp)
        app = self.app
        app.recording = app.portal = app._area_selector = None
        app._countdown_id = 0
        app._area_border_timer = 0
        app._area_border_active = False
        app._selected_sources = {'screen': 'HDMI-1', 'window': '23'}
        app._selected_area = (20, 30, 200, 150)
        app.settings = {'video_dir': self.temp.name, 'cursor': False}
        app.launcher = MagicMock()
        app.launcher.get_visible.return_value = True
        app._save = MagicMock()
        app._button_states = MagicMock()
        app._set_record_button = MagicMock()
        app._status = MagicMock()
        app._error = MagicMock()
        FakeSession.instances = []
        self.pipeline = MagicMock()
        self.pipeline.set_state.return_value = 'ok'
        self.gst = MagicMock()
        self.gst.parse_launch.return_value = self.pipeline
        self.gst.StateChangeReturn.FAILURE = 'failure'
        self.gst.MessageType.EOS = 'eos'
        self.gst.MessageType.ERROR = 'error'
        self.glib = MagicMock()
        self.glib.timeout_add.return_value = 1
        self.glib.timeout_add_seconds.return_value = 2
        for name, value in [('Gst', self.gst), ('GLib', self.glib),
                            ('MutterSession', FakeSession),
                            ('list_monitors', lambda: ([('HDMI-1', 'Monitor')], 'HDMI-1')),
                            ('list_windows', lambda: ([('23', 'Window')], None))]:
            patcher = patch.object(recorder, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_selected_sources_and_cursor_and_repeated_photos(self):
        for mode, source in [('screen', 'HDMI-1'), ('window', '23'),
                             ('area', (20, 30, 200, 150)), ('screen', 'HDMI-1')]:
            self.app.take_photo(mode)
            self.assertTrue(self.app._photo_pending)
            self.app._start_photo(mode, source)
            session = FakeSession.instances[-1]
            self.assertEqual(session.args, (mode, False, source))
            self.assertIn('num-buffers=1', self.gst.parse_launch.call_args.args[0])
            self.app._photo_bus_message(None, types.SimpleNamespace(type='eos'))
            self.assertFalse(self.app._photo_pending)
            self.assertTrue(session.closed)
        self.assertEqual(self.app._error.call_count, 0)
        self.assertEqual(self.app.launcher.present.call_count, 4)

    def test_unavailable_source_does_not_start_capture(self):
        self.app._selected_sources['screen'] = 'missing'
        self.app.take_photo('screen')
        self.app._error.assert_called_once()
        self.assertFalse(getattr(self.app, '_photo_pending', False))
        self.assertEqual(FakeSession.instances, [])

    def test_click_allows_repeated_photo(self):
        app = types.SimpleNamespace(_syncing_record=False, recording=None, portal=None,
                                    _area_selector=None, _countdown_id=0,
                                    _photo_pending=False, capture_kind='photo',
                                    selected_capture='screen', take_photo=MagicMock(),
                                    _launcher_states=MagicMock())
        LauncherMixin._record_clicked(app, None)
        LauncherMixin._record_clicked(app, None)
        self.assertEqual(app.take_photo.call_count, 2)

    def test_capture_error_restores_ui_and_allows_retry(self):
        self.app.take_photo('area')
        self.app._start_photo('area', self.app._selected_area)
        message = types.SimpleNamespace(type='error', parse_error=lambda: ('broken', ''))
        self.app._photo_bus_message(None, message)
        self.app._error.assert_called_once()
        self.assertFalse(self.app._photo_pending)
        self.app.take_photo('area')
        self.assertTrue(self.app._photo_pending)

    def test_window_alpha_bounds_with_padding(self):
        # A window occupies x=1..2, y=1..2 in a padded RGBA frame.
        pixels = bytearray(3 * 20)
        for y in (1, 2):
            for x in (1, 2):
                pixels[y * 20 + x * 4 + 3] = 255
        self.assertEqual(recorder.visible_alpha_bounds(bytes(pixels), 4, 3, 20), (1, 1, 2, 2))
        self.assertIsNone(recorder.visible_alpha_bounds(bytes(60), 4, 3, 20))
        # A translucent shadow must not enlarge the window bounds.
        pixels[3] = 5
        self.assertEqual(recorder.visible_alpha_bounds(bytes(pixels), 4, 3, 20), (1, 1, 2, 2))

    def test_window_is_cropped_before_completion(self):
        self.app.take_photo('window')
        self.app._start_photo('window', '23')
        with patch.object(recorder, 'crop_window_photo') as crop:
            self.app._photo_bus_message(None, types.SimpleNamespace(type='eos'))
        crop.assert_called_once_with(self.app._photo_path)
        self.assertFalse(self.app._photo_pending)

    def test_area_photo_requests_selection_first(self):
        self.app._selected_area = None
        self.app.select_area = MagicMock()
        self.app.take_photo('area')
        self.app.select_area.assert_called_once_with()
        self.assertTrue(self.app._photo_after_area)
        self.assertFalse(getattr(self.app, '_photo_pending', False))

    def test_finishing_selection_starts_pending_photo(self):
        self.app._photo_after_area = True
        self.app._area_panel_visible = True
        self.app.take_photo = MagicMock()
        self.app._area_done((20, 30, 200, 150))
        self.app.take_photo.assert_called_once_with('area')
        self.assertFalse(self.app._photo_after_area)

    def test_old_extension_falls_back_to_native_selector(self):
        class FakeError(Exception):
            pass
        selector = area_selector.AreaSelector.__new__(area_selector.AreaSelector)
        selector.finished = False
        selector.bus = MagicMock()
        selector._select_native = MagicMock()
        bus = MagicMock()
        bus.call_finish.side_effect = FakeError('UnknownMethod')
        fake_gio = MagicMock()
        fake_gio.DBusError.get_remote_error.return_value = 'org.freedesktop.DBus.Error.UnknownMethod'
        with patch.object(area_selector, 'GLib', types.SimpleNamespace(Error=FakeError)):
            with patch.object(area_selector, 'Gio', fake_gio):
                selector._response(bus, None, None)
        selector._select_native.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
