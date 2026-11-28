"""Password strength estimation with pattern penalties (repeats, sequences, keyboard walks, common passwords)."""

from __future__ import annotations

import math
import string
from dataclasses import dataclass

LEVELS = (
    ("极弱", "#EF4444"),
    ("弱", "#F97316"),
    ("中等", "#EAB308"),
    ("强", "#22C55E"),
    ("极强", "#10B981"),
)

COMMON = {
    "password", "passw0rd", "p@ssw0rd", "p@ssword", "123456", "1234567", "12345678", "123456789",
    "1234567890", "12345", "1234", "111111", "000000", "666666", "888888", "123123", "654321",
    "qwerty", "qwertyuiop", "asdfgh", "asdfghjkl", "zxcvbnm", "1qaz2wsx", "qazwsx", "abc123",
    "abcdef", "abcd1234", "admin", "administrator", "root", "welcome", "letmein", "iloveyou",
    "monkey", "dragon", "master", "sunshine", "princess", "football", "baseball", "superman",
    "batman", "shadow", "trustno1", "login", "test", "guest", "hello", "secret", "changeme",
    "woaini", "woaini1314", "5201314", "1314520", "aini1314", "qq123456", "a123456", "a12345678",
    "aa123456", "123qwe", "qwe123", "zaq12wsx", "computer", "internet", "starwars", "whatever",
}

_LEET = str.maketrans({"@": "a", "4": "a", "3": "e", "1": "i", "!": "i", "0": "o", "$": "s", "5": "s", "7": "t"})
_KEY_ROWS = ("`1234567890-=", "qwertyuiop[]\\", "asdfghjkl;'", "zxcvbnm,./")
_KEY_POS = {ch: (r, c) for r, row in enumerate(_KEY_ROWS) for c, ch in enumerate(row)}

# 判定为可预测过渡时的权重折扣
_WEIGHT_FULL = 1.0
_WEIGHT_REPEAT = 0.25
_WEIGHT_SEQUENCE = 0.35
_WEIGHT_KEYBOARD_WALK = 0.5

# 熵到等级的映射阈值（比特）
_LEVEL_THRESHOLDS = (28.0, 40.0, 60.0, 80.0)

# 字符池大小估算
_POOL_LOWER = 26
_POOL_UPPER = 26
_POOL_DIGIT = 10
_POOL_SYMBOL = 33   # string.punctuation + 空格
_POOL_NON_ASCII = 100
_POOL_MIN = 2

# 常见密码的熵上限（比特）
_COMMON_ENTROPY_CAP = 10.0

# 建议类提示的长度门槛
_MIN_RECOMMENDED_LENGTH = 12
_CHARSET_TIP_MAX_LENGTH = 20

# 评分区间
_SCORE_MIN = 1
_SCORE_MAX = 100

# 离线爆破速率（每秒 10^10 次猜测）与熵上限
_GUESSES_PER_SECOND = 1e10
_CRACK_ENTROPY_CAP = 1000.0

# 破解时长格式化单位
_SECONDS_PER_MINUTE = 60.0
_SECONDS_PER_HOUR = 3600.0
_SECONDS_PER_DAY = 86400.0
_DAYS_PER_YEAR = 365
_YEARS_PER_TEN_THOUSAND = 1e4
_YEARS_PER_HUNDRED_MILLION = 1e8

# 剥离首尾装饰字符后用于常见密码比对的核心部分
_STRIP_CHARS = "0123456789!@#$%^&*.?_-+= "

# 缺失字符类型提示用的字符类
_CHAR_CLASSES = (
    ("大写字母", string.ascii_uppercase),
    ("小写字母", string.ascii_lowercase),
    ("数字", string.digits),
    ("符号", string.punctuation),
)


@dataclass(frozen=True)
class Strength:
    """一次强度评估结果：评分、等级与可读信息。"""

    score: int          # 0-100
    level: int          # 0-4, -1 for empty
    label: str
    color: str
    entropy: float      # effective bits
    crack_time: str
    tips: tuple[str, ...] = ()


EMPTY = Strength(0, -1, "—", "#6B7280", 0.0, "—", ())


def _pool_size(pw: str) -> int:
    """按出现过的字符类型估算密码的字符池大小。"""
    size = 0
    if any(c in string.ascii_lowercase for c in pw):
        size += _POOL_LOWER
    if any(c in string.ascii_uppercase for c in pw):
        size += _POOL_UPPER
    if any(c in string.digits for c in pw):
        size += _POOL_DIGIT
    if any(c in string.punctuation or c == " " for c in pw):
        size += _POOL_SYMBOL
    if any(ord(c) > 127 for c in pw):
        size += _POOL_NON_ASCII
    return max(size, _POOL_MIN)


def _adjacent_on_keyboard(a: str, b: str) -> bool:
    """判断两个字符在键盘同一行上是否左右相邻。"""
    pa, pb = _KEY_POS.get(a), _KEY_POS.get(b)
    return bool(pa and pb and pa[0] == pb[0] and abs(pa[1] - pb[1]) == 1)


