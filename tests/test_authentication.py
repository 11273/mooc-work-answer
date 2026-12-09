import html
import json
import re
from http.server import HTTPServer
import threading
import unittest
from unittest.mock import Mock, patch

import requests

import StartWork
from AIMoocMain.api import AIMoocApi
from ZYKMoocMain.api import ZYKMoocApi
from base.api_client import AuthenticationError, BaseAPIClient
from NewMoocMain.oauth_login import OAuthLoginHandler


def response(body, status=200):
    result = requests.Response()
    result.status_code = status
    result.url = "https://example.test/auth/passLogin"
    result._content = json.dumps(body).encode("utf-8")
    return result


class TokenExchangeTests(unittest.TestCase):
    def setUp(self):
        self.client = BaseAPIClient("https://example.test")

    def test_accepts_platform_response_shapes_and_string_success_code(self):
        for body in (
            {"code": 200, "data": {"access_token": "platform-token"}},
            {"code": "200", "data": {"access_token": "platform-token"}},
            {"access_token": "platform-token"},
        ):
            with self.subTest(body=body):
                self.client.session.request = Mock(return_value=response(body))
                self.assertEqual(self.client._get_access_token("sso-token"), "platform-token")
                self.assertEqual(self.client.session.request.call_args.kwargs["params"], {"token": "sso-token"})

    def test_issue_200_http_and_business_success_without_token_is_rejected(self):
        self.client.session.request = Mock(return_value=response({"code": 200, "msg": "", "data": {}}))
        with self.assertRaisesRegex(AuthenticationError, "浏览器登录状态可能已失效"):
            self.client._get_access_token("cached-sso-token")

    def test_non_string_or_empty_access_token_is_not_authenticated(self):
        for value in (None, "", "   ", False, 123, [], {"token": "unexpected"}):
            with self.subTest(value=value):
                self.client.session.request = Mock(return_value=response({"code": 200, "data": {"access_token": value}}))
                with self.assertRaises(AuthenticationError):
                    self.client._get_access_token("cached-sso-token")

    def test_empty_browser_information_is_rejected_before_network(self):
        self.client.session.request = Mock()
        for value in (None, "", "   ", True, 123, [], {}):
            with self.subTest(value=value), self.assertRaises(AuthenticationError):
                self.client._get_access_token(value)
        self.client.session.request.assert_not_called()

    def test_rejected_business_response_cannot_supply_a_success_token(self):
        for code in (401, "401", 403, "403", 500, True):
            with self.subTest(code=code):
                self.client.session.request = Mock(return_value=response({"code": code, "data": {"access_token": "unused"}}))
                with self.assertRaises(AuthenticationError) as caught:
                    self.client._get_access_token("sso-token")
                self.assertEqual(caught.exception.reauthenticate, code in (401, "401", 403, "403"))

    def test_http_authentication_failure_suggests_signing_in_again(self):
        for status in (401, 403):
            with self.subTest(status=status):
                self.client.session.request = Mock(return_value=response({}, status))
                with self.assertRaises(AuthenticationError) as caught:
                    self.client._get_access_token("sso-token")
                self.assertTrue(caught.exception.reauthenticate)

    def test_network_and_server_failure_do_not_claim_browser_expiration(self):
        for failure in (response({}, 502), requests.Timeout("PRIVATE_TOKEN")):
            with self.subTest(failure=type(failure).__name__):
                self.client.session.request = Mock(
                    side_effect=failure if isinstance(failure, Exception) else None,
                    return_value=failure,
                )
                with self.assertRaises(AuthenticationError) as caught:
                    self.client._get_access_token("sso-token")
                self.assertFalse(caught.exception.reauthenticate)
                self.assertIn("网络", str(caught.exception))

    def test_previous_http_status_does_not_misclassify_a_later_timeout(self):
        self.client.session.request = Mock(side_effect=[response({}, 401), requests.Timeout()])
        with self.assertRaises(AuthenticationError):
            self.client._get_access_token("first")
        with self.assertRaises(AuthenticationError) as caught:
            self.client._get_access_token("second")
        self.assertFalse(caught.exception.reauthenticate)
        self.assertIsNone(self.client.last_status_code)

    def test_unexpected_response_shape_never_counts_as_success(self):
        for body in ([], "unexpected", {"code": 200, "data": None}):
            with self.subTest(body=body):
                self.client.session.request = Mock(return_value=response(body))
                with self.assertRaises(AuthenticationError):
                    self.client._get_access_token("sso-token")

    def test_diagnostics_contain_no_browser_or_platform_tokens(self):
        self.client.session.request = Mock(return_value=response({
            "code": 401, "msg": "PRIVATE_SSO_TOKEN", "data": {"access_token": "PRIVATE_ACCESS_TOKEN"},
        }))
        with self.assertLogs("base.api_client", level="DEBUG") as logs:
            with self.assertRaises(AuthenticationError) as caught:
                self.client._get_access_token("PRIVATE_SSO_TOKEN")
        output = " ".join(logs.output) + str(caught.exception)
        self.assertNotIn("PRIVATE_SSO_TOKEN", output)
        self.assertNotIn("PRIVATE_ACCESS_TOKEN", output)
        self.assertIn("has_access_token=True", output)


