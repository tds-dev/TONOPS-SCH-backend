-- 2026-12-24: 作業者×工程区分の作業負荷除外マスタ（M_WorkerExcludeProcessGroupDailyCap）と計画×オーダー備考テーブル（T_PlanOrderRemarks）を追加し、T_Orders.WBSNumberをNULL許可へ変更。
-- 2026-12-21: M_ProductProcessesにExcludeFromDailyCap（既定0）を追加。M_Resources.CapacityをMaxConcurrency、M_Workers・M_WorkerDailyQuantityExceptionsのMaxDailyQuantityをDailyCapacityQuantityへ改名。
-- 2026-12-17: 拠点別の役割マスタと、作業者・製品工程・タスクの任意の役割を追加。
-- 2026-12-14: M_CalendarExceptions・M_WorkerCalendarExceptionsに例外稼働日・休日を区別するIsWorking（0=休日、1=稼働日）を追加。
-- 2026-11-30: 日単位計算向けに製品×工程区分単位の作業者スキルマップ（M_WorkerProcessGroupSkillMap、教育向け優先割当IsPriorityを含む）を追加し、M_ProductProcesses.ProcessingMinutesをNULL許可、M_ResourceGroups・M_Resourcesに対象工程区分（ProcessGroupID）、M_ProductProcesses.IsInspectionReportTargetFlagとT_Orders.InspectionReportDeadLine（検査成績書納期）を追加。
-- 2026-11-26: M_Resources.CapacityをNULL許可とし、M_Resources.DailyCapacityQuantityとM_ProductProcesses.MaxHolidaysAfterを反映。M_WorkerSkillMap.MaxDailyQuantityをMaxDailyProcessQuantityへ改名。T_Plans.RowVer・T_PlanAssignments.Units・T_PlanAssignments.RowVerを削除。
-- 2026-11-24: 日単位計算モード（フェーズ1）対応。M_ProcessGroupsを追加し、製品・工程・作業者の日次列とT_PlanAssignmentsのResourceID/WorkerIDのNULL許可を反映。
-- 2026-11-20: T_Orders.WorkerIDを廃止し、監査列のないT_OrderWorkersで複数の担当者を保持する。
-- 段取り替えは切替前後の製品工程IDを参照し、NULLは任意の工程を表す。
-- 作業者の例外休日はWorkerIDで本人へ直接関連付け、通常稼働時間とは独立して保持する。
-- 2026-11-16: 拠点のCalendarIDを廃止し、週間勤務・停止予定をLocationIDで直接関連付ける。
-- 2026-11-13: 旧属性定義・ルールを廃止。曜日制限は製品工程へ保存。
-- 製品・工程・実行候補の3階層を含む、新規DB用のテーブル・制約・索引作成SQL。
-- 改名したID・名称と外部キーを統一し、出荷日時は必須入力として保持する。
-- オーダーは種別・計画の管理元・属性、タスクは作業番号・集約指定・進捗率・属性の列を持たない。
-- 設備の費用・属性、オーダーとタスクの親ID、節目指定・予定工数の6列は持たない。
-- 組織と勤務パターンは廃止し、拠点ごとの曜日・時間帯をM_Calendarsへ直接保存する。
-- 曜日勤務の時刻はTIME、休日・停止の例外日時は日本時間のDATETIME2とする。
-- 工程番号はアプリの保存処理で製品ごとに1からの連番へ整え、重複指定時は順番を交換する。
-- タスクの設備候補・前後関係は製品工程から利用時に組み立て、専用の複製テーブルは作成しない。

-- DBを削除した後、create_database_sqlserver.sql、このSQL、seed_demo_sqlserver.sqlの順で再作成する。

-- 2026-11-12: 設備は所属拠点の勤務を共有し、計算時間上限を廃止。作業中実績はEndAt・StatusともNULL。
USE [TONOPS-SCH];
GO

CREATE TABLE [M_Locations] (
	[LocationID] INTEGER NOT NULL IDENTITY, 
	[LocationName] NVARCHAR(100) NOT NULL, 
	-- 計算時間の単位。MINUTEは分単位、DAYは日単位。
	[LocationTimeUnit] NVARCHAR(10) NOT NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	[DeleteFlag] BIT NOT NULL, 
	CONSTRAINT [PK_M_Locations] PRIMARY KEY ([LocationID]),
	CONSTRAINT [CK_M_Locations_LocationTimeUnit] CHECK (LocationTimeUnit IN ('MINUTE','DAY'))
);
GO

CREATE TABLE [M_Calendars] (
	[CalendarID] INTEGER NOT NULL IDENTITY, 
	[LocationID] INTEGER NOT NULL, 
	[DayOfWeek] SMALLINT NOT NULL, 
	[StartTime] DATETIME NOT NULL, 
	[EndTime] DATETIME NOT NULL, 
	[WorkName] NVARCHAR(50) NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	[DeleteFlag] BIT NOT NULL, 
	CONSTRAINT [PK_M_Calendars] PRIMARY KEY ([CalendarID]), 
	CONSTRAINT [CK_M_Calendars_DayOfWeek] CHECK (DayOfWeek BETWEEN 0 AND 6), 
	CONSTRAINT [CK_M_Calendars_EndAfterStart] CHECK (EndTime > StartTime), 
	CONSTRAINT [FK_M_Calendars_LocationID_M_Locations] FOREIGN KEY([LocationID]) REFERENCES [M_Locations] ([LocationID])
);
GO

CREATE TABLE [M_ProcessGroups] (
	[ProcessGroupID] INTEGER NOT NULL IDENTITY, 
	[LocationID] INTEGER NOT NULL, 
	[ProcessGroupName] NVARCHAR(100) NOT NULL, 
	[SortOrder] INTEGER NOT NULL DEFAULT 1, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	[DeleteFlag] BIT NOT NULL, 
	CONSTRAINT [PK_M_ProcessGroups] PRIMARY KEY ([ProcessGroupID]), 
	CONSTRAINT [UQ_M_ProcessGroups_LocationID_ProcessGroupName] UNIQUE ([LocationID], [ProcessGroupName]), 
	CONSTRAINT [FK_M_ProcessGroups_LocationID_M_Locations] FOREIGN KEY([LocationID]) REFERENCES [M_Locations] ([LocationID])
);
GO

CREATE TABLE [M_ResourceGroups] (
	[ResourceGroupID] INTEGER NOT NULL IDENTITY, 
	[LocationID] INTEGER NOT NULL, 
	-- 使用対象の工程区分。NULLは全工程区分で共通利用可能。
	[ProcessGroupID] INTEGER NULL, 
	[GroupName] NVARCHAR(100) NOT NULL, 
	[SortOrder] INTEGER NOT NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	[DeleteFlag] BIT NOT NULL, 
	CONSTRAINT [PK_M_ResourceGroups] PRIMARY KEY ([ResourceGroupID]), 
	CONSTRAINT [FK_M_ResourceGroups_LocationID_M_Locations] FOREIGN KEY([LocationID]) REFERENCES [M_Locations] ([LocationID]), 
	CONSTRAINT [FK_M_ResourceGroups_ProcessGroupID_M_ProcessGroups] FOREIGN KEY([ProcessGroupID]) REFERENCES [M_ProcessGroups] ([ProcessGroupID])
);
GO

