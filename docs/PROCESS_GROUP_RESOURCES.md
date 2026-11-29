# 製品×工程区分の設備候補（2026-11-27）

日単位計画では、設備候補を各工程に繰り返し登録せず、製品と工程区分の組合せに一度登録する。例としてLC-450Aの調整検査には一般ラインのグループ、MS-500の調整検査にはMFC専用ラインを設定できる。工程区分名をコード内で固定せず、設備が必要な区分だけ登録する。

## 画面と保存先

「製品・工程」で製品を選び、「工程区分ごとのリソース」で工程区分を選択する。リソースまたはグループを選ぶと即時保存する。工程フォームの保存・取消からは独立する。同一製品・区分に複数の候補を登録でき、各候補は設備・グループのどちらか一方を指定する。製品と同じ拠点の有効な工程区分・設備だけ登録できる。

| 項目 | 保存先 |
| --- | --- |
| 日単位・区分指定済み工程の設備候補 | `M_ProductProcessGroupResources` |
| 分単位、および日単位の区分未指定の既存工程 | `M_ProductProcessResources` |
| 工程名・順序・時間・日数・曜日制限 | `M_ProductProcesses`（変更なし） |

新API `/api/v1/product-process-group-resources` は一覧・取得・追加・部分更新・削除を扱う。列は `ProductProcessGroupResourceID`、`ProductID`、`ProcessGroupID`、`ResourceID`、`ResourceGroupID`、監査4列。APIではcamelCaseを使い、一覧は`productId`と`processGroupId`で絞り込む。別製品・区分への付け替えと候補の重複は拒否する。

工程区分の候補は工程を削除しても保持する。製品にその区分の工程を追加すると再び共有される。工程をすべて削除した区分の候補も、画面でその区分を選んで削除できる。候補を追加・更新するときは、その製品に該当区分の工程が必要。

## 計算と手動編集

- 区分の候補は所属する各工程へ計算時に展開する。候補なしの区分には設備を割り付けない。
- グループ候補は所属する有効な設備へ展開し、同一オーダー×同一工程区分で同じ実設備を選ぶ。
- 登録はあるが有効な候補設備がない場合は、設備不要とせず未割付とする。
- 同一作業者の既存ルールを維持する。既存の固定済み割付は自動変更せず、異なる設備が混在していれば課題として通知する。
- オーダー詳細の候補も拠点の日・分モードに合わせる。分単位計算は工程単位の候補を明示して使用する。
- マスタ保存で既存の計画割付は移動しない。次回の取得・検証・再計算から設定を使う。
- 台数分割、設備の同時作業数と日上限の集計方法、工程間の待ち時間の設備占有は変更しない。

## DBへの適用

新規DBは従来の `create_database_sqlserver.sql` → `schema_sqlserver.sql` → `seed_demo_sqlserver.sql` で作成する。日単位の設備候補は初期状態では空で、画面から登録する。

既存DBでは、更新したアプリを使う前に `DataBase/query/add_product_process_group_resources_sqlserver.sql` をSSMSで手動適用する。SQL先頭の接続先は`TONOPS-SCH`。SQL Serverへの接続・実行はユーザーが行う。

移行SQLは日単位拠点の工程別候補を比較し、同じ製品・区分の全工程で候補が一致するときだけ共有先へコピーする。候補なしと候補ありの差も不一致とする。異なる場合は対象工程を表示して全変更を取り消す。元の工程候補を揃えて再実行する。元データは削除しない。新テーブルが既にある場合は移行を行わず、意図して消した候補を再登録しない。

`setup_database`で不足テーブルだけ作成しても候補の移行は行われないため、既存DBでは先に移行SQLを適用する。

## 操作で確認する点

1. LC-450Aの調整検査に一般ラインのグループを登録し、製品を切り替えても保存内容が保持されること。
2. MS-500の調整検査へ別の設備を設定しても、LC-450Aの設定が変わらないこと。
3. 組立・電気調整を未登録にして、設備なしで計画対象になること。
4. 自動計算後、同じオーダーの調整検査工程で設備が揃うこと。
5. 手動で一工程だけ別設備に変更すると、区分内の設備不一致が表示されること。
6. 候補の追加・変更・削除、同一候補の重複拒否、使用中設備・区分の削除保護を確認すること。
7. 分単位計画で従来の工程別登録が維持されること。

テスト・ビルド・DB適用・ブラウザーでの操作確認は未実施。

## 変更ファイル

フロントエンドルートからの相対パス。

- `src/app/components/main/products/products.component.ts`
- `src/app/components/main/products/products.component.html`
- `src/app/components/main/products/process-resource-select.component.ts`
- `src/app/components/main/products/process-resource-select.component.html`
- `src/app/components/main/resources/resources.component.ts`
- `src/app/interfaces/master-editor.interface.ts`
- `src/app/services/master-reference.service.ts`
- `docs/PRODUCT_PROCESSES.md`

バックエンドルートからの相対パス。

- `app/models/masters.py`
- `app/models/__init__.py`
- `app/routers/masters.py`
- `app/routers/orders.py`
- `app/services/product_validation.py`
- `app/services/process_group_service.py`
- `app/services/resource_order_service.py`
- `app/services/process_group_resource_service.py`
- `app/services/task_conditions.py`
- `app/engine/day_snapshot.py`
- `app/engine/day_problem.py`
- `app/engine/day_solver.py`
- `app/engine/day_evaluate.py`
- `app/engine/snapshot.py`
- `DataBase/query/schema_sqlserver.sql`
- `DataBase/query/add_product_process_group_resources_sqlserver.sql`
- `DataBase/query/seed_demo_sqlserver.sql`
- `DataBase/setup_database.py`
- `docs/PROCESS_GROUP_RESOURCES.md`
- `docs/DAY_BUCKET_MODE_20261124.md`
- `docs/SYSTEM_OVERVIEW.md`
- `docs/TASK_CONDITIONS.md`
- `README.md`
