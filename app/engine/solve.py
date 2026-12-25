"""ソルバー実行を 1 件、最後まで処理する: スナップショット → CP-SAT → 結果の書込み。

計画に書き込む結果:
  T_PlanAssignments  置換（ロック行は IsLocked / Source を保持）
  T_PlanKpis         置換
  T_PlanViolations   置換（納期遅れ、未割付タスク、ルール違反）
"""
import logging
import time
import traceback
from collections.abc import Callable, Iterable
from dataclasses import replace

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.timeutil import jst_now
from app.engine.calculation_log import CalculationInputs, SavedCalculation, write_calculation_log
from app.engine.common.result import SAssignment, Violation
from app.engine.day.evaluate import check_day_schedule, compute_day_kpis
from app.engine.day.problem import DayProblem
from app.engine.day.snapshot import build_day_problem
from app.engine.minute.evaluate import check_schedule, compute_kpis
from app.engine.minute.problem import Problem
from app.engine.minute.snapshot import build_problem
from app.models.masters import CalculationSetting
from app.models.transactions import (
    Plan,
    PlanAssignment,
    PlanKpi,
    PlanViolation,
    RUN_STATUS_CANCELLED,
    RUN_STATUS_FAILED,
    RUN_STATUS_RUNNING,
    RUN_STATUS_SUCCEEDED,
    SOLVER_STATUS_LABELS,
    SolverRun,
)

from app.services.plan_validation import lock_plan_location

# 下書きの割付を保持し、自動計算を促す案内。
DAILY_QUANTITY_RECALC_NOTICE = "日別上限を変更しました。既存の割付は保持しています。計画ボードで再計算してください。"
PROGRESS_EVERY_SEC = 1.0
CANCEL_CHECK_EVERY_SEC = 2.0


# 計画に紐づく計算設定から、日単位計算モード（TimeUnit == 'DAY'）か判定する。
def is_day_mode(db: Session, plan: Plan) -> bool:
    setting = db.get(CalculationSetting, plan.CalculationSettingID)
    return bool(setting and setting.TimeUnit == "DAY")


# T_PlanKpis と T_PlanViolations の置換処理を分単位・日単位の両モードで共用する。
def _replace_evaluation(
    db: Session, plan: Plan, kpis: dict[str, float], violations: list[Violation], user: str
) -> None:
    db.execute(delete(PlanKpi).where(PlanKpi.PlanID == plan.PlanID))
    for key, value in kpis.items():
        db.add(PlanKpi(PlanID=plan.PlanID, KpiKey=key, KpiValue=value))

    db.execute(delete(PlanViolation).where(PlanViolation.PlanID == plan.PlanID))
    for v in violations:
        db.add(PlanViolation(
            PlanID=plan.PlanID, TaskID=v.task_id, Severity=v.severity,
            Penalty=v.penalty, Message=v.message[:500], CreatedBy=user,
        ))


def write_results(
    db: Session, plan: Plan, problem: Problem | DayProblem, assignments: list[SAssignment], user: str
) -> SavedCalculation:
    """両モードの割付を同じ手順で保存し、保存に使った値をレビュー用ログに返す。"""
    # 現計画を優先し、なければ元計画のロック情報を引き継ぐ。
    def rows_of(plan_id: int | None) -> dict[int, PlanAssignment]:
        if plan_id is None:
            return {}
        return {a.TaskID: a for a in db.scalars(select(PlanAssignment).where(PlanAssignment.PlanID == plan_id))}

    own, base = rows_of(plan.PlanID), rows_of(plan.BasePlanID)
    db.execute(delete(PlanAssignment).where(PlanAssignment.PlanID == plan.PlanID))
    db.flush()
    saved_rows = []
    for a in assignments:
        prev = own.get(a.task_id) or base.get(a.task_id)
        locked = bool(prev and prev.IsLocked)
        # 手動タスクは計算中に位置を保持しても、画面上の固定と登録元は元の値を保つ。
        keep_source = locked or problem.tasks[a.task_id].product_process_id is None
        row = {
            "PlanID": plan.PlanID, "TaskID": a.task_id, "ResourceID": a.resource_id,
            "IsLocked": locked, "Source": prev.Source if keep_source and prev else "SOLVER",
        }
        if isinstance(problem, DayProblem):
            row.update(
                StartAt=problem.day_to_start_dt(a.start),
                EndAt=problem.day_to_end_dt(a.end), SetupMinutes=0,
            )
        else:
            row.update(StartAt=problem.to_dt(a.start), EndAt=problem.to_dt(a.end), SetupMinutes=a.setup)
        if isinstance(problem, DayProblem) and not a.worker_ids:
            raise ValueError(f"タスク {a.task_id} の日単位割付には担当者が必要です")
        db.add(PlanAssignment(**row, worker_ids=a.worker_ids, CreatedBy=user))
        saved_rows.append({**row, "WorkerIDs": list(a.worker_ids)})

    if isinstance(problem, DayProblem):
        kpis, violations = write_day_evaluation(db, plan, problem, assignments, user, recalculated=True)
    else:
        kpis, violations = write_evaluation(db, plan, problem, assignments, user)
    return SavedCalculation(saved_rows, kpis, violations)


