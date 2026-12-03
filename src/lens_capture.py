"""Capture desktop regions for the lens and dock, off the Qt thread."""
import threading
import time
from ctypes import byref
from ctypes.wintypes import POINT
from functools import partial

from PySide6.QtGui import QImage
from windows_glass import BackdropCapture, backdrop_is_light, client_bounds, dwm_flush, get_cursor_pos, virtual_desktop_bounds

# comtypes initializes COM on its first importing thread and finalizes it at
# process exit. Keep that lifetime on the UI thread; workers own separate apartments.
try:
    import comtypes
except (ImportError, OSError):
    comtypes = None


capture_lock = threading.Lock()
dock_native_lock = threading.Lock()


def cursor_near_glass(bounds):
    # Allow for scaled pointers and hotspots away from the top-left corner.
    padding = 96
    pointer = POINT()
    if not get_cursor_pos(byref(pointer)):
        return True
    return any(x - padding <= pointer.x < x + width + padding
               and y - padding <= pointer.y < y + height + padding
               for x, y, width, height in (area for area in bounds if area is not None))


def release_camera(camera):
    if camera is not None:
        try:
            camera.release()
        except Exception:
            # A reset or unplugged adapter can also fail while tearing down DXGI.
            pass


class SharedLensCapture:
    def __init__(self, source):
        self.source = source
        self.request = self.latest = self.error = None
        self.closed = threading.Event()
        self.backend = None

    def submit(self, request):
        self.request = request
        self.source.wake.set()

    def close(self):
        self.closed.set()
        if self.source.lens is self:
            self.source.lens = None
        self.source.wake.set()


