-- 既存DBを選択して実行し、通常値と既存の割付を保持したまま日別上限テーブルを追加する。
SET XACT_ABORT ON;
BEGIN TRANSACTION;

IF OBJECT_ID(N'dbo.M_WorkerDailyQuantityExceptions', N'U') IS NULL
BEGIN
    CREATE TABLE [dbo].[M_WorkerDailyQuantityExceptions] (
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
        CONSTRAINT [FK_M_WorkerDailyQuantityExceptions_WorkerID] FOREIGN KEY ([WorkerID]) REFERENCES [dbo].[M_Workers] ([WorkerID]),
        CONSTRAINT [CK_M_WorkerDailyQuantityExceptions_DateRange] CHECK ([StartDate] <= [EndDate]),
        CONSTRAINT [CK_M_WorkerDailyQuantityExceptions_Quantity] CHECK ([DailyCapacityQuantity] > 0)
    );

    CREATE INDEX [IX_M_WorkerDailyQuantityExceptions_WorkerID_StartDate]
        ON [dbo].[M_WorkerDailyQuantityExceptions] ([WorkerID], [StartDate]);
END;

IF OBJECT_ID(N'dbo.M_ResourceDailyQuantityExceptions', N'U') IS NULL
BEGIN
    CREATE TABLE [dbo].[M_ResourceDailyQuantityExceptions] (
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
        CONSTRAINT [FK_M_ResourceDailyQuantityExceptions_ResourceID] FOREIGN KEY ([ResourceID]) REFERENCES [dbo].[M_Resources] ([ResourceID]),
        CONSTRAINT [CK_M_ResourceDailyQuantityExceptions_DateRange] CHECK ([StartDate] <= [EndDate]),
        CONSTRAINT [CK_M_ResourceDailyQuantityExceptions_Quantity] CHECK ([DailyCapacityQuantity] >= 1)
    );

    CREATE INDEX [IX_M_ResourceDailyQuantityExceptions_ResourceID_StartDate]
        ON [dbo].[M_ResourceDailyQuantityExceptions] ([ResourceID], [StartDate]);
END;

COMMIT TRANSACTION;
