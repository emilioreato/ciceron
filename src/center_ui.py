"""The native Cicerón window and its shared appearance."""
from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient,
                           QPalette)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLayout,
                               QLineEdit, QPushButton, QScrollArea, QSizePolicy, QStyle, QStyleOptionButton, QStyleOptionComboBox, QVBoxLayout,
                               QWidget)

from animation_timing import DisplayAnimation


class ClearCheckBox(QCheckBox):
    """Keep the native checkbox behavior with a visible, understated indicator."""

    INDICATOR_SIZE = 14
    INDICATOR_SPACING = 8

    def content_geometry(self):
        # Leave room for the full antialiased stroke and the focus ring at each DPI.
        contents = self.contentsRect().adjusted(2, 2, -2, -2)
        size = max(0, min(self.INDICATOR_SIZE, contents.width(), contents.height()))
        indicator = QRect(0, 0, size, size)
        center_y = contents.center().y()
        if not self.text():
            indicator.moveCenter(contents.center())
            return indicator, QRect()

        if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
            indicator.moveRight(contents.right())
            text_rect = QRect(contents.left(), contents.top(),
                              max(0, indicator.left() - self.INDICATOR_SPACING - contents.left()),
                              contents.height())
        else:
            indicator.moveLeft(contents.left())
            text_left = indicator.right() + 1 + self.INDICATOR_SPACING
            text_rect = QRect(text_left, contents.top(),
                              max(0, contents.right() - text_left + 1), contents.height())
        indicator.moveCenter(QPoint(indicator.center().x(), center_y))
        return indicator, text_rect

    def sizeHint(self):
        margins = self.contentsMargins()
        text_width = self.fontMetrics().horizontalAdvance(self.text()) if self.text() else 0
        inner_width = self.INDICATOR_SIZE + 4 + (self.INDICATOR_SPACING + text_width if text_width else 0)
        inner_height = max(28, self.fontMetrics().height() + 4)
        preferred = QSize(inner_width + margins.left() + margins.right(),
                          inner_height + margins.top() + margins.bottom())
        native = super().sizeHint()
        return QSize(max(preferred.width(), native.width()), max(preferred.height(), native.height()))

    def hitButton(self, position):
        return self.contentsRect().contains(position)

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        indicator, text_rect = self.content_geometry()
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        checked = bool(option.state & QStyle.StateFlag.State_On)
        color_group = (QPalette.ColorGroup.Active if enabled and self.isActiveWindow() else
                       QPalette.ColorGroup.Inactive if enabled else QPalette.ColorGroup.Disabled)
        palette = option.palette
        text_color = palette.color(color_group, QPalette.ColorRole.WindowText)
        dark = text_color.lightness() > 128
        outline = QColor('#a5adbb' if dark else '#616b7a')
        pure = QApplication.instance().property('ciceronUIVersion') in ('v3', 'v4')
        if pure:
            outline = QColor('#aeaeae' if dark else '#646464')
        fill = QColor(('#383838' if dark else '#f5f5f5') if pure else ('#343943' if dark else '#f6f8fc'))
        if checked:
            monochrome = QApplication.instance().property('ciceronUIVersion') == 'v1'
            fill = QColor(('#666666' if dark else '#383838') if pure else
                          '#232323' if monochrome else '#315e9a')
        if not enabled:
            outline.setAlpha(155)
            fill.setAlpha(130)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(outline if not checked else fill, 1))
        painter.setBrush(fill)
        indicator_rect = QRectF(indicator).adjusted(.5, .5, -.5, -.5)
        radius = min(4, indicator_rect.width() / 4, indicator_rect.height() / 4)
        painter.drawRoundedRect(indicator_rect, radius, radius)
        if checked:
            pen = QPen(QColor('#ffffff'))
            pen.setWidthF(max(1.2, min(indicator.width(), indicator.height()) * 0.12))
            painter.setPen(pen)
            x, y = indicator.x(), indicator.y()
            width, height = indicator.width(), indicator.height()
            painter.drawLine(round(x + width * .22), round(y + height * .52),
                             round(x + width * .43), round(y + height * .72))
            painter.drawLine(round(x + width * .43), round(y + height * .72),
                             round(x + width * .78), round(y + height * .28))
        if not text_rect.isEmpty():
            alignment = Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter
            painter.setPen(text_color)
            painter.drawText(text_rect, alignment, self.text())
        if self.hasFocus():
            painter.setPen(QPen(outline, 1, Qt.PenStyle.DotLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(indicator).adjusted(-1, -1, 1, 1), 4, 4)
        painter.end()

class OptionalTimeField(QFrame):
    def __init__(self, toggle, editor):
        super().__init__()
        self.toggle, self.editor = toggle, editor
        self.setProperty('controlMaterial', True)
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 2, 6, 2)
        row.setSpacing(8)
        row.addWidget(toggle, 1)
        row.addWidget(editor)
        for control in (toggle, editor):
            control.setProperty('materialPart', True)
        toggle.toggled.connect(self.enable_editor_hit)
        self.enable_editor_hit(toggle.isChecked())

    def enable_editor_hit(self, enabled):
        self.editor.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not enabled)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self.toggle.isChecked():
            self.toggle.setChecked(True)
            self.editor.setFocus()
            self.editor.selectAll()
            event.accept()
            return
        super().mousePressEvent(event)


