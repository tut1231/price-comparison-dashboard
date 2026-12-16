import math
import re
from typing import Any

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st
from thefuzz import fuzz

from B2C_scrapers.books import search_books_links
from B2C_scrapers.momo import search_momo
from B2C_scrapers.PChome import search_pchome
from B2C_scrapers.yahoo import search_yahoo

PLATFORMS = [
    "PChome 24h 購物",
    "博客來",
    "Yahoo 奇摩購物中心",
    "momo 購物網",
]

COLUMNS = [
    "商品圖片",
    "商品品名",
    "通路名稱",
    "原始定價",
    "折後售價",
    "折扣率",
    "商品連結",
]

MAX_SLIDER_BUDGET = 300000
NON_FATAL_ERRORS = (OSError, RuntimeError, ValueError, KeyError, TypeError)

# 設定 Matplotlib 中文字型（依作業系統自動備援）
plt.rcParams["font.sans-serif"] = [
    "Microsoft JhengHei",
    "PingFang TC",
    "Arial Unicode MS",
    "DejaVu Sans",
]
plt.rcParams["axes.unicode_minus"] = False

# 1. 頁面設定（需放在最前面）
st.set_page_config(
    page_title="price-comparison-dashboard",
    page_icon="🛒",
    layout="wide",
)


def _to_int(value: Any, default: int = 0) -> int:
    """安全地將數值轉為 int，遇到 None 或 NaN 時回傳預設值"""
    if value is None or pd.isna(value):
        return default
    return int(float(value))


def _to_float_or_nan(value: Any) -> float:
    """安全地將數值轉為 float，無效或空值時回傳 math.nan"""
    if value is None or pd.isna(value):
        return math.nan
    try:
        return float(value)
    except (ValueError, TypeError):
        return math.nan


def _to_str_dict(raw: dict[Any, Any]) -> dict[str, Any]:
    """將 dict[Hashable, Any] 明確轉為 dict[str, Any]"""
    return {str(k): v for k, v in raw.items()}


def _pick_series(df: pd.DataFrame, candidates: list[str], default: Any) -> pd.Series:
    for col in candidates:
        if col in df.columns:
            return pd.Series(df[col], index=df.index)
    return pd.Series([default] * len(df), index=df.index)


