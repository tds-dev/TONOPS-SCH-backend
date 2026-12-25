<!-- 製品マスタから計算時にタスク条件を作る構成と、DB再作成・動作確認の手順。 -->
# タスクの設備候補・前後関係を製品マスタから組み立てる

2026-11-27更新。日単位の設備候補は`M_ProductProcessGroupResources`を製品×工程区分で参照する。分単位と区分未指定の既存工程は従来の工程候補を使用する。画面・移行手順は[製品×工程区分の設備候補](PROCESS_GROUP_RESOURCES.md)を参照。

## 変更前と変更後

| 対象 | 変更前 | 変更後 |
|---|---|---|
| タスク本体 | T_Tasksへ保存 | TaskID・必要な役割と担当者数・割付・実績の参照を保持。作業番号・集約指定・進捗率・属性は廃止 |
| 設備候補 | T_TaskResourceOptionsへ複製 | 複製テーブルを廃止。日単位はM_ProductProcessGroupResources、分単位はM_ProductProcessResourcesから取得 |
| 所要時間 | タスク生成時に計算して保存 | 現在のオーダー数量とM_ProductProcessesの時間3項目から利用時に計算 |
| 前後関係 | T_TaskDependenciesへ保存 | テーブルを廃止。同じ製品の隣接工程をFSで結ぶ |
| 工程間の待ち時間 | タスク生成時に複製 | 前工程のMinLagAfterMin・MaxLagAfterMinを利用時に参照 |
| 製品切替 | M_ProductSwitchTimes・M_ProductSwitchRules | 維持。設備上の直前作業との組合せで求める |

共通処理は`app/services/task_conditions.py`。自動計算、手動配置・移動の検証、ボード、オーダー詳細APIで同じ条件を使う。固定準備を含む所要時間は従来どおり「準備＋固定＋切り上げ（数量×単位当たり時間）」とする。
作業時間の列は`M_ProductProcesses.ProcessingMinutes`、API項目は`processingMinutes`。工程の準備時間・固定時間はNULLを許可し、所要時間の計算時に0分として扱う。タスク詳細・設備候補へ返す計算済みの準備時間も、未設定時は0分とする。

## 反映のタイミング

- 設備候補・固定時間・数量・待ち時間・工程順は、次回の取得・計算・検証から最新値を使う。保存済みの割付時刻を自動移動する処理は追加しない。
- 工程のデフォルト担当者数は作成時だけコピーし、オーダー画面から必要担当者数を変更できる。日単位の下書きで割付済みなら配置を維持して違反を再評価する。
- 作業名・表示順はT_Tasksの値を保持する。計算上の前後関係は最新の製品工程順を使う。
- 新しい工程を追加した場合、その工程のタスク本体は従来どおり生成が必要。未生成の工程がある場合は計算・ボード取得時に不足を通知し、不完全な作業一覧で計画を作らない。完了済み・計算対象外の中間工程を飛び越える関係も作らない。
- オーダーごとの候補・待ち時間・FS以外の個別関係の保存は廃止する。製品工程へ紐づかないタスクには候補を返さない。
- 計算は現在のマスタを参照する。過去の条件で再計算するための版管理・履歴保存は、この変更には含めない。

## APIと画面

`GET /orders/{id}/tasks`と`POST /orders/{id}/generate-tasks`は、保存済みタスクと計算した`options`を返す。`optionId`には元の工程設備候補IDを使用する。タスク本体にも`durationMin`と`setupMinutes`を返し、設備未登録でも工程共通の時間を確認できる。工程を参照できない旧タスクの時間は`null`とする。互換性のため`options`内の時間項目も同じ工程共通値として維持する。

`GET /orders/{id}/dependencies`は、計算したFS関係と最小・最大待ち時間を返す。`dependencyId`は後続タスクIDを使う表示用の値で、DBの保存行IDではない。

旧`/task-resource-options`と`/dependencies`の汎用読書きAPIは廃止する。設備候補は`/product-process-resources`、作業時間・待ち時間・工程順は`/product-processes`で編集する。

