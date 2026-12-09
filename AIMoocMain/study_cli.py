"""用范围、目标和执行预览解释时长管理，避免把每课件秒数误认成课程总目标。"""
import math

from AIMoocMain.study_plan import (
    StudyOptions, TaskStore, account_key, build_plan, load_catalog, parse_time_input, refresh_plan, run_plan,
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
    def __init__(self, client, logger, *, store=None, input_fn=None, dry_run=False):
        self.client = client
        self.logger = logger
        self.store = store if store is not None else TaskStore()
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
                return parse_selection(self.ask("* 编号 / 1,3 / 1-3 / all（默认全部）: "), len(labels))
            except ValueError as error:
                self.logger.warning(str(error))

    def options(self):
        scope = self.choice("时长用在哪个范围", {
            "1": "每个课件分别处理（例如：每个选中的视频各补到 10 分钟）",
            "2": "每门课程合计处理（例如：整门课程总共补到 10 小时）",
        })
        mode = self.choice("你想怎么补时", {
            "1": "对齐视频长度：补足到视频/音频本身的时长",
            "2": "补到累计目标：已有时长会扣除，达到后跳过",
            "3": "本次额外加时：在已有记录上再增加一段时间",
        })
        multiplier, seconds = 1, None
        if mode == "1":
            while True:
                try:
                    raw = self.ask("* 对齐倍数（默认 1；输入 2 表示视频长度的 2 倍）: ") or "1"
                    multiplier = float(raw)
                    if math.isfinite(multiplier) and multiplier >= 1:
                        break
                except (ValueError, OverflowError):
                    pass
                self.logger.warning("请输入大于或等于 1 的倍数，例如 1、1.5、2。")
        else:
            unit = "每门课程" if scope == "2" else "每个选定课件"
            action = "目标累计时长" if mode == "2" else "本次额外增加时长"
            while True:
                try:
                    seconds = parse_time_input(self.ask(f"* {unit}的{action}（如 30分钟、1h30m、500秒；纯数字按秒）: "))
                    self.logger.info(f"已输入：{format_seconds(seconds)}；作用于{unit}。")
                    break
                except ValueError as error:
                    self.logger.warning(str(error))
        metric = "media"
        if not (scope == "1" and mode == "1"):
            metric = "all" if self.choice("统计和处理哪些课件", {
                "1": "仅视频/音频的学习时长",
                "2": "全部普通课件的学习时长（含文档、图片；不含考试、作业、讨论）",
            }) == "2" else "media"
        return StudyOptions("course" if scope == "2" else "resource",
                            {"1": "align", "2": "target", "3": "extra"}[mode], seconds, metric, multiplier)

    def select_resources(self, catalog, options):
        candidates, unavailable = [], []
        for group in catalog:
            for resource in group.resources:
                if options.metric == "media" and not resource.media:
                    continue
                entry = (group.course, resource)
                if resource.unavailable or not resource.total or resource.seconds is None:
                    unavailable.append(entry)
                else:
                    candidates.append(entry)
        if unavailable:
            self.logger.warning(f"有 {len(unavailable)} 个课件无法单独计时，将在可选列表中排除：")
            for _, resource in unavailable[:5]:
                self.logger.warning(f"  {resource.node['name']}：{resource.unavailable or '时长未知'}")
        if not candidates:
            raise ValueError("没有可计时的课件，请检查官网资源和学习记录")
        while True:
            keyword = self.ask("* 按课件名称/章节筛选（留空显示全部可用课件）: ")
            filtered = [(course, resource) for course, resource in candidates
                        if not keyword or keyword in resource.node["name"] or keyword in resource.chapter]
            if filtered:
                break
            self.logger.warning("没有匹配课件，请更换关键词。")
        labels = [f"{course.get('courseName')} / {resource.node['name']} [{resource.node['fileType']}] | "
                  f"已累计 {format_seconds(resource.seconds)}" for course, resource in filtered]
        indexes = self.select_many(labels, "选择要处理的课件")
        return {(filtered[i][0]["id"], filtered[i][1].source_id) for i in indexes}

    def preview(self, plan, *, show_all=False):
        self.logger.info("\n【执行前预览】")
        scope = "每门课程合计" if plan.options.scope == "course" else "每个选定课件分别"
        metric = "视频/音频学习时长" if plan.options.metric == "media" else "全部普通课件学习时长"
        mode = {"align": "对齐视频长度", "target": "补到累计目标", "extra": "本次额外加时"}[plan.options.mode]
        self.logger.info(f"范围：{scope} | 操作：{mode} | 统计项：{metric}")
        if plan.options.mode == "extra":
            self.logger.info("加时目标在创建任务时固定；继续同一任务只补剩余部分，重新加时需新建任务。")
        wait_total = 0
        for group in plan.courses:
            current = sum(r.seconds for r in group.resources)
            if plan.options.scope == "course":
                wait = max(0, group.target - current)
                self.logger.info(f"{group.course.get('courseName')} | 已累计 {format_seconds(current)} | "
                                 f"课程合计目标 {format_seconds(group.target)} | 还需 {format_seconds(wait)}")
                self.logger.info("  按课程缺口分配：优先补时长不足的视频，再把剩余时间均分到可计时课件。")
                self.logger.info("  课程合计时长是本次完成条件；逐个补足进度与时长请选择“课件分别 → 对齐视频长度”。")
                skipped = sum(bool(r.unavailable or not r.total) for r in group.resources)
                if skipped:
                    self.logger.info(f"  {skipped} 个不可计时课件只计入已有时长，补时分配到其他课件。")
            else:
                wait = sum(r.remaining for r in group.resources)
                self.logger.info(f"{group.course.get('courseName')} | {len(group.resources)} 个课件 | "
                                 f"目前合计 {format_seconds(current)} | 预计新增 {format_seconds(wait)}")
            active = [r for r in group.resources if r.total and not r.unavailable and r.remaining > 1e-6]
            satisfied = sum(r.total is not None and not r.unavailable and r.remaining <= 1e-6 for r in group.resources)
            if satisfied:
                label = "本次未分配补时的" if plan.options.scope == "course" else "已达本次目标的"
                self.logger.info(f"  {label} {satisfied} 个课件不加时。")
            for resource in active if show_all else active[:20]:
                self.logger.info(f"  {resource.node['name']} | 已累计 {format_seconds(resource.seconds)} → "
                                 f"目标 {format_seconds(resource.target)} | 预计还需 {format_seconds(resource.remaining)}")
            if not show_all and len(active) > 20:
                self.logger.info(f"  另有 {len(active)-20} 个补时条目，可在下一步选择“查看全部明细”。")
            wait_total += wait
        self.logger.info(f"预计实际计时合计：{format_seconds(wait_total)}；接口请求可能使总运行时间稍长。")
        if wait_total <= 1e-6:
            self.logger.info("所选目标均已达到，无需增加学习时长。")
        if any(not r.media for c in plan.courses for r in c.resources):
            self.logger.info("文档/图片保留原有阅读进度，只增加学习时长；页数不会换算成秒数。")
        self.logger.info("完成度已经 100% 的课件同样会补时；计时期间可 Ctrl+C 停止。")
        return wait_total

    def start_or_view(self, plan):
        self.preview(plan)
        if self.dry_run:
            self.logger.info("只读检查：仅预览计划，不计时、不写入。")
            return True
        while True:
            action = self.choice("接下来做什么", {
                "1": "开始执行（按真实时间运行）",
                "2": "仅查看计划并退出（不计时、不写入）",
                "3": "返回修改范围或目标",
                "4": "查看全部明细",
            })
            if action != "4":
                break
            self.preview(plan, show_all=True)
        if action == "3":
            return None
        if action == "2":
            return True
        self.logger.info(f"任务将保存到：{self.store.path(plan.id)}")
        return run_plan(self.client, plan, self.logger, self.store)

    def run(self):
        owner = account_key(self.client.user_id)
        pending = self.store.pending(owner)
        if pending:
            labels = {str(index): f"继续 {task.id[:8]}：" + "、".join(c.course.get("courseName") or "未知课程" for c in task.courses)
                      + " / " + {"align": "对齐视频长度", "target": "累计目标", "extra": "额外加时"}[task.options.mode]
                      for index, task in enumerate(pending, 1)}
            new = str(len(pending) + 1)
            labels[new] = "新建另一项任务"
            action = self.choice("继续未完成任务或新建（继续不会重新增加预算）", labels)
            if action != new:
                task = pending[int(action) - 1]
                refresh_plan(self.client, task)
                result = self.start_or_view(task)
                if result is not None:
                    return result
        courses = self.client.my_course_list_all()["rows"]
        if not courses:
            self.logger.info("当前没有进行中的课程。")
            return True
        selected = self.select_many([f"{c.get('courseName')}（{c.get('courseInfoName') or '进行中'}）" for c in courses],
                                    "选择进行中的课程")
        catalog = load_catalog(self.client, [courses[i] for i in selected], self.logger)
        while True:
            options = self.options()
            selected_ids = self.select_resources(catalog, options) if options.scope == "resource" else None
            try:
                # 用户配置目标可能耗时较久；加时基线取创建计划时的新快照。
                catalog = load_catalog(self.client, [group.course for group in catalog], self.logger)
                plan = build_plan(self.client.user_id, catalog, options, selected_ids)
                result = self.start_or_view(plan)
                if result is not None:
                    return result
            except ValueError as error:
                self.logger.warning(f"无法创建该计划：{error}；请重新选择范围或目标。")
