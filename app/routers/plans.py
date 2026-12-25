"""計画、ソルバー実行とその結果、計画のライフサイクル（承認・破棄・複製）。

ボード表示・手動編集・比較・実績登録は app/routers/board.py。
"""
from datetime import date, datetime
from threading import Thread
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core import db as dbmod
from app.core.db import get_db
from app.core.timeutil import to_jst_naive
from app.engine.common.kpi_keys import normalize_kpis
from app.engine.solve import execute_run
from app.models.masters import Resource, Location, Worker
from app.models.transactions import (
    Order,
    Plan,
    PlanAssignment,
    PlanKpi,
    PlanViolation,
    RUN_STATUS_CANCELLED,
    RUN_STATUS_FAILED,
    RUN_STATUS_RUNNING,
    RUN_STATUS_SUCCEEDED,
    RUN_TYPE_FULL,
    RUN_TYPES,
    SolverRun,
    Task,
)
from app.routers.deps import current_user
from app.schemas.base import ApiModel, JstDatetime, coerce, schemas_for
from app.services.plan_lifecycle import approve_plan, copy_plan, discard_plan
from app.services.plan_service import create_plan, create_run, update_plan

PlanRead, _, _ = schemas_for(Plan)
RunRead, _, _ = schemas_for(SolverRun)
ViolationRead, _, _ = schemas_for(PlanViolation)

router = APIRouter(tags=["Plans"])


# 計画作成時に受け取る所属拠点・期間・計算条件。
class PlanCreateBody(ApiModel):
    # 取得・作成の対象となる拠点の識別番号。
    location_id: int
    start_at: datetime  # オフセットなしは拠点の現地時刻、ありは日本時間へ変換
    end_at: datetime
    # 日単位計画で参照する出荷基準日。片方でも未指定なら絞り込まない。
    order_reference_start_date: date | None = None
    order_reference_end_date: date | None = None
    # 画面で識別するための必須名。空欄・文字数・拠点内の重複はサービスで確認する。
    plan_name: str
    # 未指定時は拠点でIDが最小の計算設定を選ぶ。
    calculation_setting_id: int | None = None
    base_plan_id: int | None = None
    use_master_as_base: bool = True
    # 計画の備考。指定がなければ空欄のまま保存する。
    remarks: str | None = None


# 計画一覧から編集可能な項目だけを受け付ける。
class PlanUpdateBody(ApiModel):
    plan_name: str | None = None
    # 備考は全状態で更新でき、明示したNULLは内容の削除として扱う。
    remarks: str | None = None
    start_at: JstDatetime | None = None
    end_at: JstDatetime | None = None
    calculation_setting_id: int | None = None


# 計算種別と完了待機の指定。探索時間はサーバー共通設定で制御する。
class SolveBody(ApiModel):
    type: str = RUN_TYPE_FULL  # 全体計算 または 部分計算
    wait: bool = False  # 同期計算を指定した場合はリクエスト内で実行する。通常はバックグラウンドスレッドで即実行する


# 割付の表示に必要なオーダー・タスク・設備または作業者・日時。
class AssignmentView(ApiModel):
    assignment_id: int
    task_id: int
    order_id: int
    wbs_number: str | None = None
    task_name: str
    resource_id: int | None = None
    # 設備コードの代わりに表示する設備名。日単位計画ではNone。
    resource_name: str | None = None
    # 日単位計画で割り当てた作業者ID・作業者名。分単位計画ではNone。
    worker_id: int | None = None
    worker_name: str | None = None
    # 旧クライアント向けに先頭のIDと氏名も残す。
    worker_ids: list[int]
    worker_names: list[str]
    start_at: JstDatetime
    end_at: JstDatetime
    setup_minutes: int
    is_locked: bool
    source: str


# 計画を取得し、存在しない場合は見つからない理由を返す。
def _plan_or_404(db: Session, plan_id: int) -> Plan:
    plan = db.get(Plan, plan_id)
    if plan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Plan {plan_id} not found")
    return plan


@router.get("/plans", response_model=list[PlanRead])
def list_plans(
    # 取得・作成の対象となる拠点の識別番号。
    location_id: int | None = Query(None, alias="locationId"),
    plan_status: str | None = Query(None, alias="status"),
    db: Session = Depends(get_db),
):
    """?locationId=1&status=DRAFT,MASTER で絞り込む。"""
    stmt = select(Plan).order_by(Plan.StartAt.desc(), Plan.PlanID.desc())
    if location_id is not None:
        stmt = stmt.where(Plan.LocationID == location_id)
    if plan_status:
        stmt = stmt.where(Plan.Status.in_(plan_status.upper().split(",")))
    return db.scalars(stmt).all()


