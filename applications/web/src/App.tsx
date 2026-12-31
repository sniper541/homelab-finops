import {Announcement} from "./Controls";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import {
  ArrowRight,
  BarChart3,
  Plus,
  CalendarDays,
  Clock3,
  LayoutDashboard,
  LockKeyhole,
  LogIn,
  LogOut,
  RefreshCcw,
  UserRound,
  Wallet
} from "lucide-react";
import AccountLink from "./AccountLink";
import { getDashboardData, MissingProfile, type Holding } from "./api";
import { AuthenticationError, logout } from "./auth";
import Wallets, { moneyText } from "./Wallets";
import PeriodReport, {type Selection} from "./PeriodReport";
import HistoryPanel from "./HistoryPanel";
import PersonalData from "./PersonalData";
import ProfileSettings from "./ProfileSettings";
import CategoryLibrary from "./CategoryLibrary";
import Planning from "./Planning";
import CsvImport from "./CsvImport";
import NativeLogin, { PasswordRecovery } from "./NativeLogin";
import { MiniAppEntry, MiniAppFullscreen } from "./MiniAppEntry";
import { isMiniApp, logoutMiniApp, telegramApp } from "./miniApp";
import { GlassDetailSetting, useEntryGlass } from "./EntryGlass";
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

function WorkspaceNavigation({
  className, label, current, lens, children
}: {
  className: string;
  label: string;
  current: string;
  lens?: ReactNode;
  children: ReactNode;
}) {
  const nav = useRef<HTMLElement>(null);
  const indicator = useRef<HTMLSpanElement>(null);

  useLayoutEffect(() => {
    const track = nav.current;
    const light = indicator.current;
    if (!track || !light) return;
    const highlight = light;
    const link = track.querySelector<HTMLElement>('[aria-current="location"]');

    function positionLight() {
      highlight.toggleAttribute("data-visible", Boolean(link?.offsetWidth));
      if (!link?.offsetWidth) return;
      highlight.style.translate = `${link.offsetLeft}px ${link.offsetTop}px`;
      highlight.style.width = `${link.offsetWidth}px`;
      highlight.style.height = `${link.offsetHeight}px`;
    }

    positionLight();
    const observer = new ResizeObserver(positionLight);
    observer.observe(track);
    if (link) observer.observe(link);
    return () => observer.disconnect();
  }, [current]);

  return <nav ref={nav} className={className} aria-label={label} data-glass-host={lens ? "" : undefined}>
    {lens}
    <span ref={indicator} className="nav-indicator" aria-hidden="true" />
    {children}
  </nav>;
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
  const [current, setCurrent] = useState(() => location.hash || "#dashboard");
  useEffect(() => {
    function syncLocation() { setCurrent(location.hash || "#dashboard"); }
    window.addEventListener("hashchange", syncLocation);
    return () => window.removeEventListener("hashchange", syncLocation);
  }, []);

  useEffect(() => {
    const back = isMiniApp() ? telegramApp()?.BackButton : undefined;
    if (!back || current === "#dashboard") return;
    const goHome = () => { location.hash = "#dashboard"; };
    back.onClick(goHome);
    back.show();
    return () => { back.offClick(goHome); back.hide(); };
  }, [current]);

  function locationState(hash: string) {
    return current === hash ? "location" : undefined;
  }

  const [selection,openHistory]=useState<Selection>();
  const accountCount = dashboard.holdings.reduce((n,h)=>n+h.accounts,0);
  const profileOpen = current === "#profile";
  useLayoutEffect(() => {
    if (profileOpen) document.getElementById("profile-heading")?.focus();
    else document.getElementById(location.hash.slice(1))?.scrollIntoView();
  }, [profileOpen]);

  const preference = useEntryGlass();
  const { effects } = preference;

  return (
    <main className="app-shell">
      <div className="workspace-chrome">
        <div className="workspace-light" aria-hidden="true" />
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

          <WorkspaceNavigation className="nav-list" label="Разделы кабинета" current={current}
            lens={effects && <effects.NavigationGlass />}>
            <a href="#dashboard" aria-current={locationState("#dashboard")}>
              <LayoutDashboard aria-hidden="true" />
              Обзор
            </a>
            <a href="#reports" aria-current={locationState("#reports")}>
              <BarChart3 aria-hidden="true" />
              Аналитика
            </a>
            <a href="#history" aria-current={locationState("#history")}>
              <Clock3 aria-hidden="true" />
              История
            </a>
            <a href="#wallets" aria-current={locationState("#wallets")}>
              <Wallet aria-hidden="true" />
              Счета
            </a>
            <a href="#plans-heading" aria-current={locationState("#plans-heading")}>
              <CalendarDays aria-hidden="true" />
              Планы и лимиты
            </a>
            <a href="#profile" aria-current={locationState("#profile")}>
              <UserRound aria-hidden="true" />
              Профиль
            </a>
          </WorkspaceNavigation>
        </aside>

        <WorkspaceNavigation className="bottom-nav" label="Быстрые действия" current={current}
          lens={effects && <effects.NavigationGlass />}>
          <a href="#dashboard" aria-current={locationState("#dashboard")}><LayoutDashboard aria-hidden="true"/>Обзор</a>
          <a href="#reports" aria-current={locationState("#reports")}><BarChart3 aria-hidden="true"/>Отчёт</a>
          <button type="button" onClick={()=>{
            const entry=document.getElementById("new-entry") as HTMLButtonElement|null;
            if (profileOpen) location.hash = "wallets";
            else if(entry && !entry.disabled)entry.click();
            else if (location.hash === "#wallets") document.getElementById("wallets")?.scrollIntoView();
            else location.hash = "wallets";
          }}><Plus aria-hidden="true"/>Добавить</button>
          <a href="#history" aria-current={locationState("#history")}><Clock3 aria-hidden="true"/>История</a>
          <a href="#wallets" aria-current={locationState("#wallets")}><Wallet aria-hidden="true"/>Счета</a>
          <a href="#plans-heading" aria-current={locationState("#plans-heading")}><CalendarDays aria-hidden="true"/>Планы</a>
        </WorkspaceNavigation>
      </div>
      {profileOpen ? <section className="content" id="profile" data-glass-skip="">
        <header className="topbar workspace-header">
          <div className="workspace-header-light" aria-hidden="true" />
          <h1 id="profile-heading" tabIndex={-1}>Профиль FinOps</h1>
          <div className="topbar__actions">
            <a className="ghost-button" href="#dashboard"><LayoutDashboard aria-hidden="true" />Обзор</a>
            <button className="ghost-button" type="button" onClick={onLogout}>
              <LogOut aria-hidden="true" />Выйти
            </button>
          </div>
        </header>
        <ProfileSettings onRefresh={onRefresh} />
        <PersonalData />
        <GlassDetailSetting preference={preference} />
      </section> : null}
      <section className="content" id="dashboard" data-glass-skip="" hidden={profileOpen}>
        <header className="topbar workspace-header">
          <div className="workspace-header-light" aria-hidden="true" />
          <div>
            <h1>Обзор финансов</h1>
            <Announcement/>
          </div>

          <div className="topbar__actions">
            {isMiniApp() && <MiniAppFullscreen />}
            <a className="ghost-button" href="#profile"><UserRound aria-hidden="true" />Профиль</a>
            <button className="primary-button" type="button" onClick={onRefresh} disabled={isLoading} aria-busy={isLoading} data-glass-host={effects ? "" : undefined}>
              {effects && <effects.ActionGlass />}
              <RefreshCcw aria-hidden="true" className={isLoading ? "is-spinning" : ""} />
              Обновить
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
        <HistoryPanel selection={selection} categories={dashboard.categories} transactions={dashboard.transactions} refreshing={isLoading} onRefresh={onRefresh} />
      </section>
    </main>
  );
}