class PreferenceBox(QComboBox):
    def __init__(self):
        super().__init__()
        self.setObjectName('preference')

    def minimumSizeHint(self):
        # Keep controls usable in the narrow settings window while allowing
        # the currently selected value to elide until the popup is opened.
        size = super().minimumSizeHint()
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        minimum_text = self.fontMetrics().horizontalAdvance('M' * 6)
        minimum = self.style().sizeFromContents(
            QStyle.ContentsType.CT_ComboBox, option, QSize(minimum_text, size.height()), self)
        size.setWidth(min(size.width(), minimum.width()))
        return size

    def wheelEvent(self, event):
        event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        group = (QPalette.ColorGroup.Active if self.isEnabled() and self.isActiveWindow() else
                 QPalette.ColorGroup.Inactive if self.isEnabled() else QPalette.ColorGroup.Disabled)
        ink = option.palette.color(group, QPalette.ColorRole.ButtonText)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(ink, 1.6, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        center = QPointF(self.width() - 14, self.height() / 2)
        path = QPainterPath(center + QPointF(-3.5, -1.5))
        path.lineTo(center + QPointF(0, 2))
        path.lineTo(center + QPointF(3.5, -1.5))
        painter.drawPath(path)


def dark_mode(theme):
    return theme == 'dark' or (
        theme == 'system' and QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    )


UI_VERSIONS = {
    'v1': 'V1 · Sólido',
    'v2': 'V2 · Vidrio difuminado',
    'v3': 'V3 · Liquid Glass',
    'v4': 'V4 · Gaussian blur',
}
V3_CONTROL_RADIUS = 11
APP_CARD_IDENTITY_RADIUS = 12
CENTER_TAB_VERTICAL_PADDING = 6
CENTER_TAB_HORIZONTAL_PADDING = 12
CENTER_TAB_RADIUS = 9


class AppCardIdentity(QFrame):
    """Icon and copy form one visual surface within a library card."""
    def __init__(self, icon, title, detail):
        super().__init__()
        self.setObjectName('appCardIdentity')
        row = QHBoxLayout(self)
        row.setContentsMargins(9, 6, 10, 6)
        row.setSpacing(10)
        self.badge = QLabel()
        self.badge.setObjectName('appCardIcon')
        self.set_icon(icon)
        row.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignVCenter)
        text = QVBoxLayout()
        text.setSpacing(2)
        for label in (title, detail):
            policy = label.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
            label.setSizePolicy(policy)
            text.addWidget(label)
        detail.setWordWrap(True)
        row.addLayout(text, 1)

    def set_icon(self, icon):
        self.badge.setPixmap(icon.pixmap(30, 30))


def effect_switch_state_styles(selector, *, fill, ink, border, focus_border):
    """Keep the switch indicator as the only visual change when checked."""
    return f'''
        {selector}:enabled, {selector}:hover, {selector}:pressed, {selector}:checked {{
            background: {fill}; color: {ink}; border-color: {border};
        }}
        {selector}:focus, {selector}:hover:focus, {selector}:checked:focus {{
            border-color: {focus_border};
        }}
    '''


