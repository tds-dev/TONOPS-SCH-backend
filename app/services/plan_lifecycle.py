"""計画のライフサイクル: 承認・破棄・複製と、マスタ計画の割付の取得。

状態遷移（提案資料の版管理に準拠）:
  DRAFT ──承認──▶ MASTER
  DRAFT ──破棄──▶ DISCARDED
  MASTER ──新しい MASTER が重なる──▶ SUPERSEDED（新計画の開始より前に始まっていた場合。
          SupersededAt = 新計画の開始。それ以前の割付は引き続き有効）
                                   ▶ DISCARDED（新計画の開始以降に始まる場合。全面置換）

同一拠点で同じ時点を覆う MASTER は常に 1 つ。承認は拠点行をロックした
1 トランザクションで行う（同時承認を防ぐ）。
"""
from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.timeutil import jst_now
from app.engine.common.kpi_keys import normalize_kpis
from app.models.transactions import (
    Order,
    Plan,
    PlanAssignment,
    PlanKpi,
    PlanOrderRemark,
    PlanViolation,
    RUN_STATUS_RUNNING,
    SolverRun,
    Task,
)
from app.services.plan_validation import copy_plan_name, flush_named_plan, lock_plan_location, validate_plan_name

# 承認を妨げない必須違反（未割付は「計画に入らなかった」だけで、計画自体は実行可能）
NON_BLOCKING_HARD = {"UNSCHEDULED"}


# 下書き以外の計画に対する変更を拒否する。
def _require_draft(plan: Plan) -> None:
    if plan.Status != "DRAFT":
        raise HTTPException(status.HTTP_409_CONFLICT, f"下書きの計画のみ操作できます（現在: {plan.Status}）")


# 対象計画で実行中の計算要求を調べる。
def _active_run(db: Session, plan_id: int) -> int | None:
    return db.scalar(
        select(SolverRun.RunID).where(SolverRun.PlanID == plan_id, SolverRun.Status == RUN_STATUS_RUNNING)
    )


# 計画全体の割付を使い、承認を妨げる必須違反か判定する。
def blocks_plan_approval(violation: PlanViolation, assigned_task_ids: set[int]) -> bool:
    # 対象タスクが未割付の違反だけを承認の阻止対象から除く。
    return violation.Severity == "HARD" and (
        violation.TaskID is None or violation.TaskID in assigned_task_ids
    )


# 拠点内の計画状態と割付を確認し、対象計画をマスタ計画にする。
def approve_plan(db: Session, plan: Plan, user: str, force: bool = False) -> Plan:
    lock_plan_location(db, plan.LocationID)
    db.refresh(plan)
    _require_draft(plan)
    if _active_run(db, plan.PlanID):
        raise HTTPException(status.HTTP_409_CONFLICT, "計算中の計画は承認できません")
    # 全割付のタスクIDを一度だけ取得し、割付なしの拒否と違反判定で共通に使う。
    assigned_task_ids = set(db.scalars(select(PlanAssignment.TaskID).where(PlanAssignment.PlanID == plan.PlanID)))
    if not assigned_task_ids:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "割付のない計画は承認できません")
    blocking = db.scalars(
        select(PlanViolation).where(
            PlanViolation.PlanID == plan.PlanID,
            PlanViolation.Severity == "HARD",
        )
    ).all()
    # ボード表示と同じ関数で、実際に承認を妨げる違反だけを残す。
    blocking = [v for v in blocking if blocks_plan_approval(v, assigned_task_ids)]
    if blocking and not force:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            {"message": f"必須制約の違反が {len(blocking)} 件あります。force=true で承認できます",
             "violations": [v.Message for v in blocking[:20]]},
        )

    overlapping = db.scalars(
        select(Plan).where(
            Plan.LocationID == plan.LocationID,
            Plan.PlanID != plan.PlanID,
            Plan.Status == "MASTER",
            Plan.StartAt < plan.EndAt,
            Plan.EndAt > plan.StartAt,
        )
    ).all()
    for other in overlapping:
        if other.StartAt < plan.StartAt:
            other.Status, other.SupersededAt = "SUPERSEDED", plan.StartAt
        else:
            other.Status = "DISCARDED"
        other.UpdatedBy = user
    # 既に SUPERSEDED の計画も、新計画の開始以降は無効にする
    for old in db.scalars(
        select(Plan).where(
            Plan.LocationID == plan.LocationID, Plan.Status == "SUPERSEDED",
            Plan.SupersededAt > plan.StartAt, Plan.StartAt < plan.StartAt,
        )
    ):
        old.SupersededAt = plan.StartAt

    plan.Status, plan.ApprovedAt, plan.ApprovedBy, plan.UpdatedBy = "MASTER", jst_now(), user, user
    order_ids = select(Task.OrderID).join(PlanAssignment, PlanAssignment.TaskID == Task.TaskID).where(
        PlanAssignment.PlanID == plan.PlanID
    )
    db.execute(
        update(Order).where(Order.OrderID.in_(order_ids), Order.Status == "OPEN").values(Status="PLANNED", UpdatedBy=user)
    )
    db.commit()
    db.refresh(plan)
    return plan


