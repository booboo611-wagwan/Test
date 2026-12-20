from concurrent.futures import ThreadPoolExecutor
import datetime
import html
import json
from pathlib import Path
import re
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import requests
from bs4 import BeautifulSoup, FeatureNotFound

rss_list: List[str] = [
    #"https://news.yahoo.co.jp/rss/categories/domestic.xml",
    "https://news.yahoo.co.jp/rss/categories/it.xml",
    #"https://news.yahoo.co.jp/rss/categories/business.xml",
    #"https://news.yahoo.co.jp/rss/categories/world.xml",
    #"https://news.yahoo.co.jp/rss/categories/sports.xml",
    #"https://news.yahoo.co.jp/rss/categories/science.xml",
    #"https://news.yahoo.co.jp/rss/media/impress/all.xml",
    #"https://news.yahoo.co.jp/rss/media/theworldw/all.xml",
    #"https://news.yahoo.co.jp/rss/media/dzai/all.xml",
]

CATEGORY_LABELS: Dict[str, str] = {
    "domestic": "国内",
    "it": "IT",
    "business": "経済",
    "world": "国際",
    "sports": "スポーツ",
    "science": "科学",
    "impress": "Impress",
    "theworldw": "THE WORLD",
    "dzai": "DIAMOND online",
}

# カテゴリごとの最大取得件数
CATEGORY_LIMIT = 30

HEADERS: Dict[str, str] = {
    "User-Agent": "Mozilla/5.0 (compatible; NewsReaderBot/1.0)",
}

#BASE_DIR = Path(__file__).resolve().parent
BASE_DIR = "/virtual/feedbon/public_html"
OUTPUT_HTML_PATH = "/virtual/feedbon/public_html/data_2.html"
OUTPUT_MD_PATH = "/virtual/feedbon/public_html/data_2.md"

NOISE_PATTERNS: List[re.Pattern] = [
    re.compile(r"^\d{1,2}/\d{1,2}\([月火水木金土日]\)\d{1,2}:\d{2}配信$"),
    re.compile(r"^\d+/\d+ページ$"),
    re.compile(r"^【記事内のすべての画像を見る】$"),
    re.compile(r"^【この記事の他の写真を見る】$"),
    re.compile(r"^【全画像をみる】$"),
    re.compile(r"^Yahoo!ニュースにPR掲載$"),
    re.compile(r"^企業の発表をより多くの人へ届けませんか$"),
    re.compile(r"^TechnoEdge テクノエッジ編集部ピックアップ$"),
]


def sanitize_text(text: str) -> str:
    """制御文字を取り除き、改行コードを統一する。"""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", cleaned)
    return cleaned


def detect_category_label(rss_url: str, feed_title: str) -> str:
    """RSSのURLやフィードタイトルから表示用カテゴリ名を決定する。"""
    match = re.search(r"/rss/(?:categories|media)/([^/]+)/", rss_url)
    if match:
        key = match.group(1).lower()
        if key in CATEGORY_LABELS:
            return CATEGORY_LABELS[key]
        return key
    cleaned = sanitize_text(feed_title).strip()
    return cleaned if cleaned else "ニュース"


def collect_articles_from_rss(
    feeds: List[str]
) -> List[Tuple[str, str, str, str]]:
    """カテゴリごとに最大50件の記事を収集する。"""

    seen_links: Set[str] = set()
    category_counts: Dict[str, int] = {}
    articles: List[Tuple[str, str, str, str]] = []

    for rss_url in feeds:
        feed = feedparser.parse(rss_url)
        feed_title = getattr(feed.feed, "title", "") or ""
        category = detect_category_label(rss_url, feed_title)

        # このカテゴリがすでに上限なら次のRSSへ
        if category_counts.get(category, 0) >= CATEGORY_LIMIT:
            continue

        for entry in feed.entries:
            if category_counts.get(category, 0) >= CATEGORY_LIMIT:
                break

            link = sanitize_text(
                getattr(entry, "link", "")
            ).strip()

            title = sanitize_text(
                getattr(entry, "title", "")
            ).strip() or "No Title"

            if not link or link in seen_links:
                continue

            seen_links.add(link)

            articles.append(
                (link, title, category, rss_url)
            )

            category_counts[category] = (
                category_counts.get(category, 0) + 1
            )

    print("カテゴリ別RSS取得件数:", flush=True)

    for category, count in category_counts.items():
        print(f"  {category}: {count}件", flush=True)

    print(f"合計: {len(articles)}件", flush=True)

    return articles


