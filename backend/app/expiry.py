"""证书「有效期至」旧自由文本的时区解释规则（迁移核心，纯函数、可复现）。

迁移目标是把旧库中自由填写的 ``有效期至`` 文本，转换成*可按时区解释*的日期，
同时保证：

* 旧显示入口仍拿到原始文本（``raw`` 原样保留，空值就是空值）；
* 轮换策略等兼容调用与迁移后的结构化日期走同一套规则，前后对照指向同一到期日；
* 能解析的日期往返后仍是同一个到期日（``expiry_date`` 取文本自身日期）；
* 无法确认的文本一律标记为 ``unparseable`` / ``missing``，只保留原值与待核原因，
  绝不生成日期依据（``expiry_date`` / ``expires_at`` 为 ``None``）。

规则版本 ``tz-expiry-v1``：

1. 纯日期（``2026-12-31``、``2026/12/31``、``2026.12.31``、``2026年12月31日``）
   视为默认时区（``CERT_EXPIRY_TZ``，缺省 ``Asia/Shanghai``）中的一个整日，
   到期边界取当日 ``23:59:59``（证书当日结束前有效）；``expiry_date`` 即文本日期，
   保证往返不变。
2. 带时区偏移的日期时间（``2026-12-31T16:00:00+00:00``、``...Z``、
   ``2026-12-31 20:00:00+08:00``）保留绝对瞬间；``expiry_date`` 取*文本偏移所在
   日历日*（作者填写的到期日），另给默认时区投影日 ``zone_date`` 与 UTC 瞬间。
3. 不带偏移的日期时间按默认时区解释。
4. 空串/纯空白为 ``missing``；其它无法识别的文本为 ``unparseable``。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

RULE_VERSION = "tz-expiry-v1"
DEFAULT_TIMEZONE = os.environ.get("CERT_EXPIRY_TZ", "Asia/Shanghai")

_CN_DATE_RE = re.compile(
    r"^\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?\s*$"
)
_NUM_DATE_RE = re.compile(
    r"^\s*(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\s*$"
)
_CN_DATETIME_RE = re.compile(
    r"^\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日?[ T]?"
    r"(\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?\s*$"
)
_OFFSET_TAIL_RE = re.compile(r"[+-]\d{2}:?\d{2}$|Z$", re.IGNORECASE)


def rule_timezone(tz_name: str | None = None) -> timezone | ZoneInfo:
    """返回规则使用的解释时区。

    优先使用系统/tzdata 库的 IANA 时区；环境缺少时区数据（如 slim 镜像）时，
    对缺省的 Asia/Shanghai（自 1992 年起固定 +08:00）回退到固定偏移，
    保证迁移与比较在任何部署环境都可用、且规则结果确定。
    """
    name = tz_name or DEFAULT_TIMEZONE
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        if name == DEFAULT_TIMEZONE or name in ("Asia/Shanghai", "CST", "PRC", "China Standard Time"):
            return timezone(timedelta(hours=8))
        try:
            return ZoneInfo(DEFAULT_TIMEZONE)
        except (ZoneInfoNotFoundError, ValueError):
            return timezone(timedelta(hours=8))


def _iso(dt: datetime) -> str:
    """带偏移的 ISO-8601 字符串（秒精度，微秒非零时保留）。"""
    return dt.isoformat(timespec="seconds" if dt.microsecond == 0 else "microseconds")


@dataclass(frozen=True)
class ParsedExpiry:
    kind: str  # date | datetime | empty | unparseable
    raw: str
    written_date: date | None = None
    aware: datetime | None = None  # 带时区的到期瞬间（date 类为当日结束边界）
    offset_text: str | None = None

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "raw": self.raw,
            "written_date": self.written_date.isoformat() if self.written_date else None,
            "expires_at": _iso(self.aware) if self.aware else None,
            "offset": self.offset_text,
        }


def _build_date_boundary(day: date, tz: ZoneInfo) -> datetime:
    """纯日期的到期边界：解释时区当日 23:59:59（不含微秒）。"""
    return datetime.combine(day, time(23, 59, 59), tzinfo=tz)


def parse_expiry_text(raw: object, tz_name: str | None = None) -> ParsedExpiry:
    """把自由文本解析成结构化结果；不做任何“猜测性补全”。"""
    text = "" if raw is None else str(raw)
    stripped = text.strip()
    tz = rule_timezone(tz_name)

    if not stripped:
        return ParsedExpiry(kind="empty", raw=text)

    # 中文日期：2026年12月31日
    m = _CN_DATE_RE.match(stripped)
    if m:
        try:
            day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return ParsedExpiry(kind="unparseable", raw=text)
        boundary = _build_date_boundary(day, tz)
        return ParsedExpiry(
            kind="date", raw=text, written_date=day,
            aware=boundary, offset_text=_format_offset(boundary.utcoffset()),
        )

    # 数字纯日期：2026-12-31 / 2026/12/31 / 2026.12.31
    m = _NUM_DATE_RE.match(stripped)
    if m:
        try:
            day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return ParsedExpiry(kind="unparseable", raw=text)
        boundary = _build_date_boundary(day, tz)
        return ParsedExpiry(
            kind="date", raw=text, written_date=day,
            aware=boundary, offset_text=_format_offset(boundary.utcoffset()),
        )

    # 中文日期时间（不带偏移时按默认时区）
    m = _CN_DATETIME_RE.match(stripped)
    if m:
        try:
            dt = datetime(
                int(m.group(1)), int(m.group(2)), int(m.group(3)),
                int(m.group(4)), int(m.group(5)), int(m.group(6) or 0),
                int((m.group(7) or "0").ljust(6, "0")[:6]),
                tzinfo=tz,
            )
        except ValueError:
            return ParsedExpiry(kind="unparseable", raw=text)
        return ParsedExpiry(
            kind="datetime", raw=text, written_date=dt.date(),
            aware=dt, offset_text=_format_offset(dt.utcoffset()),
        )

    # ISO 风格日期时间：交给 fromisoformat（3.11 支持 Z 与多种偏移）
    candidate = stripped
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    # 兼容 2026-12-31 16:00:00+0000（无冒号偏移）
    candidate = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", candidate)
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError:
        dt = None
    if dt is not None:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        return ParsedExpiry(
            kind="datetime", raw=text, written_date=dt.date(),
            aware=dt, offset_text=_format_offset(dt.utcoffset()),
        )

    return ParsedExpiry(kind="unparseable", raw=text)


def _format_offset(offset: timedelta | None) -> str | None:
    if offset is None:
        return None
    total = int(offset.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    hours, rem = divmod(total, 3600)
    minutes = rem // 60
    return f"{sign}{hours:02d}:{minutes:02d}"


def _coerce_now(now: object, tz: ZoneInfo) -> datetime:
    """把 now 入参（ISO 字符串/date/datetime/None）归一为带时区 datetime。"""
    if now is None:
        return datetime.now(tz)
    if isinstance(now, datetime):
        return now if now.tzinfo else now.replace(tzinfo=tz)
    if isinstance(now, date):
        return datetime.combine(now, time(12, 0), tzinfo=tz)
    text = str(now).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        parsed = datetime.strptime(text, "%Y-%m-%d")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def interpret_expiry(
    raw: object,
    *,
    now: object = None,
    tz_name: str | None = None,
    rule_version: str = RULE_VERSION,
) -> dict:
    """把旧文本解释为完整的迁移日期描述（JSON 安全字典）。

    ``now`` 仅用于附带当前比较快照；解释结果本身不依赖 now，保证可复现。
    """
    tz = rule_timezone(tz_name)
    parsed = parse_expiry_text(raw, tz_name)
    base = {
        "rule_version": rule_version,
        "tz": tz_name or DEFAULT_TIMEZONE,
        "raw": parsed.raw,
        "empty": parsed.kind == "empty",
        "parseable": parsed.kind in ("date", "datetime"),
        "kind": parsed.kind if parsed.kind in ("date", "datetime") else parsed.kind,
        "written_date": parsed.written_date.isoformat() if parsed.written_date else None,
        "expiry_date": parsed.written_date.isoformat() if parsed.written_date else None,
        "zone_date": None,
        "expires_at": None,
        "instant_utc": None,
        "offset": None,
        "reason": None,
    }

    if parsed.kind == "empty":
        base["status"] = "missing"
        base["reason"] = "旧库未填写有效期，缺少到期依据，等待管理员补报"
        base["comparison"] = compare_expiry(base, now=now, tz_name=tz_name)
        return base

    if parsed.kind == "unparseable" or parsed.aware is None:
        base["status"] = "unparseable"
        shown = parsed.raw if len(parsed.raw) <= 40 else parsed.raw[:40] + "…"
        base["reason"] = f"无法按日期规则解析旧值「{shown}」，保留原值且不得作为到期依据"
        base["comparison"] = compare_expiry(base, now=now, tz_name=tz_name)
        return base

    aware = parsed.aware
    base["status"] = "interpreted"
    base["offset"] = parsed.offset_text
    base["expires_at"] = _iso(aware)
    base["instant_utc"] = aware.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    base["zone_date"] = aware.astimezone(tz).date().isoformat()

    base["comparison"] = compare_expiry(base, now=now, tz_name=tz_name)
    return base


def compare_expiry(
    interpretation: dict,
    *,
    now: object = None,
    tz_name: str | None = None,
) -> dict:
    """按解释规则做有效期比较；无日期依据时返回 ``comparable=False``。"""
    tz = rule_timezone(tz_name or interpretation.get("tz"))
    now_dt = _coerce_now(now, tz)
    now_date = now_dt.date()

    if not interpretation.get("parseable"):
        return {
            "comparable": False,
            "state": "unknown",
            "reason": interpretation.get("reason") or "缺少可解释的有效期日期",
            "now": _iso(now_dt),
            "now_date": now_date.isoformat(),
            "expiry_date": interpretation.get("expiry_date"),
            "days_remaining": None,
        }

    expires_at_text = interpretation.get("expires_at")
    expires_dt = datetime.fromisoformat(expires_at_text)
    if expires_dt.tzinfo is None:
        expires_dt = expires_dt.replace(tzinfo=tz)
    expiry_zone_date = expires_dt.astimezone(tz).date()

    # 日历天数差（按解释时区的到期日与今天），便于清单展示。
    days_remaining = (expiry_zone_date - now_date).days
    # 时刻比较：到期边界之后即过期（纯日期边界为当日 23:59:59）。
    state = "expired" if now_dt > expires_dt else "valid"
    return {
        "comparable": True,
        "state": state,
        "now": _iso(now_dt),
        "now_date": now_date.isoformat(),
        "expiry_date": interpretation.get("expiry_date"),
        "zone_date": expiry_zone_date.isoformat(),
        "expires_at": interpretation.get("expires_at"),
        "days_remaining": days_remaining,
        "basis": "end-of-day" if interpretation.get("kind") == "date" else "stated-instant",
    }


def reproduce_interpretation(
    raw: object,
    snapshot: dict | None = None,
    *,
    rule_version: str = RULE_VERSION,
    tz_name: str | None = None,
    now: object = None,
) -> dict:
    """用「原值 + 规则版本」重新解释，并与已保存的采用快照逐项核对。

    轮换已办记录按实际采用值重查时调用：输入原值、采用值快照与解释规则，
    输出可复现的解释以及与快照的差异（空差异即完全可复现）。
    """
    fresh = interpret_expiry(raw, now=now, tz_name=tz_name, rule_version=rule_version)
    canonical_fields = ("status", "parseable", "kind", "expiry_date", "zone_date",
                        "expires_at", "instant_utc", "offset", "reason")
    diffs: list[dict] = []
    if snapshot:
        for field in canonical_fields:
            old = snapshot.get(field)
            new = fresh.get(field)
            # 比较时忽略快照里可能携带的 comparison（依赖 now），只比解释本体。
            if old != new:
                diffs.append({"field": field, "snapshot": old, "recomputed": new})
    return {
        "rule_version": rule_version,
        "raw": fresh["raw"],
        "recomputed": {k: fresh[k] for k in canonical_fields},
        "comparison": fresh.get("comparison"),
        "snapshot_present": snapshot is not None,
        "reproducible": not diffs,
        "diffs": diffs,
    }


def round_trip_same_date(raw: object, *, tz_name: str | None = None) -> bool:
    """往返不变性断言辅助：能解析的文本，迁移后 canonical 到期日与文本日期一致。"""
    interp = interpret_expiry(raw, tz_name=tz_name)
    if not interp["parseable"]:
        return False
    parsed = parse_expiry_text(raw, tz_name)
    return bool(parsed.written_date and interp["expiry_date"] == parsed.written_date.isoformat())
