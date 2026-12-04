"""
Проверка результатов квиза «Подбор участка» (marquiz) на МГ.

Квиз: https://quiz.marquiz.ru/665987a941060e00261c667d
На итоговую ссылку влияют в основном два ответа: локация (можно выбрать
несколько) и бюджет. Скрипт:
  1. проверяет, что кнопка «Каталог участков» в шапке сайта открывает
     именно этот квиз (QUIZ_ID);
  2. тянет из API квиза все настроенные результаты (сочетания ответов →
     ссылка на каталог) и проверяет, что результаты зависят только от
     известных вопросов, а ссылки ведут на нужный домен и содержат только
     известные параметры;
  3. делит результаты на группы:
       - одиночные (одна локация × один бюджет) — эталон: по ним строится
         соответствие «локация → locationIds» и «бюджет → priceMin/priceMax»;
       - сочетания нескольких локаций — их ссылки сверяются с эталоном
         без запросов к сайту (выдача по ним ничего не добавляет: локации
         объединяются через «или», и сочетание пусто, только если пусты
         все входящие в него одиночные пары);
       - особые (clusterIds, popularChoiceIds, дополнительные вопросы,
         несколько бюджетов) — их нельзя вывести из одиночных;
  4. проверяет выдачу каталога (есть ли хотя бы один участок) для
     одиночных и особых результатов.

Коды выхода:
  0 — всё в порядке
  1 — не удалось получить данные квиза
  2 — найдены проблемы в результатах квиза или в выдаче каталога
  3 — проверка остановлена: конфигурация квиза не совпадает с ожидаемой
      (другой ID квиза, нет нужных вопросов, нет ни одного результата)
"""

import re
import sys
import time
from urllib.parse import urlsplit, parse_qsl

import requests

MG_BASE_URL = "https://moigektar.ru"

QUIZ_ID = "665987a941060e00261c667d"
QUIZ_API_URL = f"https://quiz-api.marquiz.ru/v1/quizzes/{QUIZ_ID}"

# Кнопка в шапке сайта, которая открывает квиз.
QUIZ_BUTTON_TEXT = "Каталог участков"
QUIZ_HREF_PREFIX = "#popup:marquiz"

# Домен, на который должны вести ссылки в результатах квиза.
EXPECTED_LINK_HOST = "moigektar.ru"
EXPECTED_LINK_SCHEME = "https"

BUDGET_Q_PREFIX = "Выберите бюджет"
LOCATION_Q_PREFIX = "Выберите локации"

# Другие вопросы, которые уже используются в условиях результатов и
# считаются ожидаемыми. Если в условиях появится вопрос не из этого списка
# (например, «Площадь участка»), скрипт сообщит об этом.
EXTRA_Q_ALLOWED_PREFIXES = (
    "Какие критерии важны",
)

# Параметры ссылок на каталог.
P_LOCATION = "locationIds[]"
P_CLUSTER = "clusterIds[]"
P_POPULAR = "popularChoiceIds[]"
P_PRICE_MIN = "priceMin"
P_PRICE_MAX = "priceMax"
# Новый параметр (например, фильтр по площади) — повод обновить скрипт.
KNOWN_LINK_PARAMS = {P_PRICE_MIN, P_PRICE_MAX, P_LOCATION, P_CLUSTER, P_POPULAR}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (quiz-combos-check)",
    "Accept-Language": "ru,en;q=0.9",
}


class StopCheck(Exception):
    """Конфигурация квиза не совпадает с ожидаемой — проверять дальше нет смысла."""


def strip_html(s: str) -> str:
    s = re.sub(r"<[^>]+>", "", s or "")
    s = s.replace("&nbsp;", " ")
    return re.sub(r"\s+", " ", s).strip()


# ------------------------------------------------------------
#  1. ID квиза на сайте
# ------------------------------------------------------------

NAV_RE = re.compile(
    r"<nav\b[^>]*\buk-navbar-container\b[^>]*>(.*?)</nav>", re.S | re.I
)
A_RE = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.S | re.I)
HREF_RE = re.compile(r"""href\s*=\s*["']([^"']*)["']""", re.I)
QUIZ_ID_IN_HREF_RE = re.compile(re.escape(QUIZ_HREF_PREFIX) + r"_?([0-9a-zA-Z]+)")


