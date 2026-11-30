"""分単位エンジンの違反メッセージ向け時刻・所要時間整形。"""
from app.core.timeutil import as_jst
from app.engine.minute.problem import Problem


# 分オフセットを拠点時刻（日本時間）の 'MM/DD HH:MM' 形式へ整形する。
def fmt(problem: Problem, minute: int) -> str:
    """分オフセット -> 拠点時刻の 'MM/DD HH:MM'（メッセージ用）。"""
    local = as_jst(problem.to_dt(minute))
    return local.strftime("%m/%d %H:%M")


# 分数を「○時間○○分」または「○分」へ整形する。
def fmt_duration(minutes: int) -> str:
    h, m = divmod(int(minutes), 60)
    return f"{h}時間{m:02d}分" if h else f"{m}分"
