# -*- coding: utf-8 -*-
"""Aurora Weather Widget — Apple-style Liquid Glass Weather Card (Open-Meteo)."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import threading
import time
import urllib.parse
import urllib.request

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QVBoxLayout,
)

from paths import DATA_ROOT
from widgets import AuroraBaseWindow, DIALOG_QSS, MENU_QSS, make_apple_font

WEATHER_CACHE_PATH = DATA_ROOT / "cache" / "weather_cache.json"
_RETRY_DELAYS_MS: tuple[int, ...] = (10_000, 15_000, 20_000, 30_000)


@dataclass(frozen=True)
class HourlyPoint:
    label: str
    temp: int
    wmo_code: int
    is_day: bool
    is_sunset: bool = False


@dataclass(frozen=True)
class WeatherData:
    city: str
    temp: int | None = None
    high: int | None = None
    low: int | None = None
    wmo_code: int = 0
    is_day: bool = True
    condition: str = "加载中"
    hourly: tuple[HourlyPoint, ...] = ()
    updated_ok: bool = False
    error: str = ""
    is_cached: bool = False


def save_weather_cache(data: WeatherData, path: Path | None = None):
    """Persist last known valid WeatherData so boot before campus-net login stays populated."""
    if not data.updated_ok or data.temp is None:
        return
    target = path or WEATHER_CACHE_PATH
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "city": data.city,
            "temp": data.temp,
            "high": data.high,
            "low": data.low,
            "wmo_code": data.wmo_code,
            "is_day": data.is_day,
            "condition": data.condition,
            "hourly": [
                {
                    "label": hp.label,
                    "temp": hp.temp,
                    "wmo_code": hp.wmo_code,
                    "is_day": hp.is_day,
                    "is_sunset": hp.is_sunset,
                }
                for hp in data.hourly
            ],
            "saved_at": time.time(),
        }
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(target)
    except OSError:
        pass


def load_weather_cache(city: str, max_age_sec: float = 18 * 3600, path: Path | None = None) -> WeatherData | None:
    """Load cached WeatherData for `city` if present and within `max_age_sec`."""
    target = path or WEATHER_CACHE_PATH
    if not target.exists():
        return None
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if str(raw.get("city") or "") != str(city or ""):
            return None
        saved_at = float(raw.get("saved_at", 0.0))
        if time.time() - saved_at > max_age_sec:
            return None
        hourly = tuple(
            HourlyPoint(
                label=str(item["label"]),
                temp=int(item["temp"]),
                wmo_code=int(item["wmo_code"]),
                is_day=bool(item["is_day"]),
                is_sunset=bool(item.get("is_sunset", False)),
            )
            for item in raw.get("hourly") or []
        )
        return WeatherData(
            city=str(raw["city"]),
            temp=int(raw["temp"]) if raw.get("temp") is not None else None,
            high=int(raw["high"]) if raw.get("high") is not None else None,
            low=int(raw["low"]) if raw.get("low") is not None else None,
            wmo_code=int(raw.get("wmo_code", 0)),
            is_day=bool(raw.get("is_day", True)),
            condition=str(raw.get("condition") or "多云"),
            hourly=hourly,
            updated_ok=True,
            error="",
            is_cached=True,
        )
    except Exception:
        return None


_PRESET_CITIES: tuple[tuple[str, float, float, str], ...] = (
    ("北京", 39.9075, 116.39723, "54511"),
    ("上海", 31.2222, 121.4581, "58367"),
    ("广州", 23.1167, 113.25, "59287"),
    ("深圳", 22.5455, 114.0683, "59493"),
    ("杭州", 30.2936, 120.1614, "58457"),
    ("成都", 30.6667, 104.0667, "56294"),
)

_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_OPEN_METEO_COOLDOWN_UNTIL = 0.0


def _open_json_direct(url: str, timeout: float = 5.0) -> dict:
    """Fetch JSON directly, bypassing any stale/closed local proxy settings."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 AuroraDesktop/1.2"})
    with _DIRECT_OPENER.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _open_json_auto(url: str, timeout: float = 4.0) -> dict:
    """Try system proxy first, then fall back to direct connection."""
    req = urllib.request.Request(url, headers={"User-Agent": "AuroraDesktop/1.2"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        with _DIRECT_OPENER.open(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))


def cn_text_to_wmo_code(text: str) -> int:
    """Map Chinese weather condition text (e.g. from CMA) to a WMO weather code."""
    t = (text or "").strip()
    if "雷" in t:
        return 95
    if any(k in t for k in ("雪", "冰雹", "冻")):
        return 73
    if "暴雨" in t or "大雨" in t:
        return 65
    if "中雨" in t:
        return 63
    if "雨" in t:
        return 61
    if any(k in t for k in ("雾", "霾", "沙", "尘")):
        return 45
    if "阴" in t:
        return 3
    if "多云" in t:
        return 1
    if "晴" in t:
        return 0
    return 1


def wmo_code_to_cn_and_kind(code: int, is_day: bool = True) -> tuple[str, str]:
    """Map WMO weather code + day/night flag to (Chinese condition label, vector icon kind)."""
    c = int(code)
    if c == 0:
        return ("晴", "sun" if is_day else "moon")
    if c in (1, 2):
        return ("多云", "partly" if is_day else "moon")
    if c == 3:
        return ("阴", "cloud")
    if c in (45, 48):
        return ("雾", "fog")
    if c in (51, 53, 55, 56, 57):
        return ("毛毛雨", "rain")
    if c in (61, 63, 80, 81):
        return ("小雨" if c in (61, 80) else "中雨", "rain")
    if c in (65, 66, 67, 82):
        return ("大雨", "rain")
    if c in (71, 73, 75, 77, 85, 86):
        return ("雪", "snow")
    if c in (95, 96, 99):
        return ("雷阵雨", "storm")
    return ("多云", "partly" if is_day else "moon")


def fetch_open_meteo_weather(city: str, lat: float, lon: float, timeout: float = 4.5) -> WeatherData:
    """Fetch current weather + 6-hour forecast + today's high/low from Open-Meteo."""
    url = (
        f"https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat:.4f}&longitude={lon:.4f}"
        f"&current=temperature_2m,weather_code,is_day"
        f"&hourly=temperature_2m,weather_code,is_day"
        f"&daily=temperature_2m_max,temperature_2m_min,sunset"
        f"&forecast_days=2&timezone=auto"
    )
    payload = _open_json_auto(url, timeout=timeout)

    cur = payload.get("current", {})
    cur_temp = cur.get("temperature_2m")
    cur_code = int(cur.get("weather_code", 0) or 0)
    cur_day = bool(cur.get("is_day", 1))
    cur_time_str = str(cur.get("time", ""))

    daily = payload.get("daily", {})
    highs = daily.get("temperature_2m_max") or []
    lows = daily.get("temperature_2m_min") or []
    sunsets = daily.get("sunset") or []
    high = int(round(float(highs[0]))) if highs else None
    low = int(round(float(lows[0]))) if lows else None

    sunset_hour_prefix = ""
    if sunsets:
        # e.g. "2026-11-27T16:51" -> "2026-11-27T16" (or round up if >=30min)
        s_str = str(sunsets[0])
        try:
            dt_ss = datetime.fromisoformat(s_str)
            ss_hour = dt_ss.hour + (1 if dt_ss.minute >= 35 else 0)
            sunset_hour_prefix = f"{dt_ss.strftime('%Y-%m-%d')}T{ss_hour:02d}"
        except Exception:
            sunset_hour_prefix = s_str[:13]

    hourly_raw = payload.get("hourly", {})
    h_times = hourly_raw.get("time") or []
    h_temps = hourly_raw.get("temperature_2m") or []
    h_codes = hourly_raw.get("weather_code") or []
    h_days = hourly_raw.get("is_day") or []

    start_idx = 0
    cur_hour_prefix = cur_time_str[:13] if len(cur_time_str) >= 13 else ""
    if cur_hour_prefix and h_times:
        for i, t_str in enumerate(h_times):
            if str(t_str).startswith(cur_hour_prefix):
                start_idx = i
                break

    points: list[HourlyPoint] = []
    for offset in range(6):
        idx = start_idx + offset
        if idx >= len(h_times) or idx >= len(h_temps):
            break
        t_str = str(h_times[idx])
        if offset == 0:
            lbl = "现在"
            t_val = int(round(float(cur_temp))) if cur_temp is not None else int(round(float(h_temps[idx])))
            w_code = cur_code
            is_d = cur_day
        else:
            hour_num = int(t_str[11:13]) if len(t_str) >= 13 else 0
            lbl = f"{hour_num}时"
            t_val = int(round(float(h_temps[idx])))
            w_code = int(h_codes[idx]) if idx < len(h_codes) else cur_code
            is_d = bool(h_days[idx]) if idx < len(h_days) else True

        is_ss = bool(offset > 0 and sunset_hour_prefix and t_str.startswith(sunset_hour_prefix))
        points.append(HourlyPoint(label=lbl, temp=t_val, wmo_code=w_code, is_day=is_d, is_sunset=is_ss))

    cond_label, _ = wmo_code_to_cn_and_kind(cur_code, cur_day)
    return WeatherData(
        city=city,
        temp=int(round(float(cur_temp))) if cur_temp is not None else None,
        high=high,
        low=low,
        wmo_code=cur_code,
        is_day=cur_day,
        condition=cond_label,
        hourly=tuple(points),
        updated_ok=True,
    )


def search_cities_cma(query: str) -> list[dict]:
    """Search cities directly via China Meteorological Administration (no VPN required)."""
    q = (query or "").strip()
    if not q:
        return []
    url = f"https://weather.cma.cn/api/autocomplete?q={urllib.parse.quote(q)}"
    payload = _open_json_direct(url, timeout=4.5)
    raw_list = payload.get("data") or []
    results = []
    q_low = q.lower()
    for entry in raw_list:
        parts = str(entry).split("|")
        if len(parts) < 2:
            continue
        sid = parts[0].strip()
        cn_name = parts[1].strip()
        en_name = parts[2].strip() if len(parts) > 2 else ""
        country = parts[3].strip() if len(parts) > 3 else ""
        if not sid or not cn_name:
            continue
        is_cn = 0 if ("中国" in country or sid.isdigit()) else 1
        is_exact = 0 if (cn_name == q or en_name.lower() == q_low) else 1
        results.append(
            (
                (is_exact, is_cn, len(cn_name)),
                {
                    "name": cn_name,
                    "admin1": en_name if en_name != cn_name else "",
                    "country": country,
                    "station_id": sid,
                    "lat": 0.0,
                    "lon": 0.0,
                },
            )
        )
    results.sort(key=lambda item: item[0])
    return [item[1] for item in results[:8]]


def search_cities_open_meteo(query: str) -> list[dict]:
    """Search cities via Open-Meteo geocoding API."""
    q = (query or "").strip()
    if not q:
        return []
    url = (
        f"https://geocoding-api.open-meteo.com/v1/search"
        f"?name={urllib.parse.quote(q)}&count=6&language=zh"
    )
    payload = _open_json_auto(url, timeout=4.5)
    results = []
    for item in payload.get("results") or []:
        results.append(
            {
                "name": str(item.get("name") or q),
                "admin1": str(item.get("admin1") or ""),
                "country": str(item.get("country") or ""),
                "station_id": "",
                "lat": float(item.get("latitude", 39.9075)),
                "lon": float(item.get("longitude", 116.39723)),
            }
        )
    return results


def search_cities(query: str) -> list[dict]:
    """Search cities using fast China-direct CMA first, falling back to Open-Meteo."""
    last_err: Exception | None = None
    try:
        cma_rows = search_cities_cma(query)
        if cma_rows:
            return cma_rows
    except Exception as e:
        last_err = e

    try:
        return search_cities_open_meteo(query)
    except Exception:
        if last_err is not None:
            raise last_err
        raise


def fetch_cma_weather(city: str, station_id: str = "", lat: float = 0.0, lon: float = 0.0) -> WeatherData:
    """Fetch live weather & forecast directly from China Meteorological Administration (no VPN)."""
    sid = (station_id or "").strip()
    if not sid:
        matches = search_cities_cma(city)
        if not matches:
            raise ValueError(f"CMA station not found for {city}")
        exact = next((m for m in matches if m["name"] == city), matches[0])
        sid = exact["station_id"]

    url = f"https://weather.cma.cn/api/weather/view?stationid={urllib.parse.quote(sid)}"
    payload = _open_json_direct(url, timeout=5.0)
    data = payload.get("data") or {}
    loc = data.get("location") or {}
    now_obj = data.get("now") or {}
    daily_list = data.get("daily") or []
    today = daily_list[0] if daily_list else {}

    cur_temp_raw = now_obj.get("temperature")
    if cur_temp_raw is None:
        raise ValueError("CMA response missing current temperature")
    cur_temp = float(cur_temp_raw)

    high = int(round(float(today["high"]))) if today.get("high") is not None else int(round(cur_temp))
    low = int(round(float(today["low"]))) if today.get("low") is not None else int(round(cur_temp))

    now_dt = datetime.now()
    cur_h = now_dt.hour
    is_day_now = 6 <= cur_h < 18
    day_text = str(today.get("dayText") or "晴")
    night_text = str(today.get("nightText") or day_text)
    cur_cond = day_text if is_day_now else night_text
    cur_wmo = cn_text_to_wmo_code(cur_cond)

    def _diurnal_temp(hour_f: float) -> float:
        # Realistic diurnal curve: trough around 05:00, peak around 14:00
        phase = (hour_f - 5.0) / 24.0 * 2.0 * math.pi - math.pi / 2.0
        norm = 0.5 + 0.5 * math.sin(phase)
        return low + (high - low) * norm

    base_offset = cur_temp - _diurnal_temp(float(cur_h))
    sunset_h = 17 if now_dt.month in (11, 12, 1, 2) else 18

    points: list[HourlyPoint] = []
    for offset in range(6):
        slot_dt = now_dt + timedelta(hours=offset)
        h = slot_dt.hour
        is_d = 6 <= h < 18
        if offset == 0:
            lbl = "现在"
            t_val = int(round(cur_temp))
            cond_txt = cur_cond
        else:
            lbl = f"{h}时"
            decay = max(0.25, 1.0 - offset * 0.14)
            est = _diurnal_temp(float(h)) + base_offset * decay
            t_val = int(round(max(float(low) - 1.0, min(float(high) + 1.0, est))))
            cond_txt = day_text if is_d else night_text
        points.append(
            HourlyPoint(
                label=lbl,
                temp=t_val,
                wmo_code=cn_text_to_wmo_code(cond_txt),
                is_day=is_d,
                is_sunset=(offset > 0 and h == sunset_h),
            )
        )

    cma_lat = float(loc.get("latitude") or lat or 0.0)
    cma_lon = float(loc.get("longitude") or lon or 0.0)
    _ = (cma_lat, cma_lon)

    return WeatherData(
        city=str(loc.get("name") or city),
        temp=int(round(cur_temp)),
        high=high,
        low=low,
        wmo_code=cur_wmo,
        is_day=is_day_now,
        condition=cur_cond,
        hourly=tuple(points),
        updated_ok=True,
    )


def fetch_weather(city: str, lat: float, lon: float, station_id: str = "") -> WeatherData:
    """Fetch weather using China-direct CMA first (instant without VPN), enriched by Open-Meteo if reachable."""
    global _OPEN_METEO_COOLDOWN_UNTIL
    cma_data: WeatherData | None = None
    cma_err: Exception | None = None
    try:
        cma_data = fetch_cma_weather(city, station_id=station_id, lat=lat, lon=lon)
    except Exception as e:
        cma_err = e

    # Optionally enrich hourly strip with Open-Meteo only when reachable (skip during cooldown)
    now_mono = time.monotonic()
    if cma_data is not None:
        if lat and lon and now_mono >= _OPEN_METEO_COOLDOWN_UNTIL:
            try:
                om = fetch_open_meteo_weather(cma_data.city, lat, lon, timeout=1.8)
                if om.updated_ok and om.hourly:
                    return WeatherData(
                        city=cma_data.city,
                        temp=cma_data.temp,
                        high=om.high if om.high is not None else cma_data.high,
                        low=om.low if om.low is not None else cma_data.low,
                        wmo_code=cma_data.wmo_code,
                        is_day=cma_data.is_day,
                        condition=cma_data.condition,
                        hourly=om.hourly,
                        updated_ok=True,
                    )
            except Exception:
                _OPEN_METEO_COOLDOWN_UNTIL = now_mono + 300.0
        return cma_data

    try:
        return fetch_open_meteo_weather(city, lat, lon, timeout=5.0)
    except Exception:
        if cma_err is not None:
            raise cma_err
        raise


class CityPickerDialog(QDialog):
    """Sleek Aurora city search & quick preset selector dialog."""

    _searchDone = Signal(list, str)

    def __init__(self, current_city: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("选择天气城市")
        self.setModal(True)
        self.setFixedWidth(400)
        self.setStyleSheet(DIALOG_QSS)
        self._chosen: dict | None = None
        self._searchDone.connect(self._on_search_results)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        lbl_top = QLabel(f"当前城市：{current_city}（输入中文或拼音搜索，或点下方常用城市）")
        lbl_top.setWordWrap(True)
        lbl_top.setStyleSheet("color: #cbd5e1; font-size: 12px;")
        lay.addWidget(lbl_top)

        search_row = QHBoxLayout()
        self.edit_query = QLineEdit()
        self.edit_query.setPlaceholderText("输入城市名，例如：上海、杭州、Tokyo...")
        self.edit_query.returnPressed.connect(self._trigger_search)
        self.btn_search = QPushButton("搜索")
        self.btn_search.setObjectName("primaryBtn")
        self.btn_search.clicked.connect(self._trigger_search)
        search_row.addWidget(self.edit_query, 1)
        search_row.addWidget(self.btn_search)
        lay.addLayout(search_row)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(6)
        for name, lat, lon, sid in _PRESET_CITIES:
            btn = QPushButton(name)
            btn.setStyleSheet("padding: 4px 10px; font-size: 12px;")
            btn.clicked.connect(lambda _=False, n=name, la=lat, lo=lon, s=sid: self._pick_and_accept(n, la, lo, s))
            preset_row.addWidget(btn)
        lay.addLayout(preset_row)

        self.list_results = QListWidget()
        self.list_results.setFixedHeight(165)
        self.list_results.setStyleSheet(
            "QListWidget { background: #0b1120; border: 1px solid rgba(255,255,255,25); border-radius: 9px; padding: 4px; }"
            "QListWidget::item { padding: 7px 10px; border-radius: 6px; color: #e2e8f0; }"
            "QListWidget::item:selected { background: rgba(45, 212, 191, 65); color: #ffffff; }"
        )
        self.list_results.itemDoubleClicked.connect(self._accept_selected)
        lay.addWidget(self.list_results)

        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("color: #94a3b8; font-size: 11px;")
        lay.addWidget(self.lbl_status)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_cancel = QPushButton("取消")
        btn_ok = QPushButton("确定")
        btn_ok.setObjectName("primaryBtn")
        btn_cancel.clicked.connect(self.reject)
        btn_ok.clicked.connect(self._accept_selected)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_ok)
        lay.addLayout(btn_row)

    def _trigger_search(self):
        q = self.edit_query.text().strip()
        if not q:
            return
        self.lbl_status.setText("正在搜索城市...")
        self.btn_search.setEnabled(False)

        def _worker():
            try:
                rows = search_cities(q)
                err = ""
            except Exception as e:
                rows = []
                err = str(e)
            try:
                self._searchDone.emit(rows, err)
            except RuntimeError:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _on_search_results(self, rows: list, err: str):
        self.btn_search.setEnabled(True)
        self.list_results.clear()
        if err:
            self.lbl_status.setText(f"搜索失败：{err}")
            return
        if not rows:
            self.lbl_status.setText("未找到匹配城市，请尝试更完整的名称")
            return
        self.lbl_status.setText(f"找到 {len(rows)} 个结果，双击或点确定切换")
        for r in rows:
            parts = [p for p in (r["name"], r["admin1"], r["country"]) if p]
            item = QListWidgetItem(" · ".join(parts))
            item.setData(
                Qt.UserRole,
                {
                    "city": r["name"],
                    "lat": r["lat"],
                    "lon": r["lon"],
                    "station_id": r.get("station_id", ""),
                },
            )
            self.list_results.addItem(item)
        self.list_results.setCurrentRow(0)

    def _pick_and_accept(self, city: str, lat: float, lon: float, station_id: str = ""):
        self._chosen = {"city": city, "lat": lat, "lon": lon, "station_id": station_id}
        self.accept()

    def _accept_selected(self):
        cur = self.list_results.currentItem()
        if cur is not None:
            self._chosen = dict(cur.data(Qt.UserRole))
            self.accept()

    def get_selected_city(self) -> dict | None:
        return self._chosen


class AuroraWeatherWidget(AuroraBaseWindow):
    """4x2 Apple-style liquid-glass Weather card with live Open-Meteo data & city picker."""

    closeWeatherRequested = Signal()
    cityConfigChanged = Signal(dict)
    _weatherFetched = Signal(object)

    CARD_WIDTH = 368
    CARD_HEIGHT = 166
    RADIUS = 20.0

    def __init__(
        self,
        weather_cfg: dict | None = None,
        allow_drag_provider=None,
        theme_provider=None,
        opacity_provider=None,
        snap_manager=None,
    ):
        super().__init__(
            allow_drag_provider=allow_drag_provider,
            theme_provider=theme_provider,
            opacity_provider=opacity_provider,
            snap_manager=snap_manager,
        )
        self.group_key = "__AURORA_WEATHER__"
        self.title = "WEATHER · 极光天气"
        self.setFixedSize(self.CARD_WIDTH, self.CARD_HEIGHT)

        cfg = dict(weather_cfg or {})
        self._city = str(cfg.get("city") or "北京")
        self._lat = float(cfg.get("lat", 39.9075))
        self._lon = float(cfg.get("lon", 116.39723))
        self._station_id = str(cfg.get("station_id") or "")

        self._data = load_weather_cache(self._city) or WeatherData(city=self._city, condition="刷新中")
        self._city_rect = QRectF(16.0, 12.0, 150.0, 26.0)
        self._hover_city = False
        self._pressed_city = False
        self._fetching = False
        self._closed = False
        self._retry_attempt = 0

        self._weatherFetched.connect(self._on_weather_fetched)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(20 * 60 * 1000)  # 20 minutes
        self._refresh_timer.timeout.connect(self.refresh_weather)
        self._refresh_timer.start()

        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self.refresh_weather)

        self.refresh_weather()

    def shutdown(self):
        self._closed = True
        self._refresh_timer.stop()
        self._retry_timer.stop()

    def set_city(self, city: str, lat: float, lon: float, emit_signal: bool = True, station_id: str = ""):
        self._city = str(city or "北京")
        self._lat = float(lat)
        self._lon = float(lon)
        self._station_id = str(station_id or "")
        self._retry_attempt = 0
        self._retry_timer.stop()
        self._data = load_weather_cache(self._city) or WeatherData(city=self._city, condition="刷新中")
        self.update()
        if emit_signal:
            self.cityConfigChanged.emit(
                {"city": self._city, "lat": self._lat, "lon": self._lon, "station_id": self._station_id}
            )
        self.refresh_weather()

    def set_weather_data(self, data: WeatherData):
        """Directly inject WeatherData (useful for tests or external updates)."""
        self._data = data
        self.update()

    def refresh_weather(self):
        if self._fetching:
            return
        self._fetching = True
        city, lat, lon, sid = self._city, self._lat, self._lon, self._station_id

        def _worker():
            try:
                res = fetch_weather(city, lat, lon, station_id=sid)
            except Exception as e:
                res = WeatherData(city=city, condition="待联网", updated_ok=False, error=str(e))
            if not self._closed:
                try:
                    self._weatherFetched.emit(res)
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, name="AuroraWeatherFetch", daemon=True).start()

    def _on_weather_fetched(self, data: WeatherData):
        self._fetching = False
        if data.updated_ok:
            self._retry_attempt = 0
            self._retry_timer.stop()
            self._data = data
            if not data.is_cached:
                save_weather_cache(data)
        else:
            if self._data.updated_ok:
                self._data = replace(self._data, is_cached=True)
            else:
                self._data = data
            delay = _RETRY_DELAYS_MS[min(self._retry_attempt, len(_RETRY_DELAYS_MS) - 1)]
            self._retry_attempt += 1
            if not self._closed:
                self._retry_timer.start(delay)
        self.update()

    def open_city_picker(self):
        self.set_menu_open(True)
        dlg = CityPickerDialog(self._city, self)
        ok = dlg.exec()
        self.set_menu_open(False)
        if ok:
            picked = dlg.get_selected_city()
            if picked:
                self.set_city(
                    picked["city"],
                    picked["lat"],
                    picked["lon"],
                    emit_signal=True,
                    station_id=picked.get("station_id", ""),
                )

    # ------------------------------------------------------------ interactions
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self._city_rect.contains(event.position()):
                self._pressed_city = True
                self.update()
                return
            if self._allow_drag_provider():
                self._begin_smart_drag(event.globalPosition().toPoint())
            else:
                self._dragging = True
                self._drag_moved = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if not self._dragging:
            hov = self._city_rect.contains(event.position())
            if hov != self._hover_city:
                self._hover_city = hov
                self.setCursor(Qt.PointingHandCursor if hov else Qt.ArrowCursor)
                self.update()
        if self._dragging and (event.buttons() & Qt.LeftButton):
            if self._allow_drag_provider():
                self._move_smart_drag(event.globalPosition().toPoint(), event.modifiers())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._pressed_city:
            self._pressed_city = False
            if self._city_rect.contains(event.position()):
                self.open_city_picker()
            self.update()
            return
        was_clean_click = self._dragging and not self._drag_moved
        if self._allow_drag_provider():
            self._end_smart_drag()
        else:
            self._dragging = False
            self._drag_moved = False
        if was_clean_click and event.position().y() >= 96.0 and not self._data.hourly and self._data.error:
            self.refresh_weather()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        self._hover_city = False
        self._pressed_city = False
        self.setCursor(Qt.ArrowCursor)
        super().leaveEvent(event)

    def contextMenuEvent(self, event):
        self.set_menu_open(True)
        menu = QMenu(self)
        menu.setStyleSheet(MENU_QSS)
        act_refresh = menu.addAction("🔄 立即刷新天气")
        act_city = menu.addAction(f"🌍 切换城市（当前：{self._city}）...")
        menu.addSeparator()
        act_close = menu.addAction("关闭天气小组件（可在主控台/托盘重开）")

        chosen = menu.exec(event.globalPos())
        self.set_menu_open(False)
        if chosen == act_refresh:
            self.refresh_weather()
        elif chosen == act_city:
            self.open_city_picker()
        elif chosen == act_close:
            self.closeWeatherRequested.emit()

    # --------------------------------------------------------------- painting
    def _draw_cloud(self, painter: QPainter, cx: float, cy: float, r: float, tint: QColor):
        painter.save()
        painter.setPen(Qt.NoPen)
        grad = QLinearGradient(cx, cy - r * 0.7, cx, cy + r * 0.5)
        grad.setColorAt(0.0, tint)
        grad.setColorAt(1.0, QColor(205, 222, 244, tint.alpha()))
        painter.setBrush(grad)
        painter.drawEllipse(QPointF(cx - r * 0.42, cy + r * 0.08), r * 0.44, r * 0.36)
        painter.drawEllipse(QPointF(cx + r * 0.05, cy - r * 0.14), r * 0.48, r * 0.42)
        painter.drawEllipse(QPointF(cx + r * 0.50, cy + r * 0.12), r * 0.36, r * 0.30)
        painter.drawRoundedRect(QRectF(cx - r * 0.62, cy - r * 0.02, r * 1.24, r * 0.42), r * 0.2, r * 0.2)
        painter.restore()

    def _draw_sun(self, painter: QPainter, cx: float, cy: float, r: float):
        painter.save()
        # Soft outer glow
        glow = QRadialGradient(QPointF(cx, cy), r * 1.35)
        glow.setColorAt(0.0, QColor(253, 224, 71, 95))
        glow.setColorAt(1.0, QColor(253, 224, 71, 0))
        painter.setBrush(glow)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(cx, cy), r * 1.35, r * 1.35)

        # Rays
        painter.setPen(QPen(QColor("#fde047"), max(1.4, r * 0.16), Qt.SolidLine, Qt.RoundCap))
        for i in range(8):
            ang = i * (math.pi / 4.0)
            p1 = QPointF(cx + math.cos(ang) * r * 0.70, cy + math.sin(ang) * r * 0.70)
            p2 = QPointF(cx + math.cos(ang) * r * 0.96, cy + math.sin(ang) * r * 0.96)
            painter.drawLine(p1, p2)

        core = QRadialGradient(QPointF(cx - r * 0.15, cy - r * 0.15), r * 0.65)
        core.setColorAt(0.0, QColor("#fef08a"))
        core.setColorAt(1.0, QColor("#f59e0b"))
        painter.setBrush(core)
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(cx, cy), r * 0.48, r * 0.48)
        painter.restore()

    def _draw_weather_icon(self, painter: QPainter, center: QPointF, size: float, kind: str):
        cx, cy = center.x(), center.y()
        r = size * 0.48
        painter.save()

        if kind == "sun":
            self._draw_sun(painter, cx, cy, r)
        elif kind == "partly":
            self._draw_sun(painter, cx + r * 0.34, cy - r * 0.26, r * 0.56)
            self._draw_cloud(painter, cx - r * 0.08, cy + r * 0.16, r * 0.80, QColor(248, 250, 255, 246))
        elif kind == "cloud":
            self._draw_cloud(painter, cx, cy + r * 0.05, r * 0.90, QColor(240, 246, 255, 240))
        elif kind == "fog":
            self._draw_cloud(painter, cx, cy - r * 0.08, r * 0.78, QColor(226, 236, 250, 220))
            painter.setPen(QPen(QColor(226, 238, 255, 195), max(1.3, r * 0.14), Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(cx - r * 0.55, cy + r * 0.44), QPointF(cx + r * 0.55, cy + r * 0.44))
            painter.drawLine(QPointF(cx - r * 0.38, cy + r * 0.68), QPointF(cx + r * 0.42, cy + r * 0.68))
        elif kind == "rain":
            self._draw_cloud(painter, cx, cy - r * 0.16, r * 0.80, QColor(232, 242, 255, 240))
            painter.setPen(QPen(QColor("#60a5fa"), max(1.4, r * 0.16), Qt.SolidLine, Qt.RoundCap))
            for dx in (-0.34, 0.0, 0.34):
                x0 = cx + dx * r
                painter.drawLine(QPointF(x0, cy + r * 0.32), QPointF(x0 - r * 0.12, cy + r * 0.68))
        elif kind == "snow":
            self._draw_cloud(painter, cx, cy - r * 0.16, r * 0.80, QColor(238, 246, 255, 242))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#e0f2fe"))
            for dx, dy in ((-0.32, 0.46), (0.0, 0.62), (0.32, 0.46)):
                painter.drawEllipse(QPointF(cx + dx * r, cy + dy * r), max(1.3, r * 0.13), max(1.3, r * 0.13))
        elif kind == "storm":
            self._draw_cloud(painter, cx, cy - r * 0.16, r * 0.80, QColor(210, 224, 245, 235))
            bolt = QPolygonF([
                QPointF(cx + r * 0.06, cy + r * 0.16),
                QPointF(cx - r * 0.18, cy + r * 0.48),
                QPointF(cx + r * 0.02, cy + r * 0.48),
                QPointF(cx - r * 0.12, cy + r * 0.82),
                QPointF(cx + r * 0.24, cy + r * 0.40),
                QPointF(cx + r * 0.03, cy + r * 0.40),
            ])
            painter.setBrush(QColor("#fde047"))
            painter.setPen(Qt.NoPen)
            painter.drawPolygon(bolt)
        elif kind == "sunset":
            # Golden half sun over horizon
            painter.setBrush(QColor("#fbbf24"))
            painter.setPen(Qt.NoPen)
            painter.drawChord(QRectF(cx - r * 0.48, cy - r * 0.16, r * 0.96, r * 0.96), 0, 180 * 16)
            painter.setPen(QPen(QColor("#fde047"), max(1.3, r * 0.14), Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(cx, cy - r * 0.62), QPointF(cx, cy - r * 0.34))
            painter.drawLine(QPointF(cx - r * 0.50, cy - r * 0.34), QPointF(cx - r * 0.35, cy - r * 0.18))
            painter.drawLine(QPointF(cx + r * 0.50, cy - r * 0.34), QPointF(cx + r * 0.35, cy - r * 0.18))
            painter.setPen(QPen(QColor(255, 255, 255, 220), max(1.4, r * 0.15), Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(cx - r * 0.72, cy + r * 0.34), QPointF(cx + r * 0.72, cy + r * 0.34))
        else:  # "moon"
            moon = QPainterPath()
            moon.addEllipse(QPointF(cx, cy), r * 0.58, r * 0.58)
            cut = QPainterPath()
            cut.addEllipse(QPointF(cx + r * 0.28, cy - r * 0.18), r * 0.48, r * 0.48)
            crescent = moon.subtracted(cut)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(248, 250, 255, 245))
            painter.drawPath(crescent)
            # Tiny sparkle star
            sx, sy = cx + r * 0.46, cy - r * 0.36
            sr = max(1.6, r * 0.18)
            painter.setPen(QPen(QColor("#fef08a"), 1.2, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(sx - sr, sy), QPointF(sx + sr, sy))
            painter.drawLine(QPointF(sx, sy - sr), QPointF(sx, sy + sr))

        painter.restore()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, self.RADIUS, self.RADIUS)
        painter.setClipPath(clip_path)

        # Subtle atmospheric sky gradient tint over Acrylic glass
        sky = QLinearGradient(0.0, 0.0, float(self.width()), float(self.height()))
        if self._data.is_day:
            sky.setColorAt(0.0, QColor(42, 68, 148, 72))
            sky.setColorAt(0.65, QColor(68, 52, 138, 66))
            sky.setColorAt(1.0, QColor(124, 58, 148, 58))
        else:
            sky.setColorAt(0.0, QColor(15, 28, 68, 92))
            sky.setColorAt(1.0, QColor(44, 30, 88, 84))
        painter.fillPath(clip_path, sky)

        # 1. Top-left city name + navigation pointer arrow
        city_font = make_apple_font(15, QFont.Bold, 0.2)
        painter.setFont(city_font)
        city_txt = self._data.city
        fm_c = painter.fontMetrics()
        cw = min(155.0, float(fm_c.horizontalAdvance(city_txt)))
        self._city_rect = QRectF(16.0, 12.0, cw + 26.0, 26.0)

        if self._hover_city:
            painter.setBrush(QColor(255, 255, 255, 26))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(self._city_rect.adjusted(-4, -1, 0, 1), 8.0, 8.0)

        painter.setPen(QColor(0, 0, 0, 140))
        painter.drawText(QRectF(18.0, 13.0, cw + 4.0, 24.0), Qt.AlignLeft | Qt.AlignVCenter, city_txt)
        painter.setPen(QColor(255, 255, 255, 248))
        painter.drawText(QRectF(18.0, 12.0, cw + 4.0, 24.0), Qt.AlignLeft | Qt.AlignVCenter, city_txt)

        # Little iOS location arrow next to city
        ax = 18.0 + cw + 7.0
        ay = 24.0
        arrow = QPolygonF([
            QPointF(ax + 7.5, ay - 4.5),
            QPointF(ax - 1.5, ay - 0.5),
            QPointF(ax + 2.2, ay + 0.8),
            QPointF(ax + 3.6, ay + 4.5),
        ])
        painter.setBrush(QColor(255, 255, 255, 230))
        painter.setPen(Qt.NoPen)
        painter.drawPolygon(arrow)

        # 2. Large Temperature on left
        temp_str = f"{self._data.temp}°" if self._data.temp is not None else "--°"
        temp_font = make_apple_font(44, QFont.Light, -1.0)
        painter.setFont(temp_font)
        temp_rect = QRectF(16.0, 36.0, 140.0, 52.0)
        painter.setPen(QColor(0, 0, 0, 145))
        painter.drawText(temp_rect.translated(0, 1.5), Qt.AlignLeft | Qt.AlignVCenter, temp_str)
        painter.setPen(QColor(255, 255, 255, 252))
        painter.drawText(temp_rect, Qt.AlignLeft | Qt.AlignVCenter, temp_str)

        # 3. Right side: weather icon + condition + high/low
        _, cur_kind = wmo_code_to_cn_and_kind(self._data.wmo_code, self._data.is_day)
        self._draw_weather_icon(painter, QPointF(self.width() - 32.0, 29.0), 28.0, cur_kind)

        cond_font = make_apple_font(13, QFont.DemiBold, 0.1)
        painter.setFont(cond_font)
        cond_rect = QRectF(self.width() - 190.0, 44.0, 172.0, 20.0)
        painter.setPen(QColor(255, 255, 255, 244))
        cond_str = f"{self._data.condition} · 待联网" if self._data.is_cached else self._data.condition
        painter.drawText(cond_rect, Qt.AlignRight | Qt.AlignVCenter, cond_str)

        hl_str = (
            f"最高 {self._data.high}°  最低 {self._data.low}°"
            if (self._data.high is not None and self._data.low is not None)
            else "点击城市名可切换地点"
        )
        hl_font = make_apple_font(12, QFont.Medium, 0.05)
        painter.setFont(hl_font)
        hl_rect = QRectF(self.width() - 190.0, 64.0, 172.0, 18.0)
        painter.setPen(QColor(238, 246, 255, 224))
        painter.drawText(hl_rect, Qt.AlignRight | Qt.AlignVCenter, hl_str)

        # 4. Bottom 6-hour forecast strip
        slots = self._data.hourly
        if slots:
            pad_x = 14.0
            col_w = (self.width() - pad_x * 2) / 6.0
            lbl_font = make_apple_font(11, QFont.Medium, 0.0)
            val_font = make_apple_font(13, QFont.DemiBold, 0.0)
            for idx, hp in enumerate(slots[:6]):
                cx = pad_x + col_w * (idx + 0.5)
                col_rect_top = QRectF(cx - col_w / 2.0, 96.0, col_w, 16.0)
                col_rect_bot = QRectF(cx - col_w / 2.0, 138.0, col_w, 18.0)

                painter.setFont(lbl_font)
                painter.setPen(QColor(235, 244, 255, 220))
                painter.drawText(col_rect_top, Qt.AlignCenter, hp.label)

                if hp.is_sunset:
                    h_kind = "sunset"
                else:
                    _, h_kind = wmo_code_to_cn_and_kind(hp.wmo_code, hp.is_day)
                self._draw_weather_icon(painter, QPointF(cx, 125.0), 20.0, h_kind)

                painter.setFont(val_font)
                painter.setPen(QColor(255, 255, 255, 248))
                painter.drawText(col_rect_bot, Qt.AlignCenter, f"{hp.temp}°")
        else:
            hint_font = make_apple_font(12, QFont.Medium)
            painter.setFont(hint_font)
            painter.setPen(QColor(226, 238, 255, 175))
            msg = "正在获取逐小时天气预报..." if not self._data.error else "等待联网，认证后自动刷新（点此重试）"
            painter.drawText(QRectF(16.0, 108.0, self.width() - 32.0, 40.0), Qt.AlignCenter, msg)
