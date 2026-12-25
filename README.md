<!-- バックエンドの構成・起動・DB再作成・仮データ登録手順を説明する資料。 -->

> 2026-11-16：週間勤務・稼働停止予定はLocationIDで拠点へ直接関連付ける。M_Locations.CalendarIDを廃止し、稼働時間APIをGET /api/v1/locations/{locationId}/working-timeへ変更。開発用DBは更新済みのDB作成・仮データ挿入クエリで再作成する。[変更内容・DB作成手順](docs/CALENDAR_LOCATION_LINK_20261116.md)を参照。

> 最新の日時仕様：DBは日本時間の`datetime2(7)`、通常APIは日本時間（`+09:00`）で入出力。ボードは描画用に時差表記なしの日本時間を使用する。DBは再作成して使用する。過去のUTCに関する記録は変更当時の仕様。詳細はバックエンドの`docs/DATETIME_JST.md`を参照。

> 現行構成（2026-11-11）：`M_Product` → `M_ProductProcesses` → `M_ProductProcessResources`。組織を削除し、曜日・時間帯を`M_Calendars`へ統合。拠点ごとの週次勤務を使い、終了時刻が開始時刻より後の同日勤務だけを登録する。例外は休日・設備停止として扱う。以下の日付付き記録は変更当時の仕様。

> 現行構成（2026-11-13）：旧属性定義・ルールを廃止し、曜日制限を製品工程の4列へ統合。23テーブル・255カラム。工程の曜日・有効状態・適用開始終了日時は画面から登録・更新可能。DBの再作成は[変更内容と手順](docs/DB_SCHEMA_UPDATE_20261113.md)を参照。

# 助っ人くん バックエンド（TONOPS-SCH-backend）

## 現在の実装範囲（2026-11-24）

