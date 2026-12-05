"""Windows backdrop capture that keeps layered Cicerón surfaces screenshot-visible."""
import ctypes as C
from ctypes import wintypes as W
import os

from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QWidget
from power_state import PowerStatus, get_power


def bind(library, name, result, *args):
    # ctypes caches attribute lookups. A typed binding must not mutate the
    # same Windows function already used with a different structure elsewhere.
    call = library[name]
    call.argtypes = args
    call.restype = result
    return call


user = C.WinDLL('user32')
gdi = C.WinDLL('gdi32')
kernel = C.WinDLL('kernel32')
get_dc = bind(user, 'GetDC', W.HDC, W.HWND)
release_dc = bind(user, 'ReleaseDC', C.c_int, W.HWND, W.HDC)
get_rect = bind(user, 'GetClientRect', W.BOOL, W.HWND, C.POINTER(W.RECT))
screen_origin = bind(user, 'ClientToScreen', W.BOOL, W.HWND, C.POINTER(W.POINT))
get_style = bind(user, 'GetWindowLongW', W.LONG, W.HWND, C.c_int)
set_affinity = bind(user, 'SetWindowDisplayAffinity', W.BOOL, W.HWND, W.DWORD)
compatible_dc = bind(gdi, 'CreateCompatibleDC', W.HDC, W.HDC)
delete_dc = bind(gdi, 'DeleteDC', W.BOOL, W.HDC)
select = bind(gdi, 'SelectObject', W.HANDLE, W.HDC, W.HANDLE)
delete = bind(gdi, 'DeleteObject', W.BOOL, W.HANDLE)
make_dib = bind(gdi, 'CreateDIBSection', W.HANDLE, W.HDC, C.c_void_p, W.UINT,
                C.POINTER(C.c_void_p), W.HANDLE, W.DWORD)
blit = bind(gdi, 'BitBlt', W.BOOL, W.HDC, C.c_int, C.c_int, C.c_int, C.c_int,
            W.HDC, C.c_int, C.c_int, W.DWORD)
stretch_blit = bind(gdi, 'StretchBlt', W.BOOL, W.HDC, C.c_int, C.c_int, C.c_int, C.c_int,
                   W.HDC, C.c_int, C.c_int, C.c_int, C.c_int, W.DWORD)
stretch_mode = bind(gdi, 'SetStretchBltMode', C.c_int, W.HDC, C.c_int)
dwm_flush = bind(C.WinDLL('dwmapi'), 'DwmFlush', W.LONG)

# Upper bound for slow desktop drivers. Confirmed frames are presented immediately.
GLASS_OPENING_SECONDS = .35


