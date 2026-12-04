-- MI向けDB「TONOPS-SCH-MI」をSSMSで手動作成するためのSQL。
-- DB作成後に schema_sqlserver.sql を実行し、必要に応じて仮データSQLを実行する。
-- テーブル構成は現時点で DataBase_Sensing と同一とする。
USE [master];
GO
IF DB_ID(N'TONOPS-SCH-MI') IS NULL
BEGIN
    CREATE DATABASE [TONOPS-SCH-MI];
END;
GO
