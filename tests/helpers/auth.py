from selenium.common.exceptions import (
    ElementClickInterceptedException,
    StaleElementReferenceException,
    TimeoutException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from .popups import remove_popups


PASSWORD_FORM = '#modal-auth-lk form:has(#authform-password)'
SIGNED_IN = (By.CSS_SELECTOR, '.w-navbar__lk-auth-icon')
LOGIN_ERRORS = (By.CSS_SELECTOR, f'{PASSWORD_FORM} :is(.error, .invalid-feedback)')


def _click_when_ready(locator):
    def click(driver):
        element = EC.element_to_be_clickable(locator)(driver)
        if not element:
            return False
        try:
            element.click()
        except ElementClickInterceptedException:
            remove_popups(driver)
            return False
        return True

    return click


def _login_result(driver):
    if driver.find_elements(*SIGNED_IN):
        return 'success'
    if any(error.is_displayed() and error.text.strip() for error in driver.find_elements(*LOGIN_ERRORS)):
        return 'rejected'
    return False


def auth_mg(driver, auth_url: str, creds: dict, btn_index: int = 1) -> bool:
    """Входит по паролю и возвращает True после появления меню пользователя."""
    implicit_wait = driver.timeouts.implicit_wait
    stage = 'открытие страницы входа'
    try:
        # Поиск необязательных попапов не должен ждать, пока они появятся.
        # Обязательные элементы формы ждём явно, независимо от настроек теста.
        driver.implicitly_wait(0)
        wait = WebDriverWait(driver, 12, poll_frequency=0.2,
                             ignored_exceptions=(StaleElementReferenceException,))
        driver.get(auth_url)
        remove_popups(driver)

        stage = 'открытие окна входа'
        wait.until(_click_when_ready((By.XPATH, f'(//*[@href="#modal-auth-lk"])[{btn_index}]')))
        stage = 'переключение на вкладку «По паролю»'
        wait.until(_click_when_ready((By.CSS_SELECTOR, '#modal-auth-lk.uk-open li.js-switcher-login > a')))

        stage = 'заполнение формы входа'
        for field in ('login', 'password'):
            locator = (By.CSS_SELECTOR, f'{PASSWORD_FORM} #authform-{field}')
            wait.until(EC.element_to_be_clickable(locator)).send_keys(str(creds[field]))

        stage = 'отправка формы входа'
        wait.until(_click_when_ready((By.CSS_SELECTOR, f'{PASSWORD_FORM} button[type="submit"]')))

        stage = 'подтверждение входа'
        result = WebDriverWait(driver, 25, poll_frequency=0.25,
                               ignored_exceptions=(StaleElementReferenceException,)).until(_login_result)
        if result == 'rejected':
            print(' ERROR: Сайт отклонил вход по паролю')
            return False
        return True
    except TimeoutException:
        print(f' ERROR: Не удалось авторизоваться — таймаут на этапе «{stage}»')
        return False
    except Exception as error:
        print(f' ERROR: Не удалось авторизоваться — {str(error).splitlines()[0]}')
        return False
    finally:
        driver.implicitly_wait(implicit_wait)
