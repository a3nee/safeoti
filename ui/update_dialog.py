"""Janela de atualização (GitHub Releases) e verificação de novas versões."""

from __future__ import annotations

import logging
from typing import Callable, Optional

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from core import updater
from core.i18n import tr
from ui.common import StatusLine, button, confirm, show_error, show_info
from ui.workers import TaskWorker, start_task

log = logging.getLogger("safeoti.ui.updater")

def _check_task():
    """Executa a verificação; devolve o resultado ou a UpdateError (mensagem limpa)."""
    try:
        return updater.check_latest()
    except updater.UpdateError as exc:
        return exc


def _download_task(release: updater.ReleaseInfo, progress, should_cancel):
    try:
        return updater.download_release(release, progress, should_cancel)
    except updater.UpdateError as exc:
        return exc


def _save(settings, on_settings_changed: Optional[Callable[[], None]]) -> None:
    if on_settings_changed is not None:
        on_settings_changed()
        return
    try:
        from core.settings import save_settings

        save_settings(settings)
    except Exception:  # noqa: BLE001
        log.exception("Não foi possível guardar as definições.")


def _release_url(release: Optional[updater.ReleaseInfo]) -> str:
    url = release.html_url if release else ""
    if url.startswith("https://github.com/"):
        return url
    return updater.releases_page()


