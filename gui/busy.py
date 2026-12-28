"""页面级 loading：遮罩层（BOOT SEQUENCE 卡片）+ 后台任务调度。

设计（沿用项目 Stitch 设计 token，详见 docs/design-tokens.md「loading」一节）：
- 遮罩 = 半透明窗口色 + 居中卡片（卡片底色 / 1px 描边 / 8px 圆角）
- 卡片头：三个终端圆点 + 等宽 caption「lanstack · boot sequence」+ 右侧已用时
- 中部：三段「栈」横条依次点亮（呼应软件名里的「栈」），下方标题 + 等宽明细
- 底部：2px 不定长进度线左右扫动

约定：
- 长任务（启停服务、改端口、装卸）走 ``busy_run``：work 只碰进程/文件、必须线程安全，
  完成后在 UI 线程执行 apply，界面不卡、遮罩动画不断。
- 短任务（写配置、扫日志）走 ``busy_sync``：先画遮罩再在 UI 线程执行，避免为小操作引入线程。
- 页面原有同步方法保持不变（测试与内部调用依赖同步语义），loading 只挂在按钮槽上。
"""

from __future__ import annotations

import time
import traceback
from typing import Callable

from PyQt6.QtCore import QEvent, QObject, QRectF, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPalette, QPen
from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton, QWidget

from gui.ui import _accent

__all__ = ["BusyOverlay", "BusyRunner", "BusyTask", "BusyPageMixin"]


def _is_dark() -> bool:
    """当前主题是否深色：直接看应用调色板的窗口色，避免读配置。"""
    app = QApplication.instance()
    if app is None:
        return True
    return app.palette().color(QPalette.ColorRole.Window).lightness() < 128


class BusyTask(QThread):
    """后台执行一个无参可调用对象，结果/错误通过信号回到 UI 线程。"""

    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, fn: Callable[[], object], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:  # pragma: no cover — 线程体由 Qt 调度
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001 — 任何失败都转成错误信号，线程里不抛
            self.failed.emit(str(exc) or exc.__class__.__name__)
            return
        self.done.emit(result)


class BusyOverlay(QWidget):
    """盖在宿主页面上方的 loading 遮罩，拦截点击避免重复触发。"""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self.setObjectName("busyOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setCursor(Qt.CursorShape.WaitCursor)
        self._title = ""
        self._detail = ""
        self._started = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self.update)
        host.installEventFilter(self)
        self.hide()

    # ---------- 生命周期 ----------

    def show_busy(self, title: str, detail: str = "") -> None:
        self._title = title
        self._detail = detail
        self._started = time.monotonic()
        self._sync_geometry()
        self.show()
        self.raise_()
        self._timer.start()
        self.update()

    def hide_busy(self) -> None:
        self._timer.stop()
        self.hide()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 — Qt 接口
        if obj is self.parentWidget() and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Show,
            QEvent.Type.LayoutRequest,
        ):
            self._sync_geometry()
        return False

    def _sync_geometry(self) -> None:
        host = self.parentWidget()
        if host is not None:
            self.setGeometry(0, 0, max(host.width(), 1), max(host.height(), 1))

    # ---------- 绘制 ----------

    def paintEvent(self, event) -> None:  # noqa: N802 — Qt 接口
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dark = _is_dark()
        accent = QColor(_accent(dark))
        bg = QColor("#2b2b2b" if dark else "#fafafa")
        line = QColor("#3c3c3c" if dark else "#dcdcdc")
        muted = QColor("#8b8b8b" if dark else "#7a7a7a")
        title_color = QColor("#e6e6e6" if dark else "#1f1f1f")
        track = QColor("#3a3a3a" if dark else "#e4e4e4")

        dim = QColor(self.palette().color(QPalette.ColorRole.Window))
        dim.setAlpha(140 if dark else 160)
        painter.fillRect(self.rect(), dim)

        card_w = max(280.0, min(380.0, float(self.width()) - 64.0))
        card_h = 152.0
        x = (self.width() - card_w) / 2.0
        y = (self.height() - card_h) / 2.0
        card = QRectF(x, y, card_w, card_h)
        painter.setPen(QPen(line, 1))
        painter.setBrush(bg)
        painter.drawRoundedRect(card, 8, 8)

        pad = 16.0
        inner = card_w - pad * 2
        elapsed = time.monotonic() - self._started
        mono = QFont("Consolas", 8)

        # 头部：三个终端圆点 + caption + 已用时
        painter.setFont(mono)
        painter.setPen(Qt.PenStyle.NoPen)
        for i, color in enumerate(("#e06c6c", "#e5c07b", "#2ecc71")):
            painter.setBrush(QColor(color))
            painter.drawEllipse(QRectF(x + pad + i * 12, y + 13, 7, 7))
        painter.setPen(muted)
        painter.drawText(
            QRectF(x + pad + 44, y + 8, inner - 130, 18),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "lanstack · boot sequence",
        )
        painter.drawText(
            QRectF(x + card_w - pad - 90, y + 8, 90, 18),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            f"{elapsed:4.1f}s",
        )

        # 三段「栈」横条依次点亮
        bar_y = y + 36
        for i, ratio in enumerate((1.0, 0.72, 0.88)):
            phase = (elapsed * 1.5 - i * 0.2) % 1.0
            bar_w = inner * ratio
            top = bar_y + i * 14
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(track)
            painter.drawRoundedRect(QRectF(x + pad, top, bar_w, 8), 4, 4)
            fill = QColor(accent)
            if phase > 0.85:
                fill.setAlpha(max(0, int(255 * (1 - (phase - 0.85) / 0.15))))
            painter.setBrush(fill)
            painter.drawRoundedRect(
                QRectF(x + pad, top, max(8.0, bar_w * phase), 8), 4, 4
            )

        # 标题 + 明细
        title_font = QFont(self.font())
        title_font.setPointSize(11)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(title_color)
        painter.drawText(
            QRectF(x + pad, y + 84, inner, 22),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self._title,
        )
        if self._detail:
            painter.setFont(mono)
            painter.setPen(muted)
            painter.drawText(
                QRectF(x + pad, y + 108, inner, 18),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                self._detail,
            )

        # 底部不定长进度线
        segment = inner * 0.35
        pos = (elapsed * 1.3) % 1.0
        line_x = x + pad + (inner + segment) * pos - segment
        painter.save()
        painter.setClipRect(QRectF(x + pad, y + card_h - 8, inner, 4))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawRect(QRectF(line_x, y + card_h - 6, segment, 2))
        painter.restore()