# 下書きであることを確認して計画を破棄する。
def discard_plan(db: Session, plan: Plan, user: str) -> Plan:
    _require_draft(plan)
    if _active_run(db, plan.PlanID):
        raise HTTPException(status.HTTP_409_CONFLICT, "計算中の計画は破棄できません。先にキャンセルしてください")
    plan.Status, plan.UpdatedBy = "DISCARDED", user
    db.commit()
    db.refresh(plan)
    return plan


# 割付・評価値・違反を保持したまま、拠点内で重複しない名前の下書きへ複製する。
def copy_plan(db: Session, plan: Plan, user: str, name: str | None = None) -> Plan:
    """割付・KPI・違反ごと複製した新しい下書きを作る（what-if 用）。"""
    # 名前の指定がなければコピー名を自動生成し、指定がある場合は重複を拒否する。
    plan_name = copy_plan_name(db, plan.LocationID, plan.PlanName) if name is None else validate_plan_name(db, plan.LocationID, name)
    # 割付や評価値の複製先となる新しい下書き。
    new = Plan(
        LocationID=plan.LocationID,
        PlanName=plan_name, Status="DRAFT",
        StartAt=plan.StartAt, EndAt=plan.EndAt, CalculationSettingID=plan.CalculationSettingID,
        # コピー元と同じオーダーを参照できるよう、作成時の出荷日条件を引き継ぐ。
        OrderReferenceStartDate=plan.OrderReferenceStartDate, OrderReferenceEndDate=plan.OrderReferenceEndDate,
        BasePlanID=plan.BasePlanID, Remarks=plan.Remarks, CreatedBy=user,
        # コピーを繰り返した場合も、今回直接コピーした計画のIDを保存する。
        CopiedFromPlanID=plan.PlanID,
    )
    db.add(new)
    flush_named_plan(db, new)
    for a in db.scalars(select(PlanAssignment).where(PlanAssignment.PlanID == plan.PlanID)):
        db.add(PlanAssignment(
            PlanID=new.PlanID, TaskID=a.TaskID, ResourceID=a.ResourceID, worker_ids=a.worker_ids,
            StartAt=a.StartAt, EndAt=a.EndAt,
            SetupMinutes=a.SetupMinutes, IsLocked=a.IsLocked, Source=a.Source, CreatedBy=user,
        ))
    # 旧計画をコピーする場合も、新しい計画には日本語キーだけを保存する。
    kpis = normalize_kpis({k.KpiKey: k.KpiValue for k in db.scalars(select(PlanKpi).where(PlanKpi.PlanID == plan.PlanID))})
    for key, value in kpis.items():
        db.add(PlanKpi(PlanID=new.PlanID, KpiKey=key, KpiValue=value))
    for v in db.scalars(select(PlanViolation).where(PlanViolation.PlanID == plan.PlanID)):
        db.add(PlanViolation(
            PlanID=new.PlanID, TaskID=v.TaskID, Severity=v.Severity,
            Penalty=v.Penalty, Message=v.Message, CreatedBy=user,
        ))
    # 計画ボードのオーダー別備考も複製先へ引き継ぐ。
    for r in db.scalars(select(PlanOrderRemark).where(PlanOrderRemark.PlanID == plan.PlanID)):
        db.add(PlanOrderRemark(
            PlanID=new.PlanID, OrderID=r.OrderID, Remarks=r.Remarks, CreatedBy=user,
        ))
    db.commit()
    db.refresh(new)
    return new


def master_assignments(db: Session, location_id: int, start: datetime, end: datetime) -> list[PlanAssignment]:
    """[start, end) に重なるマスタ計画の割付。

    MASTER の割付と、SUPERSEDED の計画のうち SupersededAt より前に始まる割付を合わせる。
    同じタスクが両方にある場合は MASTER を優先する。
    """
    plans = db.scalars(
        select(Plan).where(
            Plan.LocationID == location_id, Plan.Status.in_(["MASTER", "SUPERSEDED"]),
            Plan.StartAt < end, Plan.EndAt > start,
        )
    ).all()
    chosen: dict[int, tuple[bool, PlanAssignment]] = {}
    for p in plans:
        stmt = select(PlanAssignment).where(
            PlanAssignment.PlanID == p.PlanID, PlanAssignment.StartAt < end, PlanAssignment.EndAt > start
        )
        if p.Status == "SUPERSEDED":
            if p.SupersededAt is None:
                continue
            stmt = stmt.where(PlanAssignment.StartAt < p.SupersededAt)
        is_master = p.Status == "MASTER"
        for a in db.scalars(stmt):
            prev = chosen.get(a.TaskID)
            if prev is None or (is_master and not prev[0]):
                chosen[a.TaskID] = (is_master, a)
    return sorted((a for _, a in chosen.values()), key=lambda a: (a.ResourceID or 0, a.StartAt))
