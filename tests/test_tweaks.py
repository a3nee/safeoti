"""Testes das otimizações do PC (registo simulado)."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import fps, tweaks  # noqa: E402

MENU_KEY = ("HKCU", r"Control Panel\Desktop", "MenuShowDelay")
ADS_KEY = ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled")
TELEMETRY_KEY = ("HKLM", r"SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry")
CDM = r"Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager"


class TweaksFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="safeoti_tweaks_")
        self.registry = {MENU_KEY: ("400", fps.REG_SZ), ADS_KEY: (1, fps.REG_DWORD)}
        self.denied = set()  # raízes ("HKLM") ou nomes de valores sem permissão de escrita

        def reg_read(root, path, name):
            return self.registry.get((root, path, name))

        def reg_write(root, path, name, value, kind):
            if root in self.denied or name in self.denied:
                raise PermissionError(5, "Acesso negado")
            self.registry[(root, path, name)] = (value, kind)

        def reg_delete(root, path, name):
            if root in self.denied or name in self.denied:
                raise PermissionError(5, "Acesso negado")
            self.registry.pop((root, path, name), None)

        for patcher in (
            mock.patch.dict(os.environ, {"APPDATA": self.tmp}),
            mock.patch.object(tweaks, "IS_WINDOWS", True),
            mock.patch.object(fps, "reg_read", reg_read),
            mock.patch.object(fps, "reg_write", reg_write),
            mock.patch.object(fps, "reg_delete", reg_delete),
            mock.patch.object(fps, "_broadcast_setting_change", lambda area: None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _all_ids(self):
        return [t.id for t in tweaks.all_tweaks()]

    def test_ids_are_unique_and_do_not_overlap_fps(self) -> None:
        ids = self._all_ids()
        self.assertEqual(len(ids), len(set(ids)))
        mine = {(s.root, s.path.lower(), s.name.lower()) for t in tweaks.all_tweaks() for s in t.settings}
        theirs = {(s.root, s.path.lower(), s.name.lower()) for t in fps.all_tweaks() for s in t.settings}
        self.assertFalse(mine & theirs)

    def test_full_cycle_restores_everything(self) -> None:
        before = dict(self.registry)
        report = tweaks.apply(self._all_ids(), admin_check=lambda: True)

        self.assertEqual(report.warnings, [])
        self.assertEqual(report.effect, tweaks.EFFECT_RESTART)
        self.assertEqual(len(report.changes), len(self._all_ids()))
        self.assertEqual(self.registry[MENU_KEY], ("0", fps.REG_SZ))
        self.assertEqual(self.registry[TELEMETRY_KEY], (0, fps.REG_DWORD))
        self.assertEqual(tweaks.applied_ids(), set(self._all_ids()))
        self.assertTrue(all(tweaks.status().values()))

        report = tweaks.revert()
        self.assertEqual(report.warnings, [])
        self.assertEqual(self.registry, before)
        self.assertEqual(tweaks.applied_ids(), set())
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "SafeOti", tweaks.STATE_FILE)))

    def test_each_tweak_is_reverted_on_its_own(self) -> None:
        tweaks.apply(["menu_delay", "advertising_id"], admin_check=lambda: True)
        report = tweaks.revert(["menu_delay"])

        self.assertEqual(len(report.changes), 1)
        self.assertEqual(report.effect, tweaks.EFFECT_SIGNOUT)
        self.assertEqual(self.registry[MENU_KEY], ("400", fps.REG_SZ))
        self.assertEqual(self.registry[ADS_KEY][0], 0)
        self.assertEqual(tweaks.applied_ids(), {"advertising_id"})

    def test_value_already_right_is_left_alone(self) -> None:
        self.registry[ADS_KEY] = (0, fps.REG_DWORD)
        report = tweaks.apply(["advertising_id"], admin_check=lambda: True)

        self.assertEqual(tweaks.applied_ids(), set())
        self.assertEqual(len(report.changes), 1)
        with self.assertRaises(tweaks.TweakError):
            tweaks.revert(["advertising_id"])
        self.assertEqual(self.registry[ADS_KEY][0], 0)

    def test_admin_tweaks_are_skipped_without_admin(self) -> None:
        report = tweaks.apply(["telemetry", "menu_delay"], admin_check=lambda: False)

        self.assertEqual(len(report.warnings), 1)
        self.assertNotIn(TELEMETRY_KEY, self.registry)
        self.assertEqual(tweaks.applied_ids(), {"menu_delay"})

    def test_applying_twice_keeps_the_original_value(self) -> None:
        tweaks.apply(["menu_delay"], admin_check=lambda: True)
        tweaks.apply(["menu_delay"], admin_check=lambda: True)
        tweaks.revert(["menu_delay"])
        self.assertEqual(self.registry[MENU_KEY], ("400", fps.REG_SZ))

    def test_failure_midway_undoes_the_partial_change(self) -> None:
        self.denied.add("SoftLandingEnabled")  # terceiro valor de "suggestions"
        report = tweaks.apply(["suggestions"], admin_check=lambda: True)

        self.assertEqual(len(report.warnings), 1)
        self.assertEqual(report.changes, [])
        self.assertNotIn(("HKCU", CDM, "SilentInstalledAppsEnabled"), self.registry)
        self.assertEqual(tweaks.applied_ids(), set())

    def test_failed_revert_stays_pending(self) -> None:
        tweaks.apply(["telemetry"], admin_check=lambda: True)
        self.denied.add("HKLM")
        report = tweaks.revert(["telemetry"])

        self.assertEqual(report.changes, [])
        self.assertEqual(len(report.warnings), 1)
        self.assertEqual(tweaks.applied_ids(), {"telemetry"})

        self.denied.clear()
        tweaks.revert(["telemetry"])
        self.assertNotIn(TELEMETRY_KEY, self.registry)
        self.assertEqual(tweaks.applied_ids(), set())

    def test_unknown_or_empty_selection_is_an_error(self) -> None:
        with self.assertRaises(tweaks.TweakError):
            tweaks.apply([], admin_check=lambda: True)
        with self.assertRaises(tweaks.TweakError):
            tweaks.apply(["nao_existe"], admin_check=lambda: True)
        with self.assertRaises(tweaks.TweakError):
            tweaks.revert()


if __name__ == "__main__":
    unittest.main()