class DockBackdropCapture:
    """Capture the two glass surfaces with one desktop-duplication read."""
    def __init__(self):
        self.request = self.latest = self.error = None
        self.opening_latest = None
        self.backend = 'gdi'
        self.lens = None
        self.wake = threading.Event()
        self.closed = threading.Event()
        self.factory = self.numpy = None
        self.thread = threading.Thread(target=self.run, name='Ciceron-Dock', daemon=True)
        self.thread.start()

    def submit(self, bounds, *, opening=None):
        if not self.closed.is_set():
            self.request = bounds, opening
            self.wake.set()

    def close(self):
        self.closed.set()
        self.wake.set()

    def lens_reader(self):
        self.lens = SharedLensCapture(self)
        return self.lens

    def create_camera(self, x=0, y=0, name=None):
        from dxcam.core.device import Device
        from dxcam.core.output import Output
        from dxcam.dxcam import DXCamera
        for device, outputs in zip(self.factory.devices, self.factory.outputs):
            for output in outputs:
                rect = output.desc.DesktopCoordinates
                output_name = output.devicename.casefold()
                matches = output_name == name if name is not None else (
                    rect.left <= x < rect.right and rect.top <= y < rect.bottom)
                if matches:
                    camera = DXCamera(Output(output.output), Device(device.adapter), None,
                                      output_color='BGRA', processor_backend='numpy')
                    return camera, (rect.left, rect.top, rect.right, rect.bottom), output_name
        return None, None, None

    def capture_native(self, camera, output_rect, output_name, bounds, lens_request, *, fresh=False):
        areas = [area for area in bounds if area is not None]
        left, top, output_right, output_bottom = output_rect
        lens_area = None
        if lens_request is not None and len(lens_request[3]) == 1:
            name, region, target = lens_request[3][0]
            if name == output_name:
                lx, ly, lr, lb = region
                lens_area = (left + lx, top + ly, lr - lx, lb - ly)
                areas.append(lens_area)
        if not areas:
            return (), None
        x = min(area[0] for area in areas)
        y = min(area[1] for area in areas)
        right = max(left + width for left, _, width, _ in areas)
        bottom = max(top + height for _, top, _, height in areas)
        if x < left or y < top or right > output_right or bottom > output_bottom:
            return None, None
        source = camera.grab(region=(x-left, y-top, right-left, bottom-top),
                             copy=False, new_frame_only=fresh)
        if source is None:
            return (), None
        frames = []
        previous = self.latest if self.backend == 'dxgi' and self.latest is not None else ((None, None),) * len(bounds)
        for area, (old_area, old_image) in zip(bounds, previous):
            if area is None:
                frames.append((None, None))
                continue
            sx, sy, width, height = area
            sx, sy = sx-x, sy-y
            pixels = source[sy:sy+height:2, sx:sx+width:2]
            rows, columns = pixels.shape[:2]
            # DXGI can return its last sample again. Keep the same image
            # when the RGB pixels that the shader uses have not changed.
            if old_area == area and old_image is not None and (old_image.width(), old_image.height()) == (columns, rows):
                old_pixels = self.numpy.frombuffer(old_image.constBits(), dtype=self.numpy.uint8).reshape(pixels.shape)
                if self.numpy.array_equal(pixels[:, :, :3], old_pixels[:, :, :3]):
                    frames.append((area, old_image))
                    continue
            image = QImage(pixels.tobytes(), columns, rows, columns * 4, QImage.Format.Format_RGB32)
            frames.append((area, image.copy()))
        lens_frame = None
        if lens_area is not None:
            sx, sy, width, height = lens_area
            dst_x, dst_y, dst_w, dst_h = target
            size = lens_request[1]
            pixels = source[sy-y:sy-y+height, sx-x:sx-x+width]
            if (height, width) == (dst_h, dst_w):
                tile = self.numpy.zeros((size, size, 4), self.numpy.uint8)
                tile[dst_y:dst_y+dst_h, dst_x:dst_x+dst_w] = pixels
                tile[dst_y:dst_y+dst_h, dst_x:dst_x+dst_w, 3] = 255
                lens_frame = (lens_request[0], size, tile, time.perf_counter())
        return tuple(frames), lens_frame

    def run(self):
        sources = []
        lens_gdi = None
        camera = output_rect = output_name = None
        secondary = secondary_rect = secondary_name = None
        last_request = None
        fresh_native = False
        retry = 0.0
        owns_native = attempted_native = initialized = False
        try:
            for _ in range(2):
                sources.append(BackdropCapture())
            lens_gdi = BackdropCapture()
            while not self.closed.is_set():
                lens = self.lens
                lens_request = lens.request if lens is not None else None
                self.wake.wait(lens_request[2] if lens_request is not None else None)
                self.wake.clear()
                if self.closed.is_set():
                    break
                request = self.request
                bounds, opening = request or ((None, None), None)
                dock_due = request is not last_request
                last_request = request
                dock_requested = any(bounds)
                if dock_due and not dock_requested:
                    self.latest = self.opening_latest = None
                    for source in sources:
                        source.close()
                if not dock_requested and lens_request is None:
                    continue
                if dock_due and opening is not None:
                    # Read the current pixels before initializing DXGI or reusing
                    # any cached image from the previous opening.
                    self.latest = tuple((rect, source.capture_reduced(rect)) if rect else (None, None)
                                        for rect, source in zip(bounds, sources))
                    self.backend = 'gdi'
                    self.opening_latest = opening, self.latest
                    fresh_native = True
                    continue
                lens = self.lens
                lens_request = lens.request if lens is not None else None
                native_due = dock_due and dock_requested and not cursor_near_glass(bounds)
                # The interactive dock uses GDI near the pointer. Don't wake
                # DXGI or import its dependencies until a client needs it.
                if (not attempted_native and (native_due or lens_request is not None)
                        and dock_native_lock.acquire(blocking=False)):
                    owns_native = True
                    attempted_native = True
                    try:
                        import numpy
                        self.numpy = numpy
                        if comtypes is not None:
                            self.com = comtypes
                            self.com.CoInitialize()
                            initialized = True
                            import dxcam
                            self.factory = getattr(dxcam, '__factory')
                    except (ImportError, OSError, RuntimeError, AttributeError):
                        pass
                frames, lens_frame = (), None
                if dock_due and dock_requested and not native_due:
                    fresh_native = True
                if self.factory is not None and time.perf_counter() >= retry and (
                        native_due or lens_request is not None):
                    try:
                        if bounds[0] is not None:
                            x, y = bounds[0][:2]
                            if camera is None or not (output_rect[0] <= x < output_rect[2] and
                                                      output_rect[1] <= y < output_rect[3]):
                                if camera is not None:
                                    release_camera(camera)
                                if (secondary is not None and secondary_rect[0] <= x < secondary_rect[2] and
                                        secondary_rect[1] <= y < secondary_rect[3]):
                                    camera, output_rect, output_name = secondary, secondary_rect, secondary_name
                                else:
                                    if secondary is not None:
                                        release_camera(secondary)
                                    camera, output_rect, output_name = self.create_camera(x, y)
                                secondary = secondary_rect = secondary_name = None
                        if camera is not None:
                            frames, lens_frame = self.capture_native(camera, output_rect, output_name,
                                                                     bounds if native_due else (None, None), lens_request,
                                                                     fresh=fresh_native)
                        if lens_frame is None and lens_request is not None and len(lens_request[3]) == 1:
                            name = lens_request[3][0][0]
                            if camera is None or name != output_name:
                                try:
                                    if name != secondary_name:
                                        if secondary is not None:
                                            release_camera(secondary)
                                            secondary = None
                                        secondary, secondary_rect, _ = self.create_camera(name=name)
                                        secondary_name = name
                                    if secondary is not None:
                                        _, lens_frame = self.capture_native(secondary, secondary_rect, name,
                                                                            (None, None), lens_request)
                                except (OSError, RuntimeError, ValueError, self.com.COMError):
                                    if secondary is not None:
                                        release_camera(secondary)
                                        secondary = None
                                    secondary_name = name
                    except (ImportError, OSError, RuntimeError, ValueError, self.com.COMError):
                        if camera is not None:
                            release_camera(camera)
                            camera = None
                        if retry == 0.0:
                            retry = time.perf_counter() + .35
                        else:
                            if secondary is not None:
                                release_camera(secondary)
                                secondary = None
                            self.com.CoUninitialize()
                            initialized = False
                            self.factory = None
                # DXGI may contain a pointer composited in the desktop image.
                # Recheck after the read in case the pointer entered during it.
                if dock_due and frames and cursor_near_glass(bounds):
                    frames = None
                    fresh_native = True
                if dock_due and frames:
                    self.latest, self.backend = frames, 'dxgi'
                elif dock_due and (not native_due or frames is None or camera is None or self.latest is None or
                                   tuple(area for area, _ in self.latest) != bounds):
                    self.latest = tuple((rect, source.capture_reduced(rect)) if rect else (None, None)
                                        for rect, source in zip(bounds, sources))
                    self.backend = 'gdi'
                if lens_request is not None and not lens.closed.is_set() and lens.request is not None:
                    latest = lens.latest
                    if lens_frame is not None:
                        if (latest is None or latest[:2] != lens_frame[:2] or
                                not self.numpy.array_equal(latest[2], lens_frame[2])):
                            lens.latest = lens_frame
                        lens.backend = 'dxgi'
                    elif self.numpy is not None and lens_request[4] is not None:
                        origin, size, period, _, physical = lens_request
                        interval = min(period, .032) if latest is not None and latest[0] != origin else .032
                        if latest is not None and time.perf_counter() - latest[3] < interval:
                            continue
                        raw = lens_gdi.read_bgra(*physical, size, size, include_layered=True)
                        if raw is not None:
                            pixels = self.numpy.frombuffer(raw, dtype=self.numpy.uint8).reshape(size, size, 4).copy()
                            pixels[:, :, 3] = 255
                            lens.latest, lens.backend = (origin, size, pixels, time.perf_counter()), 'gdi'
        except Exception as error:
            if not self.closed.is_set():
                self.error = str(error) or type(error).__name__
                if self.lens is not None:
                    self.lens.error = self.error
        finally:
            self.closed.set()
            release_camera(camera)
            release_camera(secondary)
            camera = secondary = None
            try:
                if initialized:
                    self.com.CoUninitialize()
            finally:
                if owns_native:
                    dock_native_lock.release()
            for source in sources:
                source.close()
            if lens_gdi is not None:
                lens_gdi.close()