def build_page_url(base_url: str, page_num: int) -> str:
    """クエリパラメータの page を安全に差し替えたURLを生成する。"""
    parts = urlsplit(base_url)
    query_params = dict(parse_qsl(parts.query, keep_blank_values=True))
    query_params["page"] = str(page_num)
    new_query = urlencode(query_params)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment))


def parse_html(html_text: str) -> BeautifulSoup:
    """lxml を優先し、利用できなければ html.parser でパースする。"""
    try:
        return BeautifulSoup(html_text, "lxml")
    except FeatureNotFound:
        return BeautifulSoup(html_text, "html.parser")


def fetch_soup(url: str) -> Tuple[Optional[BeautifulSoup], Optional[str]]:
    """URLからHTMLを取得してBeautifulSoupを返す。失敗時はエラーメッセージを返す。"""
    try:
        res = requests.get(url, headers=HEADERS, timeout=5)
        res.raise_for_status()
        res.encoding = res.apparent_encoding or "utf-8"
        return parse_html(res.text), None
    except requests.RequestException as exc:
        return None, f"取得エラー: {exc}"


def is_noise_line(text: str) -> bool:
    """本文以外の定型ノイズ行かどうかを判定する。"""
    cleaned = sanitize_text(text).strip()
    if not cleaned:
        return True
    return any(pat.match(cleaned) for pat in NOISE_PATTERNS)


def extract_page_paragraphs(soup: BeautifulSoup) -> Tuple[List[str], int]:
    """1ページ分のHTMLから本文段落リストと総ページ数を抽出する。"""
    pg_total = 1
    for el in soup.find_all(["p", "span", "div"]):
        txt = sanitize_text(el.get_text(" ", strip=True))
        match = re.search(r"/(\d+)ページ", txt)
        if match:
            pg_total = max(pg_total, int(match.group(1)))

    body_containers = soup.select(
        "div.article_body, div[class*='article_body'], div.highLightSearchTarget"
    )

    lines: List[str] = []
    seen_texts: Set[str] = set()

    if body_containers:
        for container in body_containers:
            for p in container.find_all("p"):
                if p.find_parent(class_=re.compile(r"(related|recommend|ranking|pr|ad|pickup)", re.I)):
                    continue
                text = re.sub(r"\s+", " ", sanitize_text(p.get_text(strip=True))).strip()
                if not text or is_noise_line(text) or text in seen_texts:
                    continue
                seen_texts.add(text)
                lines.append(text)

    if not lines:
        for p in soup.find_all("p", class_=re.compile("^sc")):
            if p.find_parent(class_=re.compile(r"(related|recommend|ranking|pr|ad|pickup)", re.I)):
                continue
            text = re.sub(r"\s+", " ", sanitize_text(p.get_text(strip=True))).strip()
            if not text or is_noise_line(text) or text in seen_texts:
                continue
            seen_texts.add(text)
            lines.append(text)

    return lines, pg_total



def scrape_yahoo_article(item: Tuple[str, str, str, str]) -> Dict[str, str]:
    """Yahoo!ニュース記事の本文を最終ページまで取得する。"""

    link, title, category, _ = item
    all_lines: List[str] = []

    soup, err = fetch_soup(link)

    if soup is None:
        print(f"[取得失敗] {title}: {err}", flush=True)
        return {
            "title": title,
            "body": err or "本文を取得できませんでした。",
            "link": link,
            "category": category,
        }

    # 1ページ目の本文と総ページ数を取得
    first_lines, pg_total = extract_page_paragraphs(soup)
    all_lines.extend(first_lines)

    print(
        f"[ページ確認] {title}: 全{pg_total}ページ",
        flush=True
    )

    fetched_pages = 1

    # 2ページ目から最終ページまで取得
    for page_num in range(2, pg_total + 1):

        page_url = build_page_url(link, page_num)

        page_soup, page_err = fetch_soup(page_url)

        if page_soup is not None:

            page_lines, _ = extract_page_paragraphs(page_soup)

            all_lines.extend(page_lines)
            fetched_pages += 1

            print(
                f"  [取得成功] {page_num}/{pg_total}ページ "
                f"({len(page_lines)}段落)",
                flush=True
            )

        else:
            print(
                f"  [取得失敗] {page_num}/{pg_total}ページ: "
                f"{page_err}",
                flush=True
            )

            # 失敗しても次のページへ進む
            continue

    # 本文を結合
    body = (
        "\n".join(all_lines)
        if all_lines
        else "本文を抽出できませんでした。"
    )

    print(
        f"[記事完了] {title}: "
        f"{fetched_pages}/{pg_total}ページ取得",
        flush=True
    )

    return {
        "title": title,
        "body": body,
        "link": link,
        "category": category,
    }


