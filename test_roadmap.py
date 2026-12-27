"""Offline regression cases. Never send desktop input."""
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image
import actions
import agent
import gui
import uia
import updates
import voice


class RegressionTests(unittest.TestCase):
    def test_fresh_frame_and_private_mask(self):
        feeder = agent._FrameFeeder(256, .1)
        feeder._slot = Image.new("RGB", (8, 8)), (0, 0), 4
        self.assertIsNone(feeder.latest(after=5))
        feeder.latest(after=3)[0].putpixel((0, 0), (255, 255, 255))
        self.assertEqual(feeder.latest()[0].getpixel((0, 0)), (0, 0, 0))

    def test_visible_control_coordinates(self):
        controls = [dict(rect=r, enabled=True, text="Save", **{"class": "Button"})
                    for r in [(-800, 100, -700, 150), (100, 0, 300, 20)]]
        with patch.object(uia, "list_controls", return_value=controls):
            result = uia.describe(viewport=((-1000, 0), (1000, 500), (1000, 1000)))
        self.assertEqual(result, "- Save at (200, 200, 300, 300)")

    def test_label_preserved(self):
        client = Mock(model="qwen3-vl-2b", max_image_width=768)
        planner = Mock()
        def stream(*_):
            yield "click 50 100", 1
        client.stream_vision.side_effect = stream
        image = Image.new("RGB", (800, 400))
        result = list(agent._planned_stream(client, planner, "TASK: click the Voice tab",
                                            image, threading.Event()))
        self.assertEqual(result, [("click 50 100", 1)])
        planner.stream_vision.assert_not_called()
        self.assertIn('"Voice"', client.stream_vision.call_args.args[1])

    def test_failed_write_preserves_memory(self):
        with patch.object(actions, "_LEARNED", {"notes": "old"}), \
                patch.object(actions, "atomic_write_json", side_effect=OSError):
            self.assertFalse(actions.add_learned_alias("notes", "new"))
            self.assertFalse(actions.clear_learned_aliases())
            self.assertEqual(actions.learned_aliases(), {"notes": "old"})

    def test_clear_single_write(self):
        with patch.object(actions, "_LEARNED", {"test1": "a", "test2": "b"}), \
                patch.object(actions, "_APP_ALIASES", {}), \
                patch.object(actions, "atomic_write_json") as save:
            self.assertTrue(actions.clear_learned_aliases())
            save.assert_called_once()
            self.assertEqual(actions.learned_aliases(), {})

    def test_stop_drops_pending_guidance(self):
        app = gui.Launcher(None)
        app._agent_running = True
        app._utterances.put("queued")
        app._on_voice("second tab")
        app._on_voice("Cancel this task.")
        with patch.object(agent, "run_agent"):
            app._agent_main(Mock(voice_queue=app._voice_queue))
        self.assertTrue(app.stop_event.is_set())
        self.assertTrue(app._utterances.empty())

    def test_vad_short_command(self):
        import numpy as np
        gate = voice._SpeechGate()
        for amp in [1400]*25 + [0]*15:
            result = gate.push(np.full(320, amp, dtype=np.int16), False)
        self.assertTrue(result[1])

    def test_overflow_discard(self):
        listener = voice.ContinuousListener(Mock())
        overflow = threading.Event()
        overflow.set()
        with patch.object(voice, "_config", return_value={}), \
                patch.object(voice, "_transcribe_whisper", return_value="partial command"):
            listener._decode([], True, threading.Event(), overflow)
        listener._callback.assert_not_called()

    def test_resume_and_verify(self):
        data = dict(version="99.0.0", size=100, sha256="a"*64)
        with tempfile.TemporaryDirectory() as d, \
                patch.object(updates.tempfile, "mkdtemp", return_value=d), \
                patch("catalog.download_file", side_effect=[updates.requests.Timeout(), None]) as get, \
                patch("catalog.digest", return_value="wrong"):
            with self.assertRaisesRegex(ValueError, "checksum"):
                updates.fetch(data, Mock())
            self.assertEqual(get.call_count, 2)
            self.assertEqual(get.call_args_list[0], get.call_args_list[1])

    def test_planner_outage_and_reobserve(self):
        args = agent.make_args("select a document", headless=True)
        args.inference, args.model, args.planner_model = "http", "vision", "planner"
        args.fps, args.max_steps, args.action_delay, args.decision_model = 0, 3, 0, None
        planner = Mock()
        planner.stream_vision.side_effect = RuntimeError("offline")
        locator = Mock(model="vision")
        replies = iter(["press enter\ndone premature", "done verified"])
        def stream(*args):
            yield next(replies), 1
        locator.stream_vision.side_effect = stream
        overlay = Mock(stop_event=threading.Event())
        with patch.object(agent, "make_client", side_effect=[locator, planner]), \
                patch.object(agent, "resolve_model", return_value="vision"), \
                patch.object(agent, "_foreground_id", return_value=1), \
                patch.object(agent, "capture_screen", return_value=(Image.new("RGB", (100, 100)), (0,0))) as grab, \
                patch.object(actions, "execute_command", side_effect=["ok", "DONE: verified"]) as execute:
            agent._run_task(args, overlay, actions.Context(native=False))
        self.assertEqual(grab.call_count, 3)
        self.assertEqual([c.args[0].raw for c in execute.call_args_list],
                         ["press enter", "done verified"])

    def test_negative_or_unknown_verdict_is_not_success(self):
        for answer, count in [("no", 3), ("maybe", 1)]:
            with self.subTest(answer=answer):
                args = agent.make_args("verify a document", headless=True)
                args.inference, args.model, args.planner_model = "http", "vision", ""
                args.fps, args.max_steps, args.decision_model = 0, 5, "check"
                args.action_delay = 0
                checker, client = Mock(), Mock()
                checker.chat_vision.return_value = (answer, 1)

                def stream(*args):
                    yield "done complete", 1

                client.stream_vision.side_effect = stream
                overlay = Mock(stop_event=threading.Event())
                with patch.object(agent, "make_client", side_effect=[client, checker]), \
                        patch.object(agent, "resolve_model", return_value="vision"), \
                        patch.object(agent, "capture_screen", return_value=(Image.new("RGB", (64, 64)), (0,0))), \
                        patch.object(actions, "execute_command", return_value="DONE: complete"):
                    agent._run_task(args, overlay, actions.Context(native=False, dry_run=True))
                self.assertEqual(checker.chat_vision.call_count, count)
                self.assertTrue(overlay.post_status.call_args.args[0].startswith("FAIL:"))
                self.assertNotIn("severity='done'", str(overlay.post_status.call_args_list))

    def test_stop_during_open_verification(self):
        stop = threading.Event()
        stop.set()
        with patch.object(agent.wininput, "list_visible_windows", return_value=[]) as windows:
            self.assertFalse(agent._verify_window_appeared(set(), stop=stop))
            windows.assert_called_once()

    def test_private_worker_reuse(self):
        import gpu_worker
        source = Mock()
        with patch.object(gpu_worker, "_active", None), patch.object(gpu_worker, "Worker") as start:
            start.return_value.source = source
            start.return_value.proc.poll.return_value = None
            for _ in range(2):
                client = gpu_worker.Accelerated(source)
                self.assertIs(client._ensure_loaded(), start.return_value)
            start.assert_called_once()
            gpu_worker.shutdown()
            start.return_value.close.assert_called_once()

    def test_worker_failure_uses_cached_cpu(self):
        import gpu_worker
        source = Mock()
        with patch.object(gpu_worker, "_active", None), patch.object(gpu_worker, "_retry_at", {}), \
                patch.object(gpu_worker, "Worker", side_effect=OSError) as start:
            client = gpu_worker.Accelerated(source)
            for _ in range(2):
                self.assertIs(client._ensure_loaded(), source)
            start.assert_called_once()

    def test_known_app_uses_standard_executor(self):
        args = agent.make_args("open notepad", headless=True)
        args.instant_known_apps = True
        with patch.object(agent, "make_client") as load, \
                patch.object(actions, "execute_command", return_value="opened") as execute:
            agent._run_task(args, Mock(stop_event=threading.Event()), actions.Context(native=False))
            load.assert_not_called()
            execute.assert_called_once()
            self.assertEqual(execute.call_args.args[0].verb, "open")
