"""マスタテーブル（M_*）。列名は設計書に合わせて PascalCase。"""
from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import relationship

from app.core.db import Base
from app.models.base import AuditMixin, SoftDeleteMixin, in_check
from app.models.types import DateTime, String

# 拠点と計算設定で許可する時間単位。
TIME_UNITS = ["MINUTE", "DAY"]


# 拠点の基本情報を保持し、勤務・停止予定は各テーブルのLocationIDから参照する。
class Location(AuditMixin, SoftDeleteMixin, Base):
    """拠点マスタ"""

    __tablename__ = "M_Locations"
    __table_args__ = (
        CheckConstraint(in_check("LocationTimeUnit", TIME_UNITS), name="LocationTimeUnit"),
    )
    # 拠点の識別番号。既存データのID値と所属関係は維持する。
    LocationID = Column(Integer, primary_key=True, autoincrement=True)
    # 画面の拠点選択欄に表示する名称。
    LocationName = Column(String(100), nullable=False)
    # 拠点の計算時間の単位。MINUTEは分単位、DAYは日単位を表す。
    LocationTimeUnit = Column(String(10), nullable=False)


# ---------------------------------------------------------------- カレンダー
class Calendar(AuditMixin, SoftDeleteMixin, Base):
    """拠点ごとの週次勤務。1行が1曜日・1時間帯を表す。"""

    __tablename__ = "M_Calendars"
    # 曜日と同日勤務の範囲を定義する。
    __table_args__ = (
        CheckConstraint("DayOfWeek BETWEEN 0 AND 6", name="DayOfWeek"),
        CheckConstraint("EndTime > StartTime", name="EndAfterStart"),
    )
    # 勤務行を識別する番号。カレンダー全体はLocationIDでまとめる。
    CalendarID = Column(Integer, primary_key=True, autoincrement=True)
    # 拠点の識別番号。既存データのID値と所属関係は維持する。
    LocationID = Column(Integer, ForeignKey("M_Locations.LocationID"), nullable=False)
    # 曜日と日本時間の勤務帯。開始から終了までを同じ日付内に収める。
    DayOfWeek = Column(SmallInteger, nullable=False)  # 0 = 日 … 6 = 土
    StartTime = Column(Time, nullable=False)
    EndTime = Column(Time, nullable=False)  # 同じ日のStartTimeより後の時刻。
    # 午前・午後などの勤務名。
    WorkName = Column(String(50), nullable=True)


# 拠点全体から除外する休日・設備停止の日時を保持する。
class CalendarException(AuditMixin, Base):
    """非稼働日。週次勤務から指定日時を差し引く。"""

    __tablename__ = "M_CalendarExceptions"
    # 終了が開始より後の停止時間のみ登録する。
    __table_args__ = (CheckConstraint("EndAt > StartAt", name="EndAfterStart"),)
    # 停止予定の識別番号と、直接の適用先となる拠点。
    ExceptionID = Column(Integer, primary_key=True, autoincrement=True)
    LocationID = Column(Integer, ForeignKey("M_Locations.LocationID"), nullable=False)
    # 時刻だけでなく日付も持つ日本時間の日時。API入出力では時差を変換する。
    StartAt = Column(DateTime, nullable=False)
    EndAt = Column(DateTime, nullable=False)
    # 0（False）は例外休日・停止、1（True）は例外稼働日・特別稼働。既定は休日。
    IsWorking = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    # 休日・設備点検・特別稼働などの登録理由。
    Reason = Column(String(100), nullable=True)


# ---------------------------------------------------------------- リソース
class ResourceGroup(AuditMixin, SoftDeleteMixin, Base):
    """リソースグループマスタ"""

    __tablename__ = "M_ResourceGroups"
    ResourceGroupID = Column(Integer, primary_key=True, autoincrement=True)
    # 拠点の識別番号。既存データのID値と所属関係は維持する。
    LocationID = Column(Integer, ForeignKey("M_Locations.LocationID"), nullable=False)
    # 使用対象の工程区分。NULLは全工程区分で共通利用可能。
    ProcessGroupID = Column(Integer, ForeignKey("M_ProcessGroups.ProcessGroupID"), nullable=True)
    # 設備グループの表示名と画面での表示順。
    GroupName = Column(String(100), nullable=False)
    SortOrder = Column(Integer, nullable=False, default=1)


