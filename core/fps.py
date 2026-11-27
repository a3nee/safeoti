"""Perfil FPS Máximo: conjunto de otimizações do Windows para jogos, todas reversíveis.

Cada otimização é uma definição real do Windows (plano de energia, valores de
registo documentados, serviços em segundo plano). Antes de alterar seja o que
for, o valor anterior é guardado em %APPDATA%\\SafeOti\\fps_state.json, para
que "Desativar" reponha exatamente o que estava, mesmo depois de reiniciar o PC.
Só os valores que o SafeOti alterou são repostos: o que já estava otimizado
fica como estava.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

import psutil

from . import gaming
from .admin import is_admin
from .gaming import GamingError, PowerScheme
from .i18n import tr
from .settings import delete_json_state, read_json_state, write_json_state
from .utils import IS_WINDOWS, run_hidden

try:  # só existe no Windows
    import winreg
except ImportError:  # pragma: no cover - outros sistemas
    winreg = None  # type: ignore[assignment]

log = logging.getLogger("safeoti.fps")

STATE_FILE = "fps_state.json"

REG_SZ = 1
REG_DWORD = 4

# Serviços parados temporariamente (voltam a arrancar ao desativar ou ao reiniciar o PC).
BACKGROUND_SERVICES = ("SysMain", "WSearch", "DiagTrack")

GAME_GPU_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"
GAME_GPU_VALUE = "GpuPreference=2;"
GAME_TWEAK_ID = "game_gpu"


class FpsError(GamingError):
    """Erro do perfil FPS Máximo (mensagem pronta a mostrar)."""


@dataclass(frozen=True)
class RegSetting:
    root: str  # "HKCU" ou "HKLM"
    path: str
    name: str
    value: object
    kind: int = REG_DWORD
    absent_ok: bool = False  # valor inexistente = predefinição do Windows já é a desejada
    # Ao repor um valor que não existia, apaga também até N chaves do caminho
    # (da mais funda para cima) se tiverem ficado vazias.
    cleanup_levels: int = 0


@dataclass(frozen=True)
class Tweak:
    id: str
    title: str
    description: str
    needs_admin: bool = False
    needs_restart: bool = False
    default: bool = True
    settings: Tuple[RegSetting, ...] = ()
    broadcast: str = ""  # área a anunciar com WM_SETTINGCHANGE depois de alterar


@dataclass
class FpsOptions:
    tweaks: List[str] = field(default_factory=list)
    game_exe: str = ""
    # Otimizações adicionais só de registo (por exemplo, as de um jogo num perfil).
    extra: List["Tweak"] = field(default_factory=list)
    # Quem ativou: "" = página FPS Máximo; senão, o id do perfil (página Perfis).
    owner: str = ""


@dataclass
class FpsReport:
    active: bool
    changes: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    restart_needed: bool = False


_MM_PROFILE = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile"


def all_tweaks() -> List[Tweak]:
    """Otimizações do perfil, pela ordem em que são aplicadas."""
    return [
        Tweak(
            "power_plan",
            tr("Plano de energia Desempenho Máximo"),
            tr("Ativa o plano 'Desempenho máximo' (é criado se o Windows o tiver oculto): o processador deixa de "
               "reduzir a frequência e de estacionar núcleos. Gasta mais energia; num portátil, use ligado à corrente."),
        ),
        Tweak(
            "game_mode",
            tr("Modo de Jogo do Windows ligado"),
            tr("Garante que o Modo de Jogo está ligado: o Windows dá prioridade ao jogo e não instala "
               "atualizações nem controladores a meio da sessão."),
            settings=(
                RegSetting("HKCU", r"Software\Microsoft\GameBar", "AutoGameModeEnabled", 1, absent_ok=True),
                RegSetting("HKCU", r"Software\Microsoft\GameBar", "AllowAutoGameMode", 1, absent_ok=True),
            ),
        ),
        Tweak(
            "game_dvr",
            tr("Gravação em segundo plano (Game DVR) desligada"),
            tr("Desliga a captura da Xbox Game Bar, que grava o ecrã em segundo plano e consome GPU, CPU e disco "
               "enquanto joga."),
            settings=(
                RegSetting("HKCU", r"System\GameConfigStore", "GameDVR_Enabled", 0),
                RegSetting("HKCU", r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0),
            ),
        ),
        Tweak(
            "visual_effects",
            tr("Transparências do Windows desligadas"),
            tr("Desliga o efeito de transparência das janelas e da barra de tarefas, que ocupa a placa gráfica "
               "sem necessidade. Tem efeito imediato."),
            settings=(
                RegSetting("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                           "EnableTransparency", 0),
            ),
            broadcast="ImmersiveColorSet",
        ),
        Tweak(
            "scheduler",
            tr("Prioridade do agendador para jogos"),
            tr("Reserva menos CPU para tarefas em segundo plano e sobe a prioridade de CPU e GPU da categoria "
               "'Games' do agendador multimédia do Windows."),
            needs_admin=True,
            needs_restart=True,
            settings=(
                RegSetting("HKLM", _MM_PROFILE, "SystemResponsiveness", 10),
                RegSetting("HKLM", _MM_PROFILE + r"\Tasks\Games", "GPU Priority", 8),
                RegSetting("HKLM", _MM_PROFILE + r"\Tasks\Games", "Priority", 6),
                RegSetting("HKLM", _MM_PROFILE + r"\Tasks\Games", "Scheduling Category", "High", REG_SZ),
                RegSetting("HKLM", _MM_PROFILE + r"\Tasks\Games", "SFIO Priority", "High", REG_SZ),
            ),
        ),
        Tweak(
            "power_throttling",
            tr("Limitação de energia dos processos desligada"),
            tr("Impede o Windows de reduzir a velocidade de processos para poupar energia (Power Throttling)."),
            needs_admin=True,
            needs_restart=True,
            settings=(
                RegSetting("HKLM", r"SYSTEM\CurrentControlSet\Control\Power\PowerThrottling", "PowerThrottlingOff", 1),
            ),
        ),
        Tweak(
            "services",
            tr("Parar serviços em segundo plano"),
            tr("Para temporariamente a indexação de pesquisa, o SysMain e a telemetria, que usam disco e CPU. "
               "Voltam a arrancar ao desativar o perfil ou ao reiniciar o PC."),
            needs_admin=True,
        ),
        Tweak(
            "gpu_scheduling",
            tr("Agendamento de GPU acelerado por hardware"),
            tr("Liga o agendamento de GPU por hardware (HAGS), necessário para a geração de fotogramas "
               "(DLSS 3 / FSR 3). Exige placa gráfica e controladores recentes; em PCs antigos pode não ajudar."),
            needs_admin=True,
            needs_restart=True,
            default=False,
            settings=(
                RegSetting("HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode", 2),
            ),
        ),
    ]


# --------------------------------------------------------------------------- #
# Registo do Windows
# --------------------------------------------------------------------------- #
def _root(root: str):
    return winreg.HKEY_LOCAL_MACHINE if root == "HKLM" else winreg.HKEY_CURRENT_USER


def reg_read(root: str, path: str, name: str) -> Optional[Tuple[object, int]]:
    """Devolve (valor, tipo) ou None se o valor não existir."""
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(_root(root), path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            value, kind = winreg.QueryValueEx(key, name)
            return value, kind
    except FileNotFoundError:
        return None


def reg_write(root: str, path: str, name: str, value: object, kind: int) -> None:
    with winreg.CreateKeyEx(_root(root), path, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as key:
        winreg.SetValueEx(key, name, 0, kind, value)


def reg_delete(root: str, path: str, name: str) -> None:
    try:
        with winreg.OpenKey(_root(root), path, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as key:
            winreg.DeleteValue(key, name)
    except FileNotFoundError:
        pass


def reg_delete_empty_key(root: str, path: str) -> bool:
    """Apaga a chave só se não tiver valores nem subchaves. Devolve True se já não existir."""
    try:
        with winreg.OpenKey(_root(root), path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            subkeys, values, _modified = winreg.QueryInfoKey(key)
        if subkeys or values:
            return False
        winreg.DeleteKeyEx(_root(root), path, winreg.KEY_WOW64_64KEY, 0)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        log.debug("Não foi possível apagar a chave vazia %s\\%s", root, path, exc_info=True)
        return False


def _broadcast_setting_change(area: str) -> None:
    """Avisa as janelas abertas de que uma definição mudou (efeito imediato, sem terminar sessão)."""
    if not IS_WINDOWS or not area:
        return
    try:
        import ctypes

        result = ctypes.c_size_t()
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, area, 0x0002, 2000, ctypes.byref(result))
    except Exception:  # noqa: BLE001 - é só um aviso às outras janelas
        log.debug("WM_SETTINGCHANGE falhou", exc_info=True)


def _setting_ok(setting: RegSetting) -> bool:
    current = reg_read(setting.root, setting.path, setting.name)
    if current is None:
        return setting.absent_ok
    return current[0] == setting.value


def _encode(value: object) -> object:
    return {"hex": value.hex()} if isinstance(value, (bytes, bytearray)) else value


def _decode(value: object) -> object:
    if isinstance(value, dict) and "hex" in value:
        return bytes.fromhex(str(value["hex"]))
    return value


def _apply_settings(settings: Tuple[RegSetting, ...], saved: dict) -> int:
    """Escreve os valores que ainda não estão certos. Devolve quantos foram alterados.

    ``saved`` é preenchido à medida que cada valor é escrito, para que uma
    falha a meio não deixe alterações por registar.
    """
    entries = saved.setdefault("registry", [])
    for setting in settings:
        if _setting_ok(setting):
            continue
        previous = reg_read(setting.root, setting.path, setting.name)
        entry = {"root": setting.root, "path": setting.path, "name": setting.name, "existed": previous is not None}
        if previous is not None:
            entry["value"] = _encode(previous[0])
            entry["kind"] = previous[1]
        elif setting.cleanup_levels:
            entry["cleanup_levels"] = setting.cleanup_levels
        reg_write(setting.root, setting.path, setting.name, setting.value, setting.kind)
        entries.append(entry)
    if not entries:
        del saved["registry"]
    return len(entries)


def _revert_settings(saved: dict) -> None:
    entries = saved.get("registry") or []
    while entries:
        entry = entries[-1]
        if entry.get("existed"):
            reg_write(entry["root"], entry["path"], entry["name"], _decode(entry.get("value")), int(entry["kind"]))
        else:
            reg_delete(entry["root"], entry["path"], entry["name"])
            _cleanup_keys(entry["root"], entry["path"], int(entry.get("cleanup_levels") or 0))
        entries.pop()


def _cleanup_keys(root: str, path: str, levels: int) -> None:
    """Apaga as chaves vazias que ficaram para trás (nunca uma chave com conteúdo)."""
    for _ in range(max(0, levels)):
        if not path or not reg_delete_empty_key(root, path):
            return
        path = path.rpartition("\\")[0]


# --------------------------------------------------------------------------- #
# Plano de energia
# --------------------------------------------------------------------------- #
def _is_ultimate(scheme: Optional[PowerScheme]) -> bool:
    if scheme is None:
        return False
    return scheme.guid == gaming.GUID_ULTIMATE_PERFORMANCE or scheme.name.lower() in gaming._ULTIMATE_NAMES


def _find_or_create_ultimate() -> Tuple[Optional[PowerScheme], bool]:
    """Devolve (plano Desempenho máximo, foi criado agora)."""
    for scheme in gaming.list_power_schemes():
        if _is_ultimate(scheme):
            return scheme, False
    # O plano existe em todas as edições recentes do Windows, mas vem oculto: duplicá-lo torna-o visível.
    result = run_hidden(["powercfg.exe", "/duplicatescheme", gaming.GUID_ULTIMATE_PERFORMANCE], timeout=20)
    created = gaming.parse_schemes(result.stdout) if result.ok else []
    if created:
        return created[0], True
    log.info("Perfil FPS: não foi possível criar o plano Desempenho máximo (%s)", result.output)
    return None, False


def _apply_power_plan(saved: dict) -> List[str]:
    current = gaming.get_active_scheme()
    if _is_ultimate(current):
        return []
    target, created = _find_or_create_ultimate()
    if created and target is not None:
        saved["created"] = target.guid
    if target is None:
        target = gaming.choose_performance_scheme(gaming.list_power_schemes())
        if target is None:
            target = PowerScheme(gaming.GUID_HIGH_PERFORMANCE, tr("Alto desempenho"))
    if current and current.guid == target.guid:
        return []
    if current:
        saved["previous"] = {"guid": current.guid, "name": current.name}
    gaming.set_active_scheme(target.guid)
    saved["applied"] = {"guid": target.guid, "name": target.name}
    before = current.name if current else tr("desconhecido")
    return [tr("Plano de energia: '{before}' → '{new}'", before=before, new=target.name)]


def _revert_power_plan(saved: dict) -> List[str]:
    changes: List[str] = []
    previous = saved.get("previous") or {}
    if saved.get("applied") and previous.get("guid"):
        gaming.set_active_scheme(previous["guid"])
        changes.append(tr("Plano de energia reposto: '{name}'", name=previous.get("name", previous["guid"])))
        saved.pop("applied", None)
    created = saved.get("created")
    if created:
        result = run_hidden(["powercfg.exe", "/delete", created], timeout=20)
        if not result.ok:
            log.warning("Perfil FPS: não foi possível apagar o plano criado (%s)", result.output)
        saved.pop("created", None)
    return changes


# --------------------------------------------------------------------------- #
# Serviços em segundo plano
# --------------------------------------------------------------------------- #
def service_running(name: str) -> Optional[bool]:
    """True/False conforme o serviço está a correr; None se não existir."""
    getter = getattr(psutil, "win_service_get", None)
    if getter is None:
        return None
    try:
        return getter(name).status() == "running"
    except Exception:  # noqa: BLE001 - serviço inexistente ou sem acesso
        return None


def _apply_services(saved: dict) -> List[str]:
    stopped = saved.setdefault("stopped", [])
    failed: List[str] = []
    for name in BACKGROUND_SERVICES:
        if not service_running(name):
            continue
        result = run_hidden(["sc.exe", "stop", name], timeout=30)
        if result.ok:
            stopped.append(name)
        else:
            failed.append(name)
    if failed:
        saved["failed"] = failed
    if not stopped:
        del saved["stopped"]
        return []
    return [tr("Serviços parados: {names}", names=", ".join(stopped))]


def _revert_services(saved: dict) -> List[str]:
    started: List[str] = []
    for name in list(saved.get("stopped") or []):
        if service_running(name) is False:
            result = run_hidden(["sc.exe", "start", name], timeout=30)
            if not result.ok:
                raise FpsError(tr("Não foi possível iniciar o serviço {name}: {detail}", name=name,
                                  detail=result.output or tr("erro desconhecido")))
            started.append(name)
        saved["stopped"].remove(name)
    return [tr("Serviços iniciados: {names}", names=", ".join(started))] if started else []


# --------------------------------------------------------------------------- #
# Jogo (placa gráfica dedicada)
# --------------------------------------------------------------------------- #
def game_setting(game_exe: str) -> RegSetting:
    return RegSetting("HKCU", GAME_GPU_KEY, os.path.normpath(game_exe), GAME_GPU_VALUE, REG_SZ)


def validate_game_exe(path: str) -> str:
    """Caminho normalizado do executável do jogo, ou erro pronto a mostrar."""
    clean = os.path.normpath(path.strip().strip('"'))
    if not clean.lower().endswith(".exe") or not os.path.isfile(clean):
        raise FpsError(tr("O ficheiro do jogo não existe ou não é um .exe: {path}", path=path))
    return clean


# --------------------------------------------------------------------------- #
# Estado
# --------------------------------------------------------------------------- #
def load_state() -> dict:
    return read_json_state(STATE_FILE)


def is_active() -> bool:
    return bool(load_state().get("active"))


def owner() -> str:
    """Id do perfil que ativou o FPS Máximo ("" se foi a página FPS Máximo ou se está desativado)."""
    state = load_state()
    return str(state.get("owner") or "") if state.get("active") else ""


def _tweak_ok(tweak: Tweak) -> bool:
    if tweak.id == "power_plan":
        return _is_ultimate(gaming.get_active_scheme())
    if tweak.id == "services":
        return not any(service_running(name) for name in BACKGROUND_SERVICES)
    return all(_setting_ok(setting) for setting in tweak.settings)


def status() -> Dict[str, bool]:
    """Para cada otimização, se o Windows já está configurado dessa forma neste momento."""
    result: Dict[str, bool] = {}
    for tweak in all_tweaks():
        try:
            result[tweak.id] = _tweak_ok(tweak)
        except (OSError, GamingError) as exc:
            log.warning("Perfil FPS: não foi possível verificar %s: %s", tweak.id, exc)
            result[tweak.id] = False
    return result


def _apply_tweak(tweak: Tweak, saved: dict) -> List[str]:
    if tweak.id == "power_plan":
        return _apply_power_plan(saved)
    if tweak.id == "services":
        return _apply_services(saved)
    changed = _apply_settings(tweak.settings, saved)
    if changed:
        _broadcast_setting_change(tweak.broadcast)
        return [tweak.title]
    return []


def _revert_tweak(tweak_id: str, saved: dict, broadcast: str = "") -> List[str]:
    if tweak_id == "power_plan":
        return _revert_power_plan(saved)
    if tweak_id == "services":
        return _revert_services(saved)
    had_entries = bool(saved.get("registry"))
    _revert_settings(saved)
    if had_entries:
        _broadcast_setting_change(broadcast)
    return []


def activate(options: FpsOptions, admin_check: Callable[[], bool] = is_admin) -> FpsReport:
    """Aplica as otimizações escolhidas e devolve o que foi alterado."""
    if not IS_WINDOWS:
        raise FpsError(tr("O perfil FPS Máximo só está disponível no Windows."))
    if is_active():
        raise FpsError(tr("O perfil FPS Máximo já está ativo."))
    if gaming.is_active():
        raise FpsError(tr("Desative primeiro o Modo Gaming: os dois alteram o plano de energia."))
    game_exe = validate_game_exe(options.game_exe) if options.game_exe.strip() else ""

    wanted = set(options.tweaks)
    elevated = admin_check()
    report = FpsReport(active=True)
    state: dict = {"active": True, "activated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "tweaks": {}}
    if options.owner:
        state["owner"] = options.owner
    write_json_state(STATE_FILE, state)
    log.info("Perfil FPS: a ativar %s", sorted(wanted | {t.id for t in options.extra}))

    tweaks = [t for t in all_tweaks() if t.id in wanted]
    if game_exe:
        tweaks.append(Tweak(
            GAME_TWEAK_ID,
            tr("Placa gráfica de alto desempenho para {game}", game=os.path.basename(game_exe)),
            "",
            settings=(game_setting(game_exe),),
        ))
    tweaks.extend(options.extra)

    for tweak in tweaks:
        if tweak.needs_admin and not elevated:
            report.warnings.append(tr("{title}: exige privilégios de administrador (não aplicado).", title=tweak.title))
            continue
        saved: dict = {}
        try:
            changes = _apply_tweak(tweak, saved)
        except PermissionError:
            report.warnings.append(tr("{title}: sem permissão para alterar esta definição.", title=tweak.title))
        except (OSError, GamingError) as exc:
            report.warnings.append(tr("{title}: {error}", title=tweak.title, error=exc))
        else:
            if changes:
                report.changes.extend(changes)
                report.restart_needed = report.restart_needed or tweak.needs_restart
            else:
                report.changes.append(tr("{title}: já estava assim (sem alteração).", title=tweak.title))
            if saved.get("failed"):
                report.warnings.append(tr("Não foi possível parar: {names}", names=", ".join(saved.pop("failed"))))
        finally:
            saved.pop("failed", None)
            if saved:
                saved["title"] = tweak.title
                saved["broadcast"] = tweak.broadcast
                state["tweaks"][tweak.id] = saved
                write_json_state(STATE_FILE, state)

    state["changes"] = report.changes
    state["warnings"] = report.warnings
    state["restart_needed"] = report.restart_needed
    write_json_state(STATE_FILE, state)
    for change in report.changes:
        log.info("Perfil FPS: %s", change)
    for warning in report.warnings:
        log.warning("Perfil FPS: %s", warning)
    return report


def deactivate() -> FpsReport:
    """Repõe tudo o que o perfil alterou. O que não puder ser reposto fica guardado para nova tentativa."""
    state = load_state()
    report = FpsReport(active=False)
    if not state.get("active"):
        report.changes.append(tr("O perfil FPS Máximo não estava ativo."))
        return report
    if gaming.is_active():
        raise FpsError(tr("Desative primeiro o Modo Gaming: os dois alteram o plano de energia."))

    restart_tweaks = {t.id for t in all_tweaks() if t.needs_restart}
    tweaks: dict = state.get("tweaks") or {}
    remaining: dict = {}
    for tweak_id in reversed(list(tweaks)):
        saved = tweaks[tweak_id]
        title = saved.get("title") or tweak_id
        try:
            changes = _revert_tweak(tweak_id, saved, str(saved.get("broadcast") or ""))
        except PermissionError:
            remaining[tweak_id] = saved
            report.warnings.append(
                tr("{title}: exige privilégios de administrador para repor. Reinicie o SafeOti como administrador "
                   "e desative de novo.", title=title)
            )
        except (OSError, GamingError, KeyError, ValueError, TypeError) as exc:
            remaining[tweak_id] = saved
            report.warnings.append(tr("{title}: {error}", title=title, error=exc))
        else:
            report.changes.extend(changes or [tr("Reposto: {title}", title=title)])
            report.restart_needed = report.restart_needed or tweak_id in restart_tweaks

    if not tweaks:
        report.changes.append(tr("O perfil não tinha alterado nada."))
    if remaining:
        # Fica ativo só com o que falta repor, para se poder tentar outra vez.
        state["tweaks"] = remaining
        state["changes"] = [tr("Por repor: {title}", title=saved.get("title") or key) for key, saved in remaining.items()]
        state["warnings"] = report.warnings
        write_json_state(STATE_FILE, state)
        report.active = True
    else:
        delete_json_state(STATE_FILE)
    for change in report.changes:
        log.info("Perfil FPS: %s", change)
    for warning in report.warnings:
        log.warning("Perfil FPS: %s", warning)
    return report
