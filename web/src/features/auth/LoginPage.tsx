import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { useNavigate, useSearchParams } from "react-router";
import { z } from "zod";
import { ApiError } from "../../lib/apiClient";
import { ERROR_CODES } from "../../lib/apiErrors";
import { login } from "./authApi";
import { DevQuickLogin } from "./DevQuickLogin";
import { resolveNextPath } from "./nextPath";
import { startSession } from "./useSwitchUser";
import { useDemoInfo } from "../tour/demoInfo";
import { TourCard } from "../tour/TourCard";

const loginFormSchema = z.object({
    email: z.string().trim().pipe(z.email("Enter a valid email address.")),
    password: z.string().min(1, "Enter your password."),
});

type LoginFormValues = z.infer<typeof loginFormSchema>;

// Maps a failed login to the message shown to the user.
function describeLoginError(error: unknown): string {
    if (error instanceof ApiError && error.code === ERROR_CODES.authInvalidCredentials) {
        return "Wrong email or password.";
    }
    // Any 429 is rate limiting, whatever code the server attaches.
    if (error instanceof ApiError && error.status === 429) {
        return "Too many attempts. Try again later.";
    }
    return "Something went wrong. Please try again.";
}

// Login form (react-hook-form + zod); on success caches the session and follows ?next=.
export function LoginPage() {
    const navigate = useNavigate();
    const queryClient = useQueryClient();
    const [searchParams] = useSearchParams();
    // Null unless the server runs the demo tour (the normal case is no tour).
    const demo = useDemoInfo();
    const {
        register,
        handleSubmit,
        setValue,
        formState: { errors },
    } = useForm<LoginFormValues>({ resolver: zodResolver(loginFormSchema) });

    // Fills the form through react-hook-form so validation sees the values; never submits.
    const fillCredentials = (email: string, password: string) => {
        setValue("email", email, { shouldValidate: true });
        setValue("password", password, { shouldValidate: true });
    };

    const loginMutation = useMutation({
        mutationFn: (values: LoginFormValues) => login(values.email, values.password),
        onSuccess: (me) => {
            startSession(queryClient, me);
            void navigate(resolveNextPath(searchParams.get("next")), { replace: true });
        },
    });

    return (
        <main className="flex min-h-screen flex-col items-center justify-center gap-4 bg-slate-50 p-4">
            <form
                onSubmit={handleSubmit((values) => loginMutation.mutate(values))}
                noValidate
                className="w-full max-w-sm space-y-4 rounded-lg bg-white p-6 shadow"
            >
                <h1 className="text-xl font-semibold text-slate-900">Sign in to OpenFlow</h1>

                {loginMutation.isError && (
                    <p role="alert" className="rounded bg-red-50 p-2 text-sm text-red-700">
                        {describeLoginError(loginMutation.error)}
                    </p>
                )}

                <div>
                    <label htmlFor="email" className="block text-sm font-medium text-slate-700">
                        Email
                    </label>
                    <input
                        id="email"
                        type="email"
                        autoComplete="username"
                        aria-invalid={errors.email ? true : undefined}
                        aria-describedby={errors.email ? "email-error" : undefined}
                        className="mt-1 w-full rounded border border-slate-300 px-3 py-2"
                        {...register("email")}
                    />
                    {errors.email && (
                        <p id="email-error" className="mt-1 text-sm text-red-700">
                            {errors.email.message}
                        </p>
                    )}
                </div>

                <div>
                    <label htmlFor="password" className="block text-sm font-medium text-slate-700">
                        Password
                    </label>
                    <input
                        id="password"
                        type="password"
                        autoComplete="current-password"
                        aria-invalid={errors.password ? true : undefined}
                        aria-describedby={errors.password ? "password-error" : undefined}
                        className="mt-1 w-full rounded border border-slate-300 px-3 py-2"
                        {...register("password")}
                    />
                    {errors.password && (
                        <p id="password-error" className="mt-1 text-sm text-red-700">
                            {errors.password.message}
                        </p>
                    )}
                </div>

                <button
                    type="submit"
                    disabled={loginMutation.isPending}
                    className="w-full rounded bg-slate-900 px-3 py-2 text-white disabled:opacity-60"
                >
                    {loginMutation.isPending ? "Signing in..." : "Sign in"}
                </button>
            </form>
            {/* The tour card brings its own sample accounts, so there is never a double set. */}
            {demo && <TourCard demo={demo} onPick={fillCredentials} />}
            {/* Vite replaces DEV with false in builds, so this is dropped from demo and production. */}
            {!demo && import.meta.env.DEV && (
                <DevQuickLogin
                    password={import.meta.env.VITE_DEMO_PASSWORD}
                    onPick={fillCredentials}
                />
            )}
        </main>
    );
}
