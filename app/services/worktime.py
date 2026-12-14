"""稼働時間の計算（純粋関数、DB 非依存）。

`expand_working_time` は週次勤務（拠点の現地時間）と停止例外（日本時間）から、
重なりのない 日本時間の区間のソート済みリストを作る。スケジューリングエンジンでも使う。
"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from app.core.timeutil import to_jst_naive, weekday_number

Interval = tuple[datetime, datetime]  # 時差情報なしの日本時間、[開始, 終了)


# DBの勤務1行から取り出した、曜日と現地時刻の組合せ。
@dataclass(frozen=True)
class WorkSpec:
    day_of_week: int  # 0 = 日 … 6 = 土
    start: time
    end: time


# 稼働時間の例外（休日・停止、または例外稼働日・特別稼働）の日本時間の日時。
@dataclass(frozen=True)
class ExceptionSpec:
    start: datetime  # 時差情報なしの日本時間
    end: datetime  # 時差情報なしの日本時間
    is_working: bool = False  # False=例外休日・停止、True=例外稼働・特別稼働


# 重なる勤務時間や連続した勤務時間をまとめる。
def merge(intervals: list[Interval]) -> list[Interval]:
    out: list[Interval] = []
    for s, e in sorted(i for i in intervals if i[1] > i[0]):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


# 勤務時間から休日・停止時間を差し引く。
def subtract(intervals: list[Interval], holes: list[Interval]) -> list[Interval]:
    result: list[Interval] = []
    holes = merge(holes)
    for s, e in intervals:
        pieces = [(s, e)]
        for hs, he in holes:
            nxt: list[Interval] = []
            for ps, pe in pieces:
                if he <= ps or hs >= pe:
                    nxt.append((ps, pe))
                    continue
                if hs > ps:
                    nxt.append((ps, hs))
                if he < pe:
                    nxt.append((he, pe))
            pieces = nxt
        result.extend(pieces)
    return merge(result)


# 確認・計画期間からはみ出す部分を切り取る。
def clip(intervals: list[Interval], start: datetime, end: datetime) -> list[Interval]:
    return [(max(s, start), min(e, end)) for s, e in intervals if e > start and s < end]


# 2つの稼働区間リストの重なる区間（積集合）を求める。
def intersect(left: list[Interval], right: list[Interval]) -> list[Interval]:
    left = merge(left)
    right = merge(right)
    out: list[Interval] = []
    i, j = 0, 0
    while i < len(left) and j < len(right):
        s = max(left[i][0], right[j][0])
        e = min(left[i][1], right[j][1])
        if e > s:
            out.append((s, e))
        if left[i][1] < right[j][1]:
            i += 1
        else:
            j += 1
    return out


# 週次勤務を指定期間の各暦日へ展開する共通処理。
def _expand_weekly_base(work_rows: list[WorkSpec], start: datetime, end: datetime) -> list[Interval]:
    first_local = to_jst_naive(start).date()
    last_local = to_jst_naive(end).date()
    base: list[Interval] = []
    day = first_local
    while day <= last_local:
        for p in work_rows:
            if p.day_of_week != weekday_number(day):
                continue
            local_start = datetime.combine(day, p.start)
            local_end = datetime.combine(day, p.end)
            base.append((to_jst_naive(local_start), to_jst_naive(local_end)))
        day += timedelta(days=1)
    return base


# 週次勤務を実際の日付へ展開し、例外休日（除外）と例外稼働（追加）を反映する。
def expand_working_time(
    work_rows: list[WorkSpec],
    exceptions: list[ExceptionSpec],
    start: datetime,
    end: datetime,
    tz: str,
) -> list[Interval]:
    """`start` から `end` まで（時差情報なしの日本時間）の稼働区間（時差情報なしの日本時間）。"""
    base = _expand_weekly_base(work_rows, start, end)
    # 例外休日（is_working=False）を差し引き、例外稼働（is_working=True）を加算する。
    off_holes = [(x.start, x.end) for x in exceptions if not x.is_working]
    extra_work = [(x.start, x.end) for x in exceptions if x.is_working]
    working = subtract(base, off_holes)
    if extra_work:
        working = merge(working + extra_work)
    return clip(working, start, end)


# 拠点連動型（案A）で作業者の稼働区間を展開する。
# 拠点の例外稼働日は原則全作業者へ反映し、作業者個人の例外休日で除外できるようにする。
def expand_worker_working_time(
    worker_work_rows: list[WorkSpec],
    location_exceptions: list[ExceptionSpec],
    worker_exceptions: list[ExceptionSpec],
    start: datetime,
    end: datetime,
    tz: str,
) -> list[Interval]:
    """拠点の例外稼働・例外休日と、作業者個人の通常稼働・例外を合成した稼働区間を返す。"""
    base = _expand_weekly_base(worker_work_rows, start, end)
    # 1. 拠点の例外稼働日をベース稼働へ加算（特定土日などは原則全作業者を出勤可能とする）
    loc_extra = [(x.start, x.end) for x in location_exceptions if x.is_working]
    if loc_extra:
        base = merge(base + loc_extra)
    # 2. 拠点の例外休日と作業者個人の例外休日を差し引く
    off_holes = [
        (x.start, x.end) for x in location_exceptions if not x.is_working
    ] + [
        (x.start, x.end) for x in worker_exceptions if not x.is_working
    ]
    working = subtract(base, off_holes)
    # 3. 作業者個人の例外稼働を加算
    worker_extra = [(x.start, x.end) for x in worker_exceptions if x.is_working]
    if worker_extra:
        working = merge(working + worker_extra)
    return clip(working, start, end)


def gaps(windows: list[tuple[int, int]], horizon: int) -> list[tuple[int, int]]:
    """稼働枠（分）の補集合 = 0..horizon の非稼働区間（分）。"""
    out, cursor = [], 0
    for s, e in sorted(windows):
        s, e = max(0, s), min(horizon, e)
        if s > cursor:
            out.append((cursor, s))
        cursor = max(cursor, e)
    if cursor < horizon:
        out.append((cursor, horizon))
    return out
