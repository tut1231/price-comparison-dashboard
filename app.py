import math
import re
from B2C_scrapers.momo import search_momo
from B2C_scrapers.PChome import search_pchome
import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st
from thefuzz import fuzz

# from B2C_scrapers.books import ...
# from B2C_scrapers.Yahoo import ...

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


def _to_int(value, default: int = 0) -> int:
  """安全地將數值轉為 int，遇到 None 或 NaN 時回傳預設值"""
  if value is None or pd.isna(value):
    return default
  return int(float(value))


def _pick_series(df: pd.DataFrame, candidates: list[str], default) -> pd.Series:
  for col in candidates:
    if col in df.columns:
      return df[col]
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
  # 找出長度 >= 4 且同時包含英文字母與數字的型號代碼
  tokens = re.findall(r"\b[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\b", cleaned)
  models = [
      t
      for t in tokens
      if len(t) >= 4
      and re.search(r"[A-Za-z]", t)
      and re.search(r"\d", t)
  ]
  return models


def _build_compare_search_query(title: str) -> str:
  """為單品跨平台補搜建立最精準的查詢字串（優先使用型號代碼，其次使用清理後品名）"""
  models = _extract_model_tokens(title)
  if models:
    # 若有多個型號代碼，優先取帶連字號或最長的核心型號（如 EM-2115）
    models_sorted = sorted(
        models, key=lambda x: ("-" in x, len(x)), reverse=True
    )
    return models_sorted[0]
  cleaned = _clean_product_title(title)
  return cleaned[:25].strip()


def _normalize_platform_data(raw_data, platform_name: str) -> pd.DataFrame:
  """將各平台爬蟲回傳結果轉成統一欄位格式"""
  if raw_data is None:
    return pd.DataFrame(columns=COLUMNS)

  df = raw_data if isinstance(raw_data, pd.DataFrame) else pd.DataFrame(raw_data)
  if df.empty:
    return pd.DataFrame(columns=COLUMNS)

  sale_price = pd.to_numeric(
      _pick_series(df, ["折後售價", "售價", "P", "Price"], 0),
      errors="coerce",
  ).fillna(0)

  orig_price = pd.to_numeric(
      _pick_series(df, ["原始定價", "原價", "M", "OriginPrice"], 0),
      errors="coerce",
  ).fillna(0)
  orig_price = orig_price.where(orig_price > 0, sale_price)

  has_discount_col = any(col in df.columns for col in ["折扣率", "折扣(%)"])
  if has_discount_col:
    discount_rate = pd.to_numeric(
        _pick_series(df, ["折扣率", "折扣(%)"], 0.0),
        errors="coerce",
    ).fillna(0.0)
  else:
    discount_rate = ((orig_price - sale_price) / orig_price * 100).round(1)
    discount_rate = discount_rate.where(orig_price > 0, 0.0)

  normalized = pd.DataFrame({
      "商品圖片": _pick_series(df, ["商品圖片", "圖片", "image", "img"], ""),
      "商品品名": _pick_series(df, ["商品品名", "品名", "Name"], ""),
      "通路名稱": platform_name,
      "原始定價": orig_price,
      "折後售價": sale_price,
      "折扣率": discount_rate,
      "商品連結": _pick_series(df, ["商品連結", "連結", "url"], ""),
  })
  return normalized[COLUMNS]


