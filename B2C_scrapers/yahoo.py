import random
import re
import time
from pathlib import Path
from urllib.parse import quote

import pandas as pd
from bs4 import BeautifulSoup
from bs4.element import Tag
from curl_cffi import requests

TITLE_CLASSES = ["sc-1metdi-0 sc-eac59k-0 sc-481yfv-7 hwhdVW bFgCRq jyjnGy"]  # 商品標題
COLUMNS = ["品名", "平台", "原價", "售價", "連結", "圖片", "折扣(%)"]
YAHOO_PREFIX = "https://tw.buy.yahoo.com/"


def _get_attr_str(tag: Tag | None, attr: str) -> str:
    """安全取得 HTML 標籤屬性並轉為 str"""
    if tag is None:
        return ""
    val = tag.get(attr)
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, list):
        return " ".join(str(x).strip() for x in val if str(x).strip())
    return ""


def _normalize_to_full_url(href: str) -> str:
    """判斷是否為 https://tw.buy.yahoo.com 開頭"""
    cleaned = (href or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("https://tw.buy.yahoo.com"):
        return cleaned
    return ""


def _is_valid_product_url(url: str) -> bool:
    """以 Yahoo 購物中心網域開頭判定"""
    return url.startswith(YAHOO_PREFIX)


def _extract_product_link(container: Tag | None) -> str:
    """優先抓帶 sc-481yfv-1 的商品連結；若無則退回 Yahoo 網域開頭"""
    if container is None:
        return ""

    for a_tag in container.select("a.sc-481yfv-1[href]"):
        full_url = _normalize_to_full_url(_get_attr_str(a_tag, "href"))
        if full_url and _is_valid_product_url(full_url):
            return quote(full_url, safe=":/?=&%#")

    return ""


def _extract_title(container: Tag | None) -> str:
    """精準抓出商品主標題，避免抓到行銷標語或殘留「商店」前綴"""
    if container is None:
        return ""

    candidates: list[Tag] = []
    main_title = container.find("span", class_="sc-481yfv-7")
    if isinstance(main_title, Tag):
        candidates.append(main_title)

    for span in container.find_all("span", class_=TITLE_CLASSES):
        if not isinstance(span, Tag):
            continue
        classes = span.get("class") or []
        if isinstance(classes, list) and "sc-46zqga-1" in classes:
            continue
        if span not in candidates:
            candidates.append(span)

    for span in candidates:
        cloned = BeautifulSoup(str(span), "lxml")
        for badge in cloned.find_all("span"):
            if badge.get_text(strip=True) == "商店":
                badge.decompose()
        text = cloned.get_text(strip=True)
        if text.startswith("商店"):
            text = text[2:].strip()
        if text:
            return text

    return ""


def _extract_prices(container: Tag | None) -> tuple[int | None, int | None]:
    """從商品卡片容器抓出 (原價, 售價)。

    若卡片未顯示原價（只有單一價格或價格皆相同），原價回傳 None。
    """
    if container is None:
        return None, None

    raw_tokens = [t.strip() for t in container.stripped_strings if t.strip()]
    amounts: list[int] = []

    i = 0
    while i < len(raw_tokens):
        tok = raw_tokens[i]

        m_same = re.fullmatch(r"\$\s*([\d,]+)", tok)
        if m_same:
            val = int(m_same.group(1).replace(",", ""))
            if val > 0 and val not in amounts:
                amounts.append(val)
            i += 1
            continue

        if tok == "$" and i + 1 < len(raw_tokens):
            m_next = re.fullmatch(r"[\d,]+", raw_tokens[i + 1])
            if m_next:
                val = int(m_next.group(0).replace(",", ""))
                if val > 0 and val not in amounts:
                    amounts.append(val)
                i += 2
                continue

        i += 1

    if not amounts:
        return None, None
    if len(amounts) == 1:
        return None, amounts[0]

    orig_price = max(amounts)
    sale_price = min(amounts)
    if orig_price <= sale_price:
        return None, sale_price

    return orig_price, sale_price


def _extract_image(container: Tag | None) -> str:
    if container is None:
        return ""
    img = container.find("img")
    if not isinstance(img, Tag):
        return ""
    for attr in ("src", "data-src", "data-original"):
        val = _get_attr_str(img, attr)
        if val and not val.startswith("data:image"):
            full_url = _normalize_to_full_url(val)
            if full_url:
                return quote(full_url, safe=":/?=&%#")
    return ""


def _find_card_container(a_tag: Tag) -> Tag | None:
    parent = a_tag.find_parent(["li", "article", "section"])
    if isinstance(parent, Tag):
        return parent
    div_parent = a_tag.find_parent("div")
    if isinstance(div_parent, Tag):
        return div_parent
    return a_tag.parent if isinstance(a_tag.parent, Tag) else None


def _iter_product_containers(soup: BeautifulSoup) -> list[Tag]:
    """優先以 a.sc-481yfv-1 蒐集容器；若無則改以符合條件的 Yahoo 連結起點蒐集，最後退回 <li>。"""
    containers: list[Tag] = []
    seen_ids: set[int] = set()

    for a_tag in soup.select("a.sc-481yfv-1[href]"):
        full_url = _normalize_to_full_url(_get_attr_str(a_tag, "href"))
        if not _is_valid_product_url(full_url):
            continue
        card = _find_card_container(a_tag)
        if card is None:
            continue
        card_id = id(card)
        if card_id not in seen_ids:
            seen_ids.add(card_id)
            containers.append(card)

    if containers:
        return containers

    for a_tag in soup.select("a[href]"):
        full_url = _normalize_to_full_url(_get_attr_str(a_tag, "href"))
        if not _is_valid_product_url(full_url):
            continue
        card = _find_card_container(a_tag)
        if card is None:
            continue
        card_id = id(card)
        if card_id not in seen_ids:
            seen_ids.add(card_id)
            containers.append(card)

    if containers:
        return containers

    return [li for li in soup.find_all("li") if isinstance(li, Tag)]


def filter_by_keyword_only(
    df: pd.DataFrame,
    keyword: str,
    title_col: str = "品名",
    require_all_tokens: bool = True,
) -> pd.DataFrame:
    """只保留品名確實包含輸入關鍵字的商品（支援空白分隔的多詞查詢，不分英文大小寫）。"""
    if df.empty or title_col not in df.columns:
        return df

    clean_kw = keyword.strip()
    if not clean_kw:
        return df

    tokens = [t.lower() for t in clean_kw.split() if t.strip()]
    if not tokens:
        return df

    def _row_matches(text: str) -> bool:
        s = str(text).lower()
        if require_all_tokens:
            return all(tok in s for tok in tokens)
        return any(tok in s for tok in tokens)

    mask = df[title_col].apply(_row_matches)
    return df.loc[mask].reset_index(drop=True)


def fetch_yahoo_search(
    keyword: str,
    page: int = 1,
    sort: str = "price",
    exact_match: bool = True,
    require_all_tokens: bool = True,
    timeout: int = 15,
    min_delay: float = 0.0,
    max_delay: float = 0.0,
) -> pd.DataFrame:
    """抓取 Yahoo 奇摩購物中心指定頁數（有庫存篩選）的搜尋結果，並過濾只保留帶有關鍵字的商品。"""
    clean_kw = keyword.strip()
    if not clean_kw:
        return pd.DataFrame(columns=COLUMNS)

    safe_page = max(1, int(page))
    encoded_kw = quote(clean_kw)
    url = (
        f"https://tw.buy.yahoo.com/search/product"
        f"?p={encoded_kw}&pg={safe_page}&refine=ship_instk&sort={sort}"
    )

    resp = requests.get(url, impersonate="chrome", timeout=timeout)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "lxml")
    articles = _iter_product_containers(soup)
    seen_links: set[str] = set()
    rows: list[dict[str, object]] = []

    for article in articles:
        title = _extract_title(article)
        if not title:
            continue

        link = _extract_product_link(article)
        if not link or link in seen_links:
            continue
        seen_links.add(link)

        orig_price, sale_price = _extract_prices(article)
        if sale_price is None:
            continue

        image_url = _extract_image(article)

        rows.append(
            {
                "品名": title,
                "平台": "Yahoo購物中心",
                "原價": orig_price,
                "售價": sale_price,
                "連結": link,
                "圖片": image_url,
            }
        )

        if max_delay > 0:
            time.sleep(random.uniform(min_delay, max_delay))

    if not rows:
        return pd.DataFrame(columns=COLUMNS)

    df = pd.DataFrame(rows)

    if exact_match:
        df = filter_by_keyword_only(
            df,
            keyword=clean_kw,
            title_col="品名",
            require_all_tokens=require_all_tokens,
        )
        if df.empty:
            return pd.DataFrame(columns=COLUMNS)

    orig = pd.Series(pd.to_numeric(df["原價"], errors="coerce"))
    sale = pd.Series(pd.to_numeric(df["售價"], errors="coerce"))
    has_orig = orig.notna() & (orig > 0) & (orig > sale)
    df["折扣(%)"] = ((1 - sale / orig) * 100).where(has_orig, 0.0).round(1)

    return pd.DataFrame(df[COLUMNS])


