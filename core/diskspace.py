"""Análise do espaço em disco: unidades, árvore de pastas e maiores ficheiros.

Regras:
* a análise é iterativa (sem recursão) e nunca segue symlinks, junctions nem
  outros reparse points (exceto pastas da nuvem, como as do OneDrive, que são
  pastas reais com um reparse point de sincronização);
* só as pastas ficam na árvore: os ficheiros contam para os tamanhos e apenas os
  maiores são guardados (num heap), para uma análise de C:\\ caber em memória;
* entradas inacessíveis são ignoradas e contadas;
* "Enviar para a Reciclagem" usa a API do Windows com FOF_ALLOWUNDO (nunca apaga
  de forma permanente sem o aviso do próprio Windows) e recusa locais protegidos.
"""

from __future__ import annotations

import heapq
import logging
import os
import stat
import threading
import time
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import psutil

from .cleaner import _forbidden_roots, _norm
from .i18n import tr
from .utils import (
    IS_WINDOWS,
    CancelCheck,
    OperationCancelled,
    ProgressCallback,
    env_path,
    format_bytes,
    never_cancel,
    no_progress,
)

log = logging.getLogger("safeoti.diskspace")

FILE_ATTRIBUTE_SYSTEM = 0x4
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
_NOT_LOCAL = FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS

IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
IO_REPARSE_TAG_SYMLINK = 0xA000000C
IO_REPARSE_TAG_APPEXECLINK = 0x8000001B
_LINK_TAGS = {IO_REPARSE_TAG_MOUNT_POINT, IO_REPARSE_TAG_SYMLINK, IO_REPARSE_TAG_APPEXECLINK}

DEFAULT_TOP_FILES = 200
TOP_PER_TYPE = 100
PROGRESS_INTERVAL = 0.2
# Threads de análise: o tempo é passado à espera do sistema de ficheiros (o GIL
# é libertado em cada chamada), por isso várias threads tornam a análise mais rápida.
SCAN_THREADS = 4


# --------------------------------------------------------------------------- #
# Tipos de ficheiro
# --------------------------------------------------------------------------- #
# (id, nome em português, extensões)
FILE_TYPES: List[Tuple[str, str, Tuple[str, ...]]] = [
    ("video", "Vídeos", (".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv", ".m4v", ".mpg", ".mpeg",
                         ".ts", ".m2ts", ".3gp", ".vob")),
    ("image", "Imagens", (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".heif", ".tif", ".tiff",
                          ".raw", ".cr2", ".nef", ".arw", ".dng", ".psd", ".svg", ".ico", ".avif")),
    ("audio", "Áudio", (".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma", ".opus", ".aiff", ".mid")),
    ("document", "Documentos", (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods",
                                ".odp", ".txt", ".rtf", ".csv", ".md", ".epub", ".pages", ".key", ".numbers")),
    ("archive", "Arquivos e imagens de disco", (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".zst",
                                                ".iso", ".img", ".cab", ".wim", ".esd")),
    ("program", "Programas e instaladores", (".exe", ".msi", ".msix", ".appx", ".dll", ".sys", ".msp",
                                             ".appxbundle", ".msixbundle", ".jar")),
    ("game", "Dados de jogos", (".pak", ".vpk", ".ucas", ".utoc", ".uasset", ".bundle", ".assets", ".rpf",
                                ".bsa", ".ba2", ".big", ".wad", ".forge", ".arc", ".blob", ".gcf", ".acf")),
    ("virtual", "Máquinas virtuais e discos virtuais", (".vhd", ".vhdx", ".vmdk", ".vdi", ".qcow2", ".avhdx")),
    ("code", "Código e programação", (".py", ".js", ".ts", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs",
                                      ".pyc", ".pdb", ".obj", ".lib", ".o", ".class", ".map", ".node")),
    ("other", "Outros", ()),
]
_TYPE_BY_EXT: Dict[str, str] = {ext: tid for tid, _name, exts in FILE_TYPES for ext in exts}
TYPE_NAMES: Dict[str, str] = {tid: name for tid, name, _exts in FILE_TYPES}


