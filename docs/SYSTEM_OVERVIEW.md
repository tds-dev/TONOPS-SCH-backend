<!-- SCH全体の構成、業務仕様、データ構造、APIと画面の対応をまとめる資料。 -->

> 2026-11-27：日単位の設備候補を製品×工程区分で保存する`M_ProductProcessGroupResources`と登録画面を追加。同じオーダー・区分の設備を統一する。分単位は工程候補を維持。既存DBには追加SQLの手動適用が必要。詳細は[製品×工程区分の設備候補](PROCESS_GROUP_RESOURCES.md)を参照。

> 2026-11-24：日単位計画モード（日次バケット方式、`TimeUnit = 'DAY'`）を実装し、アプリの既定時間単位を `DAY` へ変更（既存の分単位計算 `MINUTE` は維持）。25テーブル・278カラム。工程区分マスタ `M_ProcessGroups`、製品の日上限除外 `M_Product.ExcludeFromDailyCap`、製品工程の日次項目（`ProcessGroupID`・`StandardOffsetDaysBefore`・`StandardOffsetDaysAfter`・`DurationDays`・`MinLagDays`・`MaxLagDays`）、作業者の1日作業台数上限 `M_Workers.MaxDailyQuantity` を追加し、`T_Orders` のWBS番号一意制約を撤廃、`T_PlanAssignments` は `ResourceID`・`WorkerID` のどちらか一方以上必須へ変更した。`T_OrderWorkers`・作業者勤務・例外休日・スキルマップを日単位計算へ接続し、計画ボードにExcel風一覧ビュー・作業者ボード・作業者別日別負荷表を追加。詳細は[日単位計画モード仕様](DAY_BUCKET_MODE_20261124.md)を参照。

> 2026-11-20：オーダーの担当者を複数登録できるよう、`T_Orders.WorkerID` を削除し、`T_OrderWorkers`（`OrderWorkerID`・`OrderID`・`WorkerID`、監査列なし）へ変更。APIは `workerIds` 配列を使用し、未送信は維持、空配列は全解除。担当者の変更は計画計算へ反映しない。既存DBの構造変更・データ移行は自動実行しない。

> 最新の日時仕様：DBは日本時間の`datetime2(7)`、通常APIは日本時間（`+09:00`）で入出力。ボードは描画用に時差表記なしの日本時間を使用する。DBは再作成して使用する。過去のUTCに関する記録は変更当時の仕様。詳細はバックエンドの`docs/DATETIME_JST.md`を参照。
# 助っ人くん（TONOPS-SCH）システム概要

> 2026-11-19：製品の任意コード `M_Product.ProductCode`（NVARCHAR(100)、NULL可）、オーダーの作業者指定（2026-11-20に `T_OrderWorkers` へ変更）、割付の担当作業者 `T_PlanAssignments.WorkerID`（INT、NULL不可）を追加。製品コードとオーダーの作業者指定は画面・APIで保存できるが、作業者指定は計算未連携。割付のWorkerIDは仮データにだけ設定し、通常プログラムでの参照・設定は未実装のため、DB再作成後の自動計算・手動配置・計画コピーによる新規割付保存は必須値不足で失敗する。移行SQLは作成せず、DBは現在の作成SQL・仮データで再作成する。

> 2026-11-18：タスクの作業番号・集約指定・進捗率・属性を廃止。タスクはTaskIDで識別し、表示順はSequence、計算条件は製品工程を使用する。計画のコピー元はCopiedFromPlanIDへ保存する。以下の過去日付のカラム数は当時の記録。

> 現行DBの変更（2026-11-13）：23テーブル・255カラム。段取り替えの工程ID方式は[専用仕様](PRODUCT_PROCESS_SWITCHES.md)を参照。曜日制限を製品工程へ移し、旧属性定義・ルールを廃止。詳細は[DB再作成の手順](DB_SCHEMA_UPDATE_20261113.md)を参照。前回変更：オーダーの種別・計画の管理元・属性を廃止。設備は拠点の勤務を共有し、計算時間上限を廃止。開始終了列はStartAt・EndAt、担当設定はM_WorkerSkillMap。詳細は[変更一覧・作成手順](DB_SCHEMA_UPDATE_20261112.md)を参照。


2026-11-12：[タスク条件の組み立て](TASK_CONDITIONS.md)に対応。設備候補・前後関係の複製保存を廃止し、製品工程から利用時に計算する。

2026-11-11：[組織削除・週次カレンダー統合とDB作成手順](DB_SCHEMA_UPDATE_20261111.md)に対応。拠点ごとの曜日・時間帯を`M_Calendars`の複数行で管理し、例外は休日・設備停止として稼働枠から除外する。

2026-11-10：[DB構成変更と再作成手順](DB_SCHEMA_UPDATE_20261110.md)に対応。日時は共通の日本時間（Asia/Tokyo）で入力・表示する。

2026-11-09：製品・工程のDB構成を更新。製品→工程→実行候補の3階層とし、ルート階層・版・既定指定、製品のコード・単位・属性、工程の属性を廃止した。現行の正式なオーダー名・APIは `T_Orders`・`/orders`。

「助っ人くん」は、生産やプロジェクトの計画を作成するスケジューリングシステムです。
「どの作業を・どのリソース（設備・人・チーム・部屋など）で・いつ行うか」を、
稼働カレンダー・作業順序・段取り替え・制約ルールを守りながら自動で計画し、計画者が画面で調整・承認します。

旧システム ADK-SCH1（マーガリン・ショートニング・ホイップ専用）の考え方を一般化したもので、
段取り替えは前後の製品工程ID、工程の実行可能曜日は製品工程の専用列で保持します。

