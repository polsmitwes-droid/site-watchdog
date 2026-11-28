import json, os, re, socket, ssl, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

def check_ssl(hostname: str) -> tuple[int | None, str]:
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((hostname, 443), timeout=8) as sock:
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

def build_pitch_llm(item: dict) -> str | None:
    key = os.environ.get("LLM_API_KEY", "").strip()
    if not key:
        return None
    prompt = (
        "Ты — технический аудитор веб-сайтов для малого бизнеса в РФ. Напиши короткое, вежливое и конкретное сообщение "
        "владельцу сайта (3-4 предложения, без воды) о найденной проблеме, из-за которой он теряет заявки, "
        "и предложи подключить автоматический круглосуточный контроль сайта и форм заявок.\n"
        f"Данные аудита: {json.dumps(item, ensure_ascii=False)}"
    )
    payload = {
        "model": "openai/gpt-oss-120b",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.4,
        "max_tokens": 350,
        "reasoning_effort": "low"
    }
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "B2BAuditor/2.1"}
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return json.loads(resp.read().decode())["choices"][0]["message"]["content"].strip()
    except Exception:
        return None

def build_pitch_fallback(item: dict) -> str:
    issues_txt = "; ".join(item["issues"]) if item["issues"] else "критических сбоев не найдено, но отправка заявок с сайта не контролируется 24/7"
    return (
        f"Здравствуйте! Проверил работу вашего сайта {item['domain']}: {issues_txt}. "
        f"Из-за таких сбоев рекламный бюджет уходит впустую, а клиенты не могут оставить заявку. "
        f"Могу подключить автоматический контроль доступности, SSL и форм заявок каждые 30 минут с мгновенными оповещениями."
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
        with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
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
        "has_viewport": has_viewport,
        "score": score,
        "lead_tier": lead_tier,
        "issues": issues
    }
    res["pitch"] = build_pitch_llm(res) or build_pitch_fallback(res)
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
    results = [audit_site(s) for s in sites]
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
        lines = [f"🎯 <b>Новые B2B-лиды ({len(new_hot)}):</b>"]
        for item in new_hot[:3]:
            lines.append(f"\n• <b>{item['name']}</b> ({item['domain']}) — {item['score']}/100\nПроблема: {', '.join(item['issues'])}\n<i>{item['pitch']}</i>")
        send_tg("\n".join(lines))

if __name__ == "__main__":
    main()