def file_type(name: str) -> str:
    """Id do tipo de ficheiro pelo nome (ver ``FILE_TYPES``)."""
    return _TYPE_BY_EXT.get(os.path.splitext(name)[1].lower(), "other")


@dataclass
class TypeStats:
    type_id: str
    size: int = 0
    count: int = 0

    @property
    def name(self) -> str:
        return tr(TYPE_NAMES.get(self.type_id, self.type_id))


class DiskSpaceError(OSError):
    """Erro com mensagem pronta a mostrar (já traduzida)."""


# --------------------------------------------------------------------------- #
# Unidades
# --------------------------------------------------------------------------- #
@dataclass
class DriveInfo:
    mountpoint: str
    label: str
    fstype: str
    total: int
    used: int
    free: int

    @property
    def percent(self) -> float:
        return (self.used * 100.0 / self.total) if self.total else 0.0


def _volume_label(mountpoint: str) -> str:
    if not IS_WINDOWS:
        return ""
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(261)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(mountpoint), buf, len(buf), None, None, None, None, 0
        )
        return buf.value if ok else ""
    except Exception:  # noqa: BLE001
        return ""


def list_drives() -> List[DriveInfo]:
    """Unidades fixas (discos locais) com espaço total, usado e livre."""
    drives: List[DriveInfo] = []
    try:
        partitions = psutil.disk_partitions(all=False)
    except Exception:  # noqa: BLE001
        log.exception("Não foi possível listar as unidades")
        return drives
    seen = set()
    for part in partitions:
        opts = (part.opts or "").lower()
        if IS_WINDOWS and ("cdrom" in opts or "fixed" not in opts):
            continue
        if part.mountpoint in seen:
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except Exception:  # noqa: BLE001 - unidade não pronta, sem permissão…
            continue
        seen.add(part.mountpoint)
        drives.append(DriveInfo(part.mountpoint, _volume_label(part.mountpoint), part.fstype or "",
                                int(usage.total), int(usage.used), int(usage.free)))
    drives.sort(key=lambda d: d.mountpoint.lower())
    return drives


# --------------------------------------------------------------------------- #
# Árvore
# --------------------------------------------------------------------------- #
class DirNode:
    """Pasta da árvore. ``size``/``file_count`` incluem todas as subpastas."""

    __slots__ = ("name", "parent", "children", "size", "file_count", "own_size", "own_files",
                 "inaccessible", "_path")
    is_dir = True

    def __init__(self, name: str, parent: Optional["DirNode"] = None, path: str = "") -> None:
        self.name = name
        self.parent = parent
        self.children: List[DirNode] = []
        self.size = 0          # bytes (total, com subpastas)
        self.file_count = 0    # ficheiros (total, com subpastas)
        self.own_size = 0      # bytes dos ficheiros diretamente nesta pasta
        self.own_files = 0
        self.inaccessible = False
        self._path = path      # só guardado na raiz; o resto é calculado

    @property
    def path(self) -> str:
        if self.parent is None:
            return self._path
        parts = []
        node: Optional[DirNode] = self
        while node is not None and node.parent is not None:
            parts.append(node.name)
            node = node.parent
        return os.path.join(node._path if node else "", *reversed(parts))

    def sorted_children(self) -> List["DirNode"]:
        return sorted(self.children, key=lambda n: n.size, reverse=True)

    def __repr__(self) -> str:  # pragma: no cover - ajuda na depuração
        return f"DirNode({self.path!r}, size={self.size}, files={self.file_count})"


@dataclass(order=True)
class FileEntry:
    size: int
    path: str = field(compare=False)
    mtime: float = field(default=0.0, compare=False)  # data de alteração (segundos desde a época)

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @property
    def folder(self) -> str:
        return os.path.dirname(self.path)


