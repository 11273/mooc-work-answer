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


class MediaStudySession:
    def __init__(self, client, node, parent_id, duration, logger, *, target_seconds=None, completed=False):
        validate_target_seconds(target_seconds)
        if isinstance(duration, bool) or not math.isfinite(duration) or duration <= 0:
            raise ValueError("媒体时长必须是正数")
        self.client = client
        self.node = node
        self.parent_id = parent_id
        self.duration = duration
        self.logger = logger
        self.custom_target = target_seconds is not None
        self.target = target_seconds if self.custom_target else media_target_seconds(duration)
        self.completed_hint = completed
        self.state = self._read_state()
        self.initial = self.state
        self.report_count = 0
        self.elapsed = 0.0
        self._submitted = 0
        self._pending = False
        # 默认模式同时补足进度；指定目标可以小于媒体时长，保留实际部分进度。
        self._play_seconds = 0 if self.custom_target or self.state.completed else duration - self.state.position

    @property
    def remaining_seconds(self):
        play_remaining = 0 if self.state.completed else self._play_seconds - self.elapsed
        return max(0, self.target - self.state.seconds, play_remaining)

    def _read_state(self):
        response = self.client.get_cell_study_info(
            self.node["courseInfoId"], self.node["courseId"], self.node["id"]
        )
        if not isinstance(response, dict) or response.get("code") not in (200, "200") or "data" not in response:
            raise RuntimeError("读取课件学习记录失败，未开始计时或继续上报")
        record = response["data"]
        if record is None:
            if self.completed_hint:
                raise RuntimeError("已完成课件缺少学习记录，无法确定需要补足的时长")
            return StudyState(0, 0, 0, False)
        if not isinstance(record, dict):
            raise RuntimeError("课件学习记录格式错误")
        if record.get("sourceId") not in (None, "", self.node["id"]):
            raise RuntimeError("平台返回的课件 ID 不一致")
        seconds = _seconds(record.get("studyDuration"))
        if seconds is None:
            raise RuntimeError("平台累计学习时长缺失或无效，不能按零秒补时")
        completed = self.completed_hint or _completed(record.get("speed"))
        if completed:
            return StudyState(seconds, self.duration, self.duration, True, 100)
        speed = _seconds(record.get("speed"))
        if speed is None or speed > 100:
            raise RuntimeError("平台完成度缺失或无效")
        actual = _seconds(record.get("actualNum"))
        position = _seconds(record.get("lastNum"))
        if actual is None or position is None:
            raise RuntimeError("平台播放位置缺失或无效，不能猜测进度")
        return StudyState(seconds, min(self.duration, max(actual, position)), min(self.duration, position), False, speed)

    def _confirm(self, before, delta, actual, position):
        error = None
        for attempt in range(3):
            if attempt:
                time.sleep(0.25)
            try:
                current = self._read_state()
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
        before = self.state
        position = min(self.duration, self.initial.position + self.elapsed)
        if self.duration - position < EPSILON:
            position = self.duration
        actual = max(before.actual, self.initial.actual, position)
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
        if self.custom_target:
            delta = min(delta, math.ceil(max(0, self.target - self.state.seconds)))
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
                    self.logger.info(
                        f"⏱️ {self.node.get('name') or '媒体'} | 平台累计 {format_seconds(self.state.seconds)} | "
                        f"目标 {format_seconds(self.target)}"
                    )
                    last_log = now
            if not self.custom_target and not self.state.completed:
                raise RuntimeError("平台时长已回读，但尚未确认完成度 100%，请核对官网记录")
            return self.state
        except KeyboardInterrupt:
            self.elapsed = time.monotonic() - started
            delta = self._delta()
            if self._pending:
                self.logger.warning("计时已停止；最后一次上报结果未确认，重跑将先读取平台记录。")
            elif delta:
                try:
                    self._send(delta)
                    self.logger.info(f"计时已停止，平台累计已确认 {format_seconds(self.state.seconds)}；下次继续补差额。")
                except Exception as error:
                    self.logger.warning(f"计时已停止，末段保存未确认：{error}")
            raise