def clear_styles(scope='', light=False, frost_controls=False, live_controls=False):
    # Keep the shared stylesheet's spacing, target sizes and semantic roles.
    scope = (scope + ' ') if scope else ''
    def rule(selectors, properties):
        return ', '.join(scope + selector for selector in selectors.split(', ')) + ' { ' + properties + ' }'
    controls = 'QPushButton, QToolButton, QComboBox, QLineEdit, QAbstractSpinBox, QPlainTextEdit'
    material_label = 'QLabel[controlMaterial="true"]'
    label_color = '#252a32' if light else '#f0f2f6'
    form_surface = 'rgba(255,255,255,36)' if light else 'rgba(24,24,24,65)'
    form_rim = 'rgba(32,32,32,44)' if light else 'rgba(255,255,255,52)'
    control_surface = 'transparent' if live_controls else ('#ececec' if light else '#383838')
    control_border = 'rgba(32,32,32,45)' if light else 'rgba(255,255,255,55)'
    control_hover = 'rgba(0,0,0,29)' if live_controls and light else 'rgba(255,255,255,36)' if live_controls else (
        '#dedede' if light else '#4b4b4b')
    selected = control_hover
    control_ink = '#202731' if light else '#ffffff'
    placeholder = '#4a5564' if light else '#dadada'
    disabled = '#596374' if light else '#bcc2cc'
    styles = (
        rule('QWidget', 'color: #f8f9fc; font-family: "Segoe UI Variable Text", "Segoe UI";'),
        rule('QLabel, QLabel#muted, QLabel#sectionHeading, QLabel#heroTitle, QLabel#heroDetail',
             f'color: {label_color}; background: transparent;'),
        rule('QLabel#title[plainMaterial="true"]',
             f'color: {label_color}; background: transparent; border: none;'),
        rule('QCheckBox', f'color: {label_color}; background: transparent;'),
        rule('QFrame#configurationSection, QWidget[inlineForm="true"]',
             f'background: {form_surface}; border: 1px solid {form_rim}; border-radius: 12px;'),
        rule('QFrame#sidebar, QFrame#card, QFrame#timeCard, QFrame#centerTabs, QFrame#clockCard, QFrame#browserCard, QFrame#effectsCard, QFrame#notesCard, QFrame#appCard',
             'background: transparent; border-color: transparent;'),
        rule('QFrame#appCardIdentity', f'border-radius: {APP_CARD_IDENTITY_RADIUS}px; '
             f'background: {control_surface};'),
        rule(controls + ', QPushButton#primary, QPushButton#quiet, QPushButton#more, QPushButton#heroAction, QPushButton#destructive, QFrame#centerTabs QPushButton#nav, QFrame#appCard QPushButton',
             f'background: {control_surface}; color: {control_ink}; placeholder-text-color: {placeholder}; '
             f'border: 1px solid {control_border}; border-radius: {V3_CONTROL_RADIUS}px;'),
        rule(material_label, f'background: {control_surface}; color: {control_ink}; '
             f'border: 1px solid {control_border}; border-radius: {V3_CONTROL_RADIUS}px; padding: 5px 10px;'),
        rule('QFrame[controlMaterial="true"]', f'background: {control_surface}; '
             f'border: 1px solid {control_border}; border-radius: {V3_CONTROL_RADIUS}px;'),
        rule('QListWidget[controlMaterial="true"]', f'background: {control_surface}; color: {control_ink};'),
        rule('QFrame#clockCard QLabel, QFrame#browserCard QLabel, QFrame#effectsCard QLabel, QFrame#appCard QLabel',
             f'color: {label_color};'),
        rule('QFrame#appCard QPushButton#more', f'color: {control_ink};'),
        rule('QTabWidget#assistantTabs QTabBar::tab',
             f'background: {control_surface}; color: {control_ink}; border-color: {control_border};'),
        rule('QTabWidget#assistantTabs QTabBar::tab:selected', f'background: {selected}; color: {control_ink};'),
        rule('QPushButton#primary, QFrame#centerTabs QPushButton#nav:checked', f'background: {selected};'),
        rule('QPushButton:hover, QPushButton#quiet:hover, QPushButton#primary:hover',
             f'background: {control_hover}; border-color: {control_border};'),
        rule('QPushButton:checked, QPushButton:pressed', f'background: {selected}; color: {label_color};'),
        rule('QPushButton#destructive:enabled', f'color: {"#8d2936" if light else "#ffbdc6"};'),
        rule('QPushButton:disabled, QPushButton#destructive:disabled, QComboBox:disabled, QAbstractSpinBox:disabled',
             f'background: {control_surface}; color: {disabled};'),
        rule('QPushButton:focus, QPushButton#quiet:focus, QPushButton#primary:focus, QComboBox:focus, QLineEdit:focus, QAbstractSpinBox:focus',
             f'border-color: {"#516b93" if light else "#9baccc"};'),
        rule('QCalendarWidget, QCalendarWidget QWidget#qt_calendar_navigationbar, QCalendarWidget QAbstractItemView', 'background: rgba(30,30,30,135); color: white; alternate-background-color: transparent;'),
        rule('QMenu, QComboBox QAbstractItemView', 'background: #363636; color: #fafafa;'),
    )
    # The banner always paints a dark blue surface, regardless of the desktop
    # tone used by the surrounding Liquid Glass controls.
    styles += (
        rule('QFrame#centerTabs QPushButton#nav',
             f'padding: {CENTER_TAB_VERTICAL_PADDING}px {CENTER_TAB_HORIZONTAL_PADDING}px; '
             f'border-radius: {CENTER_TAB_RADIUS}px;'),
        rule('QFrame#libraryBanner QLabel#heroTitle', 'color: #ffffff;'),
        rule('QFrame#libraryBanner QLabel#heroDetail', 'color: #e3eaff;'),
        rule('QFrame#libraryBanner QPushButton#heroAction',
             'background: rgba(20,31,51,70); border-color: rgba(240,246,255,120);'),
        rule('QFrame#libraryBanner QPushButton#heroAction, '
             'QFrame#libraryBanner QPushButton#heroAction:hover, '
             'QFrame#libraryBanner QPushButton#heroAction:focus, '
             'QFrame#libraryBanner QPushButton#heroAction:checked, '
             'QFrame#libraryBanner QPushButton#heroAction:disabled', 'color: #ffffff;'),
        rule('QFrame#libraryBanner QPushButton[searchTrigger="true"]',
             'background: rgba(246,249,255,190); border-color: rgba(255,255,255,190);'),
    )
    styles += (effect_switch_state_styles(
        scope + 'QPushButton#effectSwitch', fill=control_surface, ink=control_ink,
        border=control_border, focus_border='#737373' if light else '#a3a3a3'),)
    return '\n'.join(styles) + timer_button_styles(scope.strip(), dark=not light, pure=True, live=live_controls)


def timer_button_styles(scope='', *, dark=False, monochrome=False, pure=False, live=False):
    if monochrome:
        return ''
    root = (scope + ' ' if scope else '') + 'QWidget[timerForm="true"] '
    actions = [root + 'QPushButton' + role for role in ('', '#primary', '#quiet', '#destructive')]
    fill, ink, rim, hover, muted = (
        ('#343942', '#f5f6f8', '#626a78', '#494f5a', '#adb3bf') if dark else
        ('#e9eef5', '#222b38', '#b4becd', '#dce5f1', '#596575'))
    if pure:
        ink = '#ffffff' if dark else '#202020'
        fill = 'transparent' if live else '#383838' if dark else '#ececec'
        rim = 'rgba(255,255,255,60)' if dark else 'rgba(0,0,0,52)'
        hover = 'rgba(255,255,255,31)' if dark else 'rgba(0,0,0,24)'
        muted = '#c8c8c8' if dark else '#525252'
        actions += [root + selector for selector in ('QLineEdit', 'QAbstractSpinBox', 'QCheckBox',
                                                       'QLabel[controlMaterial="true"]')]
    selectors = ', '.join(actions)
    interactive = ', '.join(action + state for action in actions for state in (':hover:enabled', ':pressed:enabled'))
    disabled = ', '.join(action + ':disabled' for action in actions)
    focused = ', '.join(action + ':focus' for action in actions)
    return f'''
        {selectors} {{ background: {fill}; color: {ink}; border: 1px solid {rim};
                        border-radius: 9px; padding: 5px 10px; }}
        {interactive} {{ background: {hover}; }}
        {disabled} {{ color: {muted}; }}
        {focused} {{ border-color: {'#bcbcbc' if dark else '#696969'}; }}
        {root}QPushButton#destructive:enabled {{ color: {'#ffc1c5' if dark else '#972e3d'}; }}
        {root}QLineEdit, {root}QAbstractSpinBox, {root}QCheckBox {{ font-weight: 500; }}
        {root}QCheckBox[plainMaterial="true"], {root}QCheckBox[materialPart="true"],
        {root}QAbstractSpinBox[materialPart="true"], {root}QAbstractSpinBox[materialPart="true"]:disabled {{
            background: transparent; border-color: transparent;
        }}
    '''