def get_site_quiz_id() -> str:
    """Возвращает ID квиза из кнопки «Каталог участков» в шапке главной."""
    url = f"{MG_BASE_URL}/"
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
    except requests.RequestException as e:
        raise StopCheck(f"не удалось открыть главную {url}: {e}")
    if r.status_code != 200:
        raise StopCheck(f"главная {url} ответила HTTP {r.status_code}")

    nav = NAV_RE.search(r.text)
    if not nav:
        raise StopCheck("на главной не найдена шапка (nav.uk-navbar-container)")

    for attrs, inner in A_RE.findall(nav.group(1)):
        href_m = HREF_RE.search(attrs)
        if not href_m or QUIZ_HREF_PREFIX not in href_m.group(1):
            continue
        if QUIZ_BUTTON_TEXT.lower() not in strip_html(inner).lower():
            continue
        id_m = QUIZ_ID_IN_HREF_RE.search(href_m.group(1))
        if not id_m:
            raise StopCheck(
                f"у кнопки «{QUIZ_BUTTON_TEXT}» не удалось разобрать ID квиза: "
                f"href=\"{href_m.group(1)}\""
            )
        return id_m.group(1)

    raise StopCheck(
        f"в шапке не найдена кнопка «{QUIZ_BUTTON_TEXT}» "
        f"с href, содержащим \"{QUIZ_HREF_PREFIX}\""
    )


# ------------------------------------------------------------
#  2. Результаты квиза
# ------------------------------------------------------------

