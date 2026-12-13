"""Elementos de identidade do SafeOti: o "pulso" do PC.

O motivo que distingue a aplicação é uma linha viva, como a de um monitor
cardíaco, ligada à carga real do computador:

* ``PulseCard``  — na barra lateral; bate mais depressa e mais alto quanto mais
  o processador trabalha.
* ``TitleMark``  — o mesmo traço, em miniatura, desenha-se por baixo do título
  de cada página quando ela abre.
* ``LoadRings``  — no Painel; três anéis concêntricos (processador, memória,
  disco do sistema) que rodam até ao valor atual.

Tudo o que aqui se mostra são medições reais; não há valores decorativos.
Com as animações desligadas (Definições) fica tudo parado no estado final.
"""

from __future__ import annotations

import math
from collections import deque
from typing import Deque, List, Optional, Tuple

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from core.i18n import tr
from ui import anim, theme

INK = "#111111"
MID = "#8a8a8a"
SOFT = "#c9c9c9"
TRACK = "#eeeeee"


def _beat(phase: float) -> float:
    """Forma de um batimento (fase 0..1): onda pequena, pico, onda de recuperação."""
    if phase < 0.10:
        return 0.12 * math.sin(math.pi * phase / 0.10)
    if 0.16 <= phase < 0.19:
        return -0.18 * (phase - 0.16) / 0.03
    if 0.19 <= phase < 0.23:
        return -0.18 + 1.18 * (phase - 0.19) / 0.04
    if 0.23 <= phase < 0.28:
        return 1.0 - 1.35 * (phase - 0.23) / 0.05
    if 0.28 <= phase < 0.32:
        return -0.35 * (1 - (phase - 0.28) / 0.04)
    if 0.44 <= phase < 0.62:
        return 0.22 * math.sin(math.pi * (phase - 0.44) / 0.18)
    return 0.0


# --------------------------------------------------------------------------- #
# Pulso (barra lateral)
# --------------------------------------------------------------------------- #
class PulseLine(QWidget):
    """Linha de pulso que corre da direita para a esquerda."""

    TICK_MS = 33
    STEP_PX = 2.0

    def __init__(self, parent: Optional[QWidget] = None, on_screen: bool = True) -> None:
        super().__init__(parent)
        # Na barra lateral (grafite) o traço é lima; noutro fundo usa a tinta do tema.
        self._on_screen = on_screen
        self.setFixedHeight(40)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._target = 0.0  # carga pedida, 0..1
        self._load = 0.0  # carga mostrada (aproxima-se da pedida)
        self._phase = 0.0
        self._samples: Deque[float] = deque(maxlen=400)
        self._timer = QTimer(self)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self._tick)
        for _ in range(400):
            self._advance()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(200, 40)

    def set_load(self, percent: float) -> None:
        self._target = max(0.0, min(1.0, float(percent) / 100.0))
        self._sync_timer()

    def _sync_timer(self) -> None:
        wanted = anim.enabled() and self.isVisible()
        if wanted and not self._timer.isActive():
            self._timer.start()
        elif not wanted and self._timer.isActive():
            self._timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._timer.stop()

    def _advance(self) -> None:
        self._load += (self._target - self._load) * 0.06
        frequency = 0.75 + 1.5 * self._load  # batimentos por segundo
        amplitude = 0.55 + 0.45 * self._load
        delta = frequency * self.TICK_MS / 1000.0
        # O pico é estreito: vê-se o ponto mais extremo do troço percorrido,
        # para nunca "saltar" por cima dele.
        value = 0.0
        for i in range(1, 5):
            candidate = _beat((self._phase + delta * i / 4) % 1.0)
            if abs(candidate) > abs(value):
                value = candidate
        self._phase = (self._phase + delta) % 1.0
        self._samples.append(value * amplitude)

    def _tick(self) -> None:
        if not anim.enabled():
            self._timer.stop()
            return
        window = self.window()
        if window is not None and window.isMinimized():
            return
        self._advance()
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        width, height = self.width(), self.height()
        count = min(len(self._samples), int(width / self.STEP_PX) + 1)
        if count < 2:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        mid = height * 0.58
        reach = height * 0.5 - 3
        head_x = width - 5.0
        samples = list(self._samples)[-count:]
        path = QPainterPath()
        for i, value in enumerate(samples):
            x = head_x - (count - 1 - i) * self.STEP_PX
            y = mid - value * reach
            if i == 0:
                path.moveTo(x, y)
            else:
                path.lineTo(x, y)
        ink = QColor(theme.LIME) if self._on_screen else theme.qcolor(INK)
        if self._on_screen:
            # Grelha de monitor por trás do traço.
            painter.setPen(QPen(QColor(theme.GRAPHITE_3), 1))
            for x in range(int(width) - 1, 0, -8):
                painter.drawLine(QPointF(x + 0.5, 2), QPointF(x + 0.5, height - 2))
            painter.drawLine(QPointF(0, mid), QPointF(width, mid))
        clear = QColor(ink)
        clear.setAlpha(0)
        gradient = QLinearGradient(0, 0, head_x, 0)
        gradient.setColorAt(0.0, clear)
        soft = QColor(ink)
        soft.setAlpha(110)
        gradient.setColorAt(0.55, soft)
        gradient.setColorAt(1.0, ink)
        if self._on_screen:  # brilho de fósforo
            glow = QColor(ink)
            glow.setAlpha(45)
            glow_pen = QPen(glow, 5.0)
            glow_pen.setJoinStyle(Qt.RoundJoin)
            glow_pen.setCapStyle(Qt.RoundCap)
            painter.setPen(glow_pen)
            painter.drawPath(path)
        pen = QPen(gradient, 1.7)
        pen.setJoinStyle(Qt.RoundJoin)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.drawPath(path)
        head = QPointF(head_x, mid - samples[-1] * reach)
        painter.setPen(Qt.NoPen)
        halo = QColor(ink)
        halo.setAlpha(60)
        painter.setBrush(halo)
        painter.drawEllipse(head, 5.5, 5.5)
        painter.setBrush(ink)
        painter.drawEllipse(head, 2.8, 2.8)
        painter.end()


