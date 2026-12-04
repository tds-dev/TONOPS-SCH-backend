r"""
--------------------------------------------------------------------------------------------------------------

MI向けDB新規作成・テーブル作成・仮データ登録実行方法

1.ルートフォルダに移動。
Set-Location -LiteralPath 'C:\Users\taisei_fujita\Desktop\TONOPS-SCH-backend\TONOPS-SCH-backend'

2.初期設定スクリプトを実行。
python -m DataBase_MI.setup_mi_database

--------------------------------------------------------------------------------------------------------------
DataBase_MI配下のDB（TONOPS-SCH-MI）・テーブル作成と、将来の仮データ登録を行う初期設定用プログラム。
SQL Server接続時は .env の DATABASE_URL のDB名にかかわらず、対象DBを TONOPS-SCH-MI に固定して作成・接続する。
テーブルはモデル定義（app.models）から作成し、DataBase_MI/query/seed_mi_sqlserver.sql が配置されている場合のみ仮データを登録する。
現時点では仮データSQLは未配置とし、DBとテーブルの作成のみ実施する。
SQL Serverでは拠点（M_Locations）が1件でも登録済みの場合、仮データ登録をスキップして既存データを保持する。
"""
import argparse
from pathlib import Path
import re

from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.exc import DBAPIError

from app import models  # noqa: F401  全テーブルの定義を登録する。
from app.core.config import get_settings
from app.core.db import Base, make_engine
from app.models.masters import Location

# このスクリプトが作成・初期化するSQL Serverデータベース名。
TARGET_DATABASE_NAME = "TONOPS-SCH-MI"
# 将来MI向け仮データを配置するSQLファイル名。
SEED_SQL_FILENAME = "seed_mi_sqlserver.sql"


def resolve_target_url(database_name: str = TARGET_DATABASE_NAME) -> URL:
    """接続設定のURLを取得し、SQL Serverの場合は対象DB名を指定値へ切り替える。"""
    url = make_url(get_settings().database_url)
    if not url.drivername.startswith("mssql"):
        return url
    if not database_name or "]" in database_name:
        raise SystemExit(f"データベース名が不正: {database_name!r}")
    return url.set(database=database_name)


def ensure_database(target_url: URL) -> None:
    """対象のSQL Serverデータベースが存在しない場合だけ作成する。"""
    if not target_url.drivername.startswith("mssql"):
        return
    name = target_url.database
    if not name or "]" in name:
        raise SystemExit(f"DATABASE_URL のデータベース名が不正: {name!r}")
    # 対象DBを作成する前に、管理用のmasterデータベースへ接続する。
    master = create_engine(target_url.set(database="master"), isolation_level="AUTOCOMMIT")
    try:
        try:
            connection = master.connect()
        except DBAPIError as exc:
            raise SystemExit(connection_help(target_url, exc)) from None
        with connection:
            if connection.execute(text("SELECT DB_ID(:name)"), {"name": name}).scalar() is None:
                connection.execute(text(f"CREATE DATABASE [{name}]"))
                print(f"データベース「{name}」を作成しました。")
            else:
                print(f"データベース「{name}」は既に存在します。")
    finally:
        master.dispose()


def connection_help(url: URL, exc: DBAPIError) -> str:
    """SQL Serverへの接続失敗時に、原因と設定の確認箇所を案内する。"""
    message = str(exc.orig)
    lines = [f"SQL Server（{url.host}）に接続できません: {message}", ""]
    if "IM002" in message:
        try:
            import pyodbc

            # インストール済みのSQL Server用ドライバー名を取得する。
            drivers = [driver for driver in pyodbc.drivers() if "SQL Server" in driver]
        except Exception:  # noqa: BLE001  診断情報を取得できなくても元のエラーを案内する。
            drivers = []
        lines.append(f"DATABASE_URL のドライバー「{url.query.get('driver')}」が見つかりません。")
        lines.append("インストール済み: " + (", ".join(drivers) if drivers else "（なし）"))
        lines.append("接続設定のdriver=を、インストール済みの名前に変更してください。空白は+に置き換えます。")
    else:
        lines.append("サーバー名、SQL Serverサービスの起動状態、接続権限を確認してください。")
    return "\n".join(lines)


def _strip_sql_comments(script: str) -> str:
    """SQLコメントを除き、実行対象の文が存在するか判定するための文字列を返す。"""
    # ブロックコメント（/* ... */）と行コメント（-- ...）を取り除く。
    without_block = re.sub(r"/\*.*?\*/", "", script, flags=re.DOTALL)
    without_line = re.sub(r"(?m)--.*$", "", without_block)
    return without_line.strip()


def seed_sqlserver(target_engine: Engine) -> None:
    """MI向け仮データSQLが存在し内容がある場合のみ、初期データを登録する。"""
    seed_path = Path(__file__).resolve().parent / "query" / SEED_SQL_FILENAME
    if not seed_path.exists():
        print(f"仮データSQL（query/{SEED_SQL_FILENAME}）が未配置のため、仮データ登録をスキップしました。")
        return

    script = seed_path.read_text(encoding="utf-8-sig")
    # USEによる別DBへの切替を除き、SSMS専用のGOも取り除いて一つのバッチとして実行する。
    script = re.sub(r"(?im)^[ \t]*USE[ \t]+\[[^\]]+\];?[ \t]*\r?$", "", script)
    script = re.sub(r"(?im)^[ \t]*GO[ \t]*\r?$", "", script)
    if not _strip_sql_comments(script):
        print(f"仮データSQL（query/{SEED_SQL_FILENAME}）に実行対象のSQLがないため、仮データ登録をスキップしました。")
        return

    # 登録SQL自身がトランザクションを管理するため、ドライバー側の自動開始を無効にする。
    with target_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        if connection.scalar(select(Location.LocationID).limit(1)) is not None:
            print("既存データがあるため、仮データの追加・変更を行いませんでした。全件再登録にはDBを再作成してください。")
            return
        cursor = connection.connection.cursor()
        try:
            cursor.execute(script)
            # SQL Serverの全実行結果を読み進め、後半のINSERTやCOMMITのエラーも検出する。
            while cursor.nextset():
                pass
        finally:
            cursor.close()
    print(f"DB「{TARGET_DATABASE_NAME}」への仮データ挿入が完了しました。")


def setup_database() -> None:
    """MI向けDB・テーブルを作成し、仮データSQLが存在する場合は初期データを登録する。"""
    target_url = resolve_target_url(TARGET_DATABASE_NAME)
    ensure_database(target_url)
    # 対象DB（TONOPS-SCH-MI）専用のエンジンを作成し、他DBへ誤って適用されないようにする。
    target_engine = make_engine(target_url.render_as_string(hide_password=False))
    try:
        # 現在のモデル定義でテーブルを作成する。DB構成を変更した場合は、DBを削除してから実行する。
        Base.metadata.create_all(target_engine)
        if target_engine.dialect.name == "mssql":
            seed_sqlserver(target_engine)
            return
        print("SQLite接続のため、テーブル作成のみ完了しました（仮データ登録なし）。")
    finally:
        target_engine.dispose()


def main() -> None:
    """コマンドからMI向けDBの初期設定を実行し、完了メッセージを表示する。"""
    parser = argparse.ArgumentParser(prog="python -m DataBase_MI.setup_mi_database", description=__doc__)
    parser.parse_args()
    setup_database()
    print(f"DB（{TARGET_DATABASE_NAME}）の初期設定が完了しました。")


if __name__ == "__main__":
    main()
