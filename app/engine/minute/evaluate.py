"""分単位スケジュールを Problem と照合して検証し、KPI を算出する（純粋 Python）。

毎回の計算後（KPI と課題一覧）と、手動のドラッグ＆ドロップを
保存する前の検証に使う。
"""
from collections import defaultdict
from heapq import heappop, heappush
from itertools import pairwise

from app.engine.common.result import SAssignment, Violation
from app.engine.minute.format import fmt, fmt_duration
from app.engine.minute.problem import Problem
from app.engine.minute.weekdays import check_weekday_restrictions

__all__ = ["SAssignment", "Violation", "check_schedule", "compute_kpis", "order_finishes"]


# タスクの開始から終了までが、一つの稼働時間帯に収まるか判定する。
def _inside(windows: list[tuple[int, int]], s: int, e: int) -> bool:
    return any(ws <= s and e <= we for ws, we in windows)


# 割付と計算条件を照合し、未割付・時間帯・順序・納期などの違反を返す。
def check_schedule(problem: Problem, assignments: list[SAssignment]) -> list[Violation]:
    out: list[Violation] = []
    by_task = {a.task_id: a for a in assignments}
    tasks = problem.tasks

    # 未割付のタスク
    for t in tasks.values():
        if t.id not in by_task:
            out.append(Violation("HARD", "UNSCHEDULED", f"{t.name}（タスク {t.id}）が未割付です", task_id=t.id))

    for a in assignments:
        t = tasks.get(a.task_id)
        if t is None:
            continue
        res = problem.resources.get(a.resource_id)
        if a.locked:
            continue  # ロック済みのタスクはそのまま受け入れる
        if not any(o.resource_id == a.resource_id for o in t.options):
            out.append(Violation("HARD", "NOT_ELIGIBLE", f"{t.name} は {res.name if res else a.resource_id} で実行できません", task_id=t.id))
        if res and not _inside(res.windows, a.start, a.end):
            out.append(Violation("HARD", "OUTSIDE_CALENDAR", f"{t.name} が {res.name} の稼働時間外です（{fmt(problem, a.start)}）", task_id=t.id))
        if a.start < t.release:
            out.append(Violation("HARD", "BEFORE_RELEASE", f"{t.name} が着手可能日時 {fmt(problem, t.release)} より前に開始しています", task_id=t.id))

    # 設備ごとの同時作業数を確認する。段取り時間も設備の占有として扱う。
    per_res: dict[int, list[SAssignment]] = defaultdict(list)
    for a in assignments:
        per_res[a.resource_id].append(a)
    for rid, records in per_res.items():
        res = problem.resources.get(rid)
        if res is None:
            continue
        if res.capacity > 1:
            # 終了時刻を小さい順に取り出し、各作業の占有開始時点で重複数を数える。
            active_ends: list[int] = []
            for cur in sorted(records, key=lambda a: (a.start - a.setup, a.task_id)):
                occupied_start = cur.start - cur.setup
                # 終了と開始が同時の作業は重複に含めない。
                while active_ends and active_ends[0] <= occupied_start:
                    heappop(active_ends)
                if len(active_ends) >= res.capacity:
                    out.append(Violation(
                        "HARD", "OVERLAP",
                        f"{res.name} で {fmt(problem, occupied_start)} に同時作業数の上限 {res.capacity} 件を超えています"
                        f"（同時 {len(active_ends) + 1} 件）",
                        task_id=cur.task_id,
                    ))
                heappush(active_ends, cur.end)
            # 順序依存の段取り替え検証は、自動計算と同じく同時作業数1の設備に限定する。
            continue
        records.sort(key=lambda x: x.start)
        for prev, cur in pairwise(records):
            if cur.start - cur.setup < prev.end:
                out.append(Violation("HARD", "OVERLAP", f"{res.name} で {fmt(problem, cur.start)} にタスクが重なっています", task_id=cur.task_id))
        # 連続するタスク間の段取り替えチェック
        for co in problem.changeovers:
            if rid not in co.resource_ids:
                continue
            for prev, cur in pairwise(records):
                pv = tasks[prev.task_id].product_process_id if prev.task_id in tasks else None
                cv = tasks[cur.task_id].product_process_id if cur.task_id in tasks else None
                if pv is None or cv is None:
                    continue
                need, forbidden = co.lookup(pv, cv)
                if forbidden:
                    out.append(Violation("HARD", "FORBIDDEN_SEQUENCE", f"{res.name}: {tasks[prev.task_id].name}→{tasks[cur.task_id].name} の順序は禁止されています", task_id=cur.task_id))
                elif cur.start - prev.end < need:
                    out.append(Violation("HARD", "SETUP_TOO_SHORT", f"{res.name}: {tasks[prev.task_id].name}→{tasks[cur.task_id].name} の段取りに {need}分必要です", task_id=cur.task_id))

    # 依存関係
    for d in problem.dependencies:
        p, s = by_task.get(d.pred), by_task.get(d.succ)
        if p is None or s is None:
            continue
        ref = {"FS": (p.end, s.start), "SS": (p.start, s.start), "FF": (p.end, s.end), "SF": (p.start, s.end)}[d.type]
        gap = ref[1] - ref[0]
        if gap < d.lag:
            out.append(Violation("HARD", "DEPENDENCY", f"{tasks[d.succ].name} は {tasks[d.pred].name} の後 {d.lag}分以上空ける必要があります", task_id=d.succ))
        if d.max_lag is not None and gap > d.max_lag:
            out.append(Violation("HARD", "MAX_LAG", f"{tasks[d.succ].name} は {tasks[d.pred].name} の後 {d.max_lag}分以内に開始する必要があります", task_id=d.succ))

    # 自動計算と同じ工程の曜日設定で、手動変更後も検証する。
    out.extend(check_weekday_restrictions(problem, assignments))

    # オーダーの納期遅れ（計算設定に応じて HARD または SOFT）とタスク完了期限（SOFT）
    lateness_severity = "HARD" if problem.lateness_hard else "SOFT"
    for order_id, end, due in order_finishes(problem, by_task):
        if due is not None and end > due:
            order = problem.orders[order_id]
            out.append(Violation(lateness_severity, "LATE_ORDER", f"{order.no} が{fmt_duration(end - due)}遅れ（納期 {fmt(problem, due)}）", penalty=end - due))
    for t in tasks.values():
        a = by_task.get(t.id)
        if a and t.deadline is not None and a.end > t.deadline:
            out.append(Violation("SOFT", "LATE_TASK", f"{t.name} が期限を{fmt_duration(a.end - t.deadline)}超過", task_id=t.id, penalty=a.end - t.deadline))
    return out