def _clean_product_title(title: str) -> str:
    """消除【限時下殺】、【公司貨】等促銷括號贅字，保留核心品牌與規格型號"""
    text = str(title or "")
    text = re.sub(r"【[^】]*】", " ", text)
    text = re.sub(r"\[[^]]*]", " ", text)
    text = re.sub(r"[★☆◆●※/｜|()（）]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _extract_model_tokens(title: str) -> list[str]:
    """從商品名稱中萃取出英數字混合型號（例如 EM-2115、S3607AA、RTX5060）"""
    cleaned = _clean_product_title(title)
    tokens = re.findall(r"\b[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\b", cleaned)
    return [t for t in tokens if len(t) >= 4 and re.search(r"[A-Za-z]", t) and re.search(r"\d", t)]


def _build_compare_search_query(title: str) -> str:
    """為單品跨平台補搜建立最精準的查詢字串（優先使用型號代碼，其次使用清理後品名）"""
    models = _extract_model_tokens(title)
    if models:
        models_sorted = sorted(models, key=lambda x: ("-" in x, len(x)), reverse=True)
        return models_sorted[0]
    cleaned = _clean_product_title(title)
    return cleaned[:25].strip()


def _normalize_platform_data(raw_data: Any, platform_name: str) -> pd.DataFrame:
    """將各平台爬蟲回傳結果轉成統一欄位格式。

    若無有效原價（或原價 <= 售價），『原始定價』與『折扣率』皆保留為 NaN（顯示為「—」）。
    """
    if raw_data is None:
        return pd.DataFrame(columns=COLUMNS)

    df = raw_data if isinstance(raw_data, pd.DataFrame) else pd.DataFrame(raw_data)
    if df.empty:
        return pd.DataFrame(columns=COLUMNS)

    sale_raw_list = [
        _to_float_or_nan(v)
        for v in _pick_series(df, ["折後售價", "售價", "P", "Price", "sale_price"], math.nan)
    ]
    sale_list = [v if not math.isnan(v) and v > 0 else math.nan for v in sale_raw_list]

    orig_raw_list = [
        _to_float_or_nan(v)
        for v in _pick_series(df, ["原始定價", "原價", "M", "OriginPrice", "orig_price"], math.nan)
    ]
    has_valid_orig = [
        not math.isnan(orig_raw_list[i])
        and orig_raw_list[i] > 0
        and (math.isnan(sale_list[i]) or orig_raw_list[i] > sale_list[i])
        for i in range(len(orig_raw_list))
    ]
    orig_list = [
        orig_raw_list[i] if has_valid_orig[i] else math.nan for i in range(len(orig_raw_list))
    ]

    has_discount_col = any(col in df.columns for col in ["折扣率", "折扣(%)"])
    if has_discount_col:
        raw_disc_list = [
            _to_float_or_nan(v) for v in _pick_series(df, ["折扣率", "折扣(%)"], math.nan)
        ]
        disc_list = [
            raw_disc_list[i]
            if (has_valid_orig[i] and not math.isnan(raw_disc_list[i]) and raw_disc_list[i] > 0)
            else math.nan
            for i in range(len(raw_disc_list))
        ]
    else:
        disc_list = []
        for i in range(len(sale_list)):
            s_val = sale_list[i]
            o_val = orig_list[i]
            if (
                has_valid_orig[i]
                and not math.isnan(s_val)
                and not math.isnan(o_val)
                and o_val > s_val
            ):
                disc_list.append(round((o_val - s_val) / o_val * 100, 1))
            else:
                disc_list.append(math.nan)

    normalized = pd.DataFrame(
        {
            "商品圖片": _pick_series(df, ["商品圖片", "圖片", "image_url", "image", "img"], ""),
            "商品品名": _pick_series(df, ["商品品名", "品名", "title", "Name"], ""),
            "通路名稱": platform_name,
            "原始定價": pd.Series(orig_list, index=df.index, dtype="float64"),
            "折後售價": pd.Series(sale_list, index=df.index, dtype="float64"),
            "折扣率": pd.Series(disc_list, index=df.index, dtype="float64"),
            "商品連結": _pick_series(df, ["商品連結", "連結", "product_url", "url", "link"], ""),
        }
    )
    return pd.DataFrame(normalized[COLUMNS])


def _title_has_all_words(title: str, keyword: str) -> bool:
    """關鍵字拆成詞，每個詞都出現在品名裡才算符合（不分大小寫）"""
    text = title.lower()
    return all(word in text for word in keyword.lower().split())


@st.cache_data(ttl="1h", show_spinner=False)
def _cached_comparison_data(
    query_keyword: str,
    platforms: tuple[str, ...],
) -> pd.DataFrame:
    """實際負責抓取與快取多平台資料的底層函式"""
    clean_kw = " ".join((query_keyword or "").split())
    if not clean_kw or not platforms:
        return pd.DataFrame(columns=COLUMNS)

    frames: list[pd.DataFrame] = []

    if "PChome 24h 購物" in platforms:
        try:
            raw_pchome = search_pchome(clean_kw, page=1, max_pages=3)
            pchome_df = _normalize_platform_data(raw_pchome, "PChome 24h 購物")
            if not pchome_df.empty:
                frames.append(pchome_df)
        except NON_FATAL_ERRORS as e:
            st.warning(f"PChome 24h 購物查詢失敗：{e}")

    if "博客來" in platforms:
        try:
            raw_books = search_books_links(clean_kw, page=1)
            books_df = _normalize_platform_data(raw_books, "博客來")
            if not books_df.empty:
                frames.append(books_df)
        except NON_FATAL_ERRORS as e:
            st.warning(f"博客來查詢失敗：{e}")

    if "Yahoo 奇摩購物中心" in platforms:
        try:
            raw_yahoo = search_yahoo(clean_kw, page=1, sort="price", keyword_filter=False)
            yahoo_df = _normalize_platform_data(raw_yahoo, "Yahoo 奇摩購物中心")
            if not yahoo_df.empty:
                frames.append(yahoo_df)
        except NON_FATAL_ERRORS as e:
            st.warning(f"Yahoo 奇摩購物中心查詢失敗：{e}")

    if "momo 購物網" in platforms:
        try:
            raw_momo = search_momo(clean_kw, page=1, max_pages=3)
            momo_df = _normalize_platform_data(raw_momo, "momo 購物網")
            if not momo_df.empty:
                frames.append(momo_df)
        except NON_FATAL_ERRORS as e:
            st.warning(f"momo 購物網查詢失敗：{e}")

    if not frames:
        return pd.DataFrame(columns=COLUMNS)

    merged_df = pd.concat(frames, ignore_index=True)
    matched_df = merged_df[
        merged_df["商品品名"].astype(str).apply(_title_has_all_words, keyword=clean_kw)
    ]
    if matched_df.empty:
        return pd.DataFrame(columns=COLUMNS)
    return matched_df[COLUMNS].reset_index(drop=True)


def fetch_raw_comparison_data(
    query_keyword: str,
    platforms: tuple[str, ...],
) -> pd.DataFrame:
    """對外呼叫入口：顯示單一自訂載入提示，並走快取取得資料"""
    if not query_keyword.strip() or not platforms:
        return pd.DataFrame(columns=COLUMNS)

    with st.spinner(f"正在查詢「{query_keyword.strip()}」比價資料，請稍候..."):
        return _cached_comparison_data(query_keyword, platforms)


def filter_and_sort_data(
    df: pd.DataFrame,
    min_budget: int,
    max_budget: int,
    dynamic_max: int,
    dynamic_min: int,
    sort_option: str,
    keyword: str = "",
) -> pd.DataFrame:
    """在本地端執行雙向預算區間篩選與排序；缺少原價/折扣率的商品在折扣排序時排在最後"""
    if df.empty:
        return pd.DataFrame(columns=COLUMNS)

    records = [_to_str_dict(r) for r in df.to_dict("records")]
    is_full_range = min_budget <= dynamic_min and max_budget >= dynamic_max
    if not is_full_range:
        min_f = float(min_budget)
        max_f = float(max_budget)
        records = [
            r
            for r in records
            if not math.isnan(_to_float_or_nan(r.get("折後售價")))
            and min_f <= _to_float_or_nan(r.get("折後售價")) <= max_f
        ]

    if not records:
        return pd.DataFrame(columns=COLUMNS)

    filtered = pd.DataFrame(records)[COLUMNS]
    filtered["折後售價"] = pd.to_numeric(filtered["折後售價"], errors="coerce")
    filtered["原始定價"] = pd.to_numeric(filtered["原始定價"], errors="coerce")
    filtered["折扣率"] = pd.to_numeric(filtered["折扣率"], errors="coerce")
    filtered["_missing_orig"] = filtered["原始定價"].isna()

    if sort_option == "最相關":
        filtered["_relevance"] = (
            filtered["商品品名"].astype(str).apply(_calc_keyword_relevance, keyword=keyword)
        )
        sorted_df = filtered.sort_values(
            by=["_relevance", "折後售價"],
            ascending=[False, True],
            na_position="last",
        )
    elif sort_option == "最低價格優先":
        sorted_df = filtered.sort_values(
            by=["折後售價", "_missing_orig"],
            ascending=[True, True],
            na_position="last",
        )
    elif sort_option == "價格高到低":
        sorted_df = filtered.sort_values(
            by=["折後售價", "_missing_orig"],
            ascending=[False, True],
            na_position="last",
        )
    elif sort_option == "折扣深度優先":
        sorted_df = filtered.sort_values(
            by=["_missing_orig", "折扣率", "折後售價"],
            ascending=[True, False, True],
            na_position="last",
        )
    else:
        sorted_df = filtered

    return pd.DataFrame(sorted_df[COLUMNS]).reset_index(drop=True)


def _calc_dynamic_budget_bounds(df: pd.DataFrame) -> tuple[int, int, int]:
    """依據查詢結果動態計算價格滑桿的 (下限, 上限, step 刻度)"""
    if df.empty or "折後售價" not in df.columns:
        return 0, MAX_SLIDER_BUDGET, 1000

    prices = pd.to_numeric(df["折後售價"], errors="coerce").dropna()
    valid_prices = prices[prices > 0]
    if valid_prices.empty:
        return 0, MAX_SLIDER_BUDGET, 1000

    raw_min = float(valid_prices.min())
    raw_max = float(valid_prices.max())

    # 避免 min == max 導致 Streamlit st.slider 報錯（min_value 必須小於 max_value）
    if raw_min >= raw_max:
        lower = max(0, int(math.floor(raw_min / 100) * 100))
        upper = lower + 500
        return lower, upper, 50

    # 依價格跨度決定合適的 step 與取整單位
    span = raw_max - raw_min
    if span <= 2000:
        step = 50
        unit = 50
    elif span <= 10000:
        step = 100
        unit = 100
    elif span <= 50000:
        step = 500
        unit = 500
    elif span <= 200000:
        step = 1000
        unit = 1000
    else:
        step = 5000
        unit = 5000

    lower = 0 if raw_min <= unit else int(math.floor(raw_min / unit) * unit)
    upper = int(math.ceil(raw_max / unit) * unit)
    if upper <= lower:
        upper = lower + step

    return lower, upper, int(step)


def _calc_keyword_relevance(title: str, keyword: str) -> int:
    """計算商品品名與搜尋關鍵字的相關度分數（0~100），供「最相關」排序使用"""
    clean_title = _clean_product_title(title).lower()
    clean_kw = _clean_product_title(keyword).lower()
    if not clean_title or not clean_kw:
        return 0

    exact_bonus = 20 if clean_kw in clean_title else 0
    pos = clean_title.find(clean_kw)
    pos_bonus = max(0, 10 - pos // 5) if pos >= 0 else 0

    set_score = fuzz.token_set_ratio(clean_kw, clean_title)
    partial_score = fuzz.partial_ratio(clean_kw, clean_title)
    base_score = round(set_score * 0.65 + partial_score * 0.35)

    return min(100, base_score + exact_bonus + pos_bonus)


def match_similar_products(
    df: pd.DataFrame,
    target_item: dict[str, Any],
    threshold: int = 70,
) -> pd.DataFrame:
    """使用型號關鍵詞＋thefuzz 計算品名相似度，找出跨平台同款商品並依價格升冪排序"""
    if df.empty:
        return pd.DataFrame(columns=COLUMNS + ["相似度"])

    target_title = str(target_item.get("商品品名", ""))
    target_clean = _clean_product_title(target_title).lower()
    target_models = [m.lower() for m in _extract_model_tokens(target_title)]
    target_url = str(target_item.get("商品連結", "")).strip()

    matched_rows: list[dict[str, Any]] = []
    for raw_row in df.to_dict("records"):
        row = _to_str_dict(raw_row)
        cand_title = str(row.get("商品品名", ""))
        cand_clean = _clean_product_title(cand_title).lower()
        cand_url = str(row.get("商品連結", "")).strip()

        if target_url and cand_url == target_url:
            score = 100
        else:
            set_score = fuzz.token_set_ratio(target_clean, cand_clean)
            partial_score = fuzz.partial_ratio(target_clean, cand_clean)
            score = round(set_score * 0.75 + partial_score * 0.25)

            if target_models and any(m in cand_clean for m in target_models):
                score = max(score, 88)

        if score >= threshold:
            item_dict = dict(row)
            item_dict["相似度"] = int(score)
            matched_rows.append(item_dict)

    if not matched_rows:
        return pd.DataFrame(columns=COLUMNS + ["相似度"])

    matched_df = pd.DataFrame(matched_rows)
    matched_df["折後售價"] = pd.to_numeric(matched_df["折後售價"], errors="coerce")
    sorted_matched = matched_df.sort_values(
        by=["折後售價", "相似度"], ascending=[True, False], na_position="last"
    )
    return pd.DataFrame(sorted_matched).reset_index(drop=True)


def build_single_product_diff_chart(matched_df: pd.DataFrame) -> plt.Figure:
    """繪製同款商品各通路價格對比圖（含全網最低價基準線與價差百分比標註）"""
    fig, ax = plt.subplots(figsize=(10, 4.2))

    plot_records = [_to_str_dict(r) for r in matched_df.head(8).to_dict("records")]
    prices: list[float] = [
        0.0
        if math.isnan(_to_float_or_nan(r.get("折後售價")))
        else _to_float_or_nan(r.get("折後售價"))
        for r in plot_records
    ]
    min_price = min(prices) if prices else 0.0
    max_p = max(prices) if prices else 0.0

    labels = [
        f"{r.get('通路名稱', '')}\n{str(r.get('商品品名', ''))[:12]}..." for r in plot_records
    ]
    colors = ["#10B981" if p == min_price else "#3B82F6" for p in prices]

    bars = ax.bar(range(len(labels)), prices, color=colors, width=0.52, zorder=2)
    ax.set_xticks(range(len(labels)))
    ax.set_xticklabels(labels, fontsize=9)
    ax.set_ylabel("折後售價（元）")
    ax.set_title("同款商品各平台價格與最低價基準線對比", pad=28)
    ax.grid(axis="y", linestyle="--", alpha=0.4, zorder=0)

    if min_price > 0:
        ax.axhline(
            min_price,
            color="#EF4444",
            linestyle="--",
            linewidth=1.2,
            alpha=0.75,
            zorder=1,
            label=f"全網最低基準線：${int(min_price):,}",
        )
        ax.legend(
            loc="lower right",
            bbox_to_anchor=(1.0, 1.02),
            frameon=True,
        )

    if max_p > 0:
        ax.set_ylim(0, max_p * 1.25)

    text_offset = max_p * 0.025 if max_p > 0 else 2.0
    for bar, val in zip(bars, prices):
        if 0 < min_price < val:
            diff_pct = (val - min_price) / min_price * 100
            tag = f"${int(val):,}\n(+{diff_pct:.1f}%)"
        else:
            tag = f"${int(val):,}\n(最低價)"
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            val + text_offset,
            tag,
            ha="center",
            va="bottom",
            fontsize=8.5,
            fontweight="bold",
            zorder=3,
            bbox={
                "boxstyle": "round,pad=0.15",
                "facecolor": "white",
                "edgecolor": "none",
                "alpha": 0.85,
            },
        )

    fig.tight_layout()
    return fig


def render_kpi_summary(df: pd.DataFrame) -> None:
    """顯示頂部比價摘要指標"""
    records = [_to_str_dict(r) for r in df.to_dict("records")]
    prices = [
        p for p in (_to_float_or_nan(r.get("折後售價")) for r in records) if not math.isnan(p)
    ]
    discounts = [
        d for d in (_to_float_or_nan(r.get("折扣率")) for r in records) if not math.isnan(d)
    ]

    min_price = int(min(prices)) if prices else 0
    avg_price = int(sum(prices) / len(prices)) if prices else 0
    max_discount_text = f"{max(discounts):.1f}%" if discounts else "—"

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("符合商品數", f"{len(df)} 筆")
    c2.metric("全網最低價", f"${min_price:,}")
    c3.metric("平均折後價", f"${avg_price:,}")
    c4.metric("最高折扣率", max_discount_text)


def render_biggo_feebee_cards(
    df: pd.DataFrame,
    min_price: float,
    cols_per_row: int = 2,
    key_prefix: str = "list",
    show_compare_btn: bool = True,
) -> None:
    """以卡片網格呈現比價結果，支援『前往購買』與『與其他平台比對』雙按鈕"""
    if df.empty:
        return

    records = [_to_str_dict(r) for r in df.to_dict("records")]

    for start_idx in range(0, len(records), cols_per_row):
        row_slice = records[start_idx : start_idx + cols_per_row]
        cols = st.columns(cols_per_row)

        for offset, (col, item) in enumerate(zip(cols, row_slice)):
            card_idx = start_idx + offset
            sale_val = _to_float_or_nan(item.get("折後售價"))
            orig_val = _to_float_or_nan(item.get("原始定價"))
            disc_val = _to_float_or_nan(item.get("折扣率"))

            sim_raw = item.get("相似度")
            has_sim = sim_raw is not None and not pd.isna(sim_raw)
            sim_int = _to_int(sim_raw) if has_sim else 0

            img_url = str(item.get("商品圖片", "") or "").strip()
            platform = str(item.get("通路名稱", "") or "")
            title = str(item.get("商品品名", "") or "")
            url = str(item.get("商品連結", "") or "").strip()

            has_orig = not math.isnan(orig_val) and orig_val > 0
            has_disc = has_orig and not math.isnan(disc_val) and disc_val > 0
            is_lowest = (
                not math.isnan(min_price) and not math.isnan(sale_val) and sale_val == min_price
            )

            with col, st.container(border=True):
                if img_url.startswith("http"):
                    try:
                        st.image(img_url, width=180)
                    except NON_FATAL_ERRORS:
                        st.caption("圖片載入失敗")
                else:
                    st.caption("無商品圖片")

                badges: list[str] = []
                if is_lowest:
                    badges.append("🏷️ **目前最低價**")
                if has_disc:
                    badges.append(f"🔥 **省 {disc_val:.1f}%**")
                if has_sim:
                    badges.append(f"🎯 **規格相似度 {sim_int}%**")
                if badges:
                    st.markdown(" ".join(badges))

                st.markdown(f"**{title}**")
                st.caption(f"通路：{platform}")

                sale_text = f"${int(sale_val):,}" if not math.isnan(sale_val) else "—"
                orig_text = f"原價 ${int(orig_val):,}" if has_orig else "原價 —"
                disc_text = f"折扣率 {disc_val:.1f}%" if has_disc else "折扣率 —"

                st.markdown(f"### {sale_text}")
                st.caption(f"{orig_text}｜{disc_text}")

                if show_compare_btn:
                    btn_buy, btn_cmp = st.columns(2)
                    with btn_buy:
                        if url.startswith("http"):
                            st.link_button("前往購買", url, use_container_width=True)
                    with btn_cmp:
                        if st.button(
                            "🔍 與其他平台比對",
                            key=f"{key_prefix}_cmp_{card_idx}_{url}",
                            use_container_width=True,
                        ):
                            st.session_state.selected_compare_item = item
                            st.rerun()
                elif url.startswith("http"):
                    st.link_button("前往購買", url, use_container_width=True)


def render_single_product_comparison_view(
    all_df: pd.DataFrame,
    target_item: dict[str, Any],
    platforms: tuple[str, ...],
) -> None:
    """點選『與其他平台比對』後的專屬視圖：自動提取型號向各平台補搜並呈現同款價差"""
    target_title = str(target_item.get("商品品名", ""))
    model_query = _build_compare_search_query(target_title)

    top_left, top_right = st.columns([1, 3], vertical_alignment="center")
    with top_left:
        if st.button("← 返回全部商品列表", type="primary", use_container_width=True):
            st.session_state.selected_compare_item = None
            st.rerun()
    with top_right:
        sim_threshold = _to_int(
            st.slider(
                label="同款商品相似度（%）",
                min_value=50,
                max_value=95,
                value=70,
                step=5,
                help="數值越高代表商品名稱必須越相近才會被視為同款；若找不到他平台商品可適度調低。",
            ),
            default=70,
        )

    extra_df = pd.DataFrame(columns=COLUMNS)
    if model_query:
        with st.spinner(f"正在跨平台搜尋型號「{model_query}」的同款商品..."):
            extra_df = _cached_comparison_data(model_query, platforms)

    combined_pool = pd.DataFrame(pd.concat([all_df, extra_df], ignore_index=True))
    if not combined_pool.empty:
        dedup_df = combined_pool.drop_duplicates(
            subset=["通路名稱", "商品連結", "商品品名"], keep="first"
        )
        combined_pool = pd.DataFrame(dedup_df).reset_index(drop=True)

    with st.container(border=True):
        info_img, info_txt = st.columns([1, 4], vertical_alignment="center")
        with info_img:
            t_img = str(target_item.get("商品圖片", "") or "").strip()
            if t_img.startswith("http"):
                st.image(t_img, width=140)
        with info_txt:
            st.subheader(target_title)
            base_sale = _to_float_or_nan(target_item.get("折後售價"))
            base_sale_text = f"${int(base_sale):,}" if not math.isnan(base_sale) else "—"
            st.write(
                f"基準通路：**{target_item.get('通路名稱', '')}** ｜ 基準售價：**{base_sale_text}**"
            )

    matched_df = match_similar_products(
        df=combined_pool,
        target_item=target_item,
        threshold=sim_threshold,
    )

    # 同步套用目前雙向預算區間與排序設定
    budget_range = st.session_state.get("budget_range_slider")
    sort_option = str(st.session_state.get("sort_by_select") or "最低價格優先")
    if not matched_df.empty and isinstance(budget_range, tuple) and len(budget_range) == 2:
        min_limit, max_limit = float(budget_range[0]), float(budget_range[1])
        matched_df = matched_df[
            matched_df["折後售價"].notna()
            & (matched_df["折後售價"] >= min_limit)
            & (matched_df["折後售價"] <= max_limit)
        ].reset_index(drop=True)

    if not matched_df.empty and sort_option == "折扣深度優先":
        matched_df["_missing_orig"] = matched_df["原始定價"].isna()
        matched_df = (
            matched_df.sort_values(
                by=["_missing_orig", "折扣率", "折後售價"],
                ascending=[True, False, True],
                na_position="last",
            )
            .drop(columns=["_missing_orig"])
            .reset_index(drop=True)
        )

    if matched_df.empty:
        st.warning("目前門檻或價格區間下找不到其他相似商品，請試著調低相似度門檻或放寬價格區間。")
        return

    matched_records = [_to_str_dict(r) for r in matched_df.to_dict("records")]
    prices = [
        p
        for p in (_to_float_or_nan(r.get("折後售價")) for r in matched_records)
        if not math.isnan(p)
    ]
    min_p = int(min(prices)) if prices else 0
    max_p = int(max(prices)) if prices else 0
    spread = max_p - min_p
    spread_pct = (spread / min_p * 100) if min_p > 0 else 0.0
    platform_cnt = len({str(r.get("通路名稱", "")) for r in matched_records if r.get("通路名稱")})

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("比對到同款商品", f"{len(matched_df)} 筆（跨 {platform_cnt} 通路）")
    k2.metric("同款全網最低價", f"${min_p:,}")
    k3.metric("同款最高報價", f"${max_p:,}")
    k4.metric(
        "最大價差幅度",
        f"${spread:,}",
        delta=f"+{spread_pct:.1f}%",
        delta_color="inverse",
    )

    st.subheader("📊 各通路同款商品價差對比圖")
    fig = build_single_product_diff_chart(matched_df)
    st.pyplot(fig, use_container_width=True)
    plt.close(fig)

    st.subheader("🏪 各平台同款商品報價明細")
    render_biggo_feebee_cards(
        matched_df,
        min_price=float(min_p),
        cols_per_row=2,
        key_prefix="single_cmp",
        show_compare_btn=False,
    )


def _on_page_input_change(total_pages: int) -> None:
    """當使用者手動在數字框輸入頁數並送出時同步更新 card_page"""
    raw_val = st.session_state.get("card_page_input", 1)
    safe_page = max(1, min(_to_int(raw_val, default=1), total_pages))
    st.session_state.card_page = safe_page


def _get_pagination_tokens(current_page: int, total_pages: int) -> list[int | str]:
    """產生類似 [1, 2, 3, 4, 5, 6, '...', 11] 的分頁按鈕序列"""
    if total_pages <= 8:
        return list(range(1, total_pages + 1))

    if current_page <= 5:
        return [1, 2, 3, 4, 5, 6, "...", total_pages]
    if current_page >= total_pages - 4:
        return [
            1,
            "...",
            total_pages - 5,
            total_pages - 4,
            total_pages - 3,
            total_pages - 2,
            total_pages - 1,
            total_pages,
        ]
    return [
        1,
        "...",
        current_page - 1,
        current_page,
        current_page + 1,
        "...",
        total_pages,
    ]


def _render_pagination_bar(total_pages: int, key_prefix: str) -> None:
    """渲染水平置中的電商風格分頁按鈕列（< 1 2 3 4 5 6 ... 11 >）"""
    if total_pages <= 1:
        return

    current_page = _to_int(st.session_state.get("card_page", 1), default=1)
    tokens = _get_pagination_tokens(current_page, total_pages)

    num_controls = len(tokens) + 2
    col_widths = [2.5] + [0.65] * num_controls + [2.5]
    cols = st.columns(col_widths, vertical_alignment="center")

    with cols[1]:
        if st.button(
            "‹",
            key=f"{key_prefix}_prev",
            disabled=(current_page <= 1),
            use_container_width=True,
        ):
            st.session_state.card_page = max(1, current_page - 1)
            st.rerun()

    for idx, token in enumerate(tokens, start=2):
        with cols[idx]:
            if token == "...":
                st.markdown(
                    "<div style='text-align:center; color:#888; padding-top:4px;'>...</div>",
                    unsafe_allow_html=True,
                )
            else:
                token_page = _to_int(token, default=1)
                is_active = token_page == current_page
                if st.button(
                    str(token_page),
                    key=f"{key_prefix}_page_{token_page}",
                    type="primary" if is_active else "secondary",
                    use_container_width=True,
                ):
                    st.session_state.card_page = max(1, min(token_page, total_pages))
                    st.rerun()

    with cols[-2]:
        if st.button(
            "›",
            key=f"{key_prefix}_next",
            disabled=(current_page >= total_pages),
            use_container_width=True,
        ):
            st.session_state.card_page = min(total_pages, current_page + 1)
            st.rerun()


def render_paginated_cards(df: pd.DataFrame, cols_per_row: int = 2) -> None:
    """提供每頁筆數切換、手動輸入頁數，並在卡片上下各放一排水平頁碼列"""
    if df.empty:
        return

    total_items = len(df)
    records = [_to_str_dict(r) for r in df.to_dict("records")]
    prices = [
        p for p in (_to_float_or_nan(r.get("折後售價")) for r in records) if not math.isnan(p)
    ]
    min_price = min(prices) if prices else math.nan

    ctrl_left, ctrl_mid, ctrl_right = st.columns([1, 1, 2], vertical_alignment="bottom")
    with ctrl_left:
        page_size = _to_int(
            st.selectbox(
                label="每頁顯示筆數",
                options=[12, 24, 36],
                index=0,
                key="card_page_size",
            ),
            default=12,
        )

    total_pages = max(1, math.ceil(total_items / page_size))

    current_page = _to_int(st.session_state.get("card_page", 1), default=1)
    current_page = min(current_page, total_pages)
    current_page = max(current_page, 1)
    st.session_state.card_page = current_page
    st.session_state.card_page_input = current_page

    with ctrl_mid:
        st.number_input(
            label=f"前往指定頁數（1 ~ {total_pages}）",
            min_value=1,
            max_value=total_pages,
            step=1,
            key="card_page_input",
            on_change=_on_page_input_change,
            args=(total_pages,),
        )

    start_idx = (current_page - 1) * page_size
    end_idx = start_idx + page_size
    page_df = pd.DataFrame(df.iloc[start_idx:end_idx])

    with ctrl_right:
        st.caption(
            f"目前顯示第 {start_idx + 1} ～ {min(end_idx, total_items)} 筆"
            f"（共 {total_items} 筆｜第 {current_page} / {total_pages} 頁）"
        )

    _render_pagination_bar(total_pages, key_prefix="top_cards")
    st.write("")

    render_biggo_feebee_cards(
        page_df,
        min_price=min_price,
        cols_per_row=cols_per_row,
        key_prefix=f"p{current_page}",
        show_compare_btn=True,
    )

    st.write("")
    _render_pagination_bar(total_pages, key_prefix="bottom_cards")


# 2. 標題與四大電商通路說明（右側放重新抓取按鈕）
title_col, refresh_col = st.columns([5, 1], vertical_alignment="bottom")
with title_col:
    st.title("🛒跨電商平台商品比價、折扣深度分析與促銷價差儀表板")
    st.caption(f"支援通路：{'、'.join(PLATFORMS)}")
with refresh_col:
    if st.button("🔄 重新抓取最新價格", use_container_width=True):
        st.cache_data.clear()
        st.toast("已清除快取，正在重新抓取最新價格...")
        st.rerun()

# 3. 搜尋關鍵字與平台篩選
keyword = st.text_input(
    label="商品名稱 / 型號關鍵字",
    placeholder="請輸入商品名稱、型號",
)
clean_keyword = (keyword or "").strip()

selected_platforms = st.multiselect(
    label="比價電商平台",
    options=PLATFORMS,
    default=PLATFORMS,
)

# 只有「搜尋關鍵字」改變時，才退出單品比對模式並重設分頁
if st.session_state.get("last_search_keyword") != clean_keyword:
    st.session_state.last_search_keyword = clean_keyword
    st.session_state.card_page = 1
    st.session_state.selected_compare_item = None

# 先取得原始查詢資料（走快取），以動態決定價格滑桿上下限
raw_df = fetch_raw_comparison_data(
    query_keyword=clean_keyword,
    platforms=tuple(selected_platforms),
)
dynamic_min, dynamic_max, slider_step = _calc_dynamic_budget_bounds(raw_df)

range_context = (clean_keyword, tuple(selected_platforms), dynamic_min, dynamic_max)
if st.session_state.get("last_range_context") != range_context:
    st.session_state.last_range_context = range_context
    st.session_state.budget_range_slider = (dynamic_min, dynamic_max)

# 4. 雙向價格區間滑桿與排序選單
price_col, col_sort = st.columns([2, 1])
with price_col:
    min_budget, max_budget = st.slider(
        label=f"請選擇商品價格區間（元｜範圍 ${dynamic_min:,} ~ ${dynamic_max:,}）",
        min_value=dynamic_min,
        max_value=dynamic_max,
        value=(dynamic_min, dynamic_max),
        step=slider_step,
        key="budget_range_slider",
    )
with col_sort:
    sort_by = str(
        st.selectbox(
            label="排序方式",
            options=["最相關", "最低價格優先", "價格高到低", "折扣深度優先"],
            key="sort_by_select",
        )
        or "最相關"
    )

current_filter_signature = (tuple(selected_platforms), min_budget, max_budget, sort_by)
if st.session_state.get("last_filter_signature") != current_filter_signature:
    st.session_state.last_filter_signature = current_filter_signature
    st.session_state.card_page = 1

st.divider()

# 5. 本地端依價格區間與排序過濾
result_df = filter_and_sort_data(
    df=raw_df,
    min_budget=min_budget,
    max_budget=max_budget,
    dynamic_max=dynamic_max,
    dynamic_min=dynamic_min,
    sort_option=sort_by,
    keyword=clean_keyword,
)

# 6. 比價結果呈現區
section_title = f"📋 「{clean_keyword}」比價結果" if clean_keyword else "📋 比價結果"
st.header(section_title, divider="gray")
st.caption("※ 價格與折扣率依各通路公開標價計算，實際滿額折抵、折價券與回饋點數以商品頁結帳為準。")

if not clean_keyword:
    st.caption("請輸入商品名稱或型號關鍵字開始查詢。")
elif not selected_platforms:
    st.warning("請至少勾選一個電商平台。")
elif st.session_state.get("selected_compare_item") is not None:
    render_single_product_comparison_view(
        all_df=result_df,
        target_item=st.session_state.selected_compare_item,
        platforms=tuple(selected_platforms),
    )
elif result_df.empty:
    st.warning(
        f"查無「{clean_keyword}」的比價資料或尚未取得有效回傳"
        f"（平台：{', '.join(selected_platforms)}｜價格區間：${min_budget:,} ~ ${max_budget:,}｜排序：{sort_by}）。"
    )
else:
    render_kpi_summary(result_df)
    st.write("")
    tab_cards, tab_table = st.tabs(["🃏 卡片比價清單", "📊 完整資料表格"])
    with tab_cards:
        render_paginated_cards(result_df, cols_per_row=2)
    with tab_table:
        table_df = result_df.copy()
        table_df["原始定價"] = table_df["原始定價"].apply(
            lambda v: f"${int(v):,}" if pd.notna(v) and float(v) > 0 else "—"
        )
        table_df["折後售價"] = table_df["折後售價"].apply(
            lambda v: f"${int(v):,}" if pd.notna(v) and float(v) > 0 else "—"
        )
        table_df["折扣率"] = table_df["折扣率"].apply(
            lambda v: f"{float(v):.1f}%" if pd.notna(v) and float(v) > 0 else "—"
        )
        st.dataframe(
            table_df,
            use_container_width=True,
            column_config={
                "商品圖片": st.column_config.ImageColumn("商品圖片", width="small"),
                "商品連結": st.column_config.LinkColumn("商品連結"),
            },
        )
