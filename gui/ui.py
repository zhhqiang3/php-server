"""共用 UI 组件：页面标题栏、面包屑返回、主次按钮。

设计原则：
- 每页统一用「标题 + 副标题 + 右侧操作」的标题栏，页面结构一致
- 从子页面返回用面包屑（左上角带箭头的链接），比一个普通按钮明显得多
- 按钮分三级：primary（主操作）/ default（次要）/ danger（破坏性）
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


def _accent(dark: bool) -> str:
    return "#3f92d9" if dark else "#2f6fb5"


def _accent_hover(dark: bool) -> str:
    return "#4f9fe2" if dark else "#3a7fc7"


def build_stylesheet(dark: bool) -> str:
    """全局样式表。深浅色各一份，切换主题时整体替换。"""
    accent = _accent(dark)
    accent_hover = _accent_hover(dark)
    danger = "#e06c6c" if dark else "#c0392b"
    danger_hover = "#e87b7b" if dark else "#d4524a"
    muted = "#8b8b8b" if dark else "#7a7a7a"
    line = "#3c3c3c" if dark else "#dcdcdc"
    hover_bg = "rgba(63,146,217,0.16)" if dark else "rgba(47,111,181,0.10)"
    on_bg = "rgba(46,204,113,0.16)" if dark else "rgba(39,174,96,0.12)"
    on_border = "#2ecc71" if dark else "#27ae60"
    on_text = "#2ecc71" if dark else "#1e8449"
    on_hover = "rgba(46,204,113,0.26)" if dark else "rgba(39,174,96,0.22)"
    card_bg = "#2b2b2b" if dark else "#fafafa"
    card_title = "#f0f0f0" if dark else "#1c1c1c"
    input_bg = "#252525" if dark else "#ffffff"
    win_bg = "#1e1e1e" if dark else "#f2f3f5"
    sel_bg = "rgba(63,146,217,0.30)" if dark else "rgba(47,111,181,0.18)"
    accent_bg = "rgba(63,146,217,0.16)" if dark else "rgba(47,111,181,0.10)"
    muted_bg = "rgba(139,139,139,0.14)" if dark else "rgba(122,122,122,0.12)"
    warning = "#e5b567" if dark else "#b7791f"
    row_bg = "rgba(0,0,0,0.25)" if dark else "rgba(0,0,0,0.05)"

    return f"""
    QPushButton {{
        padding: 5px 14px;
        border-radius: 4px;
        border: 1px solid {line};
        background: transparent;
        min-height: 18px;
    }}
    QPushButton:hover {{
        border-color: {accent};
        color: {accent};
    }}
    QPushButton:pressed {{
        background: {hover_bg};
    }}
    QPushButton:disabled {{
        color: {muted};
        border-color: {line};
    }}

    QPushButton[role="primary"] {{
        background: {accent};
        border: 1px solid {accent};
        color: #ffffff;
        font-weight: 600;
    }}
    QPushButton[role="primary"]:hover {{
        background: {accent_hover};
        border-color: {accent_hover};
        color: #ffffff;
    }}
    QPushButton[role="primary"]:disabled {{
        background: transparent;
        border-color: {line};
        color: {muted};
    }}

    QPushButton[role="danger"] {{
        color: {danger};
        border-color: transparent;
    }}
    QPushButton[role="danger"]:hover {{
        border-color: {danger};
        color: {danger};
        background: transparent;
    }}

    QPushButton[role="danger-filled"] {{
        background: {danger};
        border: 1px solid {danger};
        color: #ffffff;
        font-weight: 600;
    }}
    QPushButton[role="danger-filled"]:hover {{
        background: {danger_hover};
        border-color: {danger_hover};
        color: #ffffff;
    }}

    QPushButton[role="ghost"] {{
        border: 1px solid transparent;
        padding: 3px 8px;
        color: {accent};
        text-align: left;
    }}
    QPushButton[role="ghost"]:hover {{
        background: {hover_bg};
        border-color: transparent;
        color: {accent};
    }}
    QPushButton[role="ghost"]:disabled {{
        color: {muted};
        background: transparent;
    }}

    /* 状态栏左下角的 PHP 版本选择器：平时像纯文本，悬停才提示可点 */
    QPushButton#statusPhp {{
        background: transparent;
        border: none;
        padding: 2px 4px;
        min-height: 16px;
        color: {muted};
        text-align: left;
        font-weight: 500;
    }}
    QPushButton#statusPhp:hover {{
        color: {accent};
        background: {hover_bg};
    }}
    QPushButton#statusPhp:pressed {{
        color: {accent_hover};
    }}

    QPushButton[state="on"] {{
        background: {on_bg};
        border: 1px solid {on_border};
        color: {on_text};
        font-weight: 600;
    }}
    QPushButton[state="on"]:hover {{
        background: {on_hover};
        border-color: {on_border};
        color: {on_text};
    }}
    QPushButton[state="off"] {{
        background: transparent;
        border: 1px solid {line};
        color: {muted};
    }}
    QPushButton[state="off"]:hover {{
        border-color: {muted};
        color: {muted};
    }}

    QFrame[card="true"] {{
        background: {card_bg};
        border: 1px solid {line};
        border-radius: 8px;
    }}
    QFrame[card="true"]:hover {{
        border-color: {accent};
    }}
    QLabel#cardTitle {{
        font-size: 12pt;
        font-weight: 600;
        color: {card_title};
        background: transparent;
        border: none;
    }}
    QLabel#cardBody {{
        color: {muted};
        background: transparent;
        border: none;
    }}

    QTabWidget::pane {{
        border: 1px solid {line};
        border-radius: 4px;
        top: -1px;
    }}
    /* 主页签栏（设计稿 index：独立条 44px 高、左右 16px 留白、
       药丸 28px 高上下各 8px、tab 内边距 16px/4px、间隔 4px、圆角 8px）。
       条底色由 main.py 的 #tabStrip 容器铺满整行，pane 用窗口色盖回内容区。
       注意：Qt 会忽略 QTabBar 自身的 padding/margin，左右与上下留白必须写在
       QTabBar::tab 的 margin 上（first 只加左边，避免每个 tab 都缩进）。 */
    QWidget#tabStrip {{
        background: {input_bg};
    }}
    QTabWidget#mainTabs::pane {{
        background: {win_bg};
        border: none;
        border-radius: 0;
        top: 0;
    }}
    QTabWidget#mainTabs QTabBar {{
        background: transparent;
    }}
    QTabWidget#mainTabs QTabBar::tab {{
        padding: 4px 16px;
        min-height: 18px;
        border-radius: 8px;
        margin-top: 8px;
        margin-bottom: 8px;
        margin-right: 4px;
    }}
    QTabWidget#mainTabs QTabBar::tab:first {{
        margin-left: 16px;
    }}
    QPushButton#fontStepBtn {{
        padding: 4px 0;
        min-width: 28px;
        max-width: 28px;
    }}
    QFrame[divider="true"] {{
        border: none;
        border-top: 1px solid {line};
        max-height: 1px;
        background: transparent;
    }}
    QTabBar::tab {{
        padding: 5px 16px;
        border: 1px solid transparent;
        border-radius: 6px;
        margin-right: 4px;
        color: {muted};
    }}
    QTabBar::tab:selected {{
        background: {accent};
        border-color: {accent};
        font-weight: 600;
        color: #ffffff;
    }}
    QTabBar::tab:hover {{
        color: {accent_hover};
    }}
    QTabBar::tab:selected:hover {{
        color: #ffffff;
    }}

    QGroupBox {{
        border: 1px solid {line};
        border-radius: 4px;
        margin-top: 10px;
        padding-top: 8px;
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        left: 10px;
        padding: 0 4px;
    }}

    QToolTip {{
        border: 1px solid {line};
        padding: 4px;
    }}

    /* ---------- 表格：工程控制台风格 ---------- */
    QTableWidget, QTableCornerButton::section {{
        background: {card_bg};
        border: none;
    }}
    QTableWidget {{
        alternate-background-color: transparent;
        gridline-color: {line};
        selection-background-color: {sel_bg};
        selection-color: {card_title};
    }}
    QHeaderView {{ background: {card_bg}; border: none; }}
    QHeaderView::section {{
        background: {card_bg};
        color: {muted};
        border: none;
        border-bottom: 1px solid {line};
        padding: 5px 8px;
        font-weight: 600;
    }}
    QTableWidget::item {{ padding: 3px 6px; }}
    QTableWidget::item:selected {{ background: {sel_bg}; }}

    QListWidget {{
        background: {card_bg};
        border: 1px solid {line};
        border-radius: 6px;
    }}
    QListWidget::item {{ padding: 5px 8px; }}
    QListWidget::item:selected {{ background: {sel_bg}; color: {card_title}; }}

    /* ---------- 输入控件 ---------- */
    QLineEdit, QSpinBox, QComboBox, QPlainTextEdit {{
        background: {input_bg};
        border: 1px solid {line};
        border-radius: 4px;
        padding: 4px 8px;
        selection-background-color: {sel_bg};
    }}
    QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{
        border-color: {accent};
    }}
    QComboBox::drop-down {{ border: none; width: 20px; }}
    QComboBox QAbstractItemView {{
        background: {card_bg};
        border: 1px solid {line};
        selection-background-color: {sel_bg};
    }}

    QTextEdit {{
        background: {input_bg};
        border: 1px solid {line};
        border-radius: 6px;
        selection-background-color: {sel_bg};
    }}

    QProgressBar {{
        background: {input_bg};
        border: 1px solid {line};
        border-radius: 6px;
        text-align: center;
        color: {card_title};
        min-height: 18px;
    }}
    QProgressBar::chunk {{
        background: {accent};
        border-radius: 5px;
    }}

    QStatusBar {{
        border-top: 1px solid {line};
        color: {muted};
    }}
    QStatusBar::item {{ border: none; }}

    QMenuBar {{
        background: transparent;
        border-bottom: 1px solid {line};
    }}
    QMenuBar::item {{ padding: 4px 10px; color: {muted}; background: transparent; }}
    QMenuBar::item:selected {{ color: {card_title}; background: {hover_bg}; }}
    QMenu {{
        background: {card_bg};
        border: 1px solid {line};
    }}
    QMenu::item {{ padding: 5px 24px 5px 12px; }}
    QMenu::item:selected {{ background: {sel_bg}; }}

    QCheckBox {{ spacing: 7px; }}
    QCheckBox::indicator {{
        width: 15px; height: 15px;
        border: 1px solid {line};
        border-radius: 3px;
        background: {input_bg};
    }}
    QCheckBox::indicator:checked {{
        background: {accent};
        border-color: {accent};
        image: none;
    }}

    /* ---------- 徽标 / 状态点 / 横幅 ---------- */
    QLabel[badge="true"] {{
        border-radius: 9px;
        padding: 1px 10px;
        font-size: 8pt;
        font-weight: 600;
        background: {muted_bg};
        color: {muted};
    }}
    QLabel[badge="true"][kind="blue"] {{ background: {accent_bg}; color: {accent}; }}
    QLabel[badge="true"][kind="green"] {{ background: {on_bg}; color: {on_text}; }}
    QLabel[badge="true"][kind="red"] {{ background: rgba(224,108,108,0.16); color: {danger}; }}
    QLabel[badge="true"][kind="yellow"] {{ background: rgba(229,181,103,0.16); color: {warning}; }}

    QLabel[dot="true"] {{
        min-width: 8px; max-width: 8px;
        min-height: 8px; max-height: 8px;
        border-radius: 4px;
        background: {muted};
    }}
    QLabel[dot="true"][kind="green"] {{ background: {on_border}; }}
    QLabel[dot="true"][kind="blue"] {{ background: {accent}; }}
    QLabel[dot="true"][kind="red"] {{ background: {danger}; }}
    QLabel[dot="true"][kind="yellow"] {{ background: {warning}; }}

    QFrame[banner="true"] {{
        border-radius: 6px;
        padding: 8px 12px;
    }}
    QFrame[banner="true"][kind="warning"] {{
        background: rgba(229,181,103,0.12);
        border: 1px solid rgba(229,181,103,0.45);
    }}
    QFrame[banner="true"][kind="info"] {{
        background: {accent_bg};
        border: 1px solid rgba(63,146,217,0.45);
    }}
    QLabel[bannerText="true"] {{
        background: transparent; border: none; color: {card_title};
    }}

    QLabel[sectionTitle="true"] {{
        color: {muted};
        font-size: 8pt;
        font-weight: 600;
        letter-spacing: 1px;
        background: transparent; border: none;
    }}

    QLabel[titleTag="true"] {{
        background: {muted_bg};
        color: {muted};
        border-radius: 4px;
        padding: 1px 8px;
        font-size: 8pt;
        background-clip: content;
    }}

    QLabel[monoChip="true"] {{
        background: {input_bg};
        color: {muted};
        border-radius: 3px;
        padding: 1px 6px;
        font-family: "JetBrains Mono", "Consolas";
        font-size: 8pt;
    }}

    QFrame[cardPanel="true"] {{
        background: {card_bg};
        border: 1px solid {line};
        border-radius: 8px;
    }}
    QFrame[rowCard="true"] {{
        background: {row_bg};
        border: none;
        border-radius: 6px;
    }}
    """

    # 各 kind 的半透明底色（徽标用）


def restyle(widget: QWidget) -> None:
    """改完 role 属性后重新套用样式（QSS 动态属性需要 unpolish/polish）。"""
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def primary(text: str, tooltip: str = "") -> QPushButton:
    btn = QPushButton(text)
    btn.setProperty("role", "primary")
    if tooltip:
        btn.setToolTip(tooltip)
    return btn


def danger(text: str, tooltip: str = "") -> QPushButton:
    btn = QPushButton(text)
    btn.setProperty("role", "danger")
    if tooltip:
        btn.setToolTip(tooltip)
    return btn


def ghost(text: str, tooltip: str = "") -> QPushButton:
    btn = QPushButton(text)
    btn.setProperty("role", "ghost")
    if tooltip:
        btn.setToolTip(tooltip)
    return btn


class Switch(QPushButton):
    """开关按钮：代替「状态文字 + 下拉框」的组合，避免同一个信息显示两遍。"""

    def __init__(self, text_on: str = "已启用", text_off: str = "未启用") -> None:
        super().__init__()
        self.text_on = text_on
        self.text_off = text_off
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedWidth(84)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.toggled.connect(lambda _on: self._restyle())
        self._restyle()

    def _restyle(self) -> None:
        on = self.isChecked()
        self.setText(self.text_on if on else self.text_off)
        self.setProperty("state", "on" if on else "off")
        restyle(self)

    def setChecked(self, checked: bool) -> None:  # noqa: N802 — Qt 命名
        super().setChecked(checked)
        self._restyle()


class Card(QFrame):
    """首页卡片：标题 + 信息行 + 右侧快捷操作，点卡片空白处导航到对应页。"""

    clicked = pyqtSignal()

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("card", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("cardTitle")

        self.badge_label = badge("")
        self.badge_label.setVisible(False)

        self.dot_label = dot("gray")
        self.dot_label.setVisible(False)

        self.body = QLabel("")
        self.body.setObjectName("cardBody")
        self.body.setWordWrap(True)

        self.actions = QWidget()
        self.actions_layout = QHBoxLayout(self.actions)
        self.actions_layout.setContentsMargins(0, 0, 0, 0)
        self.actions_layout.setSpacing(8)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(12)
        title_row.addWidget(self.title_label)
        title_row.addWidget(self.badge_label, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(self.actions, 0, Qt.AlignmentFlag.AlignTop)
        title_row.addStretch(1)
        title_row.addWidget(self.dot_label, 0, Qt.AlignmentFlag.AlignVCenter)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(6)
        layout.addLayout(title_row)
        layout.addWidget(self.body)

        # 行容器 / 底部操作条（设计稿的卡片富内容），有内容时才显示
        self.rows_container = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_container)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(6)
        self.rows_container.setVisible(False)
        self.footer = QWidget()
        self.footer_layout = QHBoxLayout(self.footer)
        self.footer_layout.setContentsMargins(0, 2, 0, 0)
        self.footer_layout.setSpacing(8)
        self.footer.setVisible(False)
        layout.addWidget(self.rows_container)
        layout.addWidget(self.footer)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 — Qt 命名
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def add_action(self, btn: QPushButton) -> QPushButton:
        self.actions_layout.addWidget(btn)
        return btn

    def add_row(self, widget: QWidget) -> None:
        """往卡片内容区加一行富内容（站点行 / 版本行 / 记录行…）。"""
        self.rows_container.setVisible(True)
        self.rows_layout.addWidget(widget)

    def clear_rows(self) -> None:
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self.rows_container.setVisible(False)

    def add_footer(self, widget: QWidget) -> QWidget:
        """底部操作条（设计稿卡片的 footer 按钮行）。"""
        self.footer.setVisible(True)
        self.footer_layout.addWidget(widget)
        return widget

    def add_footer_stretch(self) -> None:
        self.footer.setVisible(True)
        self.footer_layout.addStretch(1)

    def set_badge(self, text: str, kind: str = "gray") -> None:
        """标题旁的胶囊徽标；text 为空则隐藏。"""
        self.badge_label.setText(text)
        self.badge_label.setProperty("kind", kind)
        self.badge_label.setVisible(bool(text))
        restyle(self.badge_label)

    def set_dot(self, kind: str | None, tooltip: str = "") -> None:
        """右上角状态点；kind=None 隐藏。"""
        if kind is None:
            self.dot_label.setVisible(False)
            return
        self.dot_label.setProperty("kind", kind)
        self.dot_label.setToolTip(tooltip)
        self.dot_label.setVisible(True)
        restyle(self.dot_label)


class PageHeader(QWidget):
    """统一的页面标题栏：可选面包屑 + 标题 + 副标题 + 右侧操作区。"""

    def __init__(
        self,
        title: str,
        subtitle: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("pageHeader")

        self.breadcrumb = QWidget()
        self.breadcrumb.setVisible(False)
        self.back_btn = ghost("← 返回")
        self.crumb_label = QLabel("")
        self.crumb_label.setStyleSheet("color: #888;")
        crumb_row = QHBoxLayout(self.breadcrumb)
        crumb_row.setContentsMargins(0, 0, 0, 0)
        crumb_row.setSpacing(8)
        crumb_row.addWidget(self.back_btn)
        crumb_row.addWidget(self.crumb_label)
        crumb_row.addStretch(1)

        self.title = QLabel(title)
        self.title.setObjectName("pageTitle")

        self.subtitle = QLabel(subtitle)
        self.subtitle.setObjectName("pageSubtitle")
        self.subtitle.setWordWrap(True)
        self.subtitle.setVisible(bool(subtitle))

        self.actions = QWidget()
        self.actions.setObjectName("pageActions")
        self.actions_layout = QHBoxLayout(self.actions)
        self.actions_layout.setContentsMargins(0, 0, 0, 0)
        self.actions_layout.setSpacing(8)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(10)
        title_row.addWidget(self.title)
        title_row.addWidget(self.subtitle, 1)
        title_row.addWidget(self.actions, 0, Qt.AlignmentFlag.AlignTop)

        # 标题旁的小芯片（vHosts、CLI/FastCGI 等设计稿 tag），插在标题右侧
        self._tags: list[QLabel] = []
        self._tags_row = QHBoxLayout()
        self._tags_row.setContentsMargins(0, 2, 0, 0)
        self._tags_row.setSpacing(6)
        title_row.insertSpacing(1, 8)
        title_row.insertLayout(2, self._tags_row)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(self.breadcrumb)
        layout.addLayout(title_row)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setObjectName("headerLine")
        layout.addWidget(line)

    # ---------- 内容 ----------

    def set_subtitle(self, text: str) -> None:
        self.subtitle.setText(text)
        self.subtitle.setVisible(bool(text))

    def add_tag(self, text: str) -> QLabel:
        """在标题右侧追加一枚小芯片（设计稿的 title tag）。"""
        tag = title_tag(text)
        self._tags.append(tag)
        self._tags_row.addWidget(tag)
        return tag

    def set_breadcrumb(self, parent_text: str, on_back) -> None:
        """显示面包屑：parent_text 是来源页名，点箭头返回。"""
        self.breadcrumb.setVisible(True)
        self.crumb_label.setText(parent_text)
        try:
            self.back_btn.clicked.disconnect()
        except TypeError:
            pass
        self.back_btn.clicked.connect(on_back)

    def add_action(self, widget: QWidget) -> QWidget:
        self.actions_layout.addWidget(widget)
        return widget

    def add_actions(self, widgets) -> None:
        for w in widgets:
            self.actions_layout.addWidget(w)

    def add_stretch(self) -> None:
        self.actions_layout.addStretch(1)


def header_style(dark: bool) -> str:
    """标题栏专用样式（配合全局样式表使用）。"""
    title_color = "#f0f0f0" if dark else "#1c1c1c"
    sub_color = "#909090" if dark else "#767676"
    line = "#3c3c3c" if dark else "#dcdcdc"
    return f"""
    QWidget#pageHeader {{ background: transparent; }}
    QLabel#pageTitle {{
        font-size: 16pt;
        font-weight: 600;
        color: {title_color};
    }}
    QLabel#pageSubtitle {{
        color: {sub_color};
        padding-top: 2px;
    }}
    QFrame#headerLine {{
        color: {line};
        background: {line};
        max-height: 1px;
        border: none;
    }}
    """


# ---------- 设计稿组件：徽标 / 状态点 / 横幅 ----------


def badge(text: str, kind: str = "gray", tooltip: str = "") -> QLabel:
    """胶囊徽标：kind = gray / blue / green / red / yellow。"""
    lbl = QLabel(text)
    lbl.setProperty("badge", True)
    lbl.setProperty("kind", kind)
    if tooltip:
        lbl.setToolTip(tooltip)
    return lbl


def dot(kind: str = "gray", tooltip: str = "") -> QLabel:
    """8px 状态点：kind = gray / green / blue / red / yellow。"""
    lbl = QLabel()
    lbl.setProperty("dot", True)
    lbl.setProperty("kind", kind)
    lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    if tooltip:
        lbl.setToolTip(tooltip)
    return lbl


def banner(text: str, kind: str = "warning", icon: str = "") -> QFrame:
    """页面顶部的提示横幅（设计稿约定：权限提示等用横幅，不用弹窗）。"""
    frame = QFrame()
    frame.setProperty("banner", True)
    frame.setProperty("kind", kind)

    icon_lbl = QLabel(icon or ("⚠" if kind == "warning" else "ⓘ"))
    icon_lbl.setStyleSheet("border: none; background: transparent;")
    text_lbl = QLabel(text)
    text_lbl.setProperty("bannerText", True)
    text_lbl.setWordWrap(True)

    row = QHBoxLayout(frame)
    row.setContentsMargins(4, 2, 4, 2)
    row.setSpacing(10)
    row.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignTop)
    row.addWidget(text_lbl, 1)
    return frame


def card_panel() -> QFrame:
    """内容区卡片容器（圆角 8px、1px 描边，不带首页卡片的手型光标）。"""
    frame = QFrame()
    frame.setProperty("cardPanel", True)
    return frame


def row_card() -> QFrame:
    """卡片内部的深色行条（站点行 / 版本行 / 记录行）。"""
    frame = QFrame()
    frame.setProperty("rowCard", True)
    return frame


def section_title(text: str) -> QLabel:
    """区块小标题（大写风格、灰色小字）。"""
    lbl = QLabel(text)
    lbl.setProperty("sectionTitle", True)
    return lbl


def title_tag(text: str) -> QLabel:
    """页面标题旁的小芯片（如 vHosts、CLI/FastCGI、hosts 路径）。"""
    lbl = QLabel(text)
    lbl.setProperty("titleTag", True)
    return lbl


def mono_chip(text: str) -> QLabel:
    """等宽字体小芯片（如 :9804、路径）。"""
    lbl = QLabel(text)
    lbl.setProperty("monoChip", True)
    return lbl
