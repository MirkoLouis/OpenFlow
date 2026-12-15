import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { QueryStatus } from "../../components/QueryStatus";
import { errorMessage } from "../../lib/apiErrors";
import {
    useMarkAllRead,
    useMarkRead,
    useNotifications,
    type NotificationItem,
    type NotificationList,
} from "./queries";

const BADGE_MAX = 99;

interface NotificationPanelProps {
    list: NotificationList;
    onOpenItem: (item: NotificationItem) => void;
}

// The dropdown's content once the list is loaded: "mark all read" and one link per item.
function NotificationPanel({ list, onOpenItem }: NotificationPanelProps) {
    const markAllRead = useMarkAllRead();
    const newest = list.items[0];
    if (!newest) return <p className="p-3 text-sm text-slate-500">No notifications yet</p>;

    return (
        <>
            {list.unread_count > 0 && (
                <div className="flex justify-end border-b border-slate-200 p-2">
                    <button
                        type="button"
                        onClick={() => markAllRead.mutate(newest.id)}
                        disabled={markAllRead.isPending}
                        className="text-sm text-slate-700 underline disabled:opacity-60"
                    >
                        Mark all read
                    </button>
                </div>
            )}
            {markAllRead.isError && (
                <p role="alert" className="p-2 text-sm text-red-700">
                    {errorMessage(markAllRead.error, "Could not mark all as read.")}
                </p>
            )}
            <ul className="divide-y divide-slate-100">
                {list.items.map((item) => (
                    <li key={item.id} className={item.read_at ? "bg-white" : "bg-sky-50"}>
                        <Link
                            to={item.link}
                            onClick={() => onOpenItem(item)}
                            className="block px-3 py-2 text-sm hover:bg-slate-100"
                        >
                            <span
                                className={`block text-slate-900 ${item.read_at ? "" : "font-semibold"}`}
                            >
                                {item.title}
                                {/* Colour and weight alone do not reach screen readers. */}
                                {!item.read_at && <span className="sr-only"> (unread)</span>}
                            </span>
                            <span className="block text-slate-600">{item.body}</span>
                            <span className="block text-xs text-slate-500">
                                {new Date(item.created_at).toLocaleString()}
                            </span>
                        </Link>
                    </li>
                ))}
            </ul>
        </>
    );
}

// Header bell with an unread badge and a dropdown of the newest notifications.
export function NotificationBell() {
    const [open, setOpen] = useState(false);
    const containerRef = useRef<HTMLDivElement>(null);
    const buttonRef = useRef<HTMLButtonElement>(null);
    const notifications = useNotifications();
    const markRead = useMarkRead();
    const unread = notifications.data?.unread_count ?? 0;

    // While open, Escape and a press outside the bell close the dropdown.
    useEffect(() => {
        if (!open) return;
        const onKeyDown = (event: KeyboardEvent) => {
            if (event.key !== "Escape") return;
            setOpen(false);
            buttonRef.current?.focus();
        };
        const onPointerDown = (event: PointerEvent) => {
            if (containerRef.current?.contains(event.target as Node)) return;
            setOpen(false);
        };
        document.addEventListener("keydown", onKeyDown);
        document.addEventListener("pointerdown", onPointerDown);
        return () => {
            document.removeEventListener("keydown", onKeyDown);
            document.removeEventListener("pointerdown", onPointerDown);
        };
    }, [open]);

    // The link navigates by itself; an unread item is marked on the way.
    const openItem = (item: NotificationItem) => {
        setOpen(false);
        if (!item.read_at) markRead.mutate(item.id);
    };

    return (
        <div ref={containerRef} className="relative">
            <button
                ref={buttonRef}
                type="button"
                aria-label={unread > 0 ? `Notifications, ${unread} unread` : "Notifications"}
                aria-expanded={open}
                onClick={() => setOpen((wasOpen) => !wasOpen)}
                className="relative rounded border border-slate-300 p-1.5"
            >
                <svg
                    aria-hidden="true"
                    viewBox="0 0 24 24"
                    className="size-5"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                >
                    <path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" />
                    <path d="M10.3 21a2 2 0 0 0 3.4 0" />
                </svg>
                {unread > 0 && (
                    <span className="absolute -top-2 -right-2 rounded-full bg-red-600 px-1.5 text-xs font-semibold text-white">
                        {unread > BADGE_MAX ? `${BADGE_MAX}+` : unread}
                    </span>
                )}
            </button>
            {open && (
                <section
                    aria-label="Notifications"
                    className="absolute right-0 z-10 mt-2 max-h-96 w-80 max-w-[90vw] overflow-y-auto rounded-lg border border-slate-200 bg-white shadow-lg"
                >
                    {/* A failed refresh keeps showing the last loaded list. */}
                    {notifications.data ? (
                        <NotificationPanel list={notifications.data} onOpenItem={openItem} />
                    ) : (
                        <QueryStatus query={notifications} what="notifications" />
                    )}
                </section>
            )}
        </div>
    );
}
