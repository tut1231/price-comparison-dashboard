import random  # 讓連續抓資料時每次休息的秒數不一樣，避免因為固定同時間而被封鎖
import time  # 在連續請求之間做短暫停頓，避免短時間內打太多 API 請求
from pathlib import Path

import pandas as pd  # 把抓到的商品轉成 DataFrame、將價格轉為數值（pd.to_numeric）、檢查空值（pd.notna）以及計算折扣百分比
from curl_cffi import requests  # 模擬瀏覽器 TLS 指紋發送 HTTP 請求

SEARCH_URL = "https://ecshweb.pchome.com.tw/search/v4.3/all/results"  # 搜尋列表 API
PROD_API_URL = "https://ecapi-cdn.pchome.com.tw/ecshop/prodapi/v2/prod"  # 批次價格 API（Price.M=原價, Price.P=促銷價）
PRODUCT_URL = "https://24h.pchome.com.tw/prod/"  # 產品 Base URL
PHOTO_BASE_URL = "https://cs-a.ecimg.tw"  # 商品圖片 Base URL
PROD_FIELDS = "Id,Name,Price"  # 為 ecapi-cdn API 的 fields 參數值


def _build_photo_url(prod) -> str:
    """組合 PChome 商品圖片網址（使用 PicB 大圖），沒有圖片就回傳空字串"""
    raw_pic = str(prod.get("PicB") or "").strip().lstrip("/")
    if not raw_pic:
        return ""
    return f"{PHOTO_BASE_URL}/{raw_pic}"


def _extract_mp_from_info(info: dict) -> tuple[float | None, float | None]:
    """從單筆 ecapi-cdn 商品資料中萃取 M（原價）與 P（促銷價）"""
    price_block = info.get("Price")
    if isinstance(price_block, dict):
        raw_m = price_block.get("M")
        raw_p = price_block.get("P")
    else:
        raw_m = info.get("M")
        raw_p = info.get("P")

    m_num = pd.to_numeric(raw_m, errors="coerce")
    p_num = pd.to_numeric(raw_p, errors="coerce")

    orig_m = float(m_num) if pd.notna(m_num) and float(m_num) > 0 else None
    promo_p = float(p_num) if pd.notna(p_num) and float(p_num) > 0 else None
    return orig_m, promo_p


