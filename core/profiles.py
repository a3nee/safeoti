"""Perfis de otimização: um clique para preparar o PC para um jogo (ou para tudo).

Cada perfil junta, sem inventar nada de novo, as otimizações que o SafeOti já
sabe aplicar e repor:

* as do FPS Máximo (``core.fps``): plano de energia, Modo de Jogo, serviços…;
* as das Otimizações do Windows (``core.tweaks``): apps em segundo plano,
  Otimização da Entrega, animações…;
* e, nos perfis de jogos, duas definições ligadas ao executável do jogo:
  placa gráfica de alto desempenho e prioridade alta do processador
  (``Image File Execution Options\\<jogo>.exe\\PerfOptions``, a mesma definição
  que o Gestor de Tarefas usa, mas guardada para cada vez que o jogo abre).

Tudo é reversível: o FPS Máximo guarda os valores anteriores no seu próprio
estado, e o perfil guarda em ``%APPDATA%\\SafeOti\\profile_state.json`` quais
otimizações do Windows foi ele a aplicar. Ao desativar, só isso é reposto; o
que já estava aplicado antes (por exemplo na página Otimizações) fica como estava.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from . import fps, gaming, tweaks
from .admin import is_admin
from .gaming import GamingError
from .i18n import tr
from .settings import delete_json_state, read_json_state, write_json_state
from .utils import IS_WINDOWS

log = logging.getLogger("safeoti.profiles")

STATE_FILE = "profile_state.json"

IFEO_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options"
CPU_PRIORITY_HIGH = 3  # PerfOptions\CpuPriorityClass: 3 = Alta (nunca "Tempo real")
PRIORITY_PREFIX = "priority:"
GPU_PREFIX = fps.GAME_TWEAK_ID + ":"

# Otimizações do FPS Máximo comuns a todos os perfis (todas reversíveis).
_FPS_CORE: Tuple[str, ...] = (
    "power_plan",
    "game_mode",
    "game_dvr",
    "visual_effects",
    "scheduler",
    "power_throttling",
    "services",
)
# Otimizações do Windows que tiram peso em segundo plano enquanto se joga.
_LIGHT_BACKGROUND: Tuple[str, ...] = ("background_apps", "edge_background", "widgets")
# Impede o Windows de usar a ligação para enviar atualizações a outros PCs (latência).
_NETWORK: Tuple[str, ...] = ("delivery_optimization",)
# Fora do perfil Geral: o relatório de erros ajuda a perceber porque é que um programa falha.
_GENERAL_EXCLUDED = frozenset({"error_reporting"})


class ProfileError(GamingError):
    """Erro dos perfis (mensagem pronta a mostrar)."""


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    tagline: str
    description: str
    icon: str
    fps_tweaks: Tuple[str, ...]
    pc_tweaks: Tuple[str, ...]
    game: str = ""  # nome do jogo ("" = perfil Geral)
    processes: Tuple[str, ...] = ()  # executáveis com prioridade alta mesmo sem o jogo encontrado
    tip: str = ""


@dataclass
class GameInstall:
    """Onde o jogo de um perfil está instalado (pode não estar)."""

    paths: List[str] = field(default_factory=list)  # executáveis para a placa gráfica
    processes: List[str] = field(default_factory=list)  # nomes .exe para a prioridade alta
    note: str = ""


@dataclass
class ProfileReport:
    active: bool
    profile: str = ""
    changes: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    restart_needed: bool = False
    signout_needed: bool = False


# --------------------------------------------------------------------------- #
# Perfis
# --------------------------------------------------------------------------- #
def all_profiles() -> List[Profile]:
    general_pc = tuple(t.id for t in tweaks.all_tweaks() if t.id not in _GENERAL_EXCLUDED)
    return [
        Profile(
            "geral",
            tr("Geral"),
            tr("O máximo de desempenho em todo o PC, sem riscos."),
            tr("Aplica todas as otimizações seguras do SafeOti de uma vez: as do FPS Máximo (incluindo o "
               "agendamento de GPU por hardware) e as das Otimizações do Windows. Bom para o dia a dia e para "
               "jogos sem perfil próprio. Gasta mais energia: num portátil, use ligado à corrente."),
            "foguete",
            _FPS_CORE + ("gpu_scheduling",),
            general_pc,
        ),
        Profile(
            "cs2",
            tr("Counter-Strike 2"),
            tr("FPS altos e estáveis e menos latência para jogo competitivo."),
            tr("O CS2 depende sobretudo do processador. O perfil mantém o processador sempre na frequência "
               "máxima, dá prioridade alta ao jogo, desliga a gravação em segundo plano e impede o Windows de "
               "usar a ligação à Internet para enviar atualizações a outros PCs."),
            "alvo",
            _FPS_CORE,
            _LIGHT_BACKGROUND + _NETWORK,
            game="Counter-Strike 2",
            processes=("cs2.exe",),
            tip=tr("No jogo: ecrã completo, V-Sync desligado e NVIDIA Reflex ligado (em placas NVIDIA)."),
        ),
        Profile(
            "fortnite",
            tr("Fortnite"),
            tr("Mais FPS e menos quebras num jogo pesado na placa gráfica."),
            tr("O Fortnite puxa muito pela placa gráfica e pela memória. Além do essencial do FPS Máximo, o "
               "perfil liga o agendamento de GPU por hardware (necessário para a geração de fotogramas DLSS 3 / "
               "FSR 3; só fica em vigor depois de reiniciar o PC) e liberta memória em segundo plano."),
            "picareta",
            _FPS_CORE + ("gpu_scheduling",),
            _LIGHT_BACKGROUND + _NETWORK,
            game="Fortnite",
            processes=("FortniteClient-Win64-Shipping.exe",),
            tip=tr("No jogo: em PCs modestos use o modo de renderização Desempenho; limite os FPS à frequência do "
                   "monitor e ligue o NVIDIA Reflex (em placas NVIDIA)."),
        ),
        Profile(
            "roblox",
            tr("Roblox"),
            tr("Jogo mais fluido, sobretudo em PCs modestos."),
            tr("O Roblox é leve, mas é muitas vezes jogado em PCs mais fracos. O perfil tira peso ao Windows "
               "(animações, apps e serviços em segundo plano) para sobrar mais para o jogo e dá-lhe prioridade "
               "alta. O Roblox atualiza-se quase todas as semanas: depois de uma atualização, desative e volte a "
               "ativar o perfil para a placa gráfica ficar associada à versão nova."),
            "roblox",
            _FPS_CORE,
            _LIGHT_BACKGROUND + _NETWORK + ("animations",),
            game="Roblox",
            processes=("RobloxPlayerBeta.exe",),
            tip=tr("No jogo: defina a Qualidade Gráfica como manual e baixe-a até o jogo ficar fluido."),
        ),
        Profile(
            "fivem",
            tr("FiveM"),
            tr("Menos quebras em servidores de GTA V cheios de mods."),
            tr("Nos servidores com muitos mods, o FiveM usa muita memória e processador. O perfil liberta "
               "memória em segundo plano, mantém o processador na frequência máxima e dá prioridade alta ao "
               "processo do jogo (o FiveM_GTAProcess)."),
            "carro",
            _FPS_CORE,
            _LIGHT_BACKGROUND + _NETWORK,
            game="FiveM",
            processes=("FiveM_GTAProcess.exe",),
            tip=tr("No jogo: baixe a Densidade de População e o Extended Distance Scaling nas definições gráficas; "
                   "são o que mais pesa nos servidores com muitos mods."),
        ),
        Profile(
            "robrun",
            tr("Rob Run"),
            tr("Mais FPS e menos quebras no Rob Run."),
            tr("Mantém o processador na frequência máxima e liberta memória e rede em segundo plano. Com o "
               "executável do jogo (encontrado pelo SafeOti ou escolhido por si), o Rob Run fica também na placa "
               "gráfica de alto desempenho e com prioridade alta do processador."),
            "corrida",
            _FPS_CORE,
            _LIGHT_BACKGROUND + _NETWORK,
            game="Rob Run",
            # Sem nome de executável fixo: a prioridade usa o .exe encontrado na pasta do jogo ou escolhido.
            processes=(),
            tip=tr("Se o SafeOti não encontrar o Rob Run, use «Escolher o .exe…» e aponte para o executável "
                   "na pasta onde instalou o jogo."),
        ),
    ]


def get_profile(profile_id: str) -> Profile:
    for profile in all_profiles():
        if profile.id == profile_id:
            return profile
    raise ProfileError(tr("Perfil desconhecido: {profile}", profile=profile_id))


# --------------------------------------------------------------------------- #
# Encontrar os jogos
# --------------------------------------------------------------------------- #
def _env(name: str, default: str = "") -> str:
    return os.environ.get(name) or default


def _dedupe(paths: List[str]) -> List[str]:
    seen = set()
    result = []
    for path in paths:
        key = os.path.normcase(os.path.normpath(path))
        if key not in seen:
            seen.add(key)
            result.append(os.path.normpath(path))
    return result


def _steam_libraries() -> List[str]:
    roots: List[str] = []
    try:
        found = fps.reg_read("HKCU", r"Software\Valve\Steam", "SteamPath")
    except OSError:
        found = None
    if found and isinstance(found[0], str) and found[0]:
        roots.append(found[0])
    for base in (_env("ProgramFiles(x86)"), _env("ProgramFiles")):
        if base:
            roots.append(os.path.join(base, "Steam"))
    libraries: List[str] = []
    for root in _dedupe(roots):
        libraries.append(root)
        try:
            with open(os.path.join(root, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        for match in re.finditer(r'"path"\s+"([^"]+)"', text):
            libraries.append(match.group(1).replace("\\\\", "\\"))
    return _dedupe(libraries)


def _find_cs2() -> GameInstall:
    paths = []
    for library in _steam_libraries():
        exe = os.path.join(library, "steamapps", "common", "Counter-Strike Global Offensive",
                           "game", "bin", "win64", "cs2.exe")
        if os.path.isfile(exe):
            paths.append(exe)
    return GameInstall(paths=_dedupe(paths), processes=["cs2.exe"])


def _epic_installed() -> List[Tuple[str, str]]:
    """(AppName, pasta) de cada jogo instalado pela Epic Games."""
    manifest = os.path.join(_env("ProgramData", r"C:\ProgramData"), "Epic", "UnrealEngineLauncher",
                            "LauncherInstalled.dat")
    result: List[Tuple[str, str]] = []
    try:
        with open(manifest, encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
        for item in data.get("InstallationList") or []:
            if item.get("InstallLocation"):
                result.append((str(item.get("AppName", "")), str(item["InstallLocation"])))
    except (OSError, ValueError, AttributeError):
        pass
    return result


def _epic_install_locations(app_name: str) -> List[str]:
    locations = [path for name, path in _epic_installed() if name.lower() == app_name.lower()]
    for base in (_env("ProgramFiles"), _env("ProgramFiles(x86)")):
        if base:
            locations.append(os.path.join(base, "Epic Games", app_name))
    return _dedupe(locations)


def _find_fortnite() -> GameInstall:
    paths = []
    for location in _epic_install_locations("Fortnite"):
        exe = os.path.join(location, "FortniteGame", "Binaries", "Win64", "FortniteClient-Win64-Shipping.exe")
        if os.path.isfile(exe):
            paths.append(exe)
    return GameInstall(paths=_dedupe(paths), processes=["FortniteClient-Win64-Shipping.exe"])


def _newest(paths: List[str]) -> Optional[str]:
    existing = [p for p in paths if os.path.isfile(p)]
    if not existing:
        return None
    return max(existing, key=lambda p: os.path.getmtime(p))


def _find_roblox() -> GameInstall:
    local = _env("LOCALAPPDATA")
    bases = []
    if local:
        # Instalação normal e os lançadores alternativos mais comuns.
        bases += [os.path.join(local, name, "Versions") for name in ("Roblox", "Bloxstrap", "Fishstrap")]
    for program_files in (_env("ProgramFiles(x86)"), _env("ProgramFiles")):
        if program_files:
            bases.append(os.path.join(program_files, "Roblox", "Versions"))
    paths = []
    for base in bases:
        newest = _newest(glob.glob(os.path.join(glob.escape(base), "*", "RobloxPlayerBeta.exe")))
        if newest:
            paths.append(newest)
    return GameInstall(paths=_dedupe(paths), processes=["RobloxPlayerBeta.exe"])


def _find_fivem() -> GameInstall:
    local = _env("LOCALAPPDATA")
    paths: List[str] = []
    processes = ["FiveM_GTAProcess.exe"]
    if local:
        base = os.path.join(local, "FiveM")
        launcher = os.path.join(base, "FiveM.exe")
        if os.path.isfile(launcher):
            paths.append(launcher)
        # O jogo corre num subprocesso com o nome da versão do GTA V (ex.: FiveM_b3095_GTAProcess.exe).
        pattern = os.path.join(glob.escape(base), "FiveM.app", "data", "cache", "subprocess", "FiveM_*GTAProcess.exe")
        for exe in sorted(glob.glob(pattern)):
            paths.append(exe)
            processes.append(os.path.basename(exe))
    unique = []
    for name in processes:
        if name.lower() not in {p.lower() for p in unique}:
            unique.append(name)
    return GameInstall(paths=_dedupe(paths), processes=unique)


# Executáveis que vêm com os jogos mas não são o jogo: relatórios de erros, instaladores, anti-batota.
_HELPER_EXE = re.compile(
    r"^(unitycrashhandler|crashreport|crashpad|crashhandler|unins|setup|install|vc_?redist|vcredist|dxsetup|"
    r"dxwebsetup|ue4prereq|ueprereq|uepreq|easyanticheat|eac_|start_protected_game|battleye|be_service|"
    r"dotnet|ndp\d|oalinst|physx)",
    re.IGNORECASE,
)
# Pastas dentro do jogo onde só há redistribuíveis ou ferramentas do motor.
_SKIP_DIRS = {"_commonredist", "commonredist", "redist", "redistributables", "directx", "prerequisites",
              "prereqs", "__installer", "installers", "engine", "easyanticheat", "battleye", "monobleedingedge"}
_MAX_DEPTH = 4
_MAX_ENTRIES = 5000  # limite de ficheiros/pastas vistos por jogo, para nunca percorrer um disco inteiro


def _name_key(name: str) -> str:
    """'Rob Run', 'RobRun' e 'rob_run' dão todos 'robrun'."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _game_folders(key: str, extra_folders: List[str]) -> List[str]:
    """Pastas cujo nome começa por ``key``, procuradas só no primeiro nível dos sítios habituais."""
    bases = [os.path.join(library, "steamapps", "common") for library in _steam_libraries()]
    for program_files in (_env("ProgramFiles"), _env("ProgramFiles(x86)")):
        if program_files:
            bases += [program_files, os.path.join(program_files, "Epic Games"),
                      os.path.join(program_files, "GOG Galaxy", "Games")]
    local = _env("LOCALAPPDATA")
    if local:
        bases += [local, os.path.join(local, "Programs")]
    appdata = _env("APPDATA")
    if appdata:
        bases.append(os.path.join(appdata, "itch", "apps"))
    drive = _env("SystemDrive", "C:")
    bases += [drive + os.sep + "Games", drive + os.sep + "Jogos"]
    folders = [path for path in extra_folders if _name_key(os.path.basename(os.path.normpath(path))).startswith(key)]
    for base in _dedupe(bases):
        try:
            with os.scandir(base) as entries:
                for entry in entries:
                    if entry.is_dir() and _name_key(entry.name).startswith(key):
                        folders.append(entry.path)
        except OSError:
            continue
    return _dedupe([folder for folder in folders if os.path.isdir(folder)])