CREATE TABLE [M_CalculationSettings] (
	[CalculationSettingID] INTEGER NOT NULL IDENTITY, 
	[LocationID] INTEGER NOT NULL, 
	[CalculationSettingName] NVARCHAR(100) NOT NULL, 
	[TimeUnit] NVARCHAR(10) NOT NULL, 
	[DeadLineConstraintType] NVARCHAR(10) NOT NULL DEFAULT 'SOFT', 
	-- ソルバーの計算時間上限（分）。1～10分の範囲で指定し、既定は1分。
	[CalculationTime] INTEGER NOT NULL DEFAULT 1, 
	[Unscheduled] INTEGER NULL, 
	[DeadLine] INTEGER NULL, 
	[IsInspectionReportDeadline] INTEGER NULL, 
	[LateShift] INTEGER NULL, 
	[EarlyShift] INTEGER NULL, 
	[WorkerPriority] INTEGER NULL, 
	[Stability] INTEGER NULL, 
	-- 日単位計算で同じ製品・同じリソースの工程区分を固める重み（NULLは標準値、0は評価しない）と対象稼働日数範囲（0は無効）。
	[Grouping] INTEGER NULL, 
	[GroupingRangeDays] INTEGER NOT NULL DEFAULT 0, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [PK_M_CalculationSettings] PRIMARY KEY ([CalculationSettingID]), 
	CONSTRAINT [CK_M_CalculationSettings_TimeUnit] CHECK (TimeUnit IN ('MINUTE','DAY')), 
	CONSTRAINT [CK_M_CalculationSettings_DeadLineConstraintType] CHECK (DeadLineConstraintType IN ('HARD','SOFT')), 
	CONSTRAINT [CK_M_CalculationSettings_CalculationTime] CHECK (CalculationTime BETWEEN 1 AND 10), 
	CONSTRAINT [CK_M_CalculationSettings_Unscheduled] CHECK (Unscheduled IS NULL OR Unscheduled >= 0), 
	CONSTRAINT [CK_M_CalculationSettings_DeadLine] CHECK (DeadLine IS NULL OR DeadLine >= 0), 
	CONSTRAINT [CK_M_CalculationSettings_IsInspectionReportDeadline] CHECK (IsInspectionReportDeadline IS NULL OR IsInspectionReportDeadline >= 0), 
	CONSTRAINT [CK_M_CalculationSettings_LateShift] CHECK (LateShift IS NULL OR LateShift >= 0), 
	CONSTRAINT [CK_M_CalculationSettings_EarlyShift] CHECK (EarlyShift IS NULL OR EarlyShift >= 0), 
	CONSTRAINT [CK_M_CalculationSettings_WorkerPriority] CHECK (WorkerPriority IS NULL OR WorkerPriority >= 0), 
	CONSTRAINT [CK_M_CalculationSettings_Stability] CHECK (Stability IS NULL OR Stability >= 0), 
	CONSTRAINT [CK_M_CalculationSettings_Grouping] CHECK (Grouping IS NULL OR Grouping >= 0), 
	CONSTRAINT [CK_M_CalculationSettings_GroupingRangeDays] CHECK (GroupingRangeDays >= 0), 
	CONSTRAINT [FK_M_CalculationSettings_LocationID_M_Locations] FOREIGN KEY([LocationID]) REFERENCES [M_Locations] ([LocationID])
);
GO

CREATE TABLE [M_Product] (
	[ProductID] INTEGER NOT NULL IDENTITY, 
	[LocationID] INTEGER NOT NULL, 
	[ProductName] NVARCHAR(100) NOT NULL, 
	[ProductCode] NVARCHAR(100) NULL,
	[ExcludeFromDailyCap] BIT NOT NULL DEFAULT 0,
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	[DeleteFlag] BIT NOT NULL, 
	CONSTRAINT [PK_M_Product] PRIMARY KEY ([ProductID]), 
	CONSTRAINT [UQ_M_Product_LocationID_ProductName] UNIQUE ([LocationID], [ProductName]), 
	CONSTRAINT [FK_M_Product_LocationID_M_Locations] FOREIGN KEY([LocationID]) REFERENCES [M_Locations] ([LocationID])
);
GO

CREATE TABLE [M_WorkerRoles] (
	[WorkerRoleID] INTEGER NOT NULL IDENTITY,
	[LocationID] INTEGER NOT NULL,
	[WorkerRoleName] NVARCHAR(100) NOT NULL,
	[SortOrder] INTEGER NOT NULL DEFAULT 1,
	[Remarks] NVARCHAR(500) NULL,
	[CreatedAt] DATETIME2(7) NOT NULL,
	[CreatedBy] NVARCHAR(254) NULL,
	[UpdatedAt] DATETIME2(7) NULL,
	[UpdatedBy] NVARCHAR(254) NULL,
	[DeleteFlag] BIT NOT NULL,
	CONSTRAINT [PK_M_WorkerRoles] PRIMARY KEY ([WorkerRoleID]),
	CONSTRAINT [FK_M_WorkerRoles_LocationID_M_Locations] FOREIGN KEY([LocationID]) REFERENCES [M_Locations] ([LocationID])
);
GO

-- 拠点内の有効な役割名だけを一意にする。
CREATE UNIQUE INDEX [UX_M_WorkerRoles_ActiveName]
	ON [M_WorkerRoles] ([LocationID], [WorkerRoleName]) WHERE [DeleteFlag] = 0;
GO

CREATE TABLE [M_Workers] (
	[WorkerID] INTEGER NOT NULL IDENTITY, 
	[LocationID] INTEGER NOT NULL, 
	[WorkerName] NVARCHAR(100) NOT NULL, 
	[WorkerRoleID] INTEGER NULL,
	[DailyCapacityQuantity] NUMERIC(18, 3) NULL, 
	[Remarks] NVARCHAR(500) NULL, 
	[DeleteFlag] BIT NOT NULL, 
	CONSTRAINT [PK_M_Workers] PRIMARY KEY ([WorkerID]), 
	CONSTRAINT [CK_M_Workers_DailyCapacityQuantity] CHECK (DailyCapacityQuantity IS NULL OR DailyCapacityQuantity > 0), 
	CONSTRAINT [FK_M_Workers_WorkerRoleID_M_WorkerRoles] FOREIGN KEY([WorkerRoleID]) REFERENCES [M_WorkerRoles] ([WorkerRoleID]),
	CONSTRAINT [FK_M_Workers_LocationID_M_Locations] FOREIGN KEY([LocationID]) REFERENCES [M_Locations] ([LocationID])
);
GO

