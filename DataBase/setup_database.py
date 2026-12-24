r"""
--------------------------------------------------------------------------------------------------------------

DB新規作成・テーブル作成・デモデータ登録実行方法

1.ルートフォルダに移動。
Set-Location -LiteralPath 'C:\Users\taisei_fujita\Desktop\TONOPS-SCH-backend\TONOPS-SCH-backend'

2.初期設定スクリプトを実行。
python -m DataBase.setup_database

--------------------------------------------------------------------------------------------------------------
共通DB（TONOPS-SCH）・テーブル作成とデモデータ登録を行う初期設定用プログラム。
製品・工程・実行候補をM_Product・M_ProductProcesses・M_ProductProcessResourcesへ登録する。
日単位の設備候補はM_ProductProcessGroupResources、リソース・リソースグループの対象工程区分はM_Resources・M_ResourceGroups.ProcessGroupID、作業者スキルマップ（担当可否・教育向け優先割当IsPriority）はM_WorkerProcessGroupSkillMapへ製品×工程区分で保存する。検査成績書納期はT_Orders.InspectionReportDeadLine、対象工程フラグはM_ProductProcesses.IsInspectionReportTargetFlagで管理する。
既存DBの設備候補移行にはquery/add_product_process_group_resources_sqlserver.sqlを使用する。
準備時間・固定時間・数量当たり時間はM_ProductProcessesへ登録し、実行候補には保持しない。
数量当たりの作業時間はProcessingMinutesとし、日単位計算で不要なため準備・固定・数量当たり時間はいずれもNULLを許可する。
工程ルートの選択・版管理は行わず、工程はProductIDで製品に直接紐づける。
製品は任意のProductCode（NVARCHAR(100)）を持つ。単位・製品と工程の属性は持たず、タスクにも属性を登録しない。
オーダーは種別・計画の管理元・属性の列を持たない。
2026-11-24: 日単位計算モード（フェーズ1）対応。工程区分マスタM_ProcessGroupsを追加し、M_Product.ExcludeFromDailyCap、M_ProductProcessesの日次列（ProcessGroupID・StandardOffsetDaysBefore・StandardOffsetDaysAfter・DurationDays・MinLagDays・MaxLagDays）、M_Workers.MaxDailyQuantityを追加。M_CalculationSettings.TimeUnitの既定値はDAYとし、T_PlanAssignments.ResourceID・WorkerIDは両方NULL許可（どちらか一方以上必須）、T_OrdersのWBSNumber一意制約は撤廃した。
2026-11-26: M_Resources.CapacityをNULL許可（初期値NULL・仮データはすべてNULL）へ変更し、M_Resources.DailyCapacityQuantity（int・NULL許可・初期値NULL）とM_ProductProcesses.MaxHolidaysAfter（int・NULL許可・初期値NULL）をモデル・DBクエリ・仮データへ反映した。M_WorkerSkillMap.MaxDailyQuantityをMaxDailyProcessQuantityへ改名し、T_Plans.RowVer・T_PlanAssignments.Units・T_PlanAssignments.RowVerを削除した。
オーダーの複数作業者指定はT_OrderWorkers（OrderWorkerID・OrderID・WorkerIDの3列）に保存し、計画計算への反映は後続フェーズで行う。

バックエンドのルートで python -m DataBase.setup_database を実行する。
SQL Server接続時は .env の DATABASE_URL のDB名にかかわらず、対象DBを TONOPS-SCH に固定して作成・接続する。
テーブルはモデルから作成し、SQL Serverの初期データはquery/seed_demo_sqlserver.sqlを実行して登録する。
SQLファイル内のUSEは除き、共通DB（TONOPS-SCH）へ登録する。
LocationID=1にセンシング、2に先端半導体MIテクノロジー（日単位・計算設定2件・役割7件・作業者2名・工程区分3件・2製品6工程・2案件6タスク）、3にパン工場を登録する。
拠点はLocationモデルを使い、M_LocationsとLocationID等の定義で作成・登録する。
計算実行の保存先は、SolverRunモデルのT_SolverRunResultとして作成する。
タスクの設備候補・前後関係の複製テーブルは作らず、製品工程から利用時に組み立てる。
旧属性定義・ルールは作成せず、曜日制限は製品工程に保持する。
段取り替えは前後の製品工程IDを参照し、AttributeKey・FromValue・ToValueは作成しない。
デモはパン6製品、製品工程18件、実行候補18件、店舗向けオーダー7件、タスク21件、下書き計画2件を登録する。
計画名は「11月第3週_パン製造計画」「11月第3週_パン製造計画v2」とする。
両計画は2026-11-16 06:00～2026-11-21 06:00の5日間とし、比較撮影用の割付39件・評価値14件も登録する。
新規テーブルには、同じ拠点内で計画名を重複させない現在のモデル定義を適用する。
タスクは作業番号・集約指定・進捗率・属性の列を持たず、TaskIDで識別する。
SQL Serverの通常実行では拠点が1件でも登録済みなら仮データ登録をスキップする。
既存の共通DBにMIの仮データだけを反映する場合は python -m DataBase.setup_database --update-mi を実行する。
SQLite用の従来のパン工場データ登録はapp/services/demo_seed.pyを使用する。
勤務時間はM_Calendarsへ直接登録し、組織・カレンダーパターンは作成しない。
作業者3人・全工程リンク54件・勤務36件・例外休日1件も作成する。作業者の画面・APIは実装済みで、計算連携は行わない。
例外休日はWorkerIDで本人へ直接関連付け、通常稼働時間の登録・削除から独立させる。
2026-11-13: 全23テーブル・255列。担当工程はM_WorkerSkillMap・WorkerSkillMapIDで識別する。
設備は所属拠点の勤務を共有し、計画・停止例外・計算実行の開始終了列をStartAt・EndAtへ統一する。
2026-11-16: 拠点のCalendarIDを廃止し、週間勤務・停止予定はLocationIDで直接関連付ける。
開発用DBの構成を変更した場合は、DBを削除して現在の定義で再作成する。
計算時間上限は持たず、作業中の実績はEndAt・StatusともNULL、終了時はDONEまたはSUSPENDEDとする。
"""
import argparse
from pathlib import Path
import re