def _game_executables(folder: str, key: str) -> List[str]:
    """Executáveis do jogo numa pasta: os que têm o nome do jogo ou, se nenhum tiver, os menos fundos."""
    found: List[Tuple[int, str]] = []
    seen = 0
    pending = [(folder, 0)]
    while pending and seen < _MAX_ENTRIES:
        current, depth = pending.pop(0)
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    seen += 1
                    if entry.is_dir(follow_symlinks=False):
                        if depth < _MAX_DEPTH and entry.name.lower() not in _SKIP_DIRS:
                            pending.append((entry.path, depth + 1))
                    elif entry.name.lower().endswith(".exe") and not _HELPER_EXE.match(entry.name):
                        found.append((depth, entry.path))
        except OSError:
            continue
    named = [path for _depth, path in found if key in _name_key(os.path.basename(path))]
    if named:
        return sorted(named)
    if not found:
        return []
    shallowest = min(depth for depth, _path in found)
    return sorted(path for depth, path in found if depth == shallowest)[:3]


def _find_rob_run() -> GameInstall:
    key = _name_key("Rob Run")
    paths: List[str] = []
    epic = [path for _name, path in _epic_installed()]
    for folder in _game_folders(key, epic):
        paths += _game_executables(folder, key)
    paths = _dedupe(paths)
    processes: List[str] = []
    for path in paths:
        name = os.path.basename(path)
        if name.lower() not in {p.lower() for p in processes}:
            processes.append(name)
    return GameInstall(paths=paths, processes=processes)


