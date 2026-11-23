"""Switches for Cicerón's desktop gadgets."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QHBoxLayout, QMessageBox, QPushButton, QVBoxLayout

from center_ui import GlassDialog, static_panel_title


class VisualDialog(GlassDialog):
    def __init__(self, parent=None, attached=False, dock_provider=None):
        super().__init__(parent, attached=attached)
        self.dock_provider = dock_provider
        self.setWindowTitle('Gadgets')
        self.floating = self.glass and not attached
        if self.floating:
            self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint |
                                Qt.WindowType.WindowStaysOnTopHint)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.set_live(False)
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 10, 12, 12)
        box.setSpacing(6)
        header = QHBoxLayout()
        header.setSpacing(12)
        title = static_panel_title('Gadgets')
        title.setMinimumHeight(32)
        header.addWidget(title, 1)
        if self.floating:
            dismiss = QPushButton('×')
            dismiss.setObjectName('quiet')
            dismiss.setAccessibleName('Cerrar Gadgets')
            dismiss.setFixedSize(30, 30)
            dismiss.setStyleSheet('QPushButton { min-height: 0; padding: 0; font-size: 19px; }')
            dismiss.setAutoDefault(False)
            dismiss.clicked.connect(self.reject)
            header.addWidget(dismiss, alignment=Qt.AlignmentFlag.AlignVCenter)
        box.addLayout(header)
        self.bubble = EffectSwitch('Burbuja', self.toggle_bubble)
        self.particles = EffectSwitch('Partículas', self.toggle_particles)
        self.ripples = EffectSwitch('Ondas', self.toggle_ripples)
        box.addWidget(self.bubble)
        box.addWidget(self.particles)
        box.addWidget(self.ripples)
        self.resize(232 if attached else 248, self.sizeHint().height())
        if self.floating:
            self.setTabOrder(self.bubble, self.particles)
            self.setTabOrder(self.particles, self.ripples)
            self.setTabOrder(self.ripples, dismiss)
            self.bubble.setFocus()
        self.sync()

    def set_live(self, live):
        super().set_live(live)
        if getattr(self, 'floating', False):
            self.setStyleSheet(self.styleSheet() + '\nQDialog { background: transparent; }')
            self.update()

    def paintEvent(self, event):
        if not self.floating:
            super().paintEvent(event)
        elif not self.live:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(QColor(33, 39, 51, 225) if self.dark else QColor(248, 249, 252, 229))
            painter.setPen(QPen(QColor(255, 255, 255, 175), 1))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 19, 19)

    def sync(self):
        app = QApplication.instance()
        bubble = getattr(app, '_ciceron_overlay', None)
        self.bubble.update_state(bubble is not None and bubble.isVisible())
        self.particles.update_state(bool(getattr(app, '_ciceron_particles', [])))
        self.ripples.update_state(getattr(app, '_ciceron_ripples', None) is not None)

    def toggle_bubble(self, enabled):
        app = QApplication.instance()
        if not enabled:
            current = getattr(app, '_ciceron_overlay', None)
            if current is not None:
                current.close()
            app._ciceron_overlay = None
        else:
            try:
                from gpu_lens import DesktopBubble
                bubble = DesktopBubble(dock_provider=self.dock_provider)
                bubble.start()
                app._ciceron_overlay = bubble
            except (ImportError, OSError, RuntimeError) as error:
                QMessageBox.warning(self, 'Burbuja no disponible', str(error))
        self.sync()


    def toggle_particles(self, enabled):
        from desktop_bubble import DesktopParticles
        app = QApplication.instance()
        if enabled:
            surface = DesktopParticles()
            app._ciceron_particles = [surface]
            surface.show()
        else:
            for surface in getattr(app, '_ciceron_particles', []):
                surface.close()
            app._ciceron_particles = []
        self.sync()

    def toggle_ripples(self, enabled):
        from desktop_bubble import DesktopRipples
        app = QApplication.instance()
        if enabled:
            app._ciceron_ripples = DesktopRipples()
            app._ciceron_ripples.show()
        elif getattr(app, '_ciceron_ripples', None) is not None:
            app._ciceron_ripples.close()
            app._ciceron_ripples = None
        self.sync()


class EffectSwitch(QPushButton):
    def __init__(self, text, command):
        super().__init__(text)
        self.setObjectName('effectSwitch')
        self.setFixedHeight(34)
        self.setCheckable(True)
        self.clicked.connect(command)

    def update_state(self, active):
        self.setChecked(active)
        state = 'Activado' if active else 'Desactivado'
        self.setAccessibleDescription(state)
        self.setToolTip(state)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        track = QRectF(self.width() - 43, (self.height() - 18) / 2, 30, 18)
        painter.setBrush(QColor('#237b52' if self.isChecked() else '#727985'))
        painter.drawRoundedRect(track, 9, 9)
        painter.setBrush(QColor('#ffffff'))
        knob_x = track.right() - 15 if self.isChecked() else track.x() + 3
        painter.drawEllipse(QRectF(knob_x, track.y() + 3, 12, 12))
