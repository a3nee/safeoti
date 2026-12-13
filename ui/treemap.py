"""Mapa do espaço (treemap): cada bloco tem área proporcional ao tamanho.

Disposição "squarified" (Bruls, Huizing e van Wijk): os blocos ficam o mais
próximo possível de quadrados, o que torna os tamanhos fáceis de comparar.
Cores em tons de cinzento, do mais escuro (maior) para o mais claro, para
seguir a identidade preto/branco da aplicação (e o tema escuro).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Optional, Sequence, Tuple

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from ui import theme

# Do maior para o menor bloco: escala grafite-verde da identidade (tema claro).
SHADES = ("#0d0f0d", "#1d221d", "#2a302a", "#3a413a", "#4a5249", "#5c645a",
          "#737b71", "#8b9388", "#a3aa9f", "#bcc2b7", "#d1d6cb", "#dde1d7")
# No tema escuro, blocos quase brancos ofuscam: escala própria, de médio a escuro.
DARK_SHADES = ("#6f786c", "#636b60", "#596156", "#50574d", "#484e45", "#41473f",
               "#3b4139", "#363b34", "#313630", "#2d312c", "#292d28", "#252924")
GAP = 3.0
RADIUS = 7.0
MAX_BLOCKS = 48


@dataclass
class Block:
    label: str
    size: int
    payload: Any = None
    kind: str = "dir"       # "dir" | "files" | "rest"
    tooltip: str = ""
    caption: str = ""       # segunda linha (tamanho, percentagem)
    rect: QRectF = field(default_factory=QRectF)
    color: str = "#111111"  # cor final (já do tema ativo)


def _worst(row: Sequence[float], side: float) -> float:
    total = sum(row)
    if total <= 0 or side <= 0:
        return float("inf")
    s2, side2 = total * total, side * side
    return max(max(side2 * r / s2, s2 / (side2 * r)) for r in row if r > 0)


def squarify(values: Sequence[float], x: float, y: float, w: float, h: float) -> List[Tuple[float, float, float, float]]:
    """Retângulos (x, y, largura, altura) para ``values`` (ordenados do maior para o menor)."""
    total = float(sum(values))
    if total <= 0 or w <= 0 or h <= 0:
        return [(x, y, 0.0, 0.0) for _ in values]
    scale = w * h / total
    areas = [v * scale for v in values]
    rects: List[Tuple[float, float, float, float]] = []
    i = 0
    while i < len(areas):
        side = min(w, h)
        row = [areas[i]]
        i += 1
        while i < len(areas) and _worst(row + [areas[i]], side) <= _worst(row, side):
            row.append(areas[i])
            i += 1
        row_sum = sum(row)
        if w >= h:  # coluna encostada à esquerda
            col_w = row_sum / h if h else 0
            yy = y
            for area in row:
                rh = area / col_w if col_w else 0
                rects.append((x, yy, col_w, rh))
                yy += rh
            x += col_w
            w -= col_w
        else:  # linha encostada em cima
            row_h = row_sum / w if w else 0
            xx = x
            for area in row:
                rw = area / row_h if row_h else 0
                rects.append((xx, y, rw, row_h))
                xx += rw
            y += row_h
            h -= row_h
    return rects


def _is_dark(color: QColor) -> bool:
    return (0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()) < 140


class Treemap(QWidget):
    """Mapa de blocos. Clique seleciona; duplo clique entra na pasta."""

    selected = Signal(object)            # Block ou None
    activated = Signal(object)           # Block (duplo clique)
    menu_requested = Signal(object, QPoint)  # Block, posição global

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(220)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_menu)
        self._blocks: List[Block] = []
        self._hover: Optional[Block] = None
        self._selected: Optional[Block] = None
        self._empty_text = ""

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(600, 380)

    # ---------------------------------------------------------------- dados --
    def set_empty_text(self, text: str) -> None:
        self._empty_text = text
        self.update()

    def set_blocks(self, blocks: List[Block], keep_selection: Any = None) -> None:
        """Mostra ``blocks`` (são ordenados e cortados a MAX_BLOCKS pelo chamador)."""
        self._blocks = [b for b in blocks if b.size > 0]
        self._hover = None
        self._selected = None
        if keep_selection is not None:
            self._selected = next((b for b in self._blocks if b.payload is keep_selection), None)
        dark = theme.is_dark()
        shades = DARK_SHADES if dark else SHADES
        for rank, block in enumerate(self._blocks):
            if block.kind == "rest":
                block.color = "#1f231e" if dark else "#e3e7dc"
            else:
                block.color = shades[min(rank, len(shades) - 1)]
        self._layout()
        self.update()
        self.selected.emit(self._selected)

    def selected_block(self) -> Optional[Block]:
        return self._selected

    def clear_selection(self) -> None:
        if self._selected is not None:
            self._selected = None
            self.update()
            self.selected.emit(None)

    # -------------------------------------------------------------- desenho --
    def _layout(self) -> None:
        area = QRectF(self.rect()).adjusted(0, 0, -GAP, -GAP)
        rects = squarify([b.size for b in self._blocks], area.x(), area.y(), area.width(), area.height())
        for block, (x, y, w, h) in zip(self._blocks, rects):
            block.rect = QRectF(x + GAP / 2, y + GAP / 2, max(0.0, w - GAP), max(0.0, h - GAP))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._layout()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if not self._blocks:
            painter.setPen(theme.qcolor("#8a8a8a"))
            painter.drawText(self.rect(), int(Qt.AlignCenter | Qt.TextWordWrap), self._empty_text)
            painter.end()
            return
        title_font = QFont(self.font())
        title_font.setWeight(QFont.DemiBold)
        small_font = QFont(self.font())
        small_font.setPointSizeF(max(7.0, small_font.pointSizeF() - 1.5))
        title_m = QFontMetrics(title_font)
        small_m = QFontMetrics(small_font)
        for block in self._blocks:
            rect = block.rect
            if rect.width() < 1 or rect.height() < 1:
                continue
            color = QColor(block.color)  # já escolhida para o tema ativo
            if block is self._selected:
                color = QColor(theme.LIME)  # o bloco escolhido acende a lima
            elif block is self._hover:
                color = color.lighter(118) if _is_dark(color) else color.darker(108)
            path = QPainterPath()
            radius = min(RADIUS, rect.width() / 3, rect.height() / 3)
            path.addRoundedRect(rect, radius, radius)
            painter.fillPath(path, color)
            if block is self._selected:
                painter.setPen(QPen(QColor(theme.LIME_DEEP), 1.5))
                painter.drawPath(path)
            # Texto só se couber.
            if rect.width() < 54 or rect.height() < 24:
                continue
            ink = QColor("#ffffff") if _is_dark(color) else QColor("#111111")
            inner = rect.adjusted(10, 7, -8, -6)
            painter.setFont(title_font)
            painter.setPen(ink)
            painter.drawText(QRectF(inner.left(), inner.top(), inner.width(), title_m.height()),
                             int(Qt.AlignLeft | Qt.AlignTop),
                             title_m.elidedText(block.label, Qt.ElideMiddle, int(inner.width())))
            if block.caption and inner.height() >= title_m.height() + small_m.height():
                muted = QColor(ink)
                muted.setAlpha(175)
                painter.setFont(small_font)
                painter.setPen(muted)
                painter.drawText(QRectF(inner.left(), inner.top() + title_m.height() + 1, inner.width(),
                                        small_m.height()), int(Qt.AlignLeft | Qt.AlignTop),
                                 small_m.elidedText(block.caption, Qt.ElideRight, int(inner.width())))
        painter.end()

    # ------------------------------------------------------------ interação --
    def _block_at(self, pos) -> Optional[Block]:
        for block in self._blocks:
            if block.rect.contains(pos):
                return block
        return None

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        block = self._block_at(event.position())
        if block is not self._hover:
            self._hover = block
            self.setCursor(Qt.PointingHandCursor if block is not None and block.kind == "dir" else Qt.ArrowCursor)
            self.update()
            if block is not None and block.tooltip:
                QToolTip.showText(event.globalPosition().toPoint(), block.tooltip, self)
            else:
                QToolTip.hideText()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = None
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() in (Qt.LeftButton, Qt.RightButton):
            block = self._block_at(event.position())
            if block is not None and block.kind == "rest":
                block = None
            if block is not self._selected:
                self._selected = block
                self.update()
                self.selected.emit(block)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        block = self._block_at(event.position())
        if block is not None and event.button() == Qt.LeftButton:
            self.activated.emit(block)
        super().mouseDoubleClickEvent(event)

    def _on_menu(self, pos) -> None:
        block = self._block_at(pos)
        if block is not None and block.kind != "rest":
            self.menu_requested.emit(block, self.mapToGlobal(pos))