def load_quiz():
    r = requests.get(QUIZ_API_URL, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return r.json()


def find_question(data, prefix):
    for q in data["questions"]:
        if strip_html(q.get("title", "")).startswith(prefix):
            return q
    return None


def answers_of(q):
    return {
        a["id"]: strip_html(a.get("title") or a.get("text") or "")
        for a in (q.get("answers") or [])
    }


def norm_price(v):
    """'1 500 000' → '1500000'; None → None."""
    return re.sub(r"\D", "", v) if v is not None else None


def parse_link(link):
    """Разбирает ссылку каталога в словарь фильтров."""
    params = parse_qsl(urlsplit(link).query, keep_blank_values=True)
    get_all = lambda k: [v for kk, v in params if kk == k]
    get_one = lambda k: (get_all(k) or [None])[0]
    return {
        "keys": {k for k, _ in params},
        "locations": frozenset(get_all(P_LOCATION)),
        "clusters": frozenset(get_all(P_CLUSTER)),
        "popular": frozenset(get_all(P_POPULAR)),
        "price": (norm_price(get_one(P_PRICE_MIN)), norm_price(get_one(P_PRICE_MAX))),
    }


def parse_results(data):
    """
    Разбирает результаты квиза.
    Возвращает (results, issues, budget_q, loc_q), где results — список словарей
    {'label', 'link', 'locs', 'budgets', 'extra', 'f'}, а issues — список строк
    с проблемами конфигурации результатов.
    """
    budget_q = find_question(data, BUDGET_Q_PREFIX)
    loc_q = find_question(data, LOCATION_Q_PREFIX)
    missing_q = [
        p for p, q in ((BUDGET_Q_PREFIX, budget_q), (LOCATION_Q_PREFIX, loc_q)) if not q
    ]
    if missing_q:
        raise StopCheck(
            "в квизе не найдены вопросы, начинающиеся с: "
            + ", ".join(f"«{p}»" for p in missing_q)
        )

    qmap = {
        q["id"]: {"title": strip_html(q.get("title", "")), "answers": answers_of(q)}
        for q in data["questions"]
    }

    results, issues = [], []
    for res in data["results"]["items"]:
        if res.get("disabled"):
            continue
        conds = (res.get("display") or {}).get("conditions") or []

        locs, budgets, extra = [], [], []
        for c in conds:
            q = qmap.get(c.get("question"))
            if not q:
                extra.append((f"(удалённый вопрос {c.get('question')})", []))
                continue
            names = [q["answers"].get(a, f"(удалённый ответ {a})") for a in (c.get("answer") or [])]
            if c["question"] == loc_q["id"]:
                locs.extend(names)
            elif c["question"] == budget_q["id"]:
                budgets.extend(names)
            else:
                extra.append((q["title"], names))

        label_parts = [
            " + ".join(locs) or "(локация не задана)",
            " / ".join(budgets) or "(бюджет не задан)",
        ]
        label_parts += [f"{t[:40]}: {' / '.join(a)}" for t, a in extra]
        label = "  |  ".join(label_parts)

        link = res.get("link")
        if not link:
            issues.append(f"результат без ссылки: {label}")
            continue

        # Новый параметр в условиях (например, площадь)
        for title, _ in extra:
            if not title.startswith(EXTRA_Q_ALLOWED_PREFIXES):
                issues.append(f"результат зависит от нового вопроса «{title}»: {label}")

        # Домен и параметры ссылки
        parts = urlsplit(link)
        if parts.scheme != EXPECTED_LINK_SCHEME or parts.hostname != EXPECTED_LINK_HOST:
            issues.append(
                f"ссылка ведёт не на {EXPECTED_LINK_SCHEME}://{EXPECTED_LINK_HOST}: "
                f"{label}\n         {link}"
            )
        f = parse_link(link)
        unknown_params = sorted(f["keys"] - KNOWN_LINK_PARAMS)
        if unknown_params:
            issues.append(
                f"в ссылке неизвестные параметры {', '.join(unknown_params)}: "
                f"{label}\n         {link}"
            )

        results.append({
            "label": label, "link": link,
            "locs": locs, "budgets": budgets, "extra": extra, "f": f,
        })

    if not results:
        raise StopCheck(
            "в квизе не найдено ни одного активного результата со ссылкой — проверять нечего"
        )
    return results, issues, budget_q, loc_q


# ------------------------------------------------------------
#  3. Группы результатов и сверка сочетаний
# ------------------------------------------------------------

def is_single(r):
    return (
        len(r["locs"]) == 1 and len(r["budgets"]) == 1
        and not r["extra"] and not r["f"]["popular"]
    )


def is_derivable_combo(r):
    """Сочетание нескольких локаций, которое можно сверить с одиночными."""
    return (
        len(r["locs"]) > 1 and len(r["budgets"]) == 1
        and not r["extra"] and not r["f"]["popular"]
    )


def majority(values):
    """Самое частое значение из списка (при равенстве — первое встреченное)."""
    counts = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    return max(counts, key=counts.get)


def fmt_ids(ids):
    return ",".join(sorted(ids, key=lambda x: (len(x), x))) or "—"


def fmt_price(p):
    return f"priceMin={p[0] or '—'}, priceMax={p[1] or '—'}"


def fmt_locset(locs):
    return " + ".join(sorted(locs))


def build_reference(singles, combos, issues):
    """
    Строит эталон по одиночным результатам:
      loc_ref     — локация → locationIds (для локаций, заданных через locationIds);
      cluster_ref — локация → clusterIds;
      budget_ref  — бюджет → (priceMin, priceMax).

    Локации, у которых одиночная ссылка задана через clusterIds (сейчас это
    «Подмосковье»), переключают все сочетания с ними на clusterIds. Кластеры
    остальных локаций для таких сочетаний берутся из пар «локация + такая
    локация» (самый частый вариант по всем бюджетам).
    Если для одной локации (бюджета) в одиночных результатах стоят разные
    значения, это записывается в issues.
    """
    loc_seen, budget_seen = {}, {}
    for r in singles:
        f = r["f"]
        loc_seen.setdefault(r["locs"][0], []).append(((f["locations"], f["clusters"]), r["budgets"][0]))
        budget_seen.setdefault(r["budgets"][0], []).append((f["price"], r["locs"][0]))

    def pick(seen, what, fmt):
        ref = {}
        for key, pairs in seen.items():
            values = [v for v, _ in pairs]
            ref[key] = majority(values)
            if len(set(values)) > 1:
                details = "; ".join(
                    f"{fmt(v)} — у: {', '.join(o for vv, o in pairs if vv == v)}"
                    for v in dict.fromkeys(values)
                )
                issues.append(f"у {what} «{key}» в одиночных результатах разные значения: {details}")
        return ref

    loc_filters = pick(
        loc_seen, "локации",
        lambda v: f"locationIds={fmt_ids(v[0])}" + (f", clusterIds={fmt_ids(v[1])}" if v[1] else ""),
    )
    budget_ref = pick(budget_seen, "бюджета", fmt_price)

    loc_ref = {l: v[0] for l, v in loc_filters.items() if not v[1]}
    cluster_locs = {l for l, v in loc_filters.items() if v[1]}
    cluster_ref = {l: loc_filters[l][1] for l in cluster_locs}
    for l, (locations, clusters) in loc_filters.items():
        if clusters and locations:
            issues.append(
                f"у локации «{l}» в одиночном результате одновременно locationIds и clusterIds"
            )

    # Кластеры обычных локаций — из пар с «кластерной» локацией
    derived = {}
    for r in combos:
        if len(r["locs"]) != 2:
            continue
        a, b = r["locs"]
        for x, p in ((a, b), (b, a)):
            if p in cluster_locs and x not in cluster_locs:
                derived.setdefault(x, []).append(r["f"]["clusters"] - cluster_ref[p])
    for x, variants in derived.items():
        cluster_ref[x] = majority(variants)

    return loc_ref, cluster_ref, cluster_locs, budget_ref


def diff_ids(name, got, expected):
    if got == expected:
        return None
    msg = f"{name}={fmt_ids(got)}, ожидалось {fmt_ids(expected)}"
    if expected - got:
        msg += f" (не хватает {fmt_ids(expected - got)})"
    if got - expected:
        msg += f" (лишние {fmt_ids(got - expected)})"
    return msg


def check_combo(r, loc_ref, cluster_ref, cluster_locs, budget_ref):
    """Сверяет ссылку сочетания с эталоном. Возвращает список расхождений."""
    problems = []
    f = r["f"]

    if any(l in cluster_locs for l in r["locs"]):
        # Сочетание с «кластерной» локацией — сравниваем clusterIds
        unknown = [l for l in r["locs"] if l not in cluster_ref]
        if unknown:
            problems.append(
                "не удалось определить кластеры локаций: " + ", ".join(unknown)
                + " — сверить не с чем"
            )
        else:
            expected = frozenset().union(*(cluster_ref[l] for l in r["locs"]))
            problems.append(diff_ids("clusterIds", f["clusters"], expected))
        if f["locations"]:
            problems.append(
                f"в ссылке есть locationIds={fmt_ids(f['locations'])}, "
                "хотя сочетание задаётся через clusterIds"
            )
    else:
        unknown = [l for l in r["locs"] if l not in loc_ref]
        if unknown:
            problems.append(
                "нет одиночного результата для локаций: " + ", ".join(unknown)
                + " — сверить не с чем"
            )
        else:
            expected = frozenset().union(*(loc_ref[l] for l in r["locs"]))
            problems.append(diff_ids("locationIds", f["locations"], expected))
        if f["clusters"]:
            problems.append(
                f"в ссылке есть clusterIds ({len(f['clusters'])} шт.), "
                "хотя сочетание задаётся через locationIds"
            )

    budget = r["budgets"][0]
    if budget not in budget_ref:
        problems.append(f"нет одиночного результата для бюджета «{budget}» — цены сверить не с чем")
    elif f["price"] != budget_ref[budget]:
        problems.append(f"{fmt_price(f['price'])}, ожидалось {fmt_price(budget_ref[budget])}")
    return [p for p in problems if p]


def find_duplicates(results):
    """Несколько результатов на один и тот же набор ответов «локации × бюджет»."""
    seen = {}
    for r in results:
        if len(r["budgets"]) == 1 and not r["extra"]:
            seen.setdefault((frozenset(r["locs"]), r["budgets"][0]), []).append(r)
    return [(k, rs) for k, rs in seen.items() if len(rs) > 1]


MAX_LOCS_FOR_SUBSETS = 12  # 2^12 наборов — дальше перебор не имеет смысла


def missing_location_sets(results, singles, all_locs):
    """
    Наборы локаций (всех размеров), для которых в квизе нет результата при
    каком-либо бюджете. Учитываются только локации и бюджеты, которые
    встречаются в одиночных результатах. Возвращает [(набор, [бюджеты])].
    """
    locs = [l for l in all_locs if any(r["locs"][0] == l for r in singles)]
    budgets = list(dict.fromkeys(r["budgets"][0] for r in singles))
    if len(locs) > MAX_LOCS_FOR_SUBSETS:
        return [], len(budgets)
    have = {
        (frozenset(r["locs"]), r["budgets"][0])
        for r in results if len(r["budgets"]) == 1 and not r["extra"]
    }
    missing = []
    for mask in range(1, 1 << len(locs)):
        s = frozenset(l for i, l in enumerate(locs) if mask & (1 << i))
        lost = [b for b in budgets if (s, b) not in have]
        if lost:
            missing.append((s, lost))
    missing.sort(key=lambda x: (len(x[0]), fmt_locset(x[0])))
    return missing, len(budgets)

# ------------------------------------------------------------
#  4. Проверка выдачи каталога
# ------------------------------------------------------------

EMPTY_RE = re.compile(r"ничего\s+не\s+найдено", re.IGNORECASE)
FOUND_RE = re.compile(r"Найдено[^\d]*(\d+)", re.IGNORECASE)


def check_link(url: str, timeout: int = 20):
    """Возвращает (status, count, err): status — 'ok' | 'empty' | 'error'."""
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout, allow_redirects=True)
    except requests.RequestException as e:
        return "error", None, f"request error: {e}"
    if r.status_code != 200:
        return "error", None, f"HTTP {r.status_code}"

    html = r.text
    if EMPTY_RE.search(html):
        return "empty", 0, None
    m = FOUND_RE.search(html)
    if not m:
        return "error", None, (
            "на странице нет ни «Найдено N», ни «ничего не найдено» "
            "(сменилась вёрстка или открылась не та страница)"
        )
    count = int(m.group(1))
    if count == 0:
        return "empty", 0, None
    return "ok", count, None


