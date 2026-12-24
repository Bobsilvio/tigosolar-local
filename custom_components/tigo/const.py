from datetime import timedelta
import logging

DOMAIN = "tigo"
_LOGGER = logging.getLogger(__name__)

# Supported data sources
SOURCE_CCA = "CCA"
SOURCE_ESP = "ESP32_WS"
SOURCE_CLOUD = "CLOUD"
DATA_SOURCE = [SOURCE_CCA, SOURCE_ESP, SOURCE_CLOUD]
LOCAL_SOURCES = [SOURCE_CCA, SOURCE_ESP]

SCAN_INTERVAL = timedelta(seconds=60)
AUTH_HEADER = {
    "Authorization": "Basic VGlnbzokb2xhcg==",
    "Content-Type": "application/json",
    "Accept": "*/*",
    "User-Agent": "Mozilla/5.0"
}

# Basic-auth user of the local CCA web panel (port 80)
LOCAL_USER = "Tigo"
# Default local web password of the CCA (CCA/ESP sources)
DEFAULT_LOCAL_PASSWORD = "$olar"
# Config key for the local web password
CONF_LOCAL_PASSWORD = "local_password"

# --- Tigo cloud (local firmware > 4.0.8: password-protected local endpoints) ---
# First firmware that blocks local access: from here on use the cloud (local up to 4.0.8 included).
FIRMWARE_CLOUD_MIN = (4, 0, 9)

CONF_SYSTEM_ID = "system_id"
# Force the cloud even with local firmware <= 4.0.8 (test/debug)
CONF_FORCE_CLOUD = "force_cloud"

# --- Scan interval (options) ---
OPT_SCAN_INTERVAL = "scan_interval"          # option key
SCAN_INTERVAL_DEFAULT_SEC = 30                # local default (seconds)
SCAN_INTERVAL_MIN_SEC = 5                     # recommended minimum (local)
SCAN_INTERVAL_MAX_SEC = 600                   # maximum (10 min)

# --- Local CCA data freshness ---
# The CCA logs one row per minute; readings older than this are reported as unknown.
READING_MAX_AGE_MIN = 15
# Key in the panel data holding the time of the newest CCA row with a reading
LAST_PANEL_DATA = "last_panel_data"
