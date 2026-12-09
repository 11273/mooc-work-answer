import json
import logging
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from AIMoocMain.learning_clock import MediaStudySession
from AIMoocMain.study_cli import StudyTimeCLI, parse_selection
from AIMoocMain.study_plan import (
    StudyOptions, TaskStore, account_key, build_plan, course_allocation, load_catalog, parse_time_input, refresh_plan, run_plan,
)
from test_learning_clock import FakeClock


class PlanPlatform:
    def __init__(self, clock=None):
        self.clock = clock or FakeClock()
        self.user_id = "account-1"
        self.course = {"id": "info", "courseId": "course", "courseName": "测试课程"}
        self.nodes, self.records, self.posts = {}, {}, []
        self.add("a", 10)
        self.add("b", 20)
        self.get_cell_study_info = Mock(side_effect=self.read)
        self.study_record = Mock(side_effect=self.save)

    def add(self, source, total, kind="video", seconds=None, actual=0, position=0, completed=False, metadata=None):
        self.nodes[source] = {"id": source, "name": f"课件{source}", "courseInfoId": "info", "courseId": "course",
                              "fileType": kind, "parentId": "section", "videoTime": total if kind == "video" else 0,
                              "fileUrl": metadata if metadata is not None else {"duration": total} if kind == "video" else {"page_count": total}}
        self.records[source] = None if seconds is None else {"studyDuration": seconds, "actualNum": actual,
            "lastNum": position, "totalNum": total, "speed": 100 if completed else int(actual / total * 100)}

    def my_course_list_all(self):
        return {"rows": [self.course], "total": 1}

    def study_design_list(self, *args):
        return [{"id": "chapter", "name": "章"}]

    def get_cell_list(self, *args):
        return [{"id": "section", "name": "节", "fileType": "文件夹", "children": [
            {**node, "studentStudyRecord": dict(self.records[source]) if self.records[source] is not None else None}
            for source, node in self.nodes.items()]}]

    def cell_study_list_all(self, *args):
        rows = []
        for source, node in self.nodes.items():
            record = self.records[source]
            rows.append({"sourceId": source, "cellName": node["name"], "videoTime": node["videoTime"],
                         "studyDurations": record["studyDuration"] if record is not None else None,
                         "speed": record["speed"] if record is not None else None,
                         "studyTimes": 1 if record is not None else None})
        return {"rows": rows, "total": len(rows)}

    def read(self, info, course, source):
        return {"code": 200, "data": dict(self.records[source]) if self.records[source] is not None else None}

    def save(self, course, info, parent, delta, source, actual, last, total):
        assert type(delta) is int and 1 <= delta <= 5
        self.posts.append({"at": self.clock.now, "source": source, "delta": delta, "actual": actual,
                           "last": last, "total": total, "parent": parent})
        self.records[source] = {"studyDuration": (self.records[source] or {}).get("studyDuration", 0) + delta,
            "actualNum": math.floor(actual), "lastNum": math.floor(last), "totalNum": math.floor(total),
            "speed": min(100, int(math.floor(actual) / max(1, math.floor(total)) * 100))}
        return {"code": 200}


