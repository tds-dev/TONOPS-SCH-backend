"""トランザクションテーブル（T_*）: 需要、計画、ソルバー実行、実績。"""
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship

from app.core.db import Base
from app.models.base import AuditMixin, SoftDeleteMixin, in_check
from app.models.types import DateTime, String, Text

# SQLite は INTEGER PRIMARY KEY のみ自動採番するため、BIGINT は SQL Server でのみ使う。
BigId = BigInteger().with_variant(Integer, "sqlite")

# 優先度の既定値。オーダーの新規登録・編集APIではこの値で保存する。
DEFAULT_ORDER_PRIORITY = 50

# オーダーの進捗状態。完了・取消は計算対象から除外する。
ORDER_STATUSES = ["OPEN", "PLANNED", "IN_PROGRESS", "DONE", "CANCELLED"]
PLAN_STATUSES = ["DRAFT", "MASTER", "SUPERSEDED", "DISCARDED", "ARCHIVED"]
ASSIGNMENT_SOURCES = ["SOLVER", "MANUAL", "IMPORT"]
# 計算実行の状態（待機中は廃止し、登録時点で計算中とする）。
RUN_STATUS_RUNNING = "計算中"
RUN_STATUS_SUCCEEDED = "成功"
RUN_STATUS_FAILED = "失敗"
RUN_STATUS_CANCELLED = "中止"
RUN_STATUSES = [RUN_STATUS_RUNNING, RUN_STATUS_SUCCEEDED, RUN_STATUS_FAILED, RUN_STATUS_CANCELLED]
# 計算種別（全体計算または部分計算）。
RUN_TYPE_FULL = "全体計算"
RUN_TYPE_PARTIAL = "部分計算"
RUN_TYPES = [RUN_TYPE_FULL, RUN_TYPE_PARTIAL]
# CP-SATの終了ステータスをDB保存用の日本語ラベルへ変換する対応表。
SOLVER_STATUS_LABELS = {
    "OPTIMAL": "最適解",
    "FEASIBLE": "実行可能解",
    "INFEASIBLE": "解なし",
    "MODEL_INVALID": "モデル不正",
    "UNKNOWN": "実行可能解未取得",
}
SOLVER_STATUSES = list(SOLVER_STATUS_LABELS.values())
SEVERITIES = ["HARD", "SOFT", "INFO"]
# 作業終了時だけ完了・中断を記録する。作業中はStatusとEndAtをNULLにする。
ACTUAL_STATUSES = ["DONE", "SUSPENDED"]


# ---------------------------------------------------------------- 需要
class Order(AuditMixin, SoftDeleteMixin, Base):
    """製品・数量・納期を持つオーダー。種別・管理元・属性は保持しない。"""

    # 実DBもT_OrdersとOrder系の列名へ変更されることを前提とする。
    __tablename__ = "T_Orders"
    __table_args__ = (
        CheckConstraint(in_check("Status", ORDER_STATUSES), name="Status"),
    )
    OrderID = Column(Integer, primary_key=True, autoincrement=True)
    # 拠点の識別番号。既存データのID値と所属関係は維持する。
    LocationID = Column(Integer, ForeignKey("M_Locations.LocationID"), nullable=False)
    # 案件・小分けロットを表すWBS番号。未確定の案件ではNULLを許可し、同一拠点内での重複も許可する。
    WBSNumber = Column(String(30), nullable=True)
    OrderName = Column(String(200), nullable=False)
    # オーダーの対象製品。ProductIDで製品マスタを参照する。
    ProductID = Column(Integer, ForeignKey("M_Product.ProductID"), nullable=True)
    Quantity = Column(Numeric(18, 3), nullable=True)
    CustomerName = Column(String(100), nullable=True)
    ReleaseAt = Column(DateTime, nullable=True)
    # 計算で使う納期・必須の出荷日時・検査成績書納期。日時は日本時間で保存する。
    DeadLine = Column(DateTime, nullable=True)
    ShippingDate = Column(DateTime, nullable=False)
    # 検査成績書の提出納期。日単位計算で対象工程（校正など）の1稼働日前期限・前倒しに使用。
    InspectionReportDeadLine = Column(DateTime, nullable=True)
    Priority = Column(Integer, nullable=False, default=DEFAULT_ORDER_PRIORITY)  # 1 = 最優先
    Status = Column(String(20), nullable=False, default="OPEN")
    Remarks = Column(String(500), nullable=True)

    # このオーダーに属するタスク。親子階層を持たず、工程順で取得する。
    tasks = relationship("Task", back_populates="order", order_by="Task.Sequence")

    # 一覧取得時も担当リンクをまとめて読み、オーダーごとの追加問い合わせを避ける。
    worker_links = relationship(
        "OrderWorker", cascade="all, delete-orphan", lazy="selectin",
        order_by="OrderWorker.WorkerID",
    )

    @property
    def worker_ids(self) -> list[int]:
        """中間テーブルに保存した担当作業者を、API用のID配列として返す。"""
        return sorted(link.WorkerID for link in self.worker_links)


