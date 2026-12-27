"""The Mac look: colors, style sheet, check boxes, icons and the title bar buttons."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QApplication, QDialog, QHBoxLayout, QMainWindow, QProxyStyle, QStyle,
                               QWidget)

LIGHT = dict(window="#ffffff", side="#eceaed", text="#1d1d1f", muted="#6e6e73", line="#dcdce0", row="#f5f5f7", field="#ffffff",
             button="#ffffff", button_line="#cfcfd4", hover="#f2f2f5", pressed="#e4e4e8", accent="#0068da", accent_down="#0055b3",
             danger="#d70015", danger_down="#b00012", nav="#d9d7dc", disabled="#a6a6ab", thumb="#c1c1c6", track="#dcdce0",
             segment="#e6e6ea", segment_on="#ffffff", card="#f5f5f7", good="#248a3d", warn="#c25e00", bad="#d70015")
DARK = dict(window="#1e1e20", side="#2a2a2d", text="#f5f5f7", muted="#a1a1a6", line="#3a3a3d", row="#262629", field="#1e1e20",
            button="#3a3a3d", button_line="#4a4a4e", hover="#454549", pressed="#515156", accent="#0a6fe0", accent_down="#0a5cba",
            danger="#d92d2a", danger_down="#b52522", nav="#424246", disabled="#6e6e73", thumb="#5a5a5f", track="#3a3a3d",
            segment="#2c2c2f", segment_on="#5a5a5f", card="#29292c", good="#30d158", warn="#ff9f0a", bad="#ff6961")

STYLE = """
* {{ font-family: 'Segoe UI Variable Text', 'Segoe UI'; font-size: 10pt; color: {text}; }}
QMainWindow, QDialog, #page, #body {{ background: {window}; }}
#title {{ font-family: 'Segoe UI Variable Display', 'Segoe UI'; font-size: 19pt; font-weight: 700; }}
#muted {{ color: {muted}; }}
#card {{ background: {card}; border: 1px solid {line}; border-radius: 12px; }}
#cardtitle {{ color: {muted}; font-weight: 600; font-size: 9pt; }}
#big {{ font-family: 'Segoe UI Variable Display', 'Segoe UI'; font-size: 18pt; font-weight: 600; }}
#small {{ color: {muted}; font-size: 9pt; }}
#name {{ font-weight: 600; }}
QScrollArea, #scrolled {{ background: transparent; border: none; }}
#brand {{ font-family: 'Segoe UI Variable Text', 'Segoe UI', 'Nirmala UI'; font-weight: 600; margin-top: 4px; }}
#credit {{ color: {muted}; font-size: 8pt; }}
#total {{ font-weight: 600; }}
#side {{ background: {side}; border-right: 1px solid {line}; }}
QListWidget#nav {{ background: transparent; border: none; outline: 0; }}
QListWidget#nav::item {{ padding: 6px 8px; margin: 1px 10px; border-radius: 8px; }}
QListWidget#nav::item:hover {{ background: {nav}; }}
QListWidget#nav::item:selected {{ background: {accent}; color: white; }}
QPushButton {{ padding: 6px 15px; border: 1px solid {button_line}; border-radius: 8px; background: {button}; }}
QPushButton:hover {{ background: {hover}; }}
QPushButton:pressed {{ background: {pressed}; }}
QPushButton:focus {{ border: 2px solid {accent}; padding: 5px 14px; }}
QPushButton#primary, QPushButton:default {{ background: {accent}; color: white; border-color: {accent}; }}
QPushButton#primary:hover, QPushButton#primary:pressed, QPushButton:default:hover {{ background: {accent_down}; }}
QPushButton#danger {{ background: {danger}; color: white; border-color: {danger}; }}
QPushButton#danger:hover, QPushButton#danger:pressed {{ background: {danger_down}; }}
QPushButton#primary:focus, QPushButton#danger:focus {{ border: 2px solid {text}; }}
QPushButton:disabled, QPushButton#primary:disabled, QPushButton#danger:disabled {{
    background: {row}; color: {disabled}; border-color: {line}; }}
QTreeWidget, QTextBrowser, QTextEdit {{ background: {field}; alternate-background-color: {row}; border: 1px solid {line};
    border-radius: 10px; padding: 4px; outline: 0; selection-background-color: {accent}; selection-color: white; }}
