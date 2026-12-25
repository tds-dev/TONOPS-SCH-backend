# 日単位計画モード（日次バケット方式）仕様・変更記録（2026-11-24）

従来の分単位計算（`TimeUnit = 'MINUTE'`、設備ベースの時刻スケジューリング）をそのまま維持しつつ、センシング事業部向けに **日単位計算モード（`TimeUnit = 'DAY'`、作業者×稼働日の日次バケット方式）** を追加した。アプリの既定の計算時間単位は `DAY` とする。

---

## 1. DB構成の変更

| テーブル | 変更種別 | 内容 |
| --- | --- | --- |
| `M_ProcessGroups` | 新規テーブル | 工程区分マスタ（`ProcessGroupID`, `LocationID`, `ProcessGroupName`, `SortOrder`, 監査列, `DeleteFlag`）。拠点内で区分名重複不可。 |
| `M_CalculationSettings` | 既定値変更 | `TimeUnit` の既定値を `'MINUTE'` から `'DAY'` へ変更。 |
| `M_Product` | カラム追加 | `ExcludeFromDailyCap`（`BIT NOT NULL DEFAULT 0`）。部品分譲など1日作業台数上限から除外する製品を指定。 |
| `M_ProductProcesses` | カラム追加 | `DefaultWorkerCount`（デフォルト担当者数、1以上の整数、既定1）、`ProcessGroupID`（FK `M_ProcessGroups`）、`StandardOffsetDaysBefore` / `StandardOffsetDaysAfter`（出荷前・出荷後の作業日目安）、`DurationDays`（所要稼働日数、既定1）、`MinLagDays`（最小稼働日間隔、既定0）、`MaxLagDays`（最大稼働日間隔）。作業時間合計0分の登録を許可。 |
| `M_Workers` | カラム追加 | `MaxDailyQuantity`（`NUMERIC(18,3) NULL`）。作業者の1日作業台数上限（NULLは上限なし）。 |
| `T_Orders` | 制約撤廃 | `UQ_T_Orders_LocationID_WBSNumber` 一意制約および保存時のWBS重複チェックを撤廃。同一WBS番号を小分け単位の複数オーダーとして登録可能。 |
| `T_Tasks` | カラム追加 | `RequiredWorkerCount`（必要担当者数、1以上の整数）。工程から作成時にコピーし、以後はオーダー画面でタスクごとに変更できる。手動追加の初期値は1。 |
| `T_PlanAssignments` | 列の移行 | 日程・設備・固定状態を割付ごとに保持。旧 `WorkerID` は担当者テーブルへ移行。 |
| `T_PlanAssignmentWorkers` | 新規テーブル | `PlanAssignmentWorkerID` が主キー。`AssignmentID` と `WorkerID` の組み合わせは重複不可。割付の削除時に関連する担当者行も削除する。 |

### 既存DBの移行

既存DBはバックアップを取り、アプリと計算ワーカーの停止中に [add_plan_assignment_workers_sqlserver.sql](../DataBase/query/add_plan_assignment_workers_sqlserver.sql) を適用してから新しい版を起動する。既存の工程とタスクの人数を1で初期化し、旧担当者の移行を確認後に旧列を削除する。新規構築は更新済みの作成SQLを使用する。

---

## 2. 日次バケット計算の業務ルール

- **対象モード判定**：計画に紐づく `M_CalculationSettings.TimeUnit == 'DAY'` のとき日次バケット方式（`app/engine/day_*.py`）、`'MINUTE'` のとき従来の分単位方式（`app/engine/model_builder.py` 等）を実行する。
- **稼働日軸と作業者カレンダー**：
  - 拠点の `M_Calendars` と `M_CalendarExceptions` から稼働日を展開する。
  - 作業者の `M_WorkerCalendars` から拠点・本人の例外休日を差し引き、**通常勤務時間が1分でも残る日は出勤可能（半休は出勤扱い）、すべて覆われた日のみ不在**とする。
- **1日作業台数上限のカウント**：
  - 作業者と設備のそれぞれについて、日別上限の登録がない日は工程区分の先頭工程（`SequenceNumber` が最小）の作業日にオーダー数量を計上する。
  - 日別上限の登録がある日は後続工程も対象とし、同一オーダー・同一工程区分で同日に複数工程を行っても、担当作業者ごと・使用設備ごとに数量を1回だけ計上する。区分未設定の工程は個別に数える。
  - `M_Product.ExcludeFromDailyCap = 1`（部品分譲など）は上限カウント対象外とする。
