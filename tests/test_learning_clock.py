import logging
import math
import unittest
from unittest.mock import Mock, patch

from AIMoocMain.learning_clock import MediaStudySession, media_target_seconds
from AIMoocMain.main import AIMoocHandler
import StartWork


class FakeClock:
    """仅提供单调时钟；测试不等待真实时间。"""
    def __init__(self, interrupt_at=None):
        self.now = 1000.0
        self.started = self.now
        self.interrupt_at = interrupt_at
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        assert seconds >= 0
        self.sleeps.append(seconds)
        if self.interrupt_at is not None and self.now + seconds >= self.started + self.interrupt_at:
            self.now = self.started + self.interrupt_at
            self.interrupt_at = None
            raise KeyboardInterrupt
        self.now += seconds


class RecordingClient:
    def __init__(self, clock, duration=24.44, seconds=None, actual=0, position=0, completed=False):
        self.clock = clock
        self.duration = duration
        self.record = None if seconds is None else {
            "sourceId": "video", "studyDuration": seconds, "actualNum": actual,
            "lastNum": position, "speed": 100 if completed else int(actual / duration * 100),
        }
        self.sent = []
        self.get_cell_study_info = Mock(side_effect=self.read)
        self.study_record = Mock(side_effect=self.save)

    def read(self, *args):
        return {"code": 200, "data": dict(self.record) if self.record is not None else None}

    def save(self, course, info, parent, delta, source, actual, position, total):
        assert 1 <= delta <= 5 and isinstance(delta, int)
        self.sent.append({"at": self.clock.now - self.clock.started, "delta": delta,
                          "actual": actual, "position": position, "total": total, "parent": parent})
        seconds = (self.record or {}).get("studyDuration", 0) + delta
        self.record = {"sourceId": source, "studyDuration": seconds,
                       "actualNum": math.floor(actual), "lastNum": math.floor(position),
                       "speed": 100 if actual >= total else min(100, int(math.floor(actual) / max(1, math.floor(total)) * 100))}
        return {"code": 200, "msg": "操作成功"}