def search_yahoo(
    keyword: str,
    page: int = 1,
    sort: str = "price",
    exact_match: bool = True,
) -> pd.DataFrame:
    """供 app.py 呼叫的統一查詢介面"""
    return fetch_yahoo_search(
        keyword=keyword,
        page=page,
        sort=sort,
        exact_match=exact_match,
    )


if __name__ == "__main__":
    kw = input("請輸入搜尋關鍵字（預設：耳機）：").strip() or "耳機"
    raw_page = input("請輸入頁數（預設：1）：").strip()
    page_num = int(raw_page) if raw_page.isdigit() and int(raw_page) > 0 else 1

    df_result = fetch_yahoo_search(kw, page=page_num, sort="price", exact_match=True)

    for idx, row in enumerate(df_result.itertuples(index=False), start=1):
        orig_val = getattr(row, "原價", None)
        sale_val = getattr(row, "售價", None)
        disc_val = getattr(row, "折扣(%)", 0.0)
        title_val = getattr(row, "品名", "")
        link_val = getattr(row, "連結", "")

        has_orig_val = orig_val is not None and not pd.isna(orig_val)
        orig_text = f" | 原價: {int(float(str(orig_val)))}" if has_orig_val else ""
        disc_text = f" | 折扣: {float(str(disc_val))}%" if has_orig_val else ""
        print(f"{idx}. {title_val}{orig_text} | 售價: {sale_val}{disc_text}")
        print(f"   連結: {link_val}")

    print(
        f"\n第 {page_num} 頁（有庫存、含關鍵字「{kw}」）共取得 {len(df_result)} 筆商品"
    )

    out_dir = Path("data")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "yahoo.csv"
    df_result.to_csv(out_path, index=False, encoding="utf-8-sig")
    print(f"已儲存至 {out_path}")