| 項目 | 現在の動作 |
|---|---|
| 計算の時間単位 | 既定は日単位（`DAY`：作業者×稼働日の日次バケット計算）。分単位（`MINUTE`：設備ベースの時刻計算）も維持し、計算設定で切替可能。詳細は[日単位計画モード仕様](docs/DAY_BUCKET_MODE_20261124.md)を参照 |
| DB構成 | 日単位の割付は `T_PlanAssignments` に工程の日程と設備、`T_PlanAssignmentWorkers` に実際の担当者を1人1行で保存。既存DBは[移行手順](docs/DAY_BUCKET_MODE_20261124.md#既存dbの移行)を参照 |
| 設備（リソース） | 分単位モードで工程の実行候補・同時作業数・拠点共通の稼働時間を計算に使用。`DailyCapacityHours`は保存のみで、計算には未反映 |
| 作業者 | 本人情報・1日の作業台数上限・通常勤務・例外休日・スキルマップ・オーダー作業者指定を管理し、日単位モードの計算・検証・手動編集・計画ボードへ連携済み |
| 実績登録画面（`/sukettokun/dispatch`） | 承認済み予定の表示・印刷。実際の開始・終了日時や数量を`T_WorkActuals`へ保存する処理は未実装 |
| タスク | `TaskID`で識別。`TaskNo`・`IsSummary`・`ProgressPct`・`AttributesJSON`は廃止 |

以下の日付付き変更記録の列数・旧名称は、変更当時の内容。現在の定義はソースと[システム概要](docs/SYSTEM_OVERVIEW.md)を参照する。

> 2026-11-12：設備の種別・個別カレンダーと計算時間上限を廃止。計画・停止例外・計算実行の開始終了はStartAt・EndAt、担当工程はM_WorkerSkillMap・WorkerSkillMapIDに統一。作業中実績はEndAt・StatusをNULLで保存する。[変更一覧・DB作成・確認手順](docs/DB_SCHEMA_UPDATE_20261112.md)を参照。

> 作業者4マスタと仮データを追加済み。2026-11-16：本人の基本情報に加え、通常稼働時間・例外休日・スキルマップの画面とAPIを追加。例外休日はWorkerIDで本人へ直接関連付け、勤務未登録でも登録できる。勤務削除で休日の参照先・監査情報を変更しない。DB作成・仮データクエリとPython仮データも同じ定義へ更新。作業者設定を考慮する計画計算は未実装。[設定画面とAPIの仕様](docs/WORKER_SETTINGS_20261116.md)を参照。

> 2026-11-11：`M_Organizations`と関連`OrganizationID`、`M_CalendarPatterns`を削除。`M_Calendars`に曜日・勤務開始終了・勤務名を持たせ、拠点の`DefaultCalendarID`を`CalendarID`へ変更。カレンダー例外は`StartTime`・`EndTime`へ改名し、`IsWorking`を削除。共通監査列`UpdatedAt`・`UpdatedBy`は継続する。[変更内容とDB作成手順](docs/DB_SCHEMA_UPDATE_20261111.md)を参照。

> 2026-11-10：切替時間・切替ルール・計算設定・作業実績のテーブルと関連列を改名。各コード列・拠点TimeZone・計画番号・違反コードを廃止し、オーダーをWBSNumber・DeadLine・ShippingDate、計画の備考をRemarksへ変更。追加で設備の時間単価・属性、親オーダーID、親タスクID・節目指定・予定工数を廃止。作り直した空のDBを対象とする。[変更内容とDB作成手順](docs/DB_SCHEMA_UPDATE_20261110.md)を参照。

> 2026-10-30: 表示用語を、マスタは「工程」、オーダー・計画は「タスク」へ戻した。集計の表示名やエラーメッセージも同じ呼び方に揃え、Product系の名称・API項目・DB構造・計算条件は維持する。

> 2026-10-30: 製品モデル・列名・APIをProduct系へ統一。`M_Product.ProductID`・`ProductCode`・`ProductName`、`/products`、製品の属性区分 `PRODUCT` を使う。IDの数値と計算処理は維持する。`DataBase/query` 内の製品に関係するSQL2ファイルも更新したが、実行していない。

> 2026-10-30: 計算実行の保存先を `T_SolverRunResult` へ変更。列・保存値と `/solver-runs` のAPIは維持する。`DataBase/query` 内の新規作成SQLも同じ名称へ更新済み。実DBへの変更は行っていない。

> 2026-10-30: 拠点のモデル・APIをLocation系へ統一。`/api/v1/locations` と `locationId` を使い、DBでは `M_Locations`・`LocationID`・`LocationCode`・`LocationName` を参照する。実DBと `DataBase/query` 内の保存済みSQLは今回変更していない。

> 2026-10-30: プログラムとAPIはOrder/Ordersへ改称。DBもT_Orders・OrderID等へ変更される前提で動作する。既存のSYSTEM_OVERVIEW.md等に記載されたJob名は変更前の構成を含む。現行APIは/api/v1/orders。


生産スケジューリングシステム「助っ人くん」のバックエンドです。
REST API（FastAPI）、スケジューリングエンジン（Google OR-Tools CP-SAT）、ソルバーワーカーを含みます。

* フロントエンド: [tds-dev/TONOPS-SCH-frontend](https://github.com/tds-dev/TONOPS-SCH-frontend)
* システム全体の説明（スケジューリングロジック、DB スキーマ、画面とテーブルの対応、API 一覧）:
  **[docs/SYSTEM_OVERVIEW.md](docs/SYSTEM_OVERVIEW.md)**
* 開発の経緯（フェーズごとの内容）: [docs/PHASES.md](docs/PHASES.md)

---

> 段取り替えを製品工程IDの組合せへ変更。旧属性列を廃止し、仮データ・SQL・設計書docs/DB.xlsxも更新。[仕様とDB作成手順](docs/PRODUCT_PROCESS_SWITCHES.md)を参照。

## 1. 必要な環境

| ソフトウェア | バージョン | 備考 |
|---|---|---|
| Windows | 10 / 11 | Linux・macOS でも動作します（手順のコマンドを読み替えてください） |
| Python | 3.12 推奨（3.11 以上） | `py -3.12 --version` で確認 |
| SQL Server | 2017 以降（Express 可） | ローカルの既定インスタンスを想定 |
| ODBC Driver for SQL Server | 17（18 も可） | 他の社内システムと同じ 17 を既定にしています |
| Git | 任意 | |

> SQL Server に **Windows 認証** でログインでき、データベースを作成できる権限（sysadmin または dbcreator）が必要です。
> 権限がない場合は、DBA に空の `TONOPS-SCH` データベースを作ってもらえば、テーブル作成以降は db_owner 権限で動きます。

インストール済みの ODBC ドライバーは PowerShell で確認できます:

```powershell
Get-OdbcDriver | Where-Object Name -like "*SQL Server*" | Select-Object Name
```

---

## 2. インストール

### 2.1 ソースの取得

```bat
cd %USERPROFILE%\Documents
git clone https://github.com/tds-dev/TONOPS-SCH-backend.git
cd TONOPS-SCH-backend
```

### 2.2 Python 仮想環境と依存パッケージ

```bat
py -3.12 -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

主なパッケージ: `fastapi`, `uvicorn`, `sqlalchemy`（2.x）, `pydantic`（2.x）, `pyodbc`, `ortools`, `tzdata`。

> フォルダーを移動・名前変更した場合、`.venv` は作り直してください（中に絶対パスが残るため）。

### 2.3 設定ファイル（.env）

```bat
copy .env.example .env
```

`.env` の主な項目:

| 項目 | 既定値 | 説明 |
|---|---|---|
| `DATABASE_URL` | `mssql+pyodbc://@localhost/TONOPS-SCH?driver=ODBC+Driver+17+for+SQL+Server` | 接続先。ユーザー名なし = Windows 認証 |
| `CORS_ORIGINS` | `http://localhost:4200` | API を呼び出せるオリジン（カンマ区切り） |
| `WORKER_POLL_SECONDS` | `2` | ワーカーが計算依頼を確認する間隔（秒） |
| `SOLVER_MAX_TIME_SECONDS` | `60` | 日単位・分単位の探索時間の上限（秒） |
| `SOLVER_RELATIVE_GAP_LIMIT` | `0.05` | 評価値と理論上の下限の相対差。0.05 は 5%、0 は許容差による打ち切りなし |

接続先の例（`.env.example` にも記載）:

```ini
# SQL Server Express（名前付きインスタンス）
DATABASE_URL=mssql+pyodbc://@localhost\SQLEXPRESS/TONOPS-SCH?driver=ODBC+Driver+17+for+SQL+Server

# SQL Server 認証
DATABASE_URL=mssql+pyodbc://USER:PASSWORD@localhost:1433/TONOPS-SCH?driver=ODBC+Driver+17+for+SQL+Server

# ODBC Driver 18（暗号化が既定で必須のため TrustServerCertificate を付ける）
DATABASE_URL=mssql+pyodbc://@localhost/TONOPS-SCH?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes
```

`.env` は Git に含めません（`.gitignore` 済み）。パスワードを書く場合も共有しないでください。

### 2.4 DB・テーブル・デモデータの初期設定

```bat
python -m DataBase.setup_database
```

* SQL Serverでは接続設定のサーバー上に共通DB「TONOPS-SCH」を作成し、センシング（ID 1）・先端半導体MIテクノロジー（以下MI、ID 2）・パン工場（ID 3）を登録します。
* 既存のテーブルは変更しません（未作成のテーブルだけ作ります）。
* 通常実行では、SQL Serverは拠点が1件でも登録済みの場合、SQLiteはパン工場が登録済みの場合に仮データの追加をスキップします。
* 拠点は`M_Locations`に作成し、関連テーブルは`LocationID`で紐付けます。手動実行用SQLも同じ定義です。

パン工場に、ミキサー・オーブン・包装機を各2台、製品6件、製品工程18件、実行候補18件、オーダー7件、タスク21件、下書き計画2件を登録します。
標準カレンダーは月〜土の06:00–12:00 / 13:00–18:00、日曜は休みです。
曜日・時間帯ごとの12行を`M_Calendars`に直接登録し、同じ`LocationID`の勤務行をまとめて1つの週次カレンダーとして使います。`M_Locations.CalendarID`は持たず、休日・設備停止も`M_CalendarExceptions.LocationID`から拠点へ直接紐づけます。勤務未登録の場合は常時稼働、登録済み勤務の休日・停止時間は稼働なしとして扱います。

下書きの計画名は「11月第3週_パン製造計画」「11月第3週_パン製造計画v2」です。
駅前店・中央店・北口店向けのオーダーを想定し、両計画とも2026-11-16 06:00～2026-11-21 06:00（日本時間）の5日間、計算設定は「パン製造・納期優先」です。日付は初期設定の実行日によって変わりません。
Python版・SQL版とも、比較用の割付39件とKPI14件を登録します。初期登録ではOR-Toolsを実行せず、登録済みの割付・評価値でボードと比較画面を確認できます。「計算実行」を押すと、その時点の設定で割付・評価値を更新します。
製品は食パン・バターロール・フランスパン・あんパン・メロンパン・くるみパンの6種類です。タスクには分類属性を保存しません。

製品は作るパンそのもの、製品工程は「こねる → 焼く → 包装する」の順に実行する各作業、タスクはオーダーごとの実行対象です。
製品は`M_Product`、製品に直接紐づく工程は`M_ProductProcesses`、分単位の工程候補は`M_ProductProcessResources`、日単位の製品×工程区分の設備候補は`M_ProductProcessGroupResources`、オーダーごとのタスクは`T_Tasks`に保存します。[設備候補の登録・既存DBへの追加手順](docs/PROCESS_GROUP_RESOURCES.md)を参照してください。
タスク用の設備候補・前後関係は保存せず、計算・検証・詳細取得のたびに製品工程とオーダー数量から組み立てます。設備候補・所要時間・工程順・待ち時間のマスタ編集は、次回の計算・検証に反映します。新規登録と製品変更時はタスクを自動作成し、工程からの初回生成は工程付きタスクが0件の場合だけ受け付けます。

手動タスクは `ProductProcessID` を NULL として登録します。製品変更時も保持し、計画ボードでユーザーが配置します。日単位では作業者の役割から配置候補を取得し、未指定なら拠点内の全作業者を候補とします。分単位ではリソースと作業時間帯を指定します。工程付きのタスクは従来のスキルや設備候補で計算します。

手動タスクは `PATCH /tasks/{id}` で名前・表示順・役割（日単位のみ）を個別に変更できます。工程付きのタスクは役割のみ変更できます。既存の割付は維持します。
`DELETE /tasks/{id}` は手動タスク専用です。割付・実績・下書き以外の計画の課題がある場合や、拠点の計算中は削除を拒否します。削除時は同じオーダーの連続する表示順を詰め、下書きの該当課題を削除して未割付件数を更新します。

製品コード・単位・製品と工程とタスクの属性、および工程ルートの名称・版・既定指定は持ちません。デモ生成用の分類は曜日制限・段取り替え設定を組み立てるPython内部の値であり、タスクへ保存しません。曜日制限は工程設定、段取り替えは製品工程IDで判定します。
所要時間は工程（`M_ProductProcesses`）の準備＋固定時間＋切り上げ（個数×単位当たり時間）で計算し、発酵60分・冷却30分は工程間の待ち時間として表現します。時間3項目は工程に登録し、設備候補（`M_ProductProcessResources`）には保持しません。設備未登録でも時間の保存・オーダー詳細での表示ができます。リソースなし工程の自動日程計算は今回の変更に含めません。
食パン200個の場合、作業時間はこねる40分、焼く55分、包装する35分です。時間はデモ用の仮設定です。
製品工程IDによるミキサーの段取り替え、くるみパンの平日製造制約、プラン計算設定「パン製造・納期優先」も登録します。

通常実行では登録済みのデモデータを更新しません。

今回の構成は新規DB用です。この初期設定は既存テーブル・カラムを削除・変換しないため、旧構成のDBは作り直してから実行してください。
SSMSで手動作成する場合は、`DataBase/query/create_database_sqlserver.sql` → `schema_sqlserver.sql` → `seed_demo_sqlserver.sql`の順に実行します。Pythonの初期設定と手動SQLのデータ登録は、どちらか一方を使ってください。

既存DBに製品×工程区分の設備候補を追加する場合は、アプリ更新前に`DataBase/query/add_product_process_group_resources_sqlserver.sql`を手動適用します。同一区分の工程別候補が一致する場合のみ共有先へコピーし、異なる場合は対象を表示して変更を取り消します。元の候補は削除しません。

既存DBで日単位計画の参照出荷日範囲を使う場合は、アプリ更新前に`DataBase/query/add_plan_order_reference_dates_sqlserver.sql`を手動適用します。既存の計画・割付を保持し、新しい日付列はNULLで追加されます。
SQL Server用の初期データは、PythonとSSMSで共通の `DataBase/query/seed_demo_sqlserver.sql` にまとめています。

#### 既存の共通DBにMIの仮データを反映する

役割マスタを含む現行のテーブル構成が必要です。上記SQLの先頭で役割（`@MiRoles`）、担当製品と作業者（`@MiAssignments`）、共通工程（`@MiSteps`）、案件（`@MiOrders`）を定義しています。バックエンドのルートで次のコマンドを実行します。

```bat
python -m DataBase.setup_database --update-mi
```

SSMSで反映する場合は、同じSQLの `@UpdateMiOnly` を実行時だけ `1` にします。Pythonではコマンドの指定が優先されます。

ID 2の日単位拠点が旧名「MI」の場合は、IDを維持して「先端半導体MIテクノロジー」に変更します。未登録の場合は新名称で追加します。既存のIDや拠点名が競合する場合は処理を中止します。旧構成でパン工場がID 2、MIがID 3のDBでは、このコマンドで拠点IDの入れ替えは行いません。

役割は名称で照合し、未登録分を追加して、既存の有効な役割は表示順だけを更新します。改名は新しい役割の追加として扱い、元の役割は削除しません。論理削除済みの名称は再登録しません。センシング・パン工場のデータとテーブル定義は変更しません。

- 日単位の計算設定「納期期限SOFT」「納期制限HARD」を登録します。同じ納期制約の設定がある場合は登録済みの設定を維持し、不足する種類だけを追加します。
- 吉村はINS、朴はOMの全3工程を担当します。両名とも月～金の09:00～17:30、1日上限10台です。MI拠点の通常勤務も補います。
- INS・OMともに社内調整25日、ソフトデバッグ5日、現地調整15日の順です。工程と同名の3区分を両製品で共用し、作業日目安は未指定です。作業者画面と日単位計算で使用する製品×工程区分のスキル `M_WorkerProcessGroupSkillMap` に、工程別スキルから担当可否と優先指定を引き継ぎます。
- 納入日を納期に、売上日を備考に保存します。数量は各1台、優先度は50です。工程とタスクの役割は担当作業者の役割と同じです。
- 作業者・製品・工程区分・工程・勤務・スキルは不足分だけを追加します。既存のINS・OMで工程名と順番が一致し、区分が空欄の工程には、工程IDを維持して区分を補います。オーダーはMI拠点のWBSで照合し、既存のWBSはタスクも含めて変更しません。同名の作業者が複数いる場合や、担当役割・工程構成に競合がある場合は処理を中止します。

DB構成を変更した場合は、既存DBを削除してから上記のPython初期設定または手動SQLで再作成してください。変更内容と確認手順は[タスク条件の組み立て](docs/TASK_CONDITIONS.md)を参照してください。
SQLファイルや実行結果のファイル出力は行いません。既存の手動実行用SQLは`DataBase/query`フォルダにあります。

---

## 3. 起動

**API とソルバーワーカーの 2 つのプロセス** を起動します。どちらも `.venv` を有効にしたターミナルで実行します。

### 3.1 API サーバー（ターミナル 1）

```bat
cd %USERPROFILE%\Documents\TONOPS-SCH-backend
.venv\Scripts\activate
uvicorn app.main:app --reload
```

* API: http://localhost:8000/api/v1/...
* Swagger UI（API の一覧と試行）: http://localhost:8000/docs
* 死活監視: http://localhost:8000/health

### 3.2 ソルバーワーカー（ターミナル 2）

```bat
cd %USERPROFILE%\Documents\TONOPS-SCH-backend
.venv\Scripts\activate
python -m app.worker
```

画面の「計算実行」は計算依頼を `T_SolverRunResult` に登録するだけで、**実際の計算はワーカーが行います**。
ワーカーが起動していないと、計算は「待機中」のまま進みません（起動すると待機中の依頼から順に処理します）。

### 3.3 フロントエンド

画面を使う場合は [TONOPS-SCH-frontend](https://github.com/tds-dev/TONOPS-SCH-frontend) の README に従って
`npm start` し、http://localhost:4200/sukettokun/ を開きます。

---

## 4. 動作確認

### 4.1 画面から

1. **計画一覧・比較** → 仮データの「11月第3週_パン製造計画」を開き、登録済みの割付とKPIを確認する。新規作成する場合は、計画名・開始日時・終了日時・計算設定を指定する。仮データを対象にする期間は2026-11-16 06:00～2026-11-21 06:00。
2. 再計算する場合は **計画ボード** →「計算実行」。探索状況を確認し、終了後に割付・KPI・課題を確認する。所要時間はデータと条件によって変わる。
3. ドラッグで調整 →「承認」→ **実績登録**（`/dispatch`）で2026-11-16～20の予定を確認する。必要に応じて印刷する。

### 4.2 Swagger UI から（画面なし）

日単位計画の新規作成では、`orderReferenceStartDate` と `orderReferenceEndDate` を任意で指定できます。両端を指定した場合、出荷日（未指定時は納期）がその範囲にあるオーダーを参照します。片方でもNULLの場合は日付で絞り込みません。開始日と終了日は範囲に含み、計画コピーでは元の範囲を引き継ぎます。

1. `POST /api/v1/plans`:
   `{"locationId": 1, "startAt": "2026-11-16T06:00:00+09:00", "endAt": "2026-11-21T06:00:00+09:00", "planName": "11月第3週_確認用計画"}`
   （オフセットなしの日時も日本時間として扱います。同じ拠点内で重複しない計画名を指定してください）
2. `POST /api/v1/plans/{planId}/solve` に `{"scope": "FULL"}`
   （ワーカーなしで試す場合は `{"scope": "FULL", "wait": true}`。探索時間はサーバー共通設定に従います）
3. `GET /api/v1/solver-runs/{runId}` で終了状態と `progressJSON.stopReason`、割付・未割付の件数を確認
4. `GET /api/v1/plans/{planId}/board`、`/kpis`、`/violations` で結果を確認
5. `POST /api/v1/plans/{planId}/approve` → `GET /api/v1/dispatch?locationId=1&date=2026-11-16`

探索上限までに実行可能解が得られた場合は最良解を保存し、残りは計画ボードの「未割付タスク」から配置できます。解が得られなかった場合も `Result/calculation_*.txt` を出力します。打ち切り後などに手動割付を保存すると、計画全体の割付・未割付・課題を `Result/manual_*.txt` に記録します。探索上限の時間には入力取得、モデル組立、結果保存を含みません。

---

## 5. ディレクトリ構成

```
TONOPS-SCH-backend/
├── app/
│   ├── main.py                 FastAPI アプリ（ルーター登録、CORS、/health）
│   ├── worker.py               ソルバーワーカー（T_SolverRunResult をポーリング）
│   ├── core/                   設定（config）、DB エンジン（db）、時刻ユーティリティ（timeutil）
│   ├── models/                 SQLAlchemy モデル
│   │   ├── masters.py          M_* マスタテーブル
│   │   ├── transactions.py     T_* トランザクションテーブル
│   │   ├── base.py             監査列・論理削除列
│   │   └── types.py            列型（SQL Server: NVARCHAR / DATETIME2）
│   ├── schemas/base.py         Pydantic 共通（camelCase の JSON、日本時間の日時、CRUD スキーマ自動生成）
│   ├── routers/                REST エンドポイント
│   │   ├── crud.py             マスタ用の汎用 CRUD
│   │   ├── masters.py          マスタの CRUD 登録
│   │   ├── orders.py             オーダー・作業（タスク生成など）
│   │   ├── plans.py            計画・計算・承認・SSE
│   │   └── board.py            計画ボード・手動編集・比較・実績登録
│   ├── services/               業務ロジック（計画作成、承認、編集、ボード整形、カレンダー、タスク生成、デモデータ）
│   └── engine/                 スケジューリングエンジン
│       ├── problem.py          ソルバー入力（Problem）の型
│       ├── snapshot.py         DB → Problem
│       ├── model_builder.py    Problem → CP-SAT モデル → 解
│       ├── evaluate.py         割付の検証（違反）と KPI
│       ├── edit.py / compare.py 手動編集・計画比較（純粋関数）
│       ├── solve.py            計算の実行と結果の保存
│       └── weekdays.py         工程の曜日制限（自動計算・違反検証）
├── DataBase/
│   ├── setup_database.py       DB・テーブルの作成とデモデータ登録
│   └── query/                  SSMSで手動実行するSQL
│       ├── create_database_sqlserver.sql
│       ├── schema_sqlserver.sql
│       └── seed_demo_sqlserver.sql
├── docs/                       設計資料
├── .env.example                設定のひな形
├── requirements.txt
└── pyproject.toml              プロジェクト情報・ruff の設定
```

---

## 6. よく使うコマンド

| 目的 | コマンド |
|---|---|
| API 起動 | `uvicorn app.main:app --reload` |
| ワーカー起動 | `python -m app.worker` |
| DB・テーブルの作成とデモデータ登録 | `python -m DataBase.setup_database` |

---

## 7. トラブルシューティング

Order系へ変更したSQLファイルの内容と実行順は、[DB作成・初期データSQL](docs/DB_SQL.md)を参照してください。

| 症状 | 原因と対処 |
|---|---|
| `IM002 データ ソース名および指定された既定のドライバーが見つかりません` | `.env` の `driver=` の ODBC ドライバーが未インストール。`setup_database` がインストール済みのドライバーを表示するので、そのどれかに変更（空白は `+`） |
| `Login failed` / `Cannot open database` | Windows 認証のユーザーに SQL Server のログイン・権限がない。SSMS でログインを追加するか、SQL Server 認証の URL に変更 |
| `CREATE DATABASE permission denied` | DB 作成権限がない。DBA に空の `TONOPS-SCH` を作ってもらい、`setup_database` を再実行 |
| サーバーが見つからない（タイムアウト） | Express などの名前付きインスタンスは `localhost\SQLEXPRESS` と指定。SQL Server サービスが起動しているか確認 |
| 画面で「計算実行」しても「待機中」のまま | ワーカー（`python -m app.worker`）が起動していない |
| 計算が「失敗」になる | ボードの計算パネルにエラーが出ます。多いのは計画期間が短すぎる・リソース候補がない作業。ワーカーのログも確認 |
| 画面に「サーバーに接続できません」 | API（ポート 8000）が起動していない |
| 初期設定を再実行してもデモデータが追加されない | SQL Serverは拠点登録済み、SQLiteはパン工場登録済みで初期登録をスキップする。SQL ServerのMIだけの反映には `--update-mi` を使う |
| 計画を作っても割付対象の作業がない | デモは2026-11-16 06:00開始の固定日付。2026-11-16 06:00～2026-11-21 06:00の計画期間で確認する。完了・取消済みの作業は計算対象外 |

---

## 8. 開発の規約

* テーブル名は `M_`（マスタ）/ `T_`（トランザクション）、列名は PascalCase、主キーは `<Entity>ID`、
  監査列 `CreatedAt/By`、`UpdatedAt/By`、論理削除 `DeleteFlag`（工程くんと同じ）。
* 日時はDBに時差情報なしの日本時間で保存。通常APIは`+09:00`付きの日本時間で返し、入力のオフセットは日本時間へ変換します。オフセットなしの入力は日本時間として扱います。
  計画ボード・実績登録の描画用日時は、日本時間のオフセットなし文字列を使用します。
* API の JSON は camelCase（`resourceName`、`locationId`）。
* 認証は未実装。`CreatedBy` / `UpdatedBy` には `X-User-Email` ヘッダーの値（なければ `system`）を記録します。
* コメント・docstring・メッセージは日本語。
* DB構成を変更した場合は、DBを削除してから `python -m DataBase.setup_database` でDB・テーブル・仮データを再作成します。