- **同一工程区分の同一作業者制約・オーダー作業者指定**：
  - 同一オーダー内で同じ `ProcessGroupID` に属する工程は最低1人を共通担当者とし、追加担当者は工程ごとに選ぶ。固定済みの割付は全員を維持する。
  - 各担当者のスキル・勤務・設備条件などを満たす範囲で必要人数まで選ぶ。0人なら未割付、1人以上なら人数不足でも割付できる。不足1人あたりの評価重みは既定1,000。計算・手動保存の評価で `WORKER_SHORTAGE`（SOFT）に必要人数・割付人数・不足人数を表示する。
  - 計上対象の日は各担当者にオーダー数量をそれぞれ計上し、設備は人数にかかわらず1回計上する。例として、数量5台を2人で担当すると作業者は各5台、設備は5台となる。
  - `T_OrderWorkers` に指定作業者がいる場合、スキルマップ（`CanExecute = 1`）と重なる工程区分はその指定作業者へ候補を絞り込む。
- **工程間の稼働日間隔**：同一オーダーの隣接工程で `MinLagDays` / `MaxLagDays` を守る。
- **2026-11-27追加・設備候補**：`M_ProductProcessGroupResources`に製品×工程区分で登録する。同じオーダー・工程区分の設備を統一し、未登録の区分は設備不要とする。設定画面・既存DBの移行は[製品×工程区分の設備候補](PROCESS_GROUP_RESOURCES.md)を参照。
- **出荷前・出荷後の作業開始日目安**
  - 出荷日（`T_Orders.ShippingDate`）が拠点の休日なら直前の稼働日を基準にする。日数は拠点の稼働日で数える。
  - 出荷前は `StandardOffsetDaysBefore`（0以上）を引く。出荷後は `StandardOffsetDaysAfter`（1以上）を加える。両方の指定は禁止し、両方空欄なら目安なしの出荷前工程として扱う。
  - 出荷前工程は出荷基準日の1稼働日前までに完了する。目安が0でも期限は変わらない。HARDでは期限を超える新規配置を禁止し、SOFTではオーダーごとの最大超過日数を減点する。
  - 出荷後工程は出荷翌稼働日とオーダーの着手可能日のうち遅い方から配置できる。例として、金曜出荷で土日が休日なら、出荷後2は火曜が目安で月曜まで前倒しできる。
  - 出荷後工程も未割付・目安からのずれ・工程間隔・担当者や設備の制約を適用する。出荷遅延の違反・KPI・一覧の遅延表示からは除外する。
- **割付の保存形式**：日モードの割付は `ResourceID = 選択設備ID（設備不要ならNULL）`、`StartAt = 開始稼働日 00:00:00`、`EndAt = 終了稼働日の翌日 00:00:00`、`SetupMinutes = 0` で保存する。

---

## 3. API・画面の対応

- **製品別工程の編集**　`/api/v1/product-processes` の `standardOffsetDaysBefore` と `standardOffsetDaysAfter` を使う。出荷前から出荷後へ切り替える際は、出荷前を空欄（NULL）にして出荷後の値と一緒に保存する。
- **マスタAPI**：`/api/v1/process-groups` CRUD（参照中の区分は 409 で削除保護）。
- **計画ボードAPI（`GET /api/v1/plans/{planId}/board`）**：
  - `plan.timeUnit` を返却する。
  - `TimeUnit = 'DAY'` のときは、作業者行・作業者イベント・作業者不在日に加え、Excel風オーダー一覧と作業者別・日別台数サマリを含む `dailyView` を返却する。
- **手動編集API（`POST .../assignments/validate`、`PATCH .../assignments`）**：
  - `AssignmentChange.workerIds` に担当者全員のIDを指定する。旧 `workerId` も単独で指定可能。日モードでは作業日・担当作業者・固定・割付解除・未割付配置を検証・保存する。
- **割付一覧API（`GET /api/v1/plans/{planId}/assignments`）**：
  - `Resource`・`Worker` と外部結合し、`workerId` / `workerName` も返却する。
- **計画比較API（`GET /api/v1/plans/compare`）**：
  - 日モード計画同士の比較で作業者名・担当変更・日数シフトを表示する。
- **フロントエンド画面**：
  - 計画ボード：日モードでは「一覧（Excel風）」（作業者別・日別台数サマリ＋オーダー×工程の日付表）と「作業者ボード」（日単位ガント）をタブ切替でき、右パネルから作業日・担当作業者を直接編集できる。
  - 製品・工程画面：上部に折り畳み可能な「工程区分」マスタを配置し、製品の「日上限除外」と工程の日次項目を編集可能。
  - 作業者画面：「1日の作業台数上限」を編集可能。
  - 計算設定画面：新規登録時の時間単位既定値を「日」に変更。

---

## 4. DB再作成手順

既存DBを削除した後、バックエンドのルートフォルダで以下を実行する。

```powershell
python -m DataBase.setup_database
```

- パン工場（`LocationID = 1`）：`TimeUnit = 'MINUTE'` の既存デモデータを維持する。
- センシング事業部（`LocationID = 2`）：`TimeUnit = 'DAY'`、3工程区分（組立・電気調整・調整検査）、6作業者（本間15・岩佐20・伴10・清川10・藤川10・上田8）、部品分譲を含む5製品・18工程・60勤務行・108スキル行を登録する。
