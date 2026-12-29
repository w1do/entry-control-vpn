import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearch } from "@tanstack/react-router";
import {
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  LockKeyhole,
  Mail,
  Moon,
  ShieldCheck,
  Sun,
} from "lucide-react";
import { useState, type FormEvent } from "react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, isMockMode, setCsrfToken } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import { meQuery, queryKeys } from "@/lib/queries";
import { useTheme } from "@/lib/theme";

const SAVED_LOGIN_KEY = "vpn-panel-remembered-login";

interface SavedLogin {
  email: string;
  password: string;
}

function readSavedLogin(): SavedLogin | null {
  try {
    const raw = window.localStorage.getItem(SAVED_LOGIN_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<SavedLogin>;
    if (typeof parsed.email !== "string" || typeof parsed.password !== "string") return null;
    return { email: parsed.email, password: parsed.password };
  } catch {
    return null;
  }
}

export function LoginPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const search = useSearch({ from: "/login" });
  const { resolved, toggleTheme } = useTheme();
  const [savedLogin, setSavedLogin] = useState<SavedLogin | null>(() => readSavedLogin());
  const [email, setEmail] = useState(() => readSavedLogin()?.email ?? "");
  const [password, setPassword] = useState(() => readSavedLogin()?.password ?? "");
  const [remember, setRemember] = useState(() => Boolean(readSavedLogin()));
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const login = useMutation({
    mutationFn: () => api.auth.login(email.trim(), password),
    onSuccess: async (data) => {
      if (remember) {
        const saved: SavedLogin = { email: email.trim(), password };
        try {
          window.localStorage.setItem(SAVED_LOGIN_KEY, JSON.stringify(saved));
          setSavedLogin(saved);
        } catch {
          setSavedLogin(null);
        }
      } else {
        try {
          window.localStorage.removeItem(SAVED_LOGIN_KEY);
        } catch {
          setRemember(false);
        }
        setSavedLogin(null);
      }
      setCsrfToken(data.csrf_token);
      queryClient.setQueryData(queryKeys.me, {
        email: data.user.email,
        csrf_token: data.csrf_token,
        weak_password: false,
      });
      await queryClient.invalidateQueries({ queryKey: meQuery.queryKey });
      const redirect = search.redirect && search.redirect.startsWith("/") ? search.redirect : "/dashboard";
      await navigate({ to: redirect });
    },
    onError: (mutationError) => setError(errorMessage(mutationError)),
  });

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (!email.trim()) {
      setError("Введите email администратора");
      return;
    }
    if (!password) {
      setError("Введите пароль");
      return;
    }
    login.mutate();
  }

  return (
    <div className="flex min-h-[100dvh] items-center justify-center p-2 sm:p-3">
      <div className="window-motion grid w-full overflow-hidden rounded-window border border-border bg-window lg:grid-cols-[1.05fr_1fr]">
        <div className="hidden flex-col justify-between gap-8 border-r border-border bg-card-alt p-10 lg:flex">
          <div className="flex items-center gap-3">
            <span className="flex size-11 items-center justify-center rounded-[14px] bg-primary text-primary-foreground">
              <ShieldCheck className="size-6" aria-hidden />
            </span>
            <div>
              <p className="text-lg font-semibold text-foreground">VPN Control Panel</p>
              <p className="text-sm text-muted-foreground">Xray · VLESS + REALITY</p>
            </div>
          </div>
          <div className="max-w-md space-y-6">
            <h1 className="text-3xl font-semibold leading-tight tracking-tight text-foreground">
              Один администратор. Полный контроль над VPN-парком.
            </h1>
            <ul className="space-y-3 text-sm text-muted-foreground">
              <li className="flex gap-2.5">
                <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary" />
                Провижининг узлов по SSH: Xray, агент, systemd и firewall — одной операцией.
              </li>
              <li className="flex gap-2.5">
                <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary" />
                Per-site маршрутизация с allowlist выходов и fail-closed по умолчанию.
              </li>
              <li className="flex gap-2.5">
                <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary" />
                Российские сайты — напрямую, зарубежные — только через выбранные выходы.
              </li>
              <li className="flex gap-2.5">
                <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary" />
                QR, VLESS-ссылки и умный профиль с RU-bypass для клиентов.
              </li>
            </ul>
          </div>
          <p className="text-xs text-muted-foreground">
            self-hosted · single admin · SQLite по умолчанию
          </p>
        </div>

        <div className="relative flex flex-col justify-center p-6 sm:p-10">
          <Button
            variant="ghost"
            size="icon"
            onClick={toggleTheme}
            className="absolute right-4 top-4"
            aria-label={resolved === "dark" ? "Включить светлую тему" : "Включить тёмную тему"}
          >
            {resolved === "dark" ? <Sun className="size-5" /> : <Moon className="size-5" />}
          </Button>

          <div className="mx-auto w-full max-w-sm space-y-7">
            <div className="space-y-1.5">
              <div className="mb-4 flex justify-center lg:hidden">
                <span className="flex size-12 items-center justify-center rounded-[14px] bg-primary text-primary-foreground">
                  <ShieldCheck className="size-6" aria-hidden />
                </span>
              </div>
              <h2 className="text-2xl font-semibold tracking-tight text-foreground">Вход в панель</h2>
              <p className="text-sm text-muted-foreground">
                Используются данные из{" "}
                <code className="rounded-md border border-border bg-card-alt px-1.5 py-0.5 text-xs">ADMIN</code>{" "}
                и{" "}
                <code className="rounded-md border border-border bg-card-alt px-1.5 py-0.5 text-xs">PASSWORD</code>.
              </p>
            </div>

            {isMockMode() ? (
              <Alert variant="info">
                <AlertTitle>Мок-режим</AlertTitle>
                <AlertDescription>
                  Backend не требуется: email <code>admin@vpn.local</code>, пароль{" "}
                  <code>password12345</code>.
                </AlertDescription>
              </Alert>
            ) : null}

            <form className="space-y-4" onSubmit={handleSubmit} noValidate>
              <div className="space-y-2">
                <Label htmlFor="login-email">Email</Label>
                <div className="relative">
                  <Mail
                    className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                    aria-hidden
                  />
                  <Input
                    id="login-email"
                    type="email"
                    autoComplete="username"
                    placeholder="admin@example.com"
                    className="pl-9"
                    value={email}
                    onChange={(event) => setEmail(event.target.value)}
                    autoFocus={!savedLogin}
                  />
                </div>
              </div>
              <div className="space-y-2">
                <Label htmlFor="login-password">Пароль</Label>
                <div className="relative">
                  <LockKeyhole
                    className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                    aria-hidden
                  />
                  <Input
                    id="login-password"
                    type={showPassword ? "text" : "password"}
                    autoComplete="current-password"
                    placeholder="••••••••••••"
                    className="px-9"
                    value={password}
                    onChange={(event) => setPassword(event.target.value)}
                    autoFocus={Boolean(savedLogin)}
                  />
                  <button
                    type="button"
                    className="absolute right-2 top-1/2 -translate-y-1/2 rounded-full p-1.5 text-muted-foreground hover:bg-accent hover:text-foreground"
                    onClick={() => setShowPassword((current) => !current)}
                    aria-label={showPassword ? "Скрыть пароль" : "Показать пароль"}
                  >
                    {showPassword ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
                  </button>
                </div>
              </div>

              <div className="flex items-center justify-between gap-2">
                <label className="flex cursor-pointer items-center gap-2 text-sm text-muted-foreground">
                  <Checkbox
                    checked={remember}
                    onCheckedChange={(checked) => setRemember(checked === true)}
                    aria-label="Запомнить логин и пароль"
                  />
                  Запомнить вход
                </label>
                {savedLogin ? (
                  <button
                    type="button"
                    className="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
                    onClick={() => {
                      try {
                        window.localStorage.removeItem(SAVED_LOGIN_KEY);
                      } catch {
                        setRemember(false);
                      }
                      setSavedLogin(null);
                      setRemember(false);
                      setPassword("");
                    }}
                  >
                    Забыть сохранённый пароль
                  </button>
                ) : null}
              </div>

              {error ? (
                <Alert variant="destructive">
                  <AlertTitle>Не удалось войти</AlertTitle>
                  <AlertDescription>{error}</AlertDescription>
                </Alert>
              ) : null}

              <Button type="submit" className="w-full" disabled={login.isPending}>
                {login.isPending ? <Loader2 className="animate-spin" /> : <KeyRound />}
                {login.isPending ? "Проверка…" : "Войти"}
              </Button>
            </form>

            <p className="text-center text-xs text-muted-foreground lg:text-left">
              Сессия хранится в HttpOnly-cookie. После входа все мутации защищены CSRF-токеном.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