_FINDERS: Dict[str, Callable[[], GameInstall]] = {
    "cs2": _find_cs2,
    "fortnite": _find_fortnite,
    "roblox": _find_roblox,
    "fivem": _find_fivem,
    "robrun": _find_rob_run,
}


def find_game(profile_id: str) -> GameInstall:
    finder = _FINDERS.get(profile_id)
    if finder is None:
        return GameInstall()
    try:
        return finder()
    except OSError as exc:
        log.warning("Perfis: não foi possível procurar o jogo de %s: %s", profile_id, exc)
        return GameInstall(processes=list(get_profile(profile_id).processes))


def find_all_games() -> Dict[str, GameInstall]:
    """Procura os jogos de todos os perfis (para correr numa thread)."""
    return {profile.id: find_game(profile.id) for profile in all_profiles() if profile.game}


# --------------------------------------------------------------------------- #
# O que cada perfil faz
# --------------------------------------------------------------------------- #
def _game_tweaks(profile: Profile, install: GameInstall, game_exe: str = "") -> List[fps.Tweak]:
    """Otimizações ligadas ao executável do jogo (placa gráfica e prioridade)."""
    if not profile.game:
        return []
    paths = list(install.paths)
    processes = list(install.processes or profile.processes)
    if game_exe:
        paths.insert(0, game_exe)
        name = os.path.basename(game_exe)
        if name.lower() not in {p.lower() for p in processes}:
            processes.append(name)
    result: List[fps.Tweak] = []
    for path in _dedupe(paths):
        result.append(fps.Tweak(
            GPU_PREFIX + os.path.normcase(os.path.normpath(path)),
            tr("Placa gráfica de alto desempenho para {game}", game=os.path.basename(path)),
            "",
            settings=(fps.game_setting(path),),
        ))
    for name in processes:
        result.append(fps.Tweak(
            PRIORITY_PREFIX + name.lower(),
            tr("Prioridade alta do processador para {game}", game=name),
            "",
            needs_admin=True,
            settings=(fps.RegSetting("HKLM", IFEO_KEY + "\\" + name + r"\PerfOptions", "CpuPriorityClass",
                                     CPU_PRIORITY_HIGH, fps.REG_DWORD, cleanup_levels=2),),
        ))
    return result