class PulseCard(QWidget):
    """Bloco da barra lateral: legenda, estado em palavras e a linha de pulso."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 4, 0)
        caption = QLabel(tr("PULSO"))
        caption.setObjectName("NavCaption")
        self.state = QLabel("")
        self.state.setObjectName("PulseState")
        row.addWidget(caption)
        row.addStretch(1)
        row.addWidget(self.state)
        self.line = PulseLine()
        layout.addLayout(row)
        layout.addWidget(self.line)
        self.setToolTip(tr("O pulso acompanha o processador: bate mais depressa quando o PC trabalha mais."))

    def set_load(self, cpu_percent: float) -> None:
        self.line.set_load(cpu_percent)
        if cpu_percent < 30:
            word = tr("calmo")
        elif cpu_percent < 70:
            word = tr("ativo")
        else:
            word = tr("acelerado")
        self.state.setText(f"{word} · {int(round(cpu_percent))} %")


# --------------------------------------------------------------------------- #
# Traço do título
# --------------------------------------------------------------------------- #
class TitleMark(QWidget):
    """Pequeno traço de pulso que se desenha por baixo do título da página."""

    POINTS: Tuple[Tuple[float, float], ...] = (
        (1, 8), (20, 8), (24, 6), (28, 11), (33, 2.5), (38, 13.5), (42, 8), (64, 8),
    )

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(70, 16)
        self._progress = 1.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(650)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(self._set_progress)

    def _set_progress(self, value) -> None:
        self._progress = float(value)
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._anim.stop()
        if anim.enabled():
            self._set_progress(0.0)
            # Espera que a transição de página acabe, para o traço se ver a nascer.
            QTimer.singleShot(anim.PAGE_MS - 60, self._play)
        else:
            self._set_progress(1.0)

    def _play(self) -> None:
        if self.isVisible():
            self._anim.start()
        else:
            self._progress = 1.0

    def paintEvent(self, _event) -> None:  # noqa: N802
        if self._progress <= 0:
            return
        points = self.POINTS
        lengths: List[float] = [
            math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:])
        ]
        remaining = sum(lengths) * self._progress
        path = QPainterPath(QPointF(*points[0]))
        for (a, b), length in zip(zip(points, points[1:]), lengths):
            if remaining >= length:
                path.lineTo(*b)
                remaining -= length
                continue
            part = remaining / length if length else 0.0
            path.lineTo(a[0] + (b[0] - a[0]) * part, a[1] + (b[1] - a[1]) * part)
            break
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(theme.qcolor(INK), 2.0)
        pen.setJoinStyle(Qt.RoundJoin)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.drawPath(path)
        # Cabeça do traço: ponto lima com contorno, como no monitor.
        head = path.currentPosition()
        painter.setPen(QPen(theme.qcolor(INK), 1.4))
        painter.setBrush(QColor(theme.LIME))
        painter.drawEllipse(head, 3.6, 3.6)
        painter.end()


# --------------------------------------------------------------------------- #
# Anéis de carga (Painel)
# --------------------------------------------------------------------------- #
class LoadRings(QWidget):
    """Três anéis concêntricos: processador (fora), memória, disco (dentro)."""

    # (cor, espessura) — cores fixas: o mostrador é sempre grafite.
    STYLES = ((theme.LIME, 7.0), (theme.SCREEN_SOFT, 5.0), (theme.SCREEN_MUTED, 4.0))
    GAP = 4.0
    PAD = 9.0

    def __init__(self, size: int = 118, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._values = [0.0, 0.0, 0.0]
        self._center = "—"
        self._anims = [
            anim.AnimatedValue(self, lambda v, i=i: self._set(i, v), duration=600) for i in range(3)
        ]

    def _set(self, index: int, value: float) -> None:
        self._values[index] = value
        self.update()

    def set_values(self, cpu: float, ram: float, disk: float) -> None:
        for animated, value in zip(self._anims, (cpu, ram, disk)):
            animated.set(max(0.0, min(100.0, float(value))))
        self._center = str(int(round(cpu)))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        # Mostrador: disco grafite com marcas de escala a cada 10 %.
        dial = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(theme.GRAPHITE_3), 1))
        painter.setBrush(QColor(theme.GRAPHITE))
        painter.drawEllipse(dial)
        center = dial.center()
        radius = dial.width() / 2
        painter.setPen(QPen(QColor(theme.GRAPHITE_4), 1.2))
        for i in range(20):
            angle = math.radians(i * 18)
            inner = radius - (5.5 if i % 5 == 0 else 3.5)
            painter.drawLine(QPointF(center.x() + math.sin(angle) * inner, center.y() - math.cos(angle) * inner),
                             QPointF(center.x() + math.sin(angle) * (radius - 1.5),
                                     center.y() - math.cos(angle) * (radius - 1.5)))
        inset = self.PAD
        hole = QRectF(self.rect())
        for (color, thickness), value in zip(self.STYLES, self._values):
            margin = inset + thickness / 2 + 1
            rect = QRectF(self.rect()).adjusted(margin, margin, -margin, -margin)
            track = QPen(QColor(theme.GRAPHITE_3), thickness)
            painter.setPen(track)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(rect)
            if value > 0.2:
                pen = QPen(QColor(color), thickness)
                pen.setCapStyle(Qt.RoundCap)
                painter.setPen(pen)
                # Ângulos em 1/16 de grau; começa às 12 h e roda no sentido dos ponteiros.
                painter.drawArc(rect, 90 * 16, -int(value * 3.6 * 16))
            inset += thickness + self.GAP
            hole = rect
        painter.setFont(theme.display_font(15, 600))
        painter.setPen(QColor(theme.LIME))
        painter.drawText(hole, Qt.AlignCenter, self._center)
        painter.end()


def rings_legend(cpu: float, ram: float, disk: float, disk_name: str) -> str:
    """Legenda (HTML) dos anéis, com a mesma cor de cada anel."""
    rows = (
        (theme.LIME, tr("Processador"), cpu),
        (theme.SCREEN_SOFT, tr("Memória"), ram),
        (theme.SCREEN_MUTED, tr("Disco {nome}", nome=disk_name) if disk_name else tr("Disco"), disk),
    )
    # A legenda vive dentro de um ecrã grafite (cores fixas).
    return "<br>".join(
        f"<span style='color:{color}'>■</span>&nbsp; "
        f"<span style='color:{theme.SCREEN_MUTED}'>{label}</span>&nbsp; "
        f"<b style='color:{theme.SCREEN_TEXT}'>{int(round(value))} %</b>"
        for color, label, value in rows
    )


def load_sentence(cpu: float, ram: float) -> str:
    """Frase curta sobre o estado do PC, a partir da medição mais alta."""
    if cpu >= ram:
        what, value = tr("processador"), cpu
    else:
        what, value = tr("memória"), ram
    shown = int(round(value))
    if value < 75:
        return tr("Tudo calmo: o PC tem folga.")
    if value < 90:
        return tr("A trabalhar: {what} a {value} %.", what=what, value=shown)
    return tr("Sob carga: {what} a {value} %.", what=what, value=shown)