def stylesheet(dark=False, glass=True, monochrome=False, neutral=False):
    if neutral and dark:
        ink, muted, base, field, stroke, accent = '#f7f7f7', '#ededed', '#252525', '#353535', '#a7a7a7', '#ffffff'
        surface, highlight, pressed, danger = '#303030', '#454545', '#555555', '#ffb4bd'
        primary, primary_hover, primary_ink = '#eeeeee', '#ffffff', '#191919'
    elif monochrome:
        ink, muted, base, field, stroke, accent = '#202020', '#5b5b5b', '#ffffff', '#ffffff', '#bcbcbc', '#111111'
        surface, highlight, pressed, danger = '#ffffff', '#e9e9e9', '#dcdcdc', '#a12840'
        primary, primary_hover, primary_ink = '#111111', '#303030', '#ffffff'
    elif neutral:
        ink, muted, base, field, stroke, accent = '#242424', '#555555', '#fafafa', '#ffffff', '#bcbcbc', '#343434'
        surface, highlight, pressed, danger = '#ffffff', '#eeeeee', '#e0e0e0', '#8b3030'
        primary, primary_hover, primary_ink = '#343434', '#252525', '#ffffff'
    elif dark:
        ink, muted, base, field, stroke, accent = '#fafafa', '#e1e1e1', '#242424', '#363636', '#888888', '#e0e0e0'
        surface = 'rgba(50, 50, 50, 188)' if glass else '#303030'
        highlight, pressed, danger = '#474747', '#595959', '#ffb4bd'
        primary, primary_hover, primary_ink = '#dddddd', '#eeeeee', '#212121'
    else:
        ink, muted, base, field, stroke, accent = '#131e33', '#35415a', '#f0f4fc', '#ffffff', '#8296ba', '#183f82'
        surface = 'rgba(255, 255, 255, 171)' if glass else '#ffffff'
        highlight, pressed, danger = '#eaf1ff', '#dce9ff', '#a12840'
        primary, primary_hover, primary_ink = '#265ebc', '#1c50ab', '#ffffff'
    rim = 'rgba(220, 220, 220, 80)' if dark else 'rgba(255, 255, 255, 250)'
    button_fill = '#111111' if monochrome else (
        f'qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {field},stop:1 {surface})'
        if glass else field
    )
    button_ink = '#ffffff' if monochrome else ink
    styles = f"""
    QWidget {{ color: {ink}; font-family: "Segoe UI Variable Text", "Segoe UI"; font-size: 14px; }}
    QDialog, QMenu, QCalendarWidget {{ background: {base}; }}
    QLabel {{ background: transparent; }}
    QLabel#title {{ font-size: 34px; font-weight: 650; }}
    QDialog QLabel#title {{ font-size: 26px; }}
    QLabel#heading {{ font-size: 16px; font-weight: 650; }}
    QLabel#sectionHeading {{ font-size: 13px; font-weight: 650; color: {muted}; }}
    QLabel#muted {{ color: {muted}; }}
    QLabel#heroTitle {{ color: white; font-size: 31px; font-weight: 650; }}
    QLabel#heroDetail {{ color: #e3eaff; font-size: 14px; }}
    QLabel#brand {{ font-size: 21px; font-weight: 650; }}
    QFrame#sidebar, QFrame#card, QFrame#timeCard, QFrame#clockCard, QFrame#browserCard,
    QFrame#effectsCard, QFrame#notesCard, QFrame#appCard {{
        background: {surface}; border: 1px solid {rim}; border-radius: 20px;
    }}
    QFrame#timeCard {{ border-color: {stroke}; }}
    QFrame#configurationSection, QWidget[inlineForm="true"] {{
        background: {surface}; border: 1px solid {rim}; border-radius: 12px;
    }}
    QFrame[sectionDivider="true"] {{ border-top: 1px solid {rim}; }}
    QPushButton {{
        background: {button_fill}; color: {button_ink}; border: 1px solid {stroke}; border-radius: 14px;
        padding: 7px 14px; min-height: 18px; font-weight: 550;
    }}
    QFrame#configurationSection QPushButton {{ padding: 5px 10px; }}
    QPushButton:hover {{ background: {highlight}; border-color: {accent}; }}
    QPushButton:pressed {{ background: {pressed}; }}
    QPushButton:checked {{ background: {pressed}; }}
    QPushButton:focus, QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QTimeEdit:focus, QPlainTextEdit:focus {{
        border: 1px solid {accent};
    }}
    QPushButton:disabled, QComboBox:disabled {{ color: {muted}; background: transparent; }}
    QPushButton#primary {{ background: {primary}; color: {primary_ink}; border: 1px solid {primary}; }}
    QPushButton#primary:hover {{ background: {primary_hover}; }}
    QPushButton#quiet, QPushButton#more {{ background: transparent; border-color: transparent; }}
    QPushButton#quiet:hover, QPushButton#more:hover {{ background: {highlight}; }}
    QPushButton#quiet:focus, QPushButton#more:focus {{ border-color: {accent}; }}
    QFrame#centerTabs {{ background: {surface}; border: 1px solid {rim}; border-radius: 13px; }}
    QFrame#centerTabs QPushButton#nav {{ padding: {CENTER_TAB_VERTICAL_PADDING}px {CENTER_TAB_HORIZONTAL_PADDING}px; border-radius: {CENTER_TAB_RADIUS}px; background: transparent; border: 1px solid transparent; }}
    QFrame#centerTabs QPushButton#nav:hover {{ background: {highlight}; }}
    QFrame#centerTabs QPushButton#nav:checked {{ color: {accent}; background: {pressed}; font-weight: 650; }}
    QFrame#centerTabs QPushButton#nav:focus {{ border-color: {accent}; }}
    QPushButton#more {{ padding: 4px 10px; font-size: 18px; }}
    QPushButton#more::menu-indicator {{ width: 0; }}
    QPushButton#destructive {{ color: {danger}; }}
    QPushButton#destructive:disabled {{ color: {muted}; }}
    QPushButton#heroAction {{ color: white; background: rgba(233,240,255,40); border-color: rgba(233,240,255,125); }}
    QPushButton#heroAction:hover, QPushButton#heroAction:focus {{ background: rgba(233,240,255,75); }}
    QLineEdit, QComboBox, QDateEdit, QTimeEdit, QPlainTextEdit, QListWidget {{
        background: {field}; color: {ink}; placeholder-text-color: {muted};
        border: 1px solid {stroke}; border-radius: 11px; padding: 7px 10px; min-height: 19px;
    }}
    QTimeEdit:disabled {{ color: {muted}; background: {base}; }}
    QComboBox QAbstractItemView, QListWidget {{ color: {ink}; background: {field}; selection-background-color: {pressed}; selection-color: {ink}; }}
    QTabWidget#assistantTabs::pane {{ border: none; }}
    QTabWidget#assistantTabs QTabBar::tab {{
        background: {button_fill}; color: {button_ink}; border: 1px solid {stroke};
        border-radius: 9px; margin-right: 5px; padding: 5px 12px; font-weight: 550;
    }}
    QTabWidget#assistantTabs QTabBar::tab:selected {{ background: {primary}; color: {primary_ink}; }}
    QPushButton#effectSwitch {{ text-align: left; padding-left: 12px; padding-right: 56px; }}
    QComboBox#preference {{ padding: 5px 27px 5px 9px; }}
    QComboBox#preference::drop-down {{ width: 25px; border: 0; background: transparent; }}
    QComboBox#preference::down-arrow {{ image: none; width: 0; height: 0; }}
    QCheckBox {{ spacing: 8px; padding: 3px 0; }}
    QScrollArea {{ border: 0; background: transparent; }}
    QWidget#pageViewport, QWidget#pageContent, QStackedWidget {{ background: transparent; }}
    QScrollBar:vertical {{ width: 9px; background: transparent; margin: 2px; }}
    QScrollBar::handle:vertical {{ min-height: 28px; border-radius: 3px; background: {stroke}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollArea#centerPage QScrollBar:vertical {{ width: 5px; margin: 3px 0; }}
    QScrollArea#centerPage QScrollBar::handle:vertical {{ min-height: 24px; border-radius: 2px; }}
    QScrollArea#centerPage QScrollBar::handle:vertical:hover {{ background: {accent}; }}
    QScrollArea#centerPage QScrollBar::handle:vertical:disabled,
    QScrollArea#centerPage QScrollBar::add-page:vertical,
    QScrollArea#centerPage QScrollBar::sub-page:vertical {{ background: transparent; }}
    QMenu {{ border: 1px solid {stroke}; border-radius: 12px; padding: 5px; }}
    QMenu::item {{ padding: 7px 20px; border-radius: 7px; }}
    QMenu::item:selected {{ color: {ink}; background: {pressed}; }}
    QMenu::item:disabled {{ color: {muted}; }}
    """
    if not monochrome:
        styles += """
        QFrame#clockCard, QFrame#browserCard, QFrame#effectsCard, QFrame#appCard { border-radius: 14px; }
        QFrame#clockCard { background: qlineargradient(x1:0,y1:1,x2:1,y2:0,stop:0 #244567, stop:1 #3a6082); }
        QFrame#browserCard { background: qlineargradient(x1:0,y1:1,x2:1,y2:0,stop:0 #285451, stop:1 #3b6864); }
        QFrame#effectsCard { background: qlineargradient(x1:0,y1:1,x2:1,y2:0,stop:0 #4e3b66, stop:1 #694e7c); }
        QFrame#appCard { background: qlineargradient(x1:0,y1:1,x2:1,y2:0,stop:0 #293956, stop:1 #455678); }
        QFrame#clockCard QLabel, QFrame#browserCard QLabel, QFrame#effectsCard QLabel, QFrame#appCard QLabel { color: #f7f7fa; }
        QWidget QFrame#appCard QPushButton { color: #f7f7fa; background: rgba(233,240,255,40); border-color: rgba(233,240,255,125); }
        QFrame#appCard QPushButton#more { color: #f7f7fa; background: transparent; }
        QFrame#appCard QPushButton:hover, QFrame#appCard QPushButton#more:hover,
        QFrame#appCard QPushButton:focus, QFrame#appCard QPushButton#more:focus { background: rgba(233,240,255,75); }
        """
    else:
        styles += """
        QLabel#heroTitle { color: #242424; }
        QLabel#heroDetail { color: #555555; }
        """
    if glass:
        control_outline = 'rgba(211, 224, 255, 110)' if dark else 'rgba(40, 61, 102, 100)'
        styles += f"""
        QWidget#liveWindow QFrame#sidebar, QWidget#liveWindow QFrame#card,
        QWidget#liveWindow QFrame#timeCard,
        QWidget#liveWindow QPushButton, QWidget#liveWindow QLineEdit, QWidget#liveWindow QComboBox,
        QWidget#liveWindow QAbstractSpinBox, QWidget#liveWindow QPlainTextEdit {{
            background: transparent; border-color: transparent; color: {ink};
        }}
        QWidget#liveWindow QPushButton, QWidget#liveWindow QLineEdit, QWidget#liveWindow QComboBox,
        QWidget#liveWindow QAbstractSpinBox, QWidget#liveWindow QPlainTextEdit {{
            border-color: {control_outline};
        }}
        QWidget#liveWindow QPushButton#primary, QWidget#liveWindow QPushButton#nav:checked {{
            color: {accent}; font-weight: 650;
        }}
        QWidget#liveWindow QPushButton#destructive:enabled {{ color: {danger}; }}
        QWidget#liveWindow QPushButton:disabled, QWidget#liveWindow QComboBox:disabled,
        QWidget#liveWindow QAbstractSpinBox:disabled {{ color: {muted}; }}
        QWidget#liveWindow QPushButton:focus, QWidget#liveWindow QLineEdit:focus, QWidget#liveWindow QComboBox:focus {{
            border-color: {accent};
        }}
        QWidget#liveWindow QLabel#heroTitle, QWidget#liveWindow QLabel#heroDetail {{
            color: {ink};
        }}
        """
    styles += '''
        '''
    styles += '''
            QPushButton#destructive { background: #ffeded; color: #8f242c; border: 1px solid #e9aab0; }
            QPushButton#destructive:hover, QPushButton#destructive:focus { border-color: #a94b53; }
            QPushButton#destructive:disabled { background: #eaeaea; color: #555555; border-color: transparent; }
        '''
    styles += f'''
                QCalendarWidget QWidget {{ font-size: 12px; }}
                QCalendarWidget QWidget#qt_calendar_navigationbar {{ background: {surface}; }}
                QCalendarWidget QToolButton {{ background: transparent; color: {ink}; border: 0; padding: 3px; }}
                QCalendarWidget QToolButton:hover {{ background: {highlight}; }}
                QCalendarWidget QAbstractItemView {{
                    background: {field}; color: {ink}; alternate-background-color: {surface};
                    selection-background-color: {primary}; selection-color: {primary_ink};
                }}
            '''
    if monochrome:
        styles += """
            QPushButton#quiet, QPushButton#more, QPushButton#heroAction, QPushButton#destructive {
                background: #111111; color: #ffffff; border-color: #111111;
            }
            QPushButton#quiet:hover, QPushButton#more:hover, QPushButton#heroAction:hover,
            QPushButton#destructive:hover { background: #303030; border-color: #303030; }
            QFrame#centerTabs QPushButton#nav { color: #202020; background: transparent; }
            QFrame#centerTabs QPushButton#nav { padding: 4px 8px; min-height: 22px; }
            QPushButton#effectSwitch { padding-left: 11px; padding-right: 27px; }
            QFrame#centerTabs QPushButton#nav:checked {
                color: #ffffff; background: #111111; border-color: #111111;
            }
        """
    else:
        # The dark painted banner owns its contrast, including while the
        # surrounding live-material window switches to dark desktop ink.
        styles += """
            QFrame#libraryBanner QLabel#heroTitle { color: #ffffff; }
            QFrame#libraryBanner QLabel#heroDetail { color: #e3eaff; }
            QFrame#libraryBanner QPushButton#heroAction,
            QFrame#libraryBanner QPushButton#heroAction:hover,
            QFrame#libraryBanner QPushButton#heroAction:focus,
            QFrame#libraryBanner QPushButton#heroAction:checked { color: #ffffff; }
        """
    if glass and not monochrome:
        styles += f'''
            QLabel[controlMaterial="true"] {{
                background: {primary}; color: {primary_ink}; border-radius: 14px; padding: 5px 10px;
            }}
        '''
    styles += effect_switch_state_styles(
        'QPushButton#effectSwitch', fill=button_fill, ink=button_ink,
        border=stroke, focus_border='#a3a3a3' if dark or monochrome else '#737373')
    return styles + f'''
        QFrame[controlMaterial="true"] {{
            background: {surface}; border: 1px solid {stroke}; border-radius: 11px;
        }}
    ''' + timer_button_styles(dark=dark, monochrome=monochrome)


