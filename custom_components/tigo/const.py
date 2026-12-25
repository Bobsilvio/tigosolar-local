from datetime import timedelta
import logging

DOMAIN = "tigo"
_LOGGER = logging.getLogger(__name__)

# Sorgenti dati supportate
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

# Utente Basic-auth del pannello web locale del CCA (porta 80)
LOCAL_USER = "Tigo"
# Password web locale di default del CCA (sorgenti CCA/ESP)
DEFAULT_LOCAL_PASSWORD = "$olar"
# Chiave di config per la password web locale
CONF_LOCAL_PASSWORD = "local_password"

# --- Cloud Tigo (firmware locale > 4.0.8: endpoint locali protetti da password) ---
# Primo firmware che blocca il locale: da qui in su si passa al cloud (locale fino a 4.0.8 incluso).
FIRMWARE_CLOUD_MIN = (4, 0, 9)

CONF_SYSTEM_ID = "system_id"
# Forza il cloud anche con firmware locale <= 4.0.8 (test/debug)
CONF_FORCE_CLOUD = "force_cloud"

# --- Scan interval (opzioni) ---
OPT_SCAN_INTERVAL = "scan_interval"          # chiave opzione
SCAN_INTERVAL_DEFAULT_SEC = 30                # default locale (secondi)
SCAN_INTERVAL_MIN_SEC = 5                     # minimo consigliato (locale)
SCAN_INTERVAL_MAX_SEC = 600                   # massimo (10 min)

# --- Local CCA data freshness ---
# The CCA logs one row per minute; readings older than this are reported as unknown.
READING_MAX_AGE_MIN = 15
