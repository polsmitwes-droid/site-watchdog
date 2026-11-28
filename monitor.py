import json, os, re, socket, ssl, time, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

def send_tg(text: str) -> None:
    tok = os.environ.get("TG_BOT_TOKEN", "").strip()
    cid = os.environ.get("TG_CHAT_ID", "").strip()
    if not tok or not cid:
        print("[TG SKIP] No credentials")
        return
    data = urllib.parse.urlencode({"chat_id": cid, "text": text, "parse_mode": "HTML"}).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage", data=data), timeout=15)
    except Exception as e:
        print(f"[TG ERR] {e}")

def check_ssl_days(hostname: str) -> int | None:
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((hostname, 443), timeout=10) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as ssock:
                cert = ssock.getpeercert()
                exp = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                return (exp - datetime.now(timezone.utc)).days
    except Exception:
        return None

def probe_site(item: dict) -> dict:
    url = item["url"]
    parsed = urlparse(url)
    t0 = time.monotonic()
    ssl_days = check_ssl_days(parsed.hostname) if parsed.scheme == "https" and parsed.hostname else None
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; SiteWatchdog/1.0)"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            code = resp.getcode()
            html = resp.read(250_000).decode("utf-8", errors="ignore")
            ms = int((time.monotonic() - t0) * 1000)
            if code >= 400:
                return {"ok": False, "code": code, "ms": ms, "ssl_days": ssl_days, "reason": f"HTTP {code}"}
            if item.get("check_form"):
                has_form = bool(re.search(r"<form\b|type=[\"']submit[\"']", html, re.I))
                if not has_form:
                    return {"ok": False, "code": code, "ms": ms, "ssl_days": ssl_days, "reason": "Форма заявки (<form>) не найдена"}
            kw = item.get("keyword", "").strip()
            if kw and kw.lower() not in html.lower():
                return {"ok": False, "code": code, "ms": ms, "ssl_days": ssl_days, "reason": f"Нет ключевого слова: {kw}"}
            return {"ok": True, "code": code, "ms": ms, "ssl_days": ssl_days, "reason": "OK"}
    except Exception as e:
        ms = int((time.monotonic() - t0) * 1000)
        return {"ok": False, "code": 0, "ms": ms, "ssl_days": ssl_days, "reason": str(e)[:120]}

def main() -> None:
    sites = json.loads(Path("sites.json").read_text(encoding="utf-8"))
    state_path = Path("state.json")
    prev_state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    now = datetime.now(timezone.utc)
    now_iso = now.strftime("%Y-%m-%d %H:%M UTC")
    today = now.strftime("%Y-%m-%d")

    results, alerts, new_state = [], [], {}
    for s in sites:
        url = s["url"]
        res = probe_site(s)
        old = prev_state.get(url, {"ok": True, "down_since": None, "ssl_warn_date": ""})
        down_since = old.get("down_since")
        ssl_warn_date = old.get("ssl_warn_date", "")

        if not res["ok"] and old.get("ok", True):
            down_since = int(now.timestamp())
            alerts.append(f"🚨 <b>СБОЙ: {s['name']}</b>\nURL: {url}\nПричина: <code>{res['reason']}</code>")
        elif res["ok"] and not old.get("ok", True):
            mins = max(1, int((now.timestamp() - (down_since or now.timestamp())) // 60))
            down_since = None
            alerts.append(f"✅ <b>ВОССТАНОВЛЕН: {s['name']}</b>\nURL: {url}\nВремя простоя: ~{mins} мин.")

        if res["ssl_days"] is not None and res["ssl_days"] <= 14 and ssl_warn_date != today:
            ssl_warn_date = today
            alerts.append(f"⚠️ <b>SSL истекает через {res['ssl_days']} дн.: {s['name']}</b>\nURL: {url}")

        new_state[url] = {"ok": res["ok"], "down_since": down_since, "ssl_warn_date": ssl_warn_date}
        results.append({"name": s["name"], "url": url, "check_form": bool(s.get("check_form")), **res})
        print(f"[{'OK' if res['ok'] else 'FAIL'}] {s['name']} -> {res['reason']} ({res['ms']}ms, SSL={res['ssl_days']}d)")

    state_path.write_text(json.dumps(new_state, ensure_ascii=False, indent=2), encoding="utf-8")
    Path("status.json").write_text(json.dumps({"updated_at": now_iso, "sites": results}, ensure_ascii=False, indent=2), encoding="utf-8")

    if alerts:
        send_tg("🛡 <b>Site & Form Watchdog</b>\n\n" + "\n\n".join(alerts))

if __name__ == "__main__":
    main()