# 指定拠点の現地時刻を日本時間として保存して下書き計画を作成する。
@router.post("/plans", response_model=PlanRead, status_code=status.HTTP_201_CREATED)
def post_plan(body: PlanCreateBody, db: Session = Depends(get_db), user: str = Depends(current_user)):
    # 対象の拠点情報。現地時刻や既定設定の参照に使う。
    location = db.get(Location, body.location_id)
    if location is None:
        raise HTTPException(404, f"拠点 {body.location_id} が見つかりません")
    data = body.model_dump()
    data["start_at"] = to_jst_naive(body.start_at)
    data["end_at"] = to_jst_naive(body.end_at)
    return create_plan(db, user=user, **data)


# 指定した計画の情報を返す。
@router.get("/plans/{plan_id}", response_model=PlanRead)
def get_plan(plan_id: int, db: Session = Depends(get_db)):
    return _plan_or_404(db, plan_id)


# 計画名・備考は全状態で、期間・計算設定は下書きだけ更新する。
@router.patch("/plans/{plan_id}", response_model=PlanRead)
def patch_plan(plan_id: int, body: PlanUpdateBody, db: Session = Depends(get_db), user: str = Depends(current_user)):
    values = body.model_dump(exclude_unset=True)
    return update_plan(db, plan_id, values, user)


# リクエスト完了後も計算を継続できるよう、独立したDBセッションで実行する。
def _start_background_run(bind, run_id: int) -> None:
    factory = sessionmaker(bind=bind, expire_on_commit=False)

    def worker() -> None:
        with factory() as s:
            execute_run(s, run_id, factory)

    Thread(target=worker, daemon=True).start()


@router.post("/plans/{plan_id}/solve", response_model=RunRead, status_code=status.HTTP_202_ACCEPTED)
def post_solve(
    plan_id: int, body: SolveBody, response: Response,
    db: Session = Depends(get_db), user: str = Depends(current_user),
):
    """計算を「計算中」として登録し即開始する。`wait: true` の場合はリクエスト内で同期計算する。"""
    if body.type not in RUN_TYPES:
        raise HTTPException(422, "type は 全体計算 または 部分計算 を指定してください")
    run = create_run(db, _plan_or_404(db, plan_id), user, body.type)
    if body.wait:
        run = execute_run(db, run.RunID)
        response.status_code = status.HTTP_200_OK
    else:
        _start_background_run(db.get_bind(), run.RunID)
    return run


# 対象計画の計算実行履歴を返す。
@router.get("/plans/{plan_id}/solver-runs", response_model=list[RunRead])
def list_runs(plan_id: int, db: Session = Depends(get_db)):
    return db.scalars(select(SolverRun).where(SolverRun.PlanID == plan_id).order_by(SolverRun.RunID.desc())).all()


# 実行履歴から、指定された計算を取得する。
def _run_or_404(db: Session, run_id: int) -> SolverRun:
    run = db.get(SolverRun, run_id)
    if run is None:
        raise HTTPException(404, f"Solver run {run_id} not found")
    return run


def _run_read_with_progress(run: SolverRun):
    """画面への応答にだけ探索経過秒を加え、秒ごとのDB更新を避ける。"""
    payload = RunRead.model_validate(run)
    progress = run.ResultLogJSON or {}
    search_started = progress.get("searchStartedAtEpochSeconds")
    if run.Status == RUN_STATUS_RUNNING and progress.get("phase") == "SEARCHING" and search_started is not None:
        elapsed = max(0.0, time.time() - search_started, progress.get("wallTime") or 0.0)
        payload.ResultLogJSON = {**progress, "searchElapsedSeconds": round(elapsed, 1)}
    return payload


@router.get("/solver-runs/{run_id}", response_model=RunRead)
def get_run(run_id: int, db: Session = Depends(get_db)):
    """指定した計算実行を、取得時点の探索経過秒とともに返す。"""
    return _run_read_with_progress(_run_or_404(db, run_id))


@router.post("/solver-runs/{run_id}/cancel", response_model=RunRead)
def cancel_run(run_id: int, db: Session = Depends(get_db)):
    """計算中の実行を中止状態にし、数秒以内に停止してそれまでの最良解を残す。"""
    run = _run_or_404(db, run_id)
    if run.Status == RUN_STATUS_RUNNING:
        run.Status = RUN_STATUS_CANCELLED
        db.commit()
    return run