CREATE TABLE [M_CalendarExceptions] (
	[ExceptionID] INTEGER NOT NULL IDENTITY, 
	[LocationID] INTEGER NOT NULL, 
	[StartAt] DATETIME2(7) NOT NULL, 
	[EndAt] DATETIME2(7) NOT NULL, 
	-- 0は例外休日・停止、1は例外稼働日・特別稼働。
	[IsWorking] BIT NOT NULL DEFAULT 0, 
	[Reason] NVARCHAR(100) NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [PK_M_CalendarExceptions] PRIMARY KEY ([ExceptionID]), 
	CONSTRAINT [CK_M_CalendarExceptions_EndAfterStart] CHECK (EndAt > StartAt), 
	CONSTRAINT [FK_M_CalendarExceptions_LocationID_M_Locations] FOREIGN KEY([LocationID]) REFERENCES [M_Locations] ([LocationID])
);
GO

CREATE TABLE [M_Resources] (
	[ResourceID] INTEGER NOT NULL IDENTITY, 
	[LocationID] INTEGER NOT NULL, 
	[ResourceGroupID] INTEGER NULL, 
	-- 使用対象の工程区分。NULLは全工程区分で共通利用可能。
	[ProcessGroupID] INTEGER NULL, 
	[ResourceName] NVARCHAR(100) NOT NULL, 
	[MaxConcurrency] NUMERIC(9, 2) NULL, 
	[DailyCapacityHours] NUMERIC(5, 2) NULL, 
	-- 1日の稼働上限数量。未設定はNULL。
	[DailyCapacityQuantity] INTEGER NULL, 
	[SortOrder] INTEGER NOT NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	[DeleteFlag] BIT NOT NULL, 
	CONSTRAINT [PK_M_Resources] PRIMARY KEY ([ResourceID]), 
	CONSTRAINT [CK_M_Resources_DailyCapacityQuantity] CHECK (DailyCapacityQuantity IS NULL OR DailyCapacityQuantity >= 1), 
	CONSTRAINT [FK_M_Resources_LocationID_M_Locations] FOREIGN KEY([LocationID]) REFERENCES [M_Locations] ([LocationID]), 
	CONSTRAINT [FK_M_Resources_ResourceGroupID_M_ResourceGroups] FOREIGN KEY([ResourceGroupID]) REFERENCES [M_ResourceGroups] ([ResourceGroupID]), 
	CONSTRAINT [FK_M_Resources_ProcessGroupID_M_ProcessGroups] FOREIGN KEY([ProcessGroupID]) REFERENCES [M_ProcessGroups] ([ProcessGroupID])
);
GO

-- リソースの担当作業者は複数行で保持する。未登録（0件）のリソースは作業者制限なし（スキルマップのみで割付）。
CREATE TABLE [M_ResourceWorkers] (
	[ResourceWorkerID] INTEGER NOT NULL IDENTITY,
	[ResourceID] INTEGER NOT NULL,
	[WorkerID] INTEGER NOT NULL,
	CONSTRAINT [PK_M_ResourceWorkers] PRIMARY KEY ([ResourceWorkerID]),
	CONSTRAINT [UQ_M_ResourceWorkers_ResourceID_WorkerID] UNIQUE ([ResourceID], [WorkerID]),
	CONSTRAINT [FK_M_ResourceWorkers_ResourceID_M_Resources] FOREIGN KEY([ResourceID]) REFERENCES [M_Resources] ([ResourceID]),
	CONSTRAINT [FK_M_ResourceWorkers_WorkerID_M_Workers] FOREIGN KEY([WorkerID]) REFERENCES [M_Workers] ([WorkerID])
);
GO

-- 対象と期間を指定して、通常の1日上限を置き換える。
CREATE TABLE [M_WorkerDailyQuantityExceptions] (
    [WorkerDailyQuantityExceptionID] INTEGER NOT NULL IDENTITY,
    [WorkerID] INTEGER NOT NULL,
    [StartDate] DATE NOT NULL,
    [EndDate] DATE NOT NULL,
    [DailyCapacityQuantity] NUMERIC(18, 3) NOT NULL,
    [Remarks] NVARCHAR(500) NULL,
    [CreatedAt] DATETIME2(7) NOT NULL,
    [CreatedBy] NVARCHAR(254) NULL,
    [UpdatedAt] DATETIME2(7) NULL,
    [UpdatedBy] NVARCHAR(254) NULL,
    CONSTRAINT [PK_M_WorkerDailyQuantityExceptions] PRIMARY KEY ([WorkerDailyQuantityExceptionID]),
    CONSTRAINT [FK_M_WorkerDailyQuantityExceptions_WorkerID] FOREIGN KEY ([WorkerID]) REFERENCES [M_Workers] ([WorkerID]),
    CONSTRAINT [CK_M_WorkerDailyQuantityExceptions_DateRange] CHECK ([StartDate] <= [EndDate]),
    CONSTRAINT [CK_M_WorkerDailyQuantityExceptions_Quantity] CHECK ([DailyCapacityQuantity] > 0)
);
GO

CREATE INDEX [IX_M_WorkerDailyQuantityExceptions_WorkerID_StartDate]
    ON [M_WorkerDailyQuantityExceptions] ([WorkerID], [StartDate]);
GO

CREATE TABLE [M_ResourceDailyQuantityExceptions] (
    [ResourceDailyQuantityExceptionID] INTEGER NOT NULL IDENTITY,
    [ResourceID] INTEGER NOT NULL,
    [StartDate] DATE NOT NULL,
    [EndDate] DATE NOT NULL,
    [DailyCapacityQuantity] INTEGER NOT NULL,
    [Remarks] NVARCHAR(500) NULL,
    [CreatedAt] DATETIME2(7) NOT NULL,
    [CreatedBy] NVARCHAR(254) NULL,
    [UpdatedAt] DATETIME2(7) NULL,
    [UpdatedBy] NVARCHAR(254) NULL,
    CONSTRAINT [PK_M_ResourceDailyQuantityExceptions] PRIMARY KEY ([ResourceDailyQuantityExceptionID]),
    CONSTRAINT [FK_M_ResourceDailyQuantityExceptions_ResourceID] FOREIGN KEY ([ResourceID]) REFERENCES [M_Resources] ([ResourceID]),
    CONSTRAINT [CK_M_ResourceDailyQuantityExceptions_DateRange] CHECK ([StartDate] <= [EndDate]),
    CONSTRAINT [CK_M_ResourceDailyQuantityExceptions_Quantity] CHECK ([DailyCapacityQuantity] >= 1)
);
GO

CREATE INDEX [IX_M_ResourceDailyQuantityExceptions_ResourceID_StartDate]
    ON [M_ResourceDailyQuantityExceptions] ([ResourceID], [StartDate]);
GO

