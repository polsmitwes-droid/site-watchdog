import json, os, re, socket, ssl, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

def check_ssl_days(hostname: str) -> tuple[int | None, str]:
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((hostname, 443), timeout=8) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as ssock:
                cert = ssock.getpeercert()
                exp = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                return (exp - datetime.now(timezone.utc)).days, "ok"
    except ssl.SSLCertVerificationError as e:
        if "self-signed" in str(e).lower() or "unable to get local issuer" in str(e).lower():
            return None, "ru_ca"
        return None, "ssl_err"
    except Exception:
        return None, "conn_err" 

def build_pitch_llm(item: dict) -> str | None:
    key = os.environ.get("LLM_API_KEY", "").strip()
    if not key:
        return None
    prompt = (
        "Ты — технический аудитор веб-сайтов для малого бизнеса в РФ. Напиши короткое, вежливое и конкретное сообщение "
        "владельцу сайта (3-4 предложения, без воды и канцелярита) о найденной проблеме, из-за которой он теряет заявки, "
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
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "B2BAuditor/1.0"}
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return json.loads(resp.read().decode())["choices"][0]["message"]["content"].strip()
    except Exception:
        return None

def build_pitch_fallback(item: dict) -> str:
    issues_txt = "; ".join(item["issues"]) if item["issues"] else "критических сбоев не найдено, но форма заявок не контролируется 24/7"
    return (
        f"Здравствуйте! Проверил работу вашего сайта {item['domain']}: {issues_txt}. "
        f"Из-за таких сбоев рекламный бюджет уходит впустую, а клиенты не могут оставить заявку. "
        f"Могу подключить автоматический контроль доступности, SSL и отправки заявок каждые 30 минут с мгновенными оповещениями."
    )

def audit_site(site: dict) -> dict:
    url = site["url"].strip()
    parsed = urllib.parse.urlparse(url)
    domain = parsed.netloc or url
    t0 = time.monotonic()
    status, html, err = 0, "", ""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; SiteWatchdogB2B/2.0)"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            status = resp.getcode()
            html = resp.read(250_000).decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as e:
        status = e.code
        err = f"HTTP {e.code}"
    except Exception as e:
        err = str(e)[:80]

    ms = int((time.monotonic() - t0) * 1000)
    ssl_days, ssl_state = check_ssl_days(domain.split(":")[0]) if parsed.scheme == "https" else (None, "http")

    has_form = bool(re.search(r"<form\b|type=[\"']?(tel|email)[\"']?|t-form|b24-form|marquiz", html, re.I))
    has_viewport = bool(re.search(r"name=[\"']?viewport[\"']?", html, re.I))

    issues = []
    score = 100
    if status == 0 and ssl_state == "ru_ca":
        issues.append("сертификат Минцифры РФ (нужна проверка из РФ)")
        score -= 15
    elif status != 200:
        issues.append(f"сайт недоступен ({err or status})")
        score -= 55
    if ms > 2500:
        issues.append(f"медленная загрузка ({ms} мс)")
        score -= 15
    if ssl_days is None and parsed.scheme == "https" and ssl_state == "ssl_err":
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
    lead_tier = "HOT" if score <= 75 else ("WARM" if score < 95 else "OK")
    res = {
        "name": site.get("name", domain),
        "domain": domain,
        "url": url,
        "status": status,
        "ms": ms,
        "ssl_days": ssl_days,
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
    if not sites_file.exists():
        sites_file.write_text(json.dumps([{"name": "Example", "url": "https://example.com", "check_form": True}], indent=2), encoding="utf-8")
    sites = json.loads(sites_file.read_text(encoding="utf-8"))
    results = [audit_site(s) for s in sites]
    results.sort(key=lambda x: x["score"])

    report = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "total": len(results),
        "hot_leads": sum(1 for r in results if r["lead_tier"] == "HOT"),
        "sites": results
    }
    Path("audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Audited {len(results)} sites | HOT leads: {report['hot_leads']}")

if __name__ == "__main__":
    main()
