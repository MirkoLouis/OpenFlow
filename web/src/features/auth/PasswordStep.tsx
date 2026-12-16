import { zodResolver } from "@hookform/resolvers/zod";
import { useEffect, useRef, useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { useDemoInfo } from "../tour/demoInfo";
import { TourCard } from "../tour/TourCard";
import { login, type SignInResult } from "./authApi";
import { DevQuickLogin } from "./DevQuickLogin";
import { describePasswordError } from "./signInErrors";
import { useSingleFlight } from "./useSingleFlight";

const loginFormSchema = z.object({
    // No format check: names carried over from email addresses may contain anything.
    username: z.string().trim().min(1, "Enter your username."),
    password: z.string().min(1, "Enter your password."),
});

type LoginFormValues = z.infer<typeof loginFormSchema>;

interface PasswordStepProps {
    // Why the visitor is here again (a timed-out sign-in), or null.
    notice: string | null;
    // True when the visitor came back from a later step: the heading takes focus.
    returned: boolean;
    onResult: (result: SignInResult) => void;
}

// First step of sign-in: username and password, with the sample accounts and the tour card.
export function PasswordStep({ notice, returned, onResult }: PasswordStepProps) {
    // Null unless the server runs the demo tour (the normal case is no tour).
    const demo = useDemoInfo();
    const [error, setError] = useState<string | null>(notice);
    const headingRef = useRef<HTMLHeadingElement>(null);
    const { pending, run } = useSingleFlight();
    const {
        register,
        handleSubmit,
        setValue,
        formState: { errors },
    } = useForm<LoginFormValues>({ resolver: zodResolver(loginFormSchema) });

    // Returning from a later step moves focus here, so the change is noticed without sight.
    useEffect(() => {
        if (returned) headingRef.current?.focus();
    }, [returned]);

    // Fills the form through react-hook-form so validation sees the values; never submits.
    const fillCredentials = (username: string, password: string) => {
        // A running attempt keeps the values it was sent with.
        if (pending) return;
        setValue("username", username, { shouldValidate: true });
        setValue("password", password, { shouldValidate: true });
    };

    // Sends the credentials once; the page decides what the answer means.
    const submit = (values: LoginFormValues) =>
        run(async () => {
            setError(null);
            try {
                onResult(await login(values.username, values.password));
                return true;
            } catch (failure) {
                setError(describePasswordError(failure));
                return false;
            }
        });

    return (
        <>
            <form
                onSubmit={handleSubmit(submit)}
                noValidate
                className="w-full max-w-sm space-y-4 rounded-lg bg-white p-6 shadow"
            >
                <h1
                    ref={headingRef}
                    tabIndex={-1}
                    className="text-xl font-semibold text-slate-900 outline-none"
                >
                    Sign in to OpenFlow
                </h1>

                {error && (
                    <p role="alert" className="rounded bg-red-50 p-2 text-sm text-red-700">
                        {error}
                    </p>
                )}

                <div>
                    <label htmlFor="username" className="block text-sm font-medium text-slate-700">
                        Username
                    </label>
                    <input
                        id="username"
                        type="text"
                        autoComplete="username"
                        // A phone must not capitalize or "correct" a name.
                        autoCapitalize="none"
                        spellCheck={false}
                        aria-invalid={errors.username ? true : undefined}
                        aria-describedby={errors.username ? "username-error" : undefined}
                        className="mt-1 w-full rounded border border-slate-300 px-3 py-2"
                        {...register("username")}
                    />
                    {errors.username && (
                        <p id="username-error" className="mt-1 text-sm text-red-700">
                            {errors.username.message}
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
                    disabled={pending}
                    className="w-full rounded bg-slate-900 px-3 py-2 text-white disabled:opacity-60"
                >
                    {pending ? "Signing in..." : "Sign in"}
                </button>
            </form>
            {/* The tour card brings its own sample accounts, so there is never a double set. */}
            {demo && <TourCard demo={demo} onPick={fillCredentials} disabled={pending} />}
            {/* Vite replaces DEV with false in builds, so this is dropped from demo and production. */}
            {!demo && import.meta.env.DEV && (
                <DevQuickLogin
                    password={import.meta.env.VITE_DEMO_PASSWORD}
                    onPick={fillCredentials}
                    disabled={pending}
                />
            )}
        </>
    );
}
