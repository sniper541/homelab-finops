import { bearerHeader, browserCredentials } from "./nativeAuth";
import type { Category, Transaction } from "./domain";
import { AuthenticationError, getAccessToken } from "./auth";

const apiBaseUrl = import.meta.env.VITE_API_BASE_URL ?? "/api";

export class MissingProfile extends AuthenticationError {}

export type Holding = {currency:string; accounts:number; balance:string};
type DashboardData = {
  holdings: Holding[];
  transactions: Transaction[];
  categories: Category[];
  isFallback: boolean;
};

async function getJson<T>(path: string, token: string): Promise<T> {
  const response = await fetch(`${apiBaseUrl}${path}`, {
    credentials: browserCredentials("same-origin"), cache:"no-store",redirect:"error",
    headers: {
      Accept: "application/json",
      ...bearerHeader(token)
    }
  });

  if (response.status === 403 && response.headers?.get("content-type")?.startsWith("application/json")) {
    const body = await response.json().catch(() => null);
    if (body?.detail === "User is not linked to FinOps") throw new MissingProfile("Нет доступа к профилю.");
  }
  if (response.status === 401 || response.status === 403) {
    throw new AuthenticationError("Нет доступа к API. Попробуйте войти снова.");
  }
  if (!response.ok) {
    throw new Error(`API request failed: ${response.status}`);
  }

  return response.json() as Promise<T>;
}

export async function getDashboardData(): Promise<DashboardData> {
  const token = await getAccessToken();
  try {
    const [holdings, transactions, categories] = await Promise.all([
      getJson<Holding[]>("/wallets/totals", token),
      getJson<Transaction[]>("/transactions?limit=100", token),
      getJson<Category[]>("/categories", token)
    ]);

    return {
      holdings,
      transactions,
      categories,
      isFallback: false
    };
  } catch (error) {
    if (error instanceof AuthenticationError) throw error;
    throw new Error("Не удалось загрузить данные. Попробуйте обновить страницу позже.");
  }
}