class Resource(AuditMixin, SoftDeleteMixin, Base):
    """リソースマスタ。設備名・能力・所属グループを管理し、拠点の勤務を使う。"""

    __tablename__ = "M_Resources"
    # 1日の稼働上限数量を設定する場合は1以上のみ許可する。
    __table_args__ = (
        CheckConstraint("DailyCapacityQuantity IS NULL OR DailyCapacityQuantity >= 1", name="DailyCapacityQuantity"),
    )
    # 設備を識別する番号。稼働カレンダーはLocationIDから所属拠点を参照する。
    ResourceID = Column(Integer, primary_key=True, autoincrement=True)
    # 拠点の識別番号。既存データのID値と所属関係は維持する。
    LocationID = Column(Integer, ForeignKey("M_Locations.LocationID"), nullable=False)
    ResourceGroupID = Column(Integer, ForeignKey("M_ResourceGroups.ResourceGroupID"), nullable=True)
    # 使用対象の工程区分。NULLは全工程区分で共通利用可能。
    ProcessGroupID = Column(Integer, ForeignKey("M_ProcessGroups.ProcessGroupID"), nullable=True)
    # 設備の表示名。関連付けにはResourceIDを使う。
    ResourceName = Column(String(100), nullable=False)
    # 最大同時作業数。未設定（NULL）を許可し、初期値はNULLとする。
    MaxConcurrency = Column(Numeric(9, 2), nullable=True, default=None)
    DailyCapacityHours = Column(Numeric(5, 2), nullable=True)
    # 1日の稼働上限数量。未設定（NULL）を許可し、初期値はNULLとする。
    DailyCapacityQuantity = Column(Integer, nullable=True, default=None)
    # 画面・ボードでの表示順。
    SortOrder = Column(Integer, nullable=False, default=1)

    # 一覧取得時も担当作業者リンクをまとめて読み、リソースごとの追加問い合わせを防ぐ。
    worker_links = relationship(
        "ResourceWorker",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="ResourceWorker.WorkerID",
    )

    @property
    def worker_ids(self) -> list[int]:
        """中間テーブルに保存した担当作業者を、API用のID配列として返す。"""
        return sorted(link.WorkerID for link in self.worker_links)


class ResourceWorker(Base):
    """リソースと担当作業者の多対多紐づけ。未登録（0件）は作業者制限なし。"""

    __tablename__ = "M_ResourceWorkers"
    __table_args__ = (UniqueConstraint("ResourceID", "WorkerID"),)
    # 同一リソース・同一作業者の二重登録を一意制約で防ぐ。
    ResourceWorkerID = Column(Integer, primary_key=True, autoincrement=True)
    ResourceID = Column(Integer, ForeignKey("M_Resources.ResourceID"), nullable=False)
    WorkerID = Column(Integer, ForeignKey("M_Workers.WorkerID"), nullable=False)


# ---------------------------------------------------------------- 設定
class ProductSwitchTime(AuditMixin, Base):
    """リソース単体・グループ・拠点全体の工程切替条件をまとめる。"""

    __tablename__ = "M_ProductSwitchTimes"
    __table_args__ = (
        CheckConstraint("ResourceID IS NULL OR ResourceGroupID IS NULL", name="ResourceScope"),
    )
    # 切替時間設定の識別番号。明細からの参照にも使う。
    ProductSwitchTimeID = Column(Integer, primary_key=True, autoincrement=True)
    # 拠点の識別番号。既存データのID値と所属関係は維持する。
    LocationID = Column(Integer, ForeignKey("M_Locations.LocationID"), nullable=False)
    # 設備グループごとの切替時間設定の表示名。
    ProductSwitchTimeName = Column(String(100), nullable=False)
    # 単体とグループは同時指定しない。両方NULLなら拠点内の全リソースを対象とする。
    ResourceID = Column(Integer, ForeignKey("M_Resources.ResourceID"), nullable=True)
    ResourceGroupID = Column(Integer, ForeignKey("M_ResourceGroups.ResourceGroupID"), nullable=True)
    DefaultMinutes = Column(Integer, nullable=False, default=0)
    IsActive = Column(Boolean, nullable=False, default=True)

    # この設定に属する切替ルール。親の削除時に明細も削除する。
    rules = relationship("ProductSwitchRule", cascade="all, delete-orphan", lazy="selectin")