from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app import models  # noqa: F401  全テーブルの定義を登録する。
from app.core.config import get_settings
from app.core.db import Base, make_engine
from app.models.masters import Location
from app.services.demo_seed import DEMO_LOCATION_NAME, seed_demo

# このスクリプトが作成・初期化するSQL Serverデータベース名。
TARGET_DATABASE_NAME = "TONOPS-SCH"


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
    # DB名をSQLの識別子として扱えるか確認する。
    name = target_url.database
    if not name or "]" in name:
        raise SystemExit(f"DATABASE_URL のデータベース名が不正: {name!r}")
    # 対象DBを作る前に、管理用のmasterへ接続する。
    master = create_engine(target_url.set(database="master"), isolation_level="AUTOCOMMIT")
    try:
        try:
            connection = master.connect()
        except DBAPIError as exc:
            raise SystemExit(connection_help(target_url, exc)) from None
        with connection:
            if connection.execute(text("SELECT DB_ID(:name)"), {"name": name}).scalar() is None:
                connection.execute(text(f"CREATE DATABASE [{name}]"))
    finally:
        master.dispose()


def connection_help(url: URL, exc: DBAPIError) -> str:
    """SQL Serverへの接続失敗時に、原因と設定の確認箇所を案内する。"""
    # DBドライバーが返したエラーを判別し、操作する人向けの説明を組み立てる。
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