class MediaStudySessionTests(unittest.TestCase):
    node = {"id": "video", "courseId": "course", "courseInfoId": "info", "name": "测试视频", "fileType": "video"}

    def run_session(self, client, **kwargs):
        session = MediaStudySession(client, self.node, "chapter", client.duration,
                                    logging.getLogger("clock-test"), **kwargs)
        with patch("AIMoocMain.learning_clock.time", client.clock):
            session.run()
        return session

    def test_fresh_fractional_video_uses_official_cadence_and_confirms_record(self):
        clock = FakeClock()
        client = RecordingClient(clock)
        session = self.run_session(client)
        self.assertEqual([p["delta"] for p in client.sent], [5, 5, 5, 5, 4])
        self.assertAlmostEqual(session.elapsed, 24.44)
        self.assertEqual(session.state.seconds, 24)
        self.assertTrue(session.state.completed)
        self.assertAlmostEqual(client.sent[-1]["position"], 24.44)
        self.assertTrue(all(p["parent"] == "chapter" and p["total"] == 24.44 for p in client.sent))
        self.assertEqual(client.get_cell_study_info.call_count, len(client.sent) + 1)
        self.assertTrue(all(p["at"] + .5 >= sum(x["delta"] for x in client.sent[:i + 1])
                            for i, p in enumerate(client.sent)))

    def test_longer_fractional_total_is_not_rounded_in_payload(self):
        client = RecordingClient(FakeClock(), duration=111.64)
        session = self.run_session(client)
        self.assertEqual(session.target, 112)
        self.assertEqual(client.sent[-1]["total"], 111.64)
        self.assertEqual(client.sent[-1]["position"], 111.64)
        self.assertEqual(session.state.seconds, 112)
        self.assertGreaterEqual(session.elapsed, 112)

    def test_completed_but_short_media_is_supplemented_without_regressing_progress(self):
        client = RecordingClient(FakeClock(), duration=12.44, seconds=5, actual=12, position=12, completed=True)
        session = self.run_session(client, completed=True)
        self.assertEqual([p["delta"] for p in client.sent], [5, 2])
        self.assertTrue(all(p["actual"] == 12.44 and p["position"] == 12.44 for p in client.sent))
        self.assertEqual(session.state.seconds, 12)
        self.assertTrue(session.state.completed)

    def test_already_satisfied_media_never_waits_or_posts(self):
        client = RecordingClient(FakeClock(), seconds=24, actual=24, position=24, completed=True)
        self.run_session(client)
        client.study_record.assert_not_called()
        self.assertEqual(client.clock.sleeps, [])

    def test_custom_short_goal_keeps_partial_progress(self):
        client = RecordingClient(FakeClock())
        session = self.run_session(client, target_seconds=3)
        self.assertEqual(session.state.seconds, 3)
        self.assertFalse(session.state.completed)
        self.assertEqual(client.sent[-1]["position"], 3)
        self.assertEqual(session.elapsed, 3)

    def test_custom_goal_deducts_existing_time_and_rerun_is_idempotent(self):
        client = RecordingClient(FakeClock(), seconds=5, actual=5, position=5)
        session = self.run_session(client, target_seconds=8)
        self.assertEqual([p["delta"] for p in client.sent], [3])
        self.assertEqual(session.state.seconds, 8)
        client.study_record.reset_mock()
        session = self.run_session(client, target_seconds=8)
        client.study_record.assert_not_called()
        self.assertEqual(session.elapsed, 0)

    def test_custom_goal_longer_than_video_preserves_completed_progress(self):
        client = RecordingClient(FakeClock(), duration=2.44)
        session = self.run_session(client, target_seconds=8)
        self.assertEqual(session.state.seconds, 8)
        self.assertTrue(session.state.completed)
        self.assertEqual([p["delta"] for p in client.sent], [5, 3])
        self.assertTrue(all(p["actual"] == 2.44 for p in client.sent))

    def test_default_still_finishes_progress_if_duration_goal_was_already_met(self):
        client = RecordingClient(FakeClock(), duration=12.3, seconds=12, actual=3, position=3)
        session = self.run_session(client)
        self.assertTrue(session.state.completed)
        self.assertAlmostEqual(session.elapsed, 9.3)
        self.assertEqual(client.sent[-1]["position"], 12.3)

    def test_resume_preserves_furthest_progress_while_advancing_bookmark_at_real_speed(self):
        client = RecordingClient(FakeClock(), duration=12.3, seconds=5, actual=10, position=3)
        session = self.run_session(client)
        self.assertEqual(client.sent[0]["actual"], 10)
        self.assertAlmostEqual(client.sent[0]["position"], 8.001)
        self.assertTrue(session.state.completed)

    def test_interrupt_flushes_only_actual_elapsed_tail_and_rerun_resumes(self):
        clock = FakeClock(interrupt_at=7.2)
        client = RecordingClient(clock, duration=12.3)
        with self.assertRaises(KeyboardInterrupt):
            self.run_session(client)
        self.assertEqual([p["delta"] for p in client.sent], [5, 2])
        self.assertEqual(client.record["studyDuration"], 7)
        session = self.run_session(client)
        self.assertEqual(session.state.seconds, 12)
        self.assertTrue(session.state.completed)

    def test_interrupt_during_post_does_not_duplicate_an_uncertain_request(self):
        client = RecordingClient(FakeClock())
        def interrupted(*args):
            client.save(*args)
            raise KeyboardInterrupt
        client.study_record.side_effect = interrupted
        with self.assertRaises(KeyboardInterrupt):
            self.run_session(client)
        self.assertEqual(client.study_record.call_count, 1)
        self.assertEqual(client.record["studyDuration"], 5)

    def test_timeout_after_server_save_is_confirmed_without_resending(self):
        client = RecordingClient(FakeClock())
        def timed_out(*args):
            client.save(*args)
            raise TimeoutError
        client.study_record.side_effect = timed_out
        session = self.run_session(client, target_seconds=5)
        self.assertEqual(client.study_record.call_count, 1)
        self.assertEqual(session.state.seconds, 5)

    def test_success_envelope_without_saved_time_is_not_success_or_retried_post(self):
        client = RecordingClient(FakeClock())
        client.study_record.side_effect = None
        client.study_record.return_value = {"code": 200}
        with self.assertRaisesRegex(RuntimeError, "上报结果未确认"):
            self.run_session(client, target_seconds=5)
        self.assertEqual(client.study_record.call_count, 1)
        self.assertIsNone(client.record)

    def test_readback_failure_stops_after_one_post_without_assuming_zero(self):
        client = RecordingClient(FakeClock())
        client.get_cell_study_info.side_effect = [{"code": 200, "data": None}, None, None, None]
        with self.assertRaisesRegex(RuntimeError, "上报结果未确认"):
            self.run_session(client, target_seconds=10)
        self.assertEqual(client.study_record.call_count, 1)

    def test_eventually_consistent_readback_retries_reads_only(self):
        client = RecordingClient(FakeClock())
        reads = 0
        def delayed(*args):
            nonlocal reads
            reads += 1
            return {"code": 200, "data": None} if reads == 2 else client.read()
        client.get_cell_study_info.side_effect = delayed
        session = self.run_session(client, target_seconds=5)
        self.assertEqual(session.state.seconds, 5)
        self.assertEqual(client.study_record.call_count, 1)
        self.assertEqual(reads, 3)

    def test_slow_api_does_not_create_overlapping_or_accelerated_posts(self):
        client = RecordingClient(FakeClock())
        def slow(*args):
            result = client.save(*args)
            client.clock.now += 2
            return result
        client.study_record.side_effect = slow
        session = self.run_session(client, target_seconds=8)
        self.assertEqual(session.state.seconds, 8)
        self.assertGreaterEqual(client.sent[1]["at"] - client.sent[0]["at"], 3 - 1e-6)

    def test_no_zero_duration_flush_at_end_or_early_interrupt(self):
        for duration in (10, .2):
            with self.subTest(duration=duration):
                client = RecordingClient(FakeClock(), duration=duration)
                self.run_session(client)
                self.assertTrue(all(p["delta"] > 0 for p in client.sent))
        client = RecordingClient(FakeClock(interrupt_at=.2))
        with self.assertRaises(KeyboardInterrupt):
            self.run_session(client)
        client.study_record.assert_not_called()

    def test_unknown_or_wrong_resource_record_never_starts_timer(self):
        for response in (None, {"code": 401, "data": None}, {"code": 200},
                         {"code": 200, "data": {}}, {"code": 200, "data": {"studyDuration": -1}},
                         {"code": 200, "data": {"studyDuration": 5, "sourceId": "another"}}):
            with self.subTest(response=response):
                client = RecordingClient(FakeClock())
                client.get_cell_study_info.return_value = response
                client.get_cell_study_info.side_effect = None
                with self.assertRaises(RuntimeError):
                    self.run_session(client)
                client.study_record.assert_not_called()
                self.assertEqual(client.clock.sleeps, [])

    def test_completed_hint_with_no_record_is_unknown_not_a_fresh_resource(self):
        client = RecordingClient(FakeClock())
        with self.assertRaisesRegex(RuntimeError, "已完成课件缺少学习记录"):
            self.run_session(client, completed=True)

    def test_invalid_targets_are_rejected_before_any_network_call(self):
        for value in (0, -1, 1.5, "5", True):
            client = RecordingClient(FakeClock())
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.run_session(client, target_seconds=value)
            client.get_cell_study_info.assert_not_called()
        self.assertEqual(media_target_seconds(24.44), 24)
        self.assertEqual(media_target_seconds(24.5), 25)

    def handler(self, client, **kwargs):
        node = {**self.node, "videoTime": client.duration}
        client.my_course_list_all = Mock(return_value={"rows": [{"id": "info", "courseId": "course"}], "total": 1})
        client.study_design_list = Mock(return_value=[{"id": "chapter"}])
        client.study_record_list = Mock(return_value=["video"] if (client.record or {}).get("speed") == 100 else [])
        client.get_cell_list = Mock(return_value=[node])
        def rows(*args):
            return {"rows": [{"sourceId": "video", "videoTime": client.duration,
                              "speed": (client.record or {}).get("speed"),
                              "studyDurations": (client.record or {}).get("studyDuration")}]}
        client.cell_study_list_all = Mock(side_effect=rows)
        with patch("AIMoocMain.learning_clock.time", client.clock), patch("AIMoocMain.main.time", client.clock):
            return AIMoocHandler(client=client, **kwargs)

    def test_default_normal_mode_waits_for_media_length_and_keeps_progress_indentation(self):
        client = RecordingClient(FakeClock(), duration=65)
        with self.assertLogs("AIMoocMain.main", level=logging.INFO) as captured:
            handler = self.handler(client)
        self.assertTrue(handler.success)
        self.assertEqual(handler.learning_mode, "normal")
        self.assertGreaterEqual(client.clock.now-client.clock.started, 65)
        self.assertLess(client.clock.now-client.clock.started, 65.5)
        self.assertEqual(client.record["studyDuration"], 65)
        self.assertEqual(client.record["speed"], 100)
        progress = [record.getMessage() for record in captured.records if " | 剩余 " in record.getMessage()]
        self.assertEqual(len(progress), 3)  # 开始、30 秒、60 秒。
        self.assertTrue(all(message.startswith("    ⏱️ 已学 ") for message in progress))
        self.assertTrue(all(" / 00:01:05 | 剩余 " in message and " 秒）" not in message for message in progress))

    def test_fast_mode_completes_media_progress_with_only_actual_elapsed_time(self):
        for kind in ("video", "mp3"):
            with self.subTest(kind=kind), patch.dict(self.node, {"fileType": kind}), \
                    patch("AIMoocMain.main.random.uniform", return_value=1):
                client = RecordingClient(FakeClock(), duration=120)
                handler = self.handler(client, learning_mode="fast")
                self.assertTrue(handler.success)
                self.assertEqual(client.clock.now-client.clock.started, 1)
                self.assertEqual(client.record["speed"], 100)
                self.assertEqual(client.record["studyDuration"], 1)
                self.assertEqual([p["delta"] for p in client.sent], [1])
                self.assertEqual(client.sent[0]["total"], 120)

    def test_fast_mode_skips_completed_media_without_supplementing_time(self):
        client = RecordingClient(FakeClock(), duration=120, seconds=1, actual=120, position=120, completed=True)
        handler = self.handler(client, learning_mode="fast")
        self.assertTrue(handler.success)
        self.assertEqual(handler.stats["skipped"], 1)
        self.assertEqual(client.clock.sleeps, [])
        client.study_record.assert_not_called()

    def test_fast_mode_check_neither_waits_nor_writes(self):
        client = RecordingClient(FakeClock(), duration=120)
        handler = self.handler(client, learning_mode="fast", dry_run=True)
        self.assertTrue(handler.success)
        self.assertEqual(client.clock.sleeps, [])
        client.study_record.assert_not_called()

    def test_handler_supplements_completed_video_and_reports_actual_server_result(self):
        client = RecordingClient(FakeClock(), duration=12.44, seconds=5, actual=12, position=12, completed=True)
        handler = self.handler(client)
        self.assertTrue(handler.success)
        self.assertEqual(handler.stats["updated"], 1)
        self.assertEqual(handler.study_time_reports[0]["recorded_seconds"], 12)
        self.assertEqual(handler.study_time_reports[0]["completed_short_videos"], 0)

    def test_handler_check_reads_a_completed_short_video_without_waiting_or_posting(self):
        client = RecordingClient(FakeClock(), seconds=5, actual=24, position=24, completed=True)
        handler = self.handler(client, dry_run=True)
        self.assertTrue(handler.success)
        self.assertEqual(handler.stats["checked"], 1)
        self.assertEqual(client.clock.sleeps, [])
        client.study_record.assert_not_called()

    def test_audio_uses_the_same_real_time_session_instead_of_instant_completion(self):
        client = RecordingClient(FakeClock())
        with patch.dict(self.node, {"fileType": "mp3"}):
            handler = self.handler(client, target_seconds=3)
        self.assertTrue(handler.success)
        self.assertEqual(client.record["studyDuration"], 3)
        self.assertLess(client.sent[-1]["position"], client.duration)
        self.assertEqual(client.clock.now - client.clock.started, 3)