class ProductSwitchRule(AuditMixin, Base):
    """製品工程の切替ルール。切替前後のNULLは任意の工程を表す。"""

    __tablename__ = "M_ProductSwitchRules"
    __table_args__ = (UniqueConstraint("ProductSwitchTimeID", "FromProductProcessID", "ToProductProcessID"),)
    # 切替ルールの識別番号と、所属する切替時間設定。
    ProductSwitchRuleID = Column(Integer, primary_key=True, autoincrement=True)
    ProductSwitchTimeID = Column(
        Integer, ForeignKey("M_ProductSwitchTimes.ProductSwitchTimeID", ondelete="CASCADE"), nullable=False
    )
    # 前後する製品工程を直接参照する。参照中の工程の物理削除は許可しない。
    FromProductProcessID = Column(Integer, ForeignKey("M_ProductProcesses.ProductProcessID"), nullable=True)
    ToProductProcessID = Column(Integer, ForeignKey("M_ProductProcesses.ProductProcessID"), nullable=True)
    SetupMinutes = Column(Integer, nullable=False, default=0)
    IsForbidden = Column(Boolean, nullable=False, default=False)


# 納期遅れ制約の種別（HARD＝必須、SOFT＝優先）。
DEADLINE_CONSTRAINT_TYPES = ("HARD", "SOFT")
# 計算設定マスタで指定できる計算時間上限（分）の最小・最大値。
MIN_CALCULATION_TIME_MINUTES = 1
MAX_CALCULATION_TIME_MINUTES = 10


class CalculationSetting(AuditMixin, Base):
    """計算設定マスタ。計算時間上限・納期制約区分・優先条件の重みを保持する。"""

    __tablename__ = "M_CalculationSettings"
    __table_args__ = (
        CheckConstraint(in_check("TimeUnit", TIME_UNITS), name="TimeUnit"),
        CheckConstraint(in_check("DeadLineConstraintType", DEADLINE_CONSTRAINT_TYPES), name="DeadLineConstraintType"),
        CheckConstraint(
            f"CalculationTime BETWEEN {MIN_CALCULATION_TIME_MINUTES} AND {MAX_CALCULATION_TIME_MINUTES}",
            name="CalculationTime",
        ),
        CheckConstraint("Unscheduled IS NULL OR Unscheduled >= 0", name="Unscheduled"),
        CheckConstraint("DeadLine IS NULL OR DeadLine >= 0", name="DeadLine"),
        CheckConstraint("IsInspectionReportDeadline IS NULL OR IsInspectionReportDeadline >= 0", name="IsInspectionReportDeadline"),
        CheckConstraint("LateShift IS NULL OR LateShift >= 0", name="LateShift"),
        CheckConstraint("EarlyShift IS NULL OR EarlyShift >= 0", name="EarlyShift"),
        CheckConstraint("WorkerPriority IS NULL OR WorkerPriority >= 0", name="WorkerPriority"),
        CheckConstraint("Stability IS NULL OR Stability >= 0", name="Stability"),
        CheckConstraint("Grouping IS NULL OR Grouping >= 0", name="Grouping"),
        CheckConstraint("GroupingRangeDays >= 0", name="GroupingRangeDays"),
    )
    # 計算設定の識別番号。計画からの参照にも使う。
    CalculationSettingID = Column(Integer, primary_key=True, autoincrement=True)
    # 拠点の識別番号。既存データのID値と所属関係は維持する。
    LocationID = Column(Integer, ForeignKey("M_Locations.LocationID"), nullable=False)
    # 計算設定の表示名と、計算の時間単位。既定は日単位計算とする。
    CalculationSettingName = Column(String(100), nullable=False)
    TimeUnit = Column(String(10), nullable=False, default="DAY")
    # オーダー納期遅れの制約区分（HARD＝遅れる配置を禁止、SOFT＝重みで減点評価）。
    DeadLineConstraintType = Column(String(10), nullable=False, default="SOFT", server_default=text("'SOFT'"))
    # ソルバーの探索時間上限（分）。1～10分の範囲で指定し、既定は1分。
    CalculationTime = Column(Integer, nullable=False, default=1, server_default=text("1"))
    # 評価の重み。NULLは未指定（計算エンジンの標準値を使用）、0は評価しない。
    Unscheduled = Column(Integer, nullable=True)
    DeadLine = Column(Integer, nullable=True)
    IsInspectionReportDeadline = Column(Integer, nullable=True)
    LateShift = Column(Integer, nullable=True)
    EarlyShift = Column(Integer, nullable=True)
    WorkerPriority = Column(Integer, nullable=True)
    Stability = Column(Integer, nullable=True)
    # 同じ製品・同じリソースの工程区分を固める評価の重み。NULLは標準値、0は評価しない。
    Grouping = Column(Integer, nullable=True)
    # 工程を固める対象とする稼働日数範囲（基準日から何稼働日先までをまとめるか）。0は無効。
    GroupingRangeDays = Column(Integer, nullable=False, default=0, server_default=text("0"))

    # 設定された計算時間上限（分）をソルバー用の秒数へ変換する。
    def time_limit_seconds(self) -> float:
        minutes = max(MIN_CALCULATION_TIME_MINUTES, int(self.CalculationTime or MIN_CALCULATION_TIME_MINUTES))
        return float(minutes * 60)

    # NULL以外の重みカラムを計算エンジン参照用の辞書へ変換する。
    def weights_dict(self) -> dict[str, int]:
        mapping = {
            "unscheduled": self.Unscheduled,
            "lateness": self.DeadLine,
            "task_deadline": self.IsInspectionReportDeadline,
            "late_shift": self.LateShift,
            "early_shift": self.EarlyShift,
            "worker_priority": self.WorkerPriority,
            "stability": self.Stability,
            "grouping": self.Grouping,
        }
        return {key: int(value) for key, value in mapping.items() if value is not None}


