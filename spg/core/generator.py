"""Password generators: random (CSPRNG), pronounceable passphrase, PIN and mouse-entropy pool."""

from __future__ import annotations

import hashlib
import hmac
import math
import os
import secrets
import string
import struct
import time
from dataclasses import dataclass

from . import debug_log

# ── 字符集（值对外可见，修改会影响既有密码与测试） ──────────
UPPER = string.ascii_uppercase
LOWER = string.ascii_lowercase
DIGITS = string.digits
SYMBOLS = "!@#$%^&*()-_=+[]{};:,.<>?/~"
AMBIGUOUS = set("0OoIl1|")

# 易记口语音节表
_CONS = "bcdfghjkmnprstvwz"
_VOW = "aeiou"

# ── 长度限制 ─────────────────────────────────────────────
MIN_PASSWORD_LENGTH = 4
MAX_PASSWORD_LENGTH = 256
MIN_PIN_LENGTH = 4
MAX_PIN_LENGTH = 32
MIN_PASSPHRASE_WORDS = 2
MAX_PASSPHRASE_WORDS = 12

# 口令附加数字的取值范围 [0, NUMBER_SUFFIX_MAX)
NUMBER_SUFFIX_MAX = 100
_WORD_SYLLABLE_COUNTS = (2, 3)

# 鼠标熵池
DEFAULT_TARGET_BITS = 320
_ENTROPY_SALT_BYTES = 16
_ENTROPY_SEED_BYTES = 32
_ENTROPY_COUNTER_BYTES = 8
_ENTROPY_DRAW_BYTES = 2
_ENTROPY_DRAW_SPACE = 65536  # 拒绝采样窗口，避免取模偏差

# 形如递增/递减直线或全部相同的弱 PIN
_WEAK_PIN_RUNS = ("01234567890123456789", "98765432109876543210")

_rng = secrets.SystemRandom()


def _clamp(value: int, low: int, high: int) -> int:
    """把数值限制在 [low, high] 区间内。"""
    return max(low, min(int(value), high))


def _log_generation(action: str, started: float, result: str, **fields) -> None:
    """在调试模式下记录一次生成事件（自动附带耗时与结果）。"""
    if not debug_log.is_enabled():
        return
    debug_log.log(
        "GEN",
        action,
        **fields,
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
        result=result,
    )


@dataclass
class PasswordOptions:
    """随机密码的字符构成与长度选项。"""

    length: int = 16
    upper: bool = True
    lower: bool = True
    digits: bool = True
    symbols: bool = True
    exclude_ambiguous: bool = False
    custom: str = ""
    exclude: str = ""

    def groups(self) -> list[str]:
        """返回参与生成的字符组：剔除排除项、去重、丢弃空组。"""
        selected = (
            (UPPER, self.upper),
            (LOWER, self.lower),
            (DIGITS, self.digits),
            (SYMBOLS, self.symbols),
            (self.custom, bool(self.custom)),
        )
        banned = set(self.exclude) | (AMBIGUOUS if self.exclude_ambiguous else set())
        seen: set[str] = set()
        out: list[str] = []
        for group, enabled in selected:
            if not enabled:
                continue
            filtered = "".join(dict.fromkeys(c for c in group if c not in banned and c not in seen and not c.isspace()))
            seen.update(filtered)
            if filtered:
                out.append(filtered)
        return out

    def charset(self) -> str:
        """返回全部可用字符拼接后的字符池。"""
        return "".join(self.groups())

    def entropy(self) -> float:
        """按当前字符池估算密码熵（比特）。"""
        n = len(self.charset())
        return self.length * math.log2(n) if n > 1 else 0.0


def _pick_group_chars(groups: list[str], length: int) -> list[str]:
    """每个字符组各取一个字符；组数超过长度时随机抽取子集。"""
    picked = groups if len(groups) <= length else _rng.sample(groups, length)
    return [secrets.choice(g) for g in picked]


def generate_password(opts: PasswordOptions) -> str:
    """使用 CSPRNG 生成随机密码，保证每个所选字符组至少出现一次。"""
    t0 = time.perf_counter()
    groups = opts.groups()
    if not groups:
        debug_log.log("GEN", "random_rejected_empty_charset", length=opts.length)
        raise ValueError("请至少选择一种字符类型")
    length = _clamp(opts.length, MIN_PASSWORD_LENGTH, MAX_PASSWORD_LENGTH)
    pool = "".join(groups)
    chars = _pick_group_chars(groups, length)
    chars += [secrets.choice(pool) for _ in range(length - len(chars))]
    _rng.shuffle(chars)
    result = "".join(chars)
    _log_generation(
        "random_password",
        t0,
        result,
        length=length,
        groups=len(groups),
        pool_size=len(pool),
        upper=opts.upper,
        lower=opts.lower,
        digits=opts.digits,
        symbols=opts.symbols,
        exclude_ambiguous=opts.exclude_ambiguous,
        entropy_bits=round(opts.entropy(), 2),
    )
    return result


def _is_weak_pin(pin: str) -> bool:
    """判断 PIN 是否过于简单（全部相同或包含连续递增/递减直线）。"""
    return len(set(pin)) <= 1 or any(pin in run for run in _WEAK_PIN_RUNS)


