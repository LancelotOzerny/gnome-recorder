"""LauncherMixin: GTK interface methods for the application controller."""
from gi.repository import Gtk, Gdk, GdkPixbuf, GLib, Pango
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
        self.launcher_audio.set_active(self.settings['audio_in_video'])
        self.options_row.pack_start(self.launcher_audio, False, False, 0)
        self.launcher_cursor = Gtk.ToggleButton()
        self.launcher_cursor.set_size_request(40, 40)
        self.launcher_cursor.get_style_context().add_class('round-button')
        self.launcher_cursor.get_style_context().add_class('option-toggle')
        self.launcher_cursor.add(self._button_icon('cursor.png', 40, ratio=0.6))
        self.launcher_cursor.set_tooltip_text('Показывать курсор')
        self.launcher_cursor.set_active(self.settings['cursor'])
        self.options_row.pack_start(self.launcher_cursor, False, False, 0)
        self.sources_button = Gtk.MenuButton()
        self.sources_button.set_size_request(200, -1)
        self.audio_source_label = Gtk.Label(label='Источники звука')
        self.audio_source_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.audio_source_label.set_max_width_chars(28)
        audio_attrs = Pango.AttrList()
        audio_attrs.insert(Pango.attr_scale_new(0.85))
        self.audio_source_label.set_attributes(audio_attrs)
        audio_content = Gtk.Box(spacing=6)
        audio_content.pack_start(self.audio_source_label, True, True, 0)
        audio_content.pack_end(Gtk.Image.new_from_icon_name('pan-down-symbolic', Gtk.IconSize.MENU), False, False, 0)
        self.sources_button.add(audio_content)
        self.sources_popover = Gtk.Popover.new(self.sources_button)
        self.sources_button.set_popover(self.sources_popover)
        self.sources_popover.set_position(Gtk.PositionType.BOTTOM)
        self.sources_popover.connect('show', self._show_launcher_sources)
        self.options_row.pack_end(self.sources_button, False, False, 0)
        self.source_hint = Gtk.Label()
        self.options_row.pack_start(self.source_hint, False, False, 0)
        self.video_source = Gtk.MenuButton()
        self.video_source.set_size_request(200, -1)
        self.video_source_label = Gtk.Label()
        self.video_source_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.video_source_label.set_max_width_chars(28)
        attrs = Pango.AttrList()
        attrs.insert(Pango.attr_scale_new(0.85))
        self.video_source_label.set_attributes(attrs)
        source_content = Gtk.Box(spacing=6)
        source_content.pack_start(self.video_source_label, True, True, 0)
        source_content.pack_end(Gtk.Image.new_from_icon_name('pan-down-symbolic', Gtk.IconSize.MENU), False, False, 0)
        self.video_source.add(source_content)
        self.video_source_popover = Gtk.Popover.new(self.video_source)
        self.video_source_popover.set_position(Gtk.PositionType.BOTTOM)
        self.video_source.set_popover(self.video_source_popover)
        self.video_source_popover.connect('show', self._source_popup)
        self.options_row.pack_end(self.video_source, False, False, 0)
        self.window_source_button = Gtk.Button(label='Выбрать окно…')
        self.window_source_button.set_size_request(200, -1)
        self.window_source_button.connect('clicked', self._choose_window)
        self.options_row.pack_end(self.window_source_button, False, False, 0)
        self._source_mode = None
        self._selected_sources = {}
        for option in (self.launcher_audio, self.launcher_cursor, self.sources_button, self.source_hint, self.video_source, self.window_source_button):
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
        close.connect('clicked', self._launcher_close)
        action_group.pack_start(close, False, False, 0)

        bottom.pack_start(mode_group, False, False, 0)
        bottom.pack_start(Gtk.Box(), True, True, 0)
        bottom.pack_start(record_group, False, False, 0)
        bottom.pack_start(Gtk.Box(), True, True, 0)
        bottom.pack_start(action_group, False, False, 0)
        self.kind_buttons['video'].set_active(True)
        self._capture(self.selected_capture, interactive=False)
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
        self.video_source_popover.popdown()
        self.sources_popover.popdown()
        self.launcher.hide()
        return True

    def _select_kind(self, button, kind):
        if button.get_active():
            self.capture_kind = kind
            if kind == 'photo':
                # One selection of photo mode permits exactly one screenshot.
                self._photo_completed = False
            self._launcher_states()
            if kind == 'video' and self.launcher.get_visible():
                self._open_capture_selector()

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
            item.connect('toggled', lambda *_: self._update_audio_label())
            box.pack_start(item, False, False, 0)
        if not self.source_checks:
            box.pack_start(Gtk.Label(label='Устройства не найдены'), False, False, 0)
        self.sources_popover.add(box)
        box.show_all()

    def _update_audio_label(self):
        count = len(self.get_sources())
        self.audio_source_label.set_text(f'Источники звука: {count}' if count else 'Источники звука: нет')

    def _capture(self, mode, interactive=True):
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
        if interactive and self.capture_kind == 'video':
            self._open_capture_selector()

    def _open_capture_selector(self):
        if self.selected_capture == 'area':
            self.select_area()
        elif self.selected_capture == 'window':
            self._choose_window()

    def _update_options(self):
        if not hasattr(self, 'options_row'):
            return
        video = self.capture_kind == 'video'
        audio = self.capture_kind == 'audio'
        self.launcher_audio.set_visible(video)
        self.launcher_cursor.set_visible(video)
        self.sources_button.set_visible(audio)
        if audio:
            self._update_audio_label()
        self.source_hint.set_visible(not video and not audio and self.selected_capture in ('window', 'screen'))
        self.source_hint.set_text('Выбор при запуске' if video else 'Снимок всего экрана')
        area = video and self.selected_capture == 'area'
        self.source_hint.set_visible(area or (not video and not audio and self.selected_capture in ('window', 'screen')))
        if area:
            rect = self._selected_area
            self.source_hint.set_text(f'{rect[2]}×{rect[3]}' if rect else 'Область не выбрана')
        self.window_source_button.set_visible(video and self.selected_capture == 'window')
        visible = video and self.selected_capture == 'screen'
        self.video_source.set_visible(visible)
        if visible and self._source_mode != self.selected_capture:
            self._refresh_video_sources()

    def _choose_window(self, *_):
        if self.recording or self.portal or self._area_selector or self._countdown_id:
            return
        windows, error = list_windows()
        dialog = Gtk.Dialog(title='Выбор окна', transient_for=self.launcher,
                            flags=Gtk.DialogFlags.MODAL)
        dialog.set_default_size(460, 340)
        dialog.add_button('Отмена', Gtk.ResponseType.CANCEL)
        choose = dialog.add_button('Выбрать', Gtk.ResponseType.OK)
        choose.set_sensitive(False)
        box = dialog.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)
        if error:
            hint = Gtk.Label(label='Не удалось получить список окон.')
            hint.set_tooltip_text(error)
            box.pack_start(hint, False, False, 0)
        entries = windows if not error else [('portal', 'Выбрать в диалоге GNOME')]
        model = Gtk.ListStore(str, str)
        for key, title in entries:
            model.append([key, title])
        tree = Gtk.TreeView(model=model)
        tree.set_headers_visible(False)
        renderer = Gtk.CellRendererText()
        renderer.set_property('ellipsize', Pango.EllipsizeMode.END)
        tree.append_column(Gtk.TreeViewColumn('Окно', renderer, text=1))
        selection = tree.get_selection()
        selection.connect('changed', lambda sel: choose.set_sensitive(sel.get_selected()[1] is not None))
        tree.connect('row-activated', lambda *_: dialog.response(Gtk.ResponseType.OK))
        scroll = Gtk.ScrolledWindow()
        scroll.add(tree)
        box.pack_start(scroll, True, True, 0)
        for row in model:
            if row[0] == self._selected_sources.get('window'):
                selection.select_path(row.path)
                break
        dialog.show_all()
        response = dialog.run()
        if response == Gtk.ResponseType.OK:
            selected_model, iterator = selection.get_selected()
            if iterator is not None:
                key, title = selected_model[iterator][:2]
                self._selected_sources['window'] = key
                self.window_source_button.set_label(title if len(title) <= 27 else title[:24] + '…')
                self.window_source_button.set_tooltip_text(title)
        dialog.destroy()

    def _source_changed(self, _button, mode, key, label):
        self._selected_sources[mode] = key
        self.video_source_label.set_text(label)
        self.video_source_popover.popdown()

    def _source_popup(self, *_):
        self._refresh_video_sources()

    def _refresh_video_sources(self):
        mode = self.selected_capture
        if mode not in ('screen', 'window'):
            return
        self._source_mode = mode
        error = None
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
        selected = self._selected_sources.get(mode)
        labels = dict(entries)
        if selected not in labels:
            selected = default
        self._selected_sources[mode] = selected
        self.video_source_label.set_text(labels[selected])
        self.video_source.set_tooltip_text(error or 'Источник видеозаписи')
        old = self.video_source_popover.get_child()
        if old:
            self.video_source_popover.remove(old)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin=6)
        for key, label in entries:
            button = Gtk.ModelButton(text=label)
            button.connect('clicked', self._source_changed, mode, key, label)
            box.pack_start(button, False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_max_content_height(220)
        scroll.add(box)
        self.video_source_popover.add(scroll)
        scroll.show_all()

    def _record_clicked(self, _button):
        if getattr(self, '_syncing_record', False):
            return
        if self.recording or self.portal or self._area_selector or self._countdown_id:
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
        busy = self.recording is not None or self.portal is not None or bool(self._area_selector or self._countdown_id) or getattr(self, '_photo_pending', False)
        self._update_options()
        self.options_row.set_sensitive(not busy)
        for tile in self.capture_tiles.values():
            tile.set_sensitive(not busy and self.capture_kind != 'audio')
        for button in self.kind_buttons.values():
            button.set_sensitive(not busy)
        if hasattr(self, 'record_button'):
            recording_active = self.recording is not None and not self.recording.stopping
            pending = self.portal is not None or bool(self._area_selector or self._countdown_id) or getattr(self, '_photo_pending', False)
            self._set_record_button(recording_active or pending)
            self.record_button.set_sensitive(
                recording_active or self.portal is not None or bool(self._area_selector or self._countdown_id) or
                (not busy and self.capture_kind in ('video', 'photo', 'audio')))

    def show_window(self):
        self.launcher.show_all()
        if self.capture_kind == 'video' and self.selected_capture == 'screen':
            self._refresh_video_sources()
        self.launcher.present()

