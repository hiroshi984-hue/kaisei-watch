#!/usr/bin/env python3
"""厚労省の審議会ページを見て、新しい回を Gemini で要約し data/items.json に追加する。

- RSS は使わず、公開されている開催状況ページ(表)を直接読む。
- 画面には要約と原文リンクだけを載せ、資料の本文は保存しない。
- 追加された項目は auto=true(未確認)の印が付く。
- GEMINI_API_KEY が無い、または取得に失敗した場合も、既存データはそのまま残す。
"""
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA = "Mozilla/5.0 (compatible; kaisei-watch/1.0; internal use)"
MODEL = os.environ.get("GEMINI_MODEL") or "gemini-flash-latest"
API_KEY = os.environ.get("GEMINI_API_KEY", "")
LOG = []
DEADLINE = time.time() + 12 * 60  # 全体の時間の上限(秒)


def log(msg):
    print(msg, flush=True)
    LOG.append(msg)


def load_json(path, default):
    try:
        with open(os.path.join(ROOT, path), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_json(path, data):
    with open(os.path.join(ROOT, path), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")


def fetch(url, binary=False, limit=8_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        data = r.read(limit)
    return data if binary else data.decode("utf-8", errors="replace")


# ---------- 表の読み取り ----------
class TableParser(HTMLParser):
    def __init__(self, base):
        super().__init__()
        self.base = base
        self.rows = []
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = {"text": "", "links": []}
        elif tag == "a" and self._cell is not None and a.get("href"):
            self._cell["links"].append({"href": urljoin(self.base, a["href"]), "text": ""})

    def handle_data(self, data):
        if self._cell is not None:
            self._cell["text"] += data
            if self._cell["links"]:
                self._cell["links"][-1]["text"] += data

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(self._cell)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if len(self._row) >= 3:
                self.rows.append(self._row)
            self._row = None


def parse_date(text):
    m = re.search(r"令和\s*(\d+)年\s*(\d+)月\s*(\d+)日", text)
    if m:
        return date(2018 + int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r"(\d{4})年\s*(\d+)月\s*(\d+)日", text)
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


def norm(s):
    return re.sub(r"\s+", " ", s).strip()


def list_meetings(src):
    html = fetch(src["url"])
    p = TableParser(src["url"])
    p.feed(html)
    out = []
    for row in p.rows:
        kai = norm(row[0]["text"])
        d = parse_date(row[1]["text"])
        if not re.match(r"^第\s*\d+\s*回$", kai) or not d:
            continue
        kai = re.sub(r"\s+", "", kai)
        links = [l for c in row for l in c["links"]]
        shiryo = next((l["href"] for l in links if "資料" in l["text"]), None)
        out.append({
            "kai": kai,
            "date": d,
            "agenda": norm(row[2]["text"]),
            "shiryo": shiryo,
            "page": next((l["href"] for l in links if "開催案内" in l["text"]), None),
        })
    return out


# ---------- 資料の読み取り ----------
def pdf_text(data, max_chars):
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        reader = PdfReader(io.BytesIO(data))
        buf = []
        n = 0
        for i, page in enumerate(reader.pages):
            if i >= 30 or time.time() > DEADLINE:
                break
            t = page.extract_text() or ""
            buf.append(t)
            n += len(t)
            if n >= max_chars:
                break
        return norm(" ".join(buf))[:max_chars]
    except Exception as e:  # noqa: BLE001
        log(f"  PDFの読み取りに失敗: {e}")
        return ""


def gather_docs(shiryo_url, budget=24000):
    if not shiryo_url:
        return ""
    try:
        html = fetch(shiryo_url)
    except Exception as e:  # noqa: BLE001
        log(f"  資料ページを取得できません: {e}")
        return ""
    pdfs = []
    for m in re.finditer(r'href="([^"]+\.pdf)"', html):
        u = urljoin(shiryo_url, m.group(1))
        if u not in pdfs:
            pdfs.append(u)
    text = ""
    for u in pdfs[:3]:
        if len(text) >= budget or time.time() > DEADLINE:
            break
        try:
            time.sleep(1)
            t = pdf_text(fetch(u, binary=True), budget - len(text))
            if t:
                text += f"\n[資料 {u.rsplit('/', 1)[-1]}]\n{t}"
        except Exception as e:  # noqa: BLE001
            log(f"  PDFを取得できません: {e}")
    return text


# ---------- Gemini ----------
def build_prompt(src, mt, docs, services):
    svc = "\n".join(f"- {k}: {v}" for k, v in services.items())
    return f"""あなたは、介護・障害福祉の事業所の管理者に向けて、制度改正の情報を整理する担当です。
次の審議会の回について、下の対象サービスに関係する内容だけを、管理者が読みやすく短くまとめてください。

# ルール
- 書かれていないことは書かない。わからないことは「資料で確認」と書く。
- 「案」「方向」「検討中」「決定」を区別する。確定していないものを断定しない。
- 原文の文章をそのまま写さず、自分の言葉で短く言い換える。
- 事業所名や個人情報は扱わない。
- 会議の開催日が{date.today().isoformat()}より後なら、まだ開催されていない。「開催予定」とし、議論の内容を断定しない。
- 対象サービスが議題や資料に直接出てこない場合は relevant を false にする。就労系・障害児支援・施設入所だけの回は false。

# 対象サービス(idを使う)
{svc}

# 審議会の回
{src['name']} {mt['kai']}({mt['date'].isoformat()})
議題: {mt['agenda']}

# 資料から抜き出した文章(一部)
{docs or '(資料の本文は取得できていません。議題だけで判断してください)'}

# 出力(JSONのみ)
{{
 "relevant": 対象サービスに関係があれば true、なければ false,
 "imp": "high"(加算・減算・基準・算定要件・単価などの具体案) / "mid"(方向性や論点) / "low"(参考),
 "stage": "案" / "方向" / "検討中" / "議論" / "決定" / "報告" のどれか,
 "title": 40文字以内の見出し,
 "points": 2〜4個の要点。各60文字以内,
 "check": 管理者が確認すべきことを1文で(80文字以内。提案の形で),
 "svc": 関係する対象サービスのid(配列)
}}"""


def call_gemini(prompt):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }).encode("utf-8")
    headers = {"Content-Type": "application/json", "x-goog-api-key": API_KEY}
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, data=body, headers=headers)
            with urllib.request.urlopen(req, timeout=90) as r:
                res = json.loads(r.read().decode("utf-8"))
            text = res["candidates"][0]["content"]["parts"][0]["text"]
            fence = chr(96) * 3
            if text.startswith(fence):
                text = text.strip(chr(96)).removeprefix("json").strip()
            data = json.loads(text)
            if isinstance(data, list):
                data = data[0] if data and isinstance(data[0], dict) else {}
            return data
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 503) and attempt < 3:
                wait = 20 * (attempt + 1)
                log(f"  Gemini が混み合っています({e.code})。{wait}秒待って再試行")
                time.sleep(wait)
                continue
            raise RuntimeError(f"Gemini エラー {e.code}") from None
    raise RuntimeError("Gemini から結果を得られませんでした")