# ---------------------------------------------------------------- テンプレート
class ProcessGroup(AuditMixin, SoftDeleteMixin, Base):
    """工程区分マスタ。同一オーダー内で同一作業者が担当する工程のまとまりを表す。"""

    __tablename__ = "M_ProcessGroups"
    __table_args__ = (UniqueConstraint("LocationID", "ProcessGroupName"),)
    # 工程区分の識別番号と所属拠点。
    ProcessGroupID = Column(Integer, primary_key=True, autoincrement=True)
    LocationID = Column(Integer, ForeignKey("M_Locations.LocationID"), nullable=False)
    # 組立・電気調整・調整検査などの区分名と表示順。
    ProcessGroupName = Column(String(100), nullable=False)
    SortOrder = Column(Integer, nullable=False, default=1)


class Product(AuditMixin, SoftDeleteMixin, Base):
    """製品マスタ"""

    # 製品の保存先。テーブル・列・モデルをProduct系の名称に揃える。
    __tablename__ = "M_Product"
    __table_args__ = (UniqueConstraint("LocationID", "ProductName"),)
    # 製品を識別する番号。既存データのID値と関連付けを維持する。
    ProductID = Column(Integer, primary_key=True, autoincrement=True)
    # 拠点の識別番号。既存データのID値と所属関係は維持する。
    LocationID = Column(Integer, ForeignKey("M_Locations.LocationID"), nullable=False)
    # 拠点内で製品を区別する名称。
    ProductName = Column(String(100), nullable=False)
    # 任意の品目（製品）コード。未指定はNULLとし、製品の関連付けにはProductIDを使う。
    ProductCode = Column(String(100), nullable=True)
    # 作業者の1日作業台数上限に含めない製品（部品分譲など）の指定。
    ExcludeFromDailyCap = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    # 製品に直接属する工程。番号順にタスクへ展開する。
    processes = relationship(
        "ProductProcess", cascade="all, delete-orphan", order_by="ProductProcess.SequenceNumber", lazy="selectin"
    )


