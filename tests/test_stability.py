import ctypes
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from converter import write_score
from score import load_score
from runtime import SingleInstance, clamp_position, configure_logging, enable_high_dpi

SAMPLE = '!v/2\n!ti/test\n!di/480\n!tr/0s500000|0n60|480u60\n'


class OutputTest(unittest.TestCase):
    def test_concurrent_same_name_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            original = Path(folder)/'same.gs2'
            original.write_text('keep', encoding='utf-8')
            with ThreadPoolExecutor(max_workers=12) as pool:
                paths = list(pool.map(lambda _: write_score(folder, 'same', SAMPLE), range(32)))
            self.assertEqual(len(set(paths)), 32)
            self.assertEqual(original.read_text(encoding='utf-8'), 'keep')
            self.assertTrue(all(load_score(p).notes == 1 for p in paths))

    def test_exclusive_create_retries_a_racing_writer(self):
        with tempfile.TemporaryDirectory() as folder:
            original_open = Path.open
            collided = False
            def racing_open(path, *args, **kwargs):
                nonlocal collided
                if args and args[0] == 'x' and not collided:
                    collided = True
                    with original_open(path, 'w', encoding='utf-8') as stream:
                        stream.write('another process')
                return original_open(path, *args, **kwargs)
            with patch.object(Path, 'open', racing_open):
                result = write_score(folder, 'same', SAMPLE)
            self.assertEqual(result.name, 'same（2）.gs2')
            self.assertEqual((Path(folder)/'same.gs2').read_text(), 'another process')

    def test_invalid_score_creates_no_file(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError): write_score(folder, 'bad', '!bad')
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_other_io_failures_are_not_retried_as_collisions(self):
        with patch.object(Path, 'open', side_effect=PermissionError('denied')) as mocked:
            with self.assertRaises(PermissionError): write_score('.', 'name', SAMPLE)
            self.assertEqual(mocked.call_count, 1)

    def test_collision_retry_has_a_bound(self):
        with patch.object(Path, 'open', side_effect=FileExistsError):
            with self.assertRaisesRegex(ValueError, '同名曲谱过多'):
                write_score('.', 'name', SAMPLE, max_attempts=3)


class SettingsTest(unittest.TestCase):
    def test_stale_selection_still_saves_other_settings(self):
        from app import App
        app = App.__new__(App)
        with tempfile.TemporaryDirectory() as folder:
            app.settings_path = Path(folder)/'settings.json'
            app.loading_library = False
            app.preference_variables = lambda: dict(opacity=SimpleNamespace(get=lambda: 70),
                                                    compact=SimpleNamespace(get=lambda: True))
            app.switch_after = SimpleNamespace(get=lambda: True)
            app.player = SimpleNamespace(list=SimpleNamespace(selection=lambda: ('stale',)), paths={}, folders=set())
            app.overlay = SimpleNamespace(window=SimpleNamespace(winfo_x=lambda: 10, winfo_y=lambda: 20))
            app.save_preferences()
            saved = json.loads(app.settings_path.read_text(encoding='utf-8'))
            self.assertIsNone(saved['selected'])
            self.assertEqual(saved['overlay_position'], [10, 20])
            self.assertTrue(saved['switch_after'])


class StartupTest(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows named mutex')
    def test_mutex_blocks_another_process_and_is_released(self):
        name = 'Local\\YuanQinTest.'+uuid4().hex
        guard = SingleInstance(name)
        self.addCleanup(guard.close)
        self.assertTrue(guard.acquire())
        code = ('from runtime import SingleInstance; '
                f'g=SingleInstance({name!r}); print(g.acquire()); g.close()')
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), 'False')
        guard.close()
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), 'True')

    @unittest.skipUnless(os.name == 'nt', 'Windows APIs')
    def test_duplicate_focuses_existing_window_without_taking_lock(self):
        user = Mock()
        user.GetPropW.side_effect = lambda hwnd, name: hwnd == 123
        user.EnumWindows.side_effect = lambda callback, _: callback(123, 0)
        guard = SingleInstance('Local\\YuanQinTest.'+uuid4().hex)
        self.assertTrue(guard.acquire())
        self.addCleanup(guard.close)
        with patch('runtime.ctypes.WinDLL', return_value=user):
            self.assertTrue(guard.activate_existing(timeout=0))
        user.ShowWindow.assert_called_once_with(123, 9)
        user.SetForegroundWindow.assert_called_once_with(123)
        self.assertEqual(guard.kernel.WaitForSingleObject(guard.wake_event, 0), 0)
        self.assertEqual(guard.kernel.WaitForSingleObject(guard.wake_event, 0), 258)

    @unittest.skipUnless(os.name == 'nt', 'Windows DPI APIs')
    def test_dpi_v2_and_legacy_fallback(self):
        user = Mock()
        with patch('runtime.ctypes.WinDLL', return_value=user):
            user.SetProcessDpiAwarenessContext.return_value = True
            self.assertEqual(enable_high_dpi(), 'per-monitor-v2')
        class LegacyUser:
            SetProcessDPIAware = Mock(return_value=True)
        legacy = LegacyUser()
        with patch('runtime.ctypes.WinDLL', side_effect=[legacy, OSError('no shcore')]):
            self.assertEqual(enable_high_dpi(), 'system')

    def test_window_clamp_includes_bottom_and_negative_monitor(self):
        self.assertEqual(clamp_position(1800, 1000, 420, 680, (0, 0, 1920, 1040)), (1500, 360))
        self.assertEqual(clamp_position(-2000, -50, 420, 680, (-1920, 0, 0, 1040)), (-1920, 0))

    def test_log_uses_per_user_directory_and_falls_back(self):
        logger = logging.getLogger('yuanqin')
        previous, logger.handlers = logger.handlers[:], []
        self.addCleanup(lambda: setattr(logger, 'handlers', previous))
        with tempfile.TemporaryDirectory() as local, tempfile.TemporaryDirectory() as fallback:
            with patch.dict(os.environ, LOCALAPPDATA=local):
                path = configure_logging()
            self.assertEqual(path.parent, Path(local)/'YuanQinToolbox/logs')
            logger.info('durable log')
            for handler in logger.handlers: handler.close()
            logger.handlers.clear()
            self.assertIn('durable log', path.read_text(encoding='utf-8'))
            blocker = Path(local)/'blocker'
            blocker.write_text('not a directory')
            with patch.dict(os.environ, LOCALAPPDATA=str(blocker)), patch('runtime.tempfile.gettempdir', return_value=fallback):
                path = configure_logging()
            self.assertEqual(path.parent, Path(fallback)/'YuanQinToolbox/logs')
            for handler in logger.handlers: handler.close()
            logger.handlers.clear()
            self.assertIn('主日志目录不可写', path.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
