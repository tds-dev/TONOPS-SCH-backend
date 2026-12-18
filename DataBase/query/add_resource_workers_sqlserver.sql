-- 既存DB用。リソースと担当作業者の多対多紐づけテーブル（M_ResourceWorkers）を追加する。
-- 未登録（0件）のリソースは作業者制限なしとして扱い、既存データや分単位モードへ影響を出さない。
USE [TONOPS-SCH];
GO
SET XACT_ABORT ON;

IF OBJECT_ID(N'dbo.M_ResourceWorkers', N'U') IS NOT NULL
BEGIN
    PRINT N'リソース担当作業者テーブル（M_ResourceWorkers）は作成済みです。';
    RETURN;
END;

BEGIN TRY
    BEGIN TRANSACTION;

    CREATE TABLE dbo.M_ResourceWorkers (
        ResourceWorkerID INTEGER NOT NULL IDENTITY,
        ResourceID INTEGER NOT NULL,
        WorkerID INTEGER NOT NULL,
        CONSTRAINT PK_M_ResourceWorkers PRIMARY KEY (ResourceWorkerID),
        CONSTRAINT UQ_M_ResourceWorkers_ResourceID_WorkerID UNIQUE (ResourceID, WorkerID),
        CONSTRAINT FK_M_ResourceWorkers_ResourceID_M_Resources
            FOREIGN KEY (ResourceID) REFERENCES dbo.M_Resources (ResourceID),
        CONSTRAINT FK_M_ResourceWorkers_WorkerID_M_Workers
            FOREIGN KEY (WorkerID) REFERENCES dbo.M_Workers (WorkerID)
    );

    COMMIT TRANSACTION;
    PRINT N'リソース担当作業者テーブル（M_ResourceWorkers）を作成しました。';
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0
        ROLLBACK TRANSACTION;
    THROW;
END CATCH;
GO