class StudyTimeChoiceTests(unittest.TestCase):
    def test_read_only_mode_does_not_prompt_for_timing_target(self):
        with patch.object(StartWork, "CHECK_ONLY", True), \
                patch.object(StartWork, "get_authenticated_client"), \
                patch.object(StartWork, "get_skip_course_config", return_value=""), \
                patch.object(StartWork, "get_learning_mode_choice") as mode, \
                patch("AIMoocMain.study_cli.StudyTimeCLI") as choice, \
                patch.object(StartWork, "AIMoocHandler") as handler:
            StartWork.handle_ai_mooc(0)
        choice.assert_not_called()
        mode.assert_not_called()
        self.assertTrue(handler.call_args.kwargs["dry_run"])
        self.assertIsNone(handler.call_args.kwargs.get("target_seconds"))

    def test_default_learning_retains_skip_configuration_and_original_handler(self):
        with patch.object(StartWork, "CHECK_ONLY", False), \
                patch.object(StartWork, "get_authenticated_client") as auth, \
                patch.object(StartWork, "get_skip_course_config", return_value="#跳过课程") as skip, \
                patch("builtins.input", return_value=""), \
                patch.object(StartWork, "AIMoocHandler") as handler, \
                patch("AIMoocMain.study_cli.StudyTimeCLI") as workflow:
            StartWork.handle_ai_mooc(0)
        skip.assert_called_once()
        handler.assert_called_once_with(jump_content="#跳过课程", dry_run=False, client=auth.return_value, learning_mode="normal")
        workflow.assert_not_called()

    def test_fast_mode_requires_explicit_choice_and_reaches_the_handler(self):
        with patch.object(StartWork, "CHECK_ONLY", False), \
                patch.object(StartWork, "get_authenticated_client") as auth, \
                patch.object(StartWork, "get_skip_course_config", return_value=""), \
                patch("builtins.input", return_value="2"), \
                patch.object(StartWork, "AIMoocHandler") as handler:
            StartWork.handle_ai_mooc(0)
        handler.assert_called_once_with(jump_content="", dry_run=False, client=auth.return_value, learning_mode="fast")

    def test_timing_flow_requires_the_separate_optional_entry(self):
        with patch.object(StartWork, "CHECK_ONLY", False), \
                patch.object(StartWork, "get_authenticated_client") as auth, \
                patch.object(StartWork, "get_skip_course_config") as skip, \
                patch.object(StartWork, "AIMoocHandler") as handler, \
                patch("AIMoocMain.study_cli.StudyTimeCLI") as workflow:
            StartWork.handle_study_time(0)
        workflow.assert_called_once_with(auth.return_value, StartWork.logger, dry_run=False)
        workflow.return_value.run.assert_called_once()
        skip.assert_not_called()
        handler.assert_not_called()

    def test_empty_function_choice_still_selects_original_learning(self):
        with patch("builtins.input", return_value=""), patch.object(StartWork, "sleep"):
            self.assertEqual(StartWork.get_work_mode_choice(), 1)

    def test_main_dispatches_choice_three_to_timing_instead_of_normal_learning(self):
        with patch.object(StartWork, "print_startup_info"), patch.object(StartWork.time, "sleep"), \
                patch.object(StartWork, "get_work_mode_choice", return_value=3), \
                patch.object(StartWork, "get_version_choice", return_value=0), \
                patch.object(StartWork, "handle_study_time") as timing, \
                patch.object(StartWork, "handle_ai_mooc") as normal, \
                patch.object(StartWork, "print_exit_message"):
            self.assertEqual(StartWork.main(), 0)
        timing.assert_called_once_with(0)
        normal.assert_not_called()

    def test_optional_timing_rejects_resource_library_before_login(self):
        with patch.object(StartWork, "get_authenticated_client") as auth:
            with self.assertRaisesRegex(ValueError, "仅支持"):
                StartWork.handle_study_time(1)
        auth.assert_not_called()
