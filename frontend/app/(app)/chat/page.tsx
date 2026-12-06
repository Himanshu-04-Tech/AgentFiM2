"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowUp, MessageSquare, PanelLeft, Pencil, Plus, Trash2 } from "lucide-react";
import { api, apiRaw, ApiError } from "@/lib/api";
import { useApi } from "@/lib/useApi";
import { useAuth } from "@/lib/auth";
import { initials, timeAgo } from "@/lib/format";
import type { ChatResponse, ChatStatus, ConversationDetail, ConversationListItem, Page } from "@/lib/types";
import { AgentAnswer } from "@/components/AgentAnswer";
import { ErrorBanner, IconButton, cx } from "@/components/ui";
import { refreshApprovalsBadge } from "@/components/AppShell";

/** Backend CHAT_TIMEOUT_SECONDS is 60 — client waits slightly longer (docs/chat-contract.md) */
const CHAT_TIMEOUT_MS = 65_000;

const SUGGESTIONS = [
  "What is my net cash flow for the last 30 days?",
  "Which invoices are overdue and who should I chase first?",
  "Are there any unusual expenses this month?",
  "Give me a monthly executive summary.",
  "Forecast my cash position for the next 30 days.",
];

interface Msg {
  id: string;
  role: "user" | "assistant";
  content: string;
  structured?: ChatResponse | null;
  proposals?: number;
  pending?: boolean;
}

