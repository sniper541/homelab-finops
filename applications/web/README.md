# Вход в FinOps Web

Маршруты `/` и `/native-login` открывают форму FinOps. FastAPI проверяет пароль, выдаёт сессию в HttpOnly cookie и определяет профиль на сервере. Web передаёт cookie с запросами. Настройки CORS API должны разрешать доверенный Web origin и credentials.

В текущем режиме достаточно пароля. Административная «Сводка» дополнительно требует свежего входа и проверки привязки Owner. Выход отзывает сессию. Регистрация новых профилей закрыта.

## Проверки

В `applications/web` с Node.js 22 выполни `npm ci`, `npm test` и `npm run build`. После выпуска проверь вход в приватном окне, сохранение сессии после обновления и завершение сессии при выходе. Без сессии закрытые маршруты API должны возвращать 401.

### Connect an existing profile
A 403 with the specific unlinked-profile response offers the bot proof screen, never a new ledger. For a Web-only ledger, use the profile check and open the connect link before sending /start. The only Telegram deep-link parameter is the fixed word connect. See the [bot guide](../bot/README.md). Never log or persist either code.

## Импорт операций
UTF-8, до 128 КиБ и 100 строк данных. Заголовок date;type;category;amount;description. Разделитель точка с запятой. Дата ГГГГ-ММ-ДД, вид income или expense, существующая активная категория с точным названием, положительная сумма до копеек и необязательный комментарий. Дата фиксируется в полдень по профилю. Перед записью проверить весь список. Предпросмотр действует 10 минут. Отмена не создаёт проводок. В БД остаётся техническая квитанция, файл не сохраняется.

Overview requires API b24e17f or newer. The hero uses /wallets/totals per currency for active accounts. Analytics uses /reports/period with details=true. The chart pages through up to 36 active intervals per currency. The list of 100 recent records is independent from report calculations.

### Liquid Glass

Файлы в `src/components/liquid-glass` взяты из [Liquid Glass UI](https://github.com/bilalgursen/liquid-glass/tree/64e81488d06060c6e5d3a4625a25d8fcf31afc0b) (MIT). `@ui-sdk/core` и `@ui-sdk/react` зафиксированы на 0.1.0-beta.13 (Apache-2.0). Лицензии копируются в `/licenses/` при сборке.

Liquid Glass включён по умолчанию на поддерживаемых устройствах. Преломление используется в витрине и кнопке входа, навигации кабинета и кнопке «Обновить». Его можно выключить переключателем «Преломление стекла». При недоступном WebGL2, системных настройках reduced motion, reduced transparency и forced colors используется CSS. Tailwind обрабатывает классы поставщика без Preflight. Суммы, таблицы и графики размещены на матовых поверхностях.

В кабинете стеклянная подсветка следует за активным разделом в боковой навигации и мобильном доке. При reduced motion позиция меняется сразу. Шрифт Manrope используется локально, в латинском и кириллическом поднаборах из @fontsource-variable/manrope 5.2.8. Лицензия OFL включена в /licenses/manrope-OFL.txt.
