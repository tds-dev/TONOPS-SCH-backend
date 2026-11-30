-- 既存の計画と割付を保持し、日単位計画で参照する出荷日範囲を追加する。
USE [TONOPS-SCH];
GO

IF COL_LENGTH(N'dbo.T_Plans', N'OrderReferenceStartDate') IS NULL
BEGIN
    ALTER TABLE [dbo].[T_Plans] ADD [OrderReferenceStartDate] DATE NULL;
END;

IF COL_LENGTH(N'dbo.T_Plans', N'OrderReferenceEndDate') IS NULL
BEGIN
    ALTER TABLE [dbo].[T_Plans] ADD [OrderReferenceEndDate] DATE NULL;
END;
GO

IF NOT EXISTS (
    SELECT 1
    FROM sys.check_constraints
    WHERE name = N'CK_T_Plans_OrderReferenceDates'
      AND parent_object_id = OBJECT_ID(N'dbo.T_Plans')
)
BEGIN
    ALTER TABLE [dbo].[T_Plans]
        ADD CONSTRAINT [CK_T_Plans_OrderReferenceDates]
        CHECK ([OrderReferenceStartDate] IS NULL OR [OrderReferenceEndDate] IS NULL
            OR [OrderReferenceStartDate] <= [OrderReferenceEndDate]);
END;
GO