# 対象計画の割付と、表示に必要なタスク・設備・作業者情報を返す。
@router.get("/plans/{plan_id}/assignments", response_model=list[AssignmentView])
def list_assignments(plan_id: int, db: Session = Depends(get_db)):
    plan = _plan_or_404(db, plan_id)
    rows = db.execute(
        select(PlanAssignment, Task, Order, Resource)
        .join(Task, Task.TaskID == PlanAssignment.TaskID)
        .join(Order, Order.OrderID == Task.OrderID)
        .outerjoin(Resource, Resource.ResourceID == PlanAssignment.ResourceID)
        .where(PlanAssignment.PlanID == plan_id)
        .order_by(PlanAssignment.StartAt, PlanAssignment.AssignmentID)
    ).all()
    names = {w.WorkerID: w.WorkerName for w in db.scalars(
        select(Worker).where(Worker.LocationID == plan.LocationID)
    )} if any(a.worker_ids for a, *_ in rows) else {}
    return [
        AssignmentView(
            assignment_id=a.AssignmentID, task_id=t.TaskID, order_id=j.OrderID, wbs_number=j.WBSNumber,
            task_name=t.TaskName,
            resource_id=r.ResourceID if r else None, resource_name=r.ResourceName if r else None,
            worker_id=a.worker_ids[0] if a.worker_ids else None,
            worker_name=names.get(a.worker_ids[0]) if a.worker_ids else None,
            worker_ids=list(a.worker_ids), worker_names=[names.get(wid, f"#{wid}") for wid in a.worker_ids],
            start_at=a.StartAt, end_at=a.EndAt, setup_minutes=a.SetupMinutes,
            is_locked=a.IsLocked, source=a.Source,
        )
        for a, t, j, r in rows
    ]


# 対象計画の評価値を項目名でまとめて返す。
@router.get("/plans/{plan_id}/kpis", response_model=dict[str, float])
def get_kpis(plan_id: int, db: Session = Depends(get_db)):
    _plan_or_404(db, plan_id)
    # DBの移行前でも、日本語キーで評価値を返す。
    return normalize_kpis({k.KpiKey: coerce(k.KpiValue) for k in db.scalars(select(PlanKpi).where(PlanKpi.PlanID == plan_id))})


# 対象計画で検出した制約違反を返す。
@router.get("/plans/{plan_id}/violations", response_model=list[ViolationRead])
def get_violations(plan_id: int, db: Session = Depends(get_db)):
    _plan_or_404(db, plan_id)
    return db.scalars(
        select(PlanViolation).where(PlanViolation.PlanID == plan_id).order_by(PlanViolation.Severity, PlanViolation.ViolationID)
    ).all()


# ---------------------------------------------------------------- ライフサイクル（フェーズ3）
class ApproveBody(ApiModel):
    force: bool = False  # 必須制約の違反があっても承認する


# 計画を複製するときの名称。
class CopyBody(ApiModel):
    plan_name: str | None = None


@router.post("/plans/{plan_id}/approve", response_model=PlanRead)
def post_approve(plan_id: int, body: ApproveBody | None = None,
                 db: Session = Depends(get_db), user: str = Depends(current_user)):
    """下書きをマスタにする。重なる既存のマスタは置換済（SUPERSEDED）または破棄（DISCARDED）になる。"""
    return approve_plan(db, _plan_or_404(db, plan_id), user, force=bool(body and body.force))


@router.post("/plans/{plan_id}/discard", response_model=PlanRead)
def post_discard(plan_id: int, db: Session = Depends(get_db), user: str = Depends(current_user)):
    """下書きを破棄する。"""
    return discard_plan(db, _plan_or_404(db, plan_id), user)


@router.post("/plans/{plan_id}/copy", response_model=PlanRead, status_code=status.HTTP_201_CREATED)
def post_copy(plan_id: int, body: CopyBody | None = None,
              db: Session = Depends(get_db), user: str = Depends(current_user)):
    """割付ごと複製した新しい下書きを作る（what-if 用）。"""
    return copy_plan(db, _plan_or_404(db, plan_id), user, body.plan_name if body else None)


@router.get("/solver-runs/{run_id}/events")
def run_events(run_id: int):
    """計算の進捗を Server-Sent Events で送る。完了・失敗・キャンセルで終了する。

    ストリームはリクエストより長く続くため、DB セッションは generator 内で開く。
    """
    # 計算の状態が完了するまで、進捗をイベントとして順に返す。
    def stream():
        last = None
        while True:
            with dbmod.SessionLocal() as s:
                run = s.get(SolverRun, run_id)
                if run is None:
                    yield 'event: error\ndata: {"message": "not found"}\n\n'
                    return
                payload = _run_read_with_progress(run).model_dump_json(by_alias=True)
                done = run.Status in (RUN_STATUS_SUCCEEDED, RUN_STATUS_FAILED, RUN_STATUS_CANCELLED)
            if payload != last:
                yield f"data: {payload}\n\n"
                last = payload
            if done:
                return
            time.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
