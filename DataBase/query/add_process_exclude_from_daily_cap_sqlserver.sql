-- 既存DB用。製品工程に日単位計算の1日台数上限から除外するフラグを追加する。
-- 既存の製品工程はすべて0（通常通り上限カウント対象）で追加する。
USE [TONOPS-SCH];
GO

IF COL_LENGTH(N'dbo.M_ProductProcesses', N'ExcludeFromDailyCap') IS NULL
BEGIN
    ALTER TABLE [dbo].[M_ProductProcesses]
        ADD [ExcludeFromDailyCap] BIT NOT NULL
            CONSTRAINT [DF_M_ProductProcesses_ExcludeFromDailyCap] DEFAULT (0);
END;
GO