オーダー詳細の所要時間は固定準備を含む合計で、タスクごとに「準備○分を含む」と表示する。利用するリソースは時間と分けて列挙し、候補がない場合は未登録と表示する。設備削除前の参照確認も、工程設備候補と既存割付を確認する方式に揃える。リソースなし工程の自動日程計算は今回の変更に含めない。

## DB再作成

新規DBは`python -m DataBase.setup_database`、または`create_database_sqlserver.sql`→`schema_sqlserver.sql`→`seed_demo_sqlserver.sql`で作成する。どちらも旧2テーブルを作らず、製品工程の候補・時間・待ち時間だけを登録する。
当時はモデルと新規作成SQLのテーブル名・列名・列順を25テーブル・280カラムで確認した。後続変更でタスクの作業番号・集約指定・進捗率・属性を廃止した。段取り替えは製品工程ID、ボードの色分けは製品IDを使用する。現在の変更ではテスト・ビルド・DB操作は行っていない。

今回の変更は既存DBを削除し、上記のDB作成・テーブル定義・仮データ挿入クエリで新しいDBを作成する前提とする。既存データの移行処理は用意しない。DB削除・作成・仮データ挿入はユーザーが実施し、こちらではSQL Serverを直接操作しない。

## 確認する操作

1. 設備候補なしで工程の準備・固定・1個あたりの時間を保存し、タスク生成後のオーダー詳細で所要時間とリソース未登録の表示を確認すること。例：準備0・固定60・単位時間0なら数量によらず60分。
2. タスク生成後に工程の設備候補と作業時間を変更し、タスク再生成なしで詳細表示と次回の計算へ反映されること。同じ工程の複数候補で作業時間が共通になること。
3. 工程順と最小・最大待ち時間を変更し、新しい順序で自動計算・手動編集の検証が行われること。
4. 未割付タスクを配置し、最新の候補と所要時間が使われること。
5. 固定・解除、割付解除、課題表示、計画比較、承認、実績登録画面の予定表示・印刷を確認すること。
6. 既存タスクのID・実績が保持され、旧2テーブルなしでPython仮データとSQL仮データを登録できること。


## 変更ファイル

バックエンドルートからの相対パス。

- `app/services/task_conditions.py`：条件を組み立てる共通処理を追加。
- `app/services/order_service.py`：タスク本体だけを生成する方式へ変更。
- `app/models/transactions.py`、`app/models/__init__.py`：旧2モデル・関連付け・未使用の関係種別定数を削除。
- `app/engine/snapshot.py`：最新条件を計算へ渡し、未生成工程を検出。
- `app/routers/orders.py`：読取応答を組み立て、旧2テーブルの汎用APIを削除。
- `DataBase/query/create_database_sqlserver.sql`、`DataBase/query/schema_sqlserver.sql`、`DataBase/query/seed_demo_sqlserver.sql`：新規作成・仮データを新構成へ変更。
- `DataBase/setup_database.py`、`app/services/demo_seed.py`：新構成の説明・初期登録を整合。
- `README.md`、`docs/SYSTEM_OVERVIEW.md`、`docs/TASK_CONDITIONS.md`：保存先・API・DB再作成・確認手順を更新。

フロントエンドルートからの相対パス。

- `src/app/services/master-reference.service.ts`：削除前確認から廃止APIを除去。
- `src/app/interfaces/master-editor.interface.ts`：廃止APIの型を削除。
- `src/app/interfaces/order.interface.ts`：保存しない候補・FS関係の定義とコメントを更新。
- `src/app/services/api.service.ts`：条件の取得方法の説明を更新。
- `src/app/components/main/orders/orders.component.ts`：準備時間を含む所要時間の表示を修正。
- `src/app/components/main/orders/forms/order-form.component.ts`：数量変更後に再生成不要となった案内を修正。
- `docs/PRODUCT_PROCESSES.md`：現在の条件参照とDB再作成の説明を更新。
