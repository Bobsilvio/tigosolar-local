import re
import socket
import requests
from datetime import datetime, timedelta
import logging
import time
import websocket
import json
import base64
from requests.adapters import HTTPAdapter
from homeassistant.util import dt as dt_util
from .const import AUTH_HEADER, LOCAL_USER, FIRMWARE_CLOUD_MIN, READING_MAX_AGE_MIN, _LOGGER
from .esp_ids import long_address

_session: requests.Session | None = None

def _get_session() -> requests.Session:
    global _session
    if _session is None:
        s = requests.Session()
        adapter = HTTPAdapter(max_retries=0, pool_connections=10, pool_maxsize=10)
        s.mount("http://", adapter)
        s.mount("https://", adapter)
        _session = s
    return _session

_LAST_LOG = {}  # {key: epoch}
def _log_throttled(key: str, level: int, msg: str, min_interval_sec: int = 1800) -> None:
    now = time.time()
    last = _LAST_LOG.get(key, 0)
    if now - last >= min_interval_sec:
        _LAST_LOG[key] = now
        _LOGGER.log(level, msg)

def _auth_header(password: str | None = None) -> dict:
    """Header per il pannello web locale del CCA (Basic auth Tigo:<password>).

    password None/vuota -> default di fabbrica $olar (AUTH_HEADER)."""
    if not password:
        return AUTH_HEADER
    token = base64.b64encode(f"{LOCAL_USER}:{password}".encode()).decode()
    return {**AUTH_HEADER, "Authorization": f"Basic {token}"}


def _get_json(url: str, *, params: dict | None = None, timeout: float = 6.0, password: str | None = None) -> dict | list | None:
    s = _get_session()
    try:
        r = s.get(url, headers=_auth_header(password), params=params or {}, timeout=timeout)
        r.raise_for_status()
        return r.json()
    except requests.exceptions.ConnectTimeout:
        _log_throttled(f"timeout:{url}", logging.INFO, f"Tigo timeout su {url}: probabile standby notturno")
        return None
    except requests.exceptions.ReadTimeout:
        _log_throttled(f"readtimeout:{url}", logging.INFO, f"Tigo read-timeout su {url}: probabile standby notturno")
        return None
    except requests.exceptions.ChunkedEncodingError as e:
        # Il CCA chiude la connessione dopo pochi byte (IncompleteRead): succede
        # con i firmware che bloccano l'accesso locale ai dati (> 4.0.8).
        _log_throttled(
            "truncated", logging.WARNING,
            f"Tigo: risposta troncata da {url} ({e}). Se il firmware del CCA è > 4.0.8 "
            "l'accesso locale non è più disponibile: riconfigura l'integrazione con la sorgente Cloud."
        )
        return None
    except requests.exceptions.ConnectionError as e:
        _log_throttled(f"connerr:{url}", logging.INFO, f"Tigo non raggiungibile ({e.__class__.__name__}): {url}")
        return None
    except ValueError as e:
        _log_throttled(f"badjson:{url}", logging.WARNING, f"Tigo JSON non valido da {url}: {e}")
        return None
    except Exception as e:
        _log_throttled(f"generic:{url}", logging.WARNING, f"Errore generico su {url}: {e}")
        return None

def fetch_tigo_data_from_ws(ws_url: str) -> dict:
    """Legge i dati dal WS e li restituisce come dict {panel_id: {...}}"""
    try:
        ws = websocket.create_connection(ws_url, timeout=5)
        raw = ws.recv()
        ws.close()
        data_list = json.loads(raw) if raw else []
    except Exception as e:
        _log_throttled(f"ws:{ws_url}", logging.INFO, f"Errore WS fetch: {e}")
        return {}

    modules = [m for m in (data_list or []) if isinstance(m, dict)]
    # Key panels on the optimizer long address: the short "addr" is assigned by the CCA
    # and can move to another panel after a rediscovery. Once the ESP32 knows any long
    # address, panels it has not mapped yet are skipped (they show up as soon as it
    # learns them) instead of being created a second time under their short addr.
    long_of = {id(m): long_address(m.get("longaddr")) or long_address(m.get("barcode")) for m in modules}
    any_long = any(long_of.values())

    panel_data = {}
    for mod in modules:
        barcode = mod.get("barcode") or None
        addr = mod.get("addr") or None
        generic_id = mod.get("id")
        if any_long:
            panel_id = long_of[id(mod)]
        else:
            # No long address known yet (fresh ESP32): legacy keying on addr
            panel_id = addr or generic_id or barcode
        if not panel_id:
            continue
        panel_name = mod.get("panel") or None
        panel_data[panel_id] = {
            "Pin": mod.get("watt", 0),
            "Vin": mod.get("vin", 0),
            "Vout": mod.get("vout", 0),
            "Iin": mod.get("amp", 0),
            "Temp": mod.get("temp", 0),
            # RS485 frames carry a raw 0-255 link indicator (higher = better), not dBm
            "Rssi": mod.get("rssi", 0) or 0,
            "Addr": addr,
            "Barcode": barcode,
            "GenericID": generic_id,
            "PanelName": panel_name,
        }
    return panel_data


