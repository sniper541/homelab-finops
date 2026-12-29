import {Announcement} from "./Controls";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import {
  ArrowRight,
  BarChart3,
  Plus,
  Bot,
  CalendarDays,
  Check,
  Clock3,
  LayoutDashboard,
  LockKeyhole,
  LogIn,
  LogOut,
  RefreshCcw,
  ShieldCheck,
  UserRound,
  MonitorSmartphone,
  Wallet
} from "lucide-react";
import AccountLink from "./AccountLink";
import { getDashboardData, MissingProfile, type Holding } from "./api";
import { AuthenticationError, keycloak, logout, profileUrl, sessionsUrl } from "./auth";
import Wallets, { moneyText } from "./Wallets";
import PeriodReport, {type Selection} from "./PeriodReport";
import HistoryPanel from "./HistoryPanel";
import PersonalData from "./PersonalData";
import ProfileSettings from "./ProfileSettings";
import CategoryLibrary from "./CategoryLibrary";
import Planning from "./Planning";
import CsvImport from "./CsvImport";
import AuthScreen from "./AuthScreen";
import NativeLogin from "./NativeLogin";
import NativeEnrollment from "./NativeEnrollment";
import { nativeMode } from "./nativeAuth";
import {
  type Category,
  type Transaction
} from "./domain";

type DashboardState = {
  holdings: Holding[];
  transactions: Transaction[];
  categories: Category[];
  isFallback: boolean;
};


const defaultState: DashboardState = {
  holdings: [],
  transactions: [],
  categories: [],
  isFallback: false
};

function Pill({ children }: { children: ReactNode }) {
  return <span className="pill">{children}</span>;
}

function Dashboard({
  dashboard,
  isLoading,
  onLogout,
  onRefresh
}: {
  dashboard: DashboardState;
  isLoading: boolean;
  onLogout: () => void;
  onRefresh: () => void;
}) {
  const [selection,openHistory]=useState<Selection>();
  const accountCount = dashboard.holdings.reduce((n,h)=>n+h.accounts,0);
  const operationCount = dashboard.transactions.length;
  const activeCategories = useMemo(
    () => dashboard.categories.filter((category) => category.is_active !== false).length,
    [dashboard.categories]
  );

  return (
    <main className="app-shell">
      <aside className="sidebar" aria-label="Основная навигация">
        <div className="brand">
          <div className="brand__mark">
            <Wallet aria-hidden="true" />
          </div>
          <div>
            <strong>FinOps</strong>
            <span>Личные финансы</span>
          </div>
        </div>

        <nav className="nav-list">
          <a href="#dashboard" className="is-active">
            <LayoutDashboard aria-hidden="true" />
            Обзор
          </a>
          <a href="#reports">
            <BarChart3 aria-hidden="true" />
            Аналитика
          </a>
          <a href="#history">
            <Clock3 aria-hidden="true" />
            История
          </a>
          <a href="#plans-heading">
            <CalendarDays aria-hidden="true" />
            Планы и лимиты
          </a>
          {!nativeMode && <>
          <a href={profileUrl} target="_blank" rel="noopener noreferrer" title="Открыть профиль Keycloak в новой вкладке">
            <UserRound aria-hidden="true" />
            Профиль
          </a>
          <a href={sessionsUrl} target="_blank" rel="noopener noreferrer" title="Открыть активные устройства Keycloak в новой вкладке">
            <MonitorSmartphone aria-hidden="true" />
            Устройства
          </a>
          </>}
        </nav>

        <div className="bot-card">
          <Bot aria-hidden="true" />
          <strong>Как добавить операцию</strong>
          <span>Откройте «Счета» и выберите «Добавить операцию». Для этого нужен активный счёт.</span>
        </div>
      </aside>

      <nav className="bottom-nav" aria-label="Быстрые действия">
        <a href="#dashboard"><LayoutDashboard/>Обзор</a>
        <a href="#reports"><BarChart3/>Отчёт</a>
        <button type="button" onClick={()=>{
          const entry=document.getElementById("new-entry") as HTMLButtonElement|null;
          if(entry && !entry.disabled)entry.click();
          else document.getElementById("wallets")?.scrollIntoView();
        }}><Plus/>Добавить</button>
        <a href="#history"><Clock3/>История</a>
        <a href="#wallets"><Wallet/>Счета</a>
      </nav>
      <section className="content" id="dashboard">
        <header className="topbar">
          <div>
            <h1>Обзор финансов</h1>
            <Announcement/>
          </div>

          <div className="topbar__actions">
            <a className="ghost-button" href="#wallets"><Wallet aria-hidden="true" />Счета</a>
            <button className="primary-button" type="button" onClick={onRefresh} disabled={isLoading} aria-busy={isLoading}>
              <RefreshCcw aria-hidden="true" className={isLoading ? "is-spinning" : ""} />
              Обновить
            </button>
            <button className="ghost-button" type="button" onClick={onLogout}>
              <LogOut aria-hidden="true" />
              Выйти
            </button>
          </div>
        </header>

        <section className="hero-band holdings" aria-label="Остатки на активных счетах">
          <div className="hero-band__copy">
            <span className="balance-label">На активных счетах</span>
            {isLoading && !accountCount ? <p role="status">Загружаем остатки…</p> :
              dashboard.holdings.length ? dashboard.holdings.map(h=>
                <h2 className="balance-value" key={h.currency}>{moneyText(h.balance,h.currency)}</h2>
              ) : <p>Остатки появятся после добавления первого счёта.</p>}
            <span className="balance-caption">С учётом начальных сумм и переводов. Операции без счёта исключены.</span>
          </div>
          <a className="ghost-button" href="#wallets"><Wallet aria-hidden="true"/>Счета · {accountCount}</a>
        </section>

        <PeriodReport categories={dashboard.categories} refresh={dashboard} open={openHistory} />
        <Wallets refresh={dashboard} categories={dashboard.categories} onRefresh={onRefresh} />
        <CategoryLibrary items={dashboard.categories} onRefresh={onRefresh}/>
        <CsvImport onRefresh={onRefresh}/>
        <Planning categories={dashboard.categories} refresh={dashboard} onRefresh={onRefresh}/>
        <section className="dashboard-grid">

          <HistoryPanel selection={selection} categories={dashboard.categories} transactions={dashboard.transactions} refreshing={isLoading} onRefresh={onRefresh} />

          <section className="panel">
            <div className="panel__header">
              <div>
                <h2>Сводка</h2>
              </div>
              <ShieldCheck aria-hidden="true" />
            </div>

            <div className="report-list">
              <div>
                <span>Загружено операций</span>
                <strong>{operationCount}</strong>
              </div>
              <div>
                <span>Активных категорий</span>
                <strong>{activeCategories}</strong>
              </div>
              <div>
                <span>Операции в выборке</span>
                <strong>
                  <CalendarDays aria-hidden="true" />
                  Последние 100
                </strong>
              </div>
              <div className="report-list__ready">
                <span>Защита аккаунта</span>
                <strong>
                  <Check aria-hidden="true" />
                  {nativeMode ? "Вход FinOps" : "Единый вход"}
                </strong>
              </div>
            </div>
          </section>
        </section>
        <PersonalData />
        <ProfileSettings onRefresh={onRefresh} />
        {import.meta.env.VITE_NATIVE_LOGIN_PILOT === "enabled" && !nativeMode && <NativeEnrollment />}
      </section>
    </main>
  );
}