CREATE TABLE [M_ProductSwitchTimes] (
	[ProductSwitchTimeID] INTEGER NOT NULL IDENTITY, 
	[LocationID] INTEGER NOT NULL, 
	[ProductSwitchTimeName] NVARCHAR(100) NOT NULL, 
	[ResourceID] INTEGER NULL,
	[ResourceGroupID] INTEGER NULL, 
	[DefaultMinutes] INTEGER NOT NULL, 
	[IsActive] BIT NOT NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [PK_M_ProductSwitchTimes] PRIMARY KEY ([ProductSwitchTimeID]), 
	CONSTRAINT [CK_M_ProductSwitchTimes_ResourceScope] CHECK (ResourceID IS NULL OR ResourceGroupID IS NULL),
	CONSTRAINT [FK_M_ProductSwitchTimes_ResourceID_M_Resources] FOREIGN KEY([ResourceID]) REFERENCES [M_Resources] ([ResourceID]),
	CONSTRAINT [FK_M_ProductSwitchTimes_LocationID_M_Locations] FOREIGN KEY([LocationID]) REFERENCES [M_Locations] ([LocationID]), 
	CONSTRAINT [FK_M_ProductSwitchTimes_ResourceGroupID_M_ResourceGroups] FOREIGN KEY([ResourceGroupID]) REFERENCES [M_ResourceGroups] ([ResourceGroupID])
);
GO

CREATE TABLE [M_ProductProcesses] (
	[ProductProcessID] INTEGER NOT NULL IDENTITY, 
	[ProductID] INTEGER NOT NULL, 
	[SequenceNumber] INTEGER NOT NULL, 
	[ProcessName] NVARCHAR(100) NOT NULL, 
	[ProcessGroupID] INTEGER NULL, 
	[DefaultWorkerRoleID] INTEGER NULL,
	[DefaultWorkerCount] INT NOT NULL CONSTRAINT [DF_M_ProductProcesses_DefaultWorkerCount] DEFAULT (1),
	-- 作業時間は工程共通。日単位計算では不要のためNULLを許可し、設備候補には複製しない。
	[SetupMinutes] INTEGER NULL, 
	[FixedMinutes] INTEGER NULL, 
	[ProcessingMinutes] NUMERIC(12, 4) NULL, 
	[MinLagAfterMin] INTEGER NOT NULL, 
	[MaxLagAfterMin] INTEGER NULL, 
	-- 出荷前または出荷後の作業開始日目安（稼働日数）。両方NULLなら目安のない出荷前工程。
	[StandardOffsetDaysBefore] INTEGER NULL,
	[StandardOffsetDaysAfter] INTEGER NULL, 
	[DurationDays] INTEGER NOT NULL DEFAULT 1, 
	[MinLagDays] INTEGER NOT NULL DEFAULT 0, 
	[MaxLagDays] INTEGER NULL, 
	[MaxHolidaysAfter] INTEGER NULL, 
	-- 検査成績書発行のために完了が必要な対象工程（校正工程など）なら1、通常は0。
	[IsInspectionReportTargetFlag] BIT NOT NULL DEFAULT 0, 
	-- 日単位計算で作業者・設備の1日台数上限から除外する工程（夜間エイジングなど）なら1、通常は0。
	[ExcludeFromDailyCap] BIT NOT NULL DEFAULT 0, 
	[AllowedWeekdaysJSON] NVARCHAR(max) NOT NULL DEFAULT '[0,1,2,3,4,5,6]', 
	[WeekdayRestrictionEnabled] BIT NOT NULL DEFAULT 1, 
	[WeekdayRestrictionStartAt] DATETIME2(7) NULL, 
	[WeekdayRestrictionEndAt] DATETIME2(7) NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [CK_M_ProductProcesses_DefaultWorkerCount] CHECK (DefaultWorkerCount >= 1),
	CONSTRAINT [PK_M_ProductProcesses] PRIMARY KEY ([ProductProcessID]), 
	CONSTRAINT [UQ_M_ProductProcesses_ProductID_SequenceNumber] UNIQUE ([ProductID], [SequenceNumber]), 
	CONSTRAINT [CK_M_ProductProcesses_StandardOffsetDaysBefore] CHECK (StandardOffsetDaysBefore IS NULL OR StandardOffsetDaysBefore >= 0),
	CONSTRAINT [CK_M_ProductProcesses_StandardOffsetDaysAfter] CHECK (StandardOffsetDaysAfter IS NULL OR StandardOffsetDaysAfter >= 1),
	CONSTRAINT [CK_M_ProductProcesses_StandardOffsetExclusive] CHECK (StandardOffsetDaysBefore IS NULL OR StandardOffsetDaysAfter IS NULL), 
	CONSTRAINT [CK_M_ProductProcesses_DurationDays] CHECK (DurationDays >= 1), 
	CONSTRAINT [CK_M_ProductProcesses_MinLagDays] CHECK (MinLagDays >= 0), 
	CONSTRAINT [CK_M_ProductProcesses_LagDaysRange] CHECK (MaxLagDays IS NULL OR MaxLagDays >= MinLagDays), 
	CONSTRAINT [CK_M_ProductProcesses_MaxHolidaysAfter] CHECK (MaxHolidaysAfter IS NULL OR MaxHolidaysAfter >= 0), 
	CONSTRAINT [CK_M_ProductProcesses_WeekdayRestrictionPeriod] CHECK (WeekdayRestrictionStartAt IS NULL OR WeekdayRestrictionEndAt IS NULL OR WeekdayRestrictionStartAt <= WeekdayRestrictionEndAt), 
	CONSTRAINT [FK_M_ProductProcesses_DefaultWorkerRoleID_M_WorkerRoles] FOREIGN KEY([DefaultWorkerRoleID]) REFERENCES [M_WorkerRoles] ([WorkerRoleID]),
	CONSTRAINT [FK_M_ProductProcesses_ProductID_M_Product] FOREIGN KEY([ProductID]) REFERENCES [M_Product] ([ProductID]) ON DELETE CASCADE, 
	CONSTRAINT [FK_M_ProductProcesses_ProcessGroupID_M_ProcessGroups] FOREIGN KEY([ProcessGroupID]) REFERENCES [M_ProcessGroups] ([ProcessGroupID])
);
GO

CREATE TABLE [M_WorkerCalendars] (
	[WorkerCalendarsID] INTEGER NOT NULL IDENTITY, 
	[WorkerID] INTEGER NOT NULL, 
	[DayOfWeek] SMALLINT NOT NULL, 
	[StartTime] DATETIME NOT NULL, 
	[EndTime] DATETIME NOT NULL, 
	[WorkName] NVARCHAR(50) NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	[DeleteFlag] BIT NOT NULL, 
	CONSTRAINT [PK_M_WorkerCalendars] PRIMARY KEY ([WorkerCalendarsID]), 
	CONSTRAINT [CK_M_WorkerCalendars_DayOfWeek] CHECK (DayOfWeek BETWEEN 0 AND 6), 
	CONSTRAINT [CK_M_WorkerCalendars_EndAfterStart] CHECK (EndTime > StartTime), 
	CONSTRAINT [FK_M_WorkerCalendars_WorkerID_M_Workers] FOREIGN KEY([WorkerID]) REFERENCES [M_Workers] ([WorkerID])
);
GO

