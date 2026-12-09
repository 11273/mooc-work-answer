import base64
import json
import textwrap
from typing import Dict, Any, Optional, List

from MoocMain.log import Logger
from base.api_client import AuthenticationError, BaseAPIClient
from base.pagination import collect_rows

logging = Logger(__name__).get_log()

# API 基础 URL
BASE_URL = "https://ai.icve.com.cn/prod-api"
SSO_URL = "https://sso.icve.com.cn/prod-api"
UPLOAD_BASE_URL = "https://urc.icve.com.cn/stage-api"


def _parse_jwt_user_id(token: Optional[str]) -> Optional[str]:
    """从 JWT payload 里取 user_id（与 ICVE_Toolkit 一致）"""
    if not token or token.count(".") < 2:
        return None
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload).decode("utf-8"))
        uid = data.get("user_id") or data.get("userId") or data.get("id")
        return str(uid) if uid not in (None, "") else None
    except Exception:
        return None


class AIMoocApi(BaseAPIClient):
    def __init__(self, token: str = None, username: str = None, password: str = None):
        super().__init__(BASE_URL)

        self.token = token  # 如果提供了token，就使用OAuth登录
        self.access_token = None
        self.username = username
        self.password = password
        self.user_info: Dict[str, Any] = {}
        self.user_id: Optional[str] = None
        self.login()

    def login(self) -> None:
        """登录逻辑"""
        self.access_token = None
        self.user_info = {}
        self.user_id = None
        self.session.headers.pop("Authorization", None)
        # 如果没有提供token，使用用户名密码登录
        if not self.token:
            logging.info("🔐 使用用户名密码登录...")
            self.token = self._get_sso_token()
            if not self.token:
                raise AuthenticationError("未获取到统一登录信息，请重新登录。")
        else:
            logging.info("🔐 使用OAuth登录获取的token...")

        self.access_token = self._get_access_token(self.token)
        self.set_auth_token(self.access_token)
        if not self.get_info():
            self.access_token = None
            self.session.headers.pop("Authorization", None)
            raise AuthenticationError("平台未能确认账号登录状态，请检查网络或在官网重新登录后重试。",
                                      reauthenticate=self.last_status_code in (200, 401, 403))

    def _get_sso_token(self) -> Optional[str]:
        """第一步：调用 SSO 登录，获取 token"""
        login_url = "/data/userLogin"
        payload = {
            "type": 1,
            "userName": self.username,
            "password": self.password,
            "webPageSource": 1,
        }

        result = self.post(login_url, json=payload, base_url=SSO_URL)
        if not result:
            return None

        token = result
        return token

    def get_info(self) -> bool:
        """获取用户信息"""
        endpoint = "/system/baseUser/info"
        user = self.get(endpoint)
        if not isinstance(user, dict) or not (user.get("id") or user.get("userId")):
            logging.error("❌ 获取用户信息失败，请重新登录")
            return False
        self.user_info = user if isinstance(user, dict) else {}
        self.user_id = _parse_jwt_user_id(self.access_token) or str(
            self.user_info.get("id") or self.user_info.get("userId") or ""
        ) or None

        # 性别显示转换
        sex_display = {1: "男", 2: "女", 0: "未知"}.get(user.get("sex", 0), "未知")

        # 用户类型显示转换
        user_type_display = "学生" if user.get("userType") == "1" else "其他"

        # 管理员状态
        is_admin = user.get("isAdmin", 0) == 1

        # 记录日志
        logging.info(
            textwrap.dedent(
                f"""
            ┏━━━━━━━━━━━━━━━━ ✅ 用户登录成功 ━━━━━━━━━━━━━━━┓
            ┃ 📌 用户 ID    : {user.get('id', '未知')}
            ┃ 👤 用户名    : {user.get('userName', '未知')}（{user.get('displayName', '未知')}）
            ┃ 📧 邮箱      : {user.get('email', '未知') if user.get('email') else '未填写'}
            ┃ 📱 手机号    : {user.get('phoneNumber', '未知')}
            ┃ 🧑 性别      : {sex_display}
            ┃ 🏫 学校      : {user.get('schoolName', '未知')}
            ┃ 🎓 学号/工号 : {user.get('userNum', '未知')}
            ┃ 🔹 用户类型  : {user_type_display}
            ┃ 🔸 管理员    : {"是" if is_admin else "否"}
            ┃ 📅 创建时间  : {user.get('createTime', '未知')}
            ┃ 🔄 更新时间  : {user.get('updateTime', '未知')}
            ┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛
            """
            )
        )
        return True

    def my_course_list(
        self, page_num: int = 1, page_size: int = 6, query_type: int = 1, flag: int = 1
    ) -> Dict[str, Any]:
        """获取我的课程列表"""
        endpoint = "/course/courseInfo/myCourse"
        params = {
            # 分页
            "pageNum": page_num,
            # 分页大小
            "pageSize": page_size,
            # 1 AI优课 2 常规MOOC 不传则全部
            # "courseType": query_type,
            # 1 进行中 2 即将开始 3 已结束
            "queryStatus": flag,
            # 查询类型
            "queryType": query_type
        }
        return self.get(endpoint, params=params)

    def study_design_list(
        self, course_info_id: str, course_id: str
    ) -> List[Dict[str, Any]]:
        """获取课程详细列表"""
        endpoint = "/course/courseDesign/getStudentDesignList"
        params = {"courseInfoId": course_info_id, "courseId": course_id}
        return self.get(endpoint, params=params)

    def my_course_list_all(self, flag: int = 1) -> Dict[str, Any]:
        """学习管理默认仅获取进行中课程，逐页读取避免课程较多时截断。"""
        rows = collect_rows(lambda page, size: self.my_course_list(page_num=page, page_size=size, flag=flag))
        return {"rows": rows, "total": len(rows)}

    def exam_list_all(self, course_info_id: str, course_id: str, category_id: int) -> Dict[str, Any]:
        rows = collect_rows(lambda page, size: self.get_exam_list_by_student(
            course_info_id, course_id, category_id, page_num=page, page_size=size
        ))
        return {"rows": rows, "total": len(rows)}

    def study_record_list(
        self, course_info_id: str, course_id: str
    ) -> List[Dict[str, Any]]:
        """获取课程已完成的学习记录"""
        endpoint = "/course/studyRecord/completed/courseware"
        params = {"courseInfoId": course_info_id, "courseId": course_id}
        return self.get(endpoint, params=params)

    def get_cell_list(
        self, course_info_id: str, course_id: str, parent_id: str
    ) -> List[Dict[str, Any]]:
        """获取课程结构"""
        endpoint = "/course/courseDesign/getCellList"
        params = {
            "courseInfoId": course_info_id,
            "courseId": course_id,
            "parentId": parent_id,
        }
        return self.get(endpoint, params=params)

    def get_cell_study_info(self, course_info_id: str, course_id: str, source_id: str) -> Any:
        """读取单个课件的累计时长和播放位置；保留 data=null 与接口失败的区别。"""
        return self.get("/course/studyRecord/getCellStudyInfo", params={
            "courseInfoId": course_info_id, "courseId": course_id, "sourceId": source_id,
        }, origin_response=True)

    def get_cell_study_list(
        self, course_info_id: str, course_id: str, page_num: int = 1, page_size: int = 100
    ) -> Any:
        """读取平台记录的课件学习时长；与已完成课件 ID 列表分开核对。"""
        return self.get("/course/studyRecord/getCellStudyList", params={
            "courseInfoId": course_info_id, "courseId": course_id,
            "pageNum": page_num, "pageSize": page_size,
        }, origin_response=True)

    def cell_study_list_all(self, course_info_id: str, course_id: str) -> Dict[str, Any]:
        def fetch_page(page, size):
            response = self.get_cell_study_list(course_info_id, course_id, page, size)
            # 兼容未分页的数组响应；分页字典保留 total，交由 collect_rows 校验完整性。
            if isinstance(response, list):
                return {"rows": response, "total": len(response)}
            if isinstance(response, dict) and isinstance(response.get("data"), list):
                return {"code": response.get("code"), "rows": response["data"],
                        "total": response.get("total", len(response["data"]))}
            return response

        rows = collect_rows(fetch_page, row_key=lambda item: (
            item.get("sourceId") or item.get("coursewareId") or item.get("cellId") or item.get("id")
        ))
        return {"rows": rows, "total": len(rows)}

    def course_content(self, source_id: str) -> Dict[str, Any]:
        """获取单个课程详细信息"""
        endpoint = f"/teacher/courseContent/{source_id}"
        return self.get(endpoint)

    def study_record(
        self,
        course_id: str,
        course_info_id: str,
        parent_id: str,
        study_time: int,
        source_id: str,
        actual_num: float,
        last_num: float,
        total_num: float,
    ) -> Dict[str, Any]:
        """保存学习记录"""
        endpoint = "/course/studyRecord"
        params = {
            "courseId": course_id,
            "courseInfoId": course_info_id,
            "parentId": parent_id,
            "sourceId": source_id,
            "actualNum": actual_num,
            "lastNum": last_num,
            "totalNum": total_num,
            "studyDuration": study_time,
        }

        return self.post(endpoint, json=params, origin_response=True)

    def get_exam_list_by_student(
        self, course_info_id: str, course_id: str, category_id: int, page_num: int = 1, page_size: int = 999
    ) -> Any:
        """获取学生的作业/测验/考试列表

        categoryId: 1/2/3（具体含义以接口返回的名称字段为准）
        """
        endpoint = "/course/exam/record/getExamListByStudent"
        params = {
            "pageNum": page_num,
            "pageSize": page_size,
            "courseInfoId": course_info_id,
            "courseId": course_id,
            "categoryId": category_id,
        }
        return self.get(endpoint, params=params, origin_response=True)

    def get_exam_paper(self, exam_id: str, group_id: str = "0") -> Any:
        """获取试卷题目（作业/测验/考试共用）"""
        endpoint = "/course/exam/paper"
        params = {"id": exam_id, "groupId": group_id}
        return self.get(endpoint, params=params, origin_response=True)

    def get_exam_student_records(
        self, exam_id: str, student_id: Optional[str] = None
    ) -> Any:
        """获取某学生在某试卷下的作答记录列表（含已交卷 taskId）

        GET /course/exam/record/getStudentRecordByExamId
        paper.taskExamRecord 可能是未提交草稿；已交卷记录要走这里。
        """
        endpoint = "/course/exam/record/getStudentRecordByExamId"
        params = {
            "examId": exam_id,
            "studentId": student_id or self.user_id or "",
        }
        return self.get(endpoint, params=params, origin_response=True)

    def get_exam_record_info(
        self,
        course_info_id: str,
        task_id: str,
        exam_id: str,
        student_id: Optional[str] = None,
        type_id: str = "1",
    ) -> Any:
        """获取考试/测验作答记录详情（含标准答案、已交卷时含我的答案）

        GET /course/exam/record/getInfo
        taskId 必须是已交卷作答记录 id（getStudentRecordByExamId），
        不能用 paper.taskExamRecord.id（常为 status=0 的草稿，stuAnswer 为空）
        studentId 默认取登录用户 id（JWT user_id / baseUser.id）
        """
        endpoint = "/course/exam/record/getInfo"
        params = {
            "courseInfoId": course_info_id,
            "taskId": task_id,
            "examId": exam_id,
            "studentId": student_id or self.user_id or "",
            "type": type_id,
        }
        return self.get(endpoint, params=params, origin_response=True)

    def upload_file_status(self, url_short: str) -> Dict[str, Any]:
        """获取单个课程详细信息"""
        endpoint = f"/{url_short}/status"
        return self.post(endpoint, base_url=UPLOAD_BASE_URL)
