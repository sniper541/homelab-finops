# FinOps Web authentication

The browser uses `keycloak-js` with Authorization Code Flow (`standard`) and
PKCE `S256`: https://auth.sniper541.com, realm `finops`, public client `finops-web`.
No client secret is required. Access and refresh tokens remain in memory.
The adapter initializes once before React mounts. Login and logout redirect via
Keycloak and return to the current origin's `/`. A page reload checks the SSO session.
Before dashboard requests, the access token is refreshed if less than 30 seconds
remain. All three requests include `Authorization: Bearer <access token>`.

FastAPI verifies RS256, issuer, expiry, audience `finops-api` and subject, then maps
`sub` to an active internal user. The browser never supplies a user identity.
API failures are shown explicitly; no demonstration balances replace real data.

## Keycloak client

- Client authentication OFF; Standard flow ON; Direct access grants OFF.
- Valid redirect URI and post logout redirect URI: `https://app.sniper541.com/`.
- Web origins: `https://app.sniper541.com`.
- For local development, explicitly allow `http://localhost:5173/*` for both redirect
  settings and `http://localhost:5173` for Web origins.

## Checks

Node 22; Python `.venv` is not needed. For manual edits use `vi`.

```bash
cd /home/sniper541/homelab-finops/applications/web
npm ci
npm test
npm run build
```

After deploying, check login in a private window, `response_type=code` and
`code_challenge_method=S256` in the authorization request, successful dashboard
requests with Bearer and no client-selected identity, session restoration after reload, refresh after
token expiry, and logout returning to the login screen. Do not copy tokens into logs.
For cross-origin API requests, the API must allow the app origin and Authorization
header in its CORS preflight response.

Adapter documentation: https://www.keycloak.org/securing-apps/javascript-adapter

## Welcome screen and registration

`AuthScreen.tsx` and `welcome.css` provide the responsive public welcome screen.
Login navigates to the native Keycloak form under the same public application
origin. React has no username/password inputs. Master/admin stay on the separate
administration host. The Telegram button sets a fixed Keycloak idpHint of telegram. Both paths use
the same PKCE flow and callback. No provider secret belongs in Vite. Existing
SSO sessions may be reused. Test in a private window. Broker login does not
enrol a financial profile or change a bot binding. The API requires an active
profile mapped to the Keycloak subject. Never treat Telegram OIDC sub as Bot API id.

Registration is off. First configure SMTP, email verification and anti-abuse controls.
After enabling **finops → Realm settings → Login →
User registration**, set the non-secret GitHub Actions repository variable
`FINOPS_REGISTRATION_ENABLED=true` and rerun Web CI. For local Vite, set
`VITE_REGISTRATION_ENABLED=true`. The enabled CTA calls `keycloak.register()`;
the flag alone does not enable registration on the server.

Theme build, initial ArgoCD adoption, realm settings and rollback:
[Keycloak theme instructions](../keycloak/README.md).

### Connect an existing profile
A 403 with the specific unlinked-profile response offers the bot proof screen, never a new ledger. For a Web-only ledger, use the profile check and open the connect link before sending /start. The only Telegram deep-link parameter is the fixed word connect. See the [bot guide](../bot/README.md). Never log or persist either code.

## Импорт операций
UTF-8, до 128 КиБ и 100 строк данных. Заголовок date;type;category;amount;description. Разделитель точка с запятой. Дата ГГГГ-ММ-ДД, вид income или expense, существующая активная категория с точным названием, положительная сумма до копеек и необязательный комментарий. Дата фиксируется в полдень по профилю. Перед записью проверить весь список. Предпросмотр действует 10 минут. Отмена не создаёт проводок. В БД остаётся техническая квитанция, файл не сохраняется.

Overview requires API b24e17f or newer. The hero uses /wallets/totals per currency for active accounts. Analytics uses /reports/period with details=true. The chart pages through up to 36 active intervals per currency. The list of 100 recent records is independent from report calculations.