def to_item(src, mt, r, services):
    svc = [s for s in (r.get("svc") or []) if s in services]
    imp = r.get("imp") if r.get("imp") in ("high", "mid", "low") else "low"
    points = [str(p)[:120] for p in (r.get("points") or [])][:4]
    link = mt["shiryo"] or mt["page"] or src["url"]
    return {
        "id": f"{src['key']}:{mt['kai']}",
        "imp": imp,
        "stage": str(r.get("stage") or "議論")[:6],
        "date": mt["date"].isoformat(),
        "dateLabel": f"{mt['date'].month}/{mt['date'].day} {mt['kai']} {src['name']}",
        "area": src["area"],
        "title": str(r.get("title") or mt["agenda"])[:80],
        "points": points,
        "check": str(r.get("check") or "資料で確認してください。")[:160],
        "svc": svc,
        "auto": True,
        "src": [{"t": "厚労省", "n": f"{mt['kai']} 資料", "u": link}],
    }


def main():
    cfg = load_json("config/sources.json", {})
    items = load_json("data/items.json", [])
    seen = set(load_json("data/seen.json", []))
    services = cfg.get("services", {})
    since = date.today() - timedelta(days=cfg.get("recent_days", 60))
    added = 0

    if not API_KEY:
        log("GEMINI_API_KEY が設定されていないため、新規の要約はスキップします。")
    else:
        for src in cfg.get("sources", []):
            log(f"== {src['name']}")
            try:
                meetings = list_meetings(src)
            except Exception as e:  # noqa: BLE001
                log(f"  一覧を取得できません: {e}")
                continue
            if not meetings:
                log("  表を読み取れませんでした(ページの構成が変わった可能性があります)")
                continue
            new = [m for m in meetings if f"{src['key']}:{m['kai']}" not in seen and m["date"] >= since]
            new.sort(key=lambda m: m["date"], reverse=True)
            for mt in new[: cfg.get("max_new_per_source", 3)]:
                if time.time() > DEADLINE:
                    log("   時間の上限に達したため、残りは次回に回します")
                    break
                key = f"{src['key']}:{mt['kai']}"
                log(f"  新規: {mt['kai']} {mt['date']} {mt['agenda'][:40]}")
                try:
                    docs = gather_docs(mt["shiryo"])
                    r = call_gemini(build_prompt(src, mt, docs, services))
                    seen.add(key)
                    if r.get("relevant"):
                        items.append(to_item(src, mt, r, services))
                        added += 1
                    else:
                        log("   対象サービスに関係なしと判断")
                except Exception as e:  # noqa: BLE001
                    log(f"   失敗(次回また試します): {e}")
                time.sleep(8)  # 無料枠の1分あたりの回数に配慮

    items.sort(key=lambda i: i.get("date", ""), reverse=True)
    save_json("data/items.json", items)
    save_json("data/seen.json", sorted(seen))
    log(f"追加 {added} 件 / 合計 {len(items)} 件")

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("### 更新ログ\n\n" + "\n".join(f"- {l}" for l in LOG) + "\n")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print(f"予期しないエラー: {e}", file=sys.stderr)
        sys.exit(1)