class PlatformLoginTests(unittest.TestCase):
    platforms = (
        (AIMoocApi, {"id": "student", "userType": "1"}),
        (ZYKMoocApi, {"user": {"userId": "student"}}),
    )

    def test_stale_browser_token_stops_before_user_info_or_courses(self):
        for client_class, _ in self.platforms:
            with self.subTest(platform=client_class.__name__):
                with patch("requests.sessions.Session.request", return_value=response({"code": 200, "data": {}})) as request:
                    with self.assertRaises(AuthenticationError):
                        client_class(token="cached-sso-token")
                self.assertEqual(request.call_count, 1)
                self.assertTrue(request.call_args.args[1].endswith("/auth/passLogin"))

    def test_valid_user_info_confirms_login_on_both_platforms(self):
        for client_class, user in self.platforms:
            with self.subTest(platform=client_class.__name__):
                with patch("requests.sessions.Session.request", side_effect=[
                    response({"code": 200, "data": {"access_token": "platform-token"}}),
                    response({"code": 200, "data": user}),
                ]) as request:
                    api = client_class(token="sso-token")
                self.assertEqual(api.session.headers["Authorization"], "Bearer platform-token")
                self.assertEqual(request.call_count, 2)

    def test_missing_or_rejected_user_information_clears_authentication(self):
        for client_class, _ in self.platforms:
            for user_response in ({"code": 401, "msg": "登录失效"}, {"code": 200, "data": {}},
                                  {"code": 200, "data": {"user": {}}}):
                with self.subTest(platform=client_class.__name__, response=user_response):
                    api = client_class.__new__(client_class)
                    with patch("requests.sessions.Session.request", side_effect=[
                        response({"code": 200, "data": {"access_token": "platform-token"}}),
                        response(user_response),
                    ]) as request:
                        with self.assertLogs(client_class.__module__, level="INFO") as logs:
                            with self.assertRaises(AuthenticationError):
                                api.__init__(token="sso-token")
                    self.assertIsNone(api.access_token)
                    self.assertNotIn("Authorization", api.session.headers)
                    self.assertNotIn("用户登录成功", " ".join(logs.output))
                    self.assertEqual(request.call_count, 2)

    def test_rejected_relogin_clears_the_previous_session_and_identity(self):
        for client_class, user in self.platforms:
            with self.subTest(platform=client_class.__name__):
                with patch("requests.sessions.Session.request", side_effect=[
                    response({"code": 200, "data": {"access_token": "platform-token"}}),
                    response({"code": 200, "data": user}),
                    response({"code": 200, "data": {}}),
                ]):
                    api = client_class(token="sso-token")
                    with self.assertRaises(AuthenticationError):
                        api.login()
                self.assertIsNone(api.access_token)
                self.assertNotIn("Authorization", api.session.headers)
                self.assertFalse(api.user_id if isinstance(api, AIMoocApi) else api.student_id)

    def test_user_info_network_failure_does_not_claim_browser_expiration(self):
        for client_class, _ in self.platforms:
            with self.subTest(platform=client_class.__name__):
                with patch("requests.sessions.Session.request", side_effect=[
                    response({"code": 200, "data": {"access_token": "platform-token"}}),
                    requests.Timeout(),
                ]):
                    with self.assertRaises(AuthenticationError) as caught:
                        client_class(token="sso-token")
                self.assertFalse(caught.exception.reauthenticate)