def generate_pin(length: int = 6) -> str:
    """使用 CSPRNG 生成数字 PIN，拒绝过于简单的形态。"""
    t0 = time.perf_counter()
    length = _clamp(length, MIN_PIN_LENGTH, MAX_PIN_LENGTH)
    attempts = 0
    while True:
        attempts += 1
        pin = "".join(secrets.choice(DIGITS) for _ in range(length))
        if not _is_weak_pin(pin):
            _log_generation("pin", t0, pin, length=length, attempts=attempts)
            return pin


# ── Pronounceable passphrase ──────────────────────────────────────
@dataclass
class PassphraseOptions:
    """易记口令的词数、分隔符与修饰选项。"""

    words: int = 4
    separator: str = "-"
    capitalize: bool = True
    number: bool = True

    def entropy(self) -> float:
        """按音节空间与附加数字估算口令熵（比特）。"""
        syl = len(_CONS) * len(_VOW)
        per_word = math.log2(syl ** 2 + syl ** 3)
        bits = self.words * per_word
        if self.number:
            bits += math.log2(NUMBER_SUFFIX_MAX * self.words)
        return bits


def _word() -> str:
    """生成一个可朗读的音节组合（2 或 3 个辅元音对）。"""
    return "".join(secrets.choice(_CONS) + secrets.choice(_VOW)
                   for _ in range(secrets.choice(_WORD_SYLLABLE_COUNTS)))


def generate_passphrase(opts: PassphraseOptions) -> str:
    """生成易记口令：可大写，并可在随机一个词后附加数字。"""
    t0 = time.perf_counter()
    n = _clamp(opts.words, MIN_PASSPHRASE_WORDS, MAX_PASSPHRASE_WORDS)
    words = [_word() for _ in range(n)]
    if opts.capitalize:
        words = [w.capitalize() for w in words]
    num_idx = -1
    if opts.number:
        num_idx = secrets.randbelow(n)
        words[num_idx] += str(secrets.randbelow(NUMBER_SUFFIX_MAX))
    result = opts.separator.join(words)
    _log_generation(
        "passphrase",
        t0,
        result,
        words=n,
        separator=repr(opts.separator),
        capitalize=opts.capitalize,
        number=opts.number,
        number_word_index=num_idx,
        entropy_bits=round(opts.entropy(), 2),
    )
    return result


# ── Mouse entropy pool ────────────────────────────────────────────
class EntropyPool:
    """Accumulates mouse-movement samples into a SHA-512 state.

    The final seed is always mixed with OS CSPRNG output, so the result is never
    weaker than a normal random password even if the mouse input is poor.
    """

    BITS_PER_SAMPLE = 2.0

    def __init__(self, target_bits: int = DEFAULT_TARGET_BITS):
        """创建熵池，收集到 target_bits 比特后即视为就绪。"""
        self.target_bits = target_bits
        self.reset()

    def reset(self) -> None:
        """重新用系统随机数初始化摘要状态并清空计数。"""
        self._h = hashlib.sha512(os.urandom(_ENTROPY_SALT_BYTES))
        self._last: tuple[int, int] | None = None
        self.samples = 0
        self.bits = 0.0

    def feed(self, x: int, y: int, t_ns: int | None = None) -> bool:
        """混入一次鼠标采样；位置未变化时返回 False。"""
        if self._last == (x, y):
            return False
        t = t_ns if t_ns is not None else time.perf_counter_ns()
        self._h.update(struct.pack("<qqq", int(x), int(y), int(t)))
        self._last = (x, y)
        self.samples += 1
        self.bits += self.BITS_PER_SAMPLE
        return True

    @property
    def progress(self) -> float:
        """熵收集进度，取值 0.0-1.0。"""
        return min(1.0, self.bits / self.target_bits)

    @property
    def ready(self) -> bool:
        """是否已收集到足够的熵。"""
        return self.bits >= self.target_bits

    def generate(self, length: int, charset: str) -> str:
        """由熵池（混合系统随机数）派生指定长度的密码。"""
        t0 = time.perf_counter()
        if not charset:
            debug_log.log("GEN", "entropy_rejected_empty_charset", length=length)
            raise ValueError("字符集不能为空")
        seed = hmac.new(os.urandom(_ENTROPY_SEED_BYTES), self._h.digest(), hashlib.sha512).digest()
        chars, blocks, rejected = _draw_uniform(seed, charset, length)
        result = "".join(chars)
        _log_generation(
            "entropy_password",
            t0,
            result,
            length=length,
            samples=self.samples,
            collected_bits=round(self.bits, 1),
            charset_size=len(charset),
            hmac_blocks=blocks,
            rejected_draws=rejected,
        )
        return result


def _draw_uniform(seed: bytes, charset: str, length: int) -> tuple[list[str], int, int]:
    """用 HMAC-SHA256 流加拒绝采样抽取字符，避免取模偏差。

    返回字符列表、消耗的 HMAC 块数与被拒绝的抽样次数。
    """
    n = len(charset)
    limit = _ENTROPY_DRAW_SPACE - (_ENTROPY_DRAW_SPACE % n)
    out: list[str] = []
    buf = b""
    counter = 0
    rejected = 0
    while len(out) < length:
        if len(buf) < _ENTROPY_DRAW_BYTES:
            buf += hmac.new(seed, counter.to_bytes(_ENTROPY_COUNTER_BYTES, "big"), hashlib.sha256).digest()
            counter += 1
        v = int.from_bytes(buf[:_ENTROPY_DRAW_BYTES], "big")
        buf = buf[_ENTROPY_DRAW_BYTES:]
        if v < limit:
            out.append(charset[v % n])
        else:
            rejected += 1
    return out, counter, rejected