def write_evaluation(
    db: Session, plan: Plan, problem: Problem, assignments: list[SAssignment], user: str
) -> tuple[dict[str, float], list[Violation]]:
    """KPI と違反を計算し直して T_PlanKpis / T_PlanViolations を置き換える。

    課題一覧にはロック済みの割付も含めてすべての問題を載せる（計画者が非稼働時間に
    置いたロックタスクなども見えるようにする）。
    """
    checked = [replace(a, locked=False) for a in assignments]
    kpis, violations = compute_kpis(problem, checked), check_schedule(problem, checked)
    _replace_evaluation(db, plan, kpis, violations, user)
    return kpis, violations


# 保存済みの日時を日単位計算に使う稼働日番号へ変換する。
def day_assignments_from_rows(problem: DayProblem, rows: Iterable[PlanAssignment]) -> list[SAssignment]:
    assignments: list[SAssignment] = []
    for row in rows:
        start = problem.dt_to_day_idx(row.StartAt)
        end = problem.end_dt_to_day_idx(row.EndAt)
        if start is not None and end is not None:
            assignments.append(SAssignment(
                row.TaskID, row.ResourceID, start, end, 0, bool(row.IsLocked), worker_ids=row.worker_ids,
            ))
    return assignments


# 保存済みの割付を読み込み、割付自体を変更せず日単位の評価を更新する。
def refresh_day_plan_evaluation(
    db: Session, plan: Plan, user: str, *, daily_quantity_changed: bool = False,
) -> None:
    problem = build_day_problem(db, plan)
    rows = db.scalars(select(PlanAssignment).where(PlanAssignment.PlanID == plan.PlanID))
    assignments = day_assignments_from_rows(problem, rows)
    write_day_evaluation(db, plan, problem, assignments, user, daily_quantity_changed=daily_quantity_changed)


# 日次バケット方式の KPI と違反を再集計して T_PlanKpis / T_PlanViolations を置き換える。
def write_day_evaluation(
    db: Session, plan: Plan, problem: DayProblem, assignments: list[SAssignment], user: str,
    *, daily_quantity_changed: bool = False, recalculated: bool = False,
) -> tuple[dict[str, float], list[Violation]]:
    checked = [replace(a, locked=False) for a in assignments]
    kpis, violations = compute_day_kpis(problem, checked), check_day_schedule(problem, checked)
    # 手動編集等で評価し直しても、自動再計算が済むまで日別上限の案内を保持する。
    needs_recalc = daily_quantity_changed or (
        not recalculated and db.scalar(select(PlanViolation.PlanID).where(
            PlanViolation.PlanID == plan.PlanID, PlanViolation.Message == DAILY_QUANTITY_RECALC_NOTICE,
        ).limit(1)) is not None
    )
    _replace_evaluation(db, plan, kpis, violations, user)
    if needs_recalc:
        db.add(PlanViolation(PlanID=plan.PlanID, Severity="INFO", Message=DAILY_QUANTITY_RECALC_NOTICE, CreatedBy=user))
    return kpis, violations


def _progress_writer(factory: sessionmaker, run_id: int) -> Callable[[dict], None]:
    # 保存間隔を制限するため、直近に候補を報告した時刻を記録する。
    last = [0.0]

    def write(progress: dict) -> None:
        # 段階の切替はすぐ通知し、候補の更新だけ保存間隔を制限する。
        if "phase" not in progress:
            now = time.monotonic()
            if now - last[0] < PROGRESS_EVERY_SEC:
                return
            last[0] = now
        try:
            with factory() as s:
                run = s.get(SolverRun, run_id)
                if run is not None:
                    run.ResultLogJSON = {**(run.ResultLogJSON or {}), **progress}
                    s.commit()
        except Exception:
            logging.getLogger(__name__).exception("計算進捗を保存できませんでした。")

    return write


