"""Global Windows shortcuts for the assistant."""
import ctypes
from ctypes import wintypes
from threading import Event, Thread

from PySide6.QtCore import QAbstractNativeEventFilter, QElapsedTimer, QTimer
from PySide6.QtGui import QCursor, QWindow
from PySide6.QtWidgets import QApplication

from windows_glass import bind, mouse_hook_proc, next_mouse_hook, post_message, run_mouse_hook, user


register_hotkey = bind(user, 'RegisterHotKey', wintypes.BOOL, wintypes.HWND, wintypes.INT, wintypes.UINT, wintypes.UINT)
unregister_hotkey = bind(user, 'UnregisterHotKey', wintypes.BOOL, wintypes.HWND, wintypes.INT)
key_state = bind(user, 'GetAsyncKeyState', wintypes.SHORT, wintypes.INT)
XBUTTON_DOWN, XBUTTON_UP = 0x020B, 0x020C


class MouseEvent(ctypes.Structure):
    _fields_ = [('point', wintypes.POINT), ('mouse_data', wintypes.DWORD)]


class RawInputDevice(ctypes.Structure):
    _fields_ = [('handle', wintypes.HANDLE), ('kind', wintypes.DWORD)]


class RawInputInfo(ctypes.Structure):
    # Read the mouse fields of the union. The keyboard member takes six DWORDs.
    _fields_ = [('size', wintypes.DWORD), ('kind', wintypes.DWORD), ('mouse_id', wintypes.DWORD),
                ('buttons', wintypes.DWORD), ('remaining', wintypes.DWORD * 4)]


raw_devices = bind(user, 'GetRawInputDeviceList', wintypes.UINT,
                   ctypes.POINTER(RawInputDevice), ctypes.POINTER(wintypes.UINT), wintypes.UINT)
raw_info = bind(user, 'GetRawInputDeviceInfoW', wintypes.UINT,
                wintypes.HANDLE, wintypes.UINT, ctypes.POINTER(RawInputInfo), ctypes.POINTER(wintypes.UINT))


def has_auxiliary_buttons():
    count = wintypes.UINT()
    size = ctypes.sizeof(RawInputDevice)
    if raw_devices(None, ctypes.byref(count), size) != 0 or not count.value:
        return False
    devices = (RawInputDevice * count.value)()
    found = raw_devices(devices, ctypes.byref(count), size)
    if found > len(devices):
        return False
    for device in devices[:found]:
        if device.kind == 0:  # RIM_TYPEMOUSE
            info = RawInputInfo(size=ctypes.sizeof(RawInputInfo))
            length = wintypes.UINT(info.size)
            if raw_info(device.handle, 0x2000000B, ctypes.byref(info), ctypes.byref(length)) == info.size:
                if info.buttons > 3:
                    return True
    return False


def pressed_modifier():
    control, shift = (bool(key_state(key) & 0x8000) for key in (0x11, 0x10))
    if control == shift:
        return None
    if any(key_state(key) & 0x8000 for key in (0x12, 0x5B, 0x5C)):  # Alt and Windows keys
        return None
    return 'ctrl' if control else 'shift'


class AssistantMouse:
    MESSAGE = 0x8352
    STATUS = 0x8353

    def __init__(self, generation=0):
        self.state = (generation, ('off', 'off'))
        self.cancelled = Event()
        self.thread = None

    @property
    def bindings(self):
        return self.state[1]

    def configure(self, back, forward):
        self.state = (self.state[0] + 1, (back, forward))

    def start(self, hwnd):
        if self.thread is None or not self.thread.is_alive():
            self.thread = Thread(target=self.run, args=(hwnd,), name='Atajos-Ciceron', daemon=True)
            self.thread.start()

    def stop(self):
        self.cancelled.set()
        if self.thread is not None:
            self.thread.join(timeout=.1)

    def accept(self, message, button, held, dispatch):
        if message == XBUTTON_UP:
            if button in held:
                held.remove(button)
                return True
            return False
        if button in held:
            return True
        generation, bindings = self.state
        if button not in (1, 2) or bindings[button - 1] == 'off':
            return False
        if bindings[button - 1] == pressed_modifier() and dispatch(button, generation):
            held.add(button)
            return True
        return False

    def run(self, hwnd):
        held = set()

        def dispatch(button, generation):
            return post_message(hwnd, self.MESSAGE, button, generation)

        def needed():
            # Keep both halves of a consumed click together if the user
            # releases the modifier before releasing the side button.
            return bool(held) or pressed_modifier() in self.bindings

        @mouse_hook_proc
        def notify(code, message, data):
            if code == 0 and message in (XBUTTON_DOWN, XBUTTON_UP) and not self.cancelled.is_set():
                button = MouseEvent.from_address(data).mouse_data >> 16
                if self.accept(message, button, held, dispatch):
                    return 1
            return next_mouse_hook(None, code, message, data)

        run_mouse_hook(self.cancelled, notify, needed,
                       lambda ready: post_message(hwnd, self.STATUS, int(ready), id(self)))