| 項目 | 内容 |
|---|---|
| フロントエンド | Angular 21 + DayPilot Lite（[TONOPS-SCH-frontend](https://github.com/tds-dev/TONOPS-SCH-frontend)） |
| バックエンド | Python / FastAPI（[TONOPS-SCH-backend](https://github.com/tds-dev/TONOPS-SCH-backend)） |
| 最適化エンジン | Google OR-Tools CP-SAT |
| データベース | SQL Server（DB 名 `TONOPS-SCH`） |
| 認証 | 未実装（今後 Firebase 認証を予定） |

---

## 目次

1. [システム構成](#1-システム構成)
2. [用語](#2-用語)
3. [業務の流れ](#3-業務の流れ)
4. [スケジューリングロジック](#4-スケジューリングロジック)
5. [計画のライフサイクル（承認・置換）](#5-計画のライフサイクル承認置換)
6. [データベーススキーマ](#6-データベーススキーマ)
7. [画面とテーブルの対応](#7-画面とテーブルの対応)
8. [API 一覧](#8-api-一覧)
9. [日時・タイムゾーンの扱い](#9-日時タイムゾーンの扱い)
10. [KPI と違反コード](#10-kpi-と違反コード)
11. [工程条件とボードの色分け](#11-工程条件とボードの色分け)
12. [他システムとの連携（予定）](#12-他システムとの連携予定)
13. [現在の制約・今後の予定](#13-現在の制約今後の予定)

---

## 1. システム構成

```mermaid
flowchart LR
  subgraph Browser["ブラウザ（計画者・現場）"]
    FE["助っ人くん（Angular）<br/>localhost:4200/sukettokun/"]
  end
  subgraph Backend["バックエンド（Python）"]
    API["FastAPI<br/>localhost:8000/api/v1"]
    W["ソルバーワーカー<br/>python -m app.worker"]
    ENG["エンジン<br/>OR-Tools CP-SAT"]
  end
  DB[("SQL Server<br/>TONOPS-SCH")]

  FE -- "REST (JSON)" --> API
  FE -- "SSE（計算の進捗）" --> API
  API -- "SQLAlchemy" --> DB
  API -- "計算依頼を登録<br/>T_SolverRunResult (QUEUED)" --> DB
  W -- "ポーリング・依頼の取得" --> DB
  W --> ENG
  ENG -- "割付・KPI・違反を保存" --> DB
```

* **API** は画面からのリクエストを処理します。計算（数十秒〜数分）は API の中では行わず、
  `T_SolverRunResult` に依頼（`QUEUED`）を登録してすぐに返します。
* **ソルバーワーカー** は `T_SolverRunResult` を数秒ごとに確認し、依頼を 1 件ずつ取り出して
  （条件付き UPDATE で `RUNNING` に変更 = 二重実行防止）計算します。進捗は `ProgressJSON` に書き込みます。
* **画面** は計算の進捗を Server-Sent Events（`GET /solver-runs/{id}/events`）で受け取り、完了したらボードを再読み込みします。
* ワーカーは複数起動できます（依頼の取得は排他制御済み）。キューは DB のテーブルなので、Redis などは不要です。

### バックエンドの層

```
routers（REST の入出力） → services（業務ロジック・トランザクション） → models（SQLAlchemy）
                                     ↓
                       engine/snapshot.py（DB → Problem）
                       engine/model_builder.py（Problem → CP-SAT → 解）
                       engine/evaluate.py（違反・KPI）   ← 純粋関数（DB 非依存）
                       engine/edit.py / compare.py（手動編集・比較）
```

エンジンの中心部（`problem` / `model_builder` / `evaluate` / `edit` / `compare` / `rules`）は DB に依存しないため、
データベースへの接続を伴わずに計算できます。

---

## 2. 用語

| 用語 | テーブル | 説明 |
|---|---|---|
| 拠点 | M_Locations | 工場・事業所。週間勤務と停止予定はLocationIDで直接関連付ける。左サイドバーのアプリ名の下で切り替え |
| カレンダー | M_Calendars / M_CalendarExceptions | 同じLocationIDの曜日・時間帯をまとめた週次勤務と、休日・設備停止の例外。日時は共通の日本時間で扱う |
| リソースグループ | M_ResourceGroups | 同種のリソースのまとまり（例: 配合、充填、包装） |
| リソース | M_Resources | 作業を行う設備・人員等。所属グループと拠点で管理する |
| 工程区分 | M_ProcessGroups | 日単位計算で同一作業者制約・1日台数上限の集計単位に使う工程のまとまり（例: 組立、電気調整、調整検査） |
| 製品 | M_Product | 製品・成果物。拠点・名称・品目コード・日上限除外フラグを持つ |
| 工程 | M_ProductProcesses / M_ProductProcessResources | 製品ごとの工程順・工程区分・待ち時間・日単位計画項目・実行候補・所要時間 |
| オーダー | T_Orders | 需要の単位。WBS番号（重複許可）・数量・納期・出荷日時・優先度・担当作業者指定を持つ |
| 作業 | T_Tasks | スケジュールの最小単位。オーダーの製品の工程から生成、または直接登録 |
| リソース候補 | M_ProductProcessResourcesから組み立て | 候補は設備・グループを保持。所要時間は工程の共通時間とオーダー数量から求める。タスク用の保存先は持たない |
| 依存関係 | M_ProductProcessesから組み立て | 製品内の隣接工程のFS関係と最小・最大待ち時間（分単位・日単位） |
| 計画 | T_Plans | スケジュールの 1 つの版。下書き → マスタ（承認） |
| 割付 | T_PlanAssignments | 計画内でタスクの日時と設備を決めたもの |
| 割付作業者 | T_PlanAssignmentWorkers | 1件の割付に参加する作業者を1人1行で保存 |
| 計算（ソルバー実行） | T_SolverRunResult | エンジンによる自動計画の 1 回分。作業キューも兼ねる |
| 段取り替え | M_ProductSwitchTimes | 同じ設備で前後する製品工程の組合せごとに必要な切替時間（分モード） |
| 工程の曜日制限 | M_ProductProcesses | 許可曜日・有効状態・適用開始終了日時 |
| 計算設定 | M_CalculationSettings | 時間単位（既定 `DAY` / `MINUTE`）・優先条件の重み・固定期間・既定設定 |
| ロック（固定） | PlanAssignment.IsLocked | 再計算で動かさない割付。手動で動かした割付は既定でロック |
| マスタ計画 | T_Plans.Status = MASTER | 承認済みで現場が使う計画。実績登録の元データ |

---

## 3. 業務の流れ

```mermaid
flowchart TD
  A["マスタ登録<br/>拠点・カレンダー・リソース・製品・工程・ルール"] --> B["オーダー登録<br/>製品・数量・納期・優先度"]
  B --> C["作業生成<br/>製品の工程 → 作業・候補・依存関係"]
  C --> D["計画作成（下書き）<br/>期間・プロファイル"]
  D --> E["計算実行<br/>CP-SAT による自動割付"]
  E --> F["計画ボードで調整<br/>ドラッグ・固定・配置・部分再計算"]
  F --> G["計画比較<br/>マスタ計画との KPI・差分"]
  G --> H["承認<br/>下書き → マスタ"]
  H --> I["実績登録<br/>予定を確認・印刷"]
  I -.->|"状況変化（追加受注・設備停止）"| D
```

1. **マスタ登録**: フロントエンドの「マスタ」からリソース、カレンダー、製品・工程、段取り替え、作業者、計算設定を管理する。作業者設定は保存・稼働表示までで、計算には未連携。拠点の登録はAPI / Swaggerを使用する。
2. **オーダー登録** → **作業生成**: オーダーの登録・製品変更時に、製品に属する工程をタスクとして保存します。候補・前後関係は利用時に現在の製品マスタから組み立てます。
   所要時間 = 製品工程（M_ProductProcesses）の `SetupMinutes` + `FixedMinutes` + 切り上げ（数量 × `ProcessingMinutes`）。準備・固定のNULLは計算時に0分とする。設備未登録でも工程の時間を登録できる。
3. **計画作成**: 計画期間（拠点の現地時刻）と計算設定を指定。日単位では参照出荷日範囲も任意で指定できます。出荷日が開始日から終了日までのオーダーを参照し、片方でも空欄なら日付で絞り込みません。現在のマスタ計画が「元計画（BasePlanID）」になります。
4. **計算実行**: ワーカーが CP-SAT で割付を計算し、KPI と違反（課題）を保存します。
5. **調整**: 計画ボードでドラッグ（移動・リサイズ）、固定・解除、割付を外す、未割付作業の配置。
   保存の前にサーバーで検証し、適用できない変更は元に戻します。手動で動かした作業は固定され、
   その後の **部分再計算** では動かさずに残りを組み直します。
6. **比較・承認**: マスタ計画と KPI・変更作業を比較し、承認するとマスタ計画になります。
7. **実績登録**　`/sukettokun/dispatch` で承認済みの1日分の予定を確認・印刷します。

---

## 4. スケジューリングロジック

### 4.1 入力の組み立て（`engine/snapshot.py`）

計算時に DB から次を読み込み、エンジン用の `Problem` を作ります。時刻はすべて **計画期間の開始からの整数分** に変換します。

| 入力 | 読み込み元 | 内容 |
|---|---|---|
| リソース | M_Resources（論理削除を除く） | 能力（Capacity）、稼働枠 |
| 稼働枠 | M_Calendars / M_CalendarExceptions | リソースのLocationIDから同じ拠点の全有効勤務行と停止予定を直接取得し、計画期間に展開。勤務未登録なら常時稼働。登録済み勤務の休日・停止時間は稼働なし |
| オーダー | T_Orders | 拠点が一致、未削除、`DONE`/`CANCELLED` 以外、着手可能日時が未指定または期間終了より前 |
| 作業 | T_Tasks | 上記オーダーの全タスク |
| 候補 | M_ProductProcessResources + M_ProductProcesses + T_Orders.Quantity | 工程共通の所要時間をその都度計算。グループ指定はグループ内の有効リソースに展開 |
| 依存関係 | M_ProductProcesses + T_Tasks.ProductProcessID | 同一オーダーの隣接工程をFSで結び、前工程の待ち時間を使う |
| 段取り替え | M_ProductSwitchTimes / M_ProductSwitchRules | 有効なもの。グループ指定ならそのグループのリソースに適用 |
| 工程の曜日制限 | M_ProductProcesses | 有効かつ計画開始日時が適用期間内の場合に参照 |
| 重み・固定期間 | M_CalculationSettings | `ObjectiveWeightsJSON`、`FrozenWindowHours`。探索時間の上限は設けない |
| 前回の位置 | T_PlanAssignments + T_PlanAssignmentWorkers | この計画の割付、なければ元計画（マスタ）の割付 |

**前回の位置の扱い**

* この計画（または元計画）で **ロックされた割付** → 位置を固定（ソルバーは動かさない）
* 元計画の割付のうち **確定期間（FrozenWindowHours）内に始まるもの** → 固定
* それ以外 → 初期解のヒント（解の探索を速くする。安定性の重みがあれば、ずらすほどペナルティ）
* 確定期間内には新しい作業を開始しません。

### 4.2 CP-SAT モデル（`engine/model_builder.py`）

| 要素 | モデル化 |
|---|---|
| 作業 | 開始・終了の整数変数と「割り付けるか」のフラグ。候補リソースごとに任意区間（Optional Interval）を作り、割り付ける場合は **ちょうど 1 つ** を選ぶ |
| 着手可能日時 | 開始 ≥ オーダーの ReleaseAt / 確定期間の終わり |
| リソースの重なり | 能力 1: `AddNoOverlap`（同時に 1 作業）。能力 > 1: `AddCumulative` |
| 稼働時間 | 非稼働時間を「固定のブロック区間」としてリソースに追加 → 作業は 1 つの稼働枠に収まる（休憩や夜間をまたいで分割はしない） |
| 依存関係 | 製品マスタからFS（前の終了→後の開始）を生成。最小・最大待ち時間を使用。後作業を割り付けるなら前作業も割り付ける |
| 段取り替え | リソースごとに `AddCircuit`（作業の並び順）。順序 i→j を選んだら「j の開始 ≥ i の終了 + 段取り時間」。禁止の組合せ（IsForbidden）は順序の候補から除外。1 リソースの候補が 80 件を超える場合は段取りを無視（ログに注記） |
| ロック | 開始・終了・リソースを固定。非稼働時間に置かれたロックもそのまま受け入れる |
| 工程の曜日制限 | 許可されない曜日をブロック区間として追加 |

段取り時間の照合（`M_ProductSwitchRules`）: 同じ工程IDどうしは0分（個別の明細があればその条件）。
異なる値は `(From, To)` → `(From, *)` → `(*, To)` → `(*, *)` の順に探し、なければマトリクスの `DefaultMinutes`。

### 4.3 目的関数（最小化）

| 項目 | 既定の重み | 内容 |
|---|---|---|
| `unscheduled` | 100000 | 割り付けられなかった作業 1 件あたり |
| `lateness` | 1000 | オーダーの納期遅れ（分）× 優先度の倍率。未割付作業は「期間の終わりに完了」とみなす（外す方が得にならないように） |
| `setup` | 10 | 段取り時間（分）の合計 |
| `makespan` | 1 | 最終作業の終了時刻（分） |
| `stability` | 0（部分再計算は 20） | 前回の位置からのずれ（分）。リソースの変更は 60 分のずれとみなす |

優先度の倍率: `Priority` 1（最優先）= 4.9 倍、50 = 3.0 倍、100 = 1.0 倍。

重みは計算設定の `ObjectiveWeightsJSON` で上書きできます（例: `{"lateness": 1000, "setup": 50}`）。

### 4.4 全体計算と部分再計算

| | 全体計算（FULL） | 部分再計算（REPAIR） |
|---|---|---|
| 用途 | 新しい計画を一から作る | 手動調整・追加受注の後、今の計画をなるべく保ったまま直す |
| ロック済み | 固定 | 固定 |
| その他の割付 | ヒントとして使うだけ | 安定性の重み 20（プロファイルで未指定の場合）→ 必要なものだけ動く |

### 4.5 計算の実行と結果（`engine/solve.py`、`app/worker.py`）

1. ワーカーが `QUEUED` の依頼を `RUNNING` にして取得
2. 時間単位に応じて計算入力を読み込み、日単位または分単位の探索を実行する。上限の既定値は60秒、評価値の許容差は5%。入力取得・モデル組立・保存は探索時間に含めない。
3. 解が見つかったときは `ProgressJSON` の解の数・目的値・下限・経過秒を更新し、計画ボードに表示する。
4. キャンセル（`POST /solver-runs/{id}/cancel`）は数秒ごとに確認し、それまでの最良解で終了
5. `OPTIMAL`（最適または許容差内）と `FEASIBLE`（実行可能解）は、その時点の最良解で割付と評価結果を更新する。解が得られない場合や割付0件の解の場合、既存割付を保持する。
6. `ProgressJSON` と結果ログに、時間上限・許容差・件数・段階別所要時間を記録する。時間内に解が得られなかった場合も計算結果ログを出力し、その後の手動保存では計画全体の補完結果を記録する。

### 4.6 検証と手動編集（`engine/evaluate.py`、`engine/edit.py`）

* **検証**: 割付の結果を独立したロジックで再確認し、違反を `T_PlanViolations` に保存します（[違反コード](#10-kpi-と違反コード)）。
  計算結果だけでなく、手動編集やロックによる問題も「課題」として表示されます。
* **手動編集**（ボードのドラッグなど）:
  1. 画面が `POST /plans/{id}/assignments/validate` で変更を検証（保存しない）
  2. 適用できない変更（候補にないリソース、期間外など）→ 画面で元に戻す
  3. **新たに** 必須制約の違反が出る → 確認ダイアログ → 「保存する」で `force: true`
  4. `PATCH /plans/{id}/assignments` で保存。変更したリソースの段取りを計算し直し、KPI と違反を更新
  5. 移動した作業は既定でロック（`lockMoved`）、`Source = MANUAL`
* **楽観的排他制御**: 計画と割付は `RowVer`（整数）を持ち、画面が読んだ版と DB が違えば 409（他の人が更新済み）。

---

## 5. 計画のライフサイクル（承認・置換）

```mermaid
stateDiagram-v2
  [*] --> DRAFT: 作成 / コピー
  DRAFT --> DRAFT: 計算・編集
  DRAFT --> MASTER: 承認
  DRAFT --> DISCARDED: 破棄
  MASTER --> SUPERSEDED: 後から始まる計画が承認された
  MASTER --> DISCARDED: 同時刻以前から始まる計画が承認された
```

| 状態 | 表示 | 説明 |
|---|---|---|
| DRAFT | 下書き | 計算・編集できる唯一の状態 |
| MASTER | マスタ | 承認済み。現場（実績登録）が使う |
| SUPERSEDED | 置換済 | 新しいマスタに途中から置き換えられた。`SupersededAt` より前の割付は引き続き有効 |
| DISCARDED | 破棄 | 使わない計画 |
| ARCHIVED | 保管 | 予約（未使用） |

**承認の処理**（`services/plan_lifecycle.py`）

* 条件: DRAFT、計算中でない、割付が 1 件以上、未割付以外の必須違反がない（ある場合は `force: true` が必要）。
* 拠点の行をロック（SQL Server では UPDLOCK）して、同じ拠点の承認を直列化します。
* 期間が重なる既存の MASTER:
  * 新しい計画より **前に始まる** → `SUPERSEDED`、`SupersededAt` = 新計画の開始
  * 新しい計画と **同時刻以降に始まる** → `DISCARDED`
* 割付のあるオーダーは `OPEN` → `PLANNED`。

**「現在のマスタ計画」の割付**（実績登録・ダッシュボード）= MASTER の割付 ＋ SUPERSEDED 計画のうち `SupersededAt` より前に始まる割付。
同じ作業が両方にあれば MASTER を優先します。これにより、計画を日々ローリングで更新しても、過去分の実績登録は残ります。

**計画番号**: `P-YYYYMMDD-NN`（期間開始日（現地）＋拠点内の連番）。

---

## 6. データベーススキーマ

### 6.1 共通の規約

* `M_`（マスタ）/ `T_`（トランザクション）、列名は PascalCase、主キーは `<Entity>ID`（IDENTITY）。
* 監査列（全テーブル共通、`T_PlanKpis` を除く）: `CreatedAt`（日本時間）、`CreatedBy`、`UpdatedAt`、`UpdatedBy`。
* 論理削除: `DeleteFlag`（BIT）を持つテーブルは DELETE API で論理削除。一覧は既定で削除済みを除外。
* 型（SQL Server）: 文字列 `NVARCHAR(n)`、長文 `NVARCHAR(MAX)`、日時 `DATETIME2(7)`（naive 日本時間）、JSON 列は `NVARCHAR(MAX)`。
* 制約名: `PK_<表>`、`FK_<表>_<列>_<参照表>`、`UQ_<表>_<列>…`、`CK_<表>_<名前>`、`IX_<表>_<列>…`。
* 区分値は CHECK 制約で制限（下表の「値」）。
* 初期設定は `python -m DataBase.setup_database` でDB・テーブルを作成し、SQL Serverでは `DataBase/query/seed_demo_sqlserver.sql` の全仮データ（パン工場・センシング）を登録する。テーブルはモデルから作成し、SQL内のUSE・GOを除いて接続設定のDBへ実行する。拠点が登録済みの場合は仮データ登録をスキップする。SQLite接続は従来のPythonデモ登録を使用する。

### 6.2 ER 図

```mermaid
erDiagram
  M_Locations ||--o{ M_Calendars : "曜日・時間帯"
  M_Locations ||--o{ M_CalendarExceptions : "休日・停止"
  M_Locations ||--o{ M_ResourceGroups : ""
  M_Locations ||--o{ M_Resources : ""
  M_ResourceGroups ||--o{ M_Resources : ""
    M_Locations ||--o{ M_Product : ""
  M_Product ||--o{ M_ProductProcesses : ""
  M_ProductProcesses ||--o{ M_ProductProcessResources : ""
  M_Product ||--o{ M_ProductProcessGroupResources : "日単位の候補"
  M_ProcessGroups ||--o{ M_ProductProcessGroupResources : ""
  M_Locations ||--o{ M_ProductSwitchTimes : ""
  M_ProductSwitchTimes ||--o{ M_ProductSwitchRules : ""
  M_Locations ||--o{ M_CalculationSettings : ""
  M_Locations ||--o{ T_Orders : ""
  M_Product ||--o{ T_Orders : ""
  T_Orders ||--o{ T_Tasks : ""
  M_ProductProcesses ||--o{ T_Tasks : "生成元"
  M_Locations ||--o{ T_Plans : ""
  M_CalculationSettings ||--o{ T_Plans : ""
  T_Plans ||--o{ T_PlanAssignments : ""
  T_Tasks ||--o{ T_PlanAssignments : ""
  M_Resources |o--o{ T_PlanAssignments : ""
  T_PlanAssignments ||--o{ T_PlanAssignmentWorkers : "担当者"
  M_Workers ||--o{ T_PlanAssignmentWorkers : ""
  T_Plans ||--o{ T_SolverRunResult : ""
  T_Plans ||--o{ T_PlanKpis : ""
  T_Plans ||--o{ T_PlanViolations : ""
  T_Tasks ||--o{ T_WorkActuals : ""
```

### 6.3 マスタテーブル（M_）

#### M_Locations（拠点）
| 列 | 型 | 説明 |
|---|---|---|
| LocationID | INT PK | |
| LocationName | NVARCHAR(100) | 拠点の表示名。識別にはLocationIDを使う |
| DeleteFlag | BIT | |

#### M_Calendars（拠点ごとの週次勤務）

1行は1曜日・1時間帯。同じLocationIDの有効な勤務行をまとめて、拠点の1つの週次カレンダーとして使う。月曜午前・月曜午後などは別の行で登録する。

| 列 | 型 | 説明 |
|---|---|---|
| CalendarID | INT PK | 曜日・時間帯1件のID。自動採番 |
| LocationID | INT FK | 所属拠点。1拠点に複数の勤務行を登録 |
| DayOfWeek | SMALLINT | 0 = 日 … 6 = 土 |
| StartTime / EndTime | TIME | 日本時間の同日内の勤務時刻。EndTime > StartTimeとし、日をまたぐ勤務は登録不可 |
| WorkName | NVARCHAR(50) NULL | 例: 午前、午後 |
| DeleteFlag | BIT | 削除済みの勤務行を計算から除外 |

履歴は共通のCreatedAt・CreatedBy・UpdatedAt・UpdatedByを使う。親からの継承と曜日勤務の適用期間は持たない。勤務・停止予定はLocationIDで直接関連付けるため、勤務行を削除しても拠点や停止予定の参照先・監査情報は変更しない。停止予定が残る場合は最後の勤務行を削除できない。

#### M_CalendarExceptions（休日・設備停止）
| 列 | 型 | 説明 |
|---|---|---|
| ExceptionID | INT PK | |
| LocationID | INT FK NOT NULL | 拠点を直接参照。停止予定はその拠点の勤務全体に適用 |
| StartAt / EndAt | DATETIME2(7)（日本時間） | 休日・停止の開始終了日時。EndAt > StartAt。曜日勤務のTIME型とは区別 |
| Reason | NVARCHAR(100) NULL | 休日・設備停止の説明 |

すべて稼働枠から除外する例外として扱う。残業・休日出勤による稼働枠の追加は行わない。

#### M_ResourceGroups（リソースグループ）
| 列 | 型 | 説明 |
|---|---|---|
| ResourceGroupID | INT PK | |
| LocationID | INT FK | |
| GroupName | NVARCHAR(100) | グループの表示名。識別にはResourceGroupIDを使う |
| SortOrder | INT | 表示順 |
| DeleteFlag | BIT | |

#### M_Resources（リソース）
| 列 | 型 | 説明 |
|---|---|---|
| ResourceID | INT PK | |
| LocationID | INT FK | |
| ResourceGroupID | INT FK NULL | |
| ResourceName | NVARCHAR(100) | 設備・人員の表示名。識別にはResourceIDを使う |
| Capacity | DECIMAL(9,2) | 同時に処理できる作業数（1 = 重なり禁止） |
| DailyCapacityHours | DECIMAL(5,2) NULL | 予約（未使用） |
| SortOrder | INT | ボードの表示順 |
| DeleteFlag | BIT | |

#### M_ProductSwitchTimes（段取り替えマトリクス）
| 列 | 型 | 説明 |
|---|---|---|
| ProductSwitchTimeID | INT PK | |
| LocationID | INT FK | |
| ProductSwitchTimeName | NVARCHAR(100) | |
| ResourceID | INT FK NULL | 単体の対象リソース。ResourceGroupIDとの同時指定は禁止 |
| ResourceGroupID | INT FK NULL | 対象グループ。ResourceIDと両方NULLの場合は拠点の全リソース |
| DefaultMinutes | INT | 明細にない組合せの段取り時間 |
| IsActive | BIT | |

#### M_ProductSwitchRules（段取り替え明細）
| 列 | 型 | 説明 |
|---|---|---|
| ProductSwitchRuleID | INT PK | |
| ProductSwitchTimeID | INT FK（CASCADE） | |
| FromProductProcessID / ToProductProcessID | INT FK NULL | 前後の製品工程ID。NULLは任意の工程。設定内で組合せが一意 |
| SetupMinutes | INT | 段取り時間（分） |
| IsForbidden | BIT | 1 = この順序は禁止 |
| Cost | DECIMAL NULL | 予約 |

#### M_CalculationSettings（計算設定）
| 列 | 型 | 説明 |
|---|---|---|
| CalculationSettingID | INT PK | |
| LocationID | INT FK | |
| CalculationSettingName | NVARCHAR(100) | 例: 納期優先、段取り最小 |
| TimeUnit | NVARCHAR(10) | `MINUTE` は分単位、`DAY` は拠点の稼働日を使った日単位で計算する |
| ObjectiveWeightsJSON | NVARCHAR(MAX) | 目的関数の重み（[4.3](#43-目的関数最小化)） |
| FrozenWindowHours | INT | 確定期間（時間）。計画開始からこの時間内は元計画を固定し、新しい作業を始めない |
| IsDefault | BIT | 計画作成時にプロファイル未指定なら使う |

#### M_Product（製品）
| 列 | 型 | 説明 |
|---|---|---|
| ProductID | INT PK | 製品を識別する自動採番の番号 |
| LocationID | INT FK | 所属拠点 |
| ProductName | NVARCHAR(100) | 同じ拠点内で一意。削除済みも含む |
| ProductCode | NVARCHAR(100) NULL | 任意の品目（製品）コード。空欄はNULL。コードの一意制約は設けない |
| DeleteFlag | BIT | 論理削除。単位・属性の列は持たない |

#### M_ProductProcesses（製品の工程）
| 列 | 型 | 説明 |
|---|---|---|
| ProductProcessID | INT PK | 工程を識別する自動採番の番号 |
| ProductID | INT FK（CASCADE） | M_Product.ProductID。製品に直接紐づく |
| SequenceNumber | INT | 工程番号（1からの連番）。同じ製品内で一意。計算上の前後関係に使用 |
| ProcessName | NVARCHAR(100) | 例: こねる、焼く、包装する |
| DefaultWorkerCount | INT | デフォルト担当者数。1以上、既定1。タスク作成時にコピー |
| SetupMinutes | INT NULL | 工程共通の準備時間（所要時間に含む）。未設定はNULL、計算時は0分 |
| FixedMinutes | INT NULL | 工程共通の数量によらない固定時間。未設定はNULL、計算時は0分 |
| ProcessingMinutes | DECIMAL(12,4) | 工程共通の数量1当たりの時間（分） |
| MinLagAfterMin | INT | 次工程までの最小待ち時間（分）。例: 発酵60分 |
| MaxLagAfterMin | INT NULL | 次工程までの最大待ち時間（分）。NULLは上限なし |
| StandardOffsetDaysBefore | INT NULL | 出荷前の作業開始日目安。0以上の稼働日数。両方NULLなら目安のない出荷前工程 |
| StandardOffsetDaysAfter | INT NULL | 出荷後の作業開始日目安。1以上の稼働日数。出荷前との同時指定不可。出荷翌稼働日から配置でき、出荷遅延判定の対象外 |
| AllowedWeekdaysJSON | NVARCHAR(MAX) | 日曜0～土曜6。初期値は全曜日許可 |
| WeekdayRestrictionEnabled | BIT | 曜日制限だけの有効状態。初期値1 |
| WeekdayRestrictionStartAt / WeekdayRestrictionEndAt | DATETIME2(7) NULL | 計画開始日時で判定する日本時間の適用期間。NULL側は無制限 |

製品ごとに一つの工程列を持つ。工程番号は1からの連番で、既存番号への変更は交換、新規登録は挿入、削除後は番号を詰める。工程ルート・版・既定指定・工程属性の列は持たない。

#### M_ProductProcessResources（工程の実行候補）
| 列 | 型 | 説明 |
|---|---|---|
| ProductProcessResourceID | INT PK | 実行候補を識別する自動採番の番号 |
| ProductProcessID | INT FK（CASCADE） | M_ProductProcesses.ProductProcessID |
| ResourceID / ResourceGroupID | INT FK NULL | どちらか一方を指定（CHECK制約） |

作業時間3項目はM_ProductProcessesへ登録する。実行候補は設備・グループの指定だけを持つ。
工程の時間保存とオーダー詳細での表示は設備未登録でも利用できる。リソースなし工程の自動日程計算は今回の変更に含めない。

#### M_ProductProcessGroupResources（日単位の製品×工程区分の実行候補）

`ProductProcessGroupResourceID`（PK）、`ProductID`（FK）、`ProcessGroupID`（FK）、`ResourceID` / `ResourceGroupID`（いずれか一方）、監査4列を保持する。製品・区分・候補の組合せを一意とし、所属する工程で共有する。未登録区分は設備不要。詳細は[専用仕様](PROCESS_GROUP_RESOURCES.md)を参照。

### 6.4 トランザクションテーブル（T_）

#### T_Orders（オーダー）
| 列 | 型 | 説明 |
|---|---|---|
| OrderID | INT PK | |
| LocationID | INT FK | |
| WBSNumber | NVARCHAR(30) | 拠点内で一意（受注番号・プロジェクト番号） |
| OrderName | NVARCHAR(200) | |
| ProductID | INT FK NULL | 製品。タスク生成時は指定が必要で、この製品の工程番号順に展開する |
| WorkerID | INT FK NULL | 作業者指定。M_Workersを参照し、新規指定は同じ拠点の有効な作業者に限定。未指定はNULL。計算への反映は未実装 |
| Quantity | DECIMAL(18,3) NULL | 数量 |
| CustomerName | NVARCHAR(100) | |
| ReleaseAt | DATETIME2(7) NULL | 着手可能日時（日本時間） |
| DeadLine | DATETIME2(7) NULL | 納期（日本時間） |
| ShippingDate | DATETIME2(7) NOT NULL | 出荷日時（日本時間）。日単位計算の作業日目安と出荷期限の基準 |
| Priority | INT | 1 = 最優先 … 100（既定 50） |
| Status | NVARCHAR(20) | 値: `OPEN`（未計画）`PLANNED`（計画済）`IN_PROGRESS` `DONE` `CANCELLED` |
| Remarks | NVARCHAR(500) | |
| DeleteFlag | BIT | |

#### T_Tasks（作業）
| 列 | 型 | 説明 |
|---|---|---|
| TaskID | INT PK | |
| OrderID | INT FK | |
| ProductProcessID | INT FK NULL | 生成元の工程。NULL は工程に属さず計画ボードで手動配置するタスク |
| RequiredWorkerRoleID | INT FK NULL | 作成時に工程のデフォルト役割をコピー。変更・解除はこの列のみを更新。手動タスクは登録時に指定可能 |
| RequiredWorkerCount | INT | 必要担当者数。1以上。オーダー画面で個別に変更可能 |
| TaskName | NVARCHAR(200) | |
| Sequence | INT | 表示順 |

設備候補・前後関係の専用テーブルは廃止した。詳細は[タスク条件の組み立て](TASK_CONDITIONS.md)を参照。

#### T_Plans（計画）
| 列 | 型 | 説明 |
|---|---|---|
| PlanID | INT PK | |
| LocationID | INT FK | |
| PlanName | NVARCHAR(100) | |
| Status | NVARCHAR(20) | 値: `DRAFT` `MASTER` `SUPERSEDED` `DISCARDED` `ARCHIVED` |
| StartAt / EndAt | DATETIME2(7)（日本時間） | 計画期間 |
| OrderReferenceStartDate / OrderReferenceEndDate | DATE NULL | 日単位計画で参照するオーダーの出荷基準日。両端を含み、片方でもNULLの場合は絞り込まない。新規作成時に指定し、コピー時に引き継ぐ |
| CalculationSettingID | INT FK | |
| BasePlanID | INT FK NULL | 計算の基準計画。新規作成時は指定計画またはマスタを選び、コピー時は元の値を引き継ぐ |
| CopiedFromPlanID | INT FK NULL | 直接コピーした元の計画ID。通常の新規作成ではNULL。コピーを繰り返した場合も直前のコピー元を記録する |
| SupersededAt | DATETIME2(7) NULL | 置換された時刻（この時刻より前の割付は有効） |
| ApprovedAt / ApprovedBy | | 承認日時・承認者 |
| Remarks | NVARCHAR(500) | |
| RowVer | INT | 楽観的排他制御 |

#### T_PlanAssignments（計画割付）
| 列 | 型 | 説明 |
|---|---|---|
| AssignmentID | BIGINT PK | ボードのイベント ID |
| PlanID | INT FK（CASCADE） | (PlanID, TaskID) 一意 |
| TaskID | INT FK | |
| ResourceID | INT FK NULL | 日単位で設備不要の場合はNULL |
| StartAt / EndAt | DATETIME2(7)（日本時間） | 作業本体の開始・終了（EndAt > StartAt） |
| SetupMinutes | INT | 段取り替え時間。StartAt の **直前** に置く（ボードでは斜線のブロック） |
| IsLocked | BIT | 固定（再計算で日時・設備・担当者全員を維持） |
| Source | NVARCHAR(10) | 値: `SOLVER` `MANUAL` `IMPORT` |

索引: `IX_T_PlanAssignments_PlanID_ResourceID_StartAt`

#### T_PlanAssignmentWorkers（計画割付作業者）
| 列 | 型 | 説明 |
|---|---|---|
| PlanAssignmentWorkerID | BIGINT PK | 担当者行の自動採番ID |
| AssignmentID | BIGINT FK（CASCADE） | T_PlanAssignmentsの割付ID。割付削除時に紐付けも削除 |
| WorkerID | INT FK | M_Workersの作業者ID。同じ割付内で重複不可 |

日単位は1人以上で割付可能。必要人数を満たさない場合はSOFT違反として記録する。詳細は[日単位計画モード仕様](DAY_BUCKET_MODE_20261124.md)を参照。

#### T_SolverRunResult（ソルバー実行 = 作業キュー）
| 列 | 型 | 説明 |
|---|---|---|
| RunID | INT PK | |
| PlanID | INT FK | |
| Status | NVARCHAR(20) | 値: `QUEUED`（待機中）`RUNNING`（計算中）`SUCCEEDED` `FAILED` `CANCELLED` |
| Scope | NVARCHAR(20) | 値: `FULL` `REPAIR` |
| RequestedBy / RequestedAt | | 依頼者・依頼日時 |
| StartAt / EndAt | DATETIME2(7) NULL | |
| SolverStatus | NVARCHAR(20) | `OPTIMAL` `FEASIBLE` `INFEASIBLE` `UNKNOWN` など |
| ObjectiveValue / BestBound | FLOAT | 目的値と下限 |
| TaskCount | INT | 対象作業数 |
| ProgressJSON | NVARCHAR(MAX) | `{solutions, objective, bound, wallTime, notes}` |
| ErrorMessage | NVARCHAR(MAX) | |

索引: `IX_T_SolverRunResult_Status_RequestedAt`（ワーカーの取得用）

#### T_PlanKpis（計画 KPI）
| 列 | 型 | 説明 |
|---|---|---|
| PlanID | INT PK/FK（CASCADE） | |
| KpiKey | NVARCHAR(50) PK | [KPI 一覧](#10-kpi-と違反コード) |
| KpiValue | DECIMAL(18,4) | |

#### T_PlanViolations（制約違反 = ボードの「課題」）
| 列 | 型 | 説明 |
|---|---|---|
| ViolationID | BIGINT PK | |
| PlanID | INT FK（CASCADE） | |
| TaskID | INT FK NULL | |
| Severity | NVARCHAR(10) | 値: `HARD`（必須）`SOFT`（推奨）`INFO` |
| Penalty | DECIMAL NULL | 遅れ分など |
| Message | NVARCHAR(500) | 日本語のメッセージ |

#### T_WorkActuals（実績） ※テーブルのみ。画面・API は今後
| 列 | 型 | 説明 |
|---|---|---|
| WorkActualID | BIGINT PK | |
| TaskID | INT FK | |
| ResourceID | INT FK NULL | |
| StartAt / EndAt | DATETIME2(7) NULL | |
| Quantity | DECIMAL NULL | |
| Status | NVARCHAR(20) NULL | NULL＝作業中、DONE＝完了、SUSPENDED＝中断。EndAtとStatusは両方NULLか、両方設定 |
| Remarks | NVARCHAR(500) | |

---

## 7. 画面とテーブルの対応

R = 参照、W = 更新。ボード・ダッシュボードの「計算の入力」はエンジンと同じ読み込み（[4.1](#41-入力の組み立てenginesnapshotpy)）です。

| 画面（URL） | 主な API | 参照（R） | 更新（W） |
|---|---|---|---|
| 画面ヘッダーの拠点選択 | `GET /locations` | M_Locations | — |
| ダッシュボード（`/sukettokun/`） | `GET /plans?status=MASTER,DRAFT`、`GET /plans/{id}/kpis`、`GET /plans/{id}/board`、`GET /orders` | T_Plans, T_PlanKpis, T_Orders, T_PlanAssignments, M_Resources, M_ResourceGroups, カレンダー（負荷率の分母） | — |
| 計画一覧・比較（`/sukettokun/plans`） | `GET /plans`、`GET /calculation-settings`、`POST /plans`、`POST /plans/{id}/copy`、`POST /plans/{id}/discard` | T_Plans, M_CalculationSettings, M_Locations | T_Plans（作成・破棄）。コピー時は T_PlanAssignments, T_PlanAssignmentWorkers / T_PlanKpis / T_PlanViolations も複製 |
| 計画ボード（`/sukettokun/plans/{id}/board`） | `GET /plans/{id}/board`、`POST …/solve`、`GET /solver-runs/{id}/events`、`POST …/assignments/validate`、`PATCH …/assignments`、`POST …/approve`、`POST …/copy` | T_Plans, T_PlanAssignments, T_PlanAssignmentWorkers, T_Tasks, M_ProductProcesses, M_ProductProcessResources, T_Orders, M_Product, M_Resources, M_ResourceGroups, M_Calendars・M_CalendarExceptions, M_ProductSwitchTimes・M_ProductSwitchRules, M_CalculationSettings, T_PlanKpis, T_PlanViolations, T_SolverRunResult | T_SolverRunResult（計算依頼）、T_PlanAssignments, T_PlanAssignmentWorkers・T_PlanKpis・T_PlanViolations（計算結果・手動編集）、T_Plans（承認・置換）、T_Orders.Status（承認時 OPEN→PLANNED） |
| 計画比較（`/sukettokun/plans/compare?a=&b=`） | `GET /plans/compare`、`POST …/approve`、`POST …/discard` | T_Plans, T_PlanKpis, T_PlanAssignments, T_PlanAssignmentWorkers, T_Tasks, T_Orders, M_Resources | T_Plans（承認・破棄） |
| オーダー（`/sukettokun/orders`） | `GET /orders`、`GET /products`、`GET /resources`、`GET /resource-groups`、`GET /orders/{id}/tasks`、`GET /orders/{id}/dependencies`、`POST /orders/{id}/generate-tasks`、`POST /tasks`、`PATCH /tasks/{id}`、`DELETE /tasks/{id}`、`GET /worker-roles` | T_Orders, M_Product, T_Tasks, M_Resources, M_ResourceGroups, M_ProductProcesses, M_ProductProcessResources（作業条件の組み立て） | T_Tasks（工程からの生成・手動追加・編集・削除・役割変更・人数変更）、T_PlanViolations・T_PlanKpis（手動タスク削除・必要人数変更時の下書きのみ） |
| 実績登録（`/sukettokun/dispatch`） | `GET /dispatch?locationId=&date=&resourceGroupId=`、`GET /resource-groups` | T_Plans（MASTER / SUPERSEDED）, T_PlanAssignments, T_Tasks, T_Orders, M_Product, M_Resources, M_ResourceGroups | なし（参照のみ） |
| リソース（`/sukettokun/resources`） | `/resources`、`/resource-groups` の CRUD、`GET /calendars` | M_Resources, M_ResourceGroups, M_Calendars。削除前に工程設備候補・既存割付などを確認 | M_Resources, M_ResourceGroups |
| 作業者（`/sukettokun/workers`） | `/workers`、`/worker-calendars`、`/worker-calendar-exceptions`、`/worker-skill-maps`、`GET /workers/{id}/working-time` | M_Workers, M_Locations, M_Product, M_ProductProcesses, M_WorkerCalendars, M_WorkerCalendarExceptions, M_WorkerSkillMap | 本人情報・通常勤務・例外休日・担当可否と日上限を保存 |
| カレンダー（`/sukettokun/calendars`） | `/calendars`、`/calendar-exceptions` の CRUD、`GET /locations/{id}/working-time` | M_Calendars, M_CalendarExceptions, M_Locations | M_Calendars, M_CalendarExceptions。拠点の参照更新は行わない |
| 製品・工程（`/sukettokun/products`） | `/products`、`/product-processes`、`/product-process-resources` の CRUD | M_Product, M_ProductProcesses, M_ProductProcessResources, M_Resources, M_ResourceGroups。削除前にオーダー・作業などを確認 | M_Product, M_ProductProcesses, M_ProductProcessResources |
| 段取り替え（`/sukettokun/rules`） | `/product-switch-times`、`/product-switch-rules` の CRUD | M_ProductSwitchTimes, M_ProductSwitchRules, M_ResourceGroups | M_ProductSwitchTimes, M_ProductSwitchRules |

**画面で使っていないテーブル**: T_WorkActuals（今後）。

### 設備と作業者の違い

| 対象 | 保存・表示できる情報 | 現在の計算への反映 |
|---|---|---|
| 設備（M_Resources） | 設備名・グループ・同時作業数・日別能力時間。稼働時間は拠点共通 | 工程の実行候補・同時作業数・拠点の稼働時間を使用。日別能力時間は未反映 |
| 作業者（M_Workers） | 本人情報・本人の勤務と休日・工程別担当可否・日別生産上限 | 保存と週表示まで。作業者選択・人員確保・勤務・休日・スキル・日上限は未連携 |

作業者を登録しても、計画に担当者が割り付いたり、担当可能な人がいることを保証したりする動作にはならない。作業者画面の計算未連携の注記は維持する。

---

## 8. API 一覧

* ベース URL: `http://localhost:8000/api/v1`（Swagger: `/docs`、死活監視: `GET /health`）
* JSON は camelCase。ヘッダー `X-User-Email` があれば操作者として記録（なければ `system`）。
* エラー: `404`（存在しない）、`409`（状態が不正・他の人が更新済み・一意制約違反）、`422`（入力・検証エラー）。
  `detail` は文字列、または `{message, errors, violations}`。

### 8.1 マスタ・汎用 CRUD

次のリソースは共通の CRUD を持ちます（`GET` 一覧 / `GET /{id}` / `POST` / `PATCH /{id}` / `DELETE /{id}`）。
一覧は **列名（camelCase）のクエリパラメータで等価絞り込み** できます（例: `GET /resources?locationId=1&resourceGroupId=2`）。
`DeleteFlag` のあるテーブルは DELETE で論理削除、一覧は既定で削除済みを除外（`includeDeleted=true` で含む）。

| パス | テーブル | 並び順 |
|---|---|---|
| `/locations` | M_Locations | ID |
| `/calendars` | M_Calendars | DayOfWeek |
| `/calendar-exceptions` | M_CalendarExceptions | StartTime |
| `/resource-groups` | M_ResourceGroups | SortOrder |
| `/resources` | M_Resources | SortOrder |
| `/workers` | M_Workers | WorkerID |
| `/worker-calendars` | M_WorkerCalendars | DayOfWeek |
| `/worker-calendar-exceptions` | M_WorkerCalendarExceptions | StartAt |
| `/worker-skill-maps` | M_WorkerSkillMap | ProductProcessID。削除は不可、担当可能を無効へ変更 |
| `/product-switch-times` | M_ProductSwitchTimes | ID |
| `/product-switch-rules` | M_ProductSwitchRules | ID |
| `/calculation-settings` | M_CalculationSettings | ID |
| `/products` | M_Product | ID |
| `/product-processes` | M_ProductProcesses | SequenceNumber |
| `/product-process-resources` | M_ProductProcessResources | ID |
| `/orders` | T_Orders | DeadLine |
| `/tasks` | T_Tasks | Sequence |

`GET /calendar-exceptions?locationId=1`では、その拠点に直接紐づく停止予定を取得する。`GET /locations/{id}/working-time?from=...&to=...`は、指定拠点の全有効勤務・停止予定から日本時間の稼働区間を返す。勤務行が未登録の場合だけ常時稼働とし、勤務がある拠点の休日は稼働なしとする。

### 8.2 オーダー・作業

| メソッド | パス | 説明 |
|---|---|---|
| POST | `/orders/{orderId}/generate-tasks` | 工程付きタスクが0件の場合のみ、製品の工程から作成する。手動タスクは保持し、工程付きタスクが既にある場合は409を返す |
| GET | `/orders/{jobId}/tasks` | 作業一覧（現在の製品マスタと数量から求めた `options` と、計画・実績の参照による削除制限の理由 `deleteBlockReason` 付き） |
| PATCH | `/tasks/{id}` | 手動タスクの名前・表示順・役割（日単位のみ）を部分更新する。工程付きは役割の変更のみ。既存の割付は移動しない |
| DELETE | `/tasks/{id}` | 手動タスクのみ削除する。割付・実績・下書き以外の計画の課題がある場合と拠点の計算中は409を返す。下書きの対象課題・未割付件数と表示順も更新する |
| GET | `/orders/{jobId}/dependencies` | 現在の製品工程順と待ち時間から求めたFS関係 |

### 8.3 計画・計算

| メソッド | パス | 説明 |
|---|---|---|
| GET | `/plans?locationId=&status=DRAFT,MASTER` | 計画一覧・比較（期間開始の新しい順） |
| POST | `/plans` | 計画作成。`{locationId, horizonStart, horizonEnd, planName, calculationSettingId?, basePlanId?, useMasterAsBase?, remarks?}`。計画名は必須・100文字以内・同じ拠点内で重複不可。前後の空白は除去。オフセットなしの日時はアプリ共通の日本時間（Asia/Tokyo） |
| GET | `/plans/{planId}` | 計画 |
| POST | `/plans/{planId}/solve` | 計算依頼。`{scope: "FULL"|"REPAIR", wait?}` → 202 と実行情報。`wait: true` はリクエスト内で同期計算 |
| GET | `/plans/{planId}/solver-runs` | 計算履歴（新しい順） |
| GET | `/solver-runs/{runId}` | 計算の状態 |
| GET | `/solver-runs/{runId}/events` | 進捗の Server-Sent Events（状態が変わるたびに送信、終了で切断） |
| POST | `/solver-runs/{runId}/cancel` | キャンセル（実行中は数秒以内に停止し、それまでの最良解を保存） |
| GET | `/plans/{planId}/assignments` | 割付一覧（日本時間） |
| GET | `/plans/{planId}/kpis` | KPI（`{key: value}`） |
| GET | `/plans/{planId}/violations` | 違反一覧 |
| POST | `/plans/{planId}/approve` | 承認 `{force: false}` |
| POST | `/plans/{planId}/discard` | 破棄 |
| POST | `/plans/{planId}/copy` | 複製 `{planName?}` → 新しい下書き。名前省略時は「元の名前（コピー）」「元の名前（コピー2）」のように重複しない名前を生成。名前指定時の重複は409 |

画面・確認ダイアログ・通知では計画番号ではなく、保存された計画名を表示する。計画名の重複判定は下書き・マスタ・破棄済みなど全状態を対象とし、別拠点の同名は許可する。

同じ拠点で計画名を重複させない制約は、モデル定義と新規作成SQLに含まれる。DB構成を変更した場合は、DBを削除してから現在の定義で再作成する。

### 8.4 計画ボード・編集・比較・実績登録（拠点の現地時刻）

| メソッド | パス | 説明 |
|---|---|---|
| GET | `/plans/{planId}/board?from=&to=&resourceGroupId=` | DayPilot 用のデータ: `plan`, `resources`, `groups`, `events`（割付）, `setups`（段取りブロック）, `nonWorking`（非稼働時間）, `unscheduled`（未割付作業）, `issues`（違反）, `kpis`。色分けは製品ID、製品未指定時はオーダー番号 |
| POST | `/plans/{planId}/assignments/validate` | 変更の検証（保存しない）→ `{ok, errors, hard, soft, kpis, changedTaskIds}` |
| PATCH | `/plans/{planId}/assignments` | 変更の保存。`{changes: [...], lockMoved: true, force: false}`。エラー・新たな必須違反は 422、`rowVer` 不一致は 409 |
| GET | `/plans/compare?a=&b=` | 計画 A（基準）と B の KPI 差分（`better`: B が良いか）と変更作業（`MOVED` / `RESOURCE` / `ADDED` / `REMOVED`） |
| GET | `/dispatch?locationId=&date=YYYY-MM-DD&resourceGroupId=` | マスタ計画の指定日（現地）の割付をリソース別・開始順に |

**変更（changes）の書き方**

| 操作 | 例 |
|---|---|
| 移動 | `{"assignmentId": 12, "resourceId": 3, "startAt": "2026-10-28T09:00:00", "rowVer": 1}`（所要時間は維持） |
| リサイズ | `{"assignmentId": 12, "startAt": "…", "endAt": "…", "rowVer": 1}` |
| 固定・解除 | `{"assignmentId": 12, "isLocked": true, "rowVer": 1}` |
| 割付を外す | `{"assignmentId": 12, "remove": true, "rowVer": 1}` |
| 未割付作業の配置 | `{"taskId": 45, "resourceId": 2, "startAt": "2026-10-28T13:00:00"}` |

---

## 9. 日時・タイムゾーンの扱い

| 場所 | 形式 |
|---|---|
| DB | **naive な 日本時間**（DATETIME2(7)、オフセットなし） |
| 通常の API の出力 | 日本時間のISO文字列（`2026-11-16T06:00:00+09:00`） |
| 通常の API の入力 | オフセット付きならそのまま 日本時間 に変換、なしは 日本時間 とみなす |
| 計画作成（`POST /plans`）の入力 | オフセットなしは **共通の日本時間（Asia/Tokyo）** |
| ボード・編集・実績登録 | **共通の日本時間**（オフセットなし `2026-10-28T06:00:00`）。DayPilot がそのまま扱える |
| 週次勤務（M_Calendars）のStartTime・EndTime | 日本時間の時刻（TIME） |
| 停止例外（M_CalendarExceptions）のStartTime・EndTime | 日付を含む日本時間日時（DATETIME2(7)）。通常の日時APIと同じ扱い |
| 画面の表示 | 日本時間 の値は共通の日本時間で表示（`Intl.DateTimeFormat`） |

サーバーの OS のタイムゾーンには依存しません（`tzdata` を使用）。

---

## 10. KPI と違反コード

### KPI（`T_PlanKpis`）

| キー | 表示名 | 単位 | 計算 |
|---|---|---|---|
| `納期遅れ` | 納期遅れ | 件 | 最終作業の終了が納期を過ぎたオーダー数 |
| `遅れ時間の合計` | 遅れ時間の合計 | 分 | 遅れの合計 |
| `段取り時間` | 段取り時間 | 分 | 段取り替え時間の合計 |
| `最終完了` | 最終完了 | 分 | 計画開始から最後の作業の終了まで |
| `平均負荷率` | 平均負荷率 | % | 作業時間の合計 ÷ 全リソースの稼働時間の合計 |
| `割付済みタスク` | 割付済みタスク | 件 | |
| `未割付タスク` | 未割付タスク | 件 | |

DBの`KpiKey`とAPIの評価値キーは日本語で統一する。既存DBの英語キーは読込時に共通変換し、同一計画に両方がある場合は日本語キーの値を優先する。計画コピー時も日本語キーで保存する。
既存データの保存値を一括変換する手順は[KPI_KEYS.md](KPI_KEYS.md)を参照する。

### 計算エンジン内部の違反コード

以下のコードは計算中の分類に使用し、DBの列やAPI項目には含めない。保存する課題は重要度・ルールID・タスクID・説明を持つ。計画承認では、追加ルールに由来しない未割付タスクの必須違反を阻止対象から除く。

| コード | 重大度 | 内容 |
|---|---|---|
| `UNSCHEDULED` | HARD | 作業が割り付けられていない（承認・編集の妨げにはしない） |
| `NOT_ELIGIBLE` | HARD | 候補にないリソースに割り付けられている |
| `OUTSIDE_CALENDAR` | HARD | リソースの稼働時間外 |
| `BEFORE_RELEASE` | HARD | 着手可能日時より前に開始 |
| `OVERLAP` | HARD | 同じリソースで作業が重なっている（能力超過） |
| `FORBIDDEN_SEQUENCE` | HARD | 禁止された順序（段取り替えマトリクス） |
| `SETUP_TOO_SHORT` | HARD | 前の作業との間隔が段取り時間より短い |
| `DEPENDENCY` | HARD | 依存関係（最小ラグ）を満たしていない |
| `MAX_LAG` | HARD | 最大ラグを超えている |
| `WEEKDAY` | HARD / SOFT | 生産可能曜日ルール違反（ルールの IsHard による） |
| `LATE_ORDER` | SOFT | オーダーの納期遅れ |
| `LATE_TASK` | SOFT | 日単位計算で検査成績書の対象工程が完了期限を超過 |

ボードでは HARD の違反があるイベントをオレンジの枠で表示します。

---

## 11. 工程条件とボードの色分け

### 11.1 タスクと製品工程の役割

タスクはTaskIDで識別し、作業名・表示順・生成元工程・必要な役割を保存します。作業番号・集約指定・進捗率・属性は保持しません。オーダー詳細の前後関係は作業名で表示します。

段取り替えは`M_ProductSwitchRules`の切替前後工程IDを参照する。NULLで任意の工程を指定できる。ボードは製品IDで色分けし、製品未指定時はオーダー番号を使う。属性による色分け・実績登録の属性表示は廃止した。詳細は[製品工程の段取り替え仕様](PRODUCT_PROCESS_SWITCHES.md)を参照。

### 11.2 製品工程の曜日制限

製品工程のAllowedWeekdaysJSON・WeekdayRestrictionEnabled・WeekdayRestrictionStartAt・WeekdayRestrictionEndAtを参照する。設定の取得は`services/task_conditions.py`、自動計算と手動検証での適用は`engine/weekdays.py`へ集約する。今回、画面入力欄は追加しない。

---

## 12. 他システムとの連携（予定）

| システム | 連携方法（設計） |
|---|---|
| **作業実績** | SCHからの入力のみを想定。実績CRUDは追加せず、T_WorkActualsは開始・終了と完了・中断を保存する定義までを整備 |
| **SynViz S2（プロジェクト計画）** | 連携方法は未実装。オーダーの種別・管理元を廃止したため、外部予定の識別方法と計算対象の扱いは連携実装時に設計する |
| CSV 取込 | オーダー・マスタの一括登録（フェーズ 5） |

---

## 13. 現在の制約・今後の予定

**現在の制約**

* 認証なし（`X-User-Email` ヘッダーで操作者を記録するのみ）。
* 実績登録画面は予定の表示・印刷に対応。実際の開始・終了日時と台数の保存は未実装。
* 作業は稼働枠をまたいで分割しない（休憩・夜間をまたぐ長い作業は割り付けられない場合がある）。
* 1 リソースの候補作業が 80 件を超えると、そのリソースの段取り替えは計算で考慮しない（検証では検出）。
* DayPilot Lite の制限: リソースのツリー表示、外部からのドラッグ（未割付作業の直接ドロップ）は不可 → 配置フォームで対応。
* 開発用DBの構成を変更した場合は、DB・テーブル・仮データを再作成する。

**今後の予定（フェーズ 5 以降）**

* CSV 取込（オーダー・マスタ）
* 実績入力と工程くん連携、実績を反映したローリング再計画
* 拠点・プラン計算設定など、今回の対象外マスタの画面対応
* 認証（Firebase）と権限
* Docker Compose による配備


## 作業者関連マスタの追加（2026-11-11）

M_Workers・M_WorkerSkillMap・M_WorkerCalendars・M_WorkerCalendarExceptionsを追加する。
製品別工程の担当可否・日上限・個人の週次勤務と不在を保存する。全工程分のリンクは既存の工程追加時に生成する。
2026-11-16：本人情報・通常稼働時間・例外休日・スキルマップの画面とAPIを追加した。通常勤務と例外休日はWorkerIDで本人へ直接関連付け、勤務を削除しても例外休日を保持する。通常勤務から休日を差し引いた週間表示を確認できる。作業者設定を考慮した計画計算は未実装。画面と保存先・入力条件は[作業者設定仕様](WORKER_SETTINGS_20261116.md)を参照。
列構成・初期データ・既存機能への影響は[作業者マスタ追加仕様](WORKER_MASTERS.md)を参照。