@dataclass
class ScanResult:
    root: DirNode
    largest: List[FileEntry]
    inaccessible: int = 0
    links_skipped: int = 0
    dir_count: int = 0
    elapsed: float = 0.0
    # Bytes e número de ficheiros por extensão (".mp4"; "" = sem extensão).
    extensions: Dict[str, List[int]] = field(default_factory=dict)
    # Maiores ficheiros de cada tipo (para filtrar a lista por tipo).
    largest_by_type: Dict[str, List[FileEntry]] = field(default_factory=dict)

    def largest_of(self, type_id: str = "") -> List[FileEntry]:
        """Maiores ficheiros (de um tipo, ou de todos com ``type_id`` vazio)."""
        if not type_id:
            return self.largest
        return self.largest_by_type.get(type_id, [])

    def _drop_files(self, keep) -> None:
        self.largest = [f for f in self.largest if keep(f)]
        for tid, entries in self.largest_by_type.items():
            self.largest_by_type[tid] = [f for f in entries if keep(f)]

    def type_stats(self) -> List[TypeStats]:
        """Espaço por tipo de ficheiro, do maior para o menor (só tipos com ficheiros)."""
        totals: Dict[str, TypeStats] = {}
        for ext, (size, count) in self.extensions.items():
            tid = _TYPE_BY_EXT.get(ext, "other")
            stats = totals.setdefault(tid, TypeStats(tid))
            stats.size += size
            stats.count += count
        return sorted((t for t in totals.values() if t.count), key=lambda t: t.size, reverse=True)

    def top_extensions(self, type_id: str, limit: int = 6) -> List[Tuple[str, int, int]]:
        """Maiores extensões de um tipo: (extensão, bytes, ficheiros)."""
        rows = [(ext, size, count) for ext, (size, count) in self.extensions.items()
                if _TYPE_BY_EXT.get(ext, "other") == type_id]
        rows.sort(key=lambda r: r[1], reverse=True)
        return rows[:limit]

    def find_dir(self, path: str) -> Optional[DirNode]:
        """Procura a pasta ``path`` na árvore (None se não estiver dentro da raiz)."""
        root_norm = _norm(self.root.path)
        target = _norm(path)
        if target == root_norm:
            return self.root
        try:
            if os.path.commonpath([target, root_norm]) != root_norm:
                return None
        except ValueError:
            return None
        rel = os.path.relpath(target, root_norm)
        node = self.root
        for part in rel.split(os.sep):
            part = os.path.normcase(part)
            node = next((c for c in node.children if os.path.normcase(c.name) == part), None)
            if node is None:
                return None
        return node

    def remove_dir(self, node: DirNode, extensions: Optional[Dict[str, List[int]]] = None) -> None:
        """Retira uma pasta da árvore e desconta o tamanho nas pastas-mãe.

        ``extensions`` (bytes e ficheiros por extensão dentro da pasta, ver
        ``scan``) permite descontar também as estatísticas por tipo.
        """
        for ext, (size, count) in (extensions or {}).items():
            bucket = self.extensions.get(ext)
            if bucket is not None:
                bucket[0] = max(0, bucket[0] - size)
                bucket[1] = max(0, bucket[1] - count)
        parent = node.parent
        if parent is None:
            return
        try:
            parent.children.remove(node)
        except ValueError:
            return
        _subtract(parent, node.size, node.file_count)
        prefix = _norm(node.path) + os.sep
        self._drop_files(lambda f: not _norm(f.path).startswith(prefix))

    def remove_file(self, path: str, size: int) -> None:
        """Desconta um ficheiro removido (pasta-mãe, lista dos maiores e tipos)."""
        target = _norm(path)
        self._drop_files(lambda f: _norm(f.path) != target)
        ext = self.extensions.get(os.path.splitext(path)[1].lower())
        if ext is not None:
            ext[0] = max(0, ext[0] - size)
            ext[1] = max(0, ext[1] - 1)
        parent = self.find_dir(os.path.dirname(path))
        if parent is not None:
            parent.own_size = max(0, parent.own_size - size)
            parent.own_files = max(0, parent.own_files - 1)
            _subtract(parent, size, 1)


def _subtract(node: Optional[DirNode], size: int, files: int) -> None:
    while node is not None:
        node.size = max(0, node.size - size)
        node.file_count = max(0, node.file_count - files)
        node = node.parent