def is_safe_http_url(url: str) -> bool:
    """javascript: などを防ぎ、http / https のURLのみ許可する。"""
    scheme = urlsplit(url).scheme.lower()
    return scheme in {"http", "https"}


def format_body_paragraphs(body: str) -> List[str]:
    """長すぎる段落を句点単位で適度に分割し、プレビューでも表示・整形しやすくする。"""
    result: List[str] = []
    safe_body = sanitize_text(body)
    for raw_line in safe_body.splitlines():
        cleaned = re.sub(r"\s+", " ", raw_line).strip()
        if not cleaned or is_noise_line(cleaned):
            continue

        if len(cleaned) > 360:
            sentences = re.split(r"(?<=。)", cleaned)
            buf = ""
            for sent in sentences:
                if not sent:
                    continue
                if len(buf) + len(sent) > 240 and buf:
                    result.append(buf.strip())
                    buf = sent
                else:
                    buf += sent
            if buf.strip():
                result.append(buf.strip())
        else:
            result.append(cleaned)
    return result


def build_markdown_text(updated_at: str, articles: List[Dict[str, str]]) -> str:
    """全記事をまとめたMarkdown文字列を生成する。"""
    safe_updated_at = sanitize_text(updated_at).strip()
    lines: List[str] = [
        "# ニュース一覧",
        "",
        f"- 更新日時: {safe_updated_at}",
        f"- 記事数: {len(articles)}件",
        "",
        "---",
        "",
    ]

    for idx, art in enumerate(articles, start=1):
        title = sanitize_text(art.get("title", "No Title")).strip() or "No Title"
        category = sanitize_text(art.get("category", "ニュース")).strip() or "ニュース"
        link = sanitize_text(art.get("link", "")).strip()
        body = sanitize_text(art.get("body", "")).strip()

        lines.append(f"## {idx}. {title}")
        lines.append("")
        lines.append(f"- **カテゴリ**: {category}")
        if is_safe_http_url(link):
            lines.append(f"- **元記事**: [{link}]({link})")
        lines.append("")

        paras = format_body_paragraphs(body)
        if paras:
            for para in paras:
                lines.append(para)
                lines.append("")
        else:
            lines.append("本文がありません。")
            lines.append("")

        lines.append("---")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_markdown(file_path: str, updated_at: str, articles: List[Dict[str, str]]) -> int:
    """Markdownファイルを保存し、書き込んだ文字数を返す。"""
    target = Path(file_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    md_text = build_markdown_text(updated_at, articles)
    with open(target, "w", encoding="utf-8", newline="\n") as f:
        f.write(md_text)
    return len(md_text)


def render_html(
    file_path: str,
    updated_at: str,
    articles: List[Dict[str, str]],
) -> int:
    """MDダウンロードボタン付きのレスポンシブ＆ダークモード対応HTMLを出力する。"""
    article_blocks: List[str] = []
    safe_articles_for_js: List[Dict[str, str]] = []

    for idx, art in enumerate(articles, start=1):
        content_id = f"content_{idx}"
        icon_id = f"icon_{idx}"
        raw_title = sanitize_text(art.get("title", "No Title")).strip() or "No Title"
        raw_category = sanitize_text(art.get("category", "ニュース")).strip() or "ニュース"
        raw_link = sanitize_text(art.get("link", "")).strip()
        valid_link = raw_link if is_safe_http_url(raw_link) else ""

        formatted_paras = format_body_paragraphs(art.get("body", ""))
        formatted_body_text = "\n".join(formatted_paras) if formatted_paras else "本文がありません。"

        safe_title = html.escape(raw_title)
        safe_category = html.escape(raw_category)

        safe_articles_for_js.append({
            "index": str(idx),
            "title": raw_title,
            "category": raw_category,
            "body": formatted_body_text,
            "link": valid_link,
        })

        paragraphs = [f"<p>{html.escape(line)}</p>" for line in formatted_paras]
        safe_body_html = "\n".join(paragraphs) if paragraphs else "<p>本文がありません。</p>"

        if valid_link:
            safe_href = html.escape(valid_link, quote=True)
            source_footer = f"""
      <div class="source-footer">
        <a class="source-link" href="{safe_href}" target="_blank" rel="noopener noreferrer">元記事を開く →</a>
      </div>"""
        else:
            source_footer = ""

        article_blocks.append(f"""
  <article class="card">
    <button type="button" class="title-btn" onclick="toggleContent('{content_id}', '{icon_id}', this)" aria-expanded="false" aria-controls="{content_id}">
      <span class="title-main">
        <span class="title-meta">
          <span class="article-num">{idx}.</span>
          <span class="category-badge">{safe_category}</span>
        </span>
        <span class="title-text">{safe_title}</span>
      </span>
      <span class="toggle-icon" id="{icon_id}" aria-hidden="true">＋</span>
    </button>
    <div class="content" id="{content_id}">
      {safe_body_html}{source_footer}
    </div>
  </article>""")

    articles_html = "\n".join(article_blocks)
    safe_updated_at_html = html.escape(updated_at)
    article_count = len(articles)

    articles_json = json.dumps(safe_articles_for_js, ensure_ascii=False).replace("</", "<\\/")
    updated_at_json = json.dumps(updated_at, ensure_ascii=False).replace("</", "<\\/")

    html_doc = f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>ニュース一覧</title>
<link href="./style1.css" rel="stylesheet" type="text/css" media="all">
<style>
  :root {{
    color-scheme: light dark;
    --bg: #f6f7f9;
    --surface: #ffffff;
    --surface-hover: #f0f4f8;
    --content-bg: #fcfcfd;
    --badge-bg: #eff6ff;
    --badge-border: #bfdbfe;
    --text: #1f2937;
    --muted: #6b7280;
    --accent: #2563eb;
    --border: #e5e7eb;
  }}

  @media (prefers-color-scheme: dark) {{
    :root {{
      --bg: #0f172a;
      --surface: #1e293b;
      --surface-hover: #273549;
      --content-bg: #172033;
      --badge-bg: #1e3a5f;
      --badge-border: #3b6998;
      --text: #e2e8f0;
      --muted: #94a3b8;
      --accent: #60a5fa;
      --border: #334155;
    }}
  }}

  * {{
    box-sizing: border-box;
  }}

  body {{
    margin: 0;
    padding: 16px;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Hiragino Sans", "Yu Gothic", sans-serif;
    font-size: 16px;
    line-height: 1.75;
  }}

  .container {{
    max-width: 820px;
    margin: 0 auto;
  }}

  .header {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px 18px;
    margin-bottom: 16px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    font-size: 0.9rem;
    color: var(--muted);
  }}

  .header-meta {{
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
  }}

  .download-btn {{
    appearance: none;
    border: 1px solid var(--accent);
    background: var(--badge-bg);
    color: var(--accent);
    border-radius: 8px;
    padding: 6px 12px;
    font-size: 0.85rem;
    font-weight: 600;
    cursor: pointer;
    transition: background-color 0.15s ease, opacity 0.15s ease;
    text-decoration: none;
    display: inline-block;
  }}
  
  .download-btn:hover {{
    background: var(--surface-hover);
  }}

  .card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    margin-bottom: 10px;
    overflow: hidden;
  }}

  .title-btn {{
    width: 100%;
    border: none;
    background: var(--surface);
    color: var(--text);
    padding: 14px 16px;
    text-align: left;
    cursor: pointer;
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
    font-size: 1.02rem;
    font-weight: 600;
    line-height: 1.5;
    transition: background-color 0.15s ease;
  }}

  .title-btn:hover {{
    background: var(--surface-hover);
  }}

  .title-main {{
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-width: 0;
  }}

  .title-meta {{
    display: inline-flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }}

  .article-num {{
    color: var(--accent);
    font-weight: 700;
    font-size: 0.95rem;
  }}

  .category-badge {{
    display: inline-block;
    padding: 2px 8px;
    font-size: 0.76rem;
    font-weight: 600;
    line-height: 1.35;
    color: var(--accent);
    background: var(--badge-bg);
    border: 1px solid var(--badge-border);
    border-radius: 999px;
  }}

  .title-text {{
    word-break: break-word;
  }}

  .toggle-icon {{
    flex-shrink: 0;
    color: var(--accent);
    font-weight: 700;
    font-size: 1.1rem;
    line-height: 1.4;
  }}

  .content {{
    display: none;
    padding: 14px 18px 18px;
    border-top: 1px solid var(--border);
    border-left: 4px solid var(--accent);
    background: var(--content-bg);
    word-break: break-word;
  }}

  .content.is-open {{
    display: block !important;
  }}

  .content p {{
    margin: 0 0 0.9em;
  }}

  .content p:last-child {{
    margin-bottom: 0;
  }}

  .source-footer {{
    margin-top: 14px;
    padding-top: 10px;
    border-top: 1px dashed var(--border);
    text-align: right;
  }}

  .source-link {{
    color: var(--accent);
    font-size: 0.9rem;
    font-weight: 600;
    text-decoration: none;
  }}

  .source-link:hover {{
    text-decoration: underline;
  }}

  @media (max-width: 600px) {{
    body {{
      padding: 10px;
      font-size: 15px;
    }}
    .title-btn {{
      padding: 12px 14px;
      font-size: 0.98rem;
    }}
    .content {{
      padding: 12px 14px 16px;
    }}
   .header-actions {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }}
  }}