class OrderWorker(Base):
    """オーダーと担当作業者を結ぶ。監査列は持たず、担当解除時は行を削除する。"""

    __tablename__ = "T_OrderWorkers"
    __table_args__ = (UniqueConstraint("OrderID", "WorkerID"),)
    # 同じ作業者の二重登録は、オーダーと作業者の組み合わせで防ぐ。
    OrderWorkerID = Column(Integer, primary_key=True, autoincrement=True)
    OrderID = Column(Integer, ForeignKey("T_Orders.OrderID"), nullable=False)
    WorkerID = Column(Integer, ForeignKey("M_Workers.WorkerID"), nullable=False)


class Task(AuditMixin, Base):
    """オーダーごとの作業。設備候補・前後関係は製品工程から計算時に組み立てる。"""

    __tablename__ = "T_Tasks"
    __table_args__ = (CheckConstraint("RequiredWorkerCount >= 1", name="RequiredWorkerCount"),)
    # 計画・違反・実績から同じ作業を参照する識別番号。
    TaskID = Column(Integer, primary_key=True, autoincrement=True)
    # タスクの所属先は、変更後のオーダーテーブルを参照する。
    OrderID = Column(Integer, ForeignKey("T_Orders.OrderID"), nullable=False)
    # 手動タスクは生成元の製品工程を持たず、計画ボードで配置する。
    ProductProcessID = Column(Integer, ForeignKey("M_ProductProcesses.ProductProcessID"), nullable=True)
    # 作成時に工程の役割をコピーし、以降はタスク自身の値だけを参照する。
    RequiredWorkerRoleID = Column(Integer, ForeignKey("M_WorkerRoles.WorkerRoleID"), nullable=True)
    # 人数不足でも1人以上いれば日単位の割付を許可する。
    RequiredWorkerCount = Column(Integer, nullable=False, default=1, server_default=text("1"))
    # 生成時点の名称・表示順。計算上の工程順序は製品マスタを参照する。
    TaskName = Column(String(200), nullable=False)
    Sequence = Column(Integer, nullable=False, default=0)

    # この作業が所属するオーダー。
    order = relationship("Order", back_populates="tasks")


# ---------------------------------------------------------------- 計画
class Plan(AuditMixin, Base):
    """計画 — 1 つの版: DRAFT / MASTER / SUPERSEDED / DISCARDED / ARCHIVED。"""

    __tablename__ = "T_Plans"
    __table_args__ = (
        # 下書き・マスタ・破棄済みを含め、同じ拠点の計画名の重複を防ぐ。
        UniqueConstraint("LocationID", "PlanName"),
        CheckConstraint(in_check("Status", PLAN_STATUSES), name="Status"),
        # 片側だけの指定も保存でき、両端がそろう場合だけ日付順を検証する。
        CheckConstraint(
            "OrderReferenceStartDate IS NULL OR OrderReferenceEndDate IS NULL "
            "OR OrderReferenceStartDate <= OrderReferenceEndDate",
            name="OrderReferenceDates",
        ),
    )
    PlanID = Column(Integer, primary_key=True, autoincrement=True)
    # 拠点の識別番号。既存データのID値と所属関係は維持する。
    LocationID = Column(Integer, ForeignKey("M_Locations.LocationID"), nullable=False)
    # 画面で計画を識別する名前。同じ拠点内で一意とする。
    PlanName = Column(String(100), nullable=False)
    Status = Column(String(20), nullable=False, default="DRAFT")
    StartAt = Column(DateTime, nullable=False)
    EndAt = Column(DateTime, nullable=False)
    # 日単位計画の作成時に指定するオーダーの出荷基準日。終了日も対象に含む。
    OrderReferenceStartDate = Column(Date, nullable=True)
    OrderReferenceEndDate = Column(Date, nullable=True)
    # 計画の計算条件を参照する識別番号。
    CalculationSettingID = Column(Integer, ForeignKey("M_CalculationSettings.CalculationSettingID"), nullable=False)
    BasePlanID = Column(Integer, ForeignKey("T_Plans.PlanID"), nullable=True)
    # 計算の基準計画とは別に、直接コピーした元の計画を記録する。新規作成時はNULL。
    CopiedFromPlanID = Column(Integer, ForeignKey("T_Plans.PlanID"), nullable=True)
    SupersededAt = Column(DateTime, nullable=True)
    ApprovedAt = Column(DateTime, nullable=True)
    ApprovedBy = Column(String(254), nullable=True)
    # 計画に関する任意の補足情報。
    Remarks = Column(String(500), nullable=True)


