import json
import re
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit, urlunsplit

import pandas as pd
from bs4 import BeautifulSoup
from curl_cffi import requests

COLUMNS = [
    "product_id",
    "品名",
    "平台",
    "原價",
    "售價",
    "折扣(%)",
    "連結",
    "圖片",
]


def find_product_list(obj):
    """遞迴尋找 isoredux-data 中包含商品標題與價格的陣列"""
    if isinstance(obj, list):
        if len(obj) > 0 and isinstance(obj[0], dict):
            has_title = any(k in obj[0] for k in ["ec_title", "title", "name", "gd_name"])
            has_price = any(k in obj[0] for k in ["ec_price", "price", "salePrice", "gd_price"])
            if has_title and has_price:
                return obj
        for item in obj:
            res = find_product_list(item)
            if res:
                return res
    elif isinstance(obj, dict):
        for val in obj.values():
            res = find_product_list(val)
            if res:
                return res
    return None


def normalize_product_url(raw_url, item):
    """對中文路徑進行 URL 編碼，並提取商品 ID 供去重使用"""
    if not raw_url:
        return "", ""

    if raw_url.startswith("/"):
        full_url = f"https://tw.buy.yahoo.com{raw_url}"
    else:
        full_url = raw_url

    parts = urlsplit(full_url)
    encoded_path = quote(parts.path, safe="/-._~")
    clean_url = urlunsplit((parts.scheme, parts.netloc, encoded_path, parts.query, parts.fragment))

    product_id = str(item.get("ec_productid") or item.get("gdid") or "")
    if not product_id:
        qs = parse_qs(parts.query)
        if "gdid" in qs:
            product_id = qs["gdid"][0]
        else:
            match = re.search(r"-([a-zA-Z0-9]+)\.html$", parts.path)
            if match:
                product_id = match.group(1)

    return clean_url, product_id


def extract_image_url(item):
    """直接從 ec_img_uri 提取完整高解析度原圖網址"""
    img_uri = item.get("ec_img_uri") or ""
    if not img_uri and isinstance(item.get("pres_data"), dict):
        img_uri = item["pres_data"].get("img_uri", "")

    if img_uri:
        if "/https://" in img_uri:
            return "https://" + img_uri.split("/https://")[-1]
        if img_uri.startswith("//"):
            return f"https:{img_uri}"
        return img_uri

    multi_imgs = item.get("ec_multi_images")
    if isinstance(multi_imgs, list) and len(multi_imgs) > 0:
        large_url = multi_imgs[0].get("url_large", "")
        if "/https://" in large_url:
            return "https://" + large_url.split("/https://")[-1]
        if large_url:
            return large_url

    raw_img = item.get("ec_image", "")
    if raw_img and not raw_img.startswith("http"):
        return "https://yimg.com" + raw_img.lstrip("/")

    return raw_img


def filter_by_keyword(
    df: pd.DataFrame,
    keyword: str,
    title_col: str = "品名",
    require_all_tokens: bool = True,
) -> pd.DataFrame:
    """只保留品名中包含輸入關鍵字的資料（支援多詞空白分隔、不分大小寫）"""
    if df.empty or title_col not in df.columns:
        return df

    clean_kw = str(keyword).strip()
    if not clean_kw:
        return df

    tokens = [t.lower() for t in clean_kw.split() if t.strip()]
    if not tokens:
        return df

    def _matched(text: str) -> bool:
        s = str(text).lower()
        if require_all_tokens:
            return all(tok in s for tok in tokens)
        return any(tok in s for tok in tokens)

    mask = df[title_col].apply(_matched)
    return df.loc[mask].reset_index(drop=True)


