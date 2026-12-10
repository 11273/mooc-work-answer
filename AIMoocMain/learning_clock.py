"""按实际经过的时间串行上报媒体学习记录，并以平台回读结果确认进度。"""
import math
import time
from dataclasses import dataclass

from AIMoocMain.study_time import _completed, _seconds, format_seconds, media_target_seconds


# 官网播放时每 5001 ms 上报一次；末段按实际经过的时间取整。
HEARTBEAT_SECONDS = 5.001
EPSILON = 1e-6


def validate_target_seconds(value):
    if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value <= 0):
        raise ValueError("目标累计时长必须是正整数秒")
    return value


@dataclass(frozen=True)
class StudyState:
    seconds: float
    actual: float
    position: float
    completed: bool
    speed: float = 0
    total: float | None = None
    fresh: bool = False


def read_study_state(client, node, total, *, completed=False, preserve_progress=False):
    """区分未学习、无效响应和已有记录，供预览与执行复用同一口径。"""
    response = client.get_cell_study_info(node["courseInfoId"], node["courseId"], node["id"])
    if not isinstance(response, dict) or response.get("code") not in (200, "200") or "data" not in response:
        raise RuntimeError("读取课件学习记录失败，未开始计时或继续上报")
    record = response["data"]
    if record is None:
        if completed:
            raise RuntimeError("已完成课件缺少学习记录，无法确定需要补足的时长")
        return StudyState(0, 0, 0, False, total=total, fresh=True)
    if not isinstance(record, dict):
        raise RuntimeError("课件学习记录格式错误")
    if record.get("sourceId") not in (None, "", node["id"]):
        raise RuntimeError("平台返回的课件 ID 不一致")
    seconds = _seconds(record.get("studyDuration"))
    if seconds is None:
        raise RuntimeError("平台累计学习时长缺失或无效，不能按零秒补时")
    if preserve_progress:
        actual, position = _seconds(record.get("actualNum")), _seconds(record.get("lastNum"))
        saved_total, speed = _seconds(record.get("totalNum")), _seconds(record.get("speed"))
        if actual is None or position is None or saved_total is None or saved_total <= 0 or speed is None or speed > 100:
            raise RuntimeError("平台原阅读进度或页数无效，不能在加时过程中改写进度")
        return StudyState(seconds, actual, position, _completed(speed), speed, saved_total)
    if completed or _completed(record.get("speed")):
        return StudyState(seconds, total, total, True, 100)
    speed = _seconds(record.get("speed"))
    if speed is None or speed > 100:
        raise RuntimeError("平台完成度缺失或无效")
    actual = _seconds(record.get("actualNum"))
    position = _seconds(record.get("lastNum"))
    if actual is None or position is None:
        raise RuntimeError("平台播放位置缺失或无效，不能猜测进度")
    return StudyState(seconds, min(total, max(actual, position)), min(total, position), False, speed)