class ProductProcess(AuditMixin, Base):
    """製品に直接属する工程マスタ。"""

    __tablename__ = "M_ProductProcesses"
    __table_args__ = (
        UniqueConstraint("ProductID", "SequenceNumber"),
        CheckConstraint("StandardOffsetDaysBefore IS NULL OR StandardOffsetDaysBefore >= 0", name="StandardOffsetDaysBefore"),
        CheckConstraint("StandardOffsetDaysAfter IS NULL OR StandardOffsetDaysAfter >= 1", name="StandardOffsetDaysAfter"),
        CheckConstraint("StandardOffsetDaysBefore IS NULL OR StandardOffsetDaysAfter IS NULL", name="StandardOffsetExclusive"),
        CheckConstraint("DefaultWorkerCount >= 1", name="DefaultWorkerCount"),
        CheckConstraint("DurationDays >= 1", name="DurationDays"),
        CheckConstraint("MinLagDays >= 0", name="MinLagDays"),
        CheckConstraint("MaxLagDays IS NULL OR MaxLagDays >= MinLagDays", name="LagDaysRange"),
        CheckConstraint("MaxHolidaysAfter IS NULL OR MaxHolidaysAfter >= 0", name="MaxHolidaysAfter"),
        CheckConstraint(
            "WeekdayRestrictionStartAt IS NULL OR WeekdayRestrictionEndAt IS NULL OR "
            "WeekdayRestrictionStartAt <= WeekdayRestrictionEndAt", name="WeekdayRestrictionPeriod",
        ),
    )
    # 工程の識別番号と、その工程が属する製品。
    ProductProcessID = Column(Integer, primary_key=True, autoincrement=True)
    ProductID = Column(
        Integer, ForeignKey("M_Product.ProductID", ondelete="CASCADE"), nullable=False
    )
    # 製品内の実行順序と工程の表示名。
    SequenceNumber = Column(Integer, nullable=False)
    ProcessName = Column(String(100), nullable=False)
    # 日単位計算で同一作業者・日上限集計の単位に使う工程区分。未指定は単独区分扱い。
    ProcessGroupID = Column(Integer, ForeignKey("M_ProcessGroups.ProcessGroupID"), nullable=True)
    # タスクの必要役割の初期値。工程で決まらない場合は未設定。
    DefaultWorkerRoleID = Column(Integer, ForeignKey("M_WorkerRoles.WorkerRoleID"), nullable=True)
    # 新規タスクに引き継ぐ人数。既存タスクの個別設定は変更しない。
    DefaultWorkerCount = Column(Integer, nullable=False, default=1, server_default=text("1"))
    # 準備・固定・数量当たりの作業時間は未設定（日単位計算など）でNULLを許可する。
    SetupMinutes = Column(Integer, nullable=True)
    FixedMinutes = Column(Integer, nullable=True)
    ProcessingMinutes = Column(Numeric(12, 4), nullable=True)
    # この工程が終わってから次工程を開始するまでの待ち時間。最大の未指定は上限なし。
    MinLagAfterMin = Column(Integer, nullable=False, default=0)
    MaxLagAfterMin = Column(Integer, nullable=True)
    # 作業開始日の目安は出荷前・出荷後の片方だけ指定する。両方NULLなら目安のない出荷前工程。
    StandardOffsetDaysBefore = Column(Integer, nullable=True)
    StandardOffsetDaysAfter = Column(Integer, nullable=True)
    DurationDays = Column(Integer, nullable=False, default=1, server_default=text("1"))
    MinLagDays = Column(Integer, nullable=False, default=0, server_default=text("0"))
    MaxLagDays = Column(Integer, nullable=True)
    # 工程終了直後に許容する最大連休日数（拠点休日と担当作業者の休みを含む）。NULLは制限なし。
    MaxHolidaysAfter = Column(Integer, nullable=True)
    # 検査成績書発行のために完了が必要な対象工程（校正工程など）ならTrue。
    IsInspectionReportTargetFlag = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    # 日単位計算で作業者・設備の1日台数上限にカウントしない工程（夜間エイジングなど）ならTrue。
    ExcludeFromDailyCap = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    # 許可曜日は日曜0～土曜6。新規工程は全曜日を許可し、工程ごとに独立した一覧を持つ。
    AllowedWeekdaysJSON = Column(JSON, nullable=False, default=lambda: list(range(7)),
                                 server_default=text("'[0,1,2,3,4,5,6]'"))
    # 曜日制限だけの有効状態。無効にしても工程自体は計算対象から外さない。
    WeekdayRestrictionEnabled = Column(Boolean, nullable=False, default=True, server_default=text("1"))
    # 計画開始日時で判定する適用期間。日本時間で保存し、NULL側は期間の制限なし。
    WeekdayRestrictionStartAt = Column(DateTime, nullable=True)
    WeekdayRestrictionEndAt = Column(DateTime, nullable=True)

    # この工程を実行できる設備または設備グループ。作業時間は工程で共用する。
    resources = relationship(
        "ProductProcessResource", cascade="all, delete-orphan", lazy="selectin"
    )