def order_finishes(problem: Problem, by_task: dict[int, SAssignment]) -> list[tuple[int, int, int | None]]:
    """(order_id, 完了分, 納期分) を、割付済みタスクが 1 件以上あるオーダーについて返す。"""
    finish: dict[int, int] = {}
    for a in by_task.values():
        t = problem.tasks.get(a.task_id)
        if t:
            finish[t.order_id] = max(finish.get(t.order_id, a.end), a.end)
    return [(j, f, problem.orders[j].due if j in problem.orders else None) for j, f in finish.items()]


# 割付済みタスク数・未割付タスク数・遅れ・段取り時間・負荷率を集計する。
def compute_kpis(problem: Problem, assignments: list[SAssignment]) -> dict[str, float]:
    by_task = {a.task_id: a for a in assignments}
    finishes = order_finishes(problem, by_task)
    lateness = [max(0, f - d) for _, f, d in finishes if d is not None]
    working = sum(we - ws for r in problem.resources.values() for ws, we in r.windows)
    busy = sum(a.end - a.start for a in assignments)
    return {
        "割付済みタスク": float(len(by_task)),
        "未割付タスク": float(sum(1 for t in problem.tasks if t not in by_task)),
        "納期遅れ": float(sum(1 for x in lateness if x > 0)),
        "遅れ時間の合計": float(sum(lateness)),
        "最終完了": float(max((a.end for a in assignments), default=0)),
        "段取り時間": float(sum(a.setup for a in assignments)),
        "平均負荷率": round(100.0 * busy / working, 1) if working else 0.0,
    }