def _reparse_tag(st: os.stat_result) -> int:
    return int(getattr(st, "st_reparse_tag", 0) or 0)


def _is_cloud_tag(tag: int) -> bool:
    # IO_REPARSE_TAG_CLOUD e variantes (0x9000001A, 0x9000101A, … 0x9000F01A)
    return (tag & 0xFFFF0FFF) == 0x9000001A


def _classify(entry: os.DirEntry) -> Tuple[str, Optional[os.stat_result]]:
    """Devolve ("dir"|"file"|"link"|"error", stat) sem seguir links.

    No Windows os dados vêm da própria listagem da pasta (sem chamadas extra):
    symlinks e junctions têm o atributo de reparse point e são detetados aqui.
    """
    try:
        st = entry.stat(follow_symlinks=False)
    except OSError:
        return "error", None
    if stat.S_ISLNK(st.st_mode):
        return "link", st
    attrs = getattr(st, "st_file_attributes", 0) or 0
    is_dir = stat.S_ISDIR(st.st_mode)
    if not attrs and not IS_WINDOWS:
        is_junction = getattr(entry, "is_junction", None)
        if is_junction and is_junction():
            return "link", st
    if attrs & FILE_ATTRIBUTE_REPARSE_POINT:
        tag = _reparse_tag(st)
        if is_dir:
            # Pastas: só se entra em pastas sincronizadas com a nuvem (não são atalhos).
            if not _is_cloud_tag(tag):
                return "link", st
        elif tag in _LINK_TAGS or tag == 0:
            return "link", st
    return ("dir" if is_dir else "file"), st


def _drive_used_bytes(root: str) -> int:
    """Bytes usados na unidade se ``root`` for a raiz de uma unidade (para estimar o progresso)."""
    drive, rest = os.path.splitdrive(os.path.abspath(root))
    if rest.strip("\\/"):
        return 0
    try:
        return int(psutil.disk_usage(root).used)
    except Exception:  # noqa: BLE001
        return 0


class _ScanState:
    """Contadores partilhados pelas threads da análise."""

    def __init__(self, progress: ProgressCallback, should_cancel: CancelCheck, used: int, top_n: int) -> None:
        self.progress = progress
        self.should_cancel = should_cancel
        self.used = used
        self.top_n = top_n
        self.abort = threading.Event()
        self.lock = threading.Lock()
        self.scanned_bytes = 0
        self.last_report = 0.0

    def cancelled(self) -> bool:
        return self.abort.is_set() or self.should_cancel()

    def report(self, path: str, added_bytes: int) -> None:
        now = time.monotonic()
        with self.lock:
            self.scanned_bytes += added_bytes
            if now - self.last_report < PROGRESS_INTERVAL:
                return
            self.last_report = now
            scanned = self.scanned_bytes
        pct = min(99, int(scanned * 100 / self.used)) if self.used else 0
        self.progress(pct, path)


@dataclass
class _Partial:
    """Resultado de uma parte da árvore analisada por uma thread."""

    order: List[DirNode] = field(default_factory=list)
    heap: List[Tuple[int, str, float]] = field(default_factory=list)
    type_heaps: Dict[str, List[Tuple[int, str, float]]] = field(default_factory=dict)
    extensions: Dict[str, List[int]] = field(default_factory=dict)
    inaccessible: int = 0
    links: int = 0


