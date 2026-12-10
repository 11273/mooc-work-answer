"""额外加时：选课程或课件、填时长后直接运行。"""

from AIMoocMain.study_plan import (
    StudyOptions, build_plan, load_catalog, run_plan,
)
from AIMoocMain.study_time import format_seconds


def parse_selection(text, count):
    text = text.strip().lower()
    if text in ("", "all", "a", "全部", "*"):
        return list(range(count))
    if not text or count <= 0:
        raise ValueError("没有可选项目")
    indexes = []
    for part in text.replace("，", ",").split(","):
        values = part.strip().split("-")
        if len(values) > 2 or any(not p.isascii() or not p.isdecimal() for p in values):
            raise ValueError("请输入编号、1,3 或 1-3，输入 all 选择全部")
        left, right = (int(values[0]), int(values[-1]))
        if not 1 <= min(left, right) <= max(left, right) <= count:
            raise ValueError(f"编号范围为 1-{count}")
        indexes.extend(range(min(left, right) - 1, max(left, right)))
    return list(dict.fromkeys(indexes))


class StudyTimeCLI:
    def __init__(self, client, logger, *, input_fn=None, dry_run=False):
        self.client = client
        self.logger = logger
        self.input_fn = input_fn
        self.dry_run = dry_run

    def ask(self, prompt):
        return (self.input_fn or input)(prompt).strip()

    def choice(self, title, labels, default="1"):
        self.logger.info(f"\n【{title}】")
        for key, label in labels.items():
            self.logger.info(f"  {key}. {label}")
        while True:
            value = self.ask(f"* 请选择（默认 {default}）: ") or default
            if value in labels:
                return value
            self.logger.warning("请输入上面列出的编号。")

    def select_many(self, labels, title):
        self.logger.info(f"\n【{title}】")
        for number, label in enumerate(labels, 1):
            self.logger.info(f"  {number}. {label}")
        while True:
            try:
                return parse_selection(self.ask("* 选择编号（回车全选，可填 1,3 或 1-3）: "), len(labels))
            except ValueError as error:
                self.logger.warning(str(error))

    def ask_seconds(self, scope="course"):
        unit = "每门课程" if scope == "course" else "每个选中课件"
        while True:
            raw = self.ask(f"* 请输入加时秒数，只填数字（如 60 表示{unit}增加 60 秒）: ")
            try:
                if not raw.isascii() or not raw.isdecimal() or int(raw) <= 0:
                    raise ValueError
                return int(raw)
            except ValueError:
                self.logger.warning("请输入正整数秒，例如 600。")

    def select_resources(self, catalog):
        candidates, unavailable = [], []
        for group in catalog:
            for resource in group.resources:
                entry = (group.course, resource)
                if resource.unavailable or not resource.total or resource.seconds is None:
                    unavailable.append(entry)
                else:
                    candidates.append(entry)
        if unavailable:
            self.logger.warning(f"已跳过 {len(unavailable)} 个不可加时课件：")
            for _, resource in unavailable[:5]:
                self.logger.warning(f"  {resource.node['name']}：{resource.unavailable or '时长未知'}")
        if not candidates:
            raise ValueError("没有可计时的课件，请检查官网资源和学习记录")
        while True:
            keyword = self.ask("* 筛选课件（回车显示全部）: ")
            filtered = [(course, resource) for course, resource in candidates
                        if not keyword or keyword in resource.node["name"] or keyword in resource.chapter]
            if filtered:
                break
            self.logger.warning("没有匹配课件，请更换关键词。")
        labels = [f"{course.get('courseName')} / {resource.node['name']} [{resource.node['fileType']}] | "
                  f"已学 {format_seconds(resource.seconds, compact=True)}" for course, resource in filtered]
        indexes = self.select_many(labels, "选择课件")
        return {(filtered[i][0]["id"], filtered[i][1].source_id) for i in indexes}

    def run(self):
        self.logger.info("\n【额外加时】  在已有时长上增加，单位：秒")
        courses = self.client.my_course_list_all()["rows"]
        if not courses:
            self.logger.info("当前没有进行中的课程。")
            return True
        selected = self.select_many([f"{c.get('courseName')}（{c.get('courseInfoName') or '进行中'}）" for c in courses],
                                    "选择课程")
        courses = [courses[i] for i in selected]
        choice = self.choice("加时方式", {
            "1": "整门课总共加时",
            "2": "选中课件分别加时",
        })
        scope = "course" if choice == "1" else "resource"
        selected_ids = None
        if scope == "resource":
            selected_ids = self.select_resources(load_catalog(self.client, courses, self.logger))
        seconds = self.ask_seconds(scope)
        # 全部选择完成后再读取当前时长，每次只增加本次输入的时长。
        catalog = load_catalog(self.client, courses, self.logger)
        options = StudyOptions(scope, "extra", seconds, "all")
        plan = build_plan(self.client.user_id, catalog, options, selected_ids)
        unit = "每门课程" if scope == "course" else "每个选中课件"
        self.logger.info(f"本次加时：{unit} +{seconds} 秒")
        if self.dry_run:
            self.logger.info("只读检查，不计时、不上报。")
            return True
        return run_plan(self.client, plan, self.logger)