class BusyRunner(QObject):
    """一个页面的 loading 调度器：显示遮罩 → 执行任务 → 隐藏遮罩并回调。"""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self._host = host
        self._overlay: BusyOverlay | None = None
        self._task: BusyTask | None = None
        self._pending = False
        self._buttons: list[tuple[QPushButton, str, bool]] = []
        self._dot_timer = QTimer(self)
        self._dot_timer.setInterval(320)
        self._dot_timer.timeout.connect(self._tick_dots)
        self._dots = 0

    # ---------- 状态 ----------

    def is_busy(self) -> bool:
        return self._task is not None or self._pending

    def wait_idle(self, timeout_ms: int = 5000) -> bool:
        """跑事件循环直到任务结束（测试与同步调用方用）。"""
        deadline = time.monotonic() + timeout_ms / 1000.0
        app = QApplication.instance()
        while self.is_busy() and time.monotonic() < deadline:
            if app is not None:
                app.processEvents()
            time.sleep(0.01)
        return not self.is_busy()

    # ---------- 执行 ----------

    def run(
        self,
        title: str,
        fn: Callable[[], object],
        *,
        detail: str = "",
        on_done: Callable[[object], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        buttons: tuple[QPushButton | None, ...] = (),
        overlay: bool = True,
    ) -> bool:
        """后台线程执行 fn；已在忙时返回 False，不重复触发。"""
        if self.is_busy():
            return False
        self._begin(title, detail, buttons, overlay)
        task = BusyTask(fn, self)
        self._task = task
        task.done.connect(lambda result: self._finish(result, on_done, on_error, True))
        task.failed.connect(lambda msg: self._finish(msg, on_done, on_error, False))
        task.start()
        return True

    def run_sync(
        self,
        title: str,
        fn: Callable[[], object],
        *,
        detail: str = "",
        on_done: Callable[[object], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        buttons: tuple[QPushButton | None, ...] = (),
        overlay: bool = True,
        delay_ms: int = 30,
    ) -> bool:
        """先画遮罩，延后一点在 UI 线程执行 fn（短任务用，不引线程）。"""
        if self.is_busy():
            return False
        self._begin(title, detail, buttons, overlay)
        self._pending = True

        def _go() -> None:
            if not self._pending:
                return
            try:
                result = fn()
            except Exception as exc:  # noqa: BLE001
                self._finish(str(exc) or exc.__class__.__name__, on_done, on_error, False)
                return
            self._finish(result, on_done, on_error, True)

        QTimer.singleShot(delay_ms, _go)
        return True

    # ---------- 内部 ----------

    def _begin(
        self,
        title: str,
        detail: str,
        buttons: tuple[QPushButton | None, ...],
        overlay: bool,
    ) -> None:
        if overlay:
            if self._overlay is None:
                self._overlay = BusyOverlay(self._host)
            self._overlay.show_busy(title, detail)
        self._buttons = []
        for button in buttons:
            if button is None:
                continue
            self._buttons.append((button, button.text(), button.isEnabled()))
            button.setEnabled(False)
        self._dots = 0
        if self._buttons:
            self._dot_timer.start()

    def _tick_dots(self) -> None:
        self._dots = (self._dots + 1) % 3
        for button, text, _enabled in self._buttons:
            try:
                button.setText(f"{text}{'.' * (self._dots + 1)}")
            except RuntimeError:  # 页面已销毁
                pass

    def _finish(
        self,
        payload: object,
        on_done: Callable[[object], None] | None,
        on_error: Callable[[str], None] | None,
        ok: bool,
    ) -> None:
        task, self._task = self._task, None
        self._pending = False
        self._dot_timer.stop()
        if self._overlay is not None:
            self._overlay.hide_busy()
        for button, text, enabled in self._buttons:
            try:
                button.setText(text)
                button.setEnabled(enabled)
            except RuntimeError:  # 页面已销毁
                pass
        self._buttons = []
        if task is not None:
            task.deleteLater()
        try:
            if ok:
                if on_done is not None:
                    on_done(payload)
            elif on_error is not None:
                on_error(str(payload))
        except RuntimeError:
            pass  # 回调里页面已销毁
        except Exception:  # noqa: BLE001 — PyQt 槽里未捕获异常会让进程 abort
            traceback.print_exc()


class BusyPageMixin:
    """页面接入 loading 的统一入口（需与 QWidget 一起继承，Mixin 在前）。"""

    def _runner(self) -> BusyRunner:
        runner = getattr(self, "_busy_runner", None)
        if runner is None:
            runner = BusyRunner(self)  # type: ignore[arg-type]
            self._busy_runner = runner  # type: ignore[attr-defined]
        return runner

    @property
    def is_busy(self) -> bool:
        return self._runner().is_busy()

    def busy_run(
        self,
        title: str,
        work: Callable[[], object],
        *,
        apply: Callable[[object], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        err_title: str | None = None,
        buttons: tuple[QPushButton | None, ...] = (),
        detail: str = "",
    ) -> bool:
        """后台线程跑 work，成功后在 UI 线程跑 apply（拿到 work 的返回值）。"""

        def _done(result: object) -> None:
            if apply is not None:
                apply(result)

        return self._runner().run(
            title,
            work,
            detail=detail,
            on_done=_done,
            on_error=self._error_handler(on_error, err_title),
            buttons=buttons,
        )

    def busy_sync(
        self,
        title: str,
        fn: Callable[[], object],
        *,
        apply: Callable[[object], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        err_title: str | None = None,
        buttons: tuple[QPushButton | None, ...] = (),
        detail: str = "",
        overlay: bool = True,
    ) -> bool:
        """先画 loading，再在 UI 线程执行 fn（短任务用）。"""

        def _done(result: object) -> None:
            if apply is not None:
                apply(result)

        return self._runner().run_sync(
            title,
            fn,
            detail=detail,
            on_done=_done,
            on_error=self._error_handler(on_error, err_title),
            buttons=buttons,
            overlay=overlay,
        )

    def busy_wait(self, timeout_ms: int = 5000) -> bool:
        return self._runner().wait_idle(timeout_ms)

    def _error_handler(
        self,
        on_error: Callable[[str], None] | None,
        err_title: str | None,
    ) -> Callable[[str], None]:
        def _fail(message: str) -> None:
            if on_error is not None:
                on_error(message)
            elif err_title:
                QMessageBox.critical(self, err_title, message)  # type: ignore[arg-type]

        return _fail