CREATE TABLE [T_Orders] (
	[OrderID] INTEGER NOT NULL IDENTITY, 
	[LocationID] INTEGER NOT NULL, 
	[WBSNumber] NVARCHAR(30) NULL, 
	[OrderName] NVARCHAR(200) NULL, 
	[ProductID] INTEGER NULL, 
	[Quantity] NUMERIC(18, 3) NULL, 
	[CustomerName] NVARCHAR(100) NULL, 
	[ReleaseAt] DATETIME2(7) NULL, 
	[DeadLine] DATETIME2(7) NULL, 
	[ShippingDate] DATETIME2(7) NOT NULL, 
	-- 検査成績書の提出納期。設定時は出荷日基準より早い場合に対象工程（校正）以前を1稼働日前へ前倒し計算する。
	[InspectionReportDeadLine] DATETIME2(7) NULL, 
	[Priority] INTEGER NOT NULL, 
	[Status] NVARCHAR(20) NOT NULL, 
	[Remarks] NVARCHAR(500) NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	[DeleteFlag] BIT NOT NULL, 
	CONSTRAINT [PK_T_Orders] PRIMARY KEY ([OrderID]), 
	CONSTRAINT [CK_T_Orders_Status] CHECK (Status IN ('OPEN','PLANNED','IN_PROGRESS','DONE','CANCELLED')), 
	CONSTRAINT [FK_T_Orders_LocationID_M_Locations] FOREIGN KEY([LocationID]) REFERENCES [M_Locations] ([LocationID]), 
	CONSTRAINT [FK_T_Orders_ProductID_M_Product] FOREIGN KEY([ProductID]) REFERENCES [M_Product] ([ProductID])
);
GO

-- オーダーの担当者は複数行で保持する。監査列を持たず、同じ担当者の二重登録を防ぐ。
CREATE TABLE [T_OrderWorkers] (
    [OrderWorkerID] INTEGER NOT NULL IDENTITY,
    [OrderID] INTEGER NOT NULL,
    [WorkerID] INTEGER NOT NULL,
    CONSTRAINT [PK_T_OrderWorkers] PRIMARY KEY ([OrderWorkerID]),
    CONSTRAINT [UQ_T_OrderWorkers_OrderID_WorkerID] UNIQUE ([OrderID], [WorkerID]),
    CONSTRAINT [FK_T_OrderWorkers_OrderID_T_Orders] FOREIGN KEY([OrderID]) REFERENCES [T_Orders] ([OrderID]),
    CONSTRAINT [FK_T_OrderWorkers_WorkerID_M_Workers] FOREIGN KEY([WorkerID]) REFERENCES [M_Workers] ([WorkerID])
);
GO

CREATE TABLE [T_Plans] (
	[PlanID] INTEGER NOT NULL IDENTITY, 
	[LocationID] INTEGER NOT NULL, 
	[PlanName] NVARCHAR(100) NOT NULL, 
	[Status] NVARCHAR(20) NOT NULL, 
	[StartAt] DATETIME2(7) NOT NULL, 
	[EndAt] DATETIME2(7) NOT NULL, 
	[OrderReferenceStartDate] DATE NULL,
	[OrderReferenceEndDate] DATE NULL,
	[CalculationSettingID] INTEGER NOT NULL, 
	[BasePlanID] INTEGER NULL, 
	-- 直接コピーした元の計画。通常の新規作成ではNULL。
	[CopiedFromPlanID] INTEGER NULL,
	[SupersededAt] DATETIME2(7) NULL, 
	[ApprovedAt] DATETIME2(7) NULL, 
	[ApprovedBy] NVARCHAR(254) NULL, 
	[Remarks] NVARCHAR(500) NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [PK_T_Plans] PRIMARY KEY ([PlanID]), 
	CONSTRAINT [UQ_T_Plans_LocationID_PlanName] UNIQUE ([LocationID], [PlanName]), 
	CONSTRAINT [CK_T_Plans_Status] CHECK (Status IN ('DRAFT','MASTER','SUPERSEDED','DISCARDED','ARCHIVED')), 
	CONSTRAINT [CK_T_Plans_OrderReferenceDates] CHECK ([OrderReferenceStartDate] IS NULL OR [OrderReferenceEndDate] IS NULL OR [OrderReferenceStartDate] <= [OrderReferenceEndDate]),
	CONSTRAINT [FK_T_Plans_LocationID_M_Locations] FOREIGN KEY([LocationID]) REFERENCES [M_Locations] ([LocationID]), 
	CONSTRAINT [FK_T_Plans_CalculationSettingID_M_CalculationSettings] FOREIGN KEY([CalculationSettingID]) REFERENCES [M_CalculationSettings] ([CalculationSettingID]), 
	CONSTRAINT [FK_T_Plans_BasePlanID_T_Plans] FOREIGN KEY([BasePlanID]) REFERENCES [T_Plans] ([PlanID]),
	CONSTRAINT [FK_T_Plans_CopiedFromPlanID_T_Plans] FOREIGN KEY([CopiedFromPlanID]) REFERENCES [T_Plans] ([PlanID])
);
GO

CREATE TABLE [M_ProductSwitchRules] (
	[ProductSwitchRuleID] INTEGER NOT NULL IDENTITY, 
	[ProductSwitchTimeID] INTEGER NOT NULL, 
	[FromProductProcessID] INTEGER NULL, 
	[ToProductProcessID] INTEGER NULL, 
	[SetupMinutes] INTEGER NOT NULL, 
	[IsForbidden] BIT NOT NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [PK_M_ProductSwitchRules] PRIMARY KEY ([ProductSwitchRuleID]), 
	CONSTRAINT [UQ_M_ProductSwitchRules_ProductSwitchTimeID_FromProductProcessID_ToProductProcessID] UNIQUE ([ProductSwitchTimeID], [FromProductProcessID], [ToProductProcessID]), 
	CONSTRAINT [FK_M_ProductSwitchRules_ProductSwitchTimeID_M_ProductSwitchTimes] FOREIGN KEY([ProductSwitchTimeID]) REFERENCES [M_ProductSwitchTimes] ([ProductSwitchTimeID]) ON DELETE CASCADE, 
	CONSTRAINT [FK_M_ProductSwitchRules_FromProductProcessID_M_ProductProcesses] FOREIGN KEY([FromProductProcessID]) REFERENCES [M_ProductProcesses] ([ProductProcessID]), 
	CONSTRAINT [FK_M_ProductSwitchRules_ToProductProcessID_M_ProductProcesses] FOREIGN KEY([ToProductProcessID]) REFERENCES [M_ProductProcesses] ([ProductProcessID])
);
GO

