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
        self.bubble = EffectSwitch('Burbuja', lambda enabled: self.toggle_lens('Burbuja', enabled))
        self.particles = EffectSwitch('Partículas', self.toggle_particles)
        self.water = EffectSwitch('Estela de agua', lambda enabled: self.toggle_lens('Estela de agua', enabled),
                                  'Soltá el clic sobre el agua para lanzar una onda. Mantenelo para darle más fuerza.')
        box.addWidget(self.bubble)
        box.addWidget(self.particles)
        box.addWidget(self.water)
        self.resize(232 if attached else 248, self.sizeHint().height())
        if self.floating:
            self.setTabOrder(self.bubble, self.particles)
            self.setTabOrder(self.particles, self.water)
            self.setTabOrder(self.water, dismiss)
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
        lens = getattr(app, '_ciceron_overlay', None)
        name = lens.effect_name if lens is not None and lens.isVisible() else None
        self.bubble.update_state(name == self.bubble.text())
        self.water.update_state(name == self.water.text())
        self.particles.update_state(bool(getattr(app, '_ciceron_particles', [])))

    def toggle_lens(self, name, enabled):
        app = QApplication.instance()
        current = getattr(app, '_ciceron_overlay', None)
        if current is not None and (enabled or current.effect_name == name):
            current.close()
            app._ciceron_overlay = None
        if enabled:
            try:
                if name == 'Estela de agua':
                    from desktop_water import DesktopWaterTrail as Lens
                else:
                    from gpu_lens import DesktopBubble as Lens
                lens = Lens(dock_provider=self.dock_provider)
                lens.effect_name = name
                lens.start()
                app._ciceron_overlay = lens
            except (ImportError, OSError, RuntimeError) as error:
                QMessageBox.warning(self, f'{name} no disponible', str(error))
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


class EffectSwitch(QPushButton):
    def __init__(self, text, command, description=''):
        super().__init__(text)
        self.setObjectName('effectSwitch')
        self.setFixedHeight(34)
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.description = description
        self.clicked.connect(command)

    def update_state(self, active):
        self.setChecked(active)
        state = 'Activado' if active else 'Desactivado'
        self.setAccessibleDescription(state)
        self.setToolTip(f'{state}. {self.description}' if self.description else state)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if QApplication.instance().property('ciceronUIVersion') == 'v1':
            painter.setBrush(QColor('#2db47b' if self.isChecked() else '#e5656c'))
            painter.drawEllipse(QRectF(self.width() - 20, self.height() / 2 - 4, 8, 8))
            return
        track = QRectF(self.width() - 43, (self.height() - 18) / 2, 30, 18)
        painter.setBrush(QColor('#237b52' if self.isChecked() else '#727985'))
        painter.drawRoundedRect(track, 9, 9)
        painter.setBrush(QColor('#ffffff'))
        knob_x = track.right() - 15 if self.isChecked() else track.x() + 3
        painter.drawEllipse(QRectF(knob_x, track.y() + 3, 12, 12))
