"""Página "Espaço em disco": que pastas, ficheiros e tipos de ficheiro ocupam mais espaço."""

from __future__ import annotations

import logging
import os
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import diskspace
from core.diskspace import DirNode, DiskSpaceError, FileEntry, ScanResult
from core.i18n import current_language, format_decimal, tr
from core.utils import IS_WINDOWS, format_bytes
from ui.common import (
    PAGE_MARGINS,
    PAGE_SPACING,
    PageBase,
    StatusLine,
    button,
    confirm,
    page_header,
    show_error,
    show_warning,
    style_table,
)
from ui.treemap import MAX_BLOCKS, Block, Treemap
from ui.widgets import ROLE_FRACTION, ROLE_SUBTEXT, BarDelegate, SegmentedControl, TwoLineDelegate
from ui.workers import TaskWorker, start_task

log = logging.getLogger("safeoti.ui.diskspace")

TAB_MAP, TAB_TREE, TAB_FILES, TAB_TYPES = range(4)
COL_NAME, COL_SIZE, COL_SHARE, COL_FILES = range(4)
FCOL_NAME, FCOL_FOLDER, FCOL_DATE, FCOL_SIZE = range(4)
TCOL_NAME, TCOL_SIZE, TCOL_FILES = range(3)

ROLE_NODE = Qt.UserRole          # DirNode / FileEntry
ROLE_KIND = Qt.UserRole + 1      # "dir" | "files" | "file"
ROLE_SORT = Qt.UserRole + 2      # chave de ordenação por coluna
ROLE_LOADED = Qt.UserRole + 3    # filhos já criados (carregamento preguiçoso)
ROLE_PATH = Qt.UserRole + 5      # caminho (lista de ficheiros)
ROLE_TYPE = Qt.UserRole + 6      # id do tipo de ficheiro