class PlanAssignment(AuditMixin, Base):
    """計画割付 — 1 つの計画内で、タスクをリソースと時刻に割り付けたもの。"""

    __tablename__ = "T_PlanAssignments"
    __table_args__ = (
        UniqueConstraint("PlanID", "TaskID"),
        CheckConstraint("EndAt > StartAt", name="EndAfterStart"),
        CheckConstraint(in_check("Source", ASSIGNMENT_SOURCES), name="Source"),
        Index("IX_T_PlanAssignments_PlanID_ResourceID_StartAt", "PlanID", "ResourceID", "StartAt"),
    )
    AssignmentID = Column(BigId, primary_key=True, autoincrement=True)
    PlanID = Column(Integer, ForeignKey("T_Plans.PlanID", ondelete="CASCADE"), nullable=False)
    TaskID = Column(Integer, ForeignKey("T_Tasks.TaskID"), nullable=False)
    # 日単位の担当者は割付に紐づく全員を子テーブルで管理する。
    ResourceID = Column(Integer, ForeignKey("M_Resources.ResourceID"), nullable=True)
    StartAt = Column(DateTime, nullable=False)  # 日本時間。タスク開始時刻（段取りは SetupMinutes として直前に置く）
    EndAt = Column(DateTime, nullable=False)  # 日本時間
    SetupMinutes = Column(Integer, nullable=False, default=0)
    IsLocked = Column(Boolean, nullable=False, default=False)
    Source = Column(String(10), nullable=False, default="SOLVER")

    # 一覧でも担当者を一括取得し、割付解除時は紐付けも削除する。
    worker_links = relationship(
        "PlanAssignmentWorker", cascade="all, delete-orphan", lazy="selectin",
        order_by="PlanAssignmentWorker.WorkerID",
    )

    @property
    def worker_ids(self) -> tuple[int, ...]:
        """選択順で差分が発生しないよう、全員のIDを昇順で返す。"""
        return tuple(sorted(link.WorkerID for link in self.worker_links))

    @worker_ids.setter
    def worker_ids(self, ids: tuple[int, ...]) -> None:
        """担当者の変更時は継続する行を再利用し、追加・解除分だけを保存する。"""
        existing = {link.WorkerID: link for link in self.worker_links}
        self.worker_links = [
            existing[wid] if wid in existing else PlanAssignmentWorker(WorkerID=wid)
            for wid in sorted(set(ids))
        ]


class PlanAssignmentWorker(Base):
    """同じタスクの日時・設備を共有する計画ごとの担当者。"""

    __tablename__ = "T_PlanAssignmentWorkers"
    __table_args__ = (UniqueConstraint("AssignmentID", "WorkerID"),)
    PlanAssignmentWorkerID = Column(BigId, primary_key=True, autoincrement=True)
    AssignmentID = Column(BigId, ForeignKey("T_PlanAssignments.AssignmentID", ondelete="CASCADE"), nullable=False)
    WorkerID = Column(Integer, ForeignKey("M_Workers.WorkerID"), nullable=False)


class PlanOrderRemark(AuditMixin, Base):
    """計画ボード（Excel風一覧）で計画×オーダーごとに保持する備考。"""

    __tablename__ = "T_PlanOrderRemarks"
    __table_args__ = (
        UniqueConstraint("PlanID", "OrderID"),
    )
    # 計画×オーダー備考の識別番号と、対象の計画・オーダーへの参照。
    PlanOrderRemarkID = Column(Integer, primary_key=True, autoincrement=True)
    PlanID = Column(Integer, ForeignKey("T_Plans.PlanID", ondelete="CASCADE"), nullable=False)
    OrderID = Column(Integer, ForeignKey("T_Orders.OrderID"), nullable=False)
    # 計画ボード上でオーダー行ごとに記録する備考（最大500文字）。
    Remarks = Column(String(500), nullable=True)


