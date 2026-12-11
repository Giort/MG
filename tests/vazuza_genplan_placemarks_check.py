"""
Проверка меток туробъектов и инфраструктуры на генплане Вазузы (dev-18228).

Метки генплана приходят с сервера лендинга в GeoJSON:
  /batches/infra-geojson    — инфраструктурные объекты
  /batches/tourism-geojson  — туристические объекты
Клик по метке открывает модалку актива: /batches/modal?id=<batchId>.
Та же модалка доступна по артикулу: /batches/modal?article=<batchArticle>.

Скрипт для каждого сайта из SITES:
  1. загружает оба GeoJSON и проверяет, что в них есть метки,
     у каждой метки есть ID, артикул, название, цена и координаты
     в районе Вазузы, а ID и артикулы не повторяются;
  2. открывает модалку каждой метки по ID и по артикулу и проверяет,
     что ответ — 200, в нём нет текста ошибки PHP, есть артикул метки
     (т. е. открылся нужный актив) и фотографии;
  3. предупреждает, если ответ медленнее SLOW_SECONDS.

Запуск:
  python vazuza_genplan_placemarks_check.py                 — все сайты из SITES
  python vazuza_genplan_placemarks_check.py https://host    — только указанные

Коды выхода:
  0 — всё в порядке (предупреждения о скорости не влияют)
  1 — не удалось загрузить GeoJSON меток хотя бы на одном сайте
  2 — найдены проблемы с метками или модалками
"""

import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Сайты с генпланом Вазузы. Если метки появятся на другом лендинге,
# его адрес нужно добавить сюда.
SITES = [
    "https://vazuza3.lp.moigektar.ru",
    "https://едемнавазузу.рф",
]

GEOJSON_ENDPOINTS = {
    "инфраструктура": "/batches/infra-geojson",
    "туробъекты": "/batches/tourism-geojson",
}
MODAL_ENDPOINT = "/batches/modal"

# Координаты меток должны попадать в район Вазузы (широта, долгота).
LAT_RANGE = (55.8, 56.3)
LON_RANGE = (34.2, 34.8)

# Минимум фотографий в модалке. Модалка без фото — признак того,
# что актив подтянулся не из того источника.
MIN_IMAGES = 1

SLOW_SECONDS = 3.0
TIMEOUT = 30
THREADS = 6

HEADERS = {
    "User-Agent": "Mozilla/5.0 (genplan-placemarks-check)",
    "Accept-Language": "ru,en;q=0.9",
}

# Признаки ошибки PHP/Yii в теле ответа.
ERROR_MARKERS = (
    "DivisionByZeroError",
    "Division by zero",
    "Exception",
    "Fatal error",
    "Stack trace",
    "Warning:",
    "Notice:",
)

IMAGE_RE = re.compile(r"i\.bigland\.ru/images/([a-f0-9]+)")


class Report:
    def __init__(self):
        self.errors = []
        self.warnings = []

    def error(self, msg):
        self.errors.append(msg)
        print(f" ERROR: {msg}")

    def warn(self, msg):
        self.warnings.append(msg)
        print(f" WARNING: {msg}")


# Сетевые сбои (DNS, обрыв соединения) повторяются, чтобы не путать их
# с ошибками сайта. HTTP-ответы с ошибкой не повторяются.
SESSION = requests.Session()
SESSION.headers.update(HEADERS)
SESSION.mount("https://", HTTPAdapter(
    max_retries=Retry(total=4, connect=4, read=2, status=0, backoff_factor=1),
    pool_maxsize=THREADS,
))


def get(url, params=None):
    started = time.monotonic()
    r = SESSION.get(url, params=params, timeout=TIMEOUT, allow_redirects=False)
    return r, time.monotonic() - started


# ------------------------------------------------------------
#  1. GeoJSON меток
# ------------------------------------------------------------

def load_placemarks(site, report):
    """Возвращает список меток [(группа, properties, coordinates)] или None."""
    placemarks = []
    for group, path in GEOJSON_ENDPOINTS.items():
        url = site + path
        try:
            r, elapsed = get(url)
        except requests.RequestException as e:
            report.error(f"{url}: не удалось загрузить — {e}")
            return None
        if r.status_code != 200:
            report.error(f"{url}: HTTP {r.status_code}")
            return None
        try:
            features = r.json()["features"]
        except (ValueError, KeyError, TypeError):
            report.error(f"{url}: ответ не похож на GeoJSON")
            return None
        if not features:
            report.error(f"{url}: в GeoJSON нет ни одной метки")
            return None
        if elapsed > SLOW_SECONDS:
            report.warn(f"{url}: ответ за {elapsed:.1f} с")
        print(f" OK: {group} — {len(features)} меток ({elapsed:.1f} с)")
        for f in features:
            placemarks.append((group, f.get("properties") or {},
                               (f.get("geometry") or {}).get("coordinates")))
    return placemarks