</style>
<script>
const NEWS_UPDATED_AT = {updated_at_json};
const NEWS_ARTICLES = {articles_json};

function toggleContent(contentId, iconId, btnEl) {{
  const content = document.getElementById(contentId);
  const icon = document.getElementById(iconId);
  if (!content) return;

  const isOpen = content.classList.toggle("is-open");
  if (icon) {{
    icon.textContent = isOpen ? "−" : "＋";
  }}
  if (btnEl) {{
    btnEl.setAttribute("aria-expanded", isOpen ? "true" : "false");
  }}
}}

function buildMarkdownFromArticles() {{
  const lines = [
    "# ニュース一覧",
    "",
    `- 更新日時: ${{NEWS_UPDATED_AT}}`,
    `- 記事数: ${{NEWS_ARTICLES.length}}件`,
    "",
    "---",
    ""
  ];

  for (const art of NEWS_ARTICLES) {{
    const title = (art.title || "No Title").trim() || "No Title";
    const category = (art.category || "ニュース").trim() || "ニュース";
    const link = (art.link || "").trim();
    const body = (art.body || "本文がありません。").trim() || "本文がありません。";

    lines.push(`## ${{art.index}}. ${{title}}`);
    lines.push("");
    lines.push(`- **カテゴリ**: ${{category}}`);
    if (link) {{
      lines.push(`- **元記事**: [${{link}}](${{link}})`);
    }}
    lines.push("");

    for (const rawLine of body.split(/\\r?\\n/)) {{
      const cleaned = rawLine.trim();
      if (cleaned) {{
        lines.push(cleaned);
        lines.push("");
      }}
    }}

    lines.push("---");
    lines.push("");
  }}

  return lines.join("\\n").trimEnd() + "\\n";
}}