export default function App() {
  const [dashboard, setDashboard] = useState<DashboardState>(defaultState);
  const [isLoading, setIsLoading] = useState(false);
  const [missing,setMissing] = useState(false);
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [message, setMessage] = useState("");
  const [miniClosed, setMiniClosed] = useState(false);
  const mini = isMiniApp();
  const epoch = useRef(0);
  const refreshing = useRef(false);
  const [recovery] = useState(() => /^#recover=([A-Za-z0-9_=-]{1,512})$/.exec(location.hash)?.[1]);
  useLayoutEffect(() => {
    if (recovery) window.history.replaceState(window.history.state, "", location.pathname + location.search);
  }, [recovery]);

  const acceptNativeSession = useCallback(() => {
    setMessage("");
    setIsAuthenticated(true);
  }, []);

  const refreshDashboard = useCallback(async (background = false) => {
    if (background && refreshing.current) return;
    const request = ++epoch.current;
    refreshing.current = true;
    if (!background) {
      setIsLoading(true);
      setMessage("");
    }
    try {
      const nextDashboard = await getDashboardData();
      if (request !== epoch.current) return;
      setDashboard(previous =>
        background && JSON.stringify(previous) === JSON.stringify(nextDashboard) ? previous : nextDashboard
      );
    } catch (error) {
      if (request !== epoch.current) return;
      if (background && !(error instanceof AuthenticationError)) return;
      setDashboard(defaultState);
      setMessage(error instanceof Error ? error.message : "Не удалось загрузить данные.");
      if (error instanceof MissingProfile && !mini) setMissing(true);
      else if (error instanceof AuthenticationError) {
        setIsAuthenticated(false);
        if (mini) setMiniClosed(true);
      }
    } finally {
      if (request === epoch.current) {
        refreshing.current = false;
        setIsLoading(false);
      }
    }
  }, [mini]);

  async function handleLogout() {
    try {
      if (mini) {
        if (!await logoutMiniApp()) throw new AuthenticationError("Не удалось выйти.");
        setMiniClosed(true);
      } else {
        await logout();
      }
      epoch.current++;
      refreshing.current = false;
      setIsLoading(false);
      setIsAuthenticated(false);
      setMissing(false);
      setDashboard(defaultState);
    }
    catch { setMessage("Не удалось завершить сессию. Попробуйте выйти ещё раз."); }
  }

  useEffect(() => {
    if (isAuthenticated) void refreshDashboard();
  }, [isAuthenticated, refreshDashboard]);

  useEffect(() => {
    if (!isAuthenticated || missing) return;
    const app = mini ? telegramApp() : undefined;
    const refreshWhenVisible = () => {
      if (!document.hidden) void refreshDashboard(true);
    };
    const timer = window.setInterval(refreshWhenVisible, 60_000);
    document.addEventListener("visibilitychange", refreshWhenVisible);
    window.addEventListener("focus", refreshWhenVisible);
    const supportsActivation = app?.isVersionAtLeast?.("8.0");
    if (supportsActivation) app?.onEvent("activated", refreshWhenVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refreshWhenVisible);
      window.removeEventListener("focus", refreshWhenVisible);
      if (supportsActivation) app?.offEvent("activated", refreshWhenVisible);
    };
  }, [mini, isAuthenticated, missing, refreshDashboard]);

  if (recovery) return <PasswordRecovery token={recovery} />;
  if (!isAuthenticated) return mini ? <MiniAppEntry onSignedIn={acceptNativeSession} closed={miniClosed} /> :
    <NativeLogin onSignedIn={acceptNativeSession} />;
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
        onRefresh={() => { void refreshDashboard(); }}
      />
    </>
  );
}
