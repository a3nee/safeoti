"""Animações da interface.

Tudo o que mexe passa por aqui, para poder ser desligado de uma vez
(Definições → Aparência → Animações). Com as animações desligadas, cada
função aplica logo o estado final, por isso o resto do código não precisa de
saber se estão ligadas.

Nenhuma animação usa efeitos gráficos sobre páginas inteiras: a transição
entre páginas é feita com duas "fotografias" (antes/depois) desenhadas por
cima, o que não interfere com os gráficos nem com as tabelas.
"""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import (
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QListWidget,
    QStackedWidget,
    QWidget,
)

from ui import theme

PAGE_MS = 240
NAV_MS = 340
BAR_MS = 380
HOVER_MS = 160
FADE_MS = 200
SLIDE_PX = 18

_enabled = True


def set_enabled(value: bool) -> None:
    global _enabled
    _enabled = bool(value)


def enabled() -> bool:
    return _enabled


def _animation(parent: QObject, duration: int, curve=QEasingCurve.OutCubic) -> QVariantAnimation:
    anim = QVariantAnimation(parent)
    anim.setDuration(duration)
    anim.setEasingCurve(curve)
    return anim


# --------------------------------------------------------------------------- #
# Valor animado (barras de percentagem, etc.)
# --------------------------------------------------------------------------- #
class AnimatedValue(QObject):
    """Número que desliza até ao novo valor em vez de saltar."""

    def __init__(self, widget: QWidget, on_change: Callable[[float], None], duration: int = BAR_MS) -> None:
        super().__init__(widget)
        self._widget = widget
        self._on_change = on_change
        self._current = 0.0
        self._anim = _animation(self, duration)
        self._anim.valueChanged.connect(self._step)

    def _step(self, value) -> None:
        self._current = float(value)
        self._on_change(self._current)

    def value(self) -> float:
        return self._current

    def set(self, target: float) -> None:
        target = float(target)
        self._anim.stop()
        if not _enabled or not self._widget.isVisible():
            self._step(target)
            return
        self._anim.setStartValue(self._current)
        self._anim.setEndValue(target)
        self._anim.start()


# --------------------------------------------------------------------------- #
# Transição entre páginas
# --------------------------------------------------------------------------- #
class _PageTransition(QWidget):
    """Camada temporária: a página antiga desvanece e a nova entra a deslizar."""

    def __init__(self, parent: QWidget, old: QPixmap, new: QPixmap, direction: int) -> None:
        super().__init__(parent)
        self._old = old
        self._new = new
        self._direction = direction
        self._t = 0.0
        self._background = theme.grid_brush()
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)

    def set_progress(self, value) -> None:
        self._t = float(value)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._background)
        t = self._t
        if t < 0.5:
            painter.setOpacity(1.0 - 2.0 * t)
            painter.drawPixmap(QPointF(0, -self._direction * SLIDE_PX * t), self._old)
        painter.setOpacity(t)
        painter.drawPixmap(QPointF(0, self._direction * SLIDE_PX * (1.0 - t)), self._new)
        painter.end()


def _grab_transparent(widget: QWidget) -> QPixmap:
    """Fotografia do widget sem fundo, para a grelha do papel continuar visível na transição."""
    ratio = widget.devicePixelRatioF()
    pm = QPixmap(widget.size() * ratio)
    pm.setDevicePixelRatio(ratio)
    pm.fill(Qt.transparent)
    widget.render(pm, QPoint(), QRegion(), QWidget.DrawChildren)
    return pm


