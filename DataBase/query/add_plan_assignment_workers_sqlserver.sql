-- 既存DB専用。アプリ・計算ワーカーの停止中に旧担当者を全件移行する。
USE [TONOPS-SCH];
GO
SET XACT_ABORT ON;
BEGIN TRY
    BEGIN TRANSACTION;

    IF COL_LENGTH('dbo.M_ProductProcesses', 'DefaultWorkerCount') IS NULL
        ALTER TABLE dbo.M_ProductProcesses ADD DefaultWorkerCount INT NOT NULL
            CONSTRAINT DF_M_ProductProcesses_DefaultWorkerCount DEFAULT (1) WITH VALUES;
    IF COL_LENGTH('dbo.T_Tasks', 'RequiredWorkerCount') IS NULL
        ALTER TABLE dbo.T_Tasks ADD RequiredWorkerCount INT NOT NULL
            CONSTRAINT DF_T_Tasks_RequiredWorkerCount DEFAULT (1) WITH VALUES;

    -- 同一バッチで追加した列を参照するため、列追加後に制約をコンパイルする。
    IF OBJECT_ID('dbo.CK_M_ProductProcesses_DefaultWorkerCount', 'C') IS NULL
        EXEC(N'ALTER TABLE dbo.M_ProductProcesses ADD CONSTRAINT CK_M_ProductProcesses_DefaultWorkerCount CHECK (DefaultWorkerCount >= 1)');
    IF OBJECT_ID('dbo.CK_T_Tasks_RequiredWorkerCount', 'C') IS NULL
        EXEC(N'ALTER TABLE dbo.T_Tasks ADD CONSTRAINT CK_T_Tasks_RequiredWorkerCount CHECK (RequiredWorkerCount >= 1)');

    IF OBJECT_ID('dbo.T_PlanAssignmentWorkers', 'U') IS NULL
    BEGIN
        CREATE TABLE dbo.[T_PlanAssignmentWorkers] (
            [PlanAssignmentWorkerID] BIGINT NOT NULL IDENTITY,
            [AssignmentID] BIGINT NOT NULL,
            [WorkerID] INTEGER NOT NULL,
            CONSTRAINT [PK_T_PlanAssignmentWorkers] PRIMARY KEY ([PlanAssignmentWorkerID]),
            CONSTRAINT [UQ_T_PlanAssignmentWorkers_AssignmentID_WorkerID] UNIQUE ([AssignmentID], [WorkerID]),
            CONSTRAINT [FK_T_PlanAssignmentWorkers_AssignmentID_T_PlanAssignments]
                FOREIGN KEY ([AssignmentID]) REFERENCES dbo.[T_PlanAssignments] ([AssignmentID]) ON DELETE CASCADE,
            CONSTRAINT [FK_T_PlanAssignmentWorkers_WorkerID_M_Workers]
                FOREIGN KEY ([WorkerID]) REFERENCES dbo.[M_Workers] ([WorkerID])
        );
    END;

    IF COL_LENGTH('dbo.T_PlanAssignments', 'WorkerID') IS NOT NULL
    BEGIN
        -- 移行後の再実行では、削除済みの列を参照しない。
        EXEC(N'
            INSERT INTO dbo.T_PlanAssignmentWorkers (AssignmentID, WorkerID)
            SELECT AssignmentID, WorkerID FROM dbo.T_PlanAssignments WITH (TABLOCKX, HOLDLOCK)
            WHERE WorkerID IS NOT NULL
            EXCEPT SELECT AssignmentID, WorkerID FROM dbo.T_PlanAssignmentWorkers;

            IF EXISTS (
                SELECT AssignmentID, WorkerID FROM dbo.T_PlanAssignments WHERE WorkerID IS NOT NULL
                EXCEPT SELECT AssignmentID, WorkerID FROM dbo.T_PlanAssignmentWorkers
            )
                THROW 50001, N''割付担当者の移行に失敗しました。'', 1;
        ');
        ALTER TABLE dbo.T_PlanAssignments DROP CONSTRAINT IF EXISTS CK_T_PlanAssignments_ResourceOrWorker;
        ALTER TABLE dbo.T_PlanAssignments DROP CONSTRAINT IF EXISTS FK_T_PlanAssignments_WorkerID_M_Workers;
        ALTER TABLE dbo.T_PlanAssignments DROP COLUMN WorkerID;
    END;

    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
GO