class ProductProcessResource(AuditMixin, Base):
    """工程リソース候補マスタ — 工程を実行できるリソースまたはグループ。"""

    __tablename__ = "M_ProductProcessResources"
    __table_args__ = (
        CheckConstraint(
            "(ResourceID IS NULL AND ResourceGroupID IS NOT NULL) OR "
            "(ResourceID IS NOT NULL AND ResourceGroupID IS NULL)",
            name="ResourceOrGroup",
        ),
    )
    # 実行候補の識別番号と、その候補が属する工程。
    ProductProcessResourceID = Column(Integer, primary_key=True, autoincrement=True)
    ProductProcessID = Column(
        Integer, ForeignKey("M_ProductProcesses.ProductProcessID", ondelete="CASCADE"), nullable=False
    )
    # 設備またはグループのどちらか一方だけを指定する。
    ResourceID = Column(Integer, ForeignKey("M_Resources.ResourceID"), nullable=True)
    ResourceGroupID = Column(Integer, ForeignKey("M_ResourceGroups.ResourceGroupID"), nullable=True)


# 日単位計画では、製品ごとの工程区分で設備候補を共有する。
class ProductProcessGroupResource(AuditMixin, Base):
    """製品×工程区分に属するリソースまたはリソースグループの候補。"""

    __tablename__ = "M_ProductProcessGroupResources"
    __table_args__ = (
        UniqueConstraint("ProductID", "ProcessGroupID", "ResourceID", "ResourceGroupID"),
        CheckConstraint(
            "(ResourceID IS NULL AND ResourceGroupID IS NOT NULL) OR "
            "(ResourceID IS NOT NULL AND ResourceGroupID IS NULL)",
            name="ResourceOrGroup",
        ),
    )
    ProductProcessGroupResourceID = Column(Integer, primary_key=True, autoincrement=True)
    ProductID = Column(Integer, ForeignKey("M_Product.ProductID", ondelete="CASCADE"), nullable=False)
    ProcessGroupID = Column(Integer, ForeignKey("M_ProcessGroups.ProcessGroupID"), nullable=False)
    ResourceID = Column(Integer, ForeignKey("M_Resources.ResourceID"), nullable=True)
    ResourceGroupID = Column(Integer, ForeignKey("M_ResourceGroups.ResourceGroupID"), nullable=True)


# ---------------------------------------------------------------- 作業者
class WorkerRole(AuditMixin, SoftDeleteMixin, Base):
    """拠点ごとの役割。論理削除済みの名称は再登録できる。"""

    __tablename__ = "M_WorkerRoles"
    __table_args__ = (
        Index(
            "UX_M_WorkerRoles_ActiveName", "LocationID", "WorkerRoleName", unique=True,
            mssql_where=text("[DeleteFlag] = 0"), sqlite_where=text("DeleteFlag = 0"),
        ),
    )
    # 同じ役割名でも拠点ごとに独立して管理する。
    WorkerRoleID = Column(Integer, primary_key=True, autoincrement=True)
    LocationID = Column(Integer, ForeignKey("M_Locations.LocationID"), nullable=False)
    WorkerRoleName = Column(String(100), nullable=False)
    SortOrder = Column(Integer, nullable=False, default=1, server_default=text("1"))
    Remarks = Column(String(500), nullable=True)


class Worker(SoftDeleteMixin, Base):
    """作業者本人の情報と、日単位計算で使う1日の作業台数上限を保持する。"""

    __tablename__ = "M_Workers"
    __table_args__ = (
        CheckConstraint("DailyCapacityQuantity IS NULL OR DailyCapacityQuantity > 0", name="DailyCapacityQuantity"),
    )
    # 作業者の識別番号と所属拠点。
    WorkerID = Column(Integer, primary_key=True, autoincrement=True)
    LocationID = Column(Integer, ForeignKey("M_Locations.LocationID"), nullable=False)
    # 作業者名、日単位計算の1日作業台数上限（NULLは上限なし）、管理上の補足。
    WorkerName = Column(String(100), nullable=False)
    # 役割を使わない拠点では未設定のまま保持する。
    WorkerRoleID = Column(Integer, ForeignKey("M_WorkerRoles.WorkerRoleID"), nullable=True)
    DailyCapacityQuantity = Column(Numeric(18, 3), nullable=True)
    Remarks = Column(String(500), nullable=True)


