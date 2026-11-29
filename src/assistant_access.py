"""Global Windows shortcut for the assistant."""
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QElapsedTimer, QTimer
from PySide6.QtWidgets import QApplication

from windows_glass import bind, user


register_hotkey = bind(user, 'RegisterHotKey', wintypes.BOOL, wintypes.HWND, wintypes.INT, wintypes.UINT, wintypes.UINT)
unregister_hotkey = bind(user, 'UnregisterHotKey', wintypes.BOOL, wintypes.HWND, wintypes.INT)


class AssistantAccess(QAbstractNativeEventFilter):
    SHORTCUT_ID = 0x5042

    def __init__(self, open_assistant):
        super().__init__()
        self.open_assistant = open_assistant
        self.active = False
        self.registered = False
        self.hotkey_timer = QTimer(singleShot=True, interval=0)
        self.hotkey_timer.timeout.connect(self.dispatch)
        self.last_shortcut = QElapsedTimer()

    def start(self):
        if self.active:
            return
        app = QApplication.instance()
        app.installNativeEventFilter(self)
        if app.platformName() == 'windows':
            self.registered = bool(register_hotkey(None, self.SHORTCUT_ID, 0x4006, 0x20))
        self.active = True

    def stop(self):
        if not self.active:
            return
        self.active = False
        self.cancel_pending()
        self.last_shortcut.invalidate()
        app = QApplication.instance()
        app.removeNativeEventFilter(self)
        if self.registered:
            unregister_hotkey(None, self.SHORTCUT_ID)
            self.registered = False

    def cancel_pending(self):
        self.hotkey_timer.stop()

    def dispatch(self):
        recent = self.last_shortcut.isValid() and self.last_shortcut.elapsed() < 250
        if self.active and not recent:
            self.last_shortcut.start()
            self.open_assistant(shortcut=True)

    def nativeEventFilter(self, event_type, address):
        if event_type in (b'windows_generic_MSG', b'windows_dispatcher_MSG'):
            message = wintypes.MSG.from_address(int(address))
            if self.active and self.registered and message.message == 0x0312 and message.wParam == self.SHORTCUT_ID:
                if not self.hotkey_timer.isActive():
                    self.hotkey_timer.start()
                return True, 0
        return False, 0