class InteractiveLoginTests(unittest.TestCase):
    def test_browser_callback_is_not_announced_as_platform_login_success(self):
        with patch("NewMoocMain.oauth_login.oauth_login", return_value="PRIVATE_TOKEN"), \
                patch("builtins.input", return_value=""), patch.object(StartWork, "sleep"), \
                self.assertLogs("StartWork", level="INFO") as logs:
            self.assertEqual(StartWork.get_login_info(), ("", "", "PRIVATE_TOKEN"))
        output = " ".join(logs.output)
        self.assertIn("接下来验证平台登录状态", output)
        self.assertNotIn("OAuth登录成功", output)
        self.assertNotIn("PRIVATE_TOKEN", output)

    def test_retry_can_recover_with_a_fresh_browser_callback(self):
        expected = Mock()
        client_class = Mock(side_effect=[AuthenticationError("登录失效"), expected])
        with patch.object(StartWork, "get_login_info", side_effect=[("", "", "stale"), ("", "", "fresh")]) as login, \
                patch.object(StartWork.sys.stdin, "isatty", return_value=True), \
                patch.object(StartWork, "get_user_choice", return_value=True):
            client = StartWork.get_authenticated_client(client_class)
        self.assertEqual(login.call_count, 2)
        self.assertIs(client, expected)
        self.assertEqual(client_class.call_args.kwargs["token"], "fresh")

    def test_repeated_cached_token_is_explained_and_retries_are_bounded(self):
        client_class = Mock(side_effect=AuthenticationError("登录失效"))
        with patch.object(StartWork, "get_login_info", return_value=("", "", "PRIVATE_TOKEN")) as login, \
                patch.object(StartWork.sys.stdin, "isatty", return_value=True), \
                patch.object(StartWork, "get_user_choice", return_value=True) as retry, \
                self.assertLogs("StartWork", level="WARNING") as logs:
            with self.assertRaises(AuthenticationError):
                StartWork.get_authenticated_client(client_class)
        self.assertEqual(login.call_count, 3)
        self.assertEqual(retry.call_count, 2)
        self.assertIn("同一份无效登录信息", " ".join(logs.output))
        self.assertNotIn("PRIVATE_TOKEN", " ".join(logs.output))

    def test_noninteractive_failure_never_waits_for_retry_input(self):
        with patch.object(StartWork, "get_login_info", return_value=("", "", "stale")), \
                patch.object(StartWork.sys.stdin, "isatty", return_value=False), \
                patch.object(StartWork, "get_user_choice") as retry:
            with self.assertRaises(AuthenticationError):
                StartWork.get_authenticated_client(Mock(side_effect=AuthenticationError("登录失效")))
        retry.assert_not_called()

    def test_declining_retry_stops_authentication(self):
        client_class = Mock(side_effect=AuthenticationError("登录失效"))
        with patch.object(StartWork, "get_login_info", return_value=("", "", "stale")), \
                patch.object(StartWork.sys.stdin, "isatty", return_value=True), \
                patch.object(StartWork, "get_user_choice", return_value=False):
            with self.assertRaises(AuthenticationError):
                StartWork.get_authenticated_client(client_class)
        self.assertEqual(client_class.call_count, 1)

    def test_learning_and_export_never_start_after_rejected_login(self):
        for operation in (StartWork.handle_ai_mooc, StartWork.handle_study_time, StartWork.handle_export_questions, StartWork.handle_resource_library):
            with self.subTest(operation=operation.__name__):
                with patch.object(StartWork, "get_login_info", return_value=("", "", "stale")), \
                        patch.object(StartWork.sys.stdin, "isatty", return_value=False), \
                        patch("requests.sessions.Session.request", return_value=response({"code": 200, "data": {}})) as request, \
                        patch.object(StartWork, "get_skip_course_config") as skip, \
                        patch.object(StartWork, "get_export_course_status_choice") as export:
                    with self.assertRaises(AuthenticationError):
                        operation(0)
                self.assertEqual(request.call_count, 1)
                skip.assert_not_called()
                export.assert_not_called()

    def test_main_reports_authentication_failure_without_traceback_or_success(self):
        with patch.object(StartWork, "print_startup_info"), \
                patch.object(StartWork.time, "sleep"), \
                patch.object(StartWork, "get_work_mode_choice", return_value=1), \
                patch.object(StartWork, "get_version_choice", return_value=0), \
                patch.object(StartWork, "get_authenticated_client", side_effect=AuthenticationError("登录失效")), \
                patch.object(StartWork.sys.stdin, "isatty", return_value=False), \
                patch("builtins.input") as prompt, self.assertLogs("StartWork", level="INFO") as logs:
            self.assertEqual(StartWork.main(), 1)
        output = " ".join(logs.output)
        self.assertNotIn("Traceback", output)
        self.assertNotIn("正常结束", output)
        self.assertNotIn("✅ 程序运行完成", output)
        self.assertIn("已停止后续操作", output)
        prompt.assert_not_called()


