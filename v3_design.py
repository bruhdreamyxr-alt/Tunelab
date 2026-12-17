"""TuneLab desktop palette, scalable line icons and shared control styles."""
from functools import lru_cache
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel, QPushButton, QFrame, QVBoxLayout, QHBoxLayout
from ui_theme import COLOR_THEMES, _contrast, _mix

PATHS = {
    'TuneLab': 'M3 10v4 M7.5 6v12 M12 2v20 M16.5 7v10 M21 10v4',
    'Download': 'M12 3v12 m-5 -5 5 5 5 -5 M4 15v5h16v-5',
    'Library': 'M4 4v16 M9 4v16 M14 5l5 14',
    'Studio': 'M3 10v4 M7.5 6v12 M12 3v18 M16.5 7v10 M21 9v6',
    'Converter': 'M3 7h17l-4 -4 M21 17H4l4 4',
    'Settings': 'M3 6h4m4 0h10 M3 18h10m4 0h4 M7 6a2 2 0 1 0 4 0a2 2 0 1 0 -4 0 M13 18a2 2 0 1 0 4 0a2 2 0 1 0 -4 0',
    'Updates': 'M20 10a8 8 0 1 0 -2 8 M20 4v6h-6',
    'Folder': 'M3 6q0 -2 2 -2h5l2 3h7q2 0 2 2v9q0 2 -2 2H5q-2 0 -2 -2Z',
    'Audio': 'M9 17V6l11 -2v11 M9 17a3 3 0 1 1 -6 0a3 3 0 1 1 6 0 M20 15a3 3 0 1 1 -6 0a3 3 0 1 1 6 0',
    'Video': 'M3 5h12v14H3z M15 10l6 -4v12l-6 -4',
    'Play': 'M7 4v16l12 -8Z',
    'Add': 'M12 4v16 M4 12h16',
    'Search': 'M17 10a7 7 0 1 0 -14 0a7 7 0 1 0 14 0 M15 15l6 6',
    'Arrow': 'M5 12h14m-6 -6 6 6 -6 6',
    'Paste': 'M8 5H5v16h14V5h-3 M8 3h8v5H8z M9 12h6 M9 16h4',
    'Panel': 'M3 4h18v16H3z M10 4v16',
}


@lru_cache(maxsize=192)
def icon(name, color, size=18):
    svg = f'<svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path fill="none" stroke="{color}" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.85" d="{PATHS[name]}"/></svg>'
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


def label(text, role=''):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(role)
    return w


def button(text, fn, role='', symbol=''):
    w = QPushButton(text)
    w.setObjectName(role)
    w.setCursor(Qt.PointingHandCursor)
    if symbol:
        w.setProperty('symbol', symbol)
        w.setIconSize(QSize(17, 17))
    w.clicked.connect(lambda: fn())
    return w


def box(parent=None, margin=0, gap=8, horizontal=False):
    layout = (QHBoxLayout if horizontal else QVBoxLayout)(parent)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(gap)
    return layout


def card(margin=16, gap=8):
    frame = QFrame()
    frame.setObjectName('card')
    return frame, box(frame, margin, gap)


def _readable(color, background):
    """Keep the chosen hue, moving only as far as needed for readable text."""
    if _contrast(color, background) >= 4.5:
        return color
    endpoint = max(('#000000', '#ffffff'), key=lambda c: _contrast(c, background))
    for step in range(1, 20):
        candidate = _mix(color, endpoint, step / 20)
        if _contrast(candidate, background) >= 4.5:
            return candidate
    return endpoint


