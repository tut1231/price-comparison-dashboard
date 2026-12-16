import random
import time
from pathlib import Path

import pandas as pd
from curl_cffi import requests

SEARCH_URL = "https://apisearch.momoshop.com.tw/momoSearchCloud/moec/textSearch"  # momo API
PRODUCT_URL = "https://www.momoshop.com.tw/product/"  # 商品Base URL


def _clean_price(val) -> float | None:
    if val is None:
        return None
    cleaned = str(val).replace("$", "").replace(",", "").replace("元", "").strip()
    num = pd.to_numeric(cleaned, errors="coerce")
    return float(num) if pd.notna(num) and float(num) > 0 else None


def fetch_momo_pages(
    keyword: str,
    start_page: int = 1,
    max_pages: int = 5,
    exact_match: bool = False,
    min_delay: float = 0.5,
    max_delay: float = 1.2,
) -> pd.DataFrame:
    """從 start_page 開始連續抓取最多 max_pages 頁，輸出欄位與 PChome.py 完全一致"""
    clean_kw = keyword.strip()
    columns = ["品名", "平台", "原價", "售價", "連結", "圖片", "折扣(%)"]
    if not clean_kw:
        return pd.DataFrame(columns=columns)

    rows = []

    for page in range(start_page, start_page + max_pages):
        payload = {
            "host": "momoshop",
            "flag": "searchEngine",
            "data": {
                "searchValue": clean_kw,
                "searchType": "1",
                "curPage": int(page),
                "showType": "chessboardType",
            },
        }

        try:
            # curl_cffi 指定 impersonate="chrome" 已包含完整瀏覽器 TLS 指紋與 User-Agent
            resp = requests.post(
                SEARCH_URL,
                json=payload,
                impersonate="chrome",
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            goods_list = data.get("rtnSearchData", {}).get("goodsInfoList", [])
        except Exception as e:
            print(f"momo 第 {page} 頁擷取中斷：{e}")
            break

        if not goods_list:
            print(f"momo 第 {page} 頁已無商品，停止翻頁。")
            break

        for p in goods_list:
            goods_code = str(p.get("goodsCode", "")).strip()
            goods_name = str(p.get("goodsName", "")).strip()

            sale_price = _clean_price(p.get("SALE_PRICE"))
            orig_price = _clean_price(p.get("goodsPriceOri"))

            # 若原價缺失或低於售價，則以售價補齊，避免出現負折扣或除以零
            if orig_price is None or (sale_price is not None and orig_price < sale_price):
                orig_price = sale_price

            rows.append(
                {
                    "品名": goods_name,
                    "平台": "momo",
                    "原價": orig_price,
                    "售價": sale_price,
                    "連結": f"{PRODUCT_URL}{goods_code}" if goods_code else "",
                    "圖片": str(p.get("imgUrl") or "").strip(),  # 更改or ""
                }
            )

        if page < start_page + max_pages - 1:
            time.sleep(random.uniform(min_delay, max_delay))

    df = pd.DataFrame(rows)
    if df.empty:
        return pd.DataFrame(columns=columns)

    if exact_match:
        mask = df["品名"].astype(str).str.contains(clean_kw, case=False, na=False, regex=False)
        df = df[mask].reset_index(drop=True)

    orig = pd.to_numeric(df["原價"], errors="coerce")
    sale = pd.to_numeric(df["售價"], errors="coerce")
    df["折扣(%)"] = ((1 - sale / orig) * 100).where(orig > 0, 0).round(0)
    return df


def search_momo(keyword: str, page: int = 1, max_pages: int = 3) -> pd.DataFrame:
    """供外部模組（如 app.py）呼叫的統一查詢介面"""
    return fetch_momo_pages(
        keyword=keyword,
        start_page=page,
        max_pages=max_pages,
        exact_match=False,
    )


if __name__ == "__main__":
    kw = input("請輸入搜尋關鍵字（直接 Enter 預設『筆電』）：").strip() or "筆電"

    df = fetch_momo_pages(
        keyword=kw,
        start_page=1,
        max_pages=7,
        exact_match=False,
    )

    Path("data").mkdir(exist_ok=True)
    output_path = Path("data/momo.csv")
    df.to_csv(output_path, index=False, encoding="utf-8-sig")

    print(f"關鍵字「{kw}」共抓到 {len(df)} 筆資料")
    print(f"已存檔至 {output_path}，共 {len(df)} 筆")
    if not df.empty:
        print(df[["品名", "原價", "售價", "折扣(%)"]].head())
