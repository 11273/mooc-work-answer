import logging
import unittest
from unittest.mock import Mock, patch

from AIMoocMain.api import AIMoocApi
from AIMoocMain.main import AIMoocHandler
from AIMoocMain.study_time import format_seconds, summarize_study_time


class StudyTimeSummaryTests(unittest.TestCase):
    def test_issue_199_totals_show_completed_videos_with_little_recorded_time(self):
        rows = [{"sourceId": str(i), "cellName": "视频", "speed": 100,
                 "studyDurations": 3, "videoTime": 200} for i in range(105)]
        rows.append({"sourceId": "105", "cellName": "最后一个视频", "speed": "100",
                     "studyDurations": "31", "videoTime": "978"})
        result = summarize_study_time(rows)
        self.assertEqual(result["resources"], 106)
        self.assertEqual(result["completed"], 106)
        self.assertEqual(result["recorded_seconds"], 346)
        self.assertEqual(result["video_seconds"], 21978)
        self.assertAlmostEqual(result["video_recorded_ratio"], 346 / 21978)
        self.assertEqual(result["completed_short_videos"], 106)
        self.assertEqual(len(result["short_video_examples"]), 5)

    def test_judges_platform_values_independently_of_submitted_duration(self):
        result = summarize_study_time([{
            "cellName": "1.3.2 TRIZ理论", "speed": 100, "studyDurations": 5,
            "videoTime": 712, "studyDuration": 712,
        }])
        self.assertEqual(result["recorded_seconds"], 5)
        self.assertEqual(result["short_video_examples"][0]["video_seconds"], 712)

    def test_document_time_does_not_inflate_video_time_ratio(self):
        result = summarize_study_time([
            {"speed": 100, "studyDurations": 5, "videoTime": 100},
            {"speed": 100, "studyDurations": 200, "videoTime": 0},
        ])
        self.assertEqual(result["recorded_seconds"], 205)
        self.assertEqual(result["video_recorded_seconds"], 5)
        self.assertEqual(result["video_recorded_ratio"], 0.05)

    def test_missing_invalid_or_negative_time_is_unknown_not_zero(self):
        for value in (None, "", "invalid", -1, "NaN", "inf", True):
            with self.subTest(value=value):
                result = summarize_study_time([{"speed": 100, "videoTime": 100, "studyDurations": value}])
                self.assertIsNone(result["recorded_seconds"])
                self.assertIsNone(result["video_recorded_ratio"])
                self.assertEqual(result["unknown_recorded_durations"], 1)
                self.assertEqual(result["completed_short_videos"], 0)

    def test_real_zero_time_is_retained_and_reported(self):
        result = summarize_study_time([{"speed": 100, "studyDurations": "0", "videoTime": 100}])
        self.assertEqual(result["recorded_seconds"], 0)
        self.assertEqual(result["video_recorded_ratio"], 0)
        self.assertEqual(result["completed_short_videos"], 1)

    def test_partial_time_data_does_not_produce_a_full_course_ratio(self):
        result = summarize_study_time([
            {"studyDurations": 5, "videoTime": 100}, {"videoTime": 100},
        ])
        self.assertEqual(result["recorded_seconds"], 5)
        self.assertEqual(result["unknown_recorded_durations"], 1)
        self.assertIsNone(result["video_recorded_ratio"])

    def test_clock_format_and_repeated_study_time_are_not_capped(self):
        result = summarize_study_time([{"speed": "100.0", "studyDurations": "00:15:00", "videoTime": "00:11:52"}])
        self.assertEqual(result["recorded_seconds"], 900)
        self.assertEqual(result["video_seconds"], 712)
        self.assertEqual(result["completed_short_videos"], 0)
        self.assertEqual(format_seconds(346), "00:05:46（346 秒）")
        self.assertEqual(format_seconds(None), "未知")

    def test_empty_records_have_no_percentage_or_short_video_warning(self):
        result = summarize_study_time([])
        self.assertEqual(result["resources"], 0)
        self.assertEqual(result["recorded_seconds"], 0)
        self.assertIsNone(result["video_recorded_ratio"])

    def test_official_bim_row_and_missing_rows_match_page_values(self):
        result = summarize_study_time([
            {"cellName": "BIM", "videoTime": 111.64, "speed": 62, "studyDurations": 72, "studyTimes": 1},
            {"cellName": "未学习", "videoTime": 38.88, "speed": None, "studyDurations": None},
        ])
        self.assertEqual(result["recorded_seconds"], 72)
        self.assertAlmostEqual(result["video_seconds"], 150.52)
        self.assertEqual(result["unknown_recorded_durations"], 1)
        self.assertEqual(result["completed"], 0)
        self.assertEqual(format_seconds(72), "00:01:12（72 秒）")
        self.assertEqual(format_seconds(111.64), "00:01:51（111.64 秒）")

    def test_official_whole_second_rounding_does_not_create_a_false_shortage(self):
        result = summarize_study_time([
            {"speed": 100, "videoTime": 24.44, "studyDurations": 24},
            {"speed": 100, "videoTime": 111.64, "studyDurations": 112},
            {"speed": 100, "videoTime": 24.5, "studyDurations": 24},
        ])
        self.assertEqual(result["completed_short_videos"], 1)
        self.assertEqual(result["short_video_examples"][0]["video_seconds"], 24.5)


