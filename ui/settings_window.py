"""SettingsWindowMixin: GTK interface methods for the application controller."""
from pathlib import Path
from gi.repository import Gtk
from recorder_config import DEFAULTS, audio_devices, save_settings


class SettingsWindowMixin:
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


    def show_settings(self):
        self.window.show_all()
        self.window.present()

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