def plan(profile_id: str, install: Optional[GameInstall] = None, game_exe: str = "") -> List[Tuple[str, bool]]:
    """Lista (título, exige administrador) de tudo o que o perfil aplica, pela ordem em que aplica."""
    profile = get_profile(profile_id)
    fps_by_id = {t.id: t for t in fps.all_tweaks()}
    pc_by_id = {t.id: t for t in tweaks.all_tweaks()}
    items: List[Tuple[str, bool]] = []
    for tweak_id in profile.fps_tweaks:
        tweak = fps_by_id.get(tweak_id)
        if tweak is not None:
            title = tweak.title + (tr(" (requer reiniciar o PC)") if tweak.needs_restart else "")
            items.append((title, tweak.needs_admin))
    for tweak in _game_tweaks(profile, install if install is not None else GameInstall(), game_exe):
        items.append((tweak.title, tweak.needs_admin))
    for tweak_id in profile.pc_tweaks:
        tweak = pc_by_id.get(tweak_id)
        if tweak is not None:
            items.append((tweak.title, tweak.needs_admin))
    return items


# --------------------------------------------------------------------------- #
# Estado
# --------------------------------------------------------------------------- #
def load_state() -> dict:
    return read_json_state(STATE_FILE)


def active_profile_id() -> str:
    state = load_state()
    return str(state.get("profile") or "") if state.get("active") else ""