class LiveMaterial:
    def init_material(self):
        self.dark = False
        self.glass = True
        self.transparency = 0.0
        self.live = False
        self.material = None
        self.material_changed = None

    def enable_material(self, enabled, dark, *, opening=False):
        if self.property('dockEmbedded'):
            return
        if enabled and self.material is None:
            try:
                from window_glass import GlassBackdrop
                self.material = GlassBackdrop(self, self.set_live)
                self.material.floating_panel = getattr(self, 'floating', False)
            except (ImportError, OSError):
                return
        if self.material is not None:
            self.material.pure = bool(self.property('pureGlass'))
            self.material.dark = dark
            self.material.transparency = self.transparency
            if enabled and self.isVisible():
                self.material.start(opening=opening)
            elif not enabled:
                self.material.stop()

    def has_light_glass(self):
        return bool(self.live and self.material is not None and self.material.light)

    def set_live(self, live, *, extra_style=''):
        self.live = live
        self.setObjectName('liveWindow' if live else '')
        if self.material_changed:
            self.material_changed()
        else:
            light = self.has_light_glass()
            style = stylesheet(self.dark and not light, self.glass)
            if self.property('pureGlass'):
                style += clear_styles('QWidget#liveWindow' if live else '', light=light,
                                      frost_controls=self.property('frostControls'), live_controls=live)
            self.setStyleSheet(style + extra_style)

    def showEvent(self, event):
        super().showEvent(event)
        if self.glass:
            self.enable_material(True, self.dark, opening=True)

    def hideEvent(self, event):
        if self.material is not None:
            self.material.stop()
        super().hideEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and not self.isMinimized() and self.glass:
            self.enable_material(True, self.dark)


