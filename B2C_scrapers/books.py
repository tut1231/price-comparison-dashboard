import re
from urllib.parse import quote

from bs4 import BeautifulSoup
from curl_cffi import requests


def _build_image_from_item_id(item_id: str) -> str:
    """根據博客來 10 碼商品編號直接組出原始圖檔網址"""
    if not item_id or len(item_id) != 10:
        return ""
    return (
        f"https://www.books.com.tw/img/{item_id[:3]}/{item_id[3:6]}/"
        f"{item_id[6:8]}/{item_id}.jpg"
    )


def search_books_links(key_word: str, page: int = 1) -> list[dict]:
    """搜尋博客來關鍵字並回傳品名、優惠價、圖片網址與商品連結"""
    clean_kw = key_word.strip()
    if not clean_kw:
        return []

    encoded_kw = quote(clean_kw)
    url = f"https://search.books.com.tw/search/query/cat/all/sort/1/v/1/page/{page}/spell/3/key/{encoded_kw}"

    session = requests.Session(impersonate="chrome")
    session.get("https://www.books.com.tw/web/3C", timeout=10)
    response = session.get(url, timeout=10)

    if response.status_code != 200 or "連線暫時異常" in response.text:
        print(f"連線異常（狀態碼：{response.status_code}），請稍後幾分鐘再試。")
        return []

    soup = BeautifulSoup(response.text, "lxml")
    articles = soup.find_all("div", "table-td")
    results = []

    for article in articles:
        # 1. 品名與商品網址
        h4 = article.find("h4")
        meta = h4.find("a") if h4 else None
        if not meta:
            continue

        title = meta.get_text().strip()
        link = meta.get("href", "").strip()
        if not link:
            continue

        full_link = f"https:{link}" if link.startswith("//") else link
        match = re.search(r"/item/([A-Za-z0-9]+)", link)
        item_id = match.group(1) if match else ""

        product_url = (
            f"https://www.books.com.tw/products/{item_id}" if item_id else full_link
        )

        # 2. 優惠價
        price_b = article.select_one("ul.price li b")
        price_digits = re.sub(r"[^\d]", "", price_b.get_text()) if price_b else ""
        sale_price = int(price_digits) if price_digits else None

        # 3. 圖片網址（直接從商品連結提取的 item 編號拼接）
        img_url = _build_image_from_item_id(item_id)

        results.append(
            {
                "title": title,
                "sale_price": sale_price,
                "image_url": img_url,
                "product_url": product_url,
            }
        )

    return results


if __name__ == "__main__":
    key_word = input("請輸入關鍵字：").strip() or "耳機"
    raw_page = input("請輸入頁數（預設 1）：").strip()
    page = int(raw_page) if raw_page.isdigit() else 1

    items = search_books_links(key_word, page)
    print(f"共抓到 {len(items)} 筆商品：\n")
    for item in items:
        print(f"品名: {item['title']}")
        print(f"優惠價: {item['sale_price']}")
        print(f"圖片: {item['image_url']}")
        print(f"網址: {item['product_url']}")
        print("-" * 40)