def _count(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def _share_text(fraction: float) -> str:
    return f"{format_decimal(fraction * 100, 1)} %"


def _date(timestamp: float) -> str:
    if not timestamp:
        return "—"
    fmt = "%Y-%m-%d" if current_language() == "en" else "%d/%m/%Y"
    try:
        return time.strftime(fmt, time.localtime(timestamp))
    except (OverflowError, OSError, ValueError):
        return "—"


@dataclass
class Selection:
    kind: str          # "dir" | "files" | "file"
    path: str
    target: Any        # DirNode ou FileEntry
    is_root: bool = False

    @property
    def size(self) -> int:
        if self.kind == "files":
            return self.target.own_size
        return self.target.size


class _SortItem(QTreeWidgetItem):
    """Ordena pela chave numérica guardada em ROLE_SORT (tamanhos, contagens)."""

    def __lt__(self, other: QTreeWidgetItem) -> bool:  # type: ignore[override]
        tree = self.treeWidget()
        col = tree.sortColumn() if tree else 0
        a, b = self.data(col, ROLE_SORT), other.data(col, ROLE_SORT)
        if a is None or b is None:
            return self.text(col).lower() < other.text(col).lower()
        return a < b


# --------------------------------------------------------------------------- #
# Cartão de unidade
# --------------------------------------------------------------------------- #
class DriveCard(QFrame):
    """Unidade (ou pasta escolhida) com barra de ocupação. Clicar escolhe-a."""

    clicked = Signal(str)

    def __init__(self, path: str, title: str, meta: str, fraction: Optional[float], icon_name: str = "disco",
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        from ui.icons import pixmap

        self.path = path
        self.setObjectName("DriveCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(190)
        self.setMaximumWidth(280)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        icon = QLabel()
        icon.setPixmap(pixmap(icon_name, "#111111", 18))
        icon.setFixedSize(18, 18)
        self.title = QLabel(title)
        self.title.setObjectName("DriveTitle")
        top.addWidget(icon)
        top.addWidget(self.title, 1)
        layout.addLayout(top)
        bar = QProgressBar()
        bar.setRange(0, 1000)
        bar.setTextVisible(False)
        bar.setValue(int(round((fraction or 0) * 1000)))
        bar.setVisible(fraction is not None)
        layout.addWidget(bar)
        self.meta = QLabel(meta)
        self.meta.setObjectName("DriveMeta")
        layout.addWidget(self.meta)
        self.set_selected(False)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", "true" if selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.isEnabled() and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.path)
        super().mouseReleaseEvent(event)


# --------------------------------------------------------------------------- #
# Página
# --------------------------------------------------------------------------- #
class DiskSpacePage(PageBase):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._worker: Optional[TaskWorker] = None
        self._recycle_worker: Optional[TaskWorker] = None
        self._result: Optional[ScanResult] = None
        self._loaded = False
        self._target = ""
        self._custom: List[str] = []
        self._cards: Dict[str, DriveCard] = {}
        self._map_node: Optional[DirNode] = None
        self._build()

    # ------------------------------------------------------------- UI --
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)
        layout.addWidget(page_header(
            tr("Espaço em disco"),
            tr("Descubra que pastas, ficheiros e tipos de ficheiro ocupam mais espaço. Nada é apagado sem "
               "confirmação, e o que remover vai para a Reciclagem."),
        ))

        # ---- Unidades
        top = QHBoxLayout()
        top.setSpacing(12)
        self.drive_row = QHBoxLayout()
        self.drive_row.setContentsMargins(0, 0, 0, 0)
        self.drive_row.setSpacing(10)
        drives_widget = QWidget()
        drives_widget.setLayout(self.drive_row)
        self.drive_scroll = QScrollArea()
        self.drive_scroll.setWidget(drives_widget)
        self.drive_scroll.setWidgetResizable(True)
        self.drive_scroll.setFrameShape(QFrame.NoFrame)
        self.drive_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.drive_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.drive_scroll.setFixedHeight(96)
        top.addWidget(self.drive_scroll, 1)
        side = QVBoxLayout()
        side.setSpacing(8)
        self.btn_scan = button(tr("Analisar"), "primary", icon_name="pesquisa")
        self.btn_scan.clicked.connect(self._scan_or_cancel)
        self.btn_scan.setMinimumWidth(150)
        self.btn_folder = button(tr("Escolher pasta…"), icon_name="pasta")
        self.btn_folder.clicked.connect(self._choose_folder)
        side.addWidget(self.btn_scan)
        side.addWidget(self.btn_folder)
        side.addStretch(1)
        top.addLayout(side)
        layout.addLayout(top)

        self.progress = QProgressBar()
        self.progress.setObjectName("TaskProgress")
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        # ---- Vistas e ações
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.tabs = SegmentedControl([tr("Mapa"), tr("Pastas"), tr("Maiores ficheiros"), tr("Tipos de ficheiro")])
        self.tabs.changed.connect(self._show_tab)
        bar.addWidget(self.tabs)
        bar.addStretch(1)
        self.btn_open = button(tr("Abrir no Explorador"), icon_name="abrir")
        self.btn_open.clicked.connect(self._open_selected)
        bar.addWidget(self.btn_open)
        self.btn_recycle = button(tr("Enviar para a Reciclagem"), "danger", icon_name="lixo")
        self.btn_recycle.clicked.connect(self._recycle_selected)
        bar.addWidget(self.btn_recycle)
        layout.addLayout(bar)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_map())
        self.stack.addWidget(self._build_tree())
        self.stack.addWidget(self._build_files())
        self.stack.addWidget(self._build_types())
        layout.addWidget(self.stack, 1)

        self.status = StatusLine()
        self.status.set_message(tr("Escolha uma unidade ou pasta e carregue em 'Analisar'."))
        layout.addWidget(self.status)

        self._show_tab(TAB_MAP)

    def _build_map(self) -> QWidget:
        card = QFrame()
        card.setObjectName("Card")
        box = QVBoxLayout(card)
        box.setContentsMargins(12, 10, 12, 12)
        box.setSpacing(8)
        crumbs_row = QHBoxLayout()
        crumbs_row.setSpacing(0)
        self.btn_up = button("", tooltip=tr("Subir um nível"), icon_name="seta_cima")
        self.btn_up.setObjectName("Crumb")
        self.btn_up.clicked.connect(self._map_up)
        crumbs_row.addWidget(self.btn_up)
        crumbs_row.addSpacing(4)
        self.crumbs = QHBoxLayout()
        self.crumbs.setSpacing(0)
        crumbs_row.addLayout(self.crumbs)
        crumbs_row.addStretch(1)
        self.map_info = QLabel("")
        self.map_info.setObjectName("MutedLabel")
        crumbs_row.addWidget(self.map_info)
        box.addLayout(crumbs_row)
        self.treemap = Treemap()
        self.treemap.set_empty_text(tr("Analise uma unidade ou pasta para ver o mapa do espaço.\n"
                                       "Cada bloco é uma pasta, com área proporcional ao tamanho."))
        self.treemap.selected.connect(lambda _b: self._update_buttons())
        self.treemap.activated.connect(self._map_activate)
        self.treemap.menu_requested.connect(lambda _b, pos: self._context_menu(pos))
        box.addWidget(self.treemap, 1)
        hint = QLabel(tr("Clique para selecionar · duplo clique para entrar na pasta · botão direito para mais opções"))
        hint.setObjectName("MutedLabel")
        box.addWidget(hint)
        return card

    def _build_tree(self) -> QTreeWidget:
        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels([tr("Nome"), tr("Tamanho"), tr("% do pai"), tr("Ficheiros")])
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tree.setItemDelegateForColumn(COL_SHARE, BarDelegate(self.tree, "100,0 %"))
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(lambda pos: self._view_menu(self.tree, pos))
        self.tree.itemExpanded.connect(self._populate)
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        header.setSectionResizeMode(COL_SIZE, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(COL_SHARE, QHeaderView.Interactive)
        header.setSectionResizeMode(COL_FILES, QHeaderView.ResizeToContents)
        self.tree.setColumnWidth(COL_SHARE, 220)
        for col in (COL_SIZE, COL_FILES):
            self.tree.headerItem().setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(COL_SIZE, Qt.DescendingOrder)
        self.tree.setTextElideMode(Qt.ElideMiddle)
        style_table(self.tree)
        return self.tree

    def _build_files(self) -> QWidget:
        page = QWidget()
        box = QVBoxLayout(page)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.type_filter = QComboBox()
        self.type_filter.setMinimumWidth(240)
        self.type_filter.setToolTip(tr("Mostrar só um tipo de ficheiro"))
        self.type_filter.currentIndexChanged.connect(lambda _i: self._fill_files())
        row.addWidget(self.type_filter)
        self.files_info = QLabel("")
        self.files_info.setObjectName("MutedLabel")
        row.addWidget(self.files_info, 1)
        box.addLayout(row)
        self.files = QTreeWidget()
        self.files.setColumnCount(4)
        self.files.setHeaderLabels([tr("Nome"), tr("Pasta"), tr("Modificado"), tr("Tamanho")])
        self.files.setRootIsDecorated(False)
        self.files.setUniformRowHeights(True)
        self.files.setSelectionMode(QAbstractItemView.SingleSelection)
        self.files.setContextMenuPolicy(Qt.CustomContextMenu)
        self.files.customContextMenuRequested.connect(lambda pos: self._view_menu(self.files, pos))
        self.files.itemSelectionChanged.connect(self._update_buttons)
        self.files.itemDoubleClicked.connect(lambda *_: self._open_selected())
        fheader = self.files.header()
        fheader.setStretchLastSection(False)
        fheader.setSectionResizeMode(FCOL_NAME, QHeaderView.Interactive)
        fheader.setSectionResizeMode(FCOL_FOLDER, QHeaderView.Stretch)
        fheader.setSectionResizeMode(FCOL_DATE, QHeaderView.ResizeToContents)
        fheader.setSectionResizeMode(FCOL_SIZE, QHeaderView.ResizeToContents)
        self.files.setColumnWidth(FCOL_NAME, 280)
        self.files.headerItem().setTextAlignment(FCOL_SIZE, Qt.AlignRight | Qt.AlignVCenter)
        self.files.setSortingEnabled(True)
        self.files.sortByColumn(FCOL_SIZE, Qt.DescendingOrder)
        self.files.setTextElideMode(Qt.ElideMiddle)
        style_table(self.files)
        box.addWidget(self.files, 1)
        return page

    def _build_types(self) -> QTreeWidget:
        self.types = QTreeWidget()
        self.types.setColumnCount(3)
        self.types.setHeaderLabels([tr("Tipo"), tr("Espaço"), tr("Ficheiros")])
        self.types.setRootIsDecorated(False)
        self.types.setSelectionMode(QAbstractItemView.SingleSelection)
        self.types.setItemDelegateForColumn(TCOL_NAME, TwoLineDelegate(self.types))
        self.types.setItemDelegateForColumn(TCOL_SIZE, BarDelegate(self.types, "999,9 GB · 100,0 %"))
        self.types.itemDoubleClicked.connect(self._type_activated)
        self.types.setToolTip(tr("Duplo clique para ver os maiores ficheiros deste tipo."))
        theader = self.types.header()
        theader.setStretchLastSection(False)
        theader.setSectionResizeMode(TCOL_NAME, QHeaderView.Stretch)
        theader.setSectionResizeMode(TCOL_SIZE, QHeaderView.Interactive)
        theader.setSectionResizeMode(TCOL_FILES, QHeaderView.ResizeToContents)
        self.types.setColumnWidth(TCOL_SIZE, 360)
        for col in (TCOL_SIZE, TCOL_FILES):
            self.types.headerItem().setTextAlignment(col, Qt.AlignRight | Qt.AlignVCenter)
        style_table(self.types)
        return self.types

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._loaded:
            self._loaded = True
            self._load_drives()

    # ------------------------------------------------------- unidades --
    def _load_drives(self) -> None:
        while self.drive_row.count():
            item = self.drive_row.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._cards.clear()
        for drive in diskspace.list_drives():
            name = drive.mountpoint.rstrip("\\/") or drive.mountpoint
            title = f"{name}  {drive.label}" if drive.label else name
            meta = tr("{free} livres de {total}", free=format_bytes(drive.free), total=format_bytes(drive.total))
            fraction = drive.used / drive.total if drive.total else 0.0
            self._add_card(drive.mountpoint, title, meta, fraction)
        for path in self._custom:
            self._add_card(path, os.path.basename(path.rstrip("\\/")) or path, path, None, "pasta")
        self.drive_row.addStretch(1)
        if not self._target or self._target not in self._cards:
            self._target = next(iter(self._cards), "")
        self._select_card(self._target)

    def _add_card(self, path: str, title: str, meta: str, fraction: Optional[float], icon_name: str = "disco") -> None:
        card = DriveCard(path, title, meta, fraction, icon_name)
        card.setToolTip(path)
        card.clicked.connect(self._select_card)
        self.drive_row.addWidget(card)
        self._cards[path] = card

    def _select_card(self, path: str) -> None:
        if self.is_busy():
            return
        self._target = path
        for card_path, card in self._cards.items():
            card.set_selected(card_path == path)
        self._update_buttons()

    def _choose_folder(self) -> None:
        start = self._target or os.path.expanduser("~")
        path = QFileDialog.getExistingDirectory(self, tr("Escolher pasta para analisar"), start)
        if not path:
            return
        path = os.path.normpath(path)
        if path not in self._custom and path not in self._cards:
            self._custom.append(path)
        self._target = path
        self._load_drives()
        self._start_scan()

    # -------------------------------------------------------- análise --
    def is_busy(self) -> bool:
        return any(w is not None and w.isRunning() for w in (self._worker, self._recycle_worker))

    def _scanning(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def _set_busy(self, busy: bool, scanning: bool = False) -> None:
        self.btn_folder.setEnabled(not busy)
        for card in self._cards.values():
            card.setEnabled(not busy)
        if scanning:
            self.btn_scan.setText(tr("Cancelar"))
            self.btn_scan.setProperty("variant", "")
        else:
            self.btn_scan.setText(tr("Analisar"))
            self.btn_scan.setProperty("variant", "primary")
        self.btn_scan.style().unpolish(self.btn_scan)
        self.btn_scan.style().polish(self.btn_scan)
        self.btn_scan.setEnabled(scanning or not busy)
        self.progress.setVisible(busy)
        if busy:
            self.progress.setRange(0, 0)
        self._update_buttons()

    def _scan_or_cancel(self) -> None:
        if self._scanning():
            self._cancel()
        else:
            self._start_scan()

    def _start_scan(self) -> None:
        root = self._target
        if not root or self.is_busy():
            return
        self.tree.clear()
        self.files.clear()
        self.types.clear()
        self._result = None
        self._map_node = None
        self.treemap.set_blocks([])
        self._update_crumbs()
        self._set_busy(True, scanning=True)
        self.status.set_message(tr("A analisar {path}…", path=root))
        self._worker = start_task(
            _scan_job, root, with_progress=True,
            on_success=self._on_scan_done, on_error=self._on_error,
            on_progress=self._on_progress, on_cancel=self._on_cancelled,
        )

    def _cancel(self) -> None:
        if self._scanning():
            self._worker.cancel()
            self.btn_scan.setEnabled(False)
            self.status.set_message(tr("A cancelar…"), "warning")

    def _on_progress(self, percent: int, path: str) -> None:
        if percent > 0:
            if self.progress.maximum() == 0:
                self.progress.setRange(0, 100)
            self.progress.setValue(min(100, percent))
        self.status.set_message(tr("A analisar: {path}", path=path))

    def _on_cancelled(self) -> None:
        self._worker = None  # a thread ainda está a terminar; já não conta como ocupada
        self._set_busy(False)
        self.status.set_message(tr("Análise cancelada."), "warning")

    def _on_error(self, message: str) -> None:
        self._worker = None
        self._set_busy(False)
        self.status.set_message(message, "error")
        self.status_message.emit(message)

    def _on_scan_done(self, outcome) -> None:
        self._worker = None
        self._set_busy(False)
        if isinstance(outcome, str):  # erro com mensagem pronta
            self._on_error(outcome)
            return
        result: ScanResult = outcome
        self._result = result
        self._map_node = result.root
        self._fill_views()
        root = result.root
        parts = [tr("{size} em {files} ficheiros e {folders} pastas ({seconds} s).",
                    size=format_bytes(root.size), files=_count(root.file_count),
                    folders=_count(result.dir_count), seconds=format_decimal(result.elapsed, 1))]
        if result.inaccessible:
            parts.append(tr("{count} itens sem acesso foram ignorados.", count=_count(result.inaccessible)))
        if result.links_skipped:
            parts.append(tr("{count} atalhos (symlinks/junctions) não foram seguidos.",
                            count=_count(result.links_skipped)))
        self.status.set_message(" ".join(parts), "success")
        self.status_message.emit(tr("Análise de espaço concluída: {size}", size=format_bytes(root.size)))

    def _fill_views(self) -> None:
        result = self._result
        if result is None:
            return
        self.tree.setUpdatesEnabled(False)
        self.tree.clear()
        root_item = self._make_dir_item(result.root, result.root.size)
        root_item.setText(COL_NAME, result.root.path)
        self.tree.addTopLevelItem(root_item)
        root_item.setExpanded(True)  # cria o primeiro nível
        self.tree.setUpdatesEnabled(True)
        self._fill_type_filter()
        self._fill_files()
        self._fill_types()
        self._fill_map()

    # ------------------------------------------------------------ mapa --
    def _fill_map(self, keep: Any = None) -> None:
        node = self._map_node
        if node is None or self._result is None:
            self.treemap.set_blocks([])
            self._update_crumbs()
            return
        total = node.size or 1
        blocks: List[Block] = []
        children = node.sorted_children()
        for child in children[:MAX_BLOCKS]:
            share = child.size / total
            caption = f"{format_bytes(child.size)} · {_share_text(share)}"
            tip = f"{child.path}\n{format_bytes(child.size)} · {_share_text(share)} · " + \
                tr("{count} ficheiros", count=_count(child.file_count))
            if child.inaccessible:
                tip += "\n" + tr("Sem acesso: o conteúdo desta pasta não foi contado.")
            blocks.append(Block(child.name, child.size, child, "dir", tip, caption))
        rest = children[MAX_BLOCKS:]
        if node.own_size:
            share = node.own_size / total
            blocks.append(Block(tr("(ficheiros nesta pasta)"), node.own_size, node, "files",
                                tr("{count} ficheiros diretamente dentro de {path}", count=_count(node.own_files),
                                   path=node.path) + f"\n{format_bytes(node.own_size)}",
                                f"{format_bytes(node.own_size)} · {_share_text(share)}"))
        if rest:
            rest_size = sum(c.size for c in rest)
            blocks.append(Block(tr("Outras {count} pastas", count=len(rest)), rest_size, None, "rest",
                                tr("Outras {count} pastas, mais pequenas ({size})", count=len(rest),
                                   size=format_bytes(rest_size)),
                                format_bytes(rest_size)))
        blocks.sort(key=lambda b: b.size, reverse=True)
        self.treemap.set_empty_text(tr("Esta pasta está vazia."))
        self.treemap.set_blocks(blocks, keep_selection=keep)
        self.map_info.setText(tr("{size} · {count} ficheiros", size=format_bytes(node.size),
                                 count=_count(node.file_count)))
        self._update_crumbs()

    def _update_crumbs(self) -> None:
        while self.crumbs.count():
            item = self.crumbs.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        node = self._map_node
        self.btn_up.setEnabled(node is not None and node.parent is not None)
        if node is None:
            self.map_info.setText("")
            return
        chain = []
        current: Optional[DirNode] = node
        while current is not None:
            chain.append(current)
            current = current.parent
        chain.reverse()
        if len(chain) > 6:  # caminhos muito fundos: raiz … últimos níveis
            chain = chain[:1] + [None] + chain[-4:]
        for i, part in enumerate(chain):
            if i:
                sep = QLabel("›")
                sep.setObjectName("CrumbSep")
                self.crumbs.addWidget(sep)
            if part is None:
                dots = QLabel("…")
                dots.setObjectName("CrumbSep")
                self.crumbs.addWidget(dots)
                continue
            text = part.path.rstrip("\\/") if part.parent is None else part.name
            crumb = QPushButton(text)
            crumb.setObjectName("Crumb")
            crumb.setCursor(Qt.PointingHandCursor)
            crumb.setEnabled(part is not node)
            crumb.clicked.connect(lambda _=False, n=part: self._map_go(n))
            self.crumbs.addWidget(crumb)

    def _map_go(self, node: DirNode, keep: Any = None) -> None:
        self._map_node = node
        self._fill_map(keep)
        self._update_buttons()

    def _map_up(self) -> None:
        if self._map_node is not None and self._map_node.parent is not None:
            child = self._map_node
            self._map_go(child.parent, keep=child)

    def _map_activate(self, block: Block) -> None:
        if block.kind == "dir" and isinstance(block.payload, DirNode) and block.payload.children:
            self._map_go(block.payload)
        elif block.kind in ("dir", "files"):
            self._open_selected()

    # --------------------------------------------------------- árvore --
    def _make_dir_item(self, node: DirNode, parent_size: int) -> QTreeWidgetItem:
        item = _SortItem()
        item.setData(COL_NAME, ROLE_NODE, node)
        item.setData(COL_NAME, ROLE_KIND, "dir")
        item.setData(COL_NAME, ROLE_LOADED, False)
        item.setText(COL_NAME, node.name)
        if node.children or node.own_files:
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
        else:
            item.setChildIndicatorPolicy(QTreeWidgetItem.DontShowIndicator)
        self._update_dir_item(item, parent_size)
        return item

    def _update_dir_item(self, item: QTreeWidgetItem, parent_size: int) -> None:
        kind = item.data(COL_NAME, ROLE_KIND)
        node: DirNode = item.data(COL_NAME, ROLE_NODE)
        if kind == "files":
            size, files = node.own_size, node.own_files
        else:
            size, files = node.size, node.file_count
            tip = node.path
            if node.inaccessible:
                tip += "\n" + tr("Sem acesso: o conteúdo desta pasta não foi contado.")
            item.setToolTip(COL_NAME, tip)
        fraction = (size / parent_size) if parent_size else 0.0
        item.setText(COL_SIZE, format_bytes(size))
        item.setData(COL_SIZE, ROLE_SORT, size)
        item.setTextAlignment(COL_SIZE, Qt.AlignRight | Qt.AlignVCenter)
        item.setText(COL_SHARE, _share_text(fraction))
        item.setData(COL_SHARE, ROLE_FRACTION, fraction)
        item.setData(COL_SHARE, ROLE_SORT, size)
        item.setText(COL_FILES, _count(files))
        item.setData(COL_FILES, ROLE_SORT, files)
        item.setTextAlignment(COL_FILES, Qt.AlignRight | Qt.AlignVCenter)

    def _populate(self, item: QTreeWidgetItem) -> None:
        if item.data(COL_NAME, ROLE_KIND) != "dir" or item.data(COL_NAME, ROLE_LOADED):
            return
        item.setData(COL_NAME, ROLE_LOADED, True)
        node: DirNode = item.data(COL_NAME, ROLE_NODE)
        children: List[QTreeWidgetItem] = [self._make_dir_item(child, node.size) for child in node.children]
        if node.own_files:
            files_item = _SortItem()
            files_item.setData(COL_NAME, ROLE_NODE, node)
            files_item.setData(COL_NAME, ROLE_KIND, "files")
            files_item.setText(COL_NAME, tr("(ficheiros nesta pasta)"))
            files_item.setToolTip(COL_NAME, tr("Ficheiros diretamente dentro de {path}", path=node.path))
            self._update_dir_item(files_item, node.size)
            children.append(files_item)
        self.tree.setUpdatesEnabled(False)
        item.addChildren(children)
        self.tree.setUpdatesEnabled(True)

    def _item_for_node(self, node: DirNode) -> Optional[QTreeWidgetItem]:
        chain = []
        current: Optional[DirNode] = node
        while current is not None:
            chain.append(current)
            current = current.parent
        chain.reverse()
        item = self.tree.topLevelItem(0)
        if item is None or item.data(COL_NAME, ROLE_NODE) is not chain[0]:
            return None
        for wanted in chain[1:]:
            if not item.data(COL_NAME, ROLE_LOADED):
                return None
            item = next((item.child(i) for i in range(item.childCount())
                         if item.child(i).data(COL_NAME, ROLE_KIND) == "dir"
                         and item.child(i).data(COL_NAME, ROLE_NODE) is wanted), None)
            if item is None:
                return None
        return item

    def _refresh_upwards(self, item: Optional[QTreeWidgetItem]) -> None:
        """Atualiza os números de ``item``, dos seus filhos e de todos os antecessores."""
        while item is not None:
            node: DirNode = item.data(COL_NAME, ROLE_NODE)
            parent = item.parent()
            parent_size = parent.data(COL_NAME, ROLE_NODE).size if parent else node.size
            self._update_dir_item(item, parent_size)
            for i in range(item.childCount()):
                self._update_dir_item(item.child(i), node.size)
            item = parent

    # ----------------------------------------------- ficheiros e tipos --
    def _fill_type_filter(self) -> None:
        self.type_filter.blockSignals(True)
        current = self.type_filter.currentData() or ""
        self.type_filter.clear()
        self.type_filter.addItem(tr("Todos os tipos"), "")
        if self._result is not None:
            for stats in self._result.type_stats():
                self.type_filter.addItem(f"{stats.name} — {format_bytes(stats.size)}", stats.type_id)
        index = self.type_filter.findData(current)
        self.type_filter.setCurrentIndex(max(0, index))
        self.type_filter.blockSignals(False)

    def _fill_files(self) -> None:
        self.files.setSortingEnabled(False)
        self.files.clear()
        entries = self._result.largest_of(self.type_filter.currentData() or "") if self._result else []
        self.files.addTopLevelItems([self._make_file_item(entry) for entry in entries])
        self.files.setSortingEnabled(True)
        if self._result is None:
            self.files_info.setText("")
        elif self.type_filter.currentData():
            self.files_info.setText(tr("Os {count} maiores ficheiros deste tipo.", count=len(entries)))
        else:
            self.files_info.setText(tr("Os {count} maiores ficheiros da análise.", count=len(entries)))
        self._update_buttons()

    def _make_file_item(self, entry: FileEntry) -> QTreeWidgetItem:
        item = _SortItem()
        item.setText(FCOL_NAME, entry.name)
        item.setToolTip(FCOL_NAME, entry.path)
        item.setText(FCOL_FOLDER, entry.folder)
        item.setToolTip(FCOL_FOLDER, entry.folder)
        item.setText(FCOL_DATE, _date(entry.mtime))
        item.setData(FCOL_DATE, ROLE_SORT, entry.mtime)
        item.setText(FCOL_SIZE, format_bytes(entry.size))
        item.setTextAlignment(FCOL_SIZE, Qt.AlignRight | Qt.AlignVCenter)
        item.setData(FCOL_SIZE, ROLE_SORT, entry.size)
        item.setData(FCOL_NAME, ROLE_KIND, "file")
        item.setData(FCOL_NAME, ROLE_PATH, entry.path)
        item.setData(FCOL_NAME, ROLE_NODE, entry)
        return item

    def _fill_types(self) -> None:
        self.types.clear()
        if self._result is None:
            return
        total = self._result.root.size or 1
        biggest = None
        for stats in self._result.type_stats():
            biggest = biggest or stats.size or 1
            exts = self._result.top_extensions(stats.type_id, 5)
            sub = " · ".join(f"{ext or tr('sem extensão')} {format_bytes(size)}" for ext, size, _n in exts)
            item = QTreeWidgetItem([stats.name, f"{format_bytes(stats.size)} · {_share_text(stats.size / total)}",
                                    _count(stats.count)])
            item.setData(TCOL_NAME, ROLE_SUBTEXT, sub)
            item.setData(TCOL_NAME, ROLE_TYPE, stats.type_id)
            item.setData(TCOL_SIZE, ROLE_FRACTION, stats.size / biggest)
            item.setTextAlignment(TCOL_FILES, Qt.AlignRight | Qt.AlignVCenter)
            self.types.addTopLevelItem(item)

    def _type_activated(self, item: QTreeWidgetItem, _col: int = 0) -> None:
        index = self.type_filter.findData(item.data(TCOL_NAME, ROLE_TYPE))
        if index >= 0:
            self.type_filter.setCurrentIndex(index)
        self.tabs.set_current(TAB_FILES)

    # -------------------------------------------------------- seleção --
    def _show_tab(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        self.tabs.set_current(index, emit=False)
        self._update_buttons()

    def _selection(self) -> Optional[Selection]:
        tab = self.stack.currentIndex()
        if tab == TAB_MAP:
            block = self.treemap.selected_block()
            if block is None or block.kind not in ("dir", "files"):
                return None
            node: DirNode = block.payload
            return Selection(block.kind, node.path, node, block.kind == "dir" and node.parent is None)
        if tab == TAB_TREE:
            items = self.tree.selectedItems()
            if not items:
                return None
            item = items[0]
            node = item.data(COL_NAME, ROLE_NODE)
            kind = item.data(COL_NAME, ROLE_KIND)
            return Selection(kind, node.path, node, kind == "dir" and node.parent is None)
        if tab == TAB_FILES:
            items = self.files.selectedItems()
            if not items:
                return None
            entry: FileEntry = items[0].data(FCOL_NAME, ROLE_NODE)
            return Selection("file", entry.path, entry)
        return None

    def _update_buttons(self) -> None:
        sel = self._selection()
        busy = self.is_busy()
        self.btn_scan.setEnabled(self._scanning() or (not busy and bool(self._target)))
        self.btn_open.setEnabled(sel is not None)
        self.btn_recycle.setEnabled(sel is not None and not busy and sel.kind in ("dir", "file") and not sel.is_root)
        tab = self.stack.currentIndex()
        self.btn_open.setVisible(tab != TAB_TYPES)
        self.btn_recycle.setVisible(tab != TAB_TYPES)

    def _view_menu(self, view: QTreeWidget, pos) -> None:
        item = view.itemAt(pos)
        if item is not None:
            view.setCurrentItem(item)
            self._context_menu(view.viewport().mapToGlobal(pos))

    def _context_menu(self, global_pos) -> None:
        self._update_buttons()
        sel = self._selection()
        menu = QMenu(self)
        act_enter = None
        if self.stack.currentIndex() == TAB_MAP and sel is not None and sel.kind == "dir" and sel.target.children:
            act_enter = menu.addAction(tr("Entrar na pasta"))
        act_open = menu.addAction(tr("Abrir no Explorador"))
        act_open.setEnabled(self.btn_open.isEnabled())
        act_copy = menu.addAction(tr("Copiar caminho"))
        act_copy.setEnabled(sel is not None)
        menu.addSeparator()
        act_recycle = menu.addAction(tr("Enviar para a Reciclagem"))
        act_recycle.setEnabled(self.btn_recycle.isEnabled())
        chosen = menu.exec(global_pos)
        if chosen is None:
            return
        if chosen is act_enter:
            self._map_go(sel.target)
        elif chosen is act_open:
            self._open_selected()
        elif chosen is act_copy and sel is not None:
            from PySide6.QtWidgets import QApplication

            QApplication.clipboard().setText(sel.path)
            self.status.set_message(tr("Caminho copiado: {path}", path=sel.path))
        elif chosen is act_recycle:
            self._recycle_selected()

    # ---------------------------------------------------------- ações --
    def _open_selected(self) -> None:
        sel = self._selection()
        if sel is None or not sel.path:
            return
        path = sel.path
        try:
            if not os.path.lexists(path):
                show_warning(self, tr("Abrir no Explorador"), tr("O item já não existe."), path)
                return
            if IS_WINDOWS:
                drive, rest = os.path.splitdrive(path)
                if sel.kind == "files" or not rest.strip("\\/"):
                    subprocess.Popen(["explorer.exe", os.path.normpath(path)])  # noqa: S603,S607
                else:
                    subprocess.Popen(["explorer.exe", "/select,", os.path.normpath(path)])  # noqa: S603,S607
            else:
                folder = path if sel.kind == "files" else os.path.dirname(path)
                subprocess.Popen(["xdg-open", folder])  # noqa: S603,S607
        except OSError as exc:
            show_error(self, tr("Abrir no Explorador"), tr("Não foi possível abrir o Explorador."), str(exc))

    def _recycle_selected(self) -> None:
        sel = self._selection()
        if sel is None or sel.kind not in ("dir", "file") or sel.is_root or self.is_busy():
            return
        path = sel.path
        reason = diskspace.protected_reason(path)
        if reason:
            show_warning(self, tr("Item protegido"),
                         tr("O SafeOti não envia este item para a Reciclagem."), f"{path}\n\n{reason}")
            log.info("Reciclagem recusada para %s: %s", path, reason)
            return
        if not confirm(
            self, tr("Enviar para a Reciclagem"),
            tr("Enviar \"{name}\" ({size}) para a Reciclagem?", name=os.path.basename(path) or path,
               size=format_bytes(sel.size)),
            tr("Pode restaurá-lo a partir da Reciclagem. Se o Windows não o conseguir reciclar "
               "(por exemplo, por ser demasiado grande), pergunta antes de o apagar definitivamente.")
            + "\n\n" + path,
            yes_text=tr("Enviar para a Reciclagem"), no_text=tr("Cancelar"),
        ):
            return
        self.status.set_message(tr("A enviar para a Reciclagem: {path}", path=path))
        self._set_busy(True)
        self._recycle_worker = start_task(
            _recycle_job, path, sel.kind == "dir",
            on_success=lambda outcome: self._on_recycled(outcome, sel),
            on_error=self._on_recycle_error,
            on_cancel=self._on_recycle_cancelled,
        )

    def _on_recycle_error(self, message: str) -> None:
        self._recycle_worker = None
        self._set_busy(False)
        self.status.set_message(message, "error")
        show_error(self, tr("Enviar para a Reciclagem"), tr("Não foi possível enviar o item para a Reciclagem."),
                   message)

    def _on_recycle_cancelled(self) -> None:
        self._recycle_worker = None
        self._set_busy(False)
        self.status.set_message(tr("Operação cancelada."), "warning")

    @staticmethod
    def _attached(node: Optional[DirNode]) -> bool:
        """True se ``node`` ainda estiver ligado à raiz (não foi removido da árvore)."""
        while node is not None and node.parent is not None:
            if node not in node.parent.children:
                return False
            node = node.parent
        return node is not None

    def _on_recycled(self, outcome, sel: Selection) -> None:
        if isinstance(outcome, str):
            self._on_recycle_error(outcome)
            return
        self._recycle_worker = None
        self._set_busy(False)
        result = self._result
        size = sel.target.size
        if result is not None:
            if sel.kind == "dir":
                node: DirNode = sel.target
                parent_node = node.parent
                result.remove_dir(node, outcome if isinstance(outcome, dict) else None)
                item = self._item_for_node(node)
                if item is not None and item.parent() is not None:
                    parent_item = item.parent()
                    parent_item.removeChild(item)
                    self._refresh_upwards(parent_item)
                elif parent_node is not None:
                    self._refresh_upwards(self._item_for_node(parent_node))
                if not self._attached(self._map_node):
                    self._map_node = parent_node
            else:
                result.remove_file(sel.path, size)
                folder = result.find_dir(os.path.dirname(sel.path))
                if folder is not None:
                    self._refresh_upwards(self._item_for_node(folder))
            self._fill_type_filter()
            self._fill_files()
            self._fill_types()
            self._fill_map()
        message = tr("Enviado para a Reciclagem: {path} ({size}).", path=sel.path, size=format_bytes(size))
        self.status.set_message(message, "success")
        self.status_message.emit(message)
        self._load_drives()
        self._update_buttons()

    # ------------------------------------------------------ encerrar --
    def shutdown(self) -> None:
        """Pede à análise em curso para parar (chamado pela janela principal ao fechar)."""
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()


# Funções corridas na thread de trabalho: os erros esperados voltam como texto
# (já traduzido) para não serem registados como erros inesperados.
def _scan_job(root: str, progress, should_cancel):
    try:
        return diskspace.scan(root, progress=progress, should_cancel=should_cancel)
    except DiskSpaceError as exc:
        return str(exc)


def _recycle_job(path: str, is_dir: bool = False):
    """Envia para a Reciclagem. Numa pasta, devolve antes as estatísticas por extensão do que lá estava."""
    extensions = None
    if is_dir:
        try:
            extensions = diskspace.scan(path, top_n=0, threads=2).extensions
        except (OSError, DiskSpaceError):
            extensions = None  # só as estatísticas por tipo ficam aproximadas
    try:
        diskspace.recycle(path)
    except DiskSpaceError as exc:
        return str(exc)
    return extensions