def theme(window, name):
    p = COLOR_THEMES.get(name, COLOR_THEMES['MediaDrop Dark'])
    bg, panel, fg, accent = (p[k] for k in ('bg', 'surface', 'text', 'accent'))
    muted = _readable(_mix(p['sub'], fg, .27), panel)
    edge, field, hover = (_mix(panel, fg, t) for t in (.12, .055, .115))
    tint = _mix(panel, accent, .13)
    ink = _readable(max(('#101416', '#ffffff'), key=lambda c: _contrast(c, accent)), accent)
    hover_ink = _readable(ink, p['accent_hover'])
    active = _readable(accent, tint)
    checked_edge = _mix(panel, active, .55)
    window.setStyleSheet(f"""
    QWidget {{ color:{fg}; font: 13px 'Segoe UI'; placeholder-text-color:{muted}; selection-background-color:{accent}; selection-color:{ink}; }}
    QMainWindow, QDialog, QMessageBox, QWidget#root {{ background:{bg}; }}
    QFrame#sidebar {{ background:{p['sidebar']}; border-right:1px solid {edge}; }}
    QFrame#card, QGroupBox {{ background:{panel}; border:1px solid {edge}; border-radius:13px; }}
    QFrame#queueEmpty {{background:transparent;}}
    QGroupBox {{ margin-top:10px; padding-top:12px; }}
    QGroupBox::title {{ subcontrol-origin:margin; left:12px; padding:0 5px; }}
    QLabel {{ background:transparent; border:none; }}
    QLabel#title {{ font-size:23px; font-weight:700; }}
    QLabel#heading {{ font-size:15px; font-weight:600; }}
    QLabel#trackTitle {{ font-weight:600; }}
    QLabel#muted {{ color:{muted}; font-size:12px; }}
    QLabel#brand {{ font-weight:700; font-size:20px; }}
    QLabel#badge {{ color:{active}; background:{tint}; padding:3px 7px; border-radius:6px; font-size:11px; font-weight:600; }}
    QPushButton, QToolButton {{ background:{field}; border:1px solid {edge}; border-radius:7px; padding:6px 10px; font-weight:500; }}
    QPushButton#ghost, QPushButton#nav {{ background:transparent; color:{muted}; border:1px solid transparent; }}
    QPushButton#nav {{ text-align:left; padding:10px 12px; font-weight:600; }}
    QPushButton:hover, QToolButton:hover, QPushButton#nav:hover, QPushButton#ghost:hover {{background:{hover}; color:{fg}; }}
    QPushButton:checked, QPushButton#nav:checked {{ background:{tint}; color:{active}; border-color:{checked_edge}; }}
    QPushButton#primary, QLabel#logo {{background:{accent}; color:{ink}; border:1px solid {accent}; font-weight:600;border-radius:8px;}}
    QPushButton#primary:hover {{ background:{p['accent_hover']}; color:{hover_ink}; }}
    QPushButton:pressed, QPushButton#primary:pressed {{background:{_mix(accent, panel, .38)};}}
    QPushButton:disabled, QPushButton#primary:disabled, QToolButton:disabled {{ background:{field}; border-color:{edge}; color:{_mix(fg,panel,.58)}; }}
    QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit {{ background:{bg}; border:1px solid {edge}; border-radius:7px; padding:6px 8px; }}
    QComboBox {{ padding-right:26px; }}
    QComboBox::drop-down {{border:none; width:24px;}}
    QComboBox::down-arrow {{image:url(tunelab:chevron.svg);width:14px;height:14px;}}
    QCheckBox {{spacing:8px;}}
    QCheckBox::indicator {{width:14px;height:14px;border-radius:5px;border:1px solid {muted};background:{bg};}}
    QCheckBox::indicator:checked {{background:{accent};border:3px solid {tint};width:10px;height:10px;}}
    QSpinBox::down-arrow {{image:url(tunelab:chevron.svg);width:10px;height:10px;}}
    QSpinBox::up-arrow {{image:url(tunelab:up.svg);width:10px;height:10px;}}
    QLineEdit:focus,QPlainTextEdit:focus,QComboBox:focus,QPushButton:focus {{border-color:{active};}}
    QMenu, QToolTip, QComboBox QAbstractItemView {{ background:{panel}; color:{fg}; border:1px solid {edge}; padding:5px; }}
    QMenu::item {{padding:6px 16px;}}
    QMenu::item:selected {{background:{hover};}}
    QListWidget, QTableWidget, QListView, QTreeView, QScrollArea, QStackedWidget {{ background:transparent; border:none; outline:none; gridline-color:{edge}; alternate-background-color:{field}; }}
    QAbstractItemView::item {{ padding:4px; border-radius:5px; }}
    QAbstractItemView::item:hover {{background:{hover};}}
    QAbstractItemView::item:selected {{background:{tint};color:{fg};}}
    QHeaderView::section {{background:{panel};color:{muted};padding:5px;border:none;}}
    QScrollBar:vertical {{width:7px;background:transparent;}}
    QScrollBar::handle:vertical {{background:{_mix(panel,fg,.26)};border-radius:3px;min-height:22px;}}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;}}
    QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {{background:transparent;}}
    QProgressBar {{background:{field}; border:none; border-radius:3px; text-align:center;}}
    QProgressBar::chunk {{background:{accent};border-radius:3px;}}
    QSlider::groove:horizontal {{ height:4px;background:{edge};border-radius:2px;}}
    QSlider::sub-page:horizontal {{background:{accent};}}
    QSlider::handle:horizontal {{width:12px;margin:-4px 0;background:{accent};border-radius:6px;}}
    QTabWidget::pane {{border:none;}}
    QTabBar::tab {{padding:7px 14px;background:{field};border-radius:6px;}}
    QTabBar::tab:selected {{background:{tint};color:{active};}}
    """)
    window.colors = (fg, muted, active, ink)
    window.logo.setPixmap(icon('TuneLab', ink, 24).pixmap(24,24))
    refresh_icons(window)


def refresh_icon(w, colors):
    symbol = w.property('symbol')
    if not symbol:
        return
    fg, muted, active, ink = colors
    color = ink if w.objectName() == 'primary' else active if w.isChecked() else muted if w.objectName() in ('ghost','nav') else fg
    w.setIcon(icon(symbol, color))


def refresh_icons(window, scope=None):
    for w in (scope or window).findChildren(QPushButton):
        refresh_icon(w, window.colors)