class OAuthCallbackTests(unittest.TestCase):
    def test_callback_page_preserves_token_display_copy_and_original_presentation(self):
        oauth = OAuthLoginHandler()
        with HTTPServer(("127.0.0.1", 0), oauth.create_request_handler()) as server:
            worker = threading.Thread(target=server.handle_request, daemon=True)
            worker.start()
            with patch("NewMoocMain.oauth_login.threading.Timer"):
                result = requests.get(
                    f"http://127.0.0.1:{server.server_port}/login",
                    params={"token": "PRIVATE_TOKEN'<script>alert(1)</script>"}, timeout=3,
                )
            worker.join(timeout=3)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers["Cache-Control"], "no-store")
        token = "PRIVATE_TOKEN'<script>alert(1)</script>"
        self.assertIn("<title>登录成功 - MOOC助手</title>", result.text)
        self.assertIn('id="tokenValue"', result.text)
        self.assertIn(html.escape(token), result.text)
        self.assertEqual(result.text.count('onclick="copyToken()"'), 2)
        self.assertIn("复制Token", result.text)
        self.assertNotIn("history.replaceState", result.text)
        self.assertNotIn("<script>alert(1)</script>", result.text)
        copy_value = re.search(r'const token = (.+);', result.text).group(1)
        self.assertEqual(json.loads(copy_value), token)
        self.assertEqual(oauth.token, token)

    def test_manual_browser_fallback_keeps_callback_available(self):
        for result in (False, RuntimeError("browser not available")):
            with self.subTest(result=type(result).__name__):
                oauth = OAuthLoginHandler(port=39019)
                with patch("NewMoocMain.oauth_login.webbrowser.open", return_value=result,
                           side_effect=result if isinstance(result, Exception) else None), \
                        self.assertLogs("NewMoocMain.oauth_login", level="INFO") as logs:
                    self.assertTrue(oauth.open_login_page())
                self.assertIn("http://localhost:39019/login", " ".join(logs.output))
                self.assertIn("请手动打开上方链接", " ".join(logs.output))


if __name__ == "__main__":
    unittest.main()