class MediaStudySession:
    def __init__(self, client, node, parent_id, duration, logger, *, target_seconds=None, completed=False,
                 advance_progress=True, finish_progress=None, log_prefix="", show_name=True, show_added_time=False):
        validate_target_seconds(target_seconds)
        if isinstance(duration, bool) or not math.isfinite(duration) or duration <= 0:
            raise ValueError("媒体时长必须是正数")
        self.client = client
        self.node = node
        self.parent_id = parent_id
        self.duration = duration
        self.logger = logger
        self.log_prefix = log_prefix
        self.show_name = show_name
        self.show_added_time = show_added_time
        self.custom_target = target_seconds is not None
        self.advance_progress = advance_progress
        self.finish_progress = (not self.custom_target) if finish_progress is None else finish_progress
        if not advance_progress and (not self.custom_target or self.finish_progress):
            raise ValueError("文档等课件需要指定时长目标，并保留原有阅读进度")
        self.target = target_seconds if self.custom_target else media_target_seconds(duration)
        self.completed_hint = completed
        self.state = self._read_state()
        if not self.advance_progress:
            self.duration = self.state.total
        self.initial = self.state
        self.report_count = 0
        self.elapsed = 0.0
        self._submitted = 0
        self._pending = False
        # 默认模式同时补足进度；指定目标可以小于媒体时长，保留实际部分进度。
        self._play_seconds = duration - self.state.position if self.finish_progress and not self.state.completed else 0

    @property
    def remaining_seconds(self):
        play_remaining = 0 if self.state.completed else self._play_seconds - self.elapsed
        return max(0, self.target - self.state.seconds, play_remaining)

    @property
    def added_seconds(self):
        return max(0, self.state.seconds - self.initial.seconds)

    def progress_message(self):
        """开始与心跳日志共用缩进和时间格式。"""
        name = f"{self.node.get('name') or '媒体'} | " if self.show_name else ""
        if self.show_added_time:
            goal = max(0, self.target - self.initial.seconds)
            return (f"{self.log_prefix}⏱️ {name}"
                    f"已加 {format_seconds(self.added_seconds, compact=True)} / {format_seconds(goal, compact=True)} | "
                    f"剩余 {format_seconds(self.remaining_seconds, compact=True)}")
        return (f"{self.log_prefix}⏱️ {name}"
                f"已学 {format_seconds(self.state.seconds, compact=True)} / {format_seconds(self.target, compact=True)} | "
                f"剩余 {format_seconds(self.remaining_seconds, compact=True)}")

    def _read_state(self):
        return read_study_state(self.client, self.node, self.duration, completed=self.completed_hint,
                                preserve_progress=not self.advance_progress)

    def _confirm(self, before, delta, actual, position):
        error = None
        for attempt in range(3):
            if attempt:
                time.sleep(0.25)
            try:
                current = self._read_state()
                if not self.advance_progress and current.total != self.duration:
                    raise RuntimeError("文档页数在执行过程中发生变化，已停止计时")
                # 平台将播放位置保存为整数；时长则必须确认本次增量确实已入账。
                if (current.seconds + EPSILON >= before.seconds + delta
                        and current.actual + EPSILON >= math.floor(actual)
                        and current.position + EPSILON >= math.floor(position)):
                    return current
                error = RuntimeError("平台回读的时长或进度尚未确认本次上报")
            except Exception as exc:
                error = exc
        raise RuntimeError(f"上报结果未确认：{error}；本课件已停止，重跑会先读取平台记录，不会直接重发")

    def _send(self, delta):
        if not self.advance_progress:
            # 文档书签可能刚在官网被用户修改，发送前重新读取，避免沿用旧页码。
            self.state = self._read_state()
            if self.state.total != self.duration:
                raise RuntimeError("文档页数发生变化，已停止计时，请重新读取计划")
            delta = min(delta, math.ceil(max(0, self.target - self.state.seconds)))
            if not delta:
                return
        before = self.state
        position = min(self.duration, self.initial.position + self.elapsed) if self.advance_progress else before.position
        if self.advance_progress and self.duration - position < EPSILON:
            position = self.duration
        actual = max(before.actual, self.initial.actual, position) if self.advance_progress else before.actual
        position = max(before.position, position)
        self._pending = True
        # 请求失败仍先回读：超时可能发生在服务端已经保存之后，不能盲目重发。
        try:
            self.client.study_record(
                self.node["courseId"], self.node["courseInfoId"], self.parent_id,
                delta, self.node["id"], actual, position, self.duration,
            )
        except Exception:
            pass
        self.state = self._confirm(before, delta, actual, position)
        self._pending = False
        self._submitted += delta
        self.report_count += 1
        self.logger.debug(
            f"计时回读 | 增量 {delta} 秒 | 实际计时 {self.elapsed:.3f} 秒 | "
            f"平台累计 {self.state.seconds:g} 秒 | 播放位置 {self.state.position:g}/{self.duration:g}"
        )

    def _delta(self):
        delta = min(5, media_target_seconds(self.elapsed) - self._submitted) if self.elapsed >= 0.5 else 0
        remaining = math.ceil(max(0, self.target - self.state.seconds))
        if remaining:
            delta = min(delta, remaining)
        elif not self.finish_progress or self.state.completed:
            delta = 0
        return max(0, delta)

    def run(self):
        if self.remaining_seconds <= EPSILON:
            return self.state
        started = time.monotonic()
        last_report = started
        last_log = started
        try:
            while self.remaining_seconds > EPSILON:
                # 即使接口很慢也不会紧接着补发多个心跳；每次均有真实计时间隔。
                wait = min(HEARTBEAT_SECONDS, max(0.5, self.remaining_seconds))
                deadline = last_report + wait
                time.sleep(max(0, deadline - time.monotonic()))
                now = time.monotonic()
                self.elapsed = now - started
                delta = self._delta()
                if delta:
                    self._send(delta)
                last_report = now
                if now - last_log >= 30:
                    self.logger.info(self.progress_message())
                    last_log = now
            if self.finish_progress and not self.state.completed:
                raise RuntimeError("平台时长已回读，但尚未确认完成度 100%，请核对官网记录")
            return self.state
        except KeyboardInterrupt:
            self.elapsed = time.monotonic() - started
            delta = self._delta()
            if self._pending:
                self.logger.warning(f"{self.log_prefix}计时已停止；最后一次上报结果未确认，重跑将先读取平台记录。")
            elif delta:
                try:
                    self._send(delta)
                    self.logger.info(f"{self.log_prefix}计时已停止 | 已学 {format_seconds(self.state.seconds, compact=True)}")
                except Exception as error:
                    self.logger.warning(f"{self.log_prefix}计时已停止，末段保存未确认：{error}")
            raise