class GlassDialog(LiveMaterial, QDialog):
    def __init__(self, parent=None, *, attached=False):
        super().__init__(parent)
        self.init_material()
        self.setProperty('dockEmbedded', attached)
        owner = parent.window() if parent else None
        self.glass = bool(getattr(owner, 'glass', False))
        pure = bool(QApplication.instance().property('pureGlass'))
        self.setProperty('pureGlass', pure)
        self.glass = self.glass or pure
        if pure and not attached:
            self.setWindowOpacity(0.995)
        self.dark = getattr(owner, 'dark', False)
        self.transparency = getattr(owner, 'transparency', 0.0)


class ExpandableDialog(GlassDialog):
    """Resize down from the existing form when its options are revealed."""
    preferred_size_changed = Signal()

    def __init__(self, parent=None, *, attached=False):
        super().__init__(parent, attached=attached)
        self.content_resize = DisplayAnimation(self, self.resize, 185, QEasingCurve.Type.OutCubic)

    def primary_layout(self, spacing):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(0)
        primary = QWidget(self)
        primary.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(primary)
        layout.setContentsMargins(0, 0, 0, 8)
        layout.setSpacing(spacing)
        outer.addWidget(primary)
        return layout

    def resize_to_contents(self, *, expanded=None):
        if expanded is not None:
            self.setProperty('optionsExpanded', expanded)
        layout = self.layout()
        layout.invalidate()
        layout.activate()
        if self.property('dockEmbedded'):
            self.preferred_size_changed.emit()
            return
        height = layout.totalHeightForWidth(self.width()) if layout.hasHeightForWidth() else self.sizeHint().height()
        target = QSize(self.width(), height)
        self.content_resize.stop()
        if self.isVisible() and self.size() != target:
            self.content_resize.start(self.size(), target)

    def showEvent(self, event):
        layout = self.layout()
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        if not self.property('dockEmbedded'):
            # A temporary small height clips the new section as the window grows.
            layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        super().showEvent(event)

    def hideEvent(self, event):
        if self.content_resize.running:
            self.content_resize.stop()
            self.resize(self.content_resize.target)
        super().hideEvent(event)


