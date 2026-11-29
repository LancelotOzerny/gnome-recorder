"""LauncherMixin: GTK interface methods for the application controller."""
from gi.repository import Gtk, Gdk, GdkPixbuf, GLib
from recorder_config import BASE
from ui.capture_sources import list_monitors, list_windows


class LauncherMixin:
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
        self.options_row.set_halign(Gtk.Align.FILL)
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
        self.video_source = Gtk.ComboBoxText()
        self.video_source.set_size_request(200, -1)
        self.video_source.set_tooltip_text('Предварительный выбор. Источник записи пока подтверждается в диалоге GNOME.')
        renderer = self.video_source.get_cells()[0]
        renderer.set_property('ellipsize', 3)
        renderer.set_property('scale', 0.85)
        renderer.set_property('max-width-chars', 28)
        self.video_source.connect('notify::popup-shown', self._source_popup)
        self.options_row.pack_end(self.video_source, False, False, 0)
        self._source_mode = None
        self._selected_sources = {}
        self._refreshing_sources = False
        self.video_source.connect('changed', self._source_changed)
        for option in (self.launcher_audio, self.launcher_cursor, self.sources_button, self.source_hint, self.video_source):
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
        visible = video and self.selected_capture in ('screen', 'window')
        self.video_source.set_visible(visible)
        if visible and self._source_mode != self.selected_capture:
            self._refresh_video_sources()

    def _source_changed(self, combo):
        if not self._refreshing_sources and self._source_mode:
            self._selected_sources[self._source_mode] = combo.get_active_id()

    def _source_popup(self, combo, _param):
        if combo.get_property('popup-shown'):
            self._refresh_video_sources()

    def _refresh_video_sources(self):
        mode = self.selected_capture
        if mode not in ('screen', 'window'):
            return
        self._source_mode = mode
        self._refreshing_sources = True
        try:
            combo = self.video_source
            combo.remove_all()
            if mode == 'screen':
                entries, default = list_monitors()
                if not entries:
                    entries, default = [('none', 'Экраны не найдены')], 'none'
            else:
                windows, error = list_windows()
                entries = [('none', 'Нет')] + windows
                default = 'none'
                if error:
                    entries.append(('portal', 'Выбрать в диалоге GNOME'))
                    combo.set_tooltip_text('Для списка окон включите расширение GNOME Recorder Sources и войдите в сеанс повторно.')
            if mode == 'screen' or not error:
                combo.set_tooltip_text('Предварительный выбор. Источник записи пока подтверждается в диалоге GNOME.')
            for key, label in entries:
                combo.append(key, label)
            selected = self._selected_sources.get(mode)
            combo.set_active_id(selected if selected in dict(entries) else default)
            self._selected_sources[mode] = combo.get_active_id()
        finally:
            self._refreshing_sources = False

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

    def show_window(self):
        self.launcher.show_all()
        if self.capture_kind == 'video' and self.selected_capture in ('screen', 'window'):
            self._refresh_video_sources()
        self.launcher.present()