class SolverRun(AuditMixin, Base):
    """ソルバー実行履歴・結果。登録時に計算中として開始し、探索結果を保存する。"""

    # 計算依頼・進捗・結果をT_SolverRunResultへ保存する。
    __tablename__ = "T_SolverRunResult"
    __table_args__ = (
        CheckConstraint(in_check("Status", RUN_STATUSES), name="Status"),
        CheckConstraint(in_check("Type", RUN_TYPES), name="Type"),
        CheckConstraint(in_check("SolverStatus", SOLVER_STATUSES, nullable=True), name="SolverStatus"),
        # 状態と受付日時で計算履歴を探す索引。
        Index("IX_T_SolverRunResult_Status_RequestedAt", "Status", "RequestedAt"),
    )
    # 計算実行の識別番号と、その計算を依頼した計画。
    RunID = Column(Integer, primary_key=True, autoincrement=True)
    PlanID = Column(Integer, ForeignKey("T_Plans.PlanID"), nullable=False)
    # 実行状態（計算中・成功・失敗・中止）と、計算種別（全体計算・部分計算）。
    Status = Column(String(20), nullable=False, default=RUN_STATUS_RUNNING)
    Type = Column(String(20), nullable=False, default=RUN_TYPE_FULL)
    # 依頼者と、受付・開始・終了の時刻。
    RequestedBy = Column(String(254), nullable=False)
    RequestedAt = Column(DateTime, nullable=False)
    StartAt = Column(DateTime, nullable=True)
    EndAt = Column(DateTime, nullable=True)
    # 計算エンジン（CP-SAT）の探索時間（ミリ秒）。
    CalculationTimeMs = Column(Integer, nullable=True)
    # 計算エンジンが返す終了状態（日本語）。
    SolverStatus = Column(String(20), nullable=True)
    # 得られた計画のペナルティ合計値と、探索で求めた理論上の下限値。
    PenaltyTotal = Column(Float, nullable=True)
    PenaltyLower = Column(Float, nullable=True)
    # 計算対象のタスク数と、進捗・結果・エラー情報を含むJSON。
    TaskCount = Column(Integer, nullable=True)
    ResultLogJSON = Column(JSON, nullable=True)


class PlanKpi(Base):
    """計画KPI"""

    __tablename__ = "T_PlanKpis"
    PlanID = Column(Integer, ForeignKey("T_Plans.PlanID", ondelete="CASCADE"), primary_key=True)
    # 集計名は「納期遅れ」など、日本語の指標名で保存する。
    KpiKey = Column(String(50), primary_key=True)
    KpiValue = Column(Numeric(18, 4), nullable=False)


class PlanViolation(AuditMixin, Base):
    """制約違反"""

    __tablename__ = "T_PlanViolations"
    __table_args__ = (CheckConstraint(in_check("Severity", SEVERITIES), name="Severity"),)
    ViolationID = Column(BigId, primary_key=True, autoincrement=True)
    PlanID = Column(Integer, ForeignKey("T_Plans.PlanID", ondelete="CASCADE"), nullable=False)
    TaskID = Column(Integer, ForeignKey("T_Tasks.TaskID"), nullable=True)
    Severity = Column(String(10), nullable=False)
    # 違反は重大度・対象タスク・ルール・説明で保持する。
    Penalty = Column(Numeric(18, 2), nullable=True)
    Message = Column(String(500), nullable=False)


# ---------------------------------------------------------------- 実行
class WorkActual(AuditMixin, Base):
    """作業実績。タスクの開始・終了日時、完了・中断、数量を保持する。"""

    __tablename__ = "T_WorkActuals"
    __table_args__ = (
        CheckConstraint(in_check("Status", ACTUAL_STATUSES), name="Status"),
        # 作業中は両方NULL、終了後は日時と完了・中断を必ず組にする。
        CheckConstraint(
            "(EndAt IS NULL AND Status IS NULL) OR "
            "(EndAt IS NOT NULL AND Status IS NOT NULL)", name="EndStatus",
        ),
        CheckConstraint("EndAt IS NULL OR (StartAt IS NOT NULL AND EndAt >= StartAt)", name="EndAfterStart"),
    )
    # 作業実績を識別する自動採番の番号。
    WorkActualID = Column(BigId, primary_key=True, autoincrement=True)
    TaskID = Column(Integer, ForeignKey("T_Tasks.TaskID"), nullable=False)
    ResourceID = Column(Integer, ForeignKey("M_Resources.ResourceID"), nullable=True)
    # 開始・終了は日本時間。作業日と工数はこの日時から求める。
    StartAt = Column(DateTime, nullable=True)
    EndAt = Column(DateTime, nullable=True)
    # 実際に完了した数量。画面からの実績CRUDは追加しない。
    Quantity = Column(Numeric(18, 3), nullable=True)
    # NULLは作業中、DONEは完了、SUSPENDEDは中断。
    Status = Column(String(20), nullable=True)
    Remarks = Column(String(500), nullable=True)