def _minute_of_day(value: str | None) -> int | None:
    """Convert a CCA "HH:MM" row time to minutes since midnight."""
    try:
        hours, minutes = str(value).split(":")[:2]
        return int(hours) * 60 + int(minutes)
    except ValueError:
        return None


# ip -> (date, newest row minute, time.monotonic() when that row first appeared)
_newest_rows: dict[str, tuple[str, int, float]] = {}


def _cca_minute(ip: str, date: str, dataset: list[dict]) -> int:
    """Estimate the CCA's current minute of the day from its newest row.

    Counting from when that row appeared, instead of using Home Assistant's
    clock, keeps this correct when the CCA clock is wrong.
    """
    minutes = (
        _minute_of_day(entry.get("t"))
        for block in reversed(dataset)
        for entry in reversed(block.get("data") or [])
    )
    newest = next((minute for minute in minutes if minute is not None), 0)
    last = _newest_rows.get(ip)
    if last is None or last[:2] != (date, newest):
        last = _newest_rows[ip] = (date, newest, time.monotonic())
    return newest + int((time.monotonic() - last[2]) // 60)


def _latest_readings(dataset: list[dict], now_minute: int) -> dict[str, float | None]:
    """Return each panel's newest reading, or None if it has no recent one.

    The CCA starts a new block, with its own panel order, whenever the set of
    reporting panels changes, and sends "-" for a panel with no reading.
    """
    default_order = dataset[0].get("order") or []
    readings: dict[str, float | None] = {
        panel: None for block in dataset for panel in block.get("order") or default_order
    }
    oldest = now_minute - READING_MAX_AGE_MIN

    for block in reversed(dataset):
        order = block.get("order") or default_order
        for entry in reversed(block.get("data") or []):
            minute = _minute_of_day(entry.get("t"))
            if minute is None:
                continue
            if minute < oldest:
                return readings
            for panel, raw in zip(order, entry.get("d") or []):
                if readings[panel] is not None:
                    continue
                try:
                    readings[panel] = float(raw)
                except (TypeError, ValueError):
                    pass
    return readings


def fetch_tigo_data_from_ip(ip: str, password: str | None = None) -> dict:
    base_url = f"http://{ip}/cgi-bin/summary_data"
    date = dt_util.now().date().isoformat()
    now_minute = 0

    panel_data: dict[str, dict] = {}

    for temp in ("pin", "vin", "rssi"):
        params = {"date": date, "temp": temp, "_": int(time.time())}
        data = _get_json(base_url, params=params, timeout=6.0, password=password)
        dataset = data.get("dataset") if isinstance(data, dict) else None
        if not dataset:
            if temp == "pin":
                return {}
            continue
        if temp == "pin":
            now_minute = _cca_minute(ip, date, dataset)
        for panel, value in _latest_readings(dataset, now_minute).items():
            panel_data.setdefault(panel, {})[temp.capitalize()] = value

    for values in panel_data.values():
        # RSSI è sempre negativo in dBm
        rssi = values.get("Rssi")
        if rssi:
            values["Rssi"] = -abs(rssi)

        pin, vin = values.get("Pin"), values.get("Vin")
        if pin is None or vin is None:
            values["Iin"] = None
        else:
            values["Iin"] = round(pin / vin, 2) if vin > 0 else 0.0

    return panel_data


def fetch_tigo_layout_from_ip(ip: str, password: str | None = None) -> dict:
    url = f"http://{ip}/cgi-bin/summary_config"
    data = _get_json(url, timeout=6.0, password=password)
    if not isinstance(data, list):
        return {}

    objects = {o["id"]: o for o in data if isinstance(o, dict) and "id" in o}
    layout = {"system": {"inverters": []}}

    for inverter_obj in [o for o in data if isinstance(o, dict) and o.get("type") == 4]:
        inverter = {
            "label": inverter_obj.get("label", "Inverter"),
            "object_id": inverter_obj.get("id"),
            "type": "Inverter",
            "mppts": []
        }
        for string_id in inverter_obj.get("children", []):
            string_obj = objects.get(string_id)
            if not string_obj or string_obj.get("type") != 3:
                continue
            string = {
                "label": string_obj.get("label", "String"),
                "object_id": string_obj.get("id"),
                "parent": string_obj.get("parent"),
                "type": "String",
                "panels": []
            }
            for panel_id in string_obj.get("children", []):
                panel_obj = objects.get(panel_id)
                if not panel_obj or panel_obj.get("type") != 2:
                    continue
                string["panels"].append({
                    "label": panel_obj.get("label"),
                    "serial": panel_obj.get("serial"),
                    "object_id": panel_obj.get("id"),
                    "type": "Panel",
                    "channel": panel_obj.get("channel"),
                    "MP": panel_obj.get("MP"),
                    "parent": panel_obj.get("parent"),
                })
            inverter["mppts"].append(string)
        layout["system"]["inverters"].append(inverter)

    return layout


def fetch_tigo_energy_history(ip: str, password: str | None = None) -> list[dict]:
    url = f"http://{ip}/cgi-bin/summary_energy"
    data = _get_json(url, timeout=6.0, password=password)
    if not isinstance(data, list):
        return []
    return [{"date": d[0], "energy_wh": d[1]} for d in data if isinstance(d, list) and len(d) == 2]

def fetch_daily_energy(ip: str, password: str | None = None) -> dict:
    base_url = f"http://{ip}/cgi-bin/summary_data"
    today = datetime.now().date()
    history = []

    def get_day_energy(date_str: str) -> float:
        params = {"date": date_str, "temp": "pin", "_": int(time.time())}
        data = _get_json(base_url, params=params, timeout=8.0, password=password)
        if not isinstance(data, dict):
            return 0.0
        dataset = data.get("dataset", [])
        total_wh = 0.0
        for block in dataset or []:
            for entry in block.get("data", []):
                values = entry.get("d", [])
                minute_sum = 0.0
                for v in values:
                    try:
                        minute_sum += float(v)
                    except (TypeError, ValueError):
                        pass
                total_wh += minute_sum / 60.0
        return round(total_wh / 1000.0, 2)

    for i in range(6, -1, -1):
        date_obj = today - timedelta(days=i)
        date_str = date_obj.isoformat()
        energy = get_day_energy(date_str)
        if date_obj != today and energy == 0.0:
            energy = get_day_energy(date_str)
        history.append([date_str, energy])

    weekly_energy = sum(val for _, val in history[-7:])
    yesterday_energy = history[-2][1] if len(history) >= 2 else 0.0
    today_energy = history[-1][1] if history else 0.0

    import calendar
    history_named = {
        f"{date_str} ({calendar.day_name[datetime.strptime(date_str, '%Y-%m-%d').weekday()]})": value
        for date_str, value in history
    }

    return {
        "today_energy": today_energy,
        "yesterday_energy": yesterday_energy,
        "weekly_energy": weekly_energy,
        "history": history,
        "history_named": history_named,
    }

def _parse_version(software: str | None) -> tuple[int, ...] | None:
    """Estrae una tupla di versione da una stringa tipo '4.0.4' o '4.0.4-abc'."""
    if not software:
        return None
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", str(software))
    if not m:
        return None
    return tuple(int(x) for x in m.groups())


def _tcp_reachable(ip: str, port: int = 80, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe_local(ip: str, password: str | None = None) -> dict:
    """Sonda il CCA locale per decidere se usare la sorgente locale o il cloud.

    Ritorna:
      - reachable: il device risponde su TCP:80
      - software: versione firmware se leggibile con la vecchia password
      - local_ok: si sono ottenuti dati validi dei pannelli in locale
      - requires_cloud: firmware >= FIRMWARE_CLOUD_MIN, oppure raggiungibile ma
        senza accesso locale ai dati (password nuova) -> serve login cloud
    """
    reachable = _tcp_reachable(ip)
    info = fetch_device_info(ip, password) if reachable else {}
    software = info.get("software")
    version = _parse_version(software)

    local_ok = False
    if reachable:
        try:
            local_ok = bool(fetch_tigo_data_from_ip(ip, password))
        except Exception:
            local_ok = False

    if version is not None:
        requires_cloud = version >= FIRMWARE_CLOUD_MIN
    else:
        # Versione non leggibile: se raggiungibile ma senza dati locali,
        # il firmware nuovo ha bloccato il locale -> cloud.
        requires_cloud = reachable and not local_ok

    return {
        "reachable": reachable,
        "software": software,
        "version": version,
        "local_ok": local_ok,
        "requires_cloud": requires_cloud,
    }


def fetch_device_info(ip: str, password: str | None = None) -> dict:
    url = f"http://{ip}/cgi-bin/mobile_api?cmd=DEVICE_INFO"
    data = _get_json(url, timeout=6.0, password=password)
    if not isinstance(data, dict):
        return {}

    status_entries = {item.get("name"): item.get("status") for item in data.get("status", []) if isinstance(item, dict)}
    readable_status = {
        "serial": data.get("serial"),
        "software": data.get("software"),
        "sysid": data.get("sysid"),
        "last_data_sync": next((k for k in status_entries if "Last Data Sync" in k), None),
        "discovery": next((k for k in status_entries if "Discovery" in k), None),
        "kernel": next((k for k in status_entries if "Kernel" in k), None),
    }
    return readable_status

