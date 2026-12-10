"""课程/课件时长计划：累计目标与本次加时分开计算，固定目标可断点恢复。"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import uuid

from AIMoocMain.learning_clock import MediaStudySession, read_study_state
from AIMoocMain.study_time import _completed, _seconds, format_seconds, media_target_seconds
from base.resources import AUDIO_TYPES, VIDEO_TYPES, DOCUMENT_TYPES, ASSESSMENT_TYPES, resource_metadata, resource_total


def parse_time_input(text):
    """无单位仍按秒；支持 500s、30m、1h30m、中文单位和 HH:MM:SS。"""
    text = text.strip().lower().replace(" ", "")
    for source, target in (("小时", "h"), ("分钟", "m"), ("秒钟", "s"), ("时", "h"), ("分", "m"), ("秒", "s")):
        text = text.replace(source, target)
    if not text or len(text) > 80:
        raise ValueError("请输入时长，例如 30m、1h30m 或 500s")
    if ":" in text:
        if not re.fullmatch(r"\d+:\d{1,2}:\d{1,2}", text):
            raise ValueError("时间格式为 HH:MM:SS，例如 01:30:00")
        hours, minutes, seconds = map(int, text.split(":"))
        if minutes >= 60 or seconds >= 60:
            raise ValueError("分钟和秒需小于 60")
        total = hours * 3600 + minutes * 60 + seconds
    elif re.fullmatch(r"\d+(?:\.\d+)?", text):
        total = float(text)
    else:
        parts = list(re.finditer(r"(\d+(?:\.\d+)?)([hms])", text))
        if not parts or "".join(p.group() for p in parts) != text or len({p[2] for p in parts}) != len(parts):
            raise ValueError("请输入时长，例如 30m、1h30m 或 500s")
        total = sum(float(p[1]) * {"h": 3600, "m": 60, "s": 1}[p[2]] for p in parts)
    if not math.isfinite(total) or total < 1 or not math.isclose(total, round(total), abs_tol=1e-6):
        raise ValueError("时长需为正整数秒；可以输入 0.5m 表示 30 秒")
    return int(round(total))


def account_key(user_id):
    if not isinstance(user_id, str) or not user_id.strip():
        raise RuntimeError("无法确认当前账号，不能创建或恢复学习时长任务")
    return hashlib.sha256(("ai.icve.com.cn:" + user_id).encode()).hexdigest()


@dataclass
class StudyOptions:
    scope: str = "resource"  # resource: 每个课件分别；course: 每门课程合计
    mode: str = "align"      # align: 视频长度；target: 累计目标；extra: 本次加时
    seconds: int | None = None
    metric: str = "media"    # media: 视频/音频；all: 所有非考核课件
    multiplier: float = 1

    def __post_init__(self):
        if self.scope not in ("resource", "course") or self.mode not in ("align", "target", "extra") or self.metric not in ("media", "all"):
            raise ValueError("学习时长计划选项无效")
        if self.mode != "align" and (type(self.seconds) is not int or self.seconds <= 0):
            raise ValueError("累计目标或额外时长必须为正整数秒")
        if isinstance(self.multiplier, bool) or not math.isfinite(self.multiplier) or self.multiplier < 1:
            raise ValueError("视频时长倍数必须大于或等于 1")


@dataclass
class StudyResource:
    node: dict
    parent_id: str
    chapter: str
    media: bool
    total: float | None
    seconds: float | None
    position: float = 0
    completed: bool = False
    fresh: bool = False
    unavailable: str = ""
    target: int | None = None
    finish_progress: bool = False

    @property
    def source_id(self):
        return self.node["id"]

    @property
    def remaining(self):
        clock = max(0, (self.target or 0) - (self.seconds or 0))
        progress = max(0, self.total - self.position) if self.finish_progress and not self.completed and self.total else 0
        return max(clock, progress)


@dataclass
class CourseStudyPlan:
    course: dict
    resources: list[StudyResource]
    target: int | None = None
    baseline: float = 0


@dataclass
class StudyPlan:
    account: str
    options: StudyOptions
    courses: list[CourseStudyPlan]
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    status: str = "planned"


def _leaves(nodes, path=""):
    if not isinstance(nodes, list):
        raise RuntimeError("课程目录格式错误")
    for node in nodes:
        if not isinstance(node, dict):
            raise RuntimeError("课件目录格式错误")
        name = node.get("name") or "未知"
        if node.get("children"):
            yield from _leaves(node["children"], f"{path}/{name}".strip("/"))
        elif (node.get("fileType") or "").lower() not in ASSESSMENT_TYPES:
            yield node, path


def _fresh_row(row):
    return isinstance(row, dict) and all(key in row and row[key] is None
                                        for key in ("studyDurations", "speed", "studyTimes"))


def load_catalog(client, courses, logger):
    """目录与学习记录按 sourceId 对齐；只有明确未学习的记录才按 0 计算。"""
    result = []
    for course in courses:
        info, course_id = course.get("id"), course.get("courseId")
        if not info or not course_id:
            raise RuntimeError("课程缺少 ID")
        logger.info(f"读取课件与平台时长：{course.get('courseName') or '未知课程'}")
        rows = client.cell_study_list_all(info, course_id)["rows"]
        records = {str(row.get("sourceId")): row for row in rows}
        chapters = client.study_design_list(info, course_id)
        if not isinstance(chapters, list):
            raise RuntimeError("读取课程目录失败")
        resources, seen = [], set()
        for chapter in chapters:
            parent = chapter.get("id")
            if not parent:
                raise RuntimeError("章节缺少 ID")
            for raw, path in _leaves(client.get_cell_list(info, course_id, parent), chapter.get("name") or ""):
                source = str(raw.get("id") or "")
                if not source:
                    raise RuntimeError("课件缺少 ID")
                if source in seen:
                    continue
                seen.add(source)
                if raw.get("courseId") not in (None, course_id) or raw.get("courseInfoId") not in (None, info):
                    raise RuntimeError("课件与课程 ID 不一致")
                kind = (raw.get("fileType") or "未知").lower()
                node = {"id": source, "courseId": course_id, "courseInfoId": info,
                        "name": raw.get("name") or "未知课件", "fileType": kind}
                row = records.get(source)
                total, unavailable = None, ""
                try:
                    metadata = dict(resource_metadata(raw.get("fileUrl")))
                    fallback = _seconds(raw.get("videoTime")) or _seconds((row or {}).get("videoTime"))
                    if fallback and not _seconds(metadata.get("videoTime")):
                        metadata["videoTime"] = fallback
                    total = resource_total(kind, metadata, precise=True)
                    if kind in DOCUMENT_TYPES and not (metadata.get("page_count") or metadata.get("pageCount")):
                        total, unavailable = None, "文档页数未知，请先在官网打开课件以便读取实际页数"
                except (ValueError, TypeError, OverflowError) as error:
                    unavailable = str(error)
                seconds = _seconds(row.get("studyDurations")) if isinstance(row, dict) else None
                record = raw.get("studentStudyRecord")
                fresh = _fresh_row(row) and "studentStudyRecord" in raw and record is None
                completed = _completed((row or {}).get("speed"))
                position = total if completed and total else 0
                if fresh:
                    seconds = 0
                elif seconds is None or seconds > 0 and (not completed or kind not in VIDEO_TYPES | AUDIO_TYPES):
                    try:
                        state = read_study_state(client, node, total or 1, completed=completed,
                                                 preserve_progress=kind not in VIDEO_TYPES | AUDIO_TYPES)
                        seconds, position, completed = state.seconds, state.position, state.completed
                        fresh = state.fresh
                        if kind not in VIDEO_TYPES | AUDIO_TYPES:
                            total, unavailable = state.total, ""
                    except RuntimeError as error:
                        seconds = None
                        unavailable = f"学习时长或播放位置未知：{error}"
                resources.append(StudyResource(node, parent, path, kind in VIDEO_TYPES | AUDIO_TYPES,
                                               total, seconds, position, completed, fresh, unavailable))
        # 任务文件只保存必要标识和计划数据，不保存登录信息、完整元数据或资源地址。
        course_ref = {key: course.get(key) for key in ("id", "courseId", "courseName", "courseInfoName")}
        result.append(CourseStudyPlan(course_ref, resources))
    return result


def _apportion(seconds, weights):
    if not weights or not seconds:
        return [0] * len(weights)
    total = sum(weights)
    if total <= 0:
        raise ValueError("没有可分配时长的课件")
    shares = [seconds * w / total for w in weights]
    result = [math.floor(value) for value in shares]
    for index in sorted(range(len(weights)), key=lambda i: (shares[i] - result[i], -i), reverse=True)[:seconds - sum(result)]:
        result[index] += 1
    return result


def course_allocation(resources, seconds, multiplier=1):
    """优先补视频时长缺口，剩余时长均分；总分配量严格等于课程缺口。"""
    eligible = [r.total is not None and not r.unavailable for r in resources]
    deficits = [max(0, media_target_seconds(r.total * multiplier) - r.seconds)
                if r.media and available else 0 for r, available in zip(resources, eligible)]
    first = min(seconds, math.ceil(sum(deficits)))
    allocation = _apportion(first, deficits) if first else [0] * len(resources)
    extra = _apportion(seconds - sum(allocation), [int(available) for available in eligible])
    return [a + b for a, b in zip(allocation, extra)]


def build_plan(user_id, catalog, options, selected_ids=None):
    groups = []
    for group in catalog:
        resources = [replace(r, target=None, finish_progress=False) for r in group.resources if (options.metric == "all" or r.media)
                     and (selected_ids is None or (group.course["id"], r.source_id) in selected_ids)]
        if not resources:
            continue
        if any(r.seconds is None for r in resources):
            raise ValueError("所选课件存在未知学习时长，无法计算目标；请缩小选择范围或稍后重试")
        if options.scope == "resource" and any(r.unavailable or not r.total for r in resources):
            raise ValueError("所选课件缺少可用元数据或学习记录，请排除标记为不可用的课件")
        baseline = sum(r.seconds for r in resources)
        if options.mode == "align" and not any(r.media for r in resources):
            raise ValueError("所选课件没有视频/音频长度；文档请使用累计目标或额外加时")
        target = None
        if options.scope == "course":
            if options.mode == "align":
                if any(r.media and not r.total for r in resources):
                    raise ValueError("课程存在缺少长度的视频，无法计算视频总长度；请选择累计目标或按可用课件分别处理")
                target = media_target_seconds(sum(r.total for r in resources if r.media) * options.multiplier)
            elif options.mode == "target":
                target = options.seconds
            else:
                target = math.ceil(baseline) + options.seconds
            allocations = course_allocation(resources, max(0, math.ceil(target - baseline)), options.multiplier)
            for resource, amount in zip(resources, allocations):
                resource.target = math.ceil(resource.seconds) + amount
        else:
            for resource in resources:
                if options.mode == "align":
                    if not resource.media:
                        raise ValueError("文档没有视频长度，不能按视频时长对齐；请选择累计目标或额外加时")
                    resource.target = media_target_seconds(resource.total * options.multiplier)
                    resource.finish_progress = True
                elif options.mode == "target":
                    resource.target = options.seconds
                else:
                    resource.target = math.ceil(resource.seconds) + options.seconds
        groups.append(CourseStudyPlan(group.course, resources, target, baseline))
    if not groups:
        raise ValueError("没有选中可处理的课件")
    return StudyPlan(account_key(user_id), options, groups)


def refresh_plan(client, plan):
    for group in plan.courses:
        rows = client.cell_study_list_all(group.course["id"], group.course["courseId"])["rows"]
        records = {str(row.get("sourceId")): row for row in rows}
        for resource in group.resources:
            row = records.get(resource.source_id)
            seconds = _seconds(row.get("studyDurations")) if isinstance(row, dict) else None
            # 已执行的课件不可因短暂的空快照被重置为 0；此时读取单课件记录确认。
            needs_position = resource.finish_progress and not resource.completed and seconds is not None and seconds > 0
            if needs_position or seconds is None and not (_fresh_row(row) and resource.fresh and resource.seconds == 0):
                state = read_study_state(client, resource.node, resource.total or 1, completed=resource.completed,
                                         preserve_progress=not resource.media)
                resource.seconds, resource.position, resource.completed = state.seconds, state.position, state.completed
                resource.fresh = False
            else:
                resource.seconds = seconds if seconds is not None else 0
                if _completed((row or {}).get("speed")):
                    resource.completed, resource.position = True, resource.total
        if plan.options.scope == "course":
            remaining = max(0, math.ceil(group.target - sum(r.seconds for r in group.resources)))
            amounts = course_allocation(group.resources, remaining, plan.options.multiplier)
            for resource, amount in zip(group.resources, amounts):
                resource.target = math.ceil(resource.seconds) + amount


class TaskStore:
    def __init__(self, root=None):
        self.root = Path(root) if root else Path.home() / ".mooc-work-answer" / "study-tasks"

    def path(self, task_id):
        if not isinstance(task_id, str) or not re.fullmatch(r"[0-9a-f]{32}", task_id):
            raise ValueError("任务 ID 无效")
        return self.root / f"{task_id}.json"

    def save(self, plan):
        path = self.path(plan.id)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = path.with_suffix(".tmp")
        data = {"schema": 1, **asdict(plan)}
        for group in data["courses"]:
            group["course"] = {key: group["course"].get(key) for key in ("id", "courseId", "courseName", "courseInfoName")}
            for resource in group["resources"]:
                resource["node"] = {key: resource["node"][key] for key in ("id", "courseId", "courseInfoId", "name", "fileType")}
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(path)
        return path

    def load(self, path, owner):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.pop("schema", None) != 1 or data.get("account") != owner:
            raise ValueError("任务格式或账号不匹配")
        data["options"] = StudyOptions(**data["options"])
        data["courses"] = [CourseStudyPlan(group["course"], [StudyResource(**r) for r in group["resources"]],
                                          group["target"], group["baseline"]) for group in data["courses"]]
        plan = StudyPlan(**data)
        self.path(plan.id)
        return plan

    def pending(self, owner):
        plans = []
        for path in sorted(self.root.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                plan = self.load(path, owner)
                if plan.status != "complete":
                    plans.append(plan)
            except (ValueError, TypeError, KeyError, OSError):
                continue
        return plans

    @contextmanager
    def lock(self, plan):
        """由操作系统释放的任务锁；崩溃后无需删除文件，也不能同时重复执行。"""
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.path(plan.id).with_suffix(".lock").open("a+b") as handle:
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise RuntimeError("该时长任务正在另一个程序中执行，请勿重复启动") from error
            try:
                yield
            finally:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_UN)


def run_plan(client, plan, logger, store=None):
    if plan.account != account_key(client.user_id):
        raise ValueError("任务所属账号与当前账号不一致")
    if store:
        with store.lock(plan):
            return _execute_plan(client, plan, logger, store)
    return _execute_plan(client, plan, logger, store)


def _execute_plan(client, plan, logger, store):
    refresh_plan(client, plan)
    plan.status = "running"
    if store:
        store.save(plan)  # 先保存绝对目标；写入失败时不能开始加时。
    try:
        for group in plan.courses:
            logger.info(f"\n📚 {group.course.get('courseName')}")
            current_chapter = None
            pending = list(group.resources)
            while pending:
                if plan.options.scope == "course":
                    refresh_plan(client, replace(plan, courses=[group]))
                    remaining = max(0, math.ceil(group.target - sum(r.seconds for r in group.resources)))
                    if not remaining:
                        break
                    amounts = course_allocation(pending, remaining, plan.options.multiplier)
                    for next_resource, amount in zip(pending, amounts):
                        next_resource.target = math.ceil(next_resource.seconds) + amount
                    resource = next(r for r in pending if r.remaining > 1e-6)
                else:
                    resource = pending[0]
                pending.remove(resource)
                if resource.remaining <= 1e-6:
                    continue
                if resource.chapter and resource.chapter != current_chapter:
                    logger.info(f"    - {resource.chapter}")
                current_chapter = resource.chapter
                resource_prefix = "        " if resource.chapter else "    "
                progress_prefix = resource_prefix + "    "
                logger.info(f"{resource_prefix}- {resource.node['name']}")
                session = MediaStudySession(client, resource.node, resource.parent_id, resource.total, logger,
                                            target_seconds=resource.target, completed=resource.completed,
                                            advance_progress=resource.media, finish_progress=resource.finish_progress,
                                            log_prefix=progress_prefix, show_name=False,
                                            show_added_time=plan.options.mode == "extra")
                logger.info(session.progress_message())
                try:
                    session.run()
                finally:
                    resource.seconds = session.state.seconds
                    resource.position = session.state.position
                    resource.completed = session.state.completed
                    resource.fresh = False
                    if store:
                        store.save(plan)
                if plan.options.mode == "extra":
                    logger.info(f"{progress_prefix}✅ 加时完成（+{session.added_seconds:g} 秒） | 累计 {format_seconds(resource.seconds, compact=True)}")
                else:
                    logger.info(f"{progress_prefix}✅ 已学 {format_seconds(resource.seconds, compact=True)} | 进度 {session.state.speed:g}%")
            # 使用课程接口重新核对，不能拿客户端上报合计替代平台累计值。
            refresh_plan(client, replace(plan, courses=[group]))
            if plan.options.scope == "course":
                actual = sum(r.seconds for r in group.resources)
                if actual + 1e-6 < group.target:
                    raise RuntimeError("课程加时未完成，请核对平台记录")
                logger.info(f"✅ {group.course.get('courseName')} | 已学 {format_seconds(actual, compact=True)}")
            elif any(r.remaining > 1e-6 for r in group.resources):
                raise RuntimeError("部分课件加时未完成，请核对平台记录")
        plan.status = "complete"
        if store:
            store.save(plan)
        return True
    except BaseException as error:
        plan.status = "paused" if isinstance(error, KeyboardInterrupt) else "failed"
        if store:
            store.save(plan)
        raise