class WindowBackdropCapture:
    """Capture a live glass window away from Qt's UI thread."""
    MOTION_DIVISOR = 4

    def __init__(self, *, reduced=False, frame_filter=None, motion_filter=None, reuse_identical=False):
        self.request = None
        self.latest = None
        self.opening_latest = None
        self.error = None
        self.reduced = reduced
        self.frame_filter = frame_filter
        self.motion_filter = motion_filter
        self.reuse_identical = reuse_identical
        self.wake = threading.Event()
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self.run, name='Ciceron-Ventana', daemon=True)
        self.thread.start()

    def submit(self, hwnd, *, opening=None, deadline=0.0, sample_height=1.0, staged_bounds=None, interval=0.0,
               padding=0):
        if not self.closed.is_set():
            self.request = int(hwnd), opening, deadline, sample_height, staged_bounds, interval, padding
            self.wake.set()

    def close(self):
        self.closed.set()
        self.wake.set()

    def confirm_opening(self, request, read):
        hwnd, _, deadline, sample_height, staged_bounds, _, _ = request
        previous = None
        synchronize = staged_bounds is None
        while not self.closed.is_set() and self.request is request and time.monotonic() < deadline:
            # Separate the samples by a compositor cycle without waking Qt.
            if synchronize and dwm_flush() != 0:
                self.closed.wait(.012)
            synchronize = True
            if self.closed.is_set() or self.request is not request or time.monotonic() >= deadline:
                break
            bounds = staged_bounds if staged_bounds is not None else client_bounds(hwnd)
            frame = read(bounds) if bounds is not None else None
            candidate = None
            if frame is not None and not frame.isNull():
                candidate = bounds, backdrop_is_light(frame, None, sample_height=sample_height)
                if candidate == previous and time.monotonic() < deadline:
                    return hwnd, bounds, frame
            previous = candidate
        return None

    def sample_window(self, request, read):
        hwnd, _, _, _, _, interval, padding = request
        desktop = virtual_desktop_bounds() if padding else None
        transform = (self.motion_filter or self.frame_filter) if interval else self.frame_filter
        while not self.closed.is_set() and self.request is request:
            start = time.monotonic()
            bounds = client_bounds(hwnd)
            if bounds is not None and desktop is not None:
                x, y, width, height = bounds
                dx, dy, dw, dh = desktop
                left, top = max(dx, x - padding), max(dy, y - padding)
                right, bottom = min(dx + dw, x + width + padding), min(dy + dh, y + height + padding)
                bounds = (left, top, right - left, bottom - top) if right > left and bottom > top else None
            frame = read(bounds) if bounds is not None else None
            if frame is not None and not frame.isNull():
                if transform is not None:
                    frame = transform(frame)
                if not self.closed.is_set() and self.request is request:
                    previous = self.latest
                    if previous is None and self.opening_latest is not None:
                        previous = self.opening_latest[1]
                    # Preserve the texture identity on a static desktop. The
                    # capture and comparison stay on the worker thread.
                    if self.reuse_identical and previous is not None and previous[:2] == (hwnd, bounds) and frame == previous[2]:
                        self.latest = previous
                    else:
                        self.latest = hwnd, bounds, frame
            if not interval:
                return
            elapsed = time.monotonic() - start
            # A slow native read can stall the compositor. Allow a full
            # interval after an overrun instead of immediately reading again.
            pause = interval - elapsed if elapsed < interval else interval
            if self.wake.wait(pause):
                return

    def run(self):
        capture = None
        try:
            capture = BackdropCapture()
            read = capture.capture_reduced if self.reduced else capture.capture_region
            read_motion = (partial(capture.capture_reduced, reserve=True, divisor=self.MOTION_DIVISOR)
                           if self.reduced else read)
            while not self.closed.is_set():
                self.wake.wait()
                self.wake.clear()
                if self.closed.is_set():
                    break
                request = self.request
                if request is None:
                    continue
                _, opening, _, _, _, interval, _ = request
                if opening is not None:
                    result = self.confirm_opening(request, read)
                    if result is not None and self.frame_filter is not None:
                        result = result[0], result[1], self.frame_filter(result[2])
                    if result is not None and not self.closed.is_set() and self.request is request:
                        self.opening_latest = opening, result
                    continue
                self.sample_window(request, read_motion if interval else read)
        except Exception as error:
            self.error = str(error) or type(error).__name__
        finally:
            if capture is not None:
                capture.close()