# ------------------------------------------------------------

def main():
    print(f"\n     Проверка результатов квиза МГ на {MG_BASE_URL}\n")

    # 1. ID квиза на сайте
    try:
        site_quiz_id = get_site_quiz_id()
    except StopCheck as e:
        print(f" ВНИМАНИЕ: {e}")
        print("     Проверка остановлена: не удалось убедиться, что на сайте тот же квиз.")
        sys.exit(3)
    if site_quiz_id != QUIZ_ID:
        print(" ВНИМАНИЕ: кнопка «Каталог участков» на сайте открывает другой квиз!")
        print(f"     На сайте: {site_quiz_id}")
        print(f"     В тесте:  {QUIZ_ID}")
        print("     Проверка остановлена — обновите QUIZ_ID в скрипте.")
        sys.exit(3)
    print(f"     ID квиза на сайте совпадает: {QUIZ_ID}\n")

    # 2. Данные квиза
    try:
        data = load_quiz()
    except Exception as e:
        print(f" ERROR: не удалось получить данные квиза: {e}")
        sys.exit(1)

    try:
        results, config_issues, budget_q, loc_q = parse_results(data)
    except StopCheck as e:
        print(f" ВНИМАНИЕ: {e}")
        print("     Проверка остановлена.")
        sys.exit(3)

    # 3. Группы
    singles = [r for r in results if is_single(r)]
    combos = [r for r in results if is_derivable_combo(r)]
    special = [r for r in results if not is_single(r) and not is_derivable_combo(r)]
    if not singles:
        print(" ВНИМАНИЕ: в квизе нет ни одного одиночного результата (одна локация × один бюджет).")
        print("     Проверка остановлена.")
        sys.exit(3)

    all_locs = list(answers_of(loc_q).values())
    all_budgets = list(answers_of(budget_q).values())
    for name, values, key in (("бюджета", all_budgets, "budgets"), ("локации", all_locs, "locs")):
        covered = {a for r in results for a in r[key]}
        for a in values:
            if a not in covered:
                config_issues.append(f"вариант {name} «{a}» не используется ни в одном результате")

    for (locset, budget), rs in find_duplicates(results):
        links = list(dict.fromkeys(r["link"] for r in rs))
        msg = f"{len(rs)} результата на один набор: {fmt_locset(locset)}  |  {budget}"
        if len(links) > 1:
            msg += " — с разными ссылками:" + "".join(f"\n           {l}" for l in links)
        config_issues.append(msg)

    missing, n_budgets = missing_location_sets(results, singles, all_locs)
    for locset, lost in missing:
        which = "ни для одного бюджета" if len(lost) == n_budgets else "для бюджетов: " + ", ".join(lost)
        config_issues.append(f"нет результата для набора локаций {fmt_locset(locset)} — {which}")

    loc_ref, cluster_ref, cluster_locs, budget_ref = build_reference(singles, combos, config_issues)

    combo_issues = []
    for r in combos:
        problems = check_combo(r, loc_ref, cluster_ref, cluster_locs, budget_ref)
        if problems:
            combo_issues.append((r, problems))

    print(f"     Результатов в квизе: {len(results)}")
    print(f"       одиночных (локация × бюджет): {len(singles)}")
    print(f"       сочетаний нескольких локаций: {len(combos)}  — сверяются с одиночными")
    print(f"       особых (доп. вопросы, несколько бюджетов и т. п.): {len(special)}\n")

    if config_issues:
        print("     Внимание: проблемы в настройке результатов квиза:")
        for i in config_issues:
            print(f"       - {i}")
        print()

    if combo_issues:
        print("     Сочетания, ссылки которых не совпадают с одиночными результатами:")
        for r, problems in combo_issues:
            print(f"       - {r['label']}")
            for p in problems:
                print(f"           {p}")
            print(f"         {r['link']}")
        print()
    else:
        print(f"     Ссылки всех {len(combos)} сочетаний совпадают с одиночными результатами.\n")

    # 4. Выдача каталога — одиночные и особые, каждую ссылку один раз
    by_link = {}
    for r in singles + special:
        by_link.setdefault(r["link"], []).append(r["label"])

    empty, errors = [], []
    print(f"     Проверяю выдачу: {len(singles) + len(special)} результатов, "
          f"уникальных ссылок {len(by_link)}...\n")
    for link, labels in by_link.items():
        status, count, err = check_link(link)
        head = labels[0] + (f"  (+ ещё {len(labels) - 1})" if len(labels) > 1 else "")
        if status == "error":
            print(f" ERROR: {head}  — {err}")
            errors.append((labels, err, link))
        elif status == "ok":
            print(f"     OK: {head}  — {count}")
        else:
            print(f" EMPTY: {head}  — 0 участков")
            empty.append((labels, link))
        time.sleep(0.2)

    print("\n     Итоги проверки:")
    print(f"     Проверено ссылок:            {len(by_link)}")
    print(f"     Непустых:                    {len(by_link) - len(empty) - len(errors)}")
    print(f"     Пустых:                      {len(empty)}")
    print(f"     Ошибок:                      {len(errors)}")
    print(f"     Расхождений в сочетаниях:    {len(combo_issues)}")
    print(f"     Проблем в настройке:         {len(config_issues)}")

    if empty:
        print("\n     Ссылки с пустой выдачей:")
        for labels, link in empty:
            for l in labels:
                print(f"       - {l}")
            print(f"         {link}")
    if errors:
        print("\n     Ссылки с ошибкой:")
        for labels, err, link in errors:
            for l in labels:
                print(f"       - {l}")
            print(f"         {err}")
            print(f"         {link}")

    if config_issues or combo_issues or empty or errors:
        sys.exit(2)
    print("\n     ОШИБОК НЕТ")


if __name__ == "__main__":
    start = time.time()
    try:
        main()
    finally:
        elapsed = time.time() - start
        mins, secs = int(elapsed // 60), int(elapsed % 60)
        if mins:
            print(f"\n     Время выполнения теста: {mins} мин {secs} сек ({elapsed:.2f} сек)")
        else:
            print(f"\n     Время выполнения теста: {secs} сек ({elapsed:.2f} сек)")
