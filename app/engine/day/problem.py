"""日次バケット方式のスケジューリング問題データ（純粋Python、DB・OR-Tools非依存）。

時刻は計画期間内の稼働日インデックス（0 .. num_days - 1）で表す。
数量は小数第3位まで誤差なく整数演算するため QTY_SCALE（1000倍）で保持する。
"""
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

# 数量・1日作業台数上限（NUMERIC(18,3)）を整数で扱うための倍率。
QTY_SCALE = 1000

# 工程区分のあるタスクはオーダーと区分、区分のないタスクはタスクIDで識別する。
GroupKey = tuple[str, int, int] | tuple[str, int]


# Decimalやfloatの数量を整数スケール値（1000倍）へ変換する。
def scale_qty(value: Decimal | float | int | None) -> int:
    if value is None:
        return 0
    return int(round(Decimal(str(value)) * QTY_SCALE))


# 整数スケール値（1000倍）を表示用の文字列へ整える（整数なら小数部省略）。
def fmt_qty(scaled: int) -> str:
    if scaled % QTY_SCALE == 0:
        return str(scaled // QTY_SCALE)
    return f"{scaled / QTY_SCALE:.3f}".rstrip("0").rstrip(".")


# 未設定を除き、両方の上限がある場合は小さい方を採用する。
def minimum_daily_limit(a: int | None, b: int | None) -> int | None:
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


@dataclass(frozen=True)
class DayWorkerProcessGroupCapExclusion:
    """作業者×工程区分ごとの作業負荷除外（別枠）設定。"""

    process_group_id: int
    # 1日あたり作業者上限から除外する台数（QTY_SCALE倍）。
    exclude_qty: int
    # Falseは通常日のみ除外適用、Trueは日別上限例外日にも除外適用。
    apply_on_exception_days: bool = False


@dataclass
class DayWorker:
    """日単位計算で割付先となる作業者と、1日上限・出勤可能日。"""

    id: int
    name: str
    # 1日の作業台数上限（QTY_SCALE倍）。Noneは上限なし。
    max_daily_qty: int | None
    # 計画期間内で出勤可能な稼働日インデックスの集合。
    available_days: set[int] = field(default_factory=set)
    # 計画期間と後続バッファを含む出勤可能日の昇順一覧（連休前制限の判定に使用）。
    available_dates: list[date] = field(default_factory=list)
    # 指定期間に含まれる稼働日の上限。
    daily_quantity_exceptions: dict[int, int] = field(default_factory=dict)
    # 工程区分IDごとの作業負荷除外（別枠）設定（JSON出力対応のためキーはint）。
    process_group_cap_exclusions: dict[int, DayWorkerProcessGroupCapExclusion] = field(default_factory=dict)

    def daily_limit(self, day: int) -> int | None:
        """当日の例外値を優先し、該当しない日は通常値を使う。"""
        return self.daily_quantity_exceptions.get(day, self.max_daily_qty)

    def daily_exclude_qty(self, day: int, process_group_id: int | None) -> int:
        """指定日・指定工程区分で有効な1日除外台数（QTY_SCALE倍）を返す。"""
        if process_group_id is None:
            return 0
        rule = self.process_group_cap_exclusions.get(process_group_id)
        if rule is None:
            return 0
        if day in self.daily_quantity_exceptions and not rule.apply_on_exception_days:
            return 0
        return rule.exclude_qty

    def active_cap_exclusions(self, day: int) -> dict[int, int]:
        """指定日に有効な工程区分別の除外台数（process_group_id -> exclude_qty）を返す。"""
        is_exception_day = day in self.daily_quantity_exceptions
        return {
            pg_id: rule.exclude_qty
            for pg_id, rule in self.process_group_cap_exclusions.items()
            if rule.exclude_qty > 0 and (not is_exception_day or rule.apply_on_exception_days)
        }


@dataclass
class DayResource:
    """日単位計算で割付先となる設備・治具リソースと、1日の数量上限・同時作業台数上限。"""

    id: int
    name: str
    group_id: int | None = None
    group_name: str | None = None
    # 1日の稼働上限数量（QTY_SCALE倍）。Noneは上限なし。
    daily_capacity_qty: int | None = None
    # 一度に対応できる台数上限（QTY_SCALE倍）。1オーダーの数量がこの値を超える場合は割付不可。Noneは上限なし。
    capacity_qty: int | None = None
    # 指定期間に含まれる稼働日の上限。
    daily_quantity_exceptions: dict[int, int] = field(default_factory=dict)
    # M_ResourceWorkersで紐づけた担当作業者ID集合。Noneは未登録（作業者制限なし）。
    allowed_worker_ids: set[int] | None = None

    def daily_limit(self, day: int) -> int | None:
        """当日の例外値を優先し、該当しない日は通常値を使う。"""
        return self.daily_quantity_exceptions.get(day, self.daily_capacity_qty)


@dataclass
class DayOrder:
    """日単位計算の対象オーダー。出荷日と台数・日上限除外フラグを保持する。"""

    id: int
    no: str | None
    name: str
    quantity_scaled: int
    exclude_from_daily_cap: bool = False
    # 出荷基準日の拡張稼働日インデックス（計画期間外も含む）。Noneは稼働日展開範囲外など未算出。
    shipping_day_idx: int | None = None
    shipping_date: date | None = None
    # 検査成績書納期の拡張稼働日インデックス（計画期間外も含む）。Noneは未指定。
    inspection_report_due_idx: int | None = None
    inspection_report_due_date: date | None = None
    priority: int = 50
    product_id: int | None = None
    # T_OrderWorkersで事前指定された担当作業者ID群。
    preferred_worker_ids: set[int] = field(default_factory=set)

    def display_label(self) -> str:
        """WBS番号が未設定（NULL）のオーダーでも画面や違反文言で識別できる表示名を返す。"""
        return self.no or self.name or f"オーダー {self.id}"


@dataclass
class DayLock:
    """ロック済みまたは前回計画の割付位置（作業者・リソースと開始・終了の稼働日番号）。"""

    worker_ids: tuple[int, ...]
    start_day: int
    end_day: int  # 終了日を含む閉区間（duration_days=1ならstart_day==end_day）
    # リソース割付済みタスクの設備・治具ID。リソース不要工程ではNone。
    resource_id: int | None = None

    @property
    def worker_id(self) -> int:
        """従来の単一スロット表現に使う代表ID。全員の負荷はworker_idsで評価する。"""
        return self.worker_ids[0]


@dataclass
class DayTask:
    """日単位計算で日バケットと作業者を決定するタスク。"""

    id: int
    order_id: int
    name: str
    process_name: str
    product_process_id: int | None
    sequence_number: int
    # 同一オーダー内で同一作業者とする工程区分ID。Noneは単独区分扱い。
    process_group_id: int | None = None
    # 工程区分の先頭工程（または単独工程）ならTrue。1工程区分につき1回だけ評価する項目に使用。
    is_group_head: bool = True
    # 作業者・設備の1日台数上限から除外する工程（夜間エイジングなど）ならTrue。
    exclude_from_daily_cap: bool = False
    # 通常日の作業者上限は除外対象外の先頭工程で計上する。日別設定日は除外対象外の後続工程も対象。
    counts_for_daily_cap: bool = True
    # 通常日の設備上限は設備が必要な除外対象外の先頭工程で計上する。
    counts_for_resource_cap: bool = True
    # 出荷前後のどちらか一方で標準作業日を指定する。両方未指定なら従来の出荷期限を適用する。
    standard_offset_days_before: int | None = None
    standard_offset_days_after: int | None = None
    standard_day_idx: int | None = None
    duration_days: int = 1
    # 実行可能な作業者ID一覧（スキルマップ＋オーダー指定作業者で絞り込み済み）。
    eligible_worker_ids: list[int] = field(default_factory=list)
    # 教育対象などで優先的に割り当てる作業者ID集合（eligible_worker_idsの部分集合）。
    priority_worker_ids: set[int] = field(default_factory=set)
    # 製品×工程区分に設備候補が登録されているか。区分未指定の既存工程は工程候補を参照する。
    requires_resource: bool = False
    # 実行可能な設備・治具リソースID一覧（単体指定とグループ展開を重複除去して保持）。
    eligible_resource_ids: list[int] = field(default_factory=list)
    # 計画期間内の最早着手稼働日インデックス（0以上）。
    release_day_idx: int = 0
    # 工程の許可曜日（日曜0～土曜6）。Noneは制限なし。
    allowed_weekdays: list[int] | None = None
    # 工程終了直後に許容する最大連休日数（拠点休日と担当作業者の休みを含む）。Noneは制限なし。
    max_holidays_after: int | None = None
    # 検査成績書納期から求めた対象工程の完了期限（拡張稼働日インデックス）。
    deadline_day_idx: int | None = None
    lock: DayLock | None = None
    hint: DayLock | None = None
    # 最低1人で配置できるが、目標人数に足りない分をSOFT違反にする。
    required_worker_count: int = 1

    @property
    def is_post_shipment(self) -> bool:
        """出荷後の目安を指定した工程だけを出荷期限の対象から外す。"""
        return self.standard_offset_days_after is not None

    @property
    def group_key(self) -> GroupKey:
        """同一オーダーの工程区分を識別する。区分未設定の工程は個別に数える。"""
        if self.process_group_id is not None:
            return ("group", self.order_id, self.process_group_id)
        return ("task", self.id)


@dataclass
class DayDependency:
    """同一オーダー内の隣接工程の順序と稼働日間隔制約。"""

    pred: int
    succ: int
    # 前工程の終了稼働日から次工程の開始稼働日までの最小・最大稼働日間隔。
    min_lag_days: int = 0
    max_lag_days: int | None = None


@dataclass
class DayProblem:
    """日次バケット計算・検証・手動編集で共用する問題定義。"""

    horizon_start: datetime
    horizon_end: datetime
    tz: str
    # 計画期間内の稼働日一覧（インデックス 0 .. num_days-1）。
    working_days: list[date]
    # 計画期間の前後バッファを含む拡張稼働日（日付→拡張インデックス。計画初日の稼働日が0）。
    date_to_ext_idx: dict[date, int]
    ext_idx_to_date: dict[int, date]
    workers: dict[int, DayWorker]
    orders: dict[int, DayOrder]
    tasks: dict[int, DayTask]
    dependencies: list[DayDependency] = field(default_factory=list)
    weights: dict[str, int] = field(default_factory=dict)
    # 後続バッファの最終日。作業者の出勤日が後続バッファ内に存在しない場合の連続休業日数算出に使う。
    buffer_end_date: date | None = None
    # 拠点に属する未削除の設備・治具リソース（リソースID → DayResource）。
    resources: dict[int, DayResource] = field(default_factory=dict)
    # オーダー納期遅れ（出荷日−1稼働日超）をHARD制約にするか（FalseはSOFT減点評価）。
    lateness_hard: bool = False
    # 工程を固める対象とする基準日からの稼働日数範囲（0は無効）。
    grouping_range_days: int = 0

    @property
    def num_days(self) -> int:
        return len(self.working_days)

    # 指定作業者が終了稼働日 end_day に作業を終えた直後に続く連休日数を返す（算出不可時はNone）。
    def worker_holidays_after(self, worker_id: int, end_day: int) -> int | None:
        worker = self.workers.get(worker_id)
        end_date = self.ext_idx_to_date.get(end_day)
        if worker is None or end_date is None or not worker.available_dates:
            return None
        # end_date より後で最初に出勤可能な日を探し、間の暦休日数を求める。
        idx = bisect_right(worker.available_dates, end_date)
        if idx < len(worker.available_dates):
            return max(0, (worker.available_dates[idx] - end_date).days - 1)
        # 後続バッファ末尾まで出勤日がない場合は、バッファ末尾まで連続休業とみなす。
        if self.buffer_end_date is not None and self.buffer_end_date > end_date:
            return (self.buffer_end_date - end_date).days
        return None

    # 稼働日インデックスからDB保存用の開始日時（当日 00:00:00）を返す。
    def day_to_start_dt(self, day_idx: int) -> datetime:
        d = self.ext_idx_to_date[day_idx]
        return datetime.combine(d, time(0, 0))

    # 終了稼働日インデックス（閉区間）からDB保存用の終了日時（翌日 00:00:00）を返す。
    def day_to_end_dt(self, end_day_idx: int) -> datetime:
        d = self.ext_idx_to_date[end_day_idx] + timedelta(days=1)
        return datetime.combine(d, time(0, 0))

    # DBの開始日時を稼働日インデックスへ変換する。非稼働日の場合はNoneを返す。
    def dt_to_day_idx(self, dt: datetime) -> int | None:
        return self.date_to_ext_idx.get(dt.date())

    # DBの終了日時（翌日00:00など半開区間）を終了稼働日インデックス（閉区間）へ変換する。
    def end_dt_to_day_idx(self, dt: datetime) -> int | None:
        # 00:00:00ちょうどは前日の終了を表すため1秒戻して日付を求める。
        end_date = (dt - timedelta(seconds=1)).date() if dt.time() == time(0, 0) else dt.date()
        return self.date_to_ext_idx.get(end_date)

    # 指定した稼働日インデックスを 'MM/DD' 形式で返す。
    def fmt_day(self, day_idx: int) -> str:
        d = self.ext_idx_to_date.get(day_idx)
        return d.strftime("%m/%d") if d else f"稼働日#{day_idx}"
