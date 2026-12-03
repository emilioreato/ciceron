"""Read an explicitly requested source without changing the Windows desktop."""
import ctypes as C
from ctypes import wintypes as W
import os

from windows_glass import bind, kernel, user

try:
    import comtypes
except ImportError:
    comtypes = None


foreground = bind(user, 'GetForegroundWindow', W.HWND)
window_process = bind(user, 'GetWindowThreadProcessId', W.DWORD, W.HWND, C.POINTER(W.DWORD))
clipboard_sequence = bind(user, 'GetClipboardSequenceNumber', W.DWORD)
open_clipboard = bind(user, 'OpenClipboard', W.BOOL, W.HWND)
close_clipboard = bind(user, 'CloseClipboard', W.BOOL)
clipboard_data = bind(user, 'GetClipboardData', W.HANDLE, W.UINT)
clipboard_has_format = bind(user, 'IsClipboardFormatAvailable', W.BOOL, W.UINT)
clipboard_format = bind(user, 'RegisterClipboardFormatW', W.UINT, W.LPCWSTR)
global_lock = bind(kernel, 'GlobalLock', C.c_void_p, W.HANDLE)
global_size = bind(kernel, 'GlobalSize', C.c_size_t, W.HANDLE)
global_unlock = bind(kernel, 'GlobalUnlock', W.BOOL, W.HANDLE)


def external_window():
    hwnd = foreground()
    process = W.DWORD()
    if hwnd and window_process(hwnd, C.byref(process)) and process.value != os.getpid():
        return hwnd, process.value
    return None


def current_clipboard_text(limit, *, expected=None):
    if not open_clipboard(None):
        raise ValueError('El portapapeles está ocupado. Vuelve a pedirlo.')
    try:
        if expected is not None and (not expected or clipboard_sequence() != expected):
            raise ValueError('El portapapeles cambió. Vuelve a pedirlo para autorizar el texto actual.')
        if clipboard_is_private():
            raise ValueError('La aplicación marcó el contenido del portapapeles como privado.')
        handle = clipboard_data(13)  # CF_UNICODETEXT
        if expected is not None and clipboard_sequence() != expected:
            raise ValueError('El portapapeles cambió. Vuelve a pedirlo para autorizar el texto actual.')
        pointer = global_lock(handle) if handle else None
        if not pointer:
            return ''
        try:
            length = min(global_size(handle) // 2, limit + 1)
            return C.string_at(pointer, length * 2).decode('utf-16-le', errors='replace').partition('\0')[0]
        finally:
            global_unlock(handle)
    finally:
        close_clipboard()


def clipboard_is_private():
    protected = clipboard_format('ExcludeClipboardContentFromMonitorProcessing')
    if protected and clipboard_has_format(protected):
        return True
    history = clipboard_format('CanIncludeInClipboardHistory')
    if not history or not clipboard_has_format(history):
        return False
    handle = clipboard_data(history)
    if not handle or global_size(handle) < C.sizeof(W.DWORD):
        return True
    pointer = global_lock(handle)
    if not pointer:
        return True
    try:
        return W.DWORD.from_address(pointer).value == 0
    finally:
        global_unlock(handle)


def selected_text(automation, api, process, limit):
    element = automation.GetFocusedElement()
    walker = automation.RawViewWalker
    for _ in range(6):
        if not element or element.CurrentProcessId != process or element.CurrentIsPassword:
            return ''
        if element.GetCurrentPropertyValue(api.UIA_IsTextPatternAvailablePropertyId) is True:
            pattern = element.GetCurrentPattern(api.UIA_TextPatternId).QueryInterface(api.IUIAutomationTextPattern)
            ranges = pattern.GetSelection()
            if not ranges or ranges.Length != 1:
                return ''
            value = (ranges.GetElement(0).GetText(limit + 1) or '').strip()
            if len(value) > limit:
                marker = '\n[Selección recortada]'
                value = value[:limit - len(marker)] + marker
            return value
        element = walker.GetParentElement(element)
    return ''


def current_selection(window, limit):
    if comtypes is None or window is None or external_window() != window:
        return ''
    try:
        from comtypes.client import CreateObject, GetModule

        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        try:
            api = GetModule('UIAutomationCore.dll')
            automation = CreateObject(api.CUIAutomation8, interface=api.IUIAutomation2)
            automation.ConnectionTimeout = 500
            automation.TransactionTimeout = 500
            try:
                text = selected_text(automation, api, window[1], limit)
            finally:
                del automation
        finally:
            comtypes.CoUninitialize()
    except (comtypes.COMError, ImportError, AttributeError, OSError):
        return ''
    return text if external_window() == window else ''