function makeFilenameTimestamp() {{
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return (
    `${{now.getFullYear()}}${{pad(now.getMonth() + 1)}}${{pad(now.getDate())}}-` +
    `${{pad(now.getHours())}}${{pad(now.getMinutes())}}${{pad(now.getSeconds())}}`
  );
}}

function downloadMarkdown() {{
  const mdText = buildMarkdownFromArticles();
  const blob = new Blob([mdText], {{ type: "text/markdown;charset=utf-8" }});
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `news_${{makeFilenameTimestamp()}}.md`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}}
</script>
</head>
<body>
<div class="container">
  <header class="header">
    <div class="header-meta">
      <span>更新日時: {safe_updated_at_html}</span>
      <span>記事数: {article_count}件</span>
    </div>
    <div class="header-actions">
      <a class="download-btn" href="./data_2.md" target="_blank" rel="noopener">
        MD形式で表示
      </a>
      <button type="button" class="download-btn" onclick="downloadMarkdown()">
        Markdownをダウンロード
      </button>
    </div>
  </header>
  <main>
{articles_html}
  </main>
</div>
</body>
</html>
"""

    target = Path(file_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding="utf-8", newline="\n") as f:
        f.write(html_doc)
    return len(html_doc)


def xxxxmain():
    targets = collect_articles_from_rss(rss_list)[:20]
    print(f"RSS取得完了: {len(targets)}件", flush=True)

    updated_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    articles = []

    for i, item in enumerate(targets, start=1):
        print(f"記事取得中: {i}/{len(targets)} {item[1]}", flush=True)
        articles.append(scrape_yahoo_article(item))

    print("記事取得完了。ファイル出力開始", flush=True)

    md_len = render_markdown(OUTPUT_MD_PATH, updated_at, articles)
    print("MD出力完了", flush=True)

    html_len = render_html(OUTPUT_HTML_PATH, updated_at, articles)
    print("HTML出力完了", flush=True)

    print(f"収集記事数: {len(articles)}件", flush=True)
    
def main() -> None:
    targets = collect_articles_from_rss(rss_list)
    updated_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with ThreadPoolExecutor(max_workers=4) as executor:
        articles = list(executor.map(scrape_yahoo_article, targets))

    md_len = render_markdown(OUTPUT_MD_PATH, updated_at, articles)
    html_len = render_html(OUTPUT_HTML_PATH, updated_at, articles)

    print(f"収集記事数: {len(articles)}件")
    print(f"MD出力完了: {OUTPUT_MD_PATH} ({md_len}文字)")
    print(f"HTML出力完了: {OUTPUT_HTML_PATH} ({html_len}文字)")

if __name__ == "__main__":
    main()