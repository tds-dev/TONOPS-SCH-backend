"""旧ソルバーワーカー（現在は API サーバー内のバックグラウンドスレッドで即実行するため起動不要）。

    python -m app.worker

待機中（QUEUED）の廃止に伴い、POST /plans/{planId}/solve が登録直後に計算中として開始する。
誤って起動した場合にエラー終了せず案内を出すためのエントリポイントを残している。
"""
import logging

# ワーカーの案内を記録する出力先。
log = logging.getLogger("scheduler.worker")


# 別プロセスワーカーが不要になった旨を案内して終了する。
def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log.info("計算は API サーバー内のバックグラウンドスレッドで自動実行されるため、app.worker の常駐起動は不要です。")


if __name__ == "__main__":
    main()