def _scan_dir(node: DirNode, path: str, part: _Partial, state: _ScanState) -> List[Tuple[DirNode, str]]:
    """Lê uma pasta, acrescenta os ficheiros ao resultado e devolve as subpastas a visitar."""
    part.order.append(node)
    try:
        with os.scandir(path) as it:
            entries = list(it)
    except OSError:
        node.inaccessible = True
        part.inaccessible += 1
        return []
    subdirs: List[Tuple[DirNode, str]] = []
    added = 0
    heap = part.heap
    top_n = state.top_n
    extensions = part.extensions
    for entry in entries:
        kind, st = _classify(entry)
        if kind == "dir":
            child = DirNode(entry.name, node)
            node.children.append(child)
            subdirs.append((child, entry.path))
        elif kind == "file":
            attrs = int(getattr(st, "st_file_attributes", 0) or 0)
            size = 0 if attrs & _NOT_LOCAL else int(st.st_size)  # ficheiros só na nuvem não ocupam disco
            node.own_size += size
            node.own_files += 1
            added += size
            ext = os.path.splitext(entry.name)[1].lower()
            if len(ext) > 12:
                ext = ""  # nomes com pontos (versões, datas) não são extensões
            bucket = extensions.get(ext)
            if bucket is None:
                extensions[ext] = [size, 1]
            else:
                bucket[0] += size
                bucket[1] += 1
            if size > 0 and top_n > 0:
                if len(heap) < top_n or size > heap[0][0]:
                    item = (size, entry.path, st.st_mtime)
                    _push(heap, item, top_n)
                tid = _TYPE_BY_EXT.get(ext, "other")
                theap = part.type_heaps.get(tid)
                if theap is None:
                    theap = part.type_heaps[tid] = []
                if len(theap) < TOP_PER_TYPE or size > theap[0][0]:
                    _push(theap, (size, entry.path, st.st_mtime), TOP_PER_TYPE)
        elif kind == "link":
            part.links += 1
        else:
            part.inaccessible += 1
    state.report(path, added)
    return subdirs


class _WorkQueue:
    """Fila de pastas partilhada pelas threads, com partilha dinâmica de trabalho.

    Cada thread trabalha numa pilha própria; só passa subpastas para a fila
    partilhada quando ela está quase vazia (há threads à espera). Assim uma
    pasta enorme (por exemplo AppData) não fica presa numa só thread.
    """

    def __init__(self, items: List[Tuple[DirNode, str]], workers: int) -> None:
        self.items = deque(items)
        self.workers = workers
        self.busy = 0
        self.cond = threading.Condition()

    def take(self, state: _ScanState) -> Optional[Tuple[DirNode, str]]:
        with self.cond:
            while not self.items:
                if self.busy == 0 or state.cancelled():
                    self.cond.notify_all()
                    return None
                self.cond.wait(0.1)
            self.busy += 1
            return self.items.popleft()

    def hungry(self) -> bool:
        return len(self.items) < self.workers  # leitura sem lock: só uma indicação

    def share(self, items: List[Tuple[DirNode, str]]) -> None:
        with self.cond:
            self.items.extend(items)
            self.cond.notify_all()

    def done(self) -> None:
        with self.cond:
            self.busy -= 1
            self.cond.notify_all()


def _scan_worker(queue: _WorkQueue, state: _ScanState) -> _Partial:
    part = _Partial()
    while True:
        task = queue.take(state)
        if task is None:
            if state.cancelled():
                raise OperationCancelled()
            return part
        try:
            stack: List[Tuple[DirNode, str]] = [task]
            while stack:
                if state.cancelled():
                    raise OperationCancelled()
                node, path = stack.pop()
                subdirs = _scan_dir(node, path, part, state)
                if len(subdirs) > 1 and queue.hungry():
                    stack.append(subdirs.pop())
                    queue.share(subdirs)
                else:
                    stack.extend(subdirs)
        finally:
            queue.done()


def _push(heap: List[Tuple[int, str, float]], item: Tuple[int, str, float], limit: int) -> None:
    """Mantém em ``heap`` os ``limit`` maiores itens."""
    if len(heap) < limit:
        heapq.heappush(heap, item)
    elif item[0] > heap[0][0]:
        heapq.heapreplace(heap, item)


def _merge(into: _Partial, other: _Partial, top_n: int) -> None:
    into.order.extend(other.order)
    into.inaccessible += other.inaccessible
    into.links += other.links
    for ext, (size, count) in other.extensions.items():
        bucket = into.extensions.get(ext)
        if bucket is None:
            into.extensions[ext] = [size, count]
        else:
            bucket[0] += size
            bucket[1] += count
    for item in other.heap:
        _push(into.heap, item, top_n)
    for tid, theap in other.type_heaps.items():
        target = into.type_heaps.setdefault(tid, [])
        for item in theap:
            _push(target, item, TOP_PER_TYPE)