CREATE TABLE [M_ProductProcessResources] (
	[ProductProcessResourceID] INTEGER NOT NULL IDENTITY, 
	[ProductProcessID] INTEGER NOT NULL, 
	[ResourceID] INTEGER NULL, 
	[ResourceGroupID] INTEGER NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [PK_M_ProductProcessResources] PRIMARY KEY ([ProductProcessResourceID]), 
	CONSTRAINT [CK_M_ProductProcessResources_ResourceOrGroup] CHECK ((ResourceID IS NULL AND ResourceGroupID IS NOT NULL) OR (ResourceID IS NOT NULL AND ResourceGroupID IS NULL)), 
	CONSTRAINT [FK_M_ProductProcessResources_ProductProcessID_M_ProductProcesses] FOREIGN KEY([ProductProcessID]) REFERENCES [M_ProductProcesses] ([ProductProcessID]) ON DELETE CASCADE, 
	CONSTRAINT [FK_M_ProductProcessResources_ResourceID_M_Resources] FOREIGN KEY([ResourceID]) REFERENCES [M_Resources] ([ResourceID]), 
	CONSTRAINT [FK_M_ProductProcessResources_ResourceGroupID_M_ResourceGroups] FOREIGN KEY([ResourceGroupID]) REFERENCES [M_ResourceGroups] ([ResourceGroupID])
);
GO

-- 日単位計画の設備候補。製品と工程区分の組合せに対して複数候補を登録する。
CREATE TABLE [M_ProductProcessGroupResources] (
    [ProductProcessGroupResourceID] INTEGER NOT NULL IDENTITY,
    [ProductID] INTEGER NOT NULL,
    [ProcessGroupID] INTEGER NOT NULL,
    [ResourceID] INTEGER NULL,
    [ResourceGroupID] INTEGER NULL,
    [CreatedAt] DATETIME2(7) NOT NULL,
    [CreatedBy] NVARCHAR(254) NULL,
    [UpdatedAt] DATETIME2(7) NULL,
    [UpdatedBy] NVARCHAR(254) NULL,
    CONSTRAINT [PK_M_ProductProcessGroupResources] PRIMARY KEY ([ProductProcessGroupResourceID]),
    CONSTRAINT [UQ_M_ProductProcessGroupResources_ProductID_ProcessGroupID_ResourceID_ResourceGroupID]
        UNIQUE ([ProductID], [ProcessGroupID], [ResourceID], [ResourceGroupID]),
    CONSTRAINT [CK_M_ProductProcessGroupResources_ResourceOrGroup]
        CHECK ((ResourceID IS NULL AND ResourceGroupID IS NOT NULL) OR (ResourceID IS NOT NULL AND ResourceGroupID IS NULL)),
    CONSTRAINT [FK_M_ProductProcessGroupResources_ProductID_M_Product]
        FOREIGN KEY ([ProductID]) REFERENCES [M_Product] ([ProductID]) ON DELETE CASCADE,
    CONSTRAINT [FK_M_ProductProcessGroupResources_ProcessGroupID_M_ProcessGroups]
        FOREIGN KEY ([ProcessGroupID]) REFERENCES [M_ProcessGroups] ([ProcessGroupID]),
    CONSTRAINT [FK_M_ProductProcessGroupResources_ResourceID_M_Resources]
        FOREIGN KEY ([ResourceID]) REFERENCES [M_Resources] ([ResourceID]),
    CONSTRAINT [FK_M_ProductProcessGroupResources_ResourceGroupID_M_ResourceGroups]
        FOREIGN KEY ([ResourceGroupID]) REFERENCES [M_ResourceGroups] ([ResourceGroupID])
);
GO

CREATE TABLE [M_WorkerSkillMap] (
	[WorkerSkillMapID] INTEGER NOT NULL IDENTITY, 
	[WorkerID] INTEGER NOT NULL, 
	[ProductProcessID] INTEGER NOT NULL, 
	[CanExecute] BIT NOT NULL, 
	-- 教育対象などで優先的に割り当てる場合は1、通常は0。担当不可の行では1にしない。
	[IsPriority] BIT NOT NULL DEFAULT 0, 
	[MaxDailyProcessQuantity] NUMERIC(18, 3) NULL, 
	[Remarks] NVARCHAR(500) NULL, 
	CONSTRAINT [PK_M_WorkerSkillMap] PRIMARY KEY ([WorkerSkillMapID]), 
	CONSTRAINT [UQ_M_WorkerSkillMap_WorkerID_ProductProcessID] UNIQUE ([WorkerID], [ProductProcessID]), 
	CONSTRAINT [CK_M_WorkerSkillMap_PriorityRequiresCanExecute] CHECK (CanExecute = 1 OR IsPriority = 0), 
	CONSTRAINT [CK_M_WorkerSkillMap_MaxDailyProcessQuantity] CHECK (MaxDailyProcessQuantity IS NULL OR MaxDailyProcessQuantity > 0), 
	CONSTRAINT [FK_M_WorkerSkillMap_WorkerID_M_Workers] FOREIGN KEY([WorkerID]) REFERENCES [M_Workers] ([WorkerID]), 
	CONSTRAINT [FK_M_WorkerSkillMap_ProductProcessID_M_ProductProcesses] FOREIGN KEY([ProductProcessID]) REFERENCES [M_ProductProcesses] ([ProductProcessID]) ON DELETE CASCADE
);
GO

-- 日単位計画の作業者スキルマップ。作業者×製品×工程区分の担当可否と教育向け優先割当を保持する。
CREATE TABLE [M_WorkerProcessGroupSkillMap] (
	[WorkerProcessGroupSkillMapID] INTEGER NOT NULL IDENTITY, 
	[WorkerID] INTEGER NOT NULL, 
	[ProductID] INTEGER NOT NULL, 
	[ProcessGroupID] INTEGER NOT NULL, 
	[CanExecute] BIT NOT NULL, 
	-- 教育対象などで優先的に割り当てる場合は1、通常は0。担当不可の行では1にしない。
	[IsPriority] BIT NOT NULL DEFAULT 0, 
	[Remarks] NVARCHAR(500) NULL, 
	CONSTRAINT [PK_M_WorkerProcessGroupSkillMap] PRIMARY KEY ([WorkerProcessGroupSkillMapID]), 
	CONSTRAINT [UQ_M_WorkerProcessGroupSkillMap_WorkerID_ProductID_ProcessGroupID] UNIQUE ([WorkerID], [ProductID], [ProcessGroupID]), 
	CONSTRAINT [CK_M_WorkerProcessGroupSkillMap_PriorityRequiresCanExecute] CHECK (CanExecute = 1 OR IsPriority = 0), 
	CONSTRAINT [FK_M_WorkerProcessGroupSkillMap_WorkerID_M_Workers] FOREIGN KEY([WorkerID]) REFERENCES [M_Workers] ([WorkerID]), 
	CONSTRAINT [FK_M_WorkerProcessGroupSkillMap_ProductID_M_Product] FOREIGN KEY([ProductID]) REFERENCES [M_Product] ([ProductID]) ON DELETE CASCADE, 
	CONSTRAINT [FK_M_WorkerProcessGroupSkillMap_ProcessGroupID_M_ProcessGroups] FOREIGN KEY([ProcessGroupID]) REFERENCES [M_ProcessGroups] ([ProcessGroupID])
);
GO

