-- 既存DB用。既存データを保持したまま以下の3カラム名と関連CHECK制約を改名する。
--   M_Resources.Capacity -> MaxConcurrency
--   M_Workers.MaxDailyQuantity -> DailyCapacityQuantity
--   M_WorkerDailyQuantityExceptions.MaxDailyQuantity -> DailyCapacityQuantity
USE [TONOPS-SCH];
GO
SET XACT_ABORT ON;

BEGIN TRY
    BEGIN TRANSACTION;

    -- 1. M_Resources.Capacity -> MaxConcurrency
    IF COL_LENGTH(N'dbo.M_Resources', N'Capacity') IS NOT NULL
       AND COL_LENGTH(N'dbo.M_Resources', N'MaxConcurrency') IS NULL
    BEGIN
        EXEC sp_rename N'dbo.M_Resources.Capacity', N'MaxConcurrency', N'COLUMN';
    END;

    -- 2. M_Workers.MaxDailyQuantity -> DailyCapacityQuantity（関連CHECK制約を差し替える）
    IF COL_LENGTH(N'dbo.M_Workers', N'MaxDailyQuantity') IS NOT NULL
       AND COL_LENGTH(N'dbo.M_Workers', N'DailyCapacityQuantity') IS NULL
    BEGIN
        IF EXISTS (
            SELECT 1 FROM sys.check_constraints
            WHERE name = N'CK_M_Workers_MaxDailyQuantity'
              AND parent_object_id = OBJECT_ID(N'dbo.M_Workers')
        )
        BEGIN
            ALTER TABLE [dbo].[M_Workers] DROP CONSTRAINT [CK_M_Workers_MaxDailyQuantity];
        END;

        EXEC sp_rename N'dbo.M_Workers.MaxDailyQuantity', N'DailyCapacityQuantity', N'COLUMN';
    END;

    IF COL_LENGTH(N'dbo.M_Workers', N'DailyCapacityQuantity') IS NOT NULL
       AND NOT EXISTS (
           SELECT 1 FROM sys.check_constraints
           WHERE name = N'CK_M_Workers_DailyCapacityQuantity'
             AND parent_object_id = OBJECT_ID(N'dbo.M_Workers')
       )
    BEGIN
        ALTER TABLE [dbo].[M_Workers]
            ADD CONSTRAINT [CK_M_Workers_DailyCapacityQuantity]
            CHECK ([DailyCapacityQuantity] IS NULL OR [DailyCapacityQuantity] > 0);
    END;

    -- 3. M_WorkerDailyQuantityExceptions.MaxDailyQuantity -> DailyCapacityQuantity（関連CHECK制約を差し替える）
    IF COL_LENGTH(N'dbo.M_WorkerDailyQuantityExceptions', N'MaxDailyQuantity') IS NOT NULL
       AND COL_LENGTH(N'dbo.M_WorkerDailyQuantityExceptions', N'DailyCapacityQuantity') IS NULL
    BEGIN
        IF EXISTS (
            SELECT 1 FROM sys.check_constraints
            WHERE name = N'CK_M_WorkerDailyQuantityExceptions_Quantity'
              AND parent_object_id = OBJECT_ID(N'dbo.M_WorkerDailyQuantityExceptions')
        )
        BEGIN
            ALTER TABLE [dbo].[M_WorkerDailyQuantityExceptions]
                DROP CONSTRAINT [CK_M_WorkerDailyQuantityExceptions_Quantity];
        END;

        EXEC sp_rename N'dbo.M_WorkerDailyQuantityExceptions.MaxDailyQuantity', N'DailyCapacityQuantity', N'COLUMN';
    END;

    IF COL_LENGTH(N'dbo.M_WorkerDailyQuantityExceptions', N'DailyCapacityQuantity') IS NOT NULL
       AND NOT EXISTS (
           SELECT 1 FROM sys.check_constraints
           WHERE name = N'CK_M_WorkerDailyQuantityExceptions_Quantity'
             AND parent_object_id = OBJECT_ID(N'dbo.M_WorkerDailyQuantityExceptions')
       )
    BEGIN
        ALTER TABLE [dbo].[M_WorkerDailyQuantityExceptions]
            ADD CONSTRAINT [CK_M_WorkerDailyQuantityExceptions_Quantity]
            CHECK ([DailyCapacityQuantity] > 0);
    END;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
GO
