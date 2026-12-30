"""Exercise Tk in preview mode with temporary settings and no game input."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


@unittest.skipUnless(os.name == 'nt', 'Windows Tk interface')
class InterfaceTest(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from app import App

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.settings = self.folder / 'settings.json'
        self.settings.write_text(json.dumps({'opacity': 0, 'compact': 'false'}), encoding='utf-8')
        games = patch('overlay.find_games', return_value=[])
        games.start()
        self.addCleanup(games.stop)
        self.errors = []
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.app = App(self.root, register_hotkeys=False, load_library=False,
                       settings_path=self.settings)
        self.addCleanup(self.app.close)
        self.player = self.app.player
        self.overlay = self.app.overlay
        self.paths = [self.folder / (title + '.gs2') for title in ('练习 A', '练习 B', 'test')]
        for path in self.paths:
            path.write_text('!v/2\n!ti/test\n!di/480\n!tr/0s500000|0n60|480u60\n', encoding='utf-8')
        self.player.add_paths(self.paths)
        self.root.update()

    def tearDown(self):
        self.assertFalse(self.errors)

    def test_overlay_settings_and_layout(self):
        o = self.overlay
        self.assertEqual(o.opacity.get(), 90)
        self.assertFalse(o.compact.get())
        o.show()
        self.root.update()
        expanded = o.window.winfo_height()
        o.slider.set(62)
        o.size_button.invoke()
        self.root.update()
        self.assertAlmostEqual(o.window.attributes('-alpha'), .62, places=2)
        self.assertLess(o.window.winfo_height(), expanded)
        self.assertFalse(o.library.winfo_ismapped())
        self.player.song.set('很长的曲名' * 40)
        self.player.status.set('测试状态' * 15)
        self.root.update()
        for widget in (o.start_button, o.stop_button, o.next_button, o.slider):
            self.assertTrue(widget.winfo_viewable())
            self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),
                                 o.window.winfo_rootx()+o.window.winfo_width())
            self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),
                                 o.window.winfo_rooty()+o.window.winfo_height())
        self.app.save_preferences()
        saved = json.loads(self.settings.read_text(encoding='utf-8'))
        self.assertTrue(saved['compact'])
        self.assertEqual(saved['opacity'], 62)
        o.toggle_size()
        o.slider.set(100)
        o.restore(saved)
        self.root.update()
        self.assertFalse(o.library.winfo_ismapped())
        self.assertAlmostEqual(o.window.attributes('-alpha'), .62, places=2)
        o.focus_search()
        self.root.update()
        self.assertTrue(o.entry.winfo_viewable())

    def test_selection_filter_and_playlist(self):
        p, o = self.player, self.overlay
        p.list.selection_set('2')
        self.root.update()
        self.assertEqual(o.list.curselection(), (1,))
        with patch.object(p.audition, 'start') as play:
            o.listen()
            self.assertEqual(play.call_args.args[0].path, self.paths[1])
        o.search.set('练习')
        self.root.update()
        self.assertEqual(o.ids, ('1', '2'))
        self.assertEqual(p.playlist(), ['2'])
        p.continuous.set(True)
        self.assertEqual(p.playlist(), ['2', '1'])
        o.step(1)
        self.assertEqual(p.list.selection(), ('1',))
        o.step(-1)
        self.assertEqual(p.list.selection(), ('2',))
        o.list.selection_clear(0, 'end')
        o.list.selection_set(0)
        o.select()
        self.assertEqual(p.list.selection(), ('1',))
        o.search.set('missing')
        self.root.update()
        self.assertFalse(p.playlist())
        self.assertFalse(o.ids)
        with patch.object(p.audition, 'start') as play:
            o.listen()
            play.assert_not_called()
        o.search.set('TEST')
        self.root.update()
        self.assertEqual(o.ids, ('3',))
        p.clear()
        self.root.update()
        self.assertFalse(o.ids)
        self.assertFalse(p.paths)
        self.assertTrue(all(path.is_file() for path in self.paths))
        self.assertFalse(any(p.list.exists(str(n)) for n in (1, 2, 3)))

    def test_preview_input_guard_and_options(self):
        o, p = self.overlay, self.player
        with patch('overlay.activate_game') as activate:
            o.start()
            self.assertIn('预览模式', o.notice.get())
            activate.assert_not_called()
        o.mode_button.invoke()
        self.assertFalse(p.three_rows.get())
        p.set_active(True)
        o.step(1)
        self.assertEqual(p.list.selection(), ('1',))
        p.set_active(False)
        converter = self.app.converter
        converter.options_button.invoke()
        self.assertEqual(converter.detail_card.winfo_manager(), 'pack')
        converter.options_button.invoke()
        self.assertFalse(converter.detail_card.winfo_manager())

