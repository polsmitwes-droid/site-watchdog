import json, random, re, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

NICHES = [
    "автосервис", "стоматология", "салон красоты", "барбершоп",
    "ремонт квартир", "пластиковые окна", "натяжные потолки", "мебель на заказ",
    "клининг уборка", "доставка цветов", "ветеринарная клиника", "медицинский центр",
    "автошкола", "юридические услуги", "бухгалтерские услуги", "грузоперевозки",
    "бурение скважин", "строительство домов бань", "шиномонтаж", "детейлинг",
    "ремонт бытовой техники", "ремонт телефонов ноутбуков", "остекление балконов",
    "двери входные межкомнатные", "септики под ключ", "кондиционеры монтаж"
]

CITIES = [
    "Иваново", "Шуя", "Кинешма", "Кохма", "Вичуга", "Фурманов", "Тейково", "Родники",
    "Владимир", "Кострома", "Ярославль", "Ковров", "Муром", "Рыбинск"
]

MODIFIERS = [
    "запись онлайн", "оставить заявку", "рассчитать стоимость", "официальный сайт"
]

SKIP_DOMAINS = (
    "yandex.", "2gis.", "vk.com", "avito.", "zoon.", "profi.", "flamp.",
    "yell.", "spravker.", "orgpage.", "cataloxy.", "tiu.", "pulscen.",
    "blizko.", "wildberries.", "ozon.", "youtube.", "instagram.", "facebook.",
    "ok.ru", "t.me", "wikipedia.", "duckduckgo.", "google.", "mail.ru", "rambler.",
    "irecommend.", "otzovik.", "rabota.", "hh.ru", "superjob.", "cian.", "domclick.",
    "auto.ru", "drom.", "banki.ru", "sravni.", "kp.ru", "aif.ru", "ria.ru"
)

def build_query_matrix() -> list[str]:
    combos = [f"{n} {c} {m}" for c in CITIES for n in NICHES for m in MODIFIERS]
    random.Random(42).shuffle(combos)
    return combos

def search_ddg(query: str) -> list[str]:
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"
    })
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
        if not host.endswith((".ru", ".рф", ".com", ".pro", ".top", ".online", ".su")):
            continue
        root_url = f"{p.scheme}://{host}/"
        if root_url not in found:
            found.append(root_url)
    return found

def probe_candidate(cand: str) -> dict | None:
    try:
        req = urllib.request.Request(cand, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0"
        })
        with urllib.request.urlopen(req, timeout=8) as resp:
            if resp.getcode() != 200:
                return None
            page = resp.read(40_000).decode("utf-8", errors="ignore")
        m = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
        raw_title = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
        host = urllib.parse.urlparse(cand).netloc
        title = raw_title[:48] if raw_title and len(raw_title) > 2 else host
        return {"name": title, "url": cand, "check_form": True}
    except Exception:
        return None

def main(queries_per_run: int = 22, limit_new: int = 120) -> None:
    sites_file = Path("sites.json")
    state_file = Path("discovery_state.json")

    sites = json.loads(sites_file.read_text(encoding="utf-8")) if sites_file.exists() else []
    known_hosts = {urllib.parse.urlparse(s["url"]).netloc.lower().replace("www.", "") for s in sites}

    matrix = build_query_matrix()
    state = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {"cursor": 0}
    cursor = int(state.get("cursor", 0))
    if cursor >= len(matrix):
        cursor = 0

    batch = matrix[cursor:cursor + queries_per_run]
    state["cursor"] = cursor + len(batch)
    state["total_queries"] = len(matrix)
    state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")

    candidates = []
    seen_cand_hosts = set()
    for q in batch:
        try:
            links = search_ddg(q)
            for link in links:
                h = urllib.parse.urlparse(link).netloc.lower().replace("www.", "")
                if h not in known_hosts and h not in seen_cand_hosts:
                    seen_cand_hosts.add(h)
                    candidates.append(link)
            time.sleep(0.8)
        except Exception as e:
            print(f"[SEARCH WARN] {q}: {e}")

    candidates = candidates[:limit_new * 2]
    added = 0
    with ThreadPoolExecutor(max_workers=15) as pool:
        futures = {pool.submit(probe_candidate, c): c for c in candidates}
        for fut in as_completed(futures):
            if added >= limit_new:
                break
            item = fut.result()
            if item:
                h = urllib.parse.urlparse(item["url"]).netloc.lower().replace("www.", "")
                if h not in known_hosts:
                    known_hosts.add(h)
                    sites.append(item)
                    added += 1

    if added:
        sites_file.write_text(json.dumps(sites, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Batch {cursor}..{state['cursor']}/{len(matrix)} | Added: +{added} | Total companies: {len(sites)}")

if __name__ == "__main__":
    main()