@st.cache_data(ttl="1h", show_spinner=False)
def _cached_comparison_data(
    query_keyword: str,
    platforms: tuple[str, ...],
) -> pd.DataFrame:
  """實際負責抓取與快取多平台資料的底層函式"""
  clean_kw = query_keyword.strip()
  if not clean_kw or not platforms:
    return pd.DataFrame(columns=COLUMNS)

  frames = []

  if "PChome 24h 購物" in platforms:
    try:
      raw_pchome = search_pchome(clean_kw, page=1, max_pages=3)
      pchome_df = _normalize_platform_data(raw_pchome, "PChome 24h 購物")
      if not pchome_df.empty:
        frames.append(pchome_df)
    except Exception as e:
      st.warning(f"PChome 24h 購物查詢失敗：{e}")

  if "momo 購物網" in platforms:
    try:
      raw_momo = search_momo(clean_kw, page=1, max_pages=3)
      momo_df = _normalize_platform_data(raw_momo, "momo 購物網")
      if not momo_df.empty:
        frames.append(momo_df)
    except Exception as e:
      st.warning(f"momo 購物網查詢失敗：{e}")

  if not frames:
    return pd.DataFrame(columns=COLUMNS)

  merged_df = pd.concat(frames, ignore_index=True)

  title_match = (
      merged_df["商品品名"]
      .astype(str)
      .str.contains(clean_kw, case=False, na=False, regex=False)
  )
  return merged_df[title_match].reset_index(drop=True)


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
    budget_limit: int,
    sort_option: str,
) -> pd.DataFrame:
  """在本地端執行預算篩選與排序；滑桿拉到最大值時視為不設價格上限"""
  if df.empty:
    return pd.DataFrame(columns=COLUMNS)

  filtered = df.copy()
  filtered["折後售價"] = pd.to_numeric(filtered["折後售價"], errors="coerce")
  filtered["折扣率"] = pd.to_numeric(filtered["折扣率"], errors="coerce").fillna(0.0)

  if 0 < budget_limit < MAX_SLIDER_BUDGET:
    filtered = filtered[filtered["折後售價"] <= budget_limit]

  if sort_option == "最低價格優先":
    filtered = filtered.sort_values(
        by="折後售價", ascending=True, na_position="last"
    )
  elif sort_option == "折扣深度優先":
    filtered = filtered.sort_values(
        by="折扣率", ascending=False, na_position="last"
    )

  return filtered.reset_index(drop=True)


def match_similar_products(
    df: pd.DataFrame,
    target_item: dict,
    threshold: int = 70,
) -> pd.DataFrame:
  """使用型號關鍵詞＋thefuzz 計算品名相似度，找出跨平台同款商品並依價格升冪排序"""
  if df.empty:
    return pd.DataFrame(columns=COLUMNS + ["相似度"])

  target_title = str(target_item.get("商品品名", ""))
  target_clean = _clean_product_title(target_title).lower()
  target_models = [m.lower() for m in _extract_model_tokens(target_title)]
  target_url = str(target_item.get("商品連結", "")).strip()

  matched_rows = []
  for _, row in df.iterrows():
    cand_title = str(row.get("商品品名", ""))
    cand_clean = _clean_product_title(cand_title).lower()
    cand_url = str(row.get("商品連結", "")).strip()

    if target_url and cand_url == target_url:
      score = 100
    else:
      # 以 token_set_ratio 為主，避免 momo 長標題裡額外的行銷字眼拉低分數
      set_score = fuzz.token_set_ratio(target_clean, cand_clean)
      partial_score = fuzz.partial_ratio(target_clean, cand_clean)
      score = int(round(set_score * 0.75 + partial_score * 0.25))

      # 若品名中精準命中同一組型號代碼（如 EM-2115），給予型號保底加分
      if target_models and any(m in cand_clean for m in target_models):
        score = max(score, 88)

    if score >= threshold:
      item_dict = row.to_dict()
      item_dict["相似度"] = score
      matched_rows.append(item_dict)

  if not matched_rows:
    return pd.DataFrame(columns=COLUMNS + ["相似度"])

  matched_df = pd.DataFrame(matched_rows)
  matched_df["折後售價"] = pd.to_numeric(matched_df["折後售價"], errors="coerce")
  matched_df = matched_df.sort_values(
      by=["折後售價", "相似度"], ascending=[True, False], na_position="last"
  ).reset_index(drop=True)
  return matched_df


def build_single_product_diff_chart(matched_df: pd.DataFrame) -> plt.Figure:
  """繪製同款商品各通路價格對比圖（含全網最低價基準線與價差百分比標註）"""
  fig, ax = plt.subplots(figsize=(10, 3.8))

  plot_df = matched_df.head(8).copy()
  prices = pd.to_numeric(plot_df["折後售價"], errors="coerce").fillna(0)
  min_price = float(prices.min()) if not prices.empty else 0.0

  labels = [
      f"{row['通路名稱']}\n{str(row['商品品名'])[:12]}..."
      for _, row in plot_df.iterrows()
  ]
  colors = ["#10B981" if p == min_price else "#3B82F6" for p in prices]

  bars = ax.bar(range(len(labels)), prices, color=colors, width=0.52)
  ax.set_xticks(range(len(labels)))
  ax.set_xticklabels(labels, fontsize=9)
  ax.set_ylabel("折後售價（元）")
  ax.set_title("同款商品各平台價格與最低價基準線對比")
  ax.grid(axis="y", linestyle="--", alpha=0.4)

  if min_price > 0:
    ax.axhline(
        min_price,
        color="#EF4444",
        linestyle="--",
        linewidth=1.3,
        label=f"全網最低基準線：${int(min_price):,}",
    )
    ax.legend(loc="upper right")

  max_p = float(prices.max()) if not prices.empty else 0.0
  if max_p > 0:
    ax.set_ylim(0, max_p * 1.22)

  for bar, val in zip(bars, prices):
    if 0 < min_price < val:
      diff_pct = (val - min_price) / min_price * 100
      tag = f"${int(val):,}\n(+{diff_pct:.1f}%)"
    else:
      tag = f"${int(val):,}\n(最低價)"
    ax.text(
        bar.get_x() + bar.get_width() / 2,
        val,
        tag,
        ha="center",
        va="bottom",
        fontsize=8.5,
        fontweight="bold",
    )

  fig.tight_layout()
  return fig


def render_kpi_summary(df: pd.DataFrame) -> None:
  """顯示頂部比價摘要指標"""
  prices = pd.to_numeric(df["折後售價"], errors="coerce").dropna()
  discounts = pd.to_numeric(df["折扣率"], errors="coerce").dropna()

  min_price = _to_int(prices.min()) if not prices.empty else 0
  avg_price = _to_int(prices.mean()) if not prices.empty else 0
  max_discount = float(discounts.max()) if not discounts.empty else 0.0

  c1, c2, c3, c4 = st.columns(4)
  c1.metric("符合商品數", f"{len(df)} 筆")
  c2.metric("全網最低價", f"${min_price:,}")
  c3.metric("平均折後價", f"${avg_price:,}")
  c4.metric("最高折扣率", f"{max_discount:.1f}%")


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

  page_df = df.reset_index(drop=True)

  for start_idx in range(0, len(page_df), cols_per_row):
    row_slice = page_df.iloc[start_idx : start_idx + cols_per_row]
    cols = st.columns(cols_per_row)

    for offset, (col, (_, item)) in enumerate(zip(cols, row_slice.iterrows())):
      card_idx = start_idx + offset
      sale_val = pd.to_numeric(item.get("折後售價"), errors="coerce")
      orig_val = pd.to_numeric(item.get("原始定價"), errors="coerce")
      disc_val = pd.to_numeric(item.get("折扣率"), errors="coerce")
      sim_val = item.get("相似度")
      img_url = str(item.get("商品圖片", "") or "").strip()
      platform = str(item.get("通路名稱", "") or "")
      title = str(item.get("商品品名", "") or "")
      url = str(item.get("商品連結", "") or "").strip()

      is_lowest = (
          pd.notna(min_price) and pd.notna(sale_val) and sale_val == min_price
      )

      with col:
        with st.container(border=True):
          if img_url.startswith("http"):
            try:
              st.image(img_url, width=180)
            except (OSError, RuntimeError, ValueError):
              st.caption("圖片載入失敗")
          else:
            st.caption("無商品圖片")

          badges = []
          if is_lowest:
            badges.append("🏷️ **目前最低價**")
          if pd.notna(disc_val) and float(disc_val) > 0:
            badges.append(f"🔥 **省 {float(disc_val):.1f}%**")
          if sim_val is not None and pd.notna(sim_val):
            badges.append(f"🎯 **規格相似度 {int(sim_val)}%**")
          if badges:
            st.markdown(" ".join(badges))

          st.markdown(f"**{title}**")
          st.caption(f"通路：{platform}")

          sale_text = f"${_to_int(sale_val):,}" if pd.notna(sale_val) else "—"
          orig_text = (
              f"原價 ${_to_int(orig_val):,}"
              if pd.notna(orig_val) and float(orig_val) > 0
              else ""
          )
          st.markdown(f"### {sale_text}")
          if orig_text:
            st.caption(orig_text)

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
                st.session_state.selected_compare_item = item.to_dict()
                st.rerun()
          else:
            if url.startswith("http"):
              st.link_button("前往購買", url, use_container_width=True)


def render_single_product_comparison_view(
    all_df: pd.DataFrame,
    target_item: dict,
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
    sim_threshold = st.slider(
        label="同款規格模糊比對嚴格度（thefuzz 相似度門檻 %）",
        min_value=50,
        max_value=95,
        value=70,
        step=5,
    )

  # 針對萃取出的型號（例如 EM-2115）向各平台補搜，確保不會因為大分類排名靠後而漏掉他平台同款
  extra_df = pd.DataFrame(columns=COLUMNS)
  if model_query:
    with st.spinner(f"正在跨平台搜尋型號「{model_query}」的同款商品..."):
      extra_df = _cached_comparison_data(model_query, platforms)

  combined_pool = pd.concat([all_df, extra_df], ignore_index=True)
  if not combined_pool.empty:
    combined_pool = combined_pool.drop_duplicates(
        subset=["通路名稱", "商品連結", "商品品名"], keep="first"
    ).reset_index(drop=True)

  # 目標商品資訊橫幅
  with st.container(border=True):
    info_img, info_txt = st.columns([1, 4], vertical_alignment="center")
    with info_img:
      t_img = str(target_item.get("商品圖片", "") or "").strip()
      if t_img.startswith("http"):
        st.image(t_img, width=140)
    with info_txt:
      st.caption(f"目前鎖定比對商品型號（自動識別關鍵型號：{model_query}）")
      st.subheader(target_title)
      st.write(
          f"基準通路：**{target_item.get('通路名稱', '')}** ｜ "
          f"基準售價：**${_to_int(target_item.get('折後售價')):,}**"
      )

  matched_df = match_similar_products(
      df=combined_pool,
      target_item=target_item,
      threshold=sim_threshold,
  )

  if matched_df.empty:
    st.warning("目前門檻下找不到其他相似商品，請試著調低上方相似度門檻。")
    return

  prices = pd.to_numeric(matched_df["折後售價"], errors="coerce").dropna()
  min_p = _to_int(prices.min()) if not prices.empty else 0
  max_p = _to_int(prices.max()) if not prices.empty else 0
  spread = max_p - min_p
  spread_pct = (spread / min_p * 100) if min_p > 0 else 0.0
  platform_cnt = matched_df["通路名稱"].nunique()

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


def _get_pagination_tokens(
    current_page: int, total_pages: int
) -> list[int | str]:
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

  current_page = st.session_state.card_page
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
        is_active = token == current_page
        if st.button(
            str(token),
            key=f"{key_prefix}_page_{token}",
            type="primary" if is_active else "secondary",
            use_container_width=True,
        ):
          st.session_state.card_page = max(1, min(int(token), total_pages))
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
  min_price = pd.to_numeric(df["折後售價"], errors="coerce").min()

  ctrl_left, ctrl_mid, ctrl_right = st.columns([1, 1, 2], vertical_alignment="bottom")
  with ctrl_left:
    page_size = st.selectbox(
        label="每頁顯示筆數",
        options=[12, 24, 36],
        index=0,
        key="card_page_size",
    )

  total_pages = max(1, math.ceil(total_items / page_size))

  if "card_page" not in st.session_state:
    st.session_state.card_page = 1
  if st.session_state.card_page > total_pages:
    st.session_state.card_page = total_pages
  if st.session_state.card_page < 1:
    st.session_state.card_page = 1

  st.session_state.card_page_input = st.session_state.card_page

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

  start_idx = (st.session_state.card_page - 1) * page_size
  end_idx = start_idx + page_size
  page_df = df.iloc[start_idx:end_idx]

  with ctrl_right:
    st.caption(
        f"目前顯示第 {start_idx + 1} ～ {min(end_idx, total_items)} 筆"
        f"（共 {total_items} 筆｜第 {st.session_state.card_page} / {total_pages} 頁）"
    )

  _render_pagination_bar(total_pages, key_prefix="top_cards")
  st.write("")

  render_biggo_feebee_cards(
      page_df,
      min_price=min_price,
      cols_per_row=cols_per_row,
      key_prefix=f"p{st.session_state.card_page}",
      show_compare_btn=True,
  )

  st.write("")
  _render_pagination_bar(total_pages, key_prefix="bottom_cards")


# 2. 標題與四大電商通路說明
st.title("🛒跨電商平台商品比價、折扣深度分析與促銷價差儀表板")
st.caption(f"支援通路：{'、'.join(PLATFORMS)}")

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

# 4. 預算滑桿與排序選單
price_col, col_sort = st.columns([2, 1])
with price_col:
  max_budget = st.slider(
      label="請選擇商品價格上限（元）",
      min_value=0,
      max_value=MAX_SLIDER_BUDGET,
      value=MAX_SLIDER_BUDGET,
      step=1000,
  )
with col_sort:
  sort_by = st.selectbox(
      label="排序方式",
      options=["最低價格優先", "折扣深度優先"],
  )

# 當輸入新的關鍵字或更改篩選／排序條件時，自動重設回第 1 頁並退出單品比對模式
current_query_signature = (
    clean_keyword,
    tuple(selected_platforms),
    max_budget,
    sort_by,
)
if st.session_state.get("last_query_signature") != current_query_signature:
  st.session_state.last_query_signature = current_query_signature
  st.session_state.card_page = 1
  st.session_state.selected_compare_item = None

st.divider()

# 5. 查詢結果取得
raw_df = fetch_raw_comparison_data(
    query_keyword=clean_keyword,
    platforms=tuple(selected_platforms),
)
result_df = filter_and_sort_data(
    df=raw_df,
    budget_limit=max_budget,
    sort_option=sort_by,
)

# 6. 比價結果呈現區
st.header("📋 比價結果清單", divider="gray")
if not clean_keyword:
  st.caption("請輸入商品名稱或型號關鍵字開始查詢。")
elif not selected_platforms:
  st.warning("請至少勾選一個電商平台。")
elif result_df.empty:
  st.warning(
      f"查無「{clean_keyword}」的比價資料或尚未取得有效回傳"
      f"（平台：{', '.join(selected_platforms)}｜預算上限：${max_budget:,}｜排序：{sort_by}）。"
  )
elif st.session_state.get("selected_compare_item") is not None:
  render_single_product_comparison_view(
      all_df=result_df,
      target_item=st.session_state.selected_compare_item,
      platforms=tuple(selected_platforms),
  )
else:
  render_kpi_summary(result_df)
  st.write("")
  tab_cards, tab_table = st.tabs(["🃏 卡片比價清單", "📊 完整資料表格"])
  with tab_cards:
    render_paginated_cards(result_df, cols_per_row=2)
  with tab_table:
    st.dataframe(
        result_df,
        use_container_width=True,
        column_config={
            "商品圖片": st.column_config.ImageColumn("商品圖片", width="small"),
            "商品連結": st.column_config.LinkColumn("商品連結"),
        },
    )