class AssistantAccess(QAbstractNativeEventFilter):
    SHORTCUT_ID = 0x5042
    CHAT_SHORTCUT_ID = 0x5043
    CHAT_BINDING = (0x06, 0x20)
    VOICE_BINDING = (0x03, 0x20)
    EDGE_HOLD_MS = 3500
    EDGE_IDLE_POLL_MS = 350
    EDGE_NEAR_POLL_MS = 90
    EDGE_PUSH_DELAY_MS = 50
    EDGE_PUSH_GAP_MS = 240
    EDGE_PUSH_DISTANCE = 40

    def __init__(self, open_assistant, *, open_from_edge, edge_motion=None, status_changed=None):
        super().__init__()
        self.open_assistant = open_assistant
        self.open_from_edge = open_from_edge
        self.edge_motion = edge_motion
        self.status_changed = status_changed
        self.active = False
        self.registered = False
        self.chat_registered = False
        self.chat_binding = self.CHAT_BINDING
        self.keyboard_binding = self.VOICE_BINDING
        self.mouse_available = None
        self.receiver = None
        self.mouse = AssistantMouse()
        self.hotkey_timer = QTimer(singleShot=True, interval=0)
        self.hotkey_timer.timeout.connect(self.dispatch)
        self.mouse_device_timer = QTimer(singleShot=True, interval=150)
        self.mouse_device_timer.timeout.connect(self.refresh_mouse_device)
        self.edge_mode = 'off'
        self.edge_low_power = False
        self.edge_timer = QTimer(interval=self.EDGE_IDLE_POLL_MS)
        self.edge_timer.timeout.connect(self.check_top_edge)
        self.edge_hold = QElapsedTimer()
        self.edge_screen = None
        self.edge_latched = True
        self.edge_push = 0
        self.edge_last_push = 0
        self.last_shortcut = QElapsedTimer()
        self.pending_voice = True
        self.last_voice = None

    def start(self):
        if self.active:
            return
        app = QApplication.instance()
        app.installNativeEventFilter(self)
        self.active = True
        if app.platformName() == 'windows':
            self.receiver = QWindow()
            self.configure_keyboard(self.keyboard_binding, self.chat_binding)
            self.configure_mouse(*self.mouse.bindings)
            self.configure_edge(self.edge_mode)

    def configure_edge(self, mode):
        if mode != self.edge_mode:
            self.edge_latched = True
            self.edge_mode = mode
        if self.receiver is None or mode == 'off' or self.edge_low_power:
            self.edge_timer.stop()
            if self.edge_motion is not None:
                self.edge_motion(None)
        elif not self.edge_timer.isActive():
            self.edge_timer.start()

    def set_edge_low_power(self, saving):
        if self.edge_low_power != saving:
            self.edge_low_power = saving
            self.edge_latched = True
            self.edge_screen = None
            self.configure_edge(self.edge_mode)

    def check_top_edge(self):
        if self.edge_low_power or self.edge_mode == 'off':
            return
        point = QCursor.pos()
        screen = QApplication.screenAt(point)
        area = screen.geometry() if screen is not None else None
        centered = area is not None and area.left() + area.width() * .4 <= point.x() < area.left() + area.width() * .6
        distance = point.y() - area.top() if centered else 120
        interval = self.EDGE_NEAR_POLL_MS if distance < 120 else self.EDGE_IDLE_POLL_MS
        if self.edge_timer.interval() != interval:
            self.edge_timer.setInterval(interval)
        if self.edge_motion is not None:
            self.edge_motion(self.push_top_edge if distance < 24 and not self.edge_latched else None)
        if distance >= 2:
            self.edge_latched = False
            self.edge_screen = None
            self.edge_push = 0
            return
        if self.edge_latched:
            return
        # A drag to snap or move a window must not arm the gesture on release.
        if any(key_state(button) & 0x8000 for button in (1, 2, 4, 5, 6)):
            self.edge_latched = True
            return
        if screen != self.edge_screen:
            self.edge_screen = screen
            self.edge_push = 0
            self.edge_last_push = 0
            self.edge_hold.start()
        elif self.edge_hold.elapsed() >= self.EDGE_HOLD_MS:
            self.edge_latched = True
            self.open_from_edge(shortcut=self.edge_mode == 'voice')

    def push_top_edge(self, dy):
        self.check_top_edge()
        if self.edge_latched or self.edge_screen is None:
            return
        elapsed = self.edge_hold.elapsed()
        if elapsed < self.EDGE_PUSH_DELAY_MS:
            return
        if elapsed - self.edge_last_push > self.EDGE_PUSH_GAP_MS:
            self.edge_push = 0
        self.edge_last_push = elapsed
        self.edge_push = max(0, self.edge_push - dy)
        if self.edge_push >= self.EDGE_PUSH_DISTANCE:
            self.edge_latched = True
            QTimer.singleShot(0, lambda: self.open_from_edge(shortcut=self.edge_mode == 'voice')
                              if self.active and not self.edge_low_power and self.edge_mode != 'off' else None)

    def configure_keyboard(self, voice, chat):
        controls = ((self.SHORTCUT_ID, 'keyboard_binding', 'registered', voice),
                    (self.CHAT_SHORTCUT_ID, 'chat_binding', 'chat_registered', chat))
        if self.receiver is None:
            self.keyboard_binding, self.chat_binding = voice, chat
            return
        hwnd = int(self.receiver.winId())
        for identifier, setting, registered, binding in controls:
            if binding != getattr(self, setting):
                self.hotkey_timer.stop()
                if getattr(self, registered):
                    unregister_hotkey(hwnd, identifier)
                    setattr(self, registered, False)
                setattr(self, setting, binding)
        for identifier, _, registered, (modifiers, key) in controls:
            if key and not getattr(self, registered):
                setattr(self, registered, bool(register_hotkey(hwnd, identifier, modifiers | 0x4000, key)))

    def configure_mouse(self, back, forward):
        self.mouse.configure(back, forward)
        self.refresh_mouse_device(notify=False)

    def refresh_mouse_device(self, *, notify=True):
        bindings = self.mouse.bindings
        enabled = self.receiver is not None and bindings != ('off', 'off') and has_auxiliary_buttons()
        if enabled:
            self.mouse.start(int(self.receiver.winId()))
        elif self.mouse.thread is not None:
            self.mouse.stop()
            self.mouse = AssistantMouse(self.mouse.state[0])
            self.mouse.configure(*bindings)
            self.mouse_available = None
        if notify and self.status_changed is not None:
            self.status_changed()

    def stop(self):
        if not self.active:
            return
        self.active = False
        self.cancel_pending()
        self.mouse_device_timer.stop()
        self.edge_timer.stop()
        if self.edge_motion is not None:
            self.edge_motion(None)
        self.last_shortcut.invalidate()
        app = QApplication.instance()
        app.removeNativeEventFilter(self)
        self.mouse.stop()
        if self.registered:
            unregister_hotkey(int(self.receiver.winId()) if self.receiver is not None else None, self.SHORTCUT_ID)
            self.registered = False
        if self.chat_registered:
            unregister_hotkey(int(self.receiver.winId()), self.CHAT_SHORTCUT_ID)
            self.chat_registered = False
        if self.receiver is not None:
            self.receiver.destroy()
            self.receiver = None

    def cancel_pending(self):
        self.hotkey_timer.stop()
        self.mouse.configure(*self.mouse.bindings)
        self.edge_latched = True

    def dispatch(self):
        voice = self.pending_voice
        recent = self.last_voice == voice and self.last_shortcut.isValid() and self.last_shortcut.elapsed() < 250
        if self.active and not recent:
            self.last_shortcut.start()
            self.last_voice = voice
            self.open_assistant(shortcut=voice)

    def nativeEventFilter(self, event_type, address):
        if event_type in (b'windows_generic_MSG', b'windows_dispatcher_MSG'):
            message = wintypes.MSG.from_address(int(address))
            if self.active and self.receiver is not None and message.message == 0x0219:  # WM_DEVICECHANGE
                self.mouse_device_timer.start()
            if self.active and message.message == 0x0312 and (
                    (message.wParam == self.SHORTCUT_ID and self.registered)
                    or (message.wParam == self.CHAT_SHORTCUT_ID and self.chat_registered)):
                self.pending_voice = message.wParam == self.SHORTCUT_ID
                if not self.hotkey_timer.isActive():
                    self.hotkey_timer.start()
                return True, 0
            if (self.active and message.message in (self.mouse.MESSAGE, self.mouse.STATUS)
                    and self.receiver is not None and message.hWnd == int(self.receiver.winId())):
                if message.message == self.mouse.MESSAGE and message.wParam in (1, 2):
                    if message.lParam == self.mouse.state[0] and self.mouse.bindings[message.wParam - 1] != 'off':
                        self.pending_voice = message.wParam == 2  # Adelante: voz. Atrás: chat.
                        if not self.hotkey_timer.isActive():
                            self.hotkey_timer.start()
                    return True, 0
                if message.message == self.mouse.STATUS and message.lParam == id(self.mouse):
                    self.mouse_available = bool(message.wParam)
                    if self.status_changed is not None:
                        self.status_changed()
                    return True, 0
        return False, 0