def _aggregate(root: DirNode) -> int:
    """Soma tamanhos e contagens de baixo para cima. Devolve o número de pastas."""
    order: List[DirNode] = []
    stack = [root]
    while stack:
        node = stack.pop()
        order.append(node)
        stack.extend(node.children)
    for node in reversed(order):  # cada filho aparece depois do pai
        node.size = node.own_size + sum(c.size for c in node.children)
        node.file_count = node.own_files + sum(c.file_count for c in node.children)
    return len(order)


def scan(
    root: str,
    progress: ProgressCallback = no_progress,
    should_cancel: CancelCheck = never_cancel,
    top_n: int = DEFAULT_TOP_FILES,
    threads: int = SCAN_THREADS,
) -> ScanResult:
    """Analisa ``root`` e devolve a árvore de pastas e os ``top_n`` maiores ficheiros.

    Os primeiros níveis são lidos na thread atual; depois cada subpasta é
    analisada por uma de ``threads`` threads. Lança ``OperationCancelled`` se
    ``should_cancel()`` passar a True e ``DiskSpaceError`` se a raiz não for uma
    pasta (ou for um link).
    """
    root = os.path.abspath(root)
    if not os.path.isdir(root):
        raise DiskSpaceError(tr("A pasta não existe: {path}", path=root))
    try:
        root_st = os.lstat(root)
    except OSError as exc:
        raise DiskSpaceError(tr("A pasta não existe: {path}", path=root)) from exc
    root_attrs = int(getattr(root_st, "st_file_attributes", 0) or 0)
    if stat.S_ISLNK(root_st.st_mode) or (
        root_attrs & FILE_ATTRIBUTE_REPARSE_POINT and not _is_cloud_tag(_reparse_tag(root_st))
    ):
        raise DiskSpaceError(tr("A pasta escolhida é um atalho (symlink/junction) e não é seguida."))
    started = time.monotonic()
    root_node = DirNode(root, None, root)
    state = _ScanState(progress, should_cancel, _drive_used_bytes(root), top_n)
    total = _Partial()

    # 1) Primeiros níveis em largura, até haver trabalho suficiente para repartir.
    threads = max(1, int(threads))
    frontier: List[Tuple[DirNode, str]] = [(root_node, root)]
    depth = 0
    while frontier and depth < 2 and len(frontier) < threads:
        next_level: List[Tuple[DirNode, str]] = []
        for node, path in frontier:
            if state.cancelled():
                raise OperationCancelled()
            next_level.extend(_scan_dir(node, path, total, state))
        frontier = next_level
        depth += 1

    # 2) O resto, em paralelo: um número fixo de threads tira subárvores de uma fila.
    if frontier:
        workers = threads
        queue = _WorkQueue(frontier, workers)
        if workers == 1:
            _merge(total, _scan_worker(queue, state), top_n)
        else:
            pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="disco")
            try:
                pending = {pool.submit(_scan_worker, queue, state) for _ in range(workers)}
                while pending:
                    finished, pending = wait(pending, timeout=0.25, return_when=FIRST_COMPLETED)
                    if should_cancel():
                        state.abort.set()
                        raise OperationCancelled()
                    for future in finished:
                        try:
                            _merge(total, future.result(), top_n)
                        except BaseException:
                            state.abort.set()
                            raise
            finally:
                pool.shutdown(wait=True, cancel_futures=True)

    dir_count = _aggregate(root_node)
    largest = [FileEntry(size, path, mtime) for size, path, mtime in sorted(total.heap, reverse=True)]
    by_type = {tid: [FileEntry(size, path, mtime) for size, path, mtime in sorted(h, reverse=True)]
               for tid, h in total.type_heaps.items()}
    progress(100, root)
    result = ScanResult(root_node, largest, total.inaccessible, total.links, dir_count,
                        time.monotonic() - started, total.extensions, by_type)
    log.info("Análise de %s: %s em %d ficheiros, %d pastas, %d inacessíveis, %d links ignorados (%.1fs)",
             root, format_bytes(root_node.size), root_node.file_count, result.dir_count,
             total.inaccessible, total.links, result.elapsed)
    return result


