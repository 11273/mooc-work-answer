"""核对平台记录的学习时长，不根据客户端提交值推算计时结果。"""
import math

from base.util import parse_duration


def _seconds(value):
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        return parse_duration(value, precise=True)
    except (TypeError, ValueError, OverflowError):
        return None


def _completed(speed):
    try:
        number = float(speed)
        return math.isfinite(number) and number >= 100
    except (TypeError, ValueError):
        return False


def format_seconds(value, *, compact=False):
    if value is None:
        return "未知"
    hours, remainder = divmod(int(value), 3600)
    minutes, seconds = divmod(remainder, 60)
    clock = f"{hours:02}:{minutes:02}:{seconds:02}"
    if compact:
        return clock
    label = f"{value:.3f}".rstrip("0").rstrip(".")
    return f"{clock}（{label} 秒）"


def media_target_seconds(duration):
    """官网以 Math.round 上报整秒，小数媒体时长按同一规则比较。"""
    return max(1, math.floor(duration + 0.5))


def summarize_study_time(rows):
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("平台学习时长列表格式错误")
    details = []
    for row in rows:
        details.append({
            "name": row.get("cellName") or row.get("name") or "未知课件",
            "source_id": row.get("sourceId") or row.get("coursewareId") or row.get("cellId") or row.get("id"),
            "completed": _completed(row.get("speed")),
            "recorded_seconds": _seconds(row.get("studyDurations")),
            "video_seconds": _seconds(row.get("videoTime")),
        })
    recorded = [row["recorded_seconds"] for row in details if row["recorded_seconds"] is not None]
    videos = [row for row in details if row["video_seconds"] is not None and row["video_seconds"] > 0]
    known_videos = [row for row in videos if row["recorded_seconds"] is not None]
    short_videos = [row for row in known_videos if row["completed"]
                    and row["recorded_seconds"] < media_target_seconds(row["video_seconds"])]
    video_seconds = sum(row["video_seconds"] for row in videos)
    video_recorded = sum(row["recorded_seconds"] for row in known_videos)
    return {
        "resources": len(details),
        "completed": sum(row["completed"] for row in details),
        "recorded_seconds": sum(recorded) if recorded or not details else None,
        "unknown_recorded_durations": len(details) - len(recorded),
        "videos": len(videos),
        "video_seconds": video_seconds,
        "video_recorded_seconds": video_recorded if known_videos or not videos else None,
        "video_recorded_ratio": video_recorded / video_seconds if videos and len(known_videos) == len(videos) else None,
        "completed_short_videos": len(short_videos),
        "short_video_examples": short_videos[:5],
        "details": details,
    }
