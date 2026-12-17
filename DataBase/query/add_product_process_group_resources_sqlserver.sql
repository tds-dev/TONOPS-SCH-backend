-- 既存DB用。日単位計画の設備候補を「製品×工程区分」へ集約する。
-- 既存の工程別候補は削除せず、分単位計画と区分未指定工程の設定を維持する。
-- 同一区分の工程で候補が異なる場合は、対象を表示して変更全体を取り消す。
-- 表示された工程の候補を同じ内容へ揃えてから再実行する。
USE [TONOPS-SCH];
GO
SET XACT_ABORT ON;

-- 適用済みなら何も変更しない。意図して削除した共有候補を再登録しない。
IF OBJECT_ID(N'dbo.M_ProductProcessGroupResources', N'U') IS NOT NULL
BEGIN
    PRINT N'製品×工程区分の設備候補テーブルは作成済みです。';
    RETURN;
END;

BEGIN TRY
    BEGIN TRANSACTION;

    -- 設備候補が空の工程も比較に含め、候補の拡大・縮小を勝手に行わない。
    SELECT pp.ProductID, pp.ProcessGroupID, pp.ProductProcessID,
        MIN(pp.ProductProcessID) OVER (PARTITION BY pp.ProductID, pp.ProcessGroupID) AS ReferenceProcessID
    INTO #DayProcesses
    FROM dbo.M_ProductProcesses pp
    JOIN dbo.M_Product p ON p.ProductID = pp.ProductID
    JOIN dbo.M_Locations l ON l.LocationID = p.LocationID
    WHERE l.LocationTimeUnit = N'DAY' AND pp.ProcessGroupID IS NOT NULL;

    SELECT dp.ProductID, dp.ProcessGroupID, dp.ProductProcessID, dp.ReferenceProcessID
    INTO #ConflictingProcesses
    FROM #DayProcesses dp
    WHERE EXISTS (
        SELECT r.ResourceID, r.ResourceGroupID FROM dbo.M_ProductProcessResources r
        WHERE r.ProductProcessID = dp.ProductProcessID
        EXCEPT
        SELECT r.ResourceID, r.ResourceGroupID FROM dbo.M_ProductProcessResources r
        WHERE r.ProductProcessID = dp.ReferenceProcessID
    ) OR EXISTS (
        SELECT r.ResourceID, r.ResourceGroupID FROM dbo.M_ProductProcessResources r
        WHERE r.ProductProcessID = dp.ReferenceProcessID
        EXCEPT
        SELECT r.ResourceID, r.ResourceGroupID FROM dbo.M_ProductProcessResources r
        WHERE r.ProductProcessID = dp.ProductProcessID
    );

    IF EXISTS (SELECT 1 FROM #ConflictingProcesses)
    BEGIN
        SELECT p.ProductName, pg.ProcessGroupName, pp.ProcessName,
            c.ProductProcessID, c.ReferenceProcessID
        FROM #ConflictingProcesses c
        JOIN dbo.M_Product p ON p.ProductID = c.ProductID
        JOIN dbo.M_ProcessGroups pg ON pg.ProcessGroupID = c.ProcessGroupID
        JOIN dbo.M_ProductProcesses pp ON pp.ProductProcessID = c.ProductProcessID;
        THROW 50001, N'同じ製品・工程区分の設備候補が一致していません。表示された工程の候補を揃えてから再実行してください。', 1;
    END;

    CREATE TABLE dbo.M_ProductProcessGroupResources (
        ProductProcessGroupResourceID INTEGER NOT NULL IDENTITY,
        ProductID INTEGER NOT NULL,
        ProcessGroupID INTEGER NOT NULL,
        ResourceID INTEGER NULL,
        ResourceGroupID INTEGER NULL,
        CreatedAt DATETIME2(7) NOT NULL,
        CreatedBy NVARCHAR(254) NULL,
        UpdatedAt DATETIME2(7) NULL,
        UpdatedBy NVARCHAR(254) NULL,
        CONSTRAINT PK_M_ProductProcessGroupResources PRIMARY KEY (ProductProcessGroupResourceID),
        CONSTRAINT UQ_M_ProductProcessGroupResources_ProductID_ProcessGroupID_ResourceID_ResourceGroupID
            UNIQUE (ProductID, ProcessGroupID, ResourceID, ResourceGroupID),
        CONSTRAINT CK_M_ProductProcessGroupResources_ResourceOrGroup
            CHECK ((ResourceID IS NULL AND ResourceGroupID IS NOT NULL) OR (ResourceID IS NOT NULL AND ResourceGroupID IS NULL)),
        CONSTRAINT FK_M_ProductProcessGroupResources_ProductID_M_Product
            FOREIGN KEY (ProductID) REFERENCES dbo.M_Product (ProductID) ON DELETE CASCADE,
        CONSTRAINT FK_M_ProductProcessGroupResources_ProcessGroupID_M_ProcessGroups
            FOREIGN KEY (ProcessGroupID) REFERENCES dbo.M_ProcessGroups (ProcessGroupID),
        CONSTRAINT FK_M_ProductProcessGroupResources_ResourceID_M_Resources
            FOREIGN KEY (ResourceID) REFERENCES dbo.M_Resources (ResourceID),
        CONSTRAINT FK_M_ProductProcessGroupResources_ResourceGroupID_M_ResourceGroups
            FOREIGN KEY (ResourceGroupID) REFERENCES dbo.M_ResourceGroups (ResourceGroupID)
    );

    -- 全工程の候補が一致した製品・区分だけ、候補を重複除去して引き継ぐ。
    INSERT INTO dbo.M_ProductProcessGroupResources
        (ProductID, ProcessGroupID, ResourceID, ResourceGroupID, CreatedAt, CreatedBy)
    SELECT DISTINCT dp.ProductID, dp.ProcessGroupID, r.ResourceID, r.ResourceGroupID,
        CAST(SYSUTCDATETIME() AT TIME ZONE 'UTC' AT TIME ZONE 'Tokyo Standard Time' AS DATETIME2(7)),
        N'process-group-resource-migration'
    FROM #DayProcesses dp
    JOIN dbo.M_ProductProcessResources r ON r.ProductProcessID = dp.ProductProcessID;

    DROP TABLE #ConflictingProcesses;
    DROP TABLE #DayProcesses;
    COMMIT TRANSACTION;
END TRY
BEGIN CATCH
    IF XACT_STATE() <> 0 ROLLBACK TRANSACTION;
    THROW;
END CATCH;
GO