def _cancel_checker(factory: sessionmaker, run_id: int) -> Callable[[], bool]:
    last = [0.0]
    cancelled = [False]

    def check() -> bool:
        now = time.monotonic()
        if not cancelled[0] and now - last[0] >= CANCEL_CHECK_EVERY_SEC:
            last[0] = now
            with factory() as s:
                status = s.scalar(select(SolverRun.Status).where(SolverRun.RunID == run_id))
                cancelled[0] = status == RUN_STATUS_CANCELLED
        return cancelled[0]

    return check


def execute_run(db: Session, run_id: int, session_factory: sessionmaker | None = None) -> SolverRun:
    """登録済みの計算依頼（計算中）を同期で処理する。"""
    from app.engine.day.solver import solve_day_problem  # OR-Tools は計算時にのみ import する
    from app.engine.minute.solver import solve_problem

    factory = session_factory or sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    settings = get_settings()
    run_started = time.perf_counter()
    run = db.get(SolverRun, run_id)
    plan = db.get(Plan, run.PlanID)
    # 計算設定マスタの計算時間上限（分）を秒へ変換し、未取得時のみ環境既定値を使う。
    setting = db.get(CalculationSetting, plan.CalculationSettingID)
    time_limit_seconds = (
        setting.time_limit_seconds() if setting is not None else settings.solver_max_time_seconds
    )
    run.Status, run.StartAt = RUN_STATUS_RUNNING, run.StartAt or jst_now()
    started_at, run_type = run.StartAt, run.Type
    run.ResultLogJSON = {
        "timeLimitSeconds": time_limit_seconds,
        "relativeGapLimit": settings.solver_relative_gap_limit,
    }
    db.commit()
    calculation_inputs = CalculationInputs()
    saved = None
    result = None
    final_task_ids: set[int] = set()
    try:
        # 計算設定の時間単位に応じて、日次バケット方式と分単位方式を切り替える。
        inputs_started = time.perf_counter()
        if is_day_mode(db, plan):
            problem = build_day_problem(db, plan, run_type, calculation_inputs=calculation_inputs)
        else:
            problem = build_problem(db, plan, run_type, calculation_inputs=calculation_inputs)
        run.TaskCount = len(problem.tasks)
        run.ResultLogJSON = {**run.ResultLogJSON, "inputSeconds": round(time.perf_counter() - inputs_started, 3)}
        db.commit()
        on_progress = _progress_writer(factory, run_id)
        should_stop = _cancel_checker(factory, run_id)
        if isinstance(problem, DayProblem):
            result = solve_day_problem(
                problem,
                on_progress=on_progress,
                should_stop=should_stop,
                max_time_seconds=time_limit_seconds,
            )
        else:
            result = solve_problem(
                problem,
                on_progress=on_progress,
                should_stop=should_stop,
                max_time_seconds=time_limit_seconds,
            )
        on_progress({
            "phase": "FINALIZING",
            "wallTime": round(result.wall_time, 2),
            "solutions": result.solutions,
            "objective": result.objective,
        })
        save_started = time.perf_counter()
        if isinstance(problem, DayProblem):
            lock_plan_location(db, plan.LocationID)
            db.refresh(plan)
        db.refresh(run)
        feasible = result.status in ("OPTIMAL", "FEASIBLE")
        if feasible and isinstance(problem, DayProblem) and plan.Status != "DRAFT":
            # 中止後に承認された計画には、後から到着した割付結果を保存しない。
            feasible = False
            result.notes.append("下書きではない計画のため、既存の割付を保持しました。")
        if feasible and isinstance(problem, DayProblem) and run.Status == RUN_STATUS_CANCELLED:
            # 中止の受付から探索停止までに上限または作業負荷除外設定が変更されたときは、古い条件で得た解を保存しない。
            current = build_day_problem(db, plan, run_type)
            cap_exceptions_changed = any(
                {key: item.daily_quantity_exceptions for key, item in before.items() if item.daily_quantity_exceptions}
                != {key: item.daily_quantity_exceptions for key, item in after.items() if item.daily_quantity_exceptions}
                for before, after in ((problem.workers, current.workers), (problem.resources, current.resources))
            )
            cap_exclusions_changed = (
                {key: item.process_group_cap_exclusions for key, item in problem.workers.items() if item.process_group_cap_exclusions}
                != {key: item.process_group_cap_exclusions for key, item in current.workers.items() if item.process_group_cap_exclusions}
            )
            if cap_exceptions_changed or cap_exclusions_changed:
                feasible = False
                result.notes.append("計算中止後に日別上限または作業負荷除外設定が変更されたため、既存の割付を保持しました。")
        # 解がなかった場合や割付0件の解の場合に、前回の計画を消さない。
        if result.assignments:
            final_task_ids = {assignment.task_id for assignment in result.assignments}
        else:
            final_task_ids = set(db.scalars(
                select(PlanAssignment.TaskID).where(PlanAssignment.PlanID == run.PlanID)
            ))
        if feasible and (result.assignments or not final_task_ids):
            saved = write_results(db, plan, problem, result.assignments, run.RequestedBy)
            db.flush()
        retained = saved is None and bool(final_task_ids)
        scheduled = len(problem.tasks.keys() & final_task_ids)
        # 失敗理由のエラーメッセージはResultLogJSON内へ統合して記録する。
        error_message: str | None = None
        if run.Status == RUN_STATUS_CANCELLED:
            result.stop_reason = "CANCELLED"
        elif feasible:
            run.Status = RUN_STATUS_SUCCEEDED
        else:
            run.Status = RUN_STATUS_FAILED
            if result.stop_reason == "TIME_LIMIT":
                error_message = "時間内に実行可能解が得られませんでした。"
            else:
                reason = {
                    "UNKNOWN": "実行可能解が得られませんでした。",
                    "INFEASIBLE": "条件を満たす解が存在しません。",
                    "MODEL_INVALID": "計算モデルが不正です。",
                }.get(result.status, result.status)
                error_message = " ".join([reason, *result.notes])
        # CP-SATの終了ステータスは日本語ラベルへ変換して保存する。
        run.SolverStatus = SOLVER_STATUS_LABELS.get(result.status, result.status)
        # 計算エンジン（CP-SAT）の探索時間（wall_time）をミリ秒で記録する。
        run.CalculationTimeMs = int(round(result.wall_time * 1000))
        run.PenaltyTotal, run.PenaltyLower = result.objective, result.bound
        result_log = {
            **(run.ResultLogJSON or {}), "phase": "FINISHED", "wallTime": round(result.wall_time, 2),
            "objective": result.objective, "bound": result.bound,
            "modelSeconds": round(result.model_seconds, 3),
            "saveSeconds": round(time.perf_counter() - save_started, 3) if saved is not None else None,
            "firstSolutionSeconds": (
                round(result.first_solution_seconds, 3) if result.first_solution_seconds is not None else None
            ),
            "solutions": result.solutions,
            "stopReason": result.stop_reason, "relativeGap": result.relative_gap,
            "scheduled": scheduled, "unscheduled": len(problem.tasks) - scheduled,
            "solverScheduled": len(result.assignments),
            "resultSaved": saved is not None, "existingAssignmentsRetained": retained, "notes": result.notes,
        }
        if error_message:
            result_log["errorMessage"] = error_message
        run.ResultLogJSON = result_log
    except Exception:
        db.rollback()
        result = None
        run = db.get(SolverRun, run_id)
        run.Status = RUN_STATUS_FAILED
        run.ResultLogJSON = {
            **(run.ResultLogJSON or {}), "phase": "FINISHED", "errorMessage": traceback.format_exc()[-4000:],
        }
    ended_at = jst_now()
    run.EndAt = ended_at
    finished_status = run.Status
    completed_progress = dict(run.ResultLogJSON or {})
    commit_started = time.perf_counter()
    db.commit()
    # 完了結果は解の有無にかかわらず出力し、中止時は最良解が保存された実行だけを出力する。
    if result is not None and (finished_status != RUN_STATUS_CANCELLED or saved is not None):
        # 確定に要した時間はコミット後に取得できるため、ファイルへ記録する。
        completed_progress["commitSeconds"] = round(time.perf_counter() - commit_started, 3)
        completed_progress["totalSeconds"] = round(time.perf_counter() - run_started, 3)
        write_calculation_log(
            run_id, finished_status, started_at, ended_at, run_type, calculation_inputs, problem, result, saved,
            completed_progress, sorted(problem.tasks.keys() - final_task_ids),
        )
    return run