class UpdateDialog(QDialog):
    """Mostra a nova versão, as notas e permite transferir e instalar.

    Depois de ``exec()``: se ``install_now`` for True, ``downloaded_path`` tem o
    instalador transferido e o utilizador aceitou reiniciar o SafeOti para o instalar.
    """

    def __init__(self, result: updater.CheckResult, settings=None,
                 on_settings_changed: Optional[Callable[[], None]] = None,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._result = result
        self._release = result.release
        self._settings = settings
        self._on_settings_changed = on_settings_changed
        self._worker: Optional[TaskWorker] = None
        self.downloaded_path = ""
        self.install_now = False

        release = self._release
        version = release.version if release else ""
        self.setWindowTitle(tr("Atualização disponível"))
        self.setMinimumSize(560, 460)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(10)

        title = QLabel(tr("Está disponível o SafeOti {versao}", versao=version))
        title.setObjectName("PageTitle")
        title.setWordWrap(True)
        layout.addWidget(title)

        info = tr("Versão instalada: {atual}  ·  Nova versão: {nova}", atual=result.current, nova=version)
        date = (release.published_at or "")[:10] if release else ""
        if date:
            info += "  ·  " + tr("Publicada em {data}", data=date)
        subtitle = QLabel(info)
        subtitle.setObjectName("PageSubtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        notes_label = QLabel(tr("Novidades"))
        notes_label.setObjectName("SectionTitle")
        layout.addWidget(notes_label)

        self.notes = QTextBrowser()
        self.notes.setOpenExternalLinks(True)
        notes = (release.notes or "").strip() if release else ""
        if notes:
            self.notes.setMarkdown(notes)
        else:
            self.notes.setPlainText(tr("Esta versão não tem notas publicadas."))
        layout.addWidget(self.notes, 1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        self.status = StatusLine()
        layout.addWidget(self.status)
        if release is not None and release.asset is None:
            self.status.set_message(
                tr("Esta versão não inclui um ficheiro para Windows. Pode transferi-la manualmente no GitHub."),
                "warning",
            )

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.btn_install = button(tr("Transferir e instalar"), "primary")
        self.btn_github = button(tr("Ver no GitHub"))
        self.btn_skip = button(tr("Ignorar esta versão"))
        self.btn_later = button(tr("Mais tarde"))
        self.btn_cancel = button(tr("Cancelar transferência"))
        self.btn_cancel.setVisible(False)
        self.btn_install.setEnabled(release is not None and release.asset is not None)
        self.btn_skip.setEnabled(release is not None and settings is not None)
        buttons.addWidget(self.btn_github)
        buttons.addWidget(self.btn_skip)
        buttons.addStretch(1)
        buttons.addWidget(self.btn_later)
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_install)
        layout.addLayout(buttons)

        self.btn_install.clicked.connect(self._start_download)
        self.btn_github.clicked.connect(self._open_github)
        self.btn_skip.clicked.connect(self._skip_version)
        self.btn_later.clicked.connect(self.reject)
        self.btn_cancel.clicked.connect(self._cancel_download)
        self.btn_install.setDefault(True)

    # ------------------------------------------------------------ ações --
    def _open_github(self) -> None:
        QDesktopServices.openUrl(QUrl(_release_url(self._release)))

    def _skip_version(self) -> None:
        if self._release is None or self._settings is None:
            return
        self._settings.skipped_version = self._release.version
        _save(self._settings, self._on_settings_changed)
        log.info("Versão %s ignorada pelo utilizador.", self._release.version)
        self.reject()

    def _set_downloading(self, active: bool) -> None:
        self.progress.setVisible(active or self.progress.value() > 0)
        self.btn_install.setVisible(not active)
        self.btn_cancel.setVisible(active)
        self.btn_cancel.setEnabled(active)
        self.btn_skip.setEnabled(not active and self._settings is not None)
        self.btn_later.setEnabled(not active)

    def _start_download(self) -> None:
        if self._release is None or self._release.asset is None or self._worker is not None:
            return
        self.progress.setValue(0)
        self.progress.setRange(0, 100)
        self.status.set_message(tr("A preparar a transferência…"))
        self._set_downloading(True)
        self._worker = start_task(
            _download_task,
            self._release,
            with_progress=True,
            on_success=self._on_download_done,
            on_error=self._on_download_error,
            on_progress=self._on_progress,
            on_cancel=self._on_download_cancelled,
        )

    def _cancel_download(self) -> None:
        if self._worker is not None:
            self.btn_cancel.setEnabled(False)
            self.status.set_message(tr("A cancelar…"), "warning")
            self._worker.cancel()

    def _on_progress(self, pct: int, message: str) -> None:
        self.progress.setValue(max(0, min(100, pct)))
        if message:
            self.status.set_message(message)

    def _on_download_error(self, message: str) -> None:
        self._worker = None
        self._set_downloading(False)
        self.status.set_message(message, "error")

    def _on_download_cancelled(self) -> None:
        self._worker = None
        self.progress.setValue(0)
        self._set_downloading(False)
        self.status.set_message(tr("Transferência cancelada."), "warning")

    def _on_download_done(self, result) -> None:
        self._worker = None
        if isinstance(result, Exception):
            self._on_download_error(str(result))
            return
        self.downloaded_path = str(result)
        self.progress.setValue(100)
        self._set_downloading(False)
        self.btn_install.setEnabled(False)
        self.status.set_message(tr("Transferência concluída e verificada."), "success")
        if confirm(
            self,
            tr("Instalar atualização"),
            tr("O SafeOti fecha, instala a versão {versao} e volta a abrir sozinho.", versao=self._release.version),
            tr("Reiniciar o SafeOti agora?"),
            yes_text=tr("Reiniciar e atualizar"),
            no_text=tr("Agora não"),
            danger=False,
        ):
            self.install_now = True
            self.accept()
        else:
            self.status.set_message(
                tr("O instalador ficou guardado em {caminho}", caminho=self.downloaded_path), "info"
            )

    # ---------------------------------------------------------- fechar --
    def reject(self) -> None:  # noqa: D401 - API Qt
        if self._worker is not None:
            self._worker.cancel()
            self._worker.wait(3000)
            self._worker = None
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802 - API Qt
        if self._worker is not None:
            self._worker.cancel()
            self._worker.wait(3000)
            self._worker = None
        super().closeEvent(event)


def show_update_dialog(parent: Optional[QWidget], result: updater.CheckResult, settings=None,
                       on_settings_changed: Optional[Callable[[], None]] = None) -> str:
    """Mostra a janela; devolve o caminho do instalador se o utilizador pediu para instalar já."""
    dialog = UpdateDialog(result, settings, on_settings_changed, parent)
    dialog.exec()
    path, install_now = dialog.downloaded_path, dialog.install_now
    dialog.deleteLater()
    return path if install_now and path else ""


class UpdateManager(QObject):
    """Atualizações a partir das GitHub Releases.

    - Procura ao abrir (4 s depois) e a cada 6 h, se ``settings.check_updates``.
    - Com ``settings.auto_update`` (só no .exe compilado), transfere a nova versão
      em segundo plano; fica "pronta" e é instalada quando o SafeOti fecha, ou já
      com o botão "Reiniciar e atualizar" (o instalador volta a abrir o SafeOti).
    - Sem atualização automática, mostra a janela "Atualização disponível".
    - ``check(manual=True)`` (botões) informa sempre o resultado.
    """

    IDLE, CHECKING, AVAILABLE, DOWNLOADING, READY = range(5)

    state_changed = Signal()
    status_message = Signal(str)

    def __init__(self, window: QWidget, settings_getter: Callable[[], object],
                 on_settings_changed: Optional[Callable[[], None]] = None) -> None:
        super().__init__(window)
        self._window = window
        self._settings = settings_getter
        self._on_settings_changed = on_settings_changed
        self.state = self.IDLE
        self.progress = 0
        self._result: Optional[updater.CheckResult] = None
        self._ready_path = ""
        self._worker: Optional[TaskWorker] = None
        self._install_requested = False
        self._relaunch = False
        self._timer = QTimer(self)
        self._timer.setInterval(updater.AUTO_CHECK_INTERVAL_MS)
        self._timer.timeout.connect(lambda: self.check(manual=False))

    # ------------------------------------------------------------ estado --
    @property
    def version(self) -> str:
        release = self._result.release if self._result else None
        return release.version if release else ""

    @property
    def busy(self) -> bool:
        return self.state in (self.CHECKING, self.DOWNLOADING)

    def auto_install_enabled(self) -> bool:
        settings = self._settings()
        return bool(getattr(settings, "auto_update", True)) and updater.is_frozen()

    def _set_state(self, state: int) -> None:
        self.state = state
        self.state_changed.emit()

    def _save_settings(self) -> None:
        _save(self._settings(), self._on_settings_changed)

    def _window_visible(self) -> bool:
        return self._window.isVisible() and not self._window.isMinimized()

    # ----------------------------------------------------------- procurar --
    def start(self) -> None:
        QTimer.singleShot(4000, lambda: self.check(manual=False))
        self._timer.start()

    def check(self, manual: bool, parent: Optional[QWidget] = None) -> None:
        parent = parent or self._window
        if self.state == self.CHECKING:
            return
        if self.state == self.DOWNLOADING:
            if manual:
                show_info(parent, tr("Procurar atualizações"),
                          tr("A transferir o SafeOti {versao} em segundo plano ({pct}%).",
                             versao=self.version, pct=self.progress))
            return
        if self.state == self.READY:
            if manual:
                self.prompt_install(parent)
            return
        settings = self._settings()
        if not manual and not getattr(settings, "check_updates", True):
            return
        previous = self.state
        self._set_state(self.CHECKING)
        worker = start_task(
            _check_task,
            on_success=lambda result: self._on_checked(result, manual, parent, previous),
            on_error=lambda message: self._on_checked(updater.UpdateError(message), manual, parent, previous),
        )
        worker.background = True
        self._worker = worker

    def _on_checked(self, result, manual: bool, parent: QWidget, previous: int) -> None:
        self._worker = None
        if isinstance(result, Exception):
            log.info("Verificação de atualizações falhou: %s", result)
            self._set_state(previous if previous == self.AVAILABLE else self.IDLE)
            if manual:
                show_error(parent, tr("Procurar atualizações"), tr("Não foi possível procurar atualizações."), str(result))
            return
        if result.status == updater.STATUS_NO_RELEASES:
            self._set_state(self.IDLE)
            if manual:
                show_info(parent, tr("Procurar atualizações"), tr("Ainda não há versões publicadas."))
            return
        settings = self._settings()
        skipped = getattr(settings, "skipped_version", "") or ""
        if not updater.should_notify(result, skipped, manual):
            self._set_state(self.IDLE)
            if manual:
                show_info(parent, tr("Procurar atualizações"),
                          tr("Já tem a versão mais recente ({versao}).", versao=result.current))
            return

        self._result = result
        self._set_state(self.AVAILABLE)
        if manual:
            if skipped:
                # Procurar manualmente volta a mostrar versões ignoradas; limpa a escolha.
                settings.skipped_version = ""
                self._save_settings()
            self.show_dialog(parent)
            return
        release = result.release
        if self.auto_install_enabled() and release is not None and release.is_installer:
            self._download()
        elif self._window_visible():
            self.show_dialog(parent)
        else:
            self.status_message.emit(tr("Está disponível o SafeOti {versao}.", versao=self.version))

    # -------------------------------------------------------- transferir --
    def _download(self) -> None:
        release = self._result.release if self._result else None
        if release is None or self._worker is not None:
            return
        self.progress = 0
        self._set_state(self.DOWNLOADING)
        self.status_message.emit(tr("A transferir o SafeOti {versao} em segundo plano…", versao=release.version))
        worker = start_task(
            _download_task, release, with_progress=True,
            on_success=self._on_downloaded,
            on_error=lambda message: self._on_downloaded(updater.UpdateError(message)),
            on_progress=self._on_progress,
            on_cancel=lambda: self._on_downloaded(None),
        )
        worker.background = True
        self._worker = worker

    def _on_progress(self, pct: int, _message: str) -> None:
        pct = max(0, min(100, int(pct)))
        if pct != self.progress:
            self.progress = pct
            self.state_changed.emit()

    def _on_downloaded(self, result) -> None:
        self._worker = None
        if result is None or isinstance(result, Exception):
            if result is not None:
                log.warning("Transferência automática falhou: %s", result)
                self.status_message.emit(tr("Não foi possível transferir a atualização: {erro}", erro=result))
            self._set_state(self.AVAILABLE)
            return
        self._ready_path = str(result)
        self._set_state(self.READY)
        log.info("Atualização %s pronta em %s", self.version, self._ready_path)
        self.status_message.emit(
            tr("O SafeOti {versao} está pronto: é instalado quando fechar a aplicação, ou já com \"Reiniciar e atualizar\".",
               versao=self.version))

    # ------------------------------------------------------------ ações --
    def activate(self, parent: Optional[QWidget] = None) -> None:
        """Botão da barra lateral: faz a ação certa para o estado atual."""
        parent = parent or self._window
        if self.state == self.READY:
            self.prompt_install(parent)
        elif self.state == self.AVAILABLE:
            self.show_dialog(parent)
        elif not self.busy:
            self.check(manual=True, parent=parent)

    def show_dialog(self, parent: Optional[QWidget] = None) -> None:
        if self._result is None:
            return
        path = show_update_dialog(parent or self._window, self._result, self._settings(), self._save_settings)
        if path:
            self._ready_path = path
            self._set_state(self.READY)
            self.restart_and_install()
        elif self.state == self.AVAILABLE and self._result.release is not None:
            skipped = getattr(self._settings(), "skipped_version", "")
            if skipped and skipped == self._result.release.version:
                self._result = None
                self._set_state(self.IDLE)

    def prompt_install(self, parent: Optional[QWidget] = None) -> None:
        if confirm(
            parent or self._window,
            tr("Instalar atualização"),
            tr("O SafeOti fecha, instala a versão {versao} e volta a abrir sozinho.", versao=self.version),
            tr("Reiniciar o SafeOti agora?"),
            yes_text=tr("Reiniciar e atualizar"),
            no_text=tr("Agora não"),
            danger=False,
        ):
            self.restart_and_install()

    def restart_and_install(self) -> None:
        if not self._ready_path:
            return
        self._install_requested = True
        self._relaunch = True
        if not self._window.close():  # o utilizador cancelou (operação em curso, Modo Gaming…)
            self._install_requested = False
            self._relaunch = False

    def on_app_closing(self) -> None:
        """Chamado pela janela principal quando vai mesmo fechar."""
        self._timer.stop()
        if self._worker is not None:
            self._worker.cancel()
        if not self._ready_path or not (self._install_requested or self.auto_install_enabled()):
            return
        try:
            updater.launch_installer(self._ready_path, update_mode=True, relaunch=self._relaunch)
            log.info("Instalador %s aberto (reabrir: %s).", self._ready_path, self._relaunch)
        except (updater.UpdateError, OSError) as exc:
            log.exception("Não foi possível abrir o instalador %s", self._ready_path)
            if self._install_requested:
                message = str(exc) if isinstance(exc, updater.UpdateError) else tr("Erro do sistema: {erro}", erro=exc)
                show_error(None, tr("Atualização"), tr("Não foi possível abrir o instalador."), message)

    # ---------------------------------------------------------- textos --
    def button_text(self) -> str:
        if self.state == self.CHECKING:
            return tr("A procurar atualizações…")
        if self.state == self.DOWNLOADING:
            return tr("A transferir {versao}… {pct}%", versao=self.version, pct=self.progress)
        if self.state == self.READY:
            return tr("Reiniciar e atualizar")
        if self.state == self.AVAILABLE:
            return tr("Atualizar para {versao}", versao=self.version)
        return tr("Procurar atualizações")