def is_active() -> bool:
    return bool(active_profile_id())


def profile_name(profile_id: str) -> str:
    """Nome do perfil a mostrar (o próprio id se for desconhecido)."""
    try:
        return get_profile(profile_id).name
    except ProfileError:
        return profile_id


# --------------------------------------------------------------------------- #
# Ativar / desativar
# --------------------------------------------------------------------------- #
def activate(profile_id: str, game_exe: str = "", admin_check: Callable[[], bool] = is_admin) -> ProfileReport:
    """Aplica o perfil e devolve o que foi alterado."""
    if not IS_WINDOWS:
        raise ProfileError(tr("Os perfis só estão disponíveis no Windows."))
    profile = get_profile(profile_id)
    current = active_profile_id()
    if current:
        raise ProfileError(tr("O perfil {name} já está ativo. Desative-o primeiro.", name=profile_name(current)))
    if fps.is_active():
        raise ProfileError(tr("O FPS Máximo está ativo. Desative-o primeiro na página FPS Máximo: o perfil "
                              "inclui essas otimizações."))
    if gaming.is_active():
        raise ProfileError(tr("Desative primeiro o Modo Gaming: os dois alteram o plano de energia."))
    if game_exe.strip():
        game_exe = fps.validate_game_exe(game_exe)
    install = find_game(profile.id) if profile.game else GameInstall()

    before = tweaks.applied_ids()
    wanted_pc = [tweak_id for tweak_id in profile.pc_tweaks if tweak_id not in before]
    state: dict = {
        "active": True,
        "profile": profile.id,
        "activated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "fps": False,
        # Escrito antes de aplicar: se o SafeOti fechar a meio, desativar ainda repõe o que foi aplicado.
        "pc_tweaks": wanted_pc,
    }
    write_json_state(STATE_FILE, state)
    log.info("Perfil %s: a ativar", profile.id)

    report = ProfileReport(active=True, profile=profile.id)
    options = fps.FpsOptions(tweaks=list(profile.fps_tweaks), extra=_game_tweaks(profile, install, game_exe),
                             owner=profile.id)
    try:
        fps_report = fps.activate(options, admin_check)
    except GamingError as exc:
        delete_json_state(STATE_FILE)  # nada foi aplicado
        raise ProfileError(str(exc)) from exc
    state["fps"] = True
    write_json_state(STATE_FILE, state)
    report.changes.extend(fps_report.changes)
    report.warnings.extend(fps_report.warnings)
    report.restart_needed = fps_report.restart_needed

    if wanted_pc:
        try:
            pc_report = tweaks.apply(wanted_pc, admin_check)
        except GamingError as exc:
            report.warnings.append(str(exc))
        else:
            report.changes.extend(pc_report.changes)
            report.warnings.extend(pc_report.warnings)
            report.restart_needed = report.restart_needed or pc_report.effect == tweaks.EFFECT_RESTART
            report.signout_needed = pc_report.effect == tweaks.EFFECT_SIGNOUT
    # Só fica registado o que foi mesmo aplicado agora (o que "já estava assim" não tem nada a repor).
    applied_now = tweaks.applied_ids()
    state["pc_tweaks"] = [tweak_id for tweak_id in wanted_pc if tweak_id in applied_now]

    state["changes"] = report.changes
    state["warnings"] = report.warnings
    write_json_state(STATE_FILE, state)
    for warning in report.warnings:
        log.warning("Perfil %s: %s", profile.id, warning)
    return report