export default function App() {
  const [dashboard, setDashboard] = useState<DashboardState>(defaultState);
  const [isLoading, setIsLoading] = useState(false);
  const [missing,setMissing] = useState(false);
  const [isAuthenticated, setIsAuthenticated] = useState(Boolean(keycloak.authenticated));
  const [message, setMessage] = useState("");

  const acceptNativeSession = useCallback(() => {
    setMessage("");
    setIsAuthenticated(true);
  }, []);

  async function refreshDashboard() {
    setIsLoading(true);
    setMessage("");
    try {
      const nextDashboard = await getDashboardData();
      if (nativeMode || keycloak.authenticated) setDashboard(nextDashboard);
    } catch (error) {
      setDashboard(defaultState);
      setMessage(error instanceof Error ? error.message : "Не удалось загрузить данные.");
      if (error instanceof MissingProfile) setMissing(true);
      else if (error instanceof AuthenticationError) setIsAuthenticated(false);
    } finally {
      setIsLoading(false);
    }
  }

  async function handleLogout() {
    try {
      await logout();
      if (nativeMode) {
        setIsAuthenticated(false);
        setDashboard(defaultState);
      }
    }
    catch { setMessage("Не удалось завершить сессию. Попробуйте выйти ещё раз."); }
  }

  useEffect(() => {
    keycloak.onAuthLogout = () => {
      setIsAuthenticated(false);
      setDashboard(defaultState);
      setMessage("Сессия завершена. Войдите снова.");
    };
    if (isAuthenticated) void refreshDashboard();
    return () => { keycloak.onAuthLogout = undefined; };
  }, [isAuthenticated]);

  if (!isAuthenticated) return nativeMode
    ? <NativeLogin onSignedIn={acceptNativeSession} />
    : <AuthScreen message={message} />;
  if (missing) return <main className="link-page"><article>
    <h1>Подключить профиль бота</h1>
    <p>Вход выполнен. У этого аккаунта пока нет доступа к активному профилю FinOps.</p>
    <AccountLink owner={false} />
    <button className="ghost-button" onClick={handleLogout}>Выйти</button>
    {message && message !== "Нет доступа к профилю." && <p role="alert">{message}</p>}
  </article></main>;

  return (
    <>
      {message && <p className="dashboard-message" role="alert">{message}</p>}
      <Dashboard
        dashboard={dashboard}
        isLoading={isLoading}
        onLogout={handleLogout}
        onRefresh={refreshDashboard}
      />
    </>
  );
}