export default function ChatPage() {
  const { user } = useAuth();
  const [activeId, setActiveId] = useState<string | null>(null);
  const [messages, setMessages] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<{ msg: string; retry?: string } | null>(null);
  const [cooldown, setCooldown] = useState(0);
  const [sidebar, setSidebar] = useState(false);
  const [loadingThread, setLoadingThread] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);

  const status = useApi(() => api<ChatStatus>("/chat/status"));
  const convos = useApi(() => api<Page<ConversationListItem>>("/conversations", { query: { limit: 50 } }));

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [messages]);

  useEffect(() => {
    if (cooldown <= 0) return;
    const t = setTimeout(() => setCooldown((c) => c - 1), 1000);
    return () => clearTimeout(t);
  }, [cooldown]);

  const openConversation = useCallback(async (id: string) => {
    setActiveId(id);
    setError(null);
    setSidebar(false);
    setLoadingThread(true);
    try {
      const d = await api<ConversationDetail>(`/conversations/${id}`, { query: { limit: 200 } });
      setMessages(
        d.messages.map((m) => ({
          id: `${id}-${m.seq}`,
          role: m.role === "user" ? "user" : "assistant",
          content: m.content,
          structured: m.structured,
        })),
      );
    } catch (e) {
      const ae = e as ApiError;
      if (ae.status === 404) {
        setActiveId(null);
        setMessages([]);
        convos.reload();
      }
      setError({ msg: ae.message });
    } finally {
      setLoadingThread(false);
    }
  }, [convos]);

  function newChat() {
    setActiveId(null);
    setMessages([]);
    setError(null);
    setSidebar(false);
  }

  async function send(text: string) {
    const message = text.trim();
    if (!message || sending || cooldown > 0) return;
    setError(null);
    setInput("");
    setSending(true);
    const uid = `u-${Date.now()}`;
    setMessages((m) => [
      ...m,
      { id: uid, role: "user", content: message },
      { id: `p-${uid}`, role: "assistant", content: "", pending: true },
    ]);

    try {
      const { data, headers } = await apiRaw<ChatResponse>("/chat", {
        body: { message, conversation_id: activeId },
        timeoutMs: CHAT_TIMEOUT_MS,
      });
      const cid = headers.get("X-Conversation-Id");
      const proposalIds = (headers.get("X-Proposal-Ids") || "").split(",").filter(Boolean);
      if (cid && cid !== activeId) {
        setActiveId(cid);
      }
      convos.reload();
      if (proposalIds.length) refreshApprovalsBadge();
      setMessages((m) =>
        m.map((x) =>
          x.id === `p-${uid}`
            ? { id: `a-${uid}`, role: "assistant", content: data.summary, structured: data, proposals: proposalIds.length }
            : x,
        ),
      );
    } catch (e) {
      const ae = e as ApiError;
      setMessages((m) => m.filter((x) => x.id !== `p-${uid}`));
      if (ae.status === 429) {
        const secs = ae.retryAfter ?? 30;
        setCooldown(secs);
        setError({
          msg:
            ae.code === "CHAT_DAILY_LIMIT"
              ? "Your business has reached today's assistant limit. It resets tomorrow."
              : `You're sending messages quickly — please wait ${secs}s.`,
          retry: message,
        });
      } else if (ae.code === "CONVERSATION_BUSY") {
        setError({ msg: "The assistant is still working on your previous message.", retry: message });
      } else if (ae.code === "CONVERSATION_FULL") {
        setError({ msg: "This conversation is full (200 messages). Start a new chat to continue." });
      } else if (ae.status === 404) {
        setActiveId(null);
        convos.reload();
        setError({ msg: "That conversation no longer exists. Your message will start a new chat.", retry: message });
      } else {
        setError({ msg: ae.message || "Something went wrong.", retry: message });
      }
    } finally {
      setSending(false);
    }
  }

  async function rename(c: ConversationListItem) {
    const title = window.prompt("Rename conversation", c.title);
    if (!title || title === c.title) return;
    await api(`/conversations/${c.id}`, { method: "PATCH", body: { title } }).catch(() => {});
    convos.reload();
  }

  async function remove(c: ConversationListItem) {
    if (!window.confirm(`Delete “${c.title}”? This cannot be undone.`)) return;
    await api(`/conversations/${c.id}`, { method: "DELETE" }).catch(() => {});
    if (c.id === activeId) newChat();
    convos.reload();
  }

  const lastUser = [...messages].reverse().find((m) => m.role === "user")?.content;
  const unavailable = status.data && (!status.data.graph_available || !status.data.llm_configured);

  return (
    <div className="grid flex-1 gap-5 lg:grid-cols-[300px_1fr]">
      {/* ---------- Sidebar ---------- */}
      <aside
        className={cx(
          "card-sage flex-col gap-3 p-4 lg:flex",
          sidebar ? "fixed inset-3 z-40 flex bg-forest-900/95 backdrop-blur" : "hidden",
        )}
        aria-label="Conversations"
      >
        <button
          onClick={newChat}
          className="flex items-center justify-center gap-2 rounded-full bg-ink-950 px-4 py-3 text-sm hover:bg-ink-800"
        >
          <Plus className="h-4 w-4" /> New chat
        </button>
        <div className="scroll-thin -mr-2 flex-1 overflow-y-auto pr-2">
          <ul className="grid gap-1">
            {(convos.data?.items || []).map((c) => (
              <li key={c.id} className="group relative">
                <button
                  onClick={() => openConversation(c.id)}
                  aria-current={c.id === activeId ? "true" : undefined}
                  className={cx(
                    "w-full rounded-2xl px-4 py-3 pr-20 text-left text-sm transition-colors",
                    c.id === activeId ? "bg-ink-950" : "hover:bg-white/10",
                  )}
                >
                  <div className="truncate font-medium">{c.title}</div>
                  <div className="text-xs opacity-60">
                    {c.message_count} msgs · {timeAgo(c.last_message_at || c.created_at)}
                  </div>
                </button>
                <div className="absolute right-2 top-1/2 flex -translate-y-1/2 gap-1 opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100">
                  <button onClick={() => rename(c)} aria-label={`Rename ${c.title}`} className="rounded-full p-1.5 hover:bg-white/15">
                    <Pencil className="h-3.5 w-3.5" />
                  </button>
                  <button onClick={() => remove(c)} aria-label={`Delete ${c.title}`} className="rounded-full p-1.5 hover:bg-white/15">
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </li>
            ))}
            {!convos.loading && !convos.data?.items.length ? (
              <li className="px-2 py-4 text-sm opacity-70">No conversations yet.</li>
            ) : null}
          </ul>
        </div>
        {sidebar ? (
          <button onClick={() => setSidebar(false)} className="rounded-full border border-white/30 py-2 text-sm lg:hidden">
            Close
          </button>
        ) : null}
      </aside>

      {/* ---------- Thread ---------- */}
      <section className="card-ink flex min-h-[70vh] flex-col overflow-hidden" aria-label="Chat with AgentFi">
        <header className="flex items-center gap-3 border-b border-white/10 px-5 py-4">
          <IconButton label="Show conversations" tone="dark" className="lg:hidden" onClick={() => setSidebar(true)}>
            <PanelLeft className="h-4 w-4" />
          </IconButton>
          <div className="min-w-0 flex-1">
            <h1 className="truncate text-lg font-medium">
              {convos.data?.items.find((c) => c.id === activeId)?.title || "AI finance assistant"}
            </h1>
            <p className="text-xs opacity-60">Cash flow · Invoices · Expenses · Reports — answers use verified figures only</p>
          </div>
        </header>

        <div ref={scroller} className="scroll-thin flex-1 overflow-y-auto px-4 py-6 sm:px-8" aria-live="polite">
          {unavailable ? (
            <div className="mb-6">
              <ErrorBanner message="The AI pipeline isn't fully configured on the server (LLM key or graph unavailable). Answers may fall back." />
            </div>
          ) : null}

          {loadingThread ? <div className="text-sm opacity-60">Loading conversation…</div> : null}

          {!messages.length && !loadingThread ? (
            <div className="mx-auto flex max-w-2xl flex-col items-center gap-6 py-10 text-center">
              <div className="flex h-16 w-16 items-center justify-center rounded-full bg-lime-500 text-ink-950">
                <MessageSquare className="h-7 w-7" />
              </div>
              <div>
                <h2 className="text-3xl font-semibold">Ask about your finances</h2>
                <p className="mt-2 text-sm opacity-70">Specialist agents analyse your data and suggest actions you can approve.</p>
              </div>
              <div className="flex flex-wrap justify-center gap-2">
                {SUGGESTIONS.map((s) => (
                  <button
                    key={s}
                    onClick={() => send(s)}
                    className="rounded-full border border-white/20 px-4 py-2 text-sm hover:bg-white/10"
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>
          ) : null}

          <ol className="mx-auto grid max-w-3xl gap-6">
            {messages.map((m) => (
              <li key={m.id} className={cx("fade-up flex gap-3", m.role === "user" && "justify-end")}>
                {m.role === "user" ? (
                  <>
                    <div className="max-w-[80%] rounded-3xl rounded-br-lg bg-cream-50 px-5 py-3 text-ink-950">{m.content}</div>
                    <div className="hidden h-9 w-9 shrink-0 items-center justify-center rounded-full bg-sage-500 text-xs font-semibold sm:flex">
                      {initials(user?.full_name, user?.email)}
                    </div>
                  </>
                ) : (
                  <div className="card-ink-inner w-full max-w-[92%] px-5 py-4">
                    {m.pending ? (
                      <div className="flex items-center gap-3 text-sm opacity-80">
                        <span className="flex gap-1" aria-hidden>
                          {[0, 1, 2].map((i) => (
                            <span key={i} className="h-2 w-2 animate-bounce rounded-full bg-lime-400" style={{ animationDelay: `${i * 0.15}s` }} />
                          ))}
                        </span>
                        Agents are analysing your data…
                      </div>
                    ) : m.structured ? (
                      <AgentAnswer data={m.structured} proposalCount={m.proposals} onRetry={lastUser ? () => send(lastUser) : undefined} />
                    ) : (
                      <p className="whitespace-pre-wrap">{m.content}</p>
                    )}
                  </div>
                )}
              </li>
            ))}
          </ol>
        </div>

        {error ? (
          <div className="px-4 pb-2 sm:px-8">
            <ErrorBanner
              message={cooldown > 0 ? `${error.msg} (${cooldown}s)` : error.msg}
              onRetry={error.retry && cooldown <= 0 ? () => send(error.retry!) : undefined}
            />
          </div>
        ) : null}

        <form
          onSubmit={(e) => {
            e.preventDefault();
            send(input);
          }}
          className="border-t border-white/10 p-3 sm:p-4"
        >
          <div className="flex items-end gap-2 rounded-[1.75rem] bg-ink-800 p-2">
            <label htmlFor="chat-input" className="sr-only">
              Message
            </label>
            <textarea
              id="chat-input"
              rows={1}
              value={input}
              maxLength={4000}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  send(input);
                }
              }}
              placeholder="Ask about cash flow, overdue invoices, expense anomalies…"
              className="max-h-40 min-h-11 flex-1 resize-none bg-transparent px-4 py-3 text-sm placeholder:text-cream-50/40 focus:outline-none"
            />
            <IconButton
              type="submit"
              label={sending ? "Sending" : "Send message"}
              tone="lime"
              disabled={sending || !input.trim() || cooldown > 0}
            >
              <ArrowUp className="h-5 w-5" />
            </IconButton>
          </div>
        </form>
      </section>
    </div>
  );
}