def scrape_yahoo_shopping(
    keyword: str,
    page: int = 1,
    sort: str = "price",
    keyword_filter: bool = True,
    require_all_tokens: bool = True,
    timeout: int = 15,
) -> pd.DataFrame:
    """抓取 Yahoo 奇摩購物中心指定頁數商品、過濾關鍵字並計算折扣(%)；無有效原價時留空(NaN)"""
    clean_kw = str(keyword).strip()
    if not clean_kw:
        return pd.DataFrame(columns=COLUMNS)

    safe_page = max(1, int(page)) if str(page).isdigit() else 1
    url = "https://tw.buy.yahoo.com/search/product"
    params = {
        "p": clean_kw,
        "pg": safe_page,
        "refine": "ship_instk",
        "sort": sort,
    }
    headers = {
        "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        "Referer": "https://tw.buy.yahoo.com/",
    }

    resp = requests.get(
        url,
        params=params,
        headers=headers,
        impersonate="chrome",
        timeout=timeout,
    )
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    redux_script = soup.find("script", id="isoredux-data")
    if not redux_script or not redux_script.string:
        print("找不到 id='isoredux-data' 標籤")
        return pd.DataFrame(columns=COLUMNS)

    state_data = json.loads(redux_script.string)
    raw_products = find_product_list(state_data)
    if not raw_products:
        print("未匹配到商品陣列")
        return pd.DataFrame(columns=COLUMNS)

    parsed_items = []
    seen_ids = set()

    for item in raw_products:
        title = (
            item.get("ec_title") or item.get("title") or item.get("name") or item.get("gd_name", "")
        )
        if not title:
            continue

        sale_price = (
            item.get("ec_price")
            or item.get("price")
            or item.get("salePrice")
            or item.get("gd_price")
        )
        raw_orig = item.get("ec_originprice") or item.get("originPrice") or item.get("marketPrice")

        sale_num = pd.to_numeric(sale_price, errors="coerce")
        orig_num = pd.to_numeric(raw_orig, errors="coerce")
        # 只有原價大於 0 且確實高於售價才保留，否則設為 None
        valid_orig = (
            float(orig_num)
            if pd.notna(orig_num)
            and pd.notna(sale_num)
            and float(orig_num) > 0
            and float(orig_num) > float(sale_num)
            else None
        )

        raw_url = (
            item.get("ec_item_url") or item.get("url") or item.get("link") or item.get("gd_url", "")
        )
        link, product_id = normalize_product_url(raw_url, item)
        image_url = extract_image_url(item)

        dedup_key = product_id or link
        if dedup_key and dedup_key in seen_ids:
            continue
        if dedup_key:
            seen_ids.add(dedup_key)

        parsed_items.append(
            {
                "product_id": product_id,
                "品名": title,
                "平台": "Yahoo購物中心",
                "原價": valid_orig,
                "售價": float(sale_num) if pd.notna(sale_num) else None,
                "連結": link,
                "圖片": image_url,
            }
        )

    if not parsed_items:
        return pd.DataFrame(columns=COLUMNS)

    df = pd.DataFrame(parsed_items)

    if keyword_filter:
        df = filter_by_keyword(
            df,
            keyword=clean_kw,
            title_col="品名",
            require_all_tokens=require_all_tokens,
        )
        if df.empty:
            return pd.DataFrame(columns=COLUMNS)

    orig = pd.to_numeric(df["原價"], errors="coerce")
    sale = pd.to_numeric(df["售價"], errors="coerce")
    valid_discount = orig.notna() & sale.notna() & (orig > 0) & (orig > sale)
    df["折扣(%)"] = ((1 - sale / orig) * 100).where(valid_discount).round(1)

    return df[COLUMNS].reset_index(drop=True)


def search_yahoo(
    keyword: str,
    page: int = 1,
    sort: str = "price",
    keyword_filter: bool = True,
) -> pd.DataFrame:
    """供 app.py 呼叫的統一查詢介面"""
    return scrape_yahoo_shopping(
        keyword=keyword,
        page=page,
        sort=sort,
        keyword_filter=keyword_filter,
    )


def save_to_csv(df: pd.DataFrame, output_path: str = "data/yahoo.csv") -> Path:
    """將查詢結果轉存為 CSV"""
    out_file = Path(output_path)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_file, index=False, encoding="utf-8-sig")
    return out_file


if __name__ == "__main__":
    keyword = input("請輸入搜尋關鍵字（直接 Enter 預設『耳機』）：").strip() or "耳機"
    raw_page = input("請輸入頁數（直接 Enter 預設 1）：").strip()
    page = int(raw_page) if raw_page.isdigit() and int(raw_page) > 0 else 1

    df_result = scrape_yahoo_shopping(
        keyword=keyword,
        page=page,
        sort="price",
        keyword_filter=True,
        require_all_tokens=True,
    )

    print(f"\n第 {page} 頁關鍵字「{keyword}」過濾後共 {len(df_result)} 筆商品：\n")
    for idx, row in enumerate(df_result.itertuples(index=False), start=1):
        row_dict = row._asdict()
        orig_val = row_dict.get("原價")
        disc_val = row_dict.get("折扣(%)")
        orig_str = f"${int(orig_val)}" if pd.notna(orig_val) else "—"
        disc_str = f"{disc_val}%" if pd.notna(disc_val) else "—"
        print(
            f"{idx}. [{row_dict.get('product_id', '')}] {row_dict.get('品名', '')}"
            f" | 原價: {orig_str} | 售價: ${int(row_dict.get('售價'))}"
            f" | 折扣: {disc_str}"
        )
        print(f"   連結: {row_dict.get('連結', '')}")
        print(f"   圖片: {row_dict.get('圖片', '')}\n")

    saved_path = save_to_csv(df_result, "data/yahoo.csv")
    print(f"已轉存至 {saved_path}（共 {len(df_result)} 筆）")