class LensCapture:
    def __init__(self):
        self.request = None
        self.latest = None
        self.error = None
        self.backend = None
        self.wake = threading.Event()
        self.closed = threading.Event()
        self.thread = threading.Thread(target=self.run, name='Ciceron-Captura', daemon=True)
        self.thread.start()

    def submit(self, request):
        self.request = request
        self.wake.set()

    def close(self):
        self.closed.set()
        self.wake.set()

    def run(self):
        with capture_lock:
            if not self.closed.is_set():
                self.capture()

    def capture(self):
        cameras = {}
        gdi = None
        initialized = False
        try:
            gdi = BackdropCapture()
            import numpy as np
            try:
                if comtypes is None:
                    raise ImportError('comtypes')
                import dxcam
                comtypes.CoInitialize()
                initialized = True
                # DXcam filters adapters without outputs. Use the same ordering as create().
                outputs = {
                    output.devicename.casefold(): (device_idx, output_idx)
                    for device_idx, device in enumerate(getattr(dxcam, '__factory').outputs)
                    for output_idx, output in enumerate(device)
                }
            except (ImportError, OSError, RuntimeError, AttributeError):
                outputs = {}
            use_gdi = not outputs
            cached_tiles = {}
            last_blit = 0.0
            while not self.closed.is_set():
                request = self.request
                if request is None:
                    self.wake.wait()
                    self.wake.clear()
                    continue
                start = time.perf_counter()
                origin, size, interval, regions, physical = request
                changed = False
                for name, bounds, target in (() if use_gdi else regions):
                    try:
                        if name not in cameras:
                            device_idx, output_idx = outputs[name]
                            cameras[name] = dxcam.create(device_idx, output_idx, output_color='BGRA',
                                                         processor_backend='numpy', backend='dxgi')
                            self.backend = 'dxgi'
                        frame = cameras[name].grab(region=bounds)
                    except (OSError, RuntimeError, KeyError, ValueError, comtypes.COMError):
                        # On hybrid GPUs use a native blit. Graphics Capture
                        # would put a capture indicator around the monitor.
                        use_gdi = True
                        self.backend = 'gdi'
                        break
                    if frame is not None:
                        frame[:, :, 3] = 255
                        cached_tiles[name] = (bounds, frame)
                        changed = True
                if changed and not use_gdi:
                    pixels = np.zeros((size, size, 4), np.uint8)
                    for name, bounds, target in regions:
                        cached = cached_tiles.get(name)
                        if cached is None or cached[0] != bounds:
                            continue
                        frame = cached[1]
                        x, y, width, height = target
                        if frame.shape[:2] != (height, width):
                            # Different per-monitor DPI at a display seam.
                            rows = np.arange(height) * frame.shape[0] // height
                            cols = np.arange(width) * frame.shape[1] // width
                            frame = frame[rows[:, None], cols]
                        pixels[y:y + height, x:x + width] = frame
                    self.latest, self.backend = (origin, size, pixels, start), 'dxgi'
                elif physical is not None and (
                        start - last_blit >= min(interval, 1 / 30) and
                        (self.latest is None or self.latest[0] != origin or start - self.latest[3] >= .12)):
                    last_blit = start
                    raw = gdi.read_bgra(*physical, size, size, include_layered=True)
                    if raw is not None:
                        pixels = np.frombuffer(raw, dtype=np.uint8).reshape(size, size, 4).copy()
                        pixels[:, :, 3] = 255
                        self.latest, self.backend = (origin, size, pixels, start), 'gdi'
                self.closed.wait(max(0, interval - (time.perf_counter() - start)))
        except Exception as error:
            self.error = str(error) or type(error).__name__
        finally:
            if gdi is not None:
                gdi.close()
            for camera in cameras.values():
                release_camera(camera)
            if initialized:
                comtypes.CoUninitialize()