def fetch_ecapi_mp_batch(
    prod_ids: list[str],
    batch_size: int = 35,
    min_delay: float = 0.25,
    max_delay: float = 0.6,
    timeout: int = 10,
):
    """批次向 ecapi-cdn 查詢多個商品 ID 的原價(M)與促銷價(P)，支援 -000 尾碼比對，回傳 {id: (M, P)}"""
    clean_ids: list[str] = []
    seen: set[str] = set()
    for pid in prod_ids:
        s = str(pid).strip()
        if s and s not in seen:
            seen.add(s)
            clean_ids.append(s)

    mp_map: dict[str, tuple[float | None, float | None]] = {}
    if not clean_ids:
        return mp_map

    for idx in range(0, len(clean_ids), batch_size):
        chunk = clean_ids[idx : idx + batch_size]
        try:
            resp = requests.get(
                PROD_API_URL,
                params={
                    "id": ",".join(chunk),
                    "fields": PROD_FIELDS,
                },
                impersonate="chrome",
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json()

            for pid in chunk:
                info = data.get(pid) or data.get(f"{pid}-000")
                if not isinstance(info, dict):
                    matched_key = next(
                        (k for k in data.keys() if str(k).startswith(pid)),
                        None,
                    )
                    info = data.get(matched_key) if matched_key else None

                if not isinstance(info, dict):
                    continue

                orig_m, promo_p = _extract_mp_from_info(info)
                if orig_m is not None or promo_p is not None:
                    mp_map[pid] = (orig_m, promo_p)
        except Exception as e:
            print(f"批次查詢 ecapi-cdn 價格中斷：{e}")

        if idx + batch_size < len(clean_ids):
            time.sleep(random.uniform(min_delay, max_delay))

    return mp_map


def fetch_pchome_pages(
    keyword: str,
    start_page: int = 1,
    max_pages: int = 5,
    page_count: int = 50,
    exact_match: bool = False,
    use_ecapi_price: bool = True,
    min_delay: float = 0.3,
    max_delay: float = 0.8,
):
    """從 start_page 開始連續抓取最多 max_pages 頁；品名/連結/圖片用搜尋 API，原價與售價由 ecapi-cdn 與搜尋列表互補"""
    clean_kw = keyword.strip()
    if not clean_kw:
        return pd.DataFrame(columns=["品名", "平台", "原價", "售價", "連結", "圖片", "折扣(%)"])

    query_str = f'"{clean_kw}"' if exact_match else clean_kw
    rows = []

    for page in range(start_page, start_page + max_pages):
        try:
            resp = requests.get(
                SEARCH_URL,
                params={
                    "q": query_str,
                    "page": page,
                    "pageCount": page_count,
                    "sort": "sale/dc",  # 有貨優先
                },
                impersonate="chrome",
                timeout=10,
            )
            resp.raise_for_status()
            prods = resp.json().get("Prods", [])
        except Exception as e:
            print(f"第 {page} 頁擷取中斷：{e}")
            break

        if not prods:
            print(f"第 {page} 頁已無商品，停止翻頁。")
            break

        for p in prods:
            prod_id = str(p.get("Id", "")).strip()
            rows.append(
                {
                    "_id": prod_id,
                    "品名": p.get("Name", ""),
                    "平台": "PChome",
                    "原價": p.get("OriginPrice"),
                    "售價": p.get("Price"),
                    "連結": f"{PRODUCT_URL}{prod_id}" if prod_id else "",
                    "圖片": _build_photo_url(p),
                }
            )

        if page < start_page + max_pages - 1:
            time.sleep(random.uniform(min_delay, max_delay))

    df = pd.DataFrame(rows)

    if df.empty:
        df = df.drop(columns=["_id"], errors="ignore")
        df["折扣(%)"] = pd.Series(dtype="float64")
        return df

    if exact_match:
        words = clean_kw.split()
        mask = pd.Series(True, index=df.index)

        for w in words:
            mask &= df["品名"].astype(str).str.contains(w, case=False, na=False, regex=False)

        df = df[mask].reset_index(drop=True)

    # 雙來源互補：兼顧 ecapi-cdn (M/P) 與搜尋列表 (OriginPrice/Price) 的價差
    if use_ecapi_price and not df.empty:
        mp_map = fetch_ecapi_mp_batch(df["_id"].tolist())
        if mp_map:
            for idx, row in df.iterrows():
                pid = str(row.get("_id", "")).strip()
                if pid not in mp_map:
                    continue

                m_orig, p_promo = mp_map[pid]
                search_orig = pd.to_numeric(row.get("原價"), errors="coerce")
                search_sale = pd.to_numeric(row.get("售價"), errors="coerce")

                if m_orig is not None and m_orig > 0:
                    final_orig = m_orig
                elif pd.notna(search_orig) and float(search_orig) > 0:
                    final_orig = float(search_orig)
                else:
                    final_orig = None

                if p_promo is not None and p_promo > 0:
                    final_sale = p_promo
                    if (
                        final_orig is not None
                        and final_sale >= final_orig
                        and pd.notna(search_orig)
                        and pd.notna(search_sale)
                        and float(search_sale) < float(search_orig)
                    ):
                        final_orig = float(search_orig)
                        final_sale = float(search_sale)
                elif pd.notna(search_sale) and float(search_sale) > 0:
                    final_sale = float(search_sale)
                else:
                    final_sale = None

                if final_orig is not None:
                    df.at[idx, "原價"] = final_orig
                if final_sale is not None:
                    df.at[idx, "售價"] = final_sale

    df = df.drop(columns=["_id"], errors="ignore")

    orig = pd.to_numeric(df["原價"], errors="coerce")
    sale = pd.to_numeric(df["售價"], errors="coerce")
    # 原價大於 0 才計算折扣百分比，避免除以 0 產生 inf 或 NaN
    df["折扣(%)"] = ((1 - sale / orig) * 100).where(orig > 0, 0).round(0)
    return df


def search_pchome(keyword: str, page: int = 1, max_pages: int = 3) -> pd.DataFrame:
    """供外部模組呼叫的查詢介面（預設抓前幾頁並保留完整欄位）"""
    return fetch_pchome_pages(
        keyword=keyword,
        start_page=page,
        max_pages=max_pages,
        page_count=50,
        exact_match=False,
        use_ecapi_price=True,
    )


if __name__ == "__main__":
    kw = input("請輸入搜尋關鍵字（直接 Enter 預設『筆電』）：").strip() or "筆電"

    df = fetch_pchome_pages(
        keyword=kw,
        start_page=1,
        max_pages=5,
        page_count=50,
        exact_match=False,
        use_ecapi_price=True,
    )

    Path("data").mkdir(exist_ok=True)
    output_path = Path("data/pchome.csv")
    df.to_csv(output_path, index=False, encoding="utf-8-sig")

    print(f"關鍵字「{kw}」共抓到 {len(df)} 筆資料")
    print(f"已存檔至 {output_path}")
    if not df.empty:
        print(df[["品名", "原價", "售價", "折扣(%)"]].head())
