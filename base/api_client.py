from urllib.parse import urlsplit

from MoocMain.log import Logger
from base.util import create_session, parse_response

logger = Logger(__name__).get_log()


class AuthenticationError(RuntimeError):
    """登录尚未通过平台验证，不能继续读取课程或保存进度。"""

    def __init__(self, message, *, reauthenticate=True):
        super().__init__(message)
        self.reauthenticate = reauthenticate


class BaseAPIClient:
    """通用 API 客户端；限制网络等待时间，日志不记录凭据和完整响应。"""

    def __init__(self, base_url):
        self.session = create_session()
        self.default_base_url = base_url
        self.access_token = None
        self.timeout = (10, 30)
        self.last_status_code = None

    def set_auth_token(self, token):
        self.access_token = token
        self.session.headers.update({"Authorization": f"Bearer {token}"})

    def _request(self, method, endpoint, base_url=None, origin_response=False, **kwargs):
        url = f"{base_url or self.default_base_url}{endpoint}"
        parts = urlsplit(url)
        log_url = f"{parts.scheme}://{parts.netloc}{parts.path}"
        self.last_status_code = None
        try:
            logger.debug("%s 请求: %s", method, log_url)
            response = self.session.request(method, url, timeout=self.timeout, **kwargs)
            self.last_status_code = response.status_code
            response.raise_for_status()
            logger.debug("%s 响应: HTTP %s", method, response.status_code)
            return response.json() if origin_response else parse_response(response)
        except Exception as error:
            # requests 异常字符串可能包含 token 查询参数，不能直接写入日志。
            status = getattr(getattr(error, "response", None), "status_code", None)
            logger.error("%s 请求失败: %s (%s%s)", method, log_url, type(error).__name__,
                         f", HTTP {status}" if status else "")
            return None

    def _get_access_token(self, token):
        """SSO 回调成功不代表平台登录有效；空令牌响应同样视为失败。"""
        if not isinstance(token, str) or not token.strip():
            raise AuthenticationError("未收到有效的浏览器登录信息，请重新登录。")
        response = self.get("/auth/passLogin", params={"token": token.strip()}, origin_response=True)
        status = getattr(self, "last_status_code", None)
        if response is None:
            if status in (401, 403):
                raise AuthenticationError("平台拒绝了浏览器登录信息，登录状态可能已失效，请退出官网账号后重新登录。")
            raise AuthenticationError("无法连接平台验证登录状态，或接口响应无法解析；请检查网络后重试。",
                                      reauthenticate=False)

        code = response.get("code") if isinstance(response, dict) else None
        # 只记录数字返回码和令牌是否存在，避免响应中的凭据进入日志。
        numeric_code = type(code) is int or isinstance(code, str) and code.isdecimal()
        safe_code = str(code) if numeric_code and len(str(code)) <= 6 else "未知"
        data = response.get("data", response) if isinstance(response, dict) else None
        access_token = data.get("access_token") if isinstance(data, dict) else None
        valid_token = isinstance(access_token, str) and bool(access_token.strip())
        logger.debug("平台登录验证: HTTP %s, code=%s, has_access_token=%s", status, safe_code, valid_token)
        if code is not None and (type(code) is bool or code not in (200, "200")):
            raise AuthenticationError(
                f"平台登录验证未通过（返回码 {safe_code}），请确认官网能够正常进入课程后重新登录。",
                reauthenticate=code in (401, "401", 403, "403"),
            )
        if not valid_token:
            raise AuthenticationError(
                "平台未返回有效的访问令牌，浏览器登录状态可能已失效。请在官网退出账号后重新登录，再回到程序重试。"
            )
        return access_token.strip()

    def get(self, endpoint, params=None, base_url=None, origin_response=False):
        return self._request("GET", endpoint, params=params, base_url=base_url, origin_response=origin_response)

    def post(self, endpoint, json=None, data=None, base_url=None, origin_response=False):
        return self._request("POST", endpoint, json=json, data=data, base_url=base_url,
                             origin_response=origin_response)

    def put(self, endpoint, json=None, data=None, base_url=None, origin_response=False):
        return self._request("PUT", endpoint, json=json, data=data, base_url=base_url,
                             origin_response=origin_response)

    def login(self):
        raise NotImplementedError("子类必须实现 login() 方法")