class StudyPlanTests(unittest.TestCase):
    logger = logging.getLogger("plan-test")

    def setUp(self):
        self.platform = PlanPlatform()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.store = TaskStore(self.temporary.name)

    def plan(self, options, selected=None):
        catalog = load_catalog(self.platform, [self.platform.course], self.logger)
        return build_plan(self.platform.user_id, catalog, options, selected)

    def run_plan(self, plan):
        with patch("AIMoocMain.learning_clock.time", self.platform.clock):
            return run_plan(self.platform, plan, self.logger, self.store)

    def test_course_target_applies_once_to_total_not_to_every_video(self):
        plan = self.plan(StudyOptions("course", "target", 12))
        self.assertTrue(self.run_plan(plan))
        self.assertEqual(sum(r["studyDuration"] for r in self.platform.records.values()), 12)
        self.assertEqual(sum(p["delta"] for p in self.platform.posts), 12)
        self.assertEqual(plan.status, "complete")
        self.assertTrue(all(p["parent"] == "chapter" for p in self.platform.posts))

    def test_resource_target_applies_to_each_selected_video(self):
        plan = self.plan(StudyOptions("resource", "target", 6))
        self.run_plan(plan)
        self.assertEqual([r["studyDuration"] for r in self.platform.records.values()], [6, 6])
        self.assertLess(self.platform.records["b"]["speed"], 100)

    def test_only_selected_resource_is_written(self):
        plan = self.plan(StudyOptions("resource", "extra", 3), {("info", "b")})
        self.run_plan(plan)
        self.assertIsNone(self.platform.records["a"])
        self.assertEqual(self.platform.records["b"]["studyDuration"], 3)

    def test_extra_target_is_fixed_and_replaying_same_task_does_not_add_again(self):
        plan = self.plan(StudyOptions("course", "extra", 9))
        self.run_plan(plan)
        self.platform.posts.clear()
        restored = self.store.load(self.store.path(plan.id), account_key(self.platform.user_id))
        self.run_plan(restored)
        self.assertEqual(self.platform.posts, [])
        self.assertEqual(sum(r["studyDuration"] for r in self.platform.records.values()), 9)
        # 只有新建另一项加时任务才会再次增加 9 秒。
        new = self.plan(StudyOptions("course", "extra", 9))
        self.run_plan(new)
        self.assertEqual(sum(r["studyDuration"] for r in self.platform.records.values()), 18)

    def test_resource_extra_deducts_initial_values_and_does_not_recalculate_on_resume(self):
        self.platform.add("a", 10, seconds=7, actual=10, position=10, completed=True)
        plan = self.plan(StudyOptions("resource", "extra", 3), {("info", "a")})
        self.assertEqual(plan.courses[0].resources[0].target, 10)
        self.run_plan(plan)
        self.platform.posts.clear()
        self.run_plan(plan)
        self.assertEqual(self.platform.records["a"]["studyDuration"], 10)
        self.assertEqual(self.platform.posts, [])

    def test_interrupted_course_extra_resumes_remaining_budget(self):
        self.platform.clock.interrupt_at = 7.2
        plan = self.plan(StudyOptions("course", "extra", 12))
        with self.assertRaises(KeyboardInterrupt):
            self.run_plan(plan)
        saved = self.store.load(self.store.path(plan.id), plan.account)
        self.assertEqual(saved.status, "paused")
        self.assertEqual(saved.courses[0].target, 12)
        self.run_plan(saved)
        self.assertEqual(sum(r["studyDuration"] for r in self.platform.records.values() if r), 12)

    def test_align_multiplier_supplements_already_completed_resource(self):
        self.platform.add("a", 10, seconds=5, actual=10, position=10, completed=True)
        plan = self.plan(StudyOptions("resource", "align", multiplier=2), {("info", "a")})
        self.run_plan(plan)
        self.assertEqual(self.platform.records["a"]["studyDuration"], 20)
        self.assertEqual(self.platform.records["a"]["speed"], 100)

    def test_course_align_uses_sum_of_lengths_not_repeated_fixed_target(self):
        plan = self.plan(StudyOptions("course", "align"))
        self.assertEqual(plan.courses[0].target, 30)
        self.run_plan(plan)
        self.assertEqual(sum(r["studyDuration"] for r in self.platform.records.values()), 30)

    def test_course_align_fractional_lengths_rounds_the_sum(self):
        self.platform.add("a", 24.44)
        self.platform.add("b", 24.44)
        plan = self.plan(StudyOptions("course", "align"))
        self.assertEqual(plan.courses[0].target, 49)
        self.run_plan(plan)
        self.assertEqual(sum(r["studyDuration"] for r in self.platform.records.values()), 49)

    def test_all_metric_includes_document_time_but_media_metric_does_not(self):
        self.platform.add("doc", 16, "pptx", 20, 16, 7, True)
        media = self.plan(StudyOptions("course", "target", 10))
        all_files = self.plan(StudyOptions("course", "target", 20, "all"))
        self.assertEqual(media.courses[0].baseline, 0)
        self.assertEqual(all_files.courses[0].baseline, 20)
        self.run_plan(all_files)
        self.assertEqual(self.platform.posts, [])

    def test_document_extra_preserves_real_page_total_and_bookmark(self):
        self.platform.add("doc", 201, "pptx", 7, 201, 121, True, metadata={})
        plan = self.plan(StudyOptions("resource", "extra", 3, "all"), {("info", "doc")})
        self.run_plan(plan)
        post = self.platform.posts[-1]
        self.assertEqual((post["actual"], post["last"], post["total"]), (201, 121, 201))
        self.assertEqual(self.platform.records["doc"]["studyDuration"], 10)

    def test_fresh_document_time_does_not_invent_reading_progress(self):
        self.platform.add("doc", 16, "pptx")
        plan = self.plan(StudyOptions("resource", "target", 3, "all"), {("info", "doc")})
        self.run_plan(plan)
        self.assertEqual(self.platform.records["doc"]["speed"], 0)
        self.assertEqual(self.platform.posts[-1]["actual"], 0)

    def test_document_time_uses_latest_bookmark_if_official_reader_changed_it(self):
        self.platform.add("doc", 201, "pptx", 7, 201, 121, True)
        reads = 0
        def read(*args):
            nonlocal reads
            reads += 1
            if reads == 2:
                self.platform.records["doc"]["lastNum"] = 3
            return self.platform.read(*args)
        self.platform.get_cell_study_info.side_effect = read
        session = MediaStudySession(self.platform, self.platform.nodes["doc"], "chapter", 201, self.logger,
                                    target_seconds=10, advance_progress=False, finish_progress=False)
        with patch("AIMoocMain.learning_clock.time", self.platform.clock):
            session.run()
        self.assertEqual(self.platform.posts[-1]["last"], 3)
        self.assertEqual(self.platform.posts[-1]["actual"], 201)

    def test_document_without_page_count_is_not_given_a_guessed_total(self):
        self.platform.add("doc", 16, "pptx", metadata={})
        with self.assertRaisesRegex(ValueError, "缺少可用元数据"):
            self.plan(StudyOptions("resource", "extra", 3, "all"), {("info", "doc")})
        self.assertEqual(self.platform.posts, [])

    def test_unknown_record_is_not_converted_to_fresh_zero(self):
        self.platform.records["a"] = {"studyDuration": None, "speed": 100, "actualNum": 10, "lastNum": 10, "totalNum": 10}
        catalog = load_catalog(self.platform, [self.platform.course], self.logger)
        with self.assertRaisesRegex(ValueError, "未知学习时长"):
            build_plan(self.platform.user_id, catalog, StudyOptions("course", "extra", 5))
        self.assertEqual(self.platform.posts, [])

    def test_explicit_fresh_catalog_rows_need_no_individual_read(self):
        self.plan(StudyOptions("course", "target", 8))
        self.platform.get_cell_study_info.assert_not_called()

    def test_missing_fresh_markers_require_authoritative_read(self):
        original = self.platform.cell_study_list_all
        def missing(*args):
            response = original(*args)
            response["rows"][0].pop("studyTimes")
            return response
        self.platform.cell_study_list_all = missing
        self.plan(StudyOptions("course", "target", 8))
        self.platform.get_cell_study_info.assert_called_once_with("info", "course", "a")

    def test_catalog_falls_back_to_duration_in_platform_progress_rows(self):
        original = self.platform.cell_study_list_all
        self.platform.nodes["a"]["videoTime"] = 0
        self.platform.nodes["a"]["fileUrl"] = {}
        def with_duration(*args):
            response = original(*args)
            response["rows"][0]["videoTime"] = 10
            return response
        self.platform.cell_study_list_all = with_duration
        plan = self.plan(StudyOptions("course", "align"))
        self.assertEqual(plan.courses[0].target, 30)

    def test_course_budget_is_not_redistributed_away_by_earlier_zero_allocations(self):
        for index in range(12):
            self.platform.add(str(index), 10 + index)
        plan = self.plan(StudyOptions("course", "extra", 3))
        self.run_plan(plan)
        self.assertEqual(sum((r or {}).get("studyDuration", 0) for r in self.platform.records.values()), 3)

    def test_resume_of_align_preview_reads_latest_partial_bookmark(self):
        plan = self.plan(StudyOptions(), {("info", "a")})
        self.platform.add("a", 10, seconds=5, actual=5, position=5)
        refresh_plan(self.platform, plan)
        self.assertEqual(plan.courses[0].resources[0].remaining, 5)

    def test_revising_preview_does_not_keep_old_force_completion_flag(self):
        catalog = load_catalog(self.platform, [self.platform.course], self.logger)
        build_plan(self.platform.user_id, catalog, StudyOptions())
        plan = build_plan(self.platform.user_id, catalog, StudyOptions("resource", "target", 3))
        self.assertTrue(all(not r.finish_progress for r in plan.courses[0].resources))
        self.run_plan(plan)
        self.assertEqual([r["studyDuration"] for r in self.platform.records.values()], [3, 3])

    def test_late_server_progress_reduces_course_gap_before_execution(self):
        plan = self.plan(StudyOptions("course", "target", 12))
        self.platform.add("a", 10, seconds=8, actual=8, position=8)
        self.run_plan(plan)
        self.assertEqual(sum(p["delta"] for p in self.platform.posts), 4)
        self.assertEqual(sum(r["studyDuration"] for r in self.platform.records.values()), 12)

    def test_insufficient_or_failed_readback_never_marks_task_complete(self):
        plan = self.plan(StudyOptions("course", "extra", 5))
        self.platform.study_record.side_effect = None
        self.platform.study_record.return_value = {"code": 200}
        with self.assertRaisesRegex(RuntimeError, "上报结果未确认"):
            self.run_plan(plan)
        self.assertEqual(self.store.load(self.store.path(plan.id), plan.account).status, "failed")

    def test_account_guard_prevents_reading_or_writing_another_accounts_task(self):
        plan = self.plan(StudyOptions("course", "extra", 5))
        path = self.store.save(plan)
        with self.assertRaises(ValueError):
            self.store.load(path, account_key("another-account"))
        self.platform.user_id = "another-account"
        with self.assertRaises(ValueError):
            self.run_plan(plan)
        self.assertEqual(self.platform.posts, [])

    def test_task_lock_prevents_parallel_duplicate_execution_and_releases_normally(self):
        plan = self.plan(StudyOptions("course", "extra", 5))
        with self.store.lock(plan):
            with self.assertRaisesRegex(RuntimeError, "另一个程序"):
                self.run_plan(plan)
        self.run_plan(plan)
        self.assertEqual(sum(p["delta"] for p in self.platform.posts), 5)

    def test_saved_task_contains_identifiers_and_targets_but_no_credentials_or_urls(self):
        plan = self.plan(StudyOptions("course", "extra", 5))
        plan.courses[0].resources[0].node.update({"token": "secret", "fileUrl": "https://private.test/signed"})
        path = self.store.save(plan)
        text = path.read_text()
        self.assertNotIn("secret", text)
        self.assertNotIn("private.test", text)
        self.assertNotIn("fileUrl", text)
        self.assertEqual(self.store.load(path, plan.account).courses[0].target, 5)

    def test_pending_tasks_exclude_completed_and_wrong_accounts(self):
        plan = self.plan(StudyOptions("course", "extra", 5))
        self.store.save(plan)
        self.assertEqual(len(self.store.pending(plan.account)), 1)
        self.assertEqual(self.store.pending(account_key("other")), [])
        self.run_plan(plan)
        self.assertEqual(self.store.pending(plan.account), [])

    def test_apportion_priority_and_exact_sum(self):
        self.platform.add("a", 10, seconds=9, actual=10, position=10, completed=True)
        self.platform.add("b", 20, seconds=0)
        resources = self.plan(StudyOptions("course", "extra", 5)).courses[0].resources
        self.assertEqual(course_allocation(resources, 5), [0, 5])
        self.assertEqual(sum(course_allocation(resources, 113)), 113)


class StudyCLIInputTests(unittest.TestCase):
    def test_units_are_explicit_and_bare_seconds_remain_compatible(self):
        for text, expected in (("500", 500), ("500秒", 500), ("30分钟", 1800), ("1h30m", 5400),
                               ("0.5小时", 1800), ("00:08:20", 500), ("0.5m", 30)):
            with self.subTest(text=text):
                self.assertEqual(parse_time_input(text), expected)

    def test_invalid_time_inputs_are_rejected(self):
        for text in ("", "0", "-3", "NaN", "inf", "1.5s", "1h1h", "01:60:00", "2:30", "1x"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_time_input(text)

    def test_selection_is_strict_and_supports_ranges_and_chinese_commas(self):
        self.assertEqual(parse_selection("3,1-2,3", 4), [2, 0, 1])
        self.assertEqual(parse_selection("1，3", 4), [0, 2])
        self.assertEqual(parse_selection("", 3), [0, 1, 2])
        for text in ("0", "1,99", "x", "1-99"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_selection(text, 4)

    def test_only_view_preview_does_not_wait_post_or_save_task(self):
        platform = PlanPlatform()
        with tempfile.TemporaryDirectory() as folder:
            answers = iter(["", "2", "2", "30秒", "1", "2"])
            cli = StudyTimeCLI(platform, Mock(), store=TaskStore(folder), input_fn=lambda _: next(answers))
            self.assertTrue(cli.run())
            self.assertEqual(list(Path(folder).glob("*.json")), [])
        self.assertEqual(platform.posts, [])
        self.assertEqual(platform.clock.sleeps, [])

    def test_check_mode_previews_without_offering_an_execution_action(self):
        platform = PlanPlatform()
        with tempfile.TemporaryDirectory() as folder:
            answers = iter(["", "2", "3", "30秒", "1"])
            cli = StudyTimeCLI(platform, Mock(), store=TaskStore(folder), input_fn=lambda _: next(answers), dry_run=True)
            self.assertTrue(cli.run())
            self.assertEqual(list(Path(folder).glob("*.json")), [])
        self.assertEqual(platform.posts, [])
        self.assertEqual(platform.clock.sleeps, [])

    def test_scope_and_extra_mode_are_separate_and_human_units_are_parsed(self):
        answers = iter(["2", "3", "2分钟", "2"])
        cli = StudyTimeCLI(PlanPlatform(), Mock(), input_fn=lambda _: next(answers))
        options = cli.options()
        self.assertEqual((options.scope, options.mode, options.seconds, options.metric), ("course", "extra", 120, "all"))

    def test_show_all_details_then_exit_remains_read_only(self):
        platform = PlanPlatform()
        with tempfile.TemporaryDirectory() as folder:
            logger = Mock()
            plan = build_plan(platform.user_id, load_catalog(platform, [platform.course], logger),
                              StudyOptions("course", "extra", 5))
            answers = iter(["4", "2"])
            cli = StudyTimeCLI(platform, logger, store=TaskStore(folder), input_fn=lambda _: next(answers))
            self.assertTrue(cli.start_or_view(plan))
            self.assertEqual(list(Path(folder).glob("*.json")), [])
        self.assertEqual(platform.posts, [])
        self.assertEqual(platform.clock.sleeps, [])

    def test_can_choose_an_older_unfinished_task_without_creating_new_extra_budget(self):
        platform = PlanPlatform()
        logger = Mock()
        with tempfile.TemporaryDirectory() as folder:
            store = TaskStore(folder)
            catalog = load_catalog(platform, [platform.course], logger)
            for seconds in (3, 5):
                store.save(build_plan(platform.user_id, catalog, StudyOptions("course", "extra", seconds)))
            expected = store.pending(account_key(platform.user_id))[1].id
            cli = StudyTimeCLI(platform, logger, store=store, input_fn=lambda _: "2")
            with patch.object(cli, "start_or_view", return_value=True) as preview:
                self.assertTrue(cli.run())
            self.assertEqual(preview.call_args.args[0].id, expected)
        self.assertEqual(platform.posts, [])

    def test_extra_baseline_is_refreshed_after_user_finishes_configuration(self):
        platform = PlanPlatform()
        answers = iter(["", "2", "3", "5秒", "1"])
        def answer(_):
            value = next(answers)
            if value == "5秒":
                platform.add("a", 10, seconds=7, actual=7, position=7)
            return value
        with tempfile.TemporaryDirectory() as folder:
            cli = StudyTimeCLI(platform, Mock(), store=TaskStore(folder), input_fn=answer)
            with patch.object(cli, "start_or_view", return_value=True) as preview:
                self.assertTrue(cli.run())
            self.assertEqual(preview.call_args.args[0].courses[0].target, 12)
        self.assertEqual(platform.posts, [])
