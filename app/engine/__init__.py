"""スケジューリングエンジン。

    common/   分・日共通の結果型・KPI正規化・比較・ソルバー補助処理
    minute/   分単位計算エンジン（設備・稼働時間帯・段取り替え）
    day/      日単位計算エンジン（作業者・スキル・工程区分・日上限・設備上限）
    solve.py  T_SolverRunResult の 1 件を TimeUnit に応じて minute / day へ振り分けて実行
"""