class AnimatedStack(QStackedWidget):
    """QStackedWidget que anima a troca de página (use ``slide_to``).

    Também desenha o fundo de todas as páginas: o papel quadriculado de
    eletrocardiograma da identidade do SafeOti.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._grid = theme.grid_brush()
        self._overlay: Optional[_PageTransition] = None
        self._anim = _animation(self, PAGE_MS)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.finished.connect(self._finish)

    def slide_to(self, index: int) -> None:
        current = self.currentIndex()
        if index == current or not 0 <= index < self.count():
            return
        self._finish()
        if not _enabled or not self.isVisible() or self.width() < 2 or self.currentWidget() is None:
            self.setCurrentIndex(index)
            return
        old = _grab_transparent(self.currentWidget())
        self.setCurrentIndex(index)
        page = self.currentWidget()
        # As páginas escondidas ficam com o tamanho de quando foram vistas pela
        # última vez; acerta antes de fotografar.
        page.setGeometry(self.contentsRect())
        new = _grab_transparent(page)

        overlay = _PageTransition(self, old, new, 1 if index > current else -1)
        overlay.setGeometry(self.rect())
        overlay.show()
        overlay.raise_()
        self._overlay = overlay
        self._anim.valueChanged.connect(overlay.set_progress)
        self._anim.start()

    def _finish(self) -> None:
        overlay, self._overlay = self._overlay, None
        if overlay is None:
            return
        self._anim.stop()
        try:
            self._anim.valueChanged.disconnect(overlay.set_progress)
        except (RuntimeError, TypeError):
            pass
        overlay.hide()
        overlay.deleteLater()

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._finish()
        super().resizeEvent(event)

    def refresh_theme(self) -> None:
        self._grid = theme.grid_brush()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._grid)
        painter.end()


# --------------------------------------------------------------------------- #
# Menu lateral com seletor deslizante
# --------------------------------------------------------------------------- #
class AnimatedNav(QListWidget):
    """Lista de navegação em que o destaque do item escolhido desliza entre itens.

    O destaque estica-se como uma gota: a ponta da frente chega primeiro e a
    de trás vem atrás. O fundo do item selecionado é desenhado aqui (no QSS
    fica transparente).
    """

    RADIUS = 8

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._pill = QRectF()
        self._from = QRectF()
        self._to = QRectF()
        self._lead = QEasingCurve(QEasingCurve.OutQuart)
        self._trail = QEasingCurve(QEasingCurve.InOutCubic)
        self._anim = _animation(self, NAV_MS, QEasingCurve.Linear)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(self._step)
        self.currentRowChanged.connect(self._move_pill)

    def _target(self) -> QRectF:
        item = self.currentItem()
        if item is None:
            return QRectF()
        return QRectF(self.visualItemRect(item)).adjusted(0, 1, 0, -1)

    def _set_pill(self, rect: QRectF) -> None:
        self._pill = QRectF(rect)
        self.viewport().update()

    def _step(self, value) -> None:
        t = float(value)
        lead = self._lead.valueForProgress(min(1.0, t / 0.6))
        trail = self._trail.valueForProgress(t)
        start, end = self._from, self._to
        down = end.top() >= start.top()
        top_t, bottom_t = (trail, lead) if down else (lead, trail)
        top = start.top() + (end.top() - start.top()) * top_t
        bottom = start.bottom() + (end.bottom() - start.bottom()) * bottom_t
        self._set_pill(QRectF(end.left(), top, end.width(), bottom - top))

    def _move_pill(self, _row: int = 0) -> None:
        target = self._target()
        self._anim.stop()
        if not _enabled or not self.isVisible() or self._pill.isEmpty() or target.isEmpty():
            self._set_pill(target)
            return
        self._from = QRectF(self._pill)
        self._to = target
        self._anim.start()

    def _snap(self) -> None:
        self._anim.stop()
        self._set_pill(self._target())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._snap()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._snap()

    def scrollContentsBy(self, dx: int, dy: int) -> None:  # noqa: N802
        # Em janelas baixas a lista desliza; o destaque acompanha o item.
        super().scrollContentsBy(dx, dy)
        self._snap()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._pill.isEmpty():
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(theme.LIME))
            painter.drawRoundedRect(self._pill, self.RADIUS, self.RADIUS)
            painter.end()
        super().paintEvent(event)


# --------------------------------------------------------------------------- #
# Sombra que cresce ao passar o rato (cartões)
# --------------------------------------------------------------------------- #
class HoverLift(QObject):
    """Dá ao widget uma sombra suave que aumenta quando o rato está por cima.

    Só para widgets simples (texto): a sombra é um efeito gráfico e não deve
    ser posta em widgets com gráficos ou tabelas.
    """

    REST = (16.0, 3.0, 16)  # desfoque, deslocamento vertical, opacidade (0-255)
    HOVER = (30.0, 8.0, 34)

    def __init__(self, widget: QWidget) -> None:
        super().__init__(widget)
        self._effect = QGraphicsDropShadowEffect(widget)
        widget.setGraphicsEffect(self._effect)
        self._anim = _animation(self, HOVER_MS)
        self._anim.valueChanged.connect(self._apply)
        self._t = 0.0
        self._apply(0.0)
        widget.setAttribute(Qt.WA_Hover, True)
        widget.installEventFilter(self)

    def _apply(self, value) -> None:
        self._t = t = float(value)
        blur, offset, alpha = (a + (b - a) * t for a, b in zip(self.REST, self.HOVER))
        self._effect.setBlurRadius(blur)
        self._effect.setOffset(0, offset)
        self._effect.setColor(QColor(0, 0, 0, int(alpha)))

    def eventFilter(self, _obj, event) -> bool:  # noqa: N802
        kind = event.type()
        if kind in (QEvent.Enter, QEvent.Leave):
            target = 1.0 if kind == QEvent.Enter else 0.0
            self._anim.stop()
            if _enabled:
                self._anim.setStartValue(self._t)
                self._anim.setEndValue(target)
                self._anim.start()
            else:
                self._apply(target)
        return False


# --------------------------------------------------------------------------- #
# Aparecer gradualmente
# --------------------------------------------------------------------------- #
class FadeIn(QObject):
    """Faz um widget simples (por exemplo, uma etiqueta) aparecer gradualmente."""

    def __init__(self, widget: QWidget, duration: int = FADE_MS) -> None:
        super().__init__(widget)
        self._effect = QGraphicsOpacityEffect(widget)
        self._effect.setOpacity(1.0)
        widget.setGraphicsEffect(self._effect)
        self._anim = _animation(self, duration)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(lambda v: self._effect.setOpacity(float(v)))

    def play(self) -> None:
        self._anim.stop()
        if not _enabled:
            self._effect.setOpacity(1.0)
            return
        self._anim.start()


def fade_in_window(window: QWidget, duration: int = 220) -> None:
    """Abre a janela a aparecer gradualmente (chamar logo a seguir a ``show()``)."""
    if not _enabled:
        return
    anim = _animation(window, duration)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.valueChanged.connect(lambda v: window.setWindowOpacity(float(v)))
    anim.finished.connect(lambda: window.setWindowOpacity(1.0))
    anim.finished.connect(anim.deleteLater)
    window.setWindowOpacity(0.0)
    anim.start()
