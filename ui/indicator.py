"""IndicatorMixin: GTK interface methods for the application controller."""
import gi
from gi.repository import Gtk
from recorder_config import APP_ID
try:
    gi.require_version('AyatanaAppIndicator3', '0.1')
    from gi.repository import AyatanaAppIndicator3 as AppIndicator
except (ImportError, ValueError):
    try:
        gi.require_version('AppIndicator3', '0.1')
        from gi.repository import AppIndicator3 as AppIndicator
    except (ImportError, ValueError):
        AppIndicator = None



class IndicatorMixin:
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