class InlineOptions(QWidget):
    """Let the form reveal its options in the space below the main actions."""
    def __init__(self, parent, name):
        super().__init__(parent)
        self.setObjectName(name)
        self.body = QWidget(self)
        self.body.setProperty('inlineForm', True)
        self.body.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.body.installEventFilter(self)
        self.fields = QVBoxLayout(self.body)
        self.fields.setContentsMargins(10, 10, 10, 10)
        self.fields.setSpacing(8)
        margins = parent.layout().contentsMargins()
        self.resize(max(1, parent.width() - margins.left() - margins.right()), 0)

    def minimumSizeHint(self):
        return QSize(self.body.minimumSizeHint().width(), 0)

    def sizeHint(self):
        size = self.body.sizeHint()
        size.setHeight(self.heightForWidth(self.width()))
        return size

    def heightForWidth(self, width):
        if self.fields.hasHeightForWidth():
            return self.fields.totalHeightForWidth(width)
        return self.body.sizeHint().height()

    def resizeEvent(self, event):
        self.body.resize(self.width(), self.heightForWidth(self.width()))
        if event.oldSize().width() != self.width():
            self.updateGeometry()
        super().resizeEvent(event)

    def eventFilter(self, watched, event):
        if watched is self.body and event.type() == QEvent.Type.LayoutRequest:
            self.body.resize(self.width(), self.heightForWidth(self.width()))
            self.updateGeometry()
        return super().eventFilter(watched, event)


class CenterWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.monochrome = False
        self.dark = False
        self.glass = True
        self.transparency = 0.0

    def paintEvent(self, event):
        if self.property('dockEmbedded'):
            return
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#ffffff' if self.monochrome else (
            '#222222' if self.dark else '#edf2fb')))
        if not self.glass:
            return
        width, height = self.width(), self.height()
        spots = (
            (.10, .12, .66, '#3a3a3a' if self.dark else '#b9cef5'),
            (.94, .10, .70, '#333333' if self.dark else '#dcd1f4'),
            (.83, 1.0, .65, '#303030' if self.dark else '#c1e4e8'),
        )
        for x, y, radius, color in spots:
            glow = QRadialGradient(QPointF(width * x, height * y), width * radius)
            glow.setColorAt(0, QColor(color))
            glow.setColorAt(1, QColor(0, 0, 0, 0))
            painter.fillRect(self.rect(), glow)


class LibrarySearch(QWidget):
    def __init__(self, icon):
        super().__init__()
        self.setFixedHeight(32)
        self.actions_strip = QWidget(self)
        self.actions_strip.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.buttons = QHBoxLayout(self.actions_strip)
        self.buttons.setContentsMargins(0, 0, 0, 0)
        self.buttons.setSpacing(6)
        self.buttons.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.editor = QLineEdit(placeholderText='Buscar aplicaciones')
        self.editor.setObjectName('heroSearch')
        self.editor.setProperty('materialPart', True)
        self.editor.setAccessibleName('Buscar aplicaciones')
        self.editor.setClearButtonEnabled(True)
        self.editor.setMaximumWidth(0)
        self.editor.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.toggle = QPushButton(icon, '')
        self.toggle.setObjectName('heroAction')
        self.toggle.setProperty('searchTrigger', True)
        self.toggle.setProperty('materialPart', True)
        self.toggle.setAccessibleName('Buscar aplicaciones')
        self.toggle.setToolTip('Buscar aplicaciones')
        self.toggle.setCheckable(True)
        self.toggle.setFixedSize(40, 30)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.actions_strip, 1)
        row.addWidget(self.editor, 1)
        row.addSpacing(7)
        row.addWidget(self.toggle)
        self.progress = 0.0
        self.outside_press = False
        self.dismiss = QTimer(self, singleShot=True)
        self.dismiss.timeout.connect(lambda: self.toggle.setChecked(False))
        self.editor.hide()
        self.animation = DisplayAnimation(self, self.set_progress, 160, QEasingCurve.Type.OutCubic)
        self.animation.finished.connect(self.finish)
        self.toggle.toggled.connect(self.set_open)

    def set_open(self, opened):
        app = QApplication.instance()
        self.dismiss.stop()
        self.outside_press = False
        self.actions_strip.setEnabled(not opened)
        self.editor.setEnabled(opened)
        if opened:
            self.editor.show()
            self.editor.setFocus()
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)
            self.actions_strip.show()
            self.editor.clearFocus()
            self.editor.clear()
        self.animation.start(self.progress, float(opened))

    def set_progress(self, progress):
        self.progress = progress
        available = max(0, self.contentsRect().width() - self.toggle.width() - 7)
        search = round(available * progress)
        self.editor.setMaximumWidth(search)
        self.actions_strip.setMaximumWidth(available - search)

    def finish(self):
        if self.toggle.isChecked():
            self.actions_strip.hide()
        else:
            self.editor.hide()

    def resizeEvent(self, event):
        self.set_progress(self.progress)
        super().resizeEvent(event)

    def hideEvent(self, event):
        self.toggle.setChecked(False)
        self.animation.stop()
        self.set_progress(0.0)
        self.finish()
        super().hideEvent(event)

    def eventFilter(self, widget, event):
        if event.type() == QEvent.Type.MouseButtonPress and isinstance(widget, QWidget):
            self.outside_press = not any(widget is control or control.isAncestorOf(widget)
                                         for control in (self.editor, self.toggle))
        elif event.type() == QEvent.Type.MouseButtonRelease and self.outside_press:
            self.outside_press = False
            # Deliver the click before clearing the filter can replace its target card.
            self.dismiss.start(0)
        elif (event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress) and
              event.key() == Qt.Key.Key_Escape and isinstance(widget, QWidget) and
              widget.window() is self.window()):
            event.accept()
            if event.type() == QEvent.Type.KeyPress:
                self.toggle.setChecked(False)
                self.toggle.setFocus()
            return True
        return False