def seed_sqlserver(target_engine: Engine, *, update_mi: bool = False) -> None:
    """共通SQLで全拠点の初期登録、または既存DBへのMIデータの反映を行う。"""
    # 実行ディレクトリに依存せず、初期設定スクリプトと同じフォルダのSQLを読む。
    seed_path = Path(__file__).resolve().parent / "query" / "seed_demo_sqlserver.sql"
    script = seed_path.read_text(encoding="utf-8-sig")
    # USEによる別DBへの切替を除き、SSMS専用のGOも取り除いて一つのバッチとして実行する。
    script = re.sub(r"(?im)^[ \t]*USE[ \t]+\[TONOPS-SCH\];[ \t]*\r?$", "", script)
    script = re.sub(r"(?im)^[ \t]*GO[ \t]*\r?$", "", script)
    # SSMS用の既定値に左右されないよう、コマンドの指定を共通SQLのモードに反映する。
    script, count = re.subn(
        r"(?im)^DECLARE @UpdateMiOnly bit = [01];$",
        f"DECLARE @UpdateMiOnly bit = {int(update_mi)};",
        script,
    )
    if count != 1:
        raise SystemExit("seed_demo_sqlserver.sql の @UpdateMiOnly 宣言を確認してください。")
    # 登録SQL自身がトランザクションを管理するため、ドライバー側の自動開始を無効にする。
    with target_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        if not update_mi and connection.scalar(select(Location.LocationID).limit(1)) is not None:
            print("登録済みの拠点があるため初期登録をスキップしました。MIだけの更新には --update-mi を指定してください。")
            return
        cursor = connection.connection.cursor()
        try:
            cursor.execute(script)
            # SQL Serverの全実行結果を読み進め、後半のINSERTやCOMMITのエラーも検出する。
            while cursor.nextset():
                pass
        finally:
            cursor.close()
    print("MIの仮データの反映が完了しました。" if update_mi else "DBの作成・仮データ挿入が完了しました。")


def setup_database(*, update_mi: bool = False) -> None:
    """通常はDBを初期化し、MI更新時は既存のSQL Serverのデータだけを扱う。"""
    target_url = resolve_target_url(TARGET_DATABASE_NAME)
    # 更新先の間違いで空のDBを新規作成したり、SQLiteのデモを投入したりしない。
    if update_mi and not target_url.drivername.startswith("mssql"):
        raise SystemExit("--update-mi はSQL Serverの共通DB専用です。")
    if not update_mi:
        ensure_database(target_url)
    # 対象DB（TONOPS-SCH）専用のエンジンを作成し、.envの接続先DB名と独立して初期化する。
    target_engine = make_engine(target_url.render_as_string(hide_password=False))
    try:
        # MIデータだけの更新では、既存のテーブル構成を変更しない。
        if not update_mi:
            Base.metadata.create_all(target_engine)
        if target_engine.dialect.name == "mssql":
            seed_sqlserver(target_engine, update_mi=update_mi)
            return
        # SQLite接続では、従来のPythonデモ登録を維持する。
        session_factory = sessionmaker(bind=target_engine, autoflush=False, expire_on_commit=False)
        with session_factory() as db:
            # 削除済みも含めてデモ拠点を確認し、再実行による重複を防ぐ。
            demo_id = db.scalar(select(Location.LocationID).where(Location.LocationName == DEMO_LOCATION_NAME))
            if demo_id is None:
                # 初期データの登録件数を受け取り、下書き計画も作成されたことを通知する。
                result = seed_demo(db)
                print(f"パン工場の仮データを登録しました（オーダー{result['orders']}件・下書き計画{result['plans']}件・"
                      f"作業者{result['workers']}人・工程リンク{result['workerSkillMaps']}件・"
                      f"作業者勤務{result['workerCalendars']}件・不在{result['workerCalendarExceptions']}件）。")
            else:
                # 登録済みの内容を保持したことを明示し、新しいデモへ更新されたとの誤解を避ける。
                print("デモデータは登録済みのため、追加・変更を行いませんでした。")
    finally:
        target_engine.dispose()


def main() -> None:
    """コマンドから初期設定を実行し、完了メッセージだけを表示する。"""
    # 未定義のオプションで誤って実行しないよう、引数を確認する。
    parser = argparse.ArgumentParser(prog="python -m DataBase.setup_database", description=__doc__)
    parser.add_argument(
        "--update-mi", action="store_true",
        help="既存の共通DBで旧拠点名MIを先端半導体MIテクノロジーに変更し、計算設定を含むMIの仮データを補う。",
    )
    args = parser.parse_args()
    setup_database(update_mi=args.update_mi)
    if not args.update_mi:
        print("DBの初期設定が完了しました。")


if __name__ == "__main__":
    main()