def deactivate() -> ProfileReport:
    """Repõe tudo o que o perfil ativo alterou. O que não puder ser reposto fica para nova tentativa."""
    state = load_state()
    profile_id = str(state.get("profile") or "")
    report = ProfileReport(active=False, profile=profile_id)
    if not state.get("active"):
        report.changes.append(tr("Nenhum perfil estava ativo."))
        return report

    fps_left = False
    if state.get("fps") and fps.is_active() and fps.owner() == profile_id:
        try:
            fps_report = fps.deactivate()
        except GamingError as exc:
            fps_left = True
            report.warnings.append(str(exc))
        else:
            fps_left = fps_report.active
            report.changes.extend(fps_report.changes)
            report.warnings.extend(fps_report.warnings)
            report.restart_needed = fps_report.restart_needed

    applied = tweaks.applied_ids()
    pc_ids = [tweak_id for tweak_id in state.get("pc_tweaks") or [] if tweak_id in applied]
    if pc_ids:
        try:
            pc_report = tweaks.revert(pc_ids)
        except GamingError as exc:
            report.warnings.append(str(exc))
        else:
            report.changes.extend(pc_report.changes)
            report.warnings.extend(pc_report.warnings)
            report.restart_needed = report.restart_needed or pc_report.effect == tweaks.EFFECT_RESTART
            report.signout_needed = pc_report.effect == tweaks.EFFECT_SIGNOUT
        applied = tweaks.applied_ids()
    pc_left = [tweak_id for tweak_id in pc_ids if tweak_id in applied]

    if fps_left or pc_left:
        state["fps"] = fps_left
        state["pc_tweaks"] = pc_left
        state["warnings"] = report.warnings
        write_json_state(STATE_FILE, state)
        report.active = True
    else:
        delete_json_state(STATE_FILE)
    for warning in report.warnings:
        log.warning("Perfil %s: %s", profile_id, warning)
    return report


def switch(profile_id: str, game_exe: str = "", admin_check: Callable[[], bool] = is_admin) -> ProfileReport:
    """Desativa o perfil ativo (se houver) e ativa outro."""
    if active_profile_id():
        previous = deactivate()
        if previous.active:
            raise ProfileError(tr("Não foi possível desativar o perfil atual: {details}",
                                  details="; ".join(previous.warnings) or "?"))
    return activate(profile_id, game_exe, admin_check)
