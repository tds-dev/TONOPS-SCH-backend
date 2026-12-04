"""アプリケーション設定。環境変数または .env ファイルから読み込む。"""
from functools import lru_cache
from typing import ClassVar

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


# 接続先・認証前の操作者名・アプリ共通の日本時間をまとめる設定。
class Settings(BaseSettings):
    # 環境変数とUTF-8の設定ファイルを読み込む設定。
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # SQL Server の項目別接続設定（.env の SQL_SERVER / SQL_DATABASE / SQL_USERNAME / SQL_PASSWORD）。
    sql_server: str = "localhost"
    sql_database: str = "TONOPS-SCH"
    sql_username: str = ""
    sql_password: str = ""
    # ODBCドライバーはバージョン17固定。
    sql_odbc_driver: ClassVar[str] = "ODBC Driver 17 for SQL Server"

    cors_origins: str = "http://localhost:4200"
    worker_poll_seconds: float = 2.0
    # CP-SATの探索時間上限（秒）と相対ギャップの許容値。0のギャップは近似での打ち切りを無効にする。
    solver_max_time_seconds: float = Field(default=60.0, gt=0, allow_inf_nan=False)
    solver_relative_gap_limit: float = Field(default=0.05, ge=0, lt=1, allow_inf_nan=False)
    # フロントと共通の日本時間。環境変数で上書きせず、表示・入力のずれを防ぐ。
    app_timezone: ClassVar[str] = "Asia/Tokyo"
    # 認証を導入するまでの CreatedBy / UpdatedBy の既定値
    default_user: str = "system"

    @property
    def database_url(self) -> str:
        """項目別の接続設定から SQLAlchemy 用の SQL Server 接続文字列を組み立てる。"""
        server = self.sql_server.strip()
        database = self.sql_database.strip()
        username = self.sql_username.strip()
        password = self.sql_password.strip()

        if not server or not database:
            raise ValueError("SQL_SERVER と SQL_DATABASE を .env で設定してください。")

        # host:port 形式が指定された場合のみポート番号を分離。
        host = server
        port: int | None = None
        if ":" in server and "\\" not in server:
            host_part, port_part = server.rsplit(":", 1)
            if port_part.isdigit():
                host = host_part
                port = int(port_part)

        query: dict[str, str] = {"driver": self.sql_odbc_driver}
        # ユーザー名が空欄の場合は Windows 認証を使用。
        if not username:
            query["Trusted_Connection"] = "yes"

        url = URL.create(
            drivername="mssql+pyodbc",
            username=username or None,
            password=password or None,
            host=host,
            port=port,
            database=database,
            query=query,
        )
        return url.render_as_string(hide_password=False)

    @property
    def cors_origin_list(self) -> list[str]:
        # カンマ区切りの接続許可先を、空欄を除いた一覧へ変換する。
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    # 設定を一度だけ読み込み、各処理から同じ値を参照する。
    return Settings()