-- 日単位計画で作業者×工程区分ごとに1日上限から除外（別枠扱い）する台数を保持する。
CREATE TABLE [M_WorkerExcludeProcessGroupDailyCap] (
	[WorkerExcludeProcessGroupDailyCapID] INTEGER NOT NULL IDENTITY, 
	[WorkerID] INTEGER NOT NULL, 
	[ProcessGroupID] INTEGER NOT NULL, 
	-- 1日あたり作業者上限から除外する台数（超過分のみ上限へ合算）。
	[ExcludeQuantity] NUMERIC(18, 3) NOT NULL, 
	-- 0は通常日のみ除外適用、1は日別上限例外日にも除外適用。
	[ApplyOnExceptionDays] BIT NOT NULL DEFAULT 0, 
	[Remarks] NVARCHAR(500) NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [PK_M_WorkerExcludeProcessGroupDailyCap] PRIMARY KEY ([WorkerExcludeProcessGroupDailyCapID]), 
	CONSTRAINT [UQ_M_WorkerExcludeProcessGroupDailyCap_WorkerID_ProcessGroupID] UNIQUE ([WorkerID], [ProcessGroupID]), 
	CONSTRAINT [CK_M_WorkerExcludeProcessGroupDailyCap_ExcludeQuantity] CHECK ([ExcludeQuantity] > 0), 
	CONSTRAINT [FK_M_WorkerExcludeProcessGroupDailyCap_WorkerID_M_Workers] FOREIGN KEY([WorkerID]) REFERENCES [M_Workers] ([WorkerID]), 
	CONSTRAINT [FK_M_WorkerExcludeProcessGroupDailyCap_ProcessGroupID_M_ProcessGroups] FOREIGN KEY([ProcessGroupID]) REFERENCES [M_ProcessGroups] ([ProcessGroupID])
);
GO

CREATE TABLE [M_WorkerCalendarExceptions] (
	[ExceptionID] INTEGER NOT NULL IDENTITY, 
	[WorkerID] INTEGER NOT NULL, 
	[StartAt] DATETIME2(7) NOT NULL, 
	[EndAt] DATETIME2(7) NOT NULL, 
	-- 0は例外休日・不在、1は例外稼働日・特別出勤。
	[IsWorking] BIT NOT NULL DEFAULT 0, 
	[Remark] NVARCHAR(500) NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [PK_M_WorkerCalendarExceptions] PRIMARY KEY ([ExceptionID]), 
	CONSTRAINT [CK_M_WorkerCalendarExceptions_EndAfterStart] CHECK (EndAt > StartAt), 
	CONSTRAINT [FK_M_WorkerCalendarExceptions_WorkerID_M_Workers] FOREIGN KEY([WorkerID]) REFERENCES [M_Workers] ([WorkerID])
);
GO

CREATE TABLE [T_Tasks] (
	[TaskID] INTEGER NOT NULL IDENTITY, 
	[OrderID] INTEGER NOT NULL, 
	[ProductProcessID] INTEGER NULL, 
	[RequiredWorkerRoleID] INTEGER NULL,
	[RequiredWorkerCount] INT NOT NULL CONSTRAINT [DF_T_Tasks_RequiredWorkerCount] DEFAULT (1),
	[TaskName] NVARCHAR(200) NOT NULL, 
	[Sequence] INTEGER NOT NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [CK_T_Tasks_RequiredWorkerCount] CHECK (RequiredWorkerCount >= 1),
	CONSTRAINT [PK_T_Tasks] PRIMARY KEY ([TaskID]), 
	CONSTRAINT [FK_T_Tasks_RequiredWorkerRoleID_M_WorkerRoles] FOREIGN KEY([RequiredWorkerRoleID]) REFERENCES [M_WorkerRoles] ([WorkerRoleID]),
	CONSTRAINT [FK_T_Tasks_OrderID_T_Orders] FOREIGN KEY([OrderID]) REFERENCES [T_Orders] ([OrderID]), 
	CONSTRAINT [FK_T_Tasks_ProductProcessID_M_ProductProcesses] FOREIGN KEY([ProductProcessID]) REFERENCES [M_ProductProcesses] ([ProductProcessID])
);
GO

CREATE TABLE [T_SolverRunResult] (
	[RunID] INTEGER NOT NULL IDENTITY, 
	[PlanID] INTEGER NOT NULL, 
	[Status] NVARCHAR(20) NOT NULL, 
	[Type] NVARCHAR(20) NOT NULL, 
	[RequestedBy] NVARCHAR(254) NOT NULL, 
	[RequestedAt] DATETIME2(7) NOT NULL, 
	[StartAt] DATETIME2(7) NULL, 
	[EndAt] DATETIME2(7) NULL, 
	[CalculationTimeMs] INTEGER NULL, 
	[SolverStatus] NVARCHAR(20) NULL, 
	[PenaltyTotal] FLOAT NULL, 
	[PenaltyLower] FLOAT NULL, 
	[TaskCount] INTEGER NULL, 
	[ResultLogJSON] NVARCHAR(max) NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [PK_T_SolverRunResult] PRIMARY KEY ([RunID]), 
	CONSTRAINT [CK_T_SolverRunResult_Status] CHECK (Status IN (N'計算中',N'成功',N'失敗',N'中止')), 
	CONSTRAINT [CK_T_SolverRunResult_Type] CHECK (Type IN (N'全体計算',N'部分計算')), 
	CONSTRAINT [CK_T_SolverRunResult_SolverStatus] CHECK (SolverStatus IS NULL OR SolverStatus IN (N'最適解',N'実行可能解',N'解なし',N'モデル不正',N'実行可能解未取得')), 
	CONSTRAINT [FK_T_SolverRunResult_PlanID_T_Plans] FOREIGN KEY([PlanID]) REFERENCES [T_Plans] ([PlanID])
);
GO

CREATE INDEX [IX_T_SolverRunResult_Status_RequestedAt] ON [T_SolverRunResult] ([Status], [RequestedAt]);
GO

CREATE TABLE [T_PlanKpis] (
	[PlanID] INTEGER NOT NULL, 
	[KpiKey] NVARCHAR(50) NOT NULL, 
	[KpiValue] NUMERIC(18, 4) NOT NULL, 
	CONSTRAINT [PK_T_PlanKpis] PRIMARY KEY ([PlanID], [KpiKey]), 
	CONSTRAINT [FK_T_PlanKpis_PlanID_T_Plans] FOREIGN KEY([PlanID]) REFERENCES [T_Plans] ([PlanID]) ON DELETE CASCADE
);
GO

