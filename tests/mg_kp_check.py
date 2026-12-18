from selenium import webdriver
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
ch_options = Options()

ch_options.add_argument('--headless')
ch_options.page_load_strategy = 'eager'
driver = webdriver.Chrome(service = Service(ChromeDriverManager().install()), options = ch_options)
ch_options.page_load_strategy = 'eager'
from selenium.webdriver.support.ui import WebDriverWait as wait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.by import By
from selenium.common.exceptions import TimeoutException
import time
import json
from helpers.auth import auth_mg
from helpers.popups import remove_popups

driver.set_window_size(1600, 1000)
driver.implicitly_wait(10)


# Засекаем время начала теста
start_time = time.time()

with open('../data/data.json', 'r') as file:
    data = json.load(file)

# ============================================================
#  Переключение окружения: "prod" или "local"
# ============================================================
ENV = "prod"
# ============================================================

ENV_CONFIG = {
    "prod": {
        "base_url":  "https://moigektar.ru",
        "cred_key":  "LK_cred",
        "auth_url":    "https://moigektar.ru/12345",
    },
    "local": {
        "base_url":  "http://moigektar.localhost",
        "cred_key":  "LK_local_cred",
        "auth_url":    "http://moigektar.localhost/12345",
    },
}

config   = ENV_CONFIG[ENV]
BASE_URL = config["base_url"]

print(f"\n     Проверка генерации КП на домене {BASE_URL} | [{ENV.upper()}]\n")

try:
    if not auth_mg(driver, auth_url=config["auth_url"], creds=data[config["cred_key"]]):
        print(' ERROR: Проверка КП остановлена: не удалось войти на Мой Гектар')
        raise SystemExit(1)

    # Все необходимые элементы далее проверяются через явные ожидания.
    driver.implicitly_wait(0)
    driver.get(f"{BASE_URL}/catalogue?sortId=price")
    remove_popups(driver)

    download = (By.XPATH, '(//*[contains(@class, "js-card-special-icon-click-download")])[2]')
    button = wait(driver, 15).until(EC.element_to_be_clickable(download))
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", button)
    opened = set(driver.window_handles)
    button.click()
    new_window = wait(driver, 15).until(lambda browser: set(browser.window_handles) - opened)
    driver.switch_to.window(next(iter(new_window)))

    look = (By.XPATH, '//*[@title="Посмотреть"]')
    for attempt in range(1, 21):
        try:
            wait(driver, 60).until(EC.visibility_of_element_located(look))
            print(f'     OK: КП сгенерировано. Попытка номер {attempt}')
            break
        except TimeoutException:
            if attempt == 20:
                print(' ERROR: На странице генерации КП нет кнопки «Посмотреть»')
                raise SystemExit(1)
            driver.refresh()
finally:
    driver.quit()


# Вычисляем и выводим время выполнения теста
end_time = time.time()
elapsed_time = end_time - start_time
minutes = int(elapsed_time // 60)
seconds = int(elapsed_time % 60)

if minutes > 0:
    print(f'\n     Время выполнения теста: {minutes} мин {seconds} сек ({elapsed_time:.2f} сек)')
else:
    print(f'\n     Время выполнения теста: {seconds} сек ({elapsed_time:.2f} сек)')