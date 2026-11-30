import math
from B2C_scrapers.PChome import search_pchome
import pandas as pd
import streamlit as st

# from B2C_scrapers.books import ...
# from B2C_scrapers.Yahoo import ...
# from B2C_scrapers.momo import ...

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


def _normalize_pchome_data(raw_data) -> pd.DataFrame:
  """將 search_pchome 回傳結果轉成統一欄位格式"""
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
      "通路名稱": "PChome 24h 購物",
      "原始定價": orig_price,
      "折後售價": sale_price,
      "折扣率": discount_rate,
      "商品連結": _pick_series(df, ["商品連結", "連結", "url"], ""),
  })
  return normalized[COLUMNS]


@st.cache_data(ttl="1h", show_spinner=False)
def _cached_pchome_data(
    query_keyword: str,
    platforms: tuple[str, ...],
) -> pd.DataFrame:
  """實際負責抓取與快取資料的底層函式"""
  clean_kw = query_keyword.strip()
  if not clean_kw or not platforms:
    return pd.DataFrame(columns=COLUMNS)

  frames = []
  if "PChome 24h 購物" in platforms:
    try:
      raw_pchome = search_pchome(clean_kw, page=1, max_pages=3)
      pchome_df = _normalize_pchome_data(raw_pchome)
      if not pchome_df.empty:
        frames.append(pchome_df)
    except Exception as e:
      st.warning(f"PChome 24h 購物查詢失敗：{e}")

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
    return _cached_pchome_data(query_keyword, platforms)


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
) -> None:
  """以類似 BigGo / 飛比價格的卡片網格呈現當前頁面的比價結果"""
  if df.empty:
    return

  page_df = df.reset_index(drop=True)

  for start_idx in range(0, len(page_df), cols_per_row):
    row_slice = page_df.iloc[start_idx : start_idx + cols_per_row]
    cols = st.columns(cols_per_row)

    for col, (_, item) in zip(cols, row_slice.iterrows()):
      sale_val = pd.to_numeric(item.get("折後售價"), errors="coerce")
      orig_val = pd.to_numeric(item.get("原始定價"), errors="coerce")
      disc_val = pd.to_numeric(item.get("折扣率"), errors="coerce")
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

          if url.startswith("http"):
            st.link_button("前往購買", url, use_container_width=True)


def render_paginated_cards(df: pd.DataFrame, cols_per_row: int = 2) -> None:
  """提供每頁筆數與頁碼切換，顯示對應分頁的卡片"""
  if df.empty:
    return

  total_items = len(df)
  min_price = pd.to_numeric(df["折後售價"], errors="coerce").min()

  ctrl_left, ctrl_right = st.columns([1, 2])
  with ctrl_left:
    page_size = st.selectbox(
        label="每頁顯示筆數",
        options=[12, 24, 36],
        index=0,
    )

  total_pages = max(1, math.ceil(total_items / page_size))

  if "card_page" not in st.session_state:
    st.session_state.card_page = 1
  if st.session_state.card_page > total_pages:
    st.session_state.card_page = total_pages
  if st.session_state.card_page < 1:
    st.session_state.card_page = 1

  with ctrl_right:
    page_num = st.number_input(
        label=f"頁碼（共 {total_pages} 頁，合計 {total_items} 筆）",
        min_value=1,
        max_value=total_pages,
        value=st.session_state.card_page,
        step=1,
    )
    st.session_state.card_page = _to_int(page_num, default=1)

  start_idx = (st.session_state.card_page - 1) * page_size
  end_idx = start_idx + page_size
  page_df = df.iloc[start_idx:end_idx]

  st.caption(
      f"目前顯示第 {start_idx + 1} ～ {min(end_idx, total_items)} 筆（共 {total_items} 筆）"
  )
  render_biggo_feebee_cards(page_df, min_price=min_price, cols_per_row=cols_per_row)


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