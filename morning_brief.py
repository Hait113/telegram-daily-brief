import argparse
import html
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

try:
    from zoneinfo import ZoneInfo
except Exception:
    ZoneInfo = None  # type: ignore[assignment]

WEEKDAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAY_NAMES_RU = [
    "Понедельник",
    "Вторник",
    "Среда",
    "Четверг",
    "Пятница",
    "Суббота",
    "Воскресенье",
]

MONTHS_GEN_RU = {
    1: "января",
    2: "февраля",
    3: "марта",
    4: "апреля",
    5: "мая",
    6: "июня",
    7: "июля",
    8: "августа",
    9: "сентября",
    10: "октября",
    11: "ноября",
    12: "декабря",
}

WMO_WEATHER_RU: dict[int, tuple[str, str]] = {
    0: ("☀️", "Ясно"),
    1: ("🌤", "Малооблачно"),
    2: ("⛅", "Переменная облачность"),
    3: ("☁️", "Пасмурно"),
    45: ("🌫", "Туман"),
    48: ("🌫", "Изморозь"),
    51: ("🌦", "Слабая морось"),
    53: ("🌦", "Морось"),
    55: ("🌧", "Сильная морось"),
    56: ("🌨", "Ледяная морось"),
    57: ("🌨", "Сильная ледяная морось"),
    61: ("🌧", "Небольшой дождь"),
    63: ("🌧", "Дождь"),
    65: ("🌧", "Сильный дождь"),
    66: ("🌨", "Ледяной дождь"),
    67: ("🌨", "Сильный ледяной дождь"),
    71: ("❄️", "Небольшой снег"),
    73: ("❄️", "Снег"),
    75: ("❄️", "Сильный снег"),
    77: ("❄️", "Снежные зёрна"),
    80: ("🌦", "Кратковременный дождь"),
    81: ("🌧", "Ливень"),
    82: ("⛈", "Сильный ливень"),
    85: ("🌨", "Снегопад"),
    86: ("🌨", "Сильный снегопад"),
    95: ("⛈", "Гроза"),
    96: ("⛈", "Гроза с градом"),
    99: ("⛈", "Сильная гроза с градом"),
}


def load_config(path: str | Path = "schedule.json") -> dict[str, Any]:
    cfg_path = Path(path)
    if not cfg_path.is_absolute() and not cfg_path.exists():
        cfg_path = Path(__file__).resolve().parent / cfg_path
    with cfg_path.open("r", encoding="utf-8") as f:
        return json.load(f)


def get_timezone(tz_name: str) -> Any:
    if ZoneInfo is not None:
        try:
            return ZoneInfo(tz_name)
        except Exception:
            pass
    return timezone.utc


def get_target_date(
    tz: Any, cli_date: str | None = None, is_evening: bool = False
) -> date:
    raw = (cli_date or os.environ.get("TEST_DATE", "")).strip()
    if raw:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    today = datetime.now(tz).date()
    return today + timedelta(days=1) if is_evening else today


def calc_week_parity(target: date, ref_cfg: dict[str, str]) -> str:
    ref_date = datetime.strptime(ref_cfg["date"], "%Y-%m-%d").date()
    ref_monday = ref_date - timedelta(days=ref_date.weekday())
    target_monday = target - timedelta(days=target.weekday())
    weeks_diff = (target_monday - ref_monday).days // 7

    ref_parity = ref_cfg.get("parity", "odd").lower()
    if weeks_diff % 2 == 0:
        return ref_parity
    return "even" if ref_parity == "odd" else "odd"


def format_daylight_line(sunrise_iso: str, sunset_iso: str) -> str:
    if not sunrise_iso or not sunset_iso:
        return ""
    try:
        sr = datetime.fromisoformat(sunrise_iso)
        ss = datetime.fromisoformat(sunset_iso)
        mins = max(0, int((ss - sr).total_seconds() // 60))
        h, m = divmod(mins, 60)
        return (
            f"🌅 Рассвет <b>{sr.strftime('%H:%M')}</b>  •  "
            f"Закат <b>{ss.strftime('%H:%M')}</b> ({h}ч {m:02d}м)"
        )
    except Exception:
        return ""


def format_temp_diff(diff: int, is_evening: bool) -> str:
    ref_word = "сегодня" if is_evening else "вчера"
    if abs(diff) <= 1:
        return f"примерно как {ref_word}"
    if diff > 0:
        return f"на {diff}°C теплее, чем {ref_word}"
    return f"на {abs(diff)}°C холоднее, чем {ref_word}"


def fetch_weather(
    target: date, lat: float, lon: float, tz_name: str
) -> dict[str, Any] | None:
    prev_day = target - timedelta(days=1)
    params = {
        "latitude": lat,
        "longitude": lon,
        "timezone": tz_name,
        "start_date": prev_day.isoformat(),
        "end_date": target.isoformat(),
        "hourly": (
            "temperature_2m,apparent_temperature,"
            "precipitation_probability,weather_code,wind_speed_10m"
        ),
        "daily": "sunrise,sunset",
        "wind_speed_unit": "ms",
    }
    try:
        resp = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params=params,
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        hourly = data["hourly"]
        daily = data.get("daily", {})

        def pick(key: str, hour: int, day_offset: int = 24) -> float:
            arr = hourly.get(key, [])
            if not arr:
                return 0.0
            idx = day_offset + hour
            if idx >= len(arr):
                idx = hour if hour < len(arr) else len(arr) - 1
            val = arr[idx]
            return float(val) if val is not None else 0.0

        prev_t_day = round(pick("temperature_2m", 14, day_offset=0))
        t_morn = round(pick("temperature_2m", 8))
        t_day = round(pick("temperature_2m", 14))
        t_eve = round(pick("temperature_2m", 20))

        f_morn = round(pick("apparent_temperature", 8))
        f_day = round(pick("apparent_temperature", 14))
        f_eve = round(pick("apparent_temperature", 20))

        offset = 24 if len(hourly.get("wind_speed_10m", [])) >= 48 else 0
        daytime_winds = [
            v for v in hourly.get("wind_speed_10m", [])[offset + 7 : offset + 22] if v is not None
        ]
        daytime_precip = [
            v
            for v in hourly.get("precipitation_probability", [])[offset + 7 : offset + 22]
            if v is not None
        ]
        daytime_codes = [
            v for v in hourly.get("weather_code", [])[offset + 8 : offset + 21] if v is not None
        ]

        wind_max = round(max(daytime_winds), 1) if daytime_winds else 0.0
        precip_max = int(max(daytime_precip)) if daytime_precip else 0
        main_code = max(daytime_codes) if daytime_codes else 0
        emoji, desc = WMO_WEATHER_RU.get(main_code, ("🌡", "Переменная погода"))

        sunrises = daily.get("sunrise") or []
        sunsets = daily.get("sunset") or []
        sunrise_iso = sunrises[-1] if sunrises else ""
        sunset_iso = sunsets[-1] if sunsets else ""

        return {
            "t_morn": t_morn,
            "t_day": t_day,
            "t_eve": t_eve,
            "f_morn": f_morn,
            "f_day": f_day,
            "f_eve": f_eve,
            "temp_diff": t_day - prev_t_day if len(hourly.get("temperature_2m", [])) >= 48 else None,
            "sunrise": sunrise_iso,
            "sunset": sunset_iso,
            "wind_max": wind_max,
            "precip_max": precip_max,
            "emoji": emoji,
            "desc": desc,
        }
    except Exception as exc:
        print(f"[WARN] Ошибка получения погоды: {exc}")
        return None


def build_weather_advice(w: dict[str, Any]) -> str:
    min_feel = min(w["f_morn"], w["f_day"], w["f_eve"])
    day_temp = w["t_day"]
    precip = w["precip_max"]
    wind = w["wind_max"]

    parts: list[str] = []

    if min_feel <= -25:
        parts.append("Очень холодно: тёплый пуховик, термобельё, шапка, шарф и тёплые варежки")
    elif min_feel <= -15:
        parts.append("Морозно: зимняя куртка, тёплая кофта, шапка и перчатки")
    elif min_feel <= -5:
        parts.append("Зимняя куртка или пуховик, шапка и перчатки")
    elif min_feel <= 4:
        parts.append("Демисезонная куртка или лёгкий пуховик, толстовка и шапка")
    elif min_feel <= 12:
        parts.append("Ветровка или осенняя куртка поверх худи/свитера")
    elif min_feel <= 19:
        parts.append("Лёгкая кофта, джинсовка или ветровка — утром прохладнее")
    else:
        parts.append("Футболка и лёгкая одежда, на вечер можно накинуть кофту")

    if wind >= 9:
        parts.append("сильный ветер, лучше с капюшоном")
    elif wind >= 6:
        parts.append("заметный ветер")

    if precip >= 45:
        if day_temp > -1:
            parts.append("возьми зонт ☂️")
        else:
            parts.append("ожидается снег — пригодится капюшон и непромокаемая обувь")
    elif precip >= 25 and day_temp > 1:
        parts.append("возможен небольшой дождь, зонт не помешает")
    else:
        parts.append("зонт не нужен")

    text = "; ".join(parts)
    return text[0].upper() + text[1:] + "."


def get_day_schedule(
    target: date, parity: str, cfg: dict[str, Any]
) -> list[dict[str, Any]]:
    weekday_key = WEEKDAY_KEYS[target.weekday()]
    schedule_cfg = cfg.get("schedule", {})
    bells = cfg.get("bells", {})

    if parity in schedule_cfg:
        raw_items = schedule_cfg.get(parity, {}).get(weekday_key, [])
    else:
        raw_items = schedule_cfg.get(weekday_key, [])

    items: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items, start=1):
        slot = int(item.get("slot", item.get("pair", idx)))
        items.append(
            {
                "slot": slot,
                "time": item.get("time") or bells.get(str(slot), ""),
                "title": item.get("title") or item.get("subject", "Событие"),
                "note": item.get("note") or item.get("teacher", ""),
                "place": item.get("place") or item.get("room", ""),
            }
        )
    items.sort(key=lambda x: (x["slot"], x["time"]))
    return items


def build_checklist(
    target: date, items: list[dict[str, Any]], cfg: dict[str, Any]
) -> list[str]:
    cl_cfg = cfg.get("checklist", {})
    result: list[str] = []

    def add_unique(new_items: list[str]) -> None:
        for entry in new_items:
            if entry not in result:
                result.append(entry)

    add_unique(cl_cfg.get("always", []))

    weekday_key = WEEKDAY_KEYS[target.weekday()]
    add_unique(cl_cfg.get("by_weekday", {}).get(weekday_key, []))

    if items:
        titles_lower = " ".join(i["title"].lower() for i in items)
        for rule in cl_cfg.get("by_keywords", cl_cfg.get("by_subject_keywords", [])):
            keywords = [kw.lower() for kw in rule.get("keywords", [])]
            if any(kw in titles_lower for kw in keywords):
                add_unique(rule.get("items", []))

    return result


def format_temp(val: int) -> str:
    return f"+{val}°C" if val > 0 else f"{val}°C"


def format_message(
    target: date,
    parity: str | None,
    weather: dict[str, Any] | None,
    items: list[dict[str, Any]],
    checklist: list[str],
    city: str,
    subtitle: str,
    is_evening: bool = False,
) -> str:
    weekday_ru = WEEKDAY_NAMES_RU[target.weekday()]
    date_ru = f"{target.day} {MONTHS_GEN_RU[target.month]}"
    day_word = "завтра" if is_evening else "сегодня"
    day_word_cap = "Завтра" if is_evening else "Сегодня"

    if is_evening:
        header = f"🌙 <b>Добрый вечер! На завтра — {weekday_ru}, {date_ru}</b>"
    else:
        header = f"☀️ <b>Доброе утро! {weekday_ru}, {date_ru}</b>"

    lines: list[str] = [header]

    meta_line: list[str] = []
    if subtitle:
        meta_line.append(html.escape(subtitle))
    if parity is not None:
        meta_line.append(
            "<i>Чётная неделя</i>" if parity == "even" else "<i>Нечётная неделя</i>"
        )
    if meta_line:
        lines.append(" • ".join(meta_line))
    lines.append("")

    if weather:
        lines.append(f"{weather['emoji']} <b>{html.escape(city)} — {weather['desc']}</b>")
        diff = weather.get("temp_diff")
        diff_suffix = f" ({format_temp_diff(diff, is_evening)})" if diff is not None else ""
        lines.append(
            f"• Утро: <b>{format_temp(weather['t_morn'])}</b> "
            f"(ощущ. {format_temp(weather['f_morn'])})"
        )
        lines.append(
            f"• День: <b>{format_temp(weather['t_day'])}</b> "
            f"(ощущ. {format_temp(weather['f_day'])}){diff_suffix}"
        )
        lines.append(
            f"• Вечер: <b>{format_temp(weather['t_eve'])}</b> "
            f"(ощущ. {format_temp(weather['f_eve'])})"
        )
        lines.append(
            f"💨 Ветер до <b>{weather['wind_max']} м/с</b>  •  "
            f"💧 Осадки: <b>{weather['precip_max']}%</b>"
        )
        daylight = format_daylight_line(weather.get("sunrise", ""), weather.get("sunset", ""))
        if daylight:
            lines.append(daylight)
        lines.append(f"🧥 <i>{html.escape(build_weather_advice(weather))}</i>")
    else:
        lines.append("🌡 <i>Не удалось загрузить прогноз погоды (Open-Meteo недоступен).</i>")

    lines.append("")
    lines.append(f"📅 <b>План на {day_word}</b>")

    if not items:
        lines.append(f"🎉 <b>{day_word_cap} дел нет — свободный день!</b>")
    else:
        first_time = items[0]["time"].split("-")[0].split("–")[0].strip()
        if first_time:
            lines.append(f"⏰ Старт в <b>{html.escape(first_time)}</b>")
        lines.append("")

        for item in items:
            slot = item["slot"]
            title = html.escape(item["title"])
            meta_parts: list[str] = []
            if item.get("place"):
                meta_parts.append(html.escape(item["place"]))
            if item.get("note"):
                meta_parts.append(html.escape(item["note"]))
            meta = f"\n    <i>{' • '.join(meta_parts)}</i>" if meta_parts else ""
            time_str = f" ({item['time']})" if item["time"] else ""
            lines.append(
                f"<b>{slot}.</b>{html.escape(time_str)} — <b>{title}</b>{meta}"
            )

    if checklist:
        lines.append("")
        lines.append("🎒 <b>Что взять с собой:</b>")
        for entry in checklist:
            lines.append(f"• {html.escape(entry)}")

    return "\n".join(lines)


def send_telegram_message(token: str, chat_id: str, text: str) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    chat_ids = [c.strip() for c in chat_id.split(",") if c.strip()]
    sent_any = False

    for cid in chat_ids:
        payload = {
            "chat_id": cid,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        resp = requests.post(url, json=payload, timeout=20)
        if resp.ok:
            sent_any = True
        else:
            print(f"[WARN] Не удалось отправить в {cid}: {resp.status_code} {resp.text}")

    if not sent_any:
        raise RuntimeError("Не удалось отправить сообщение ни в один чат.")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Telegram Daily Brief Bot")
    parser.add_argument(
        "--date",
        help="Тестовая дата в формате ГГГГ-ММ-ДД (переопределяет TEST_DATE)",
    )
    parser.add_argument(
        "--config",
        default="schedule.json",
        help="Путь к файлу конфигурации (по умолчанию schedule.json)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Вывести сообщение в консоль без отправки в Telegram",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    token = os.environ.get("BOT_TOKEN", "").strip()
    chat_id = os.environ.get("CHAT_ID", "").strip()

    if not args.dry_run and (not token or not chat_id):
        print("[ERROR] Не заданы переменные окружения BOT_TOKEN или CHAT_ID.")
        sys.exit(1)

    cfg = load_config(args.config)
    loc = cfg.get("location", {})
    city = str(loc.get("city", "Москва"))
    lat = float(loc.get("lat", 55.7558))
    lon = float(loc.get("lon", 37.6173))
    tz_name = str(loc.get("timezone", "Europe/Moscow"))
    tz = get_timezone(tz_name)

    subtitle = str(cfg.get("subtitle", cfg.get("group", "")))
    parity_ref = cfg.get("parity_reference")
    use_parity = bool(cfg.get("use_parity", bool(parity_ref)))

    is_evening = datetime.now(tz).hour >= 17
    target = get_target_date(tz, args.date, is_evening=is_evening)

    parity = (
        calc_week_parity(target, parity_ref)
        if (use_parity and parity_ref)
        else None
    )
    weather = fetch_weather(target, lat=lat, lon=lon, tz_name=tz_name)
    items = get_day_schedule(target, parity or "", cfg)
    checklist = build_checklist(target, items, cfg)

    message = format_message(
        target=target,
        parity=parity,
        weather=weather,
        items=items,
        checklist=checklist,
        city=city,
        subtitle=subtitle,
        is_evening=is_evening,
    )

    if args.dry_run:
        print("\n" + "=" * 60)
        print(message)
        print("=" * 60)
        return

    send_telegram_message(token, chat_id, message)
    brief_label = "Вечерний" if is_evening else "Утренний"
    print(f"[INFO] {brief_label} бриф на {target.isoformat()} успешно отправлен.")


if __name__ == "__main__":
    main()