class WorkerDailyQuantityException(AuditMixin, Base):
    """指定期間内の作業者の1日上限を置き換える。"""

    __tablename__ = "M_WorkerDailyQuantityExceptions"
    __table_args__ = (
        CheckConstraint("StartDate <= EndDate", name="DateRange"),
        CheckConstraint("DailyCapacityQuantity > 0", name="Quantity"),
        Index("IX_M_WorkerDailyQuantityExceptions_WorkerID_StartDate", "WorkerID", "StartDate"),
    )

    WorkerDailyQuantityExceptionID = Column(Integer, primary_key=True, autoincrement=True)
    WorkerID = Column(Integer, ForeignKey("M_Workers.WorkerID"), nullable=False)
    StartDate = Column(Date, nullable=False)
    EndDate = Column(Date, nullable=False)
    DailyCapacityQuantity = Column(Numeric(18, 3), nullable=False)
    Remarks = Column(String(500), nullable=True)


class ResourceDailyQuantityException(AuditMixin, Base):
    """指定期間内のリソースの1日上限を置き換える。"""

    __tablename__ = "M_ResourceDailyQuantityExceptions"
    __table_args__ = (
        CheckConstraint("StartDate <= EndDate", name="DateRange"),
        CheckConstraint("DailyCapacityQuantity >= 1", name="Quantity"),
        Index("IX_M_ResourceDailyQuantityExceptions_ResourceID_StartDate", "ResourceID", "StartDate"),
    )

    ResourceDailyQuantityExceptionID = Column(Integer, primary_key=True, autoincrement=True)
    ResourceID = Column(Integer, ForeignKey("M_Resources.ResourceID"), nullable=False)
    StartDate = Column(Date, nullable=False)
    EndDate = Column(Date, nullable=False)
    DailyCapacityQuantity = Column(Integer, nullable=False)
    Remarks = Column(String(500), nullable=True)


class WorkerSkillMap(Base):
    """作業者と製品工程の担当可否・優先割当・工程別日上限。全工程分の組合せを保存する。"""

    __tablename__ = "M_WorkerSkillMap"
    # 同じ担当関係を重複させず、担当不可時の優先指定を防ぎ、設定する工程別日上限は正の数量に限定する。
    __table_args__ = (
        UniqueConstraint("WorkerID", "ProductProcessID"),
        CheckConstraint("CanExecute = 1 OR IsPriority = 0", name="PriorityRequiresCanExecute"),
        CheckConstraint("MaxDailyProcessQuantity IS NULL OR MaxDailyProcessQuantity > 0", name="MaxDailyProcessQuantity"),
    )
    # 担当関係の識別番号と、作業者・製品工程への参照。
    WorkerSkillMapID = Column(Integer, primary_key=True, autoincrement=True)
    WorkerID = Column(Integer, ForeignKey("M_Workers.WorkerID"), nullable=False)
    ProductProcessID = Column(
        Integer, ForeignKey("M_ProductProcesses.ProductProcessID", ondelete="CASCADE"), nullable=False
    )
    # 新しい担当関係は不可・通常優先度から開始する。工程別日上限のNULLは追加制限なし。
    CanExecute = Column(Boolean, nullable=False, default=False)
    # 教育対象などで優先的に割り当てる場合はTrue。担当不可（CanExecute=False）のときは常にFalse。
    IsPriority = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    MaxDailyProcessQuantity = Column(Numeric(18, 3), nullable=True)
    # 担当不可の理由などを記録する補足。
    Remarks = Column(String(500), nullable=True)


# 日単位計画では、作業者の担当可否と教育向け優先割当を製品×工程区分の単位で管理する。
class WorkerProcessGroupSkillMap(Base):
    """作業者と製品×工程区分の担当可否・優先割当。日単位計算のスキルマップを保持する。"""

    __tablename__ = "M_WorkerProcessGroupSkillMap"
    __table_args__ = (
        UniqueConstraint("WorkerID", "ProductID", "ProcessGroupID"),
        CheckConstraint("CanExecute = 1 OR IsPriority = 0", name="PriorityRequiresCanExecute"),
    )
    # 担当関係の識別番号と、作業者・製品・工程区分への参照。
    WorkerProcessGroupSkillMapID = Column(Integer, primary_key=True, autoincrement=True)
    WorkerID = Column(Integer, ForeignKey("M_Workers.WorkerID"), nullable=False)
    ProductID = Column(Integer, ForeignKey("M_Product.ProductID", ondelete="CASCADE"), nullable=False)
    ProcessGroupID = Column(Integer, ForeignKey("M_ProcessGroups.ProcessGroupID"), nullable=False)
    # 新しい担当関係は不可・通常優先度から開始する。
    CanExecute = Column(Boolean, nullable=False, default=False)
    # 教育対象などで優先的に割り当てる場合はTrue。担当不可（CanExecute=False）のときは常にFalse。
    IsPriority = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    # 担当不可の理由などを記録する補足。
    Remarks = Column(String(500), nullable=True)


