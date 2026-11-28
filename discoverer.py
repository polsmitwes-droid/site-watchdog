import json, re, time, urllib.parse, urllib.request
from pathlib import Path

QUERIES = [
    "автосервис Иваново запись онлайн сайт",
    "стоматология Иваново запись на прием",
    "салон красоты Иваново онлайн запись",
    "ремонт квартир Иваново рассчитать стоимость",
    "мебель на заказ Иваново каталог",
    "клининг уборка квартир Иваново заказать",
    "доставка цветов Иваново круглосуточно",
    "автошкола Иваново записаться"
]

SKIP_DOMAINS = (
    "yandex.", "2gis.", "vk.com", "avito.", "zoon.", "profi.", "flamp.",
    "yell.", "spravker.", "orgpage.", "cataloxy.", "tiu.", "pulscen.",
    "blizko.", "wildberries.", "ozon.", "youtube.", "instagram.", "facebook.",
    "ok.ru", "t.me", "wikipedia.", "duckduckgo.", "google.", "mail.ru", "rambler."
)

def search_ddg(query: str) -> list[str]:
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        html = resp.read().decode("utf-8", errors="ignore")
    raw_links = re.findall(r'uddg=(https?%3A%2F%2F[^&"\']+)', html)
    found = []
    for enc in raw_links:
        link = urllib.parse.unquote(enc)
        p = urllib.parse.urlparse(link)
        host = p.netloc.lower()
        if not host or any(bad in host for bad in SKIP_DOMAINS):
            continue
        if not (host.endswith(".ru") or host.endswith(".com") or host.endswith(".pro") or host.endswith(".top") or host.endswith(".online")):
            continue
        root_url = f"{p.scheme}://{host}/"
        if root_url not in found:
            found.append(root_url)
    return found

def main(limit_new: int = 10) -> None:
    sites_file = Path("sites.json")
    sites = json.loads(sites_file.read_text(encoding="utf-8")) if sites_file.exists() else []
    known_hosts = {urllib.parse.urlparse(s["url"]).netloc.lower().replace("www.", "") for s in sites}

    added = 0
    for q in QUERIES:
        if added >= limit_new:
            break
        try:
            candidates = search_ddg(q)
            time.sleep(1.2)
        except Exception as e:
            print(f"[SEARCH ERR] {q}: {e}")
            continue

        for cand in candidates:
            host = urllib.parse.urlparse(cand).netloc.lower().replace("www.", "")
            if host in known_hosts:
                continue
            try:
                req = urllib.request.Request(cand, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    if resp.getcode() != 200:
                        continue
                    page = resp.read(30_000).decode("utf-8", errors="ignore")
                m = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
                title = re.sub(r"\s+", " ", m.group(1)).strip()[:42] if m else host
                sites.append({"name": title or host, "url": cand, "check_form": True})
                known_hosts.add(host)
                added += 1
                print(f"[+ COMPANY] {title} -> {cand}")
                if added >= limit_new:
                    break
            except Exception:
                continue

    if added:
        sites_file.write_text(json.dumps(sites, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Discovery finished. Added: {added} | Total companies: {len(sites)}")

if __name__ == "__main__":
    main()