class StudyTimeApiTests(unittest.TestCase):
    def setUp(self):
        self.api = AIMoocApi.__new__(AIMoocApi)

    def test_read_only_endpoint_and_pagination_parameters(self):
        self.api.get = Mock(return_value={"code": 200, "rows": [], "total": 0})
        self.api.get_cell_study_list("info", "course", 2, 100)
        self.api.get.assert_called_once_with("/course/studyRecord/getCellStudyList", params={
            "courseInfoId": "info", "courseId": "course", "pageNum": 2, "pageSize": 100,
        }, origin_response=True)

    def test_single_resource_read_preserves_null_and_business_errors(self):
        for response in ({"code": 200, "data": None}, {"code": 401}, None):
            self.api.get = Mock(return_value=response)
            self.assertEqual(self.api.get_cell_study_info("info", "course", "video"), response)
            self.api.get.assert_called_once_with("/course/studyRecord/getCellStudyInfo", params={
                "courseInfoId": "info", "courseId": "course", "sourceId": "video",
            }, origin_response=True)

    def test_same_course_id_does_not_collapse_different_resources(self):
        self.api.get_cell_study_list = Mock(side_effect=[
            {"code": 200, "rows": [{"courseInfoId": "info", "sourceId": "a"}], "total": 2},
            {"code": 200, "rows": [{"courseInfoId": "info", "sourceId": "b"}], "total": 2},
        ])
        result = self.api.cell_study_list_all("info", "course")
        self.assertEqual([row["sourceId"] for row in result["rows"]], ["a", "b"])

    def test_resource_list_shapes_supported(self):
        rows = [{"sourceId": "a", "studyDurations": 5}]
        for response in (rows, {"code": 200, "data": rows}, {"code": 200, "data": {"rows": rows, "total": 1}}):
            with self.subTest(response=response):
                self.api.get_cell_study_list = Mock(return_value=response)
                self.assertEqual(self.api.cell_study_list_all("info", "course")["rows"], rows)

    def test_business_errors_and_missing_pages_do_not_become_zero_time(self):
        for responses in ([{"code": 401, "msg": "登录失效", "data": []}],
                          [{"rows": [{"sourceId": "a"}], "total": 2}, None]):
            with self.subTest(responses=responses):
                self.api.get_cell_study_list = Mock(side_effect=responses)
                with self.assertRaises(RuntimeError):
                    self.api.cell_study_list_all("info", "course")


class StudyTimeFlowTests(unittest.TestCase):
    def client(self):
        client = Mock()
        client.my_course_list_all.return_value = {"rows": [{
            "id": "info", "courseId": "course", "courseName": "测试课程", "studySpeed": 100,
        }], "total": 1}
        client.study_design_list.return_value = [{"id": "chapter"}]
        client.study_record_list.return_value = ["video"]
        client.get_cell_list.return_value = [{
            "id": "video", "courseInfoId": "info", "courseId": "course",
            "fileType": "video", "videoTime": 712, "name": "1.3.2 TRIZ理论",
        }]
        client.get_cell_study_info.return_value = {"code": 200, "data": {
            "speed": 100, "studyDuration": 5, "actualNum": 712, "lastNum": 712,
        }}
        client.cell_study_list_all.return_value = {"rows": [{
            "sourceId": "video", "cellName": "1.3.2 TRIZ理论", "speed": 100,
            "studyDurations": 5, "videoTime": 712,
        }]}
        return client

    def test_completed_courses_are_audited_and_show_supplement_plan_in_read_only_mode(self):
        client = self.client()
        with self.assertLogs("AIMoocMain.main", level=logging.INFO) as messages:
            handler = AIMoocHandler(client=client, dry_run=True)
        self.assertTrue(handler.success)
        client.study_record.assert_not_called()
        client.cell_study_list_all.assert_called_once_with("info", "course")
        output = "\n".join(messages.output)
        self.assertIn("5 秒", output)
        self.assertIn("712 秒", output)
        self.assertIn("0.70%", output)
        self.assertIn("学习时长少于视频时长", output)
        self.assertIn("剩余 00:11:47", output)
        client.get_cell_study_info.assert_called_once_with("info", "course", "video")

    def test_read_only_check_shows_times_and_never_saves_progress(self):
        client = self.client()
        client.study_record_list.return_value = []
        client.get_cell_list.return_value = [{
            "id": "video", "courseId": "course", "courseInfoId": "info", "fileType": "video", "videoTime": 712,
        }]
        handler = AIMoocHandler(client=client, dry_run=True)
        self.assertTrue(handler.success)
        self.assertEqual(handler.study_time_reports[0]["recorded_seconds"], 5)
        client.study_record.assert_not_called()

    def test_report_failure_keeps_time_unknown_and_is_not_reported_as_success(self):
        client = self.client()
        client.cell_study_list_all.side_effect = RuntimeError("学习时长接口不可用")
        with self.assertLogs("AIMoocMain.main", level=logging.ERROR) as messages:
            handler = AIMoocHandler(client=client, dry_run=True)
        self.assertFalse(handler.success)
        self.assertEqual(handler.stats["duration_report_errors"], 1)
        self.assertEqual(handler.study_time_reports, [])
        self.assertIn("平台学习时长未知", "\n".join(messages.output))
        client.study_record.assert_not_called()

    def test_document_save_response_is_reported_as_a_progress_request_only(self):
        client = self.client()
        client.study_record_list.return_value = []
        client.get_cell_list.return_value = [{
            "id": "doc", "courseId": "course", "courseInfoId": "info", "fileType": "pdf", "fileUrl": {"page_count": 16},
        }]
        client.study_record.return_value = {"code": 200, "msg": "操作完成"}
        with patch("AIMoocMain.main.time.sleep"), self.assertLogs("AIMoocMain.main", level=logging.INFO) as messages:
            handler = AIMoocHandler(client=client)
        self.assertTrue(handler.success)
        self.assertEqual(handler.stats["updated"], 1)
        self.assertIn("进度保存请求成功", "\n".join(messages.output))
        self.assertEqual(handler.study_time_reports[0]["recorded_seconds"], 5)