# --------------------------------------------------------------------------- #
# Reciclagem
# --------------------------------------------------------------------------- #
_ROOT_SYSTEM_NAMES = {
    "windows", "program files", "program files (x86)", "programdata", "users", "boot", "recovery",
    "system volume information", "pagefile.sys", "hiberfil.sys", "swapfile.sys", "bootmgr",
    "bootnxt", "dumpstack.log", "dumpstack.log.tmp", "perflogs", "documents and settings",
}


def _is_inside_or_equal(path: str, folder: str) -> bool:
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:
        return False


def protected_reason(path: str) -> Optional[str]:
    """Devolve o motivo (traduzido) para não enviar ``path`` para a Reciclagem, ou None se for permitido."""
    if not path or not os.path.isabs(path):
        return tr("Caminho inválido.")
    if not os.path.lexists(path):
        return tr("O item já não existe.")
    norm = _norm(path)
    drive, rest = os.path.splitdrive(norm)
    parts = [p for p in rest.replace("/", "\\").split("\\") if p]
    if not parts:
        return tr("Não é possível enviar a raiz de uma unidade para a Reciclagem.")
    if len(parts) == 1 and (parts[0] in _ROOT_SYSTEM_NAMES or parts[0].startswith("$")):
        return tr("É uma pasta ou ficheiro do sistema na raiz da unidade.")
    try:
        st = os.lstat(path)
    except OSError as exc:
        return tr("Não foi possível ler o item: {erro}", erro=exc.strerror or str(exc))
    attrs = int(getattr(st, "st_file_attributes", 0) or 0)
    is_link_dir = bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT) and stat.S_ISDIR(st.st_mode) \
        and not _is_cloud_tag(_reparse_tag(st))
    if stat.S_ISLNK(st.st_mode) or is_link_dir:
        return tr("É um atalho do sistema (symlink/junction); o SafeOti não mexe em ligações.")
    if attrs & FILE_ATTRIBUTE_SYSTEM:
        return tr("O item está marcado como ficheiro de sistema do Windows.")

    windir = env_path("SystemRoot") or env_path("WINDIR")
    if windir and _is_inside_or_equal(norm, _norm(windir)):
        return tr("Está dentro da pasta do Windows.")
    for name in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        value = env_path(name)
        if value and _is_inside_or_equal(norm, _norm(value)):
            return tr("Está dentro de Programas; para remover uma aplicação use 'Aplicações' nas Definições do Windows.")
    for protected in _forbidden_roots():
        if _is_inside_or_equal(protected, norm):
            return tr("É (ou contém) uma pasta protegida do sistema ou do utilizador.")
    return None


def recycle(path: str) -> None:
    """Envia ``path`` para a Reciclagem do Windows. Lança OSError se falhar ou for cancelado."""
    reason = protected_reason(path)
    if reason:
        raise DiskSpaceError(reason)
    if not IS_WINDOWS:
        raise DiskSpaceError(tr("A Reciclagem só está disponível no Windows."))
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 0x0003
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOCONFIRMMKDIR = 0x0200
    # O Windows avisa (e deixa cancelar) se o item não couber na Reciclagem e fosse apagado de vez.
    FOF_WANTNUKEWARNING = 0x4000

    full = os.path.normpath(os.path.abspath(path))
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = full + "\0"  # o ctypes junta o segundo terminador
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOCONFIRMMKDIR | FOF_WANTNUKEWARNING
    shell32 = ctypes.windll.shell32
    shell32.SHFileOperationW.argtypes = [ctypes.POINTER(SHFILEOPSTRUCTW)]
    shell32.SHFileOperationW.restype = ctypes.c_int
    code = shell32.SHFileOperationW(ctypes.byref(op))
    if op.fAnyOperationsAborted:
        raise OperationCancelled()
    if code != 0 or os.path.lexists(full):
        raise DiskSpaceError(tr("O Windows não conseguiu enviar o item para a Reciclagem (código {code}).",
                         code=f"0x{code:X}"))
    log.info("Enviado para a Reciclagem: %s", full)