def check_placemark_data(placemarks, report):
    seen_ids, seen_articles = {}, {}
    for group, p, coords in placemarks:
        label = f"{group}: {p.get('batchId')} {p.get('batchArticle')} «{p.get('name')}»"

        if not isinstance(p.get("batchId"), int):
            report.error(f"{label}: нет числового batchId")
        if not p.get("batchArticle"):
            report.error(f"{label}: нет batchArticle")
        if not p.get("name"):
            report.error(f"{label}: нет названия")
        price = p.get("price")
        if not isinstance(price, (int, float)):
            report.error(f"{label}: цена не число ({price!r})")
        elif price <= 0:
            report.warn(f"{label}: цена {price}")

        if (not isinstance(coords, list) or len(coords) != 2
                or not all(isinstance(c, (int, float)) for c in coords)):
            report.error(f"{label}: некорректные координаты {coords!r}")
        elif not (LAT_RANGE[0] <= coords[0] <= LAT_RANGE[1]
                  and LON_RANGE[0] <= coords[1] <= LON_RANGE[1]):
            report.error(f"{label}: координаты {coords} вне района Вазузы")

        for key, seen in (("batchId", seen_ids), ("batchArticle", seen_articles)):
            value = p.get(key)
            if value in seen:
                report.error(f"{label}: {key} повторяется (уже у «{seen[value]}»)")
            seen[value] = p.get("name")


# ------------------------------------------------------------
#  2. Модалки активов
# ------------------------------------------------------------

def check_modal(site, params, article):
    """Возвращает (проблемы, предупреждения, число фото, время)."""
    url = site + MODAL_ENDPOINT
    try:
        r, elapsed = get(url, params)
    except requests.RequestException as e:
        return [f"не удалось открыть — {e}"], [], 0, 0.0

    problems, warnings = [], []
    if r.status_code != 200:
        problems.append(f"HTTP {r.status_code}")
        return problems, warnings, 0, elapsed

    body = r.text
    for marker in ERROR_MARKERS:
        if marker in body:
            problems.append(f"в ответе текст ошибки «{marker}»")
            break
    if article not in body:
        problems.append(f"в модалке нет артикула {article} — открылся не тот актив")
    images = len(set(IMAGE_RE.findall(body)))
    if images < MIN_IMAGES:
        problems.append(f"фотографий {images}, нужно не меньше {MIN_IMAGES}")
    if elapsed > SLOW_SECONDS:
        warnings.append(f"ответ за {elapsed:.1f} с")
    return problems, warnings, images, elapsed


def check_modals(site, placemarks, report):
    jobs = []
    for group, p, _ in placemarks:
        batch_id, article = p.get("batchId"), p.get("batchArticle")
        if batch_id is None or not article:
            continue
        label = f"{group}: {batch_id} {article} «{p.get('name')}»"
        jobs.append((label, "id", {"id": batch_id}, article))
        jobs.append((label, "артикул", {"article": article}, article))

    with ThreadPoolExecutor(max_workers=THREADS) as pool:
        results = list(pool.map(lambda j: check_modal(site, j[2], j[3]), jobs))

    by_label = {}
    for (label, kind, _, _), result in zip(jobs, results):
        by_label.setdefault(label, []).append((kind, result))

    for label, checks in by_label.items():
        ok = True
        for kind, (problems, warnings, _, _) in checks:
            for msg in problems:
                report.error(f"{label}: модалка по {kind} — {msg}")
                ok = False
            for msg in warnings:
                report.warn(f"{label}: модалка по {kind} — {msg}")
        if ok:
            images = checks[0][1][2]
            slowest = max(result[3] for _, result in checks)
            print(f" OK: {label} — фото {images}, до {slowest:.1f} с")


# ------------------------------------------------------------

def check_site(site):
    print(f"\n=== {site}")
    report = Report()
    placemarks = load_placemarks(site, report)
    if placemarks is None:
        return report, False
    check_placemark_data(placemarks, report)
    check_modals(site, placemarks, report)
    return report, True


def main(argv):
    sites = [s.rstrip("/") for s in argv[1:]] or SITES
    started = time.monotonic()
    total_errors, total_warnings, geojson_failed = 0, 0, False

    for site in sites:
        report, loaded = check_site(site)
        geojson_failed |= not loaded
        total_errors += len(report.errors)
        total_warnings += len(report.warnings)

    print(f"\nИтого: ошибок {total_errors}, предупреждений {total_warnings}, "
          f"время {time.monotonic() - started:.0f} с")
    if geojson_failed:
        return 1
    return 2 if total_errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