CREATE TABLE [T_PlanAssignments] (
	[AssignmentID] BIGINT NOT NULL IDENTITY, 
	[PlanID] INTEGER NOT NULL, 
	[TaskID] INTEGER NOT NULL, 
	[ResourceID] INTEGER NULL, 
	[StartAt] DATETIME2(7) NOT NULL, 
	[EndAt] DATETIME2(7) NOT NULL, 
	[SetupMinutes] INTEGER NOT NULL, 
	[IsLocked] BIT NOT NULL, 
	[Source] NVARCHAR(10) NOT NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [PK_T_PlanAssignments] PRIMARY KEY ([AssignmentID]), 
	CONSTRAINT [UQ_T_PlanAssignments_PlanID_TaskID] UNIQUE ([PlanID], [TaskID]), 
	CONSTRAINT [CK_T_PlanAssignments_EndAfterStart] CHECK (EndAt > StartAt), 
	CONSTRAINT [CK_T_PlanAssignments_Source] CHECK (Source IN ('SOLVER','MANUAL','IMPORT')), 
	CONSTRAINT [FK_T_PlanAssignments_PlanID_T_Plans] FOREIGN KEY([PlanID]) REFERENCES [T_Plans] ([PlanID]) ON DELETE CASCADE, 
	CONSTRAINT [FK_T_PlanAssignments_TaskID_T_Tasks] FOREIGN KEY([TaskID]) REFERENCES [T_Tasks] ([TaskID]), 
	CONSTRAINT [FK_T_PlanAssignments_ResourceID_M_Resources] FOREIGN KEY([ResourceID]) REFERENCES [M_Resources] ([ResourceID])
);
GO

CREATE TABLE [T_PlanAssignmentWorkers] (
    [PlanAssignmentWorkerID] BIGINT NOT NULL IDENTITY,
    [AssignmentID] BIGINT NOT NULL,
    [WorkerID] INTEGER NOT NULL,
    CONSTRAINT [PK_T_PlanAssignmentWorkers] PRIMARY KEY ([PlanAssignmentWorkerID]),
    CONSTRAINT [UQ_T_PlanAssignmentWorkers_AssignmentID_WorkerID] UNIQUE ([AssignmentID], [WorkerID]),
    CONSTRAINT [FK_T_PlanAssignmentWorkers_AssignmentID_T_PlanAssignments]
        FOREIGN KEY ([AssignmentID]) REFERENCES [T_PlanAssignments] ([AssignmentID]) ON DELETE CASCADE,
    CONSTRAINT [FK_T_PlanAssignmentWorkers_WorkerID_M_Workers]
        FOREIGN KEY ([WorkerID]) REFERENCES [M_Workers] ([WorkerID])
);
GO

CREATE INDEX [IX_T_PlanAssignments_PlanID_ResourceID_StartAt] ON [T_PlanAssignments] ([PlanID], [ResourceID], [StartAt]);
GO

-- 計画ボード（Excel風一覧）で計画×オーダーごとに登録する備考を保持する。
CREATE TABLE [T_PlanOrderRemarks] (
	[PlanOrderRemarkID] INTEGER NOT NULL IDENTITY, 
	[PlanID] INTEGER NOT NULL, 
	[OrderID] INTEGER NOT NULL, 
	[Remarks] NVARCHAR(500) NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [PK_T_PlanOrderRemarks] PRIMARY KEY ([PlanOrderRemarkID]), 
	CONSTRAINT [UQ_T_PlanOrderRemarks_PlanID_OrderID] UNIQUE ([PlanID], [OrderID]), 
	CONSTRAINT [FK_T_PlanOrderRemarks_PlanID_T_Plans] FOREIGN KEY([PlanID]) REFERENCES [T_Plans] ([PlanID]) ON DELETE CASCADE, 
	CONSTRAINT [FK_T_PlanOrderRemarks_OrderID_T_Orders] FOREIGN KEY([OrderID]) REFERENCES [T_Orders] ([OrderID])
);
GO

CREATE TABLE [T_PlanViolations] (
	[ViolationID] BIGINT NOT NULL IDENTITY, 
	[PlanID] INTEGER NOT NULL, 
	[TaskID] INTEGER NULL, 
	[Severity] NVARCHAR(10) NOT NULL, 
	[Penalty] NUMERIC(18, 2) NULL, 
	[Message] NVARCHAR(500) NOT NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [PK_T_PlanViolations] PRIMARY KEY ([ViolationID]), 
	CONSTRAINT [CK_T_PlanViolations_Severity] CHECK (Severity IN ('HARD','SOFT','INFO')), 
	CONSTRAINT [FK_T_PlanViolations_PlanID_T_Plans] FOREIGN KEY([PlanID]) REFERENCES [T_Plans] ([PlanID]) ON DELETE CASCADE, 
	CONSTRAINT [FK_T_PlanViolations_TaskID_T_Tasks] FOREIGN KEY([TaskID]) REFERENCES [T_Tasks] ([TaskID])
);
GO

CREATE TABLE [T_WorkActuals] (
	[WorkActualID] BIGINT NOT NULL IDENTITY, 
	[TaskID] INTEGER NOT NULL, 
	[ResourceID] INTEGER NULL, 
	[StartAt] DATETIME2(7) NULL, 
	[EndAt] DATETIME2(7) NULL, 
	[Quantity] NUMERIC(18, 3) NULL, 
	[Status] NVARCHAR(20) NULL, 
	[Remarks] NVARCHAR(500) NULL, 
	[CreatedAt] DATETIME2(7) NOT NULL, 
	[CreatedBy] NVARCHAR(254) NULL, 
	[UpdatedAt] DATETIME2(7) NULL, 
	[UpdatedBy] NVARCHAR(254) NULL, 
	CONSTRAINT [PK_T_WorkActuals] PRIMARY KEY ([WorkActualID]), 
	CONSTRAINT [CK_T_WorkActuals_Status] CHECK (Status IN ('DONE','SUSPENDED')), 
	CONSTRAINT [CK_T_WorkActuals_EndStatus] CHECK ((EndAt IS NULL AND Status IS NULL) OR (EndAt IS NOT NULL AND Status IS NOT NULL)), 
	CONSTRAINT [CK_T_WorkActuals_EndAfterStart] CHECK (EndAt IS NULL OR (StartAt IS NOT NULL AND EndAt >= StartAt)), 
	CONSTRAINT [FK_T_WorkActuals_TaskID_T_Tasks] FOREIGN KEY([TaskID]) REFERENCES [T_Tasks] ([TaskID]), 
	CONSTRAINT [FK_T_WorkActuals_ResourceID_M_Resources] FOREIGN KEY([ResourceID]) REFERENCES [M_Resources] ([ResourceID])
);
GO