def _transition_weight(ch: str, prev: str | None) -> tuple[float, bool]:
    """返回 (权重, 是否命中规律)；命中规律时权重按类型折扣。"""
    if prev is None:
        return _WEIGHT_FULL, False
    if ch == prev:
        return _WEIGHT_REPEAT, True
    if ch.isalnum() and prev.isalnum() and abs(ord(ch) - ord(prev)) == 1:
        return _WEIGHT_SEQUENCE, True
    if _adjacent_on_keyboard(prev, ch):
        return _WEIGHT_KEYBOARD_WALK, True
    return _WEIGHT_FULL, False


def _weighted_length(pw: str) -> tuple[float, bool]:
    """逐字符累计权重，得到规律惩罚后的长度。"""
    eff = 0.0
    prev: str | None = None
    pattern = False
    for ch in pw.lower():
        weight, hit = _transition_weight(ch, prev)
        eff += weight
        pattern = pattern or hit
        prev = ch
    return eff, pattern


def _repeated_block_penalty(pw: str, eff: float) -> tuple[float, bool]:
    """整串由同一块重复构成（如 "abcabc"）时压低有效长度。"""
    n = len(pw)
    for block in range(1, n // 2 + 1):
        if n % block == 0 and pw == pw[:block] * (n // block):
            return min(eff, block + 1.0), True
    return eff, False


def _effective_length(pw: str) -> tuple[float, bool]:
    """Length weighted down for predictable transitions. Returns (length, has_pattern)."""
    eff, pattern = _weighted_length(pw)
    eff, repeated = _repeated_block_penalty(pw, eff)
    return eff, pattern or repeated


def _format_seconds(secs: float) -> str:
    """把秒数格式化为中文可读时长。"""
    if secs < 1:
        return "瞬间"
    if secs < _SECONDS_PER_MINUTE:
        return f"{secs:.0f} 秒"
    if secs < _SECONDS_PER_HOUR:
        return f"{secs / _SECONDS_PER_MINUTE:.0f} 分钟"
    if secs < _SECONDS_PER_DAY:
        return f"{secs / _SECONDS_PER_HOUR:.0f} 小时"
    if secs < _SECONDS_PER_DAY * _DAYS_PER_YEAR:
        return f"{secs / _SECONDS_PER_DAY:.0f} 天"
    years = secs / (_SECONDS_PER_DAY * _DAYS_PER_YEAR)
    if years < _YEARS_PER_TEN_THOUSAND:
        return f"{years:.0f} 年"
    if years < _YEARS_PER_HUNDRED_MILLION:
        return f"{years / _YEARS_PER_TEN_THOUSAND:.0f} 万年"
    return "上亿年"


def _crack_time(entropy: float) -> str:
    """按离线爆破速率估算破解耗时。"""
    secs = 2 ** min(entropy, _CRACK_ENTROPY_CAP) / 2 / _GUESSES_PER_SECOND
    return _format_seconds(secs)


def _is_common(pw: str) -> bool:
    """判断是否为常见密码（含去装饰与 leet 变体）。"""
    low = pw.lower()
    core = low.strip(_STRIP_CHARS)
    variants = (low, core, low.translate(_LEET), core.translate(_LEET))
    return any(v in COMMON for v in variants)


def _missing_classes(pw: str) -> list[str]:
    """返回密码中缺失的字符类型名称。"""
    return [name for name, chars in _CHAR_CLASSES if not any(c in chars for c in pw)]


def _tips(pw: str, is_common: bool, pattern: bool) -> list[str]:
    """汇总改进建议。"""
    tips: list[str] = []
    if is_common:
        tips.append("这是常见密码，极易被字典攻击猜中")
    if len(pw) < _MIN_RECOMMENDED_LENGTH:
        tips.append("建议长度至少 12 位")
    missing = _missing_classes(pw)
    if missing and len(pw) < _CHARSET_TIP_MAX_LENGTH:
        tips.append("可加入" + "、".join(missing))
    if pattern:
        tips.append("避免重复、连续或键盘相邻字符")
    return tips


def _level(entropy: float) -> int:
    """把熵映射到 0-4 的等级。"""
    return sum(1 for threshold in _LEVEL_THRESHOLDS if entropy >= threshold)


def evaluate(pw: str) -> Strength:
    """评估密码强度：有效熵、等级、破解耗时与改进建议。"""
    if not pw:
        return EMPTY
    eff, pattern = _effective_length(pw)
    entropy = eff * math.log2(_pool_size(pw))

    is_common = _is_common(pw)
    if is_common:
        entropy = min(entropy, _COMMON_ENTROPY_CAP)

    level = _level(entropy)
    label, color = LEVELS[level]
    return Strength(
        score=max(_SCORE_MIN, min(_SCORE_MAX, round(entropy))),
        level=level,
        label=label,
        color=color,
        entropy=round(entropy, 1),
        crack_time=_crack_time(entropy),
        tips=tuple(_tips(pw, is_common, pattern)),
    )
