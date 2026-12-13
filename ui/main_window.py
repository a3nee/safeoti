"""Janela principal: barra lateral de navegação, barra superior e páginas."""

from __future__ import annotations

import logging

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from core import __version__, admin, profiles
from core.i18n import tr
from core.settings import Settings
from ui import anim, icons, theme, workers
from ui.common import (
    button,
    confirm,
    make_app_icon,
    request_admin_relaunch,
    show_error,
    show_info,
    show_warning,
)
from ui.pages.cleaner_page import CleanerPage
from ui.pages.dashboard import DashboardPage
from ui.pages.diskspace_page import DiskSpacePage
from ui.pages.fps_page import FpsPage
from ui.pages.gaming_page import GamingPage
from ui.pages.health_page import HealthPage
from ui.pages.processes_page import ProcessesPage
from ui.pages.profiles_page import ProfilesPage
from ui.pages.programs_page import ProgramsPage
from ui.pages.settings_page import SettingsPage
from ui.pages.startup_page import StartupPage
from ui.pages.tweaks_page import TweaksPage
from ui.workers import MonitorWorker, start_task

log = logging.getLogger("safeoti.ui.main")

NAV_ITEMS = [
    ("Painel", "painel"),
    ("Perfis", "perfis"),
    ("Limpeza", "limpeza"),
    ("Espaço em disco", "disco"),
    ("Arranque", "arranque"),
    ("Processos", "processos"),
    ("Programas", "programas"),
    ("Modo Gaming", "gaming"),
    ("FPS Máximo", "fps"),
    ("Otimizações", "otimizacoes"),
    ("Saúde", "saude"),
    ("Definições", "definicoes"),
]


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.settings = settings
        self._is_admin = admin.is_admin()
        self._skip_close_prompts = False
        self._restore_worker = None
        self.setWindowTitle("SafeOti" + ("  (" + tr("Administrador") + ")" if self._is_admin else ""))
        self.setWindowIcon(make_app_icon())
        self.setMinimumSize(QSize(900, 600))
        self.resize(1240, 800)
        from ui.update_dialog import UpdateManager

        self.updates = UpdateManager(self, lambda: self.settings, self._on_update_settings_changed)
        self._build()
        self._start_monitor()
        self.updates.state_changed.connect(self._refresh_update_button)
        self.updates.status_message.connect(self._show_status)
        self._refresh_update_button()
        self.updates.start()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not getattr(self, "_frame_styled", False):
            self._frame_styled = True
            # Barra de título grafite com contorno lima (Windows 11; ignorado noutros).
            theme.style_window_frame(self)

    # ------------------------------------------------------------------ UI --
    def _build(self) -> None:
        central = QWidget()
        central.setObjectName("Central")
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.setCentralWidget(central)

        # Barra lateral
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(240)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(16, 22, 16, 16)
        side_layout.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(icons.logo_pixmap(30))
        logo.setFixedSize(30, 30)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        brand = QLabel("SafeOti")
        brand.setObjectName("Brand")
        version = QLabel(tr("versão {versao}", versao=__version__))
        version.setObjectName("BrandVersion")
        brand_text.addWidget(brand)
        brand_text.addWidget(version)
        brand_row.addWidget(logo, 0, Qt.AlignVCenter)
        brand_row.addLayout(brand_text, 1)
        side_layout.addLayout(brand_row)
        side_layout.addSpacing(16)

        from ui.signature import PulseCard

        self.pulse = PulseCard()
        side_layout.addWidget(self.pulse)
        side_layout.addSpacing(12)

        menu_label = QLabel(tr("MENU"))
        menu_label.setObjectName("NavCaption")
        side_layout.addWidget(menu_label)

        self.nav = anim.AnimatedNav()
        self.nav.setObjectName("Nav")
        self.nav.setFocusPolicy(Qt.NoFocus)
        # Com 13 páginas a lista pode não caber em janelas baixas: aí aparece uma barra fina.
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.nav.setIconSize(QSize(18, 18))
        self.nav.setCursor(Qt.PointingHandCursor)
        for name, icon_name in NAV_ITEMS:
            item = QListWidgetItem(icons.nav_icon(icon_name), tr(name))
            item.setSizeHint(QSize(200, 36))
            self.nav.addItem(item)
        side_layout.addWidget(self.nav, 1)

        # Rodapé: estado de administrador e ações globais
        footer = QFrame()
        footer.setObjectName("SidebarFooter")
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(12, 12, 12, 12)
        footer_layout.setSpacing(8)
        status_row = QHBoxLayout()
        status_row.setSpacing(8)
        lock = QLabel()
        lock.setPixmap(icons.pixmap("cadeado_aberto" if self._is_admin else "cadeado",
                                    theme.LIME if self._is_admin else theme.SCREEN_TEXT, 16))
        lock.setFixedSize(16, 16)
        status_text = QVBoxLayout()
        status_text.setSpacing(0)
        self.admin_badge = QLabel(tr("Administrador") if self._is_admin else tr("Modo limitado"))
        self.admin_badge.setObjectName("AdminBadge")
        admin_hint = QLabel(tr("Acesso total") if self._is_admin else tr("Algumas funções bloqueadas"))
        admin_hint.setObjectName("AdminHint")
        status_text.addWidget(self.admin_badge)
        status_text.addWidget(admin_hint)
        status_row.addWidget(lock, 0, Qt.AlignVCenter)
        status_row.addLayout(status_text, 1)
        footer_layout.addLayout(status_row)
        if not self._is_admin:
            relaunch = button(tr("Reiniciar como admin"))
            relaunch.setObjectName("SidebarButton")
            relaunch.setToolTip(tr("Reinicia o SafeOti com privilégios de administrador."))
            relaunch.clicked.connect(lambda: request_admin_relaunch(self))
            footer_layout.addWidget(relaunch)
        # Atalho para o perfil ativo (só aparece com um perfil ligado)
        self.profile_btn = button("", icon_name="perfis")
        self.profile_btn.setObjectName("SidebarProfile")
        self.profile_btn.setToolTip(tr("Abrir a página Perfis"))
        self.profile_btn.setVisible(False)
        footer_layout.addWidget(self.profile_btn)
        side_layout.addWidget(footer)
        side_layout.addSpacing(6)

        self.restore_btn = button(
            tr("Criar ponto de restauro"),
            tooltip=tr("Cria um ponto de restauro do sistema antes de fazer alterações (exige administrador)."),
            icon_name="restauro",
        )
        self.restore_btn.setObjectName("SidebarGhost")
        self.restore_btn.clicked.connect(self._create_restore_point)
        side_layout.addWidget(self.restore_btn)

        self.update_btn = button(tr("Procurar atualizações"), icon_name="atualizar")
        self.update_btn.setObjectName("SidebarGhost")
        self.update_btn.clicked.connect(lambda: self.updates.activate(self))
        side_layout.addWidget(self.update_btn)
        root.addWidget(sidebar)

        # Páginas
        self.stack = anim.AnimatedStack()
        self.stack.setObjectName("Stack")
        self.dashboard = DashboardPage(self.settings.monitor_interval_ms)
        self.profiles = ProfilesPage()
        self.cleaner = CleanerPage()
        self.diskspace = DiskSpacePage()
        self.startup = StartupPage()
        self.processes = ProcessesPage()
        self.programs = ProgramsPage()
        self.gaming = GamingPage(self.settings.gaming_close_apps)
        self.fps = FpsPage()
        self.tweaks = TweaksPage()
        self.health = HealthPage()
        self.settings_page = SettingsPage(self.settings)
        # A ordem tem de seguir NAV_ITEMS.
        self._pages = [
            self.dashboard,
            self.profiles,
            self.cleaner,
            self.diskspace,
            self.startup,
            self.processes,
            self.programs,
            self.gaming,
            self.fps,
            self.tweaks,
            self.health,
            self.settings_page,
        ]
        assert len(self._pages) == len(NAV_ITEMS)
        for page in self._pages:
            self.stack.addWidget(page)
            page.status_message.connect(self._show_status)
        root.addWidget(self.stack, 1)

        self.nav.currentRowChanged.connect(self._on_page_changed)
        self.nav.setCurrentRow(0)
        self.gaming.open_settings.connect(
            lambda: self.nav.setCurrentRow(self._pages.index(self.settings_page))
        )
        self.settings_page.settings_saved.connect(self._on_settings_saved)
        self.settings_page.update_check_requested.connect(lambda: self.updates.activate(self.settings_page))
        self.profile_btn.clicked.connect(lambda: self.nav.setCurrentRow(self._pages.index(self.profiles)))
        self.profiles.profiles_changed.connect(self._update_profile_indicator)
        self._update_profile_indicator()

        status = QStatusBar()
        status.setSizeGripEnabled(True)
        self.setStatusBar(status)
        if self._is_admin:
            self._show_status(tr("Pronto. A correr como administrador."))
        else:
            self._show_status(tr("Pronto. Algumas funções exigem privilégios de administrador."))

    def _on_page_changed(self, index: int) -> None:
        self.stack.slide_to(index)
        if 0 <= index < len(self._pages):
            # Perfis, FPS Máximo, Otimizações e Modo Gaming mexem nas mesmas definições:
            # cada página relê o estado ao ser aberta para não mostrar informação antiga.
            sync = getattr(self._pages[index], "sync_state", None)
            if callable(sync):
                sync()
        self._update_profile_indicator()

    def _update_profile_indicator(self) -> None:
        profile_id = profiles.active_profile_id()
        if profile_id:
            name = profiles.profile_name(profile_id)
            # A barra lateral tem largura fixa: nomes compridos ficam com "…" e o texto inteiro na dica.
            self.profile_btn.ensurePolished()
            metrics = QFontMetrics(self.profile_btn.font())
            self.profile_btn.setText(metrics.elidedText(name, Qt.ElideRight, 130))
            self.profile_btn.setToolTip(tr("Perfil ativo: {name}", name=name) + "\n" + tr("Abrir a página Perfis"))
        self.profile_btn.setVisible(bool(profile_id))

    def _show_status(self, message: str) -> None:
        self.statusBar().showMessage(message, 15000)

    # ------------------------------------------------------------ monitor --
    def _start_monitor(self) -> None:
        self.monitor = MonitorWorker(self.settings.monitor_interval_ms)
        self.monitor.snapshot.connect(self.dashboard.update_snapshot)
        self.monitor.snapshot.connect(lambda snap: self.pulse.set_load(snap.cpu_total))
        self.monitor.failed.connect(self._on_monitor_failed)
        self.monitor.start()

    # -------------------------------------------------------- atualizações --
    def _refresh_update_button(self) -> None:
        updates = self.updates
        text = updates.button_text()
        self.update_btn.setText(text)
        self.update_btn.setEnabled(not updates.busy)
        ready = updates.state in (updates.AVAILABLE, updates.READY)
        variant = "primary" if ready else ""
        if self.update_btn.property("variant") != variant:
            self.update_btn.setObjectName("SidebarButton" if ready else "SidebarGhost")
            self.update_btn.setProperty("variant", variant)
            # Cores da barra lateral (grafite): ícone escuro sobre o botão lima, claro no fantasma.
            color = getattr(theme, "ON_LIME", "#ffffff") if ready else getattr(theme, "SCREEN_SOFT", "#111111")
            self.update_btn.setIcon(icons.icon("atualizar", color, 16))
            self.update_btn.style().unpolish(self.update_btn)
            self.update_btn.style().polish(self.update_btn)
        if updates.state == updates.READY:
            tip = tr("O SafeOti {versao} já foi transferido. Reinicie para o instalar "
                     "(também é instalado quando fechar a aplicação).", versao=updates.version)
        elif updates.state == updates.AVAILABLE:
            tip = tr("Está disponível o SafeOti {versao}.", versao=updates.version)
        else:
            tip = tr("Versão instalada: {versao}. Procura novas versões no GitHub.", versao=__version__)
        self.update_btn.setToolTip(tip)
        self.settings_page.set_update_state(text, not updates.busy)

    def _on_update_settings_changed(self) -> None:
        # A janela de atualização mudou settings.skipped_version: guarda e sincroniza.
        from core.settings import save_settings

        self.settings_page.sync_skipped_version(self.settings.skipped_version)
        try:
            save_settings(self.settings)
        except Exception:  # noqa: BLE001
            log.exception("Não foi possível guardar as definições.")

    def _on_monitor_failed(self, message: str) -> None:
        self._show_status(tr("Monitor do sistema: {message}", message=message))

    def _on_settings_saved(self, settings: Settings) -> None:
        interval_changed = settings.monitor_interval_ms != self.settings.monitor_interval_ms
        theme_changed = settings.theme != self.settings.theme
        language_changed = settings.language != self.settings.language
        # O idioma não muda a meio da sessão (ficaria metade da interface em cada
        # idioma): fica guardado e é aplicado ao reabrir.
        if theme_changed:
            from PySide6.QtWidgets import QApplication

            theme.apply(QApplication.instance(), settings.theme)
            refresh = getattr(self.stack, "refresh_theme", None)
            if callable(refresh):
                refresh()
        if theme_changed or language_changed:
            notes = []
            if theme_changed:
                notes.append(tr("Gráficos e ícones já desenhados ficam com as cores novas quando reabrir o SafeOti."))
            if language_changed:
                notes.append(tr("O novo idioma será usado quando reabrir o SafeOti."))
            show_info(
                self,
                tr("Aparência"),
                tr("Tema aplicado.") if theme_changed else tr("Idioma guardado."),
                "\n\n".join(notes),
            )
        anim.set_enabled(settings.animations)
        self.settings = settings
        self.gaming.set_apps(settings.gaming_close_apps)
        if interval_changed:
            self.monitor.set_interval(settings.monitor_interval_ms)
            self.dashboard.set_interval(settings.monitor_interval_ms)

    # --------------------------------------------------- ponto de restauro --
    def _create_restore_point(self) -> None:
        if not admin.is_admin():
            if confirm(
                self,
                tr("Ponto de restauro"),
                tr("Criar um ponto de restauro exige privilégios de administrador."),
                tr("Quer reiniciar o SafeOti como administrador?"),
                yes_text=tr("Reiniciar como administrador"),
                no_text=tr("Cancelar"),
                danger=False,
            ):
                request_admin_relaunch(self)
            return
        if not confirm(
            self,
            tr("Ponto de restauro"),
            tr("Criar agora um ponto de restauro do sistema?"),
            tr("Recomendado antes de alterar o arranque ou limpar ficheiros do sistema. Pode demorar alguns minutos."),
            yes_text=tr("Criar"),
            no_text=tr("Cancelar"),
            danger=False,
        ):
            return
        self.restore_btn.setEnabled(False)
        self.restore_btn.setText(tr("A criar ponto de restauro…"))
        self._show_status(tr("A criar ponto de restauro do sistema…"))
        self._restore_worker = start_task(
            admin.create_restore_point, on_success=self._on_restore_done, on_error=self._on_restore_error
        )

    def _reset_restore_button(self) -> None:
        self.restore_btn.setEnabled(True)
        self.restore_btn.setText(tr("Criar ponto de restauro"))

    def _on_restore_done(self, result: admin.RestorePointResult) -> None:
        self._reset_restore_button()
        self._show_status(result.message)
        if result.ok:
            show_info(self, tr("Ponto de restauro"), result.message)
        else:
            show_warning(self, tr("Ponto de restauro"), result.message)

    def _on_restore_error(self, message: str) -> None:
        self._reset_restore_button()
        show_error(self, tr("Ponto de restauro"), message)

    # -------------------------------------------------------------- fechar --
    def closeEvent(self, event) -> None:  # noqa: N802 - API Qt
        if not self._skip_close_prompts:
            if workers.running_tasks():
                if not confirm(
                    self,
                    tr("Operação em curso"),
                    tr("Há uma operação em curso (por exemplo, uma limpeza)."),
                    tr("Quer cancelá-la e fechar o SafeOti?"),
                    yes_text=tr("Cancelar e fechar"),
                    no_text=tr("Continuar"),
                ):
                    event.ignore()
                    return
            if self.gaming.is_active():
                box = QMessageBox(self)
                box.setWindowTitle(tr("Modo Gaming ativo"))
                box.setIcon(QMessageBox.Question)
                box.setText(tr("O Modo Gaming está ativo."))
                box.setInformativeText(
                    tr(
                        "Quer desativá-lo e repor o plano de energia anterior antes de sair?\n"
                        "Se o mantiver ativo, pode desativá-lo na próxima vez que abrir o SafeOti."
                    )
                )
                restore = box.addButton(tr("Desativar e sair"), QMessageBox.YesRole)
                box.addButton(tr("Manter e sair"), QMessageBox.NoRole)
                cancel = box.addButton(tr("Cancelar"), QMessageBox.RejectRole)
                box.setDefaultButton(restore)
                box.exec()
                clicked = box.clickedButton()
                if clicked is cancel or clicked is None:
                    event.ignore()
                    return
                if clicked is restore:
                    error = self.gaming.deactivate_blocking()
                    if error:
                        show_error(self, tr("Modo Gaming"), tr("Não foi possível repor todas as definições."), error)

        log.info("A fechar o SafeOti.")
        for page in self._pages:
            shutdown = getattr(page, "shutdown", None)
            if shutdown:
                try:
                    shutdown()
                except Exception:  # noqa: BLE001
                    log.exception("Erro ao parar a página %s", type(page).__name__)
        workers.stop_all(timeout_ms=8000)
        self.updates.on_app_closing()
        event.accept()