def backdrop_is_light(frame, previous, *, sample_height=1.0, sample_width=1.0):
    if frame is None or frame.isNull():
        return bool(previous)
    width = max(1, min(frame.width(), round(frame.width() * sample_width)))
    left = (frame.width() - width) // 2
    height = max(1, min(frame.height(), round(frame.height() * sample_height)))
    total = 0.0
    # Sample the region instead of trusting a single center pixel.
    for row in range(5):
        y = min(height - 1, ((row * 2 + 1) * height) // 10)
        for column in range(5):
            x = min(width - 1, ((column * 2 + 1) * width) // 10)
            sample = frame.pixelColor(left + x, y)
            total += .2126 * sample.redF() + .7152 * sample.greenF() + .0722 * sample.blueF()
    return total / 25 > (.47 if previous else .56)


def capture_mode():
    return bool(QApplication.instance().property('captureMode'))


def apply_capture_affinity(widget, *, live=None):
    if live is not None:
        widget._capture_live = live
    private = bool(QApplication.instance().property('capturePrivate'))
    excluded = getattr(widget, '_capture_live', False) or getattr(widget, '_capture_folded', False) or private
    if QApplication.platformName() != 'windows':
        return not live
    result = set_affinity(int(widget.winId()), 0x11 if excluded else 0)
    if result:
        widget._capture_private_applied = private
    elif live:
        widget._capture_live = False
    return result


class CapturePrivacy(QObject):
    """Apply the saved screenshot preference to existing and newly shown windows."""
    def set_private(self, private):
        app = self.parent()
        if bool(app.property('capturePrivate')) == private:
            return
        app.setProperty('capturePrivate', private)
        if private:
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)
        for widget in app.topLevelWidgets():
            if widget.isVisible() or getattr(widget, '_capture_private_applied', False):
                apply_capture_affinity(widget)

    def eventFilter(self, widget, event):
        if event.type() == QEvent.Type.Show and isinstance(widget, QWidget) and widget.isWindow():
            apply_capture_affinity(widget)
        return False


class BitmapHeader(C.Structure):
    _fields_ = [('size', W.DWORD), ('width', W.LONG), ('height', W.LONG),
                ('planes', W.WORD), ('bits', W.WORD), ('compression', W.DWORD),
                ('image_size', W.DWORD), ('x_ppm', W.LONG), ('y_ppm', W.LONG),
                ('used', W.DWORD), ('important', W.DWORD)]


get_system_metrics = bind(user, 'GetSystemMetrics', C.c_int, C.c_int)


def virtual_desktop_bounds():
    return tuple(get_system_metrics(metric) for metric in (76, 77, 78, 79))


def client_bounds(hwnd):
    rect, origin = W.RECT(), W.POINT()
    if not get_rect(hwnd, C.byref(rect)) or not screen_origin(hwnd, C.byref(origin)):
        return None
    return origin.x, origin.y, rect.right, rect.bottom


class BackdropCapture:
    def __init__(self):
        self.dc = self.bitmap = self.previous = None
        self.data = C.c_void_p()
        self.size = (0, 0)

    def close(self):
        if self.previous:
            select(self.dc, self.previous)
        if self.bitmap:
            delete(self.bitmap)
        if self.dc:
            delete_dc(self.dc)
        self.dc = self.bitmap = self.previous = None
        self.size = (0, 0)

    def prepare(self, source, width, height):
        self.close()
        self.dc = compatible_dc(source)
        header = BitmapHeader(C.sizeof(BitmapHeader), width, -height, 1, 32)
        if self.dc:
            self.bitmap = make_dib(source, C.byref(header), 0, C.byref(self.data), None, 0)
        if self.bitmap:
            self.previous = select(self.dc, self.bitmap)
        if not self.previous or self.previous == C.c_void_p(-1).value:
            self.previous = None
            self.close()
            return False
        self.size = (width, height)
        return True

    def capture_behind(self, hwnd):
        # The caller excludes its window from capture while the material is live.
        geometry = client_bounds(hwnd)
        if geometry is None:
            return QImage()
        return self.capture_region(geometry)

    def capture_region(self, bounds):
        _, _, width, height = bounds
        pixels = self.read_bgra(*bounds)
        if pixels is None:
            return QImage()
        return QImage(pixels, width, height, width * 4, QImage.Format.Format_RGB32).convertToFormat(
            QImage.Format.Format_RGBA8888)

    def capture_reduced(self, bounds, *, reserve=False, divisor=2):
        pixels = self.read_bgra(*bounds, reduced=True, reserve=reserve, divisor=divisor)
        width, height = ((axis + divisor - 1) // divisor for axis in bounds[2:])
        if pixels is None:
            pixels = self.read_bgra(*bounds)
            width, height = self.size
        if pixels is None:
            return QImage()
        # Publish an image owned by Qt to consumers on the GUI thread.
        return QImage(pixels, width, height, self.size[0] * 4, QImage.Format.Format_RGB32).copy()

    def read_bgra(self, x, y, width, height, include_layered=False, reduced=False, *, reserve=False, divisor=2):
        if width < 1 or height < 1:
            return None
        source = get_dc(None)
        if not source:
            return None
        try:
            size = tuple((axis + divisor - 1) // divisor for axis in (width, height)) if reduced else (width, height)
            # During resize, keep the same DIB across small changes in the requested rectangle.
            buffer_size = tuple((axis + 31) // 32 * 32 for axis in size) if reserve and reduced else size
            if self.size != buffer_size and not self.prepare(source, *buffer_size):
                return None
            operation = 0x00CC0020 | (0x40000000 if include_layered else 0)
            if reduced:
                stretch_mode(self.dc, 3)  # COLORONCOLOR; the GPU filters the smaller texture.
                copied = stretch_blit(self.dc, 0, 0, *size, source, x, y, width, height, operation)
            else:
                copied = blit(self.dc, 0, 0, width, height, source, x, y, operation)
            if not copied:
                return None
            return C.string_at(self.data, buffer_size[0] * size[1] * 4)
        finally:
            release_dc(None, source)


def energy_saver_active():
    status = PowerStatus()
    return bool(get_power(C.byref(status)) and status.saving == 1)


next_window = bind(user, 'GetWindow', W.HWND, W.HWND, W.UINT)
window_rect = bind(user, 'GetWindowRect', W.BOOL, W.HWND, C.POINTER(W.RECT))
visible = bind(user, 'IsWindowVisible', W.BOOL, W.HWND)
enabled = bind(user, 'IsWindowEnabled', W.BOOL, W.HWND)
minimized = bind(user, 'IsIconic', W.BOOL, W.HWND)
window_class = bind(user, 'GetClassNameW', C.c_int, W.HWND, W.LPWSTR, C.c_int)
to_client = bind(user, 'ScreenToClient', W.BOOL, W.HWND, C.POINTER(W.POINT))
child_at = bind(user, 'ChildWindowFromPointEx', W.HWND, W.HWND, W.POINT, W.UINT)
post_message = bind(user, 'PostMessageW', W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
foreground_window = bind(user, 'GetForegroundWindow', W.HWND)
set_foreground_window = bind(user, 'SetForegroundWindow', W.BOOL, W.HWND)
root_window = bind(user, 'GetAncestor', W.HWND, W.HWND, W.UINT)
window_thread = bind(user, 'GetWindowThreadProcessId', W.DWORD, W.HWND, C.POINTER(W.DWORD))
current_thread = bind(kernel, 'GetCurrentThreadId', W.DWORD)
attach_thread_input = bind(user, 'AttachThreadInput', W.BOOL, W.DWORD, W.DWORD, W.BOOL)
set_native_focus = bind(user, 'SetFocus', W.HWND, W.HWND)
send_message_timeout = bind(user, 'SendMessageTimeoutW', C.c_ssize_t,
                            W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT, W.UINT, C.POINTER(C.c_size_t))
window_at = bind(user, 'WindowFromPoint', W.HWND, W.POINT)
get_cursor_pos = bind(user, 'GetCursorPos', W.BOOL, C.POINTER(W.POINT))
monitor_at = bind(user, 'MonitorFromPoint', W.HMONITOR, W.POINT, W.DWORD)
monitor_from_window = bind(user, 'MonitorFromWindow', W.HMONITOR, W.HWND, W.DWORD)
set_window_pos = bind(user, 'SetWindowPos', W.BOOL, W.HWND, W.HWND,
                      C.c_int, C.c_int, C.c_int, C.c_int, W.UINT)
mouse_hook_proc = C.WINFUNCTYPE(C.c_ssize_t, C.c_int, W.WPARAM, W.LPARAM)
install_mouse_hook = bind(user, 'SetWindowsHookExW', W.HANDLE, C.c_int, mouse_hook_proc, W.HINSTANCE, W.DWORD)
uninstall_mouse_hook = bind(user, 'UnhookWindowsHookEx', W.BOOL, W.HANDLE)
next_mouse_hook = bind(user, 'CallNextHookEx', C.c_ssize_t, W.HANDLE, C.c_int, W.WPARAM, W.LPARAM)
peek_mouse_message = bind(user, 'PeekMessageW', W.BOOL, C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT)
wait_for_mouse_message = bind(user, 'MsgWaitForMultipleObjects', W.DWORD, W.DWORD,
                              C.POINTER(W.HANDLE), W.BOOL, W.DWORD, W.DWORD)
module_handle = bind(kernel, 'GetModuleHandleW', W.HMODULE, W.LPCWSTR)
dwm = C.WinDLL('dwmapi')
get_dwm_attribute = bind(dwm, 'DwmGetWindowAttribute', W.LONG, W.HWND, W.DWORD, C.c_void_p, W.DWORD)


def focus_hotkey_window(hwnd):
    previous = foreground_window()
    if previous != hwnd:
        set_foreground_window(hwnd)
    if foreground_window() == hwnd:
        set_native_focus(hwnd)
        return
    if not previous or foreground_window() != previous:
        return
    caller = current_thread()
    active = window_thread(previous, None)
    if not active or caller == active:
        return
    # Do not join the input queue of an application that is already stalled.
    if not send_message_timeout(previous, 0, 0, 0, 0x0003, 35, None):
        return
    if foreground_window() != previous or not attach_thread_input(caller, active, True):
        return
    try:
        set_foreground_window(hwnd)
        if foreground_window() == hwnd:
            set_native_focus(hwnd)
    finally:
        attach_thread_input(caller, active, False)


class MonitorWorkArea(C.Structure):
    _fields_ = [('size', W.DWORD), ('monitor', W.RECT), ('work', W.RECT), ('flags', W.DWORD)]


get_monitor_info = bind(user, 'GetMonitorInfoW', W.BOOL, W.HMONITOR, C.POINTER(MonitorWorkArea))


def align_to_work_area_right(hwnd, tolerance):
    """Correct the physical pixel rounding after Qt lays out the dock."""
    bounds = client_bounds(hwnd)
    monitor = monitor_from_window(hwnd, 0)  # MONITOR_DEFAULTTONULL
    info = MonitorWorkArea(size=C.sizeof(MonitorWorkArea))
    if bounds is None or not monitor or not get_monitor_info(monitor, C.byref(info)):
        return
    x, y, width, _ = bounds
    gap = info.work.right - (x + width)
    if 0 < abs(gap) <= tolerance:
        set_window_pos(hwnd, None, x + gap, y, 0, 0, 0x0015)  # NOSIZE | NOZORDER | NOACTIVATE


def restore_dock_edge(hwnd, screen_x, screen_y, top_offset, scale):
    """Repair a visible dock whose HWND no longer matches the selected screen."""
    monitor = monitor_at(W.POINT(screen_x, screen_y), 0)
    bounds = client_bounds(hwnd)
    info = MonitorWorkArea(size=C.sizeof(MonitorWorkArea))
    if not monitor or bounds is None or not get_monitor_info(monitor, C.byref(info)):
        return
    x, y, width, _ = bounds
    target_x = info.work.right - width
    target_y = info.work.top + round(top_offset * scale)
    if (abs(x - target_x) > 1 or abs(y - target_y) > 1 or
            not visible(hwnd) or not get_style(hwnd, -20) & 0x00000008):  # WS_EX_TOPMOST
        # HWND_TOPMOST, NOSIZE | NOACTIVATE | SHOWWINDOW.
        set_window_pos(hwnd, -1, target_x, target_y, 0, 0, 0x0051)


def restore_above_taskbar(hwnd):
    bounds = client_bounds(hwnd)
    if not bounds:
        return
    x, y, width, height = bounds
    hit = window_at(W.POINT(x + width // 2, y + height // 2))
    if not hit or hit == hwnd:
        return
    root = root_window(hit, 2)  # GA_ROOT
    name = C.create_unicode_buffer(64)
    if root and window_class(root, name, len(name)) and name.value in ('Shell_TrayWnd', 'Shell_SecondaryTrayWnd'):
        # Explorer can raise the taskbar above other topmost windows on click.
        set_window_pos(hwnd, -1, 0, 0, 0, 0, 0x0013)  # TOPMOST, NOSIZE | NOMOVE | NOACTIVATE


def run_mouse_hook(cancelled, notify, needed, installed=None):
    """Arm the synchronous input hook only while a shortcut is possible."""
    msg = W.MSG()
    peek_mouse_message(C.byref(msg), None, 0, 0, 0)
    hook = None
    reported = False
    try:
        while not cancelled.is_set():
            if not needed():
                if hook:
                    uninstall_mouse_hook(hook)
                    hook = None
                cancelled.wait(.008)
                continue
            if not hook:
                hook = install_mouse_hook(14, notify, module_handle(None), 0)
                if installed is not None and (not reported or not hook):
                    installed(bool(hook))
                if not hook:
                    return
                reported = True
            while peek_mouse_message(C.byref(msg), None, 0, 0, 1):
                if cancelled.is_set():
                    return
            wait_for_mouse_message(0, None, False, 8, 0x04FF)  # QS_ALLINPUT
    finally:
        if hook:
            uninstall_mouse_hook(hook)


class RawInputRegistration(C.Structure):
    _fields_ = [('page', W.USHORT), ('usage', W.USHORT), ('flags', W.DWORD), ('target', W.HWND)]


class RawInputHeader(C.Structure):
    _fields_ = [('kind', W.DWORD), ('size', W.DWORD), ('device', W.HANDLE), ('param', W.WPARAM)]


class RawMouseInput(C.Structure):
    _fields_ = [('header', RawInputHeader), ('flags', W.USHORT), ('buttons', W.DWORD),
                ('raw_buttons', W.ULONG), ('x', W.LONG), ('y', W.LONG), ('extra', W.ULONG)]


register_raw_input = bind(user, 'RegisterRawInputDevices', W.BOOL,
                          C.POINTER(RawInputRegistration), W.UINT, W.UINT)
get_raw_input = bind(user, 'GetRawInputData', W.UINT, W.HANDLE, W.UINT, C.c_void_p,
                     C.POINTER(W.UINT), W.UINT)
get_tick_count = bind(kernel, 'GetTickCount', W.DWORD)


class PanelMousePress:
    """Observe button presses asynchronously for Cicerón's floating views."""
    MESSAGE = 0x00FF  # WM_INPUT

    def __init__(self):
        self.receiver = None
        self.started_at = 0
        self.packet = RawMouseInput()

    def start(self, receiver, panel):
        if self.receiver is None or self.receiver[0] != receiver:
            self.stop()
            device = RawInputRegistration(1, 2, 0x00000100, receiver)  # RIDEV_INPUTSINK, with legacy mouse input intact
            if not register_raw_input(C.byref(device), 1, C.sizeof(device)):
                return
        self.started_at = get_tick_count()
        self.receiver = receiver, panel

    def stop(self):
        if self.receiver is not None:
            self.receiver = None
            device = RawInputRegistration(1, 2, 0x00000001, None)  # RIDEV_REMOVE
            register_raw_input(C.byref(device), 1, C.sizeof(device))

    def button_press(self, message, motion=None):
        registration = self.receiver
        if registration is None or message.hWnd != registration[0]:
            return None
        if (message.time - self.started_at) & 0x80000000:  # Older queued input, including across DWORD wrap.
            return None
        size = W.UINT(C.sizeof(self.packet))
        read = get_raw_input(message.lParam, 0x10000003, C.byref(self.packet), C.byref(size),
                             C.sizeof(RawInputHeader))  # RID_INPUT
        if read == C.sizeof(self.packet) and self.packet.header.kind == 0:
            if motion is not None and not self.packet.flags & 1 and self.packet.y:
                motion(self.packet.y)
            if self.packet.buttons & 0x0015:
                return registration[1], window_at(message.pt) or 0
        return None


def window_belongs_to(hwnd, top):
    current = root_window(hwnd, 2) if hwnd else None  # GA_ROOT
    while current:
        if current == top:
            return True
        current = next_window(current, 4)  # GW_OWNER
    return False


def window_below(hwnd, point):
    candidate = next_window(hwnd, 2)  # GW_HWNDNEXT
    seen = {hwnd}
    rect = W.RECT()
    while candidate and candidate not in seen:
        seen.add(candidate)
        if (window_rect(candidate, C.byref(rect))
                and rect.left <= point.x < rect.right and rect.top <= point.y < rect.bottom
                and is_external_window(candidate) and not get_style(candidate, -20) & 0x20):
            cloaked = W.DWORD()
            get_dwm_attribute(candidate, 14, C.byref(cloaked), C.sizeof(cloaked))
            if not cloaked.value:
                while True:
                    local = W.POINT(point.x, point.y)
                    if not to_client(candidate, C.byref(local)):
                        break
                    child = child_at(candidate, local, 0x0007)
                    if not child or child in seen:
                        break
                    candidate = child
                    seen.add(child)
                return candidate
        candidate = next_window(candidate, 2)
    return None


def is_external_window(hwnd):
    if not hwnd or not visible(hwnd) or not enabled(hwnd) or minimized(hwnd):
        return False
    pid = W.DWORD()
    if not window_thread(hwnd, C.byref(pid)) or pid.value == os.getpid():
        return False
    name = C.create_unicode_buffer(64)
    window_class(hwnd, name, len(name))
    return name.value not in ('Shell_TrayWnd', 'Shell_SecondaryTrayWnd', 'NotifyIconOverflowWindow',
                              'Progman', 'WorkerW')


def chromium_wheel_point(window, overlay, point):
    surface = client_bounds(overlay)
    if surface is None:
        return point
    left, top, width, height = surface
    edges = [(left - 1, point.y), (left + width, point.y),
             (point.x, top - 1), (point.x, top + height)]
    # Chromium hit-tests the message coordinates. Use the closest exposed
    # edge only when it still hits the same underlying window and monitor.
    monitor = monitor_at(point, 0)
    for x, y in sorted(edges, key=lambda edge: abs(edge[0] - point.x) + abs(edge[1] - point.y)):
        edge = W.POINT(x, y)
        if monitor_at(edge, 0) == monitor and root_window(window_at(edge), 2) == window:
            return edge
    return point


def forward_wheel(message):
    """Forward the wheel to the external window directly under Cicerón."""
    point = W.POINT(C.c_short(message.lParam & 0xffff).value,
                    C.c_short((message.lParam >> 16) & 0xffff).value)
    overlay = root_window(window_at(point), 2)
    pid = W.DWORD()
    if not overlay or not window_thread(overlay, C.byref(pid)) or pid.value != os.getpid():
        return False
    target = window_below(overlay, point)
    if not target:
        return False
    window = root_window(target, 2) or target
    name = C.create_unicode_buffer(64)
    if window_class(window, name, len(name)) and name.value.startswith('Chrome_WidgetWin_'):
        point = chromium_wheel_point(window, overlay, point)
    position = (point.x & 0xffff) | ((point.y & 0xffff) << 16)
    return bool(post_message(target, message.message, message.wParam, C.c_int32(position).value))