QTreeWidget::item {{ padding: 4px 6px 4px 2px; border: none; }}
QTreeWidget::item:selected {{ background: {accent}; color: white; }}
QTreeWidget::item:selected:!active {{ background: {accent}; color: white; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{ background: {field}; color: {muted}; border: none; border-bottom: 1px solid {line}; padding: 5px 6px; font-size: 9pt; font-weight: 600; }}
QProgressBar {{ border: none; border-radius: 3px; background: {track}; max-height: 6px; min-height: 6px; }}
QProgressBar::chunk {{ background: {accent}; border-radius: 3px; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
QScrollBar::handle {{ background: {thumb}; border-radius: 4px; }}
QScrollBar::handle:hover {{ background: {muted}; }}
QScrollBar::handle:vertical {{ min-height: 36px; }}
QScrollBar::handle:horizontal {{ min-width: 36px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QSplitter::handle {{ background: transparent; height: 8px; }}
QTabWidget::pane {{ border: none; top: 6px; }}
QTabWidget::tab-bar {{ alignment: center; }}
QTabBar::tab {{ background: {segment}; padding: 5px 26px; border: 1px solid {segment}; }}
QTabBar::tab:first {{ border-top-left-radius: 8px; border-bottom-left-radius: 8px; }}
QTabBar::tab:last {{ border-top-right-radius: 8px; border-bottom-right-radius: 8px; }}
QTabBar::tab:selected {{ background: {segment_on}; border-color: {button_line}; border-radius: 8px; font-weight: 600; }}
QToolTip {{ background: {window}; color: {text}; border: 1px solid {line}; padding: 4px; }}
"""


def colors() -> dict:
    return DARK if QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark else LIGHT


def apply_theme(app: QApplication) -> None:
    c = colors()
    palette = QPalette()
    roles = {QPalette.Window: "window", QPalette.Base: "field", QPalette.AlternateBase: "row", QPalette.Button: "button",
             QPalette.Text: "text", QPalette.WindowText: "text", QPalette.ButtonText: "text", QPalette.PlaceholderText: "muted",
             QPalette.Highlight: "accent", QPalette.ToolTipBase: "window", QPalette.ToolTipText: "text", QPalette.Mid: "line"}
    for role, name in roles.items():
        palette.setColor(role, QColor(c[name]))
    palette.setColor(QPalette.HighlightedText, QColor("white"))
    app.setPalette(palette)
    app.setStyleSheet(STYLE.format(**c))
    for window in app.topLevelWidgets():
        color_title_bar(window)


class MacStyle(QProxyStyle):
    """Rounded blue check boxes, as on a Mac."""

    def __init__(self):
        super().__init__("Fusion")

    def pixelMetric(self, metric, option=None, widget=None):
        if metric in (QStyle.PM_IndicatorWidth, QStyle.PM_IndicatorHeight):
            return 16
        return super().pixelMetric(metric, option, widget)

    def drawPrimitive(self, element, option, painter, widget=None):
        if element not in (QStyle.PE_IndicatorItemViewItemCheck, QStyle.PE_IndicatorCheckBox):
            return super().drawPrimitive(element, option, painter, widget)
        c = colors()
        on, some = bool(option.state & QStyle.State_On), bool(option.state & QStyle.State_NoChange)
        box = QRectF(option.rect).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        selected = bool(option.state & QStyle.State_Selected)
        painter.setPen(QPen(QColor("white" if selected else c["accent"] if on or some else c["thumb"]), 1))
        painter.setBrush(QColor(c["accent"] if on or some else c["field"]))
        painter.drawRoundedRect(box, 4.5, 4.5)
        painter.setPen(QPen(QColor("white"), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        x, y, w, h = box.getRect()
        if some:
            painter.drawLine(QPointF(x + w * .28, y + h * .5), QPointF(x + w * .72, y + h * .5))
        elif on:
            painter.drawPolyline([QPointF(x + w * .25, y + h * .53), QPointF(x + w * .43, y + h * .71), QPointF(x + w * .75, y + h * .3)])
        painter.restore()


def nav_icon(glyph: str, color: str) -> QIcon:
    """A white symbol on a colored rounded square, like Mac System Settings."""
    pix = QPixmap(96, 96)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(2, 2, 92, 92), 22, 22)
    font = QFont("Segoe Fluent Icons")  # comes with Windows 11
    font.setPixelSize(56)
    p.setFont(font)
    p.setPen(QColor("white"))
    p.drawText(QRectF(0, 0, 96, 96), Qt.AlignCenter, glyph)
    p.end()
    icon = QIcon()
    icon.addPixmap(pix, QIcon.Normal)
    icon.addPixmap(pix, QIcon.Selected)
    return icon


# ----------------------------------------------------------------- Title bar

class Light(QAbstractButton):
    """One of the red, yellow and green window buttons."""

    def __init__(self, kind: str, color: str, name: str, group: "TrafficLights"):
        super().__init__(group)
        self.kind, self.color, self.group = kind, QColor(color), group
        self.setFixedSize(20, 24)
        self.setToolTip(name)
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.NoFocus)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        lit = self.window().isActiveWindow() or self.group.hovered
        color = self.color if lit else QColor(colors()["thumb"])
        p.setPen(QPen(color.darker(112), 1))
        p.setBrush(color.darker(120) if self.isDown() else color)
        p.drawEllipse(QRectF(3.5, 5.5, 13, 13))
        if self.group.hovered:
            p.setPen(QPen(QColor(0, 0, 0, 170), 1.4, Qt.SolidLine, Qt.RoundCap))
            if self.kind == "close":
                p.drawLine(QPointF(7.5, 9.5), QPointF(12.5, 14.5))
                p.drawLine(QPointF(12.5, 9.5), QPointF(7.5, 14.5))
            else:
                p.drawLine(QPointF(7, 12), QPointF(13, 12))
                if self.kind == "zoom":
                    p.drawLine(QPointF(10, 9), QPointF(10, 15))


class TrafficLights(QWidget):
    def __init__(self, window: QMainWindow):
        super().__init__()
        self.hovered = False
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(1)
        for kind, color, name, action in (("close", "#ff5f57", "Close", window.close), ("min", "#febc2e", "Minimize", window.showMinimized),
                                          ("zoom", "#28c840", "Maximize", lambda: window.showNormal() if window.isMaximized() else window.showMaximized())):
            light = Light(kind, color, name, self)
            light.clicked.connect(action)
            row.addWidget(light)

    def enterEvent(self, _):
        self.hovered = True
        self.repaint_all()

    def leaveEvent(self, _):
        self.hovered = False
        self.repaint_all()

    def repaint_all(self):
        for light in self.findChildren(Light):
            light.update()


user32 = ctypes.WinDLL("user32")
dwmapi = ctypes.WinDLL("dwmapi")
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND] + [ctypes.c_int] * 4 + [wt.UINT]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.IsZoomed.argtypes = [wt.HWND]


def _dwm(widget: QWidget, attribute: int, value: int) -> None:
    number = ctypes.c_int(value)
    dwmapi.DwmSetWindowAttribute(wt.HWND(int(widget.winId())), attribute, ctypes.byref(number), 4)


def color_title_bar(widget: QWidget) -> None:
    """Blend a normal Windows title bar into the window below it."""
    dark = colors() is DARK
    c = QColor(colors()["window"])
    _dwm(widget, 20, int(dark))
    _dwm(widget, 35, c.red() | c.green() << 8 | c.blue() << 16)
    _dwm(widget, 33, 2)  # rounded corners


class DialogLook(QObject):
    """Gives every message box the same title bar as the app."""

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Show and isinstance(watched, QDialog):
            color_title_bar(watched)
        return False


class MacWindow(QMainWindow):
    """A window without the Windows title bar that still moves, resizes and snaps the normal way."""
    TOP = 50     # height of the strip that drags the window
    EDGE = 6

    def showEvent(self, event):
        super().showEvent(event)
        color_title_bar(self)
        # 0x37: keep size, position and order, and make Windows ask again how big the frame is
        user32.SetWindowPos(wt.HWND(int(self.winId())), None, 0, 0, 0, 0, 0x37)

    def nativeEvent(self, kind, message):
        if kind == b"windows_generic_MSG":
            msg = wt.MSG.from_address(int(message))
            if msg.message == 0x0083 and msg.wParam:   # WM_NCCALCSIZE: the content fills the whole window
                if user32.IsZoomed(msg.hWnd):          # except when maximized, where the frame is off screen
                    rect = wt.RECT.from_address(msg.lParam)
                    pad = user32.GetSystemMetrics(32) + user32.GetSystemMetrics(92)
                    rect.left, rect.top, rect.right, rect.bottom = rect.left + pad, rect.top + pad, rect.right - pad, rect.bottom - pad
                return True, 0
            if msg.message == 0x0084:                  # WM_NCHITTEST
                hit = self.hit_test(msg)
                if hit:
                    return True, hit
        return super().nativeEvent(kind, message)

    def hit_test(self, msg) -> int:
        rect = wt.RECT()
        user32.GetWindowRect(msg.hWnd, ctypes.byref(rect))
        scale = self.devicePixelRatioF()
        x = (ctypes.c_short(msg.lParam & 0xFFFF).value - rect.left) / scale
        y = (ctypes.c_short(msg.lParam >> 16 & 0xFFFF).value - rect.top) / scale
        if not self.isMaximized():
            left, right = x < self.EDGE, x >= self.width() - self.EDGE
            top, bottom = y < self.EDGE, y >= self.height() - self.EDGE
            if top or bottom:
                return (13 if left else 14 if right else 12) if top else (16 if left else 17 if right else 15)
            if left or right:
                return 10 if left else 11
        child = self.childAt(int(x), int(y))
        if y < self.TOP and not isinstance(child, QAbstractButton):
            return 2
        return 0

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ActivationChange:
            for light in self.findChildren(Light):
                light.update()


NAV_ICONS = {"PC health": ("\uE95E", "#e0457b"), "Clean up": ("\uE74D", "#0a7aff"), "App leftovers": ("\uE7B8", "#f08c00"), "Memory": ("\uE950", "#2da44e"),
             "Startup apps": ("\uE7E8", "#e5484d"), "Large files": ("\uE8B7", "#8e5bd8"), "History": ("\uE81C", "#77777c")}
NAV_ICON_SIZE = QSize(24, 24)