# 日単位計画で作業者×工程区分ごとに1日上限から除外（別枠扱い）する台数を管理する。
class WorkerExcludeProcessGroupDailyCap(AuditMixin, Base):
    """作業者×工程区分の作業負荷除外設定。"""

    __tablename__ = "M_WorkerExcludeProcessGroupDailyCap"
    __table_args__ = (
        UniqueConstraint("WorkerID", "ProcessGroupID"),
        CheckConstraint("ExcludeQuantity > 0", name="ExcludeQuantity"),
    )
    # 除外設定の識別番号と、対象作業者・工程区分への参照。
    WorkerExcludeProcessGroupDailyCapID = Column(Integer, primary_key=True, autoincrement=True)
    WorkerID = Column(Integer, ForeignKey("M_Workers.WorkerID"), nullable=False)
    ProcessGroupID = Column(Integer, ForeignKey("M_ProcessGroups.ProcessGroupID"), nullable=False)
    # 1日あたり作業者上限から除外する台数（超過分のみ上限へ合算）。
    ExcludeQuantity = Column(Numeric(18, 3), nullable=False)
    # 0（False）は通常日のみ除外適用、1（True）は日別上限例外日にも除外適用。
    ApplyOnExceptionDays = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    # 設定理由などの補足。
    Remarks = Column(String(500), nullable=True)


class WorkerCalendar(AuditMixin, SoftDeleteMixin, Base):
    """作業者の週次勤務。1行で1曜日・同日内の1時間帯を表す。"""

    __tablename__ = "M_WorkerCalendars"
    # 既存カレンダーと同じ曜日番号と、同日内の勤務時刻だけを許可する。
    __table_args__ = (
        CheckConstraint("DayOfWeek BETWEEN 0 AND 6", name="DayOfWeek"),
        CheckConstraint("EndTime > StartTime", name="EndAfterStart"),
    )
    # ユーザー指定の列名で勤務行を識別し、作業者へ関連付ける。
    WorkerCalendarsID = Column(Integer, primary_key=True, autoincrement=True)
    WorkerID = Column(Integer, ForeignKey("M_Workers.WorkerID"), nullable=False)
    # 日曜0～土曜6の曜日と、日本時間の勤務開始・終了時刻。
    DayOfWeek = Column(SmallInteger, nullable=False)
    StartTime = Column(Time, nullable=False)
    EndTime = Column(Time, nullable=False)
    # 午前・午後などの勤務名。
    WorkName = Column(String(50), nullable=True)


# 作業者へ直接関連付けた例外休日を保持し、通常稼働時間の追加・削除から独立させる。
class WorkerCalendarException(AuditMixin, Base):
    """作業者の例外休日・不在日時。本人のWorkerIDを直接参照する。"""

    __tablename__ = "M_WorkerCalendarExceptions"
    # 日付を含め、終了が開始より後になる不在だけを保存する。
    __table_args__ = (CheckConstraint("EndAt > StartAt", name="EndAfterStart"),)
    # 例外休日の識別番号と、直接の適用先となる作業者。
    ExceptionID = Column(Integer, primary_key=True, autoincrement=True)
    WorkerID = Column(Integer, ForeignKey("M_Workers.WorkerID"), nullable=False)
    # 例外期間は日本時間の日時として保持し、複数日にまたがる期間も許可する。
    StartAt = Column(DateTime, nullable=False)
    EndAt = Column(DateTime, nullable=False)
    # 0（False）は例外休日・不在、1（True）は例外稼働日・特別出勤。既定は休日。
    IsWorking = Column(Boolean, nullable=False, default=False, server_default=text("0"))
    # ユーザー指定の単数形Remarkで理由・備考を記録する。
    Remark = Column(String(500), nullable=True)
