import json, os, re, socket, ssl, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

def check_ssl(hostname: str) -> tuple[int | None, str]:
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((hostname, 443), timeout=7) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as ssock:
                cert = ssock.getpeercert()
                exp = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                return (exp - datetime.now(timezone.utc)).days, "ok"
    except ssl.SSLCertVerificationError as e:
        msg = str(e).lower()
        if "self-signed" in msg or "unable to get local issuer" in msg:
            return None, "ru_ca"
        return None, "ssl_err"
    except Exception:
        return None, "conn_err"

def send_tg(text: str) -> None:
    tok = os.environ.get("TG_BOT_TOKEN", "").strip()
    cid = os.environ.get("TG_CHAT_ID", "").strip()
    if not tok or not cid:
        return
    data = urllib.parse.urlencode({"chat_id": cid, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": "true"}).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage", data=data), timeout=15)
    except Exception as e:
        print(f"[TG ERR] {e}")

def extract_contacts(html: str) -> dict:
    tg_match = re.findall(r"https?://(?:t\.me|telegram\.me)/([a-zA-Z0-9_]{4,32})", html, re.I)
    tg_clean = [u for u in tg_match if u.lower() not in ("share", "joinchat", "s", "addstickers")]

    wa_match = re.findall(r"https?://(?:wa\.me|api\.whatsapp\.com/send\?phone=)(\d{10,15})", html, re.I)
    vk_match = re.findall(r"https?://vk\.com/([a-zA-Z0-9_.]{3,40})", html, re.I)
    vk_clean = [u for u in vk_match if u.lower() not in ("share.php", "widget_community.php", "video", "photo")]

    emails = re.findall(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", html)
    emails_clean = [e for e in emails if not e.lower().endswith((".png", ".jpg", ".jpeg", ".svg", ".webp", ".css", ".js", "sentry.io", "example.com"))]

    phones = re.findall(r"(?:\+7|8)[\s\-\(]*\d{3}[\s\-\)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}", html)
    phone_norm = ""
    if phones:
        digits = re.sub(r"\D", "", phones[0])
        if len(digits) == 11:
            phone_norm = "+7" + digits[1:]

    return {
        "tg": f"https://t.me/{tg_clean[0]}" if tg_clean else "",
        "wa": f"https://wa.me/{wa_match[0]}" if wa_match else "",
        "vk": f"https://vk.com/{vk_clean[0]}" if vk_clean else "",
        "email": emails_clean[0] if emails_clean else "",
        "phone": phone_norm
    }

def build_pitch(item: dict) -> str:
    issues_txt = "; ".join(item["issues"]) if item["issues"] else "риск тихого отвала формы заявок без уведомлений"
    return (
        f"Добрый день! Заметил на вашем сайте {item['domain']} технический нюанс: {issues_txt}. "
        f"Из-за этого часть обращений клиентов с рекламы может теряться или попадать под штрафы. "
        f"Подскажите, кому можно коротко скинуть скрин и детали проверки?"
    )

def audit_site(site: dict) -> dict:
    url = site["url"].strip()
    parsed = urllib.parse.urlparse(url)
    domain = parsed.netloc or url
    ssl_days, ssl_state = check_ssl(domain.split(":")[0]) if parsed.scheme == "https" else (None, "http")

    t0 = time.monotonic()
    status, html, err = 0, "", ""
    ctx = ssl._create_unverified_context() if ssl_state == "ru_ca" else None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"})
        with urllib.request.urlopen(req, timeout=12, context=ctx) as resp:
            status = resp.getcode()
            html = resp.read(250_000).decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as e:
        status = e.code
        err = f"HTTP {e.code}"
    except Exception as e:
        err = str(e)[:80]

    ms = int((time.monotonic() - t0) * 1000)
    has_form = bool(re.search(r"<form\b|type=[\"']?(tel|email)[\"']?|t-form|b24-form|marquiz|amoforms|envybox", html, re.I))
    has_viewport = bool(re.search(r"name=[\"']?viewport[\"']?", html, re.I))
    has_privacy = bool(re.search(r"политик[аиу]\s+конфиденциальност|персональн\w+\s+данн|152-?фз|privacy", html, re.I))
    contacts = extract_contacts(html) if status == 200 else {"tg": "", "wa": "", "vk": "", "email": "", "phone": ""}

    issues = []
    score = 100
    if status != 200:
        issues.append(f"сайт недоступен ({err or status})")
        score -= 55
    if ms > 2500:
        issues.append(f"медленная загрузка ({ms} мс)")
        score -= 15
    if ssl_state == "ru_ca":
        issues.append("сертификат Минцифры РФ (часть браузеров выдает предупреждение)")
        score -= 10
    elif ssl_state == "ssl_err":
        issues.append("ошибка SSL-сертификата")
        score -= 30
    elif ssl_days is not None and ssl_days < 14:
        issues.append(f"SSL истекает через {ssl_days} дн.")
        score -= 20
    if status == 200 and not has_form:
        issues.append("на главной не найдена форма захвата заявок")
        score -= 15
    if status == 200 and has_form and not has_privacy:
        issues.append("форма заявок без политики ПДн (риск по 152-ФЗ)")
        score -= 20
    if status == 200 and not has_viewport:
        issues.append("нет мобильной адаптации (viewport)")
        score -= 10

    score = max(0, score)
    if status == 0:
        lead_tier = "DEAD"
        issues = ["домен не отвечает (возможно, компания переехала на новый сайт или закрылась)"]
    else:
        lead_tier = "HOT" if score <= 75 else ("WARM" if score < 95 else "OK")

    res = {
        "name": site.get("name", domain),
        "domain": domain,
        "url": url,
        "status": status,
        "ms": ms,
        "ssl_days": ssl_days if ssl_days is not None else ("РФ" if ssl_state == "ru_ca" else None),
        "has_form": has_form,
        "has_privacy": has_privacy,
        "has_viewport": has_viewport,
        "contacts": contacts,
        "score": score,
        "lead_tier": lead_tier,
        "issues": issues
    }
    res["pitch"] = build_pitch(res)
    return res

def main() -> None:
    sites_file = Path("sites.json")
    audit_file = Path("audit.json")
    prev_tiers = {}
    if audit_file.exists():
        try:
            old_data = json.loads(audit_file.read_text(encoding="utf-8"))
            prev_tiers = {s["url"]: s.get("lead_tier") for s in old_data.get("sites", [])}
        except Exception:
            pass

    sites = json.loads(sites_file.read_text(encoding="utf-8"))
    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(audit_site, sites))

    order = {"HOT": 0, "WARM": 1, "OK": 2, "DEAD": 3}
    results.sort(key=lambda x: (order.get(x["lead_tier"], 9), x["score"]))

    new_hot = [r for r in results if r["lead_tier"] == "HOT" and prev_tiers.get(r["url"]) != "HOT"]
    report = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "total": len(results),
        "hot_leads": sum(1 for r in results if r["lead_tier"] == "HOT"),
        "sites": results
    }
    audit_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Audited {len(results)} sites | HOT leads: {report['hot_leads']} | New HOT: {len(new_hot)}")

    if new_hot and prev_tiers:
        lines = [f"🎯 <b>Новые B2B-лиды (+{len(new_hot)}, всего HOT: {report['hot_leads']}):</b>"]
        for item in new_hot[:4]:
            c = item["contacts"]
            c_str = " | ".join(v for v in [c["tg"], c["wa"], c["phone"], c["email"]] if v) or "контакты на сайте"
            lines.append(f"\n• <b>{item['name']}</b> ({item['domain']}) — {item['score']}/100\nПроблема: {', '.join(item['issues'])}\nСвязь: {c_str}")
        send_tg("\n".join(lines))

if __name__ == "__main__":
    main()
