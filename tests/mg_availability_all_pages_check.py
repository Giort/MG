from selenium import webdriver
from selenium.webdriver.chrome.service import Service as ChromeService
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
import time
import json
import os
from helpers.auth import auth_mg

# ============================================================
#  Переключение окружения: "prod" или "local"
# ============================================================
ENV = "prod"
# ============================================================

ENV_CONFIG = {
    "prod": {
        "mg_base_url": "https://moigektar.ru",
        "lk_base_url": "https://cabinet.moigektar.ru",
        "cred_key":    "LK_cred",
        "auth_url":    "https://moigektar.ru/12345",
        "skip_auth":   False,
    },
    "local": {
        "mg_base_url": "http://moigektar.localhost",
        "lk_base_url": "http://cabinet.moigektar.localhost",
        "cred_key":    "LK_local_cred",
        "auth_url":    "http://moigektar.localhost/12345",
        "skip_auth":   False,
    },
}

config     = ENV_CONFIG[ENV]
MG_BASE_URL = config["mg_base_url"]
LK_BASE_URL = config["lk_base_url"]

with open('../data/data.json', 'r') as file:
    data = json.load(file)

start_time = time.time()


class PageChecker:
    def __init__(self, mg_base_url):
        self.mg_base_url = mg_base_url.rstrip('/')
        self.driver = None

    def init_driver(self):
        ch_options = Options()
        ch_options.add_argument('--headless')
        ch_options.page_load_strategy = 'eager'
        service = ChromeService(executable_path=ChromeDriverManager().install())
        self.driver = webdriver.Chrome(service=service, options=ch_options)
        self.driver.set_window_size(1680, 1000)
        self.driver.implicitly_wait(10)
        return self.driver

    def check_page(self, page_config, timeout=20):
        page_path      = page_config['path']
        page_name      = page_config['name']
        xpath_selector = page_config['xpath']

        full_url = f"{self.mg_base_url}/{page_path.lstrip('/')}"

        for attempt in range(3):
            try:
                self.driver.get(full_url)
                WebDriverWait(self.driver, timeout).until(
                    EC.visibility_of_element_located((By.XPATH, xpath_selector))
                )
                print(f"     OK: {page_name}")
                return True

            except TimeoutException:
                if attempt < 2:
                    time.sleep(1)
                else:
                    print(f" ERROR: {page_name} - элемент не найден")
                    return False
            except Exception as e:
                if attempt < 2:
                    time.sleep(1)
                else:
                    print(f" ERROR: {page_name} - {str(e)}")
                    return False

    def check_all_pages(self, pages_config, delay=1):
        print(f"\n     Проверка доступности всех страниц МГ на домене {MG_BASE_URL}  [{ENV.upper()}]\n")

        if config["skip_auth"]:
            self.driver.get(f'{self.mg_base_url}/catalogue-no-auth')
            time.sleep(6)
        elif not auth_mg(self.driver, auth_url=config["auth_url"], creds=data[config["cred_key"]]):
            raise RuntimeError('Проверка страниц остановлена: не удалось войти на Мой Гектар')

        results = {}
        skipped = []
        for page_config in pages_config:
            # Страница исключена из проверки доступности
            if page_config.get('skip_availability_check', False) is True:
                print(f"     ПРОПУЩЕНА: {page_config['name']}")
                skipped.append(page_config['name'])
                continue

            result = self.check_page(page_config)
            results[page_config['name']] = result
            time.sleep(delay)

        return results, skipped

    def close(self):
        if self.driver:
            self.driver.quit()


def load_pages_config(config_file='../data/mg_pages.json'):
    try:
        if not os.path.exists(config_file):
            raise FileNotFoundError(f" ERROR: Файл конфигурации не найден: {config_file}")

        with open(config_file, 'r', encoding='utf-8') as f:
            config_data = json.load(f)

        return config_data

    except json.JSONDecodeError as e:
        print(f" ERROR: Ошибка в формате JSON файла {config_file}: {e}")
        raise
    except Exception as e:
        print(f" ERROR: Ошибка загрузки конфигурации: {e}")
        raise


def get_default_pages_config():
    return [
        {
            'name':  'Главная страница',
            'path':  '',
            'xpath': "//h1[contains(., 'Мой гекатар')]",
        },
        {
            'name':  'Страница актива',
            'path':  'batches/64145',
            'xpath': "(//*[@uk-toggle='target: #modal-batch-detail'])[2]",
        },
        {
            'name':  'Страница для брокеров',
            'path':  'broker',
            'xpath': "(//*[contains(@class, 'uk-inline-clip') and contains(.,'Усадьба Императрицы')])[1]",
        },
    ]


def main():
    checker = PageChecker(MG_BASE_URL)

    try:
        pages_config = load_pages_config()

        checker.init_driver()
        results, skipped = checker.check_all_pages(pages_config, delay=1)

        failed_pages = [name for name, res in results.items() if not res]

        print(f"\n     Итоги проверки:")
        print(f"     Всего страниц: {len(results)}")
        print(f"     Успешно: {len(results) - len(failed_pages)}")
        print(f"     Ошибок: {len(failed_pages)}")
        if skipped:
            print(f"     Пропущено: {len(skipped)}")

        if failed_pages:
            print(f"\n     Недоступные страницы:")
            for page in failed_pages:
                print(f"       - {page}")
        else:
            print(f"\n     ОШИБОК НЕТ")

    except Exception as e:
        print(f" Критическая ошибка: {e}")
    finally:
        checker.close()


if __name__ == "__main__":
    main()

end_time = time.time()
elapsed_time = end_time - start_time
minutes = int(elapsed_time // 60)
seconds = int(elapsed_time % 60)

if minutes > 0:
    print(f'\n     Время выполнения теста: {minutes} мин {seconds} сек ({elapsed_time:.2f} сек)')
else:
    print(f'\n     Время выполнения теста: {seconds} сек ({elapsed_time:.2f} сек)')