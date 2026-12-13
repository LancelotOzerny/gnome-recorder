"""FeedbackMixin: GTK interface methods for the application controller."""
from gi.repository import Gtk


class FeedbackMixin:
    def _status(self, message):
        self.status = message
        self.notice.set_text(message)
        print(message, flush=True)

    def _button_states(self):
        active = (self.recording is not None or self.portal is not None
                  or bool(self._area_selector or self._countdown_id)
                  or getattr(self, '_photo_pending', False))
        self._launcher_states()
        for label, item in self.menu_items.items() if hasattr(self, 'menu_items') else []:
            if label.startswith('Запись'):
                item.set_sensitive(not active)
            if label == 'Пауза / продолжить':
                item.set_sensitive(self.recording is not None and not self.recording.stopping)
            if label == 'Остановить':
                item.set_sensitive(active and not getattr(self, '_photo_pending', False))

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
        dialog = Gtk.MessageDialog(transient_for=self.launcher if self.launcher.get_visible() else None, flags=0,
            message_type=Gtk.MessageType.ERROR, buttons=Gtk.ButtonsType.OK,
            text='Ошибка записи')
        dialog.format_secondary_text(str(msg))
        dialog.run()
        dialog.destroy()