class LibraryBanner(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(116)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.glass = True
        self.setObjectName('libraryBanner')

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        outline = QPainterPath()
        outline.addRoundedRect(bounds, 25, 25)
        painter.setClipPath(outline)
        width, height = self.width(), self.height()
        backdrop = QLinearGradient(0, height, width, 0)
        backdrop.setColorAt(0, QColor('#163458'))
        backdrop.setColorAt(.58, QColor('#23365e'))
        backdrop.setColorAt(1, QColor('#545794'))
        painter.fillRect(bounds, backdrop if self.glass else QColor('#ededed'))
        if self.glass:
            self.draw_glass(painter, width, height)
        painter.setClipping(False)
        painter.setPen(QPen(QColor(221, 233, 255, 130) if self.glass else QColor('#c8c8c8'), 1))
        painter.drawPath(outline)

    @staticmethod
    def draw_glass(painter, width, height):
        glow = QRadialGradient(QPointF(width * .87, height * .61), height * 1.2)
        glow.setColorAt(0, QColor(96, 190, 241, 150))
        glow.setColorAt(1, QColor(96, 190, 241, 0))
        painter.fillRect(QRectF(0, 0, width, height), glow)
        for index in range(3):
            wave = QPainterPath()
            x = width * .54 + 29 * index
            wave.moveTo(x - 17, height + 24)
            wave.cubicTo(x + 131, height * .70, x - 59, height * .35, x + 105, -16)
            wave.cubicTo(x + 176, -55, width + 115, height * .47, width + 5, height + 22)
            wave.closeSubpath()
            tint = QLinearGradient(x - 20, height, width + 8, 0)
            tint.setColorAt(0, QColor(114, 191, 252, 8))
            tint.setColorAt(.28, QColor(138, 223, 255, 135))
            tint.setColorAt(.57, QColor(182, 168, 255, 44))
            tint.setColorAt(.82, QColor(229, 242, 255, 150))
            tint.setColorAt(1, QColor(153, 199, 255, 38))
            painter.fillPath(wave, tint)
            painter.setPen(QPen(QColor(220, 245, 255, 140 - index * 25), 1.2))
            painter.drawPath(wave)


def panel(name, text, parent=None):
    label = QLabel(text, parent)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def static_panel_title(text):
    title = panel('title', text)
    title.setProperty('plainMaterial', True)
    title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    title.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
    title.setMinimumHeight(36)
    return title


class SmoothWheelScroll(DisplayAnimation):
    def __init__(self, area, step):
        bar = area.verticalScrollBar()
        super().__init__(area, bar.setValue, 160, QEasingCurve.Type.OutCubic)
        self.bar = bar
        bar.setSingleStep(step)
        bar.actionTriggered.connect(self.stop)
        bar.rangeChanged.connect(self.stop)
        bar.sliderPressed.connect(self.stop)

    def handle(self, event):
        bar = self.bar
        pixels = event.pixelDelta().y()
        angle = event.angleDelta().y()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier or bar.maximum() == bar.minimum():
            event.ignore()
            return True
        if pixels or event.phase() != Qt.ScrollPhase.NoScrollPhase:
            self.stop()
            if not pixels:
                return False
            bar.setValue(bar.value() - pixels)
            event.accept()
            return True
        if not angle:
            event.ignore()
            return True
        current = bar.value()
        target = self.target if self.running else current
        if (target - current) * angle > 0:
            target = current
        steps = QApplication.styleHints().wheelScrollLines()
        destination = round(target - angle / 120 * bar.singleStep() * steps)
        destination = max(bar.minimum(), min(bar.maximum(), destination))
        self.stop()
        if destination != current:
            self.start(current, destination)
        event.accept()
        return True


class CenterPage(QScrollArea):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('centerPage')
        self.wheel_animation = SmoothWheelScroll(self, 22)

    def hideEvent(self, event):
        self.wheel_animation.stop()
        super().hideEvent(event)

    def wheelEvent(self, event):
        if not self.wheel_animation.handle(event):
            super().wheelEvent(event)


def scrolled_page(parent):
    scroll = CenterPage(parent)
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
    scroll.viewport().setObjectName('pageViewport')
    scroll.viewport().setAutoFillBackground(False)
    contents = QWidget()
    contents.setObjectName('pageContent')
    layout = QVBoxLayout(contents)
    layout.setContentsMargins(0, 0, 5, 4)
    layout.setSpacing(8)
    layout.setAlignment(Qt.AlignmentFlag.AlignTop)
    scroll.setWidget(contents)
    contents.setAutoFillBackground(False)
    return scroll, layout